"""Regression tests for audit findings F1 and F2 (the 2026-12-11 internal audit).

F1: a malformed command must never stall the replicated log. The API rejects it
    with 400 before proposing, and if one reaches the log anyway, apply() rejects
    it deterministically on every replica instead of raising.
F2: a compare task that depends on extract_align must never fall back to the
    unaligned sequence when the aligned output is missing, and the outputs
    endpoint must be served only by the leader after ReadIndex.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from dsaudit.bench_v2 import LocalCluster
from dsaudit.config import Versions
from dsaudit.control.statemachine import AuditStateMachine, CommandError, validate_command
from dsaudit.net.http import http_request
from dsaudit.source import SnapshotSource, TransientError
from dsaudit.cache import NullCache
from dsaudit.tasks import Ctx, Dataset, build_dag_manifest, execute_with_outputs
from dsaudit.worker_v2 import NetworkWorker


# --------------------------------------------------------------------- F1
def _sm_with_claimed_task() -> tuple[AuditStateMachine, list[int]]:
    sm = AuditStateMachine()
    sm.apply({"op": "SUBMIT", "run_id": "r", "now": 0.0,
              "tasks": [{"task_id": "t1", "kind": "compare", "payload": {}}]}, 1, 1)
    res = sm.apply({"op": "CLAIM", "worker": "w1", "n": 1, "now": 1.0, "lease_ms": 5000}, 2, 1)
    return sm, res["claimed"][0]["token"]


MALFORMED = [
    ("result row without data", {"op": "ACK", "task_id": "t1", "now": 2.0, "results": [{"key": "k"}]}),
    ("result row without key", {"op": "ACK", "task_id": "t1", "now": 2.0, "results": [{"data": 1}]}),
    ("result rows not a list", {"op": "ACK", "task_id": "t1", "now": 2.0, "results": {"k": 1}}),
    ("token not a pair", {"op": "ACK", "task_id": "t1", "now": 2.0, "token": "abc"}),
    ("token with strings", {"op": "NACK", "task_id": "t1", "now": 2.0, "token": ["a", "b"]}),
    ("snapshot missing text", {"op": "ACK", "task_id": "t1", "now": 2.0,
                               "snapshots": [{"accession_version": "A.1", "sha256": "x", "source_id": "s"}]}),
    ("log with non-numeric field", {"op": "ACK", "task_id": "t1", "now": 2.0, "log": {"started": "yesterday"}}),
    ("missing now", {"op": "CLAIM", "worker": "w"}),
    ("renew lease not an object", {"op": "RENEW", "now": 2.0, "leases": ["t1"]}),
    ("unhashable preferred key", {"op": "CLAIM", "worker": "w", "now": 2.0, "preferred_keys": [[1]]}),
    ("submit task without kind", {"op": "SUBMIT", "now": 0.0, "tasks": [{"task_id": "x"}]}),
    ("submit payload bad JSON", {"op": "SUBMIT", "now": 0.0,
                                 "tasks": [{"task_id": "x", "kind": "k", "payload": "{"}]}),
    ("non-finite number", {"op": "EXPIRE", "now": float("inf")}),
    ("unknown op", {"op": "DROP_TABLE"}),
    ("not an object", ["ACK"]),
]


@pytest.mark.parametrize("label,cmd", MALFORMED, ids=[m[0] for m in MALFORMED])
def test_malformed_command_is_rejected_not_raised(label, cmd):
    with pytest.raises(CommandError):
        validate_command(cmd)

    sm, _tok = _sm_with_claimed_task()
    before = sm.debug_dump()
    res = sm.apply(cmd, 3, 1)  # must not raise
    assert res["ok"] is False and res["rejected"] is True
    assert sm.rejected_commands == 1
    after = sm.debug_dump()
    # Nothing but the rejection bookkeeping changed.
    assert after["tasks_summary"] == before["tasks_summary"]
    assert after["results_count"] == before["results_count"]
    assert after["snapshots_count"] == before["snapshots_count"]


def test_rejection_is_identical_on_every_replica_and_log_keeps_applying():
    tok = None
    replicas = []
    for _ in range(3):
        sm, tok = _sm_with_claimed_task()
        replicas.append(sm)
    for sm in replicas:
        sm.apply({"op": "ACK", "task_id": "t1", "now": 2.0, "results": [{"key": "k"}]}, 3, 1)
        good = sm.apply({"op": "ACK", "task_id": "t1", "worker": "w1", "token": tok, "now": 3.0,
                         "results": [{"key": "k", "data": {"v": 1}}]}, 4, 1)
        assert good["ok"] is True and good["late_ack"] is False
    hashes = {sm.state_hash() for sm in replicas}
    assert len(hashes) == 1
    assert replicas[0].tasks["t1"]["state"] == "done"

    # The counter survives snapshot/restore.
    restored = AuditStateMachine()
    restored.restore(replicas[0].snapshot())
    assert restored.rejected_commands == 1
    assert restored.state_hash() == replicas[0].state_hash()


def test_well_formed_commands_still_validate():
    for cmd in (
        {"op": "NOOP", "now": 1.0},
        {"op": "SUBMIT", "now": 0.0, "tasks": [{"task_id": "a", "kind": "k", "payload": "{}"}]},
        {"op": "CLAIM", "worker": "w", "now": 1.0, "partition": None, "preferred_keys": None},
        {"op": "RENEW", "now": 1.0, "leases": [{"task_id": "a", "token": [1, 2]}]},
        {"op": "ACK", "task_id": "a", "now": 1.0, "token": (1, 2),
         "results": [{"logical_key": "k", "data": None}], "log": {"started": 0.5}},
        {"op": "NACK", "task_id": "a", "now": 1.0, "token": None},
        {"op": "EXPIRE", "now": 1.0, "leader_term": 2, "grace_s": 0.5},
        {"op": "ISSUE_BACKUP", "task_id": "a", "worker": "w", "now": 1.0},
        {"op": "REGISTER_WORKER", "worker_id": "w", "pid": 7},
    ):
        validate_command(cmd)


async def _status_snapshot(cluster):
    return {n.node_id: (n.raft.commit_index, n.raft.last_applied) for n in cluster.alive_nodes()}


def test_cluster_survives_malformed_requests_and_entries():
    async def _run():
        async with LocalCluster(n_nodes=3) as cl:
            leader = await cl.wait_for_leader()
            url = leader.url
            st, _, _ = await http_request("POST", f"{url}/v2/runs", json_body={
                "run_id": "r1",
                "tasks": [{"task_id": f"t{i}", "kind": "compare", "payload": {}} for i in range(3)],
            }, timeout=5)
            assert st == 200

            # 1. The API refuses malformed bodies with 400 and never proposes them.
            commit_before = leader.raft.commit_index
            for body in (
                {"task_id": "t0", "results": [{"key": "k"}]},
                {"task_id": "t0", "token": "abc"},
                {"task_id": "t0", "log": [1, 2]},
            ):
                st, _, resp = await http_request("POST", f"{url}/v2/ack", json_body=body, timeout=5)
                assert st == 400, (body, resp)
                assert json.loads(resp)["error"] == "invalid_command"
            st, _, resp = await http_request("POST", f"{url}/v2/claim",
                                             json_body={"worker": "w", "n": "abc"}, timeout=5)
            assert st == 400, resp
            assert leader.raft.commit_index == commit_before

            # 2. A malformed entry that bypasses the API still commits and is
            #    rejected identically everywhere; the log keeps applying.
            res = await leader.raft.propose({"op": "ACK", "task_id": "t0", "now": 1.0,
                                             "results": [{"key": "k"}]})
            assert res["rejected"] is True
            st, _, body = await http_request("POST", f"{url}/v2/claim",
                                             json_body={"worker": "w1", "n": 3}, timeout=5)
            assert st == 200
            assert len(json.loads(body)["claimed"]) == 3

            assert await cl.wait_for_convergence(timeout=5.0)
            nodes = cl.alive_nodes()
            assert len({n.raft.last_applied for n in nodes}) == 1
            assert nodes[0].raft.last_applied == nodes[0].raft.commit_index
            assert len({n.sm.state_hash() for n in nodes}) == 1
            assert all(n.sm.rejected_commands == 1 for n in nodes)
            assert cl.leader_node() is not None

    asyncio.run(_run())


class _RaisingSM(AuditStateMachine):
    def apply(self, command, index=0, term=1):
        if command.get("op") == "BOOM":
            raise RuntimeError("boom")
        return super().apply(command, index, term)


def test_raft_apply_loop_survives_a_raising_state_machine(tmp_path):
    from dsaudit.raft import RaftConfig, RaftNode
    from dsaudit.raft.rpc import InMemoryTransport

    async def _run():
        transport = InMemoryTransport()
        node = RaftNode(RaftConfig(node_id="n1", data_dir=str(tmp_path), fsync=False),
                        _RaisingSM(), transport)
        await node.start()
        try:
            res = await node.propose({"op": "BOOM"}, timeout=2.0)
            assert res["rejected"] is True and "boom" in res["error"]
            res2 = await node.propose({"op": "REGISTER_WORKER", "worker_id": "w"}, timeout=2.0)
            assert res2 == {"ok": True, "worker_id": "w"}
            assert node.last_applied == node.commit_index
            assert any(e["event"] == "apply_exception" for e in node.events)
        finally:
            await node.stop()

    asyncio.run(_run())


# --------------------------------------------------------------------- F2
def _align_and_compare_tasks():
    v = Versions()
    ds = Dataset(max_seqs=2)
    manifest = build_dag_manifest(v, ds, batch_size=2, mode="dynamic",
                                  aligner="biopython_pairwise",
                                  kinds=("extract_align", "compare", "aggregate"))
    align = next(t for t in manifest if t["kind"] == "extract_align"
                 and t["payload"]["serotype"] == "DENV-1")
    cmp_ = next(t for t in manifest if t["kind"] == "compare"
                and t["payload"].get("align_task_id") == align["task_id"])
    return ds, align, cmp_


@pytest.mark.parametrize("upstream", [None, {}, "dep_none", "dep_partial"])
def test_compare_refuses_to_run_without_aligned_input(upstream):
    ds, align, cmp_ = _align_and_compare_tasks()
    ctx = Ctx(SnapshotSource(), NullCache(), ds, worker="t")
    if upstream == "dep_none":
        upstream = {align["task_id"]: None}  # what an un-applied replica used to return
    elif upstream == "dep_partial":
        _, outs = execute_with_outputs(align, ctx)
        first = cmp_["payload"]["seq_ids"][0]
        upstream = {align["task_id"]: {"aligned_seqs": {first: outs["aligned_seqs"][first]}}}
    with pytest.raises(TransientError, match="refusing to fall back"):
        execute_with_outputs(cmp_, ctx, 1, upstream)


def test_compare_with_aligned_input_and_v1_compare_still_work():
    ds, align, cmp_ = _align_and_compare_tasks()
    ctx = Ctx(SnapshotSource(), NullCache(), ds, worker="t")
    _, outs = execute_with_outputs(align, ctx)
    rows, _ = execute_with_outputs(cmp_, ctx, 1, {align["task_id"]: outs})
    assert rows and all(r["kind"] == "compare" for r in rows)

    # v1 manifests (no extract_align stage) have no align_task_id and keep
    # comparing the extracted sequences directly.
    v1_cmp = json.loads(json.dumps(cmp_))
    v1_cmp["payload"].pop("align_task_id")
    v1_cmp["depends_on"] = []
    rows_v1, _ = execute_with_outputs(v1_cmp, ctx, 1, None)
    assert len(rows_v1) == len(rows)


def test_outputs_endpoint_is_leader_only_and_reports_unavailable():
    async def _run():
        async with LocalCluster(n_nodes=3) as cl:
            leader = await cl.wait_for_leader()
            url = leader.url
            st, _, _ = await http_request("POST", f"{url}/v2/runs", json_body={
                "run_id": "r1",
                "tasks": [{"task_id": "ea", "kind": "extract_align", "payload": {}},
                          {"task_id": "cmp", "kind": "compare", "payload": {},
                           "depends_on": ["ea"]}],
            }, timeout=5)
            assert st == 200

            st, _, _ = await http_request("GET", f"{url}/v2/tasks/nope/outputs", timeout=5)
            assert st == 404
            st, _, body = await http_request("GET", f"{url}/v2/tasks/ea/outputs", timeout=5)
            assert st == 409 and json.loads(body)["state"] == "pending"

            st, _, body = await http_request("POST", f"{url}/v2/claim",
                                             json_body={"worker": "w1"}, timeout=5)
            tok = json.loads(body)["claimed"][0]["token"]
            st, _, _ = await http_request("POST", f"{url}/v2/ack", json_body={
                "task_id": "ea", "worker": "w1", "token": tok,
                "outputs": {"aligned_seqs": {"s": "ACGT"}}}, timeout=5)
            assert st == 200

            st, _, body = await http_request("GET", f"{url}/v2/tasks/ea/outputs", timeout=5)
            assert st == 200
            assert json.loads(body)["outputs"] == {"aligned_seqs": {"s": "ACGT"}}

            # A follower must not answer from its local (possibly stale) state.
            follower = next(n for n in cl.alive_nodes() if n.node_id != leader.node_id)
            st, headers, _ = await http_request("GET", f"{follower.url}/v2/tasks/ea/outputs",
                                                timeout=5)
            assert st == 307
            assert headers.get("location", "").startswith(leader.url)

    asyncio.run(_run())


class _StubClient:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def get(self, path, **kwargs):
        return self.status, self.body


@pytest.mark.parametrize("status,body", [
    (409, {"error": "outputs_not_available"}),
    (503, {"error": "no_leader"}),
    (200, "not json"),
])
def test_worker_raises_transient_when_upstream_outputs_unavailable(status, body):
    w = NetworkWorker("w", ["http://127.0.0.1:1"], cfg={}, cache=NullCache(), dataset=Dataset(max_seqs=1))
    w.client = _StubClient(status, body)
    task = {"task_id": "c", "kind": "compare", "payload": {"align_task_id": "ea"},
            "depends_on": ["ea"]}
    with pytest.raises(TransientError):
        asyncio.run(w._fetch_upstream_outputs(task))
