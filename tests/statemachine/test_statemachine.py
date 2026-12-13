"""Unit and HTTP API tests for AuditStateMachine, LeaderScheduler, and ControlAPI."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from dsaudit.control import (
    AuditStateMachine,
    ControlAPI,
    ControlNodeServer,
    LeaderScheduler,
    TokenBucket,
)
from dsaudit.coordinator import results_checksum as v1_results_checksum
from dsaudit.net.http import AsyncHTTPServer, http_request
from dsaudit.store import Store


# ---------------------------------------------------------------------------
# Lightweight Mock Raft for Scheduler & ControlAPI tests
# ---------------------------------------------------------------------------
class MockNotLeaderError(Exception):
    def __init__(self, leader_id: str | None = None):
        super().__init__("not leader")
        self.leader_id = leader_id


class MockRaftNode:
    def __init__(
        self,
        node_id: str,
        sm: AuditStateMachine,
        role: str = "leader",
        term: int = 1,
        leader_id: str | None = None,
        now: float = 1000.0,
    ) -> None:
        self.node_id = node_id
        self.sm = sm
        self.role = role
        self.current_term = term
        self.leader_id = leader_id if leader_id is not None else (node_id if role == "leader" else None)
        self.commit_index = 0
        self.last_applied = 0
        self.events: list[dict[str, Any]] = [{"event": "init", "term": term, "role": role}]
        self._now = now
        self.read_index_calls = 0
        self.proposed_ops: list[str] = []

    def clock(self) -> float:
        return self._now

    def advance_clock(self, delta: float) -> None:
        self._now += delta

    def is_leader(self) -> bool:
        return self.role == "leader"

    def log_digest(self) -> str:
        return f"mock-digest-{self.commit_index}"

    async def propose(self, command: dict[str, Any]) -> dict[str, Any]:
        if not self.is_leader():
            raise MockNotLeaderError(self.leader_id)
        self.commit_index += 1
        self.last_applied = self.commit_index
        self.proposed_ops.append(str(command.get("op")))
        return self.sm.apply(command, index=self.commit_index, term=self.current_term)

    async def read_index(self) -> int:
        if not self.is_leader():
            raise MockNotLeaderError(self.leader_id)
        self.read_index_calls += 1
        return self.commit_index


# ---------------------------------------------------------------------------
# 1. Determinism across replicas
# ---------------------------------------------------------------------------
def test_determinism_two_replicas():
    sm1 = AuditStateMachine()
    sm2 = AuditStateMachine()

    log_entries = [
        (1, 1, {"op": "NOOP", "now": 100.0, "grace_s": 3.0}),
        (2, 1, {"op": "REGISTER_WORKER", "worker_id": "w1", "host": "host-a", "pid": 11, "now": 100.1}),
        (3, 1, {"op": "REGISTER_WORKER", "worker_id": "w2", "host": "host-b", "pid": 22, "now": 100.2}),
        (
            4,
            1,
            {
                "op": "SUBMIT",
                "run_id": "run-det",
                "versions": {"pipeline": "2.0", "parser": "1.0", "standard": "1.0"},
                "config": {"mode": "dynamic", "batch_size": 10},
                "now": 100.5,
                "tasks": [
                    {"task_id": "t1", "kind": "provenance", "payload": {"acc": "U88535.1"}, "priority": 1},
                    {"task_id": "t2", "kind": "compare", "payload": {"seq": "S1"}, "depends_on": ["t1"]},
                ],
            },
        ),
        (5, 1, {"op": "CLAIM", "worker": "w1", "n": 2, "partition": None, "now": 101.0, "lease_ms": 2000}),
        (
            6,
            1,
            {
                "op": "RENEW",
                "worker": "w1",
                "leases": [{"task_id": "t1", "token": [1, 1]}],
                "now": 102.0,
                "lease_ms": 2000,
            },
        ),
        (
            7,
            1,
            {
                "op": "ACK",
                "task_id": "t1",
                "worker": "w1",
                "token": [1, 1],
                "results": [{"key": "prov|occ1|v2", "kind": "provenance", "data": {"verdict": "OK"}, "trace": {"w": "w1"}}],
                "snapshots": [{"accession_version": "U88535.1", "sha256": "abc", "source_id": "snap", "retrieved_at": 101.5, "text": "GB"}],
                "log": {"kind": "provenance", "attempt": 1, "started": 101.0, "finished": 102.5},
                "outputs": {"meta": "ok"},
                "now": 102.5,
            },
        ),
        (8, 1, {"op": "CLAIM", "worker": "w2", "n": 1, "partition": None, "now": 103.0, "lease_ms": 2000}),
        (
            9,
            1,
            {
                "op": "ACK",
                "task_id": "t2",
                "worker": "w2",
                "token": [1, 2],
                "results": [{"key": "cmp|S1|U88535.1|v2", "kind": "compare", "data": {"dist": 3}, "trace": {"w": "w2"}}],
                "snapshots": [],
                "log": {"kind": "compare", "attempt": 1, "started": 103.0, "finished": 103.8},
                "now": 103.8,
            },
        ),
    ]

    for idx, term, cmd in log_entries:
        r1 = sm1.apply(cmd, index=idx, term=term)
        r2 = sm2.apply(cmd, index=idx, term=term)
        assert r1 == r2

    assert sm1.state_hash() == sm2.state_hash()
    assert sm1.results_checksum() == sm2.results_checksum()
    assert sm1.results_checksum() == v1_results_checksum(sm1.results_data())
    assert sm1.debug_dump() == sm2.debug_dump()


# ---------------------------------------------------------------------------
# 2. Submit idempotency, partitions, and priority
# ---------------------------------------------------------------------------
def test_submit_idempotency_partitions_and_priority():
    sm = AuditStateMachine()
    tasks = [
        {"task_id": "p0-low", "kind": "compare", "payload": {"i": 1}, "partition": 0, "priority": 5},
        {"task_id": "p0-high", "kind": "compare", "payload": {"i": 2}, "partition": 0, "priority": 1},
        {"task_id": "p1-only", "kind": "compare", "payload": {"i": 3}, "partition": 1, "priority": 0},
        {"task_id": "dyn-1", "kind": "compare", "payload": {"i": 4}, "partition": None, "priority": 2},
    ]
    r1 = sm.apply({"op": "SUBMIT", "run_id": "r1", "tasks": tasks, "now": 10.0}, 1, 1)
    assert r1 == {"inserted": 4, "total": 4, "run_id": "r1"}

    # Re-submit same tasks -> idempotent no-op
    r2 = sm.apply({"op": "SUBMIT", "run_id": "r1", "tasks": tasks, "now": 11.0}, 2, 1)
    assert r2 == {"inserted": 0, "total": 4, "run_id": "r1"}

    assert sm.remaining(partition=0) == 2
    assert sm.remaining(partition=1) == 1
    assert sm.remaining(partition=None) == 1

    c0 = sm.apply({"op": "CLAIM", "worker": "w0", "n": 1, "partition": 0, "now": 12.0, "lease_ms": 1000}, 3, 1)
    assert [t["task_id"] for t in c0["claimed"]] == ["p0-high"]

    cdyn = sm.apply({"op": "CLAIM", "worker": "wd", "n": 5, "partition": None, "now": 12.0, "lease_ms": 1000}, 4, 1)
    assert [t["task_id"] for t in cdyn["claimed"]] == ["dyn-1"]


# ---------------------------------------------------------------------------
# 3. Fencing on NACK / RENEW + late_ack + backoff + dead-letter
# ---------------------------------------------------------------------------
def test_fencing_nack_renew_and_late_ack():
    sm = AuditStateMachine()
    sm.apply(
        {
            "op": "SUBMIT",
            "run_id": "r-fence",
            "tasks": [{"task_id": "t1", "kind": "provenance", "payload": {"x": 1}}],
            "now": 100.0,
        },
        1,
        1,
    )

    # w1 claims with token [1, 1], lease expires at 101.0
    c1 = sm.apply({"op": "CLAIM", "worker": "w1", "n": 1, "partition": None, "now": 100.0, "lease_ms": 1000}, 2, 1)
    tok1 = c1["claimed"][0]["token"]
    assert tok1 == [1, 1]

    # Lease expires at 102.0
    exp = sm.apply({"op": "EXPIRE", "now": 102.0, "max_attempts": 4, "leader_term": 1, "grace_s": 3.0}, 3, 1)
    assert exp == {"expired": ["t1"], "failed": []}
    assert sm.expired_redeliveries == 1

    # w2 claims with token [1, 2], lease expires at 104.0
    c2 = sm.apply({"op": "CLAIM", "worker": "w2", "n": 1, "partition": None, "now": 102.0, "lease_ms": 2000}, 4, 1)
    tok2 = c2["claimed"][0]["token"]
    assert tok2 == [1, 2]

    # Stale RENEW from w1 must be REJECTED and must not alter w2's lease_expires
    ren_stale = sm.apply(
        {
            "op": "RENEW",
            "worker": "w1",
            "leases": [{"task_id": "t1", "token": tok1}],
            "now": 103.0,
            "lease_ms": 5000,
        },
        5,
        1,
    )
    assert ren_stale["renewed"] == []
    assert ren_stale["rejected"] == ["t1"]
    assert sm.rejected_renews == 1
    assert sm.tasks["t1"]["lease_expires"] == 104.0

    # Stale NACK from w1 must be REJECTED; task must remain claimed by w2!
    nack_stale = sm.apply(
        {
            "op": "NACK",
            "task_id": "t1",
            "worker": "w1",
            "token": tok1,
            "error": "network hiccup",
            "log": {"started": 100.0, "finished": 103.0},
            "max_attempts": 4,
            "permanent": False,
            "backoff_base": 0.1,
            "now": 103.0,
        },
        6,
        1,
    )
    assert nack_stale == {"applied": False, "reason": "stale_token"}
    assert sm.rejected_nacks == 1
    assert sm.tasks["t1"]["state"] == "claimed"
    assert sm.tasks["t1"]["claimed_by"] == "w2"
    assert sm.applied_stale_fences == 0

    # Valid ACK from w2 completes the task cleanly
    ack_w2 = sm.apply(
        {
            "op": "ACK",
            "task_id": "t1",
            "worker": "w2",
            "token": tok2,
            "results": [{"key": "k1", "kind": "provenance", "data": {"v": 42}, "trace": {"w": "w2"}}],
            "snapshots": [],
            "log": {"started": 102.0, "finished": 103.2},
            "now": 103.2,
        },
        7,
        1,
    )
    assert ack_w2 == {"ok": True, "late_ack": False, "released": []}
    assert sm.late_acks == 0

    # Late ACK from w1 with identical data is accepted, counted as late_ack, 0 conflicts
    ack_w1 = sm.apply(
        {
            "op": "ACK",
            "task_id": "t1",
            "worker": "w1",
            "token": tok1,
            "results": [{"key": "k1", "kind": "provenance", "data": {"v": 42}, "trace": {"w": "w1"}}],
            "snapshots": [],
            "log": {"started": 100.0, "finished": 103.5},
            "now": 103.5,
        },
        8,
        1,
    )
    assert ack_w1 == {"ok": True, "late_ack": True, "released": []}
    assert sm.late_acks == 1
    assert sm.results["k1"]["write_count"] == 2
    assert sm.results["k1"]["conflicts"] == 0

    # Conflicting rewrite is explicitly detected and counted
    sm.apply(
        {
            "op": "ACK",
            "task_id": "t1",
            "worker": "w1",
            "token": tok1,
            "results": [{"key": "k1", "kind": "provenance", "data": {"v": 999}, "trace": {"w": "w1"}}],
            "snapshots": [],
            "log": {"started": 100.0, "finished": 103.6},
            "now": 103.6,
        },
        9,
        1,
    )
    assert sm.results["k1"]["write_count"] == 3
    assert sm.results["k1"]["conflicts"] == 1
    assert sm.debug_dump()["applied_stale_fences"] == 0


def test_nack_backoff_and_dead_letter():
    sm = AuditStateMachine()
    sm.apply(
        {
            "op": "SUBMIT",
            "run_id": "r-nack",
            "tasks": [
                {"task_id": "t-retry", "kind": "provenance", "payload": {}},
                {"task_id": "t-perm", "kind": "provenance", "payload": {}},
            ],
            "now": 10.0,
        },
        1,
        1,
    )

    # Attempt 1 transient failure -> backoff 0.5s
    c1 = sm.apply({"op": "CLAIM", "worker": "w1", "n": 2, "partition": None, "now": 10.0, "lease_ms": 2000}, 2, 1)
    t_retry_tok = c1["claimed"][0]["token"]
    t_perm_tok = c1["claimed"][1]["token"]

    n1 = sm.apply(
        {
            "op": "NACK",
            "task_id": "t-retry",
            "worker": "w1",
            "token": t_retry_tok,
            "error": "temp timeout",
            "log": {"started": 10.0, "finished": 10.2},
            "max_attempts": 2,
            "permanent": False,
            "backoff_base": 0.5,
            "now": 10.2,
        },
        3,
        1,
    )
    assert n1 == {"applied": True, "state": "pending"}
    assert sm.tasks["t-retry"]["available_at"] == pytest.approx(10.7)

    # Permanent error -> immediate dead-letter on attempt 1
    n_perm = sm.apply(
        {
            "op": "NACK",
            "task_id": "t-perm",
            "worker": "w1",
            "token": t_perm_tok,
            "error": "corrupt input",
            "log": {"started": 10.0, "finished": 10.2},
            "max_attempts": 4,
            "permanent": True,
            "backoff_base": 0.5,
            "now": 10.2,
        },
        4,
        1,
    )
    assert n_perm == {"applied": True, "state": "failed"}

    # Cannot claim t-retry before available_at=10.7
    c_early = sm.apply({"op": "CLAIM", "worker": "w1", "n": 1, "partition": None, "now": 10.5, "lease_ms": 2000}, 5, 1)
    assert c_early["claimed"] == []

    # Claim at 10.8 -> attempt 2, then NACK hits max_attempts=2 -> dead-lettered
    c2 = sm.apply({"op": "CLAIM", "worker": "w1", "n": 1, "partition": None, "now": 10.8, "lease_ms": 2000}, 6, 1)
    tok2 = c2["claimed"][0]["token"]
    n2 = sm.apply(
        {
            "op": "NACK",
            "task_id": "t-retry",
            "worker": "w1",
            "token": tok2,
            "error": "still failing",
            "log": {"started": 10.8, "finished": 11.0},
            "max_attempts": 2,
            "permanent": False,
            "backoff_base": 0.5,
            "now": 11.0,
        },
        7,
        1,
    )
    assert n2 == {"applied": True, "state": "failed"}
    assert len(sm.failed_tasks()) == 2
    assert sm.remaining() == 0


# ---------------------------------------------------------------------------
# 4. Atomic ACK + 2-stage DAG release (extract_align -> compare -> aggregate)
# ---------------------------------------------------------------------------
def test_atomic_ack_two_stage_dag_release():
    sm = AuditStateMachine()
    tasks = [
        {"task_id": "ea-1", "kind": "extract_align", "payload": {"batch": 1}},
        {"task_id": "ea-2", "kind": "extract_align", "payload": {"batch": 2}},
        {"task_id": "cmp-1", "kind": "compare", "payload": {"batch": 1}, "depends_on": ["ea-1"]},
        {"task_id": "cmp-2", "kind": "compare", "payload": {"batch": 2}, "depends_on": ["ea-2"]},
        {"task_id": "agg-1", "kind": "aggregate", "payload": {}, "depends_on": ["cmp-1", "cmp-2"]},
    ]
    sm.apply({"op": "SUBMIT", "run_id": "dag-run", "tasks": tasks, "now": 1.0}, 1, 1)
    assert sm.counts() == {"blocked": 3, "pending": 2, "claimed": 0, "done": 0, "failed": 0, "total": 5}

    # Claim both extract_align tasks
    c1 = sm.apply({"op": "CLAIM", "worker": "w1", "n": 5, "partition": None, "now": 2.0, "lease_ms": 5000}, 2, 1)
    assert [t["task_id"] for t in c1["claimed"]] == ["ea-1", "ea-2"]

    # ACK ea-1 with aligned outputs -> releases ONLY cmp-1
    a1 = sm.apply(
        {
            "op": "ACK",
            "task_id": "ea-1",
            "worker": "w1",
            "token": c1["claimed"][0]["token"],
            "results": [],
            "snapshots": [],
            "log": {"started": 2.0, "finished": 3.0},
            "outputs": {"S1": "ATGCCC"},
            "now": 3.0,
        },
        3,
        1,
    )
    assert a1["released"] == ["cmp-1"]
    assert sm.get_outputs("ea-1") == {"S1": "ATGCCC"}
    assert sm.tasks["cmp-1"]["state"] == "pending"
    assert sm.tasks["cmp-2"]["state"] == "blocked"
    assert sm.tasks["agg-1"]["state"] == "blocked"

    # ACK ea-2 -> releases cmp-2
    a2 = sm.apply(
        {
            "op": "ACK",
            "task_id": "ea-2",
            "worker": "w1",
            "token": c1["claimed"][1]["token"],
            "results": [],
            "snapshots": [],
            "log": {"started": 2.0, "finished": 3.5},
            "outputs": {"S2": "ATGGGG"},
            "now": 3.5,
        },
        4,
        1,
    )
    assert a2["released"] == ["cmp-2"]

    # Claim cmp-1 and cmp-2
    c2 = sm.apply({"op": "CLAIM", "worker": "w2", "n": 5, "partition": None, "now": 4.0, "lease_ms": 5000}, 5, 1)
    assert [t["task_id"] for t in c2["claimed"]] == ["cmp-1", "cmp-2"]

    # ACK cmp-1 -> agg-1 must STILL be blocked waiting on cmp-2
    a3 = sm.apply(
        {
            "op": "ACK",
            "task_id": "cmp-1",
            "worker": "w2",
            "token": c2["claimed"][0]["token"],
            "results": [{"key": "cmp|1", "kind": "compare", "data": {"d": 1}, "trace": {}}],
            "snapshots": [],
            "log": {"started": 4.0, "finished": 4.5},
            "now": 4.5,
        },
        6,
        1,
    )
    assert a3["released"] == []
    assert sm.tasks["agg-1"]["state"] == "blocked"

    # ACK cmp-2 -> agg-1 is released atomically!
    a4 = sm.apply(
        {
            "op": "ACK",
            "task_id": "cmp-2",
            "worker": "w2",
            "token": c2["claimed"][1]["token"],
            "results": [{"key": "cmp|2", "kind": "compare", "data": {"d": 2}, "trace": {}}],
            "snapshots": [],
            "log": {"started": 4.0, "finished": 4.8},
            "now": 4.8,
        },
        7,
        1,
    )
    assert a4["released"] == ["agg-1"]
    assert sm.tasks["agg-1"]["state"] == "pending"

    # Claim and ACK aggregate
    c3 = sm.apply({"op": "CLAIM", "worker": "w1", "n": 1, "partition": None, "now": 5.0, "lease_ms": 5000}, 8, 1)
    assert [t["task_id"] for t in c3["claimed"]] == ["agg-1"]
    sm.apply(
        {
            "op": "ACK",
            "task_id": "agg-1",
            "worker": "w1",
            "token": c3["claimed"][0]["token"],
            "results": [{"key": "agg|run", "kind": "aggregate", "data": {"total": 2}, "trace": {}}],
            "snapshots": [],
            "log": {"started": 5.0, "finished": 5.2},
            "now": 5.2,
        },
        9,
        1,
    )
    assert sm.counts() == {"blocked": 0, "pending": 0, "claimed": 0, "done": 5, "failed": 0, "total": 5}
    assert sm.remaining() == 0


# ---------------------------------------------------------------------------
# 5. Post-failover lease grace period
# ---------------------------------------------------------------------------
def test_post_failover_lease_grace_period():
    sm = AuditStateMachine()
    sm.apply(
        {
            "op": "SUBMIT",
            "run_id": "r-grace",
            "tasks": [
                {"task_id": "old-term-task", "kind": "compare", "payload": {}},
                {"task_id": "new-term-task", "kind": "compare", "payload": {}},
            ],
            "now": 100.0,
        },
        1,
        1,
    )

    # Term 1 leader grants lease expiring at 102.0
    sm.apply({"op": "CLAIM", "worker": "w1", "n": 1, "partition": None, "now": 100.0, "lease_ms": 2000}, 2, 1)
    assert sm.tasks["old-term-task"]["lease_term"] == 1
    assert sm.tasks["old-term-task"]["lease_expires"] == 102.0

    # Leader failover to Term 2 at t=102.5 (old-term lease looks expired on new leader's clock!)
    sm.apply({"op": "NOOP", "now": 102.5, "grace_s": 3.0}, 3, 2)

    # Term 2 also grants a lease on new-term-task expiring at 103.5
    sm.apply({"op": "CLAIM", "worker": "w2", "n": 1, "partition": None, "now": 102.5, "lease_ms": 1000}, 4, 2)

    # At t=104.0: within grace window [102.5, 105.5) for old-term leases,
    # BUT new-term-task (term == 2) MUST expire immediately!
    exp1 = sm.apply({"op": "EXPIRE", "now": 104.0, "max_attempts": 4, "leader_term": 2, "grace_s": 3.0}, 5, 2)
    assert exp1["expired"] == ["new-term-task"]
    assert sm.tasks["old-term-task"]["state"] == "claimed"

    # At t=105.6: grace window has elapsed -> old-term-task now expires cleanly!
    exp2 = sm.apply({"op": "EXPIRE", "now": 105.6, "max_attempts": 4, "leader_term": 2, "grace_s": 3.0}, 6, 2)
    assert exp2["expired"] == ["old-term-task"]
    assert sm.tasks["old-term-task"]["state"] == "pending"
    assert sm.expired_redeliveries == 2


# ---------------------------------------------------------------------------
# 6. Snapshot / Restore hash equivalence & SQLite materialization
# ---------------------------------------------------------------------------
def test_snapshot_restore_and_sqlite_materialization(tmp_path):
    sm1 = AuditStateMachine()
    sm1.apply({"op": "REGISTER_WORKER", "worker_id": "w1", "host": "h1", "pid": 42, "now": 1.0}, 1, 1)
    sm1.apply(
        {
            "op": "SUBMIT",
            "run_id": "snap-run",
            "versions": {"pipeline": "2.0"},
            "config": {"workers": 2},
            "tasks": [
                {"task_id": "t1", "kind": "provenance", "payload": {"acc": "AF161266.1"}},
                {"task_id": "t2", "kind": "provenance", "payload": {"acc": "BAD"}},
            ],
            "now": 1.0,
        },
        2,
        1,
    )
    c = sm1.apply({"op": "CLAIM", "worker": "w1", "n": 2, "partition": None, "now": 2.0, "lease_ms": 3000}, 3, 1)
    sm1.apply(
        {
            "op": "ACK",
            "task_id": "t1",
            "worker": "w1",
            "token": c["claimed"][0]["token"],
            "results": [{"key": "prov|1", "kind": "provenance", "data": {"ok": True}, "trace": {"w": "w1"}}],
            "snapshots": [{"accession_version": "AF161266.1", "sha256": "deadbeef", "source_id": "snap", "retrieved_at": 2.1, "text": "LOCUS"}],
            "log": {"kind": "provenance", "attempt": 1, "started": 2.0, "finished": 2.5},
            "outputs": {"k": "v"},
            "now": 2.5,
        },
        4,
        1,
    )
    sm1.apply(
        {
            "op": "NACK",
            "task_id": "t2",
            "worker": "w1",
            "token": c["claimed"][1]["token"],
            "error": "permanent failure",
            "log": {"kind": "provenance", "attempt": 1, "started": 2.0, "finished": 2.6},
            "max_attempts": 4,
            "permanent": True,
            "backoff_base": 0.05,
            "now": 2.6,
        },
        5,
        1,
    )

    snap = sm1.snapshot()
    sm2 = AuditStateMachine()
    sm2.restore(snap)

    assert sm2.state_hash() == sm1.state_hash()
    assert sm2.results_checksum() == sm1.results_checksum()
    assert sm2.debug_dump() == sm1.debug_dump()
    assert sm2.get_outputs("t1") == {"k": "v"}

    # Materialize to v1 SQLite schema and verify full backward compatibility with Store
    db_path = str(tmp_path / "materialized.db")
    sm2.materialize_sqlite(db_path)

    store = Store(db_path)
    try:
        assert store.counts()["done"] == 1
        assert store.counts()["failed"] == 1
        assert store.results_data() == sm2.results_data()
        assert v1_results_checksum(store.results_data()) == sm2.results_checksum()
        assert len(store.failed_tasks()) == 1
        assert store.get_meta("config")["workers"] == 2
        snap_count = store.db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
        assert snap_count == 1
        worker_rows = store.db.execute("SELECT * FROM workers").fetchall()
        assert len(worker_rows) == 1
        assert worker_rows[0]["worker_id"] == "w1"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 7. Locality-aware claiming & Backup leases (straggler mitigation)
# ---------------------------------------------------------------------------
def test_locality_aware_claiming():
    sm = AuditStateMachine()
    sm.apply(
        {
            "op": "SUBMIT",
            "run_id": "loc-run",
            "tasks": [
                {"task_id": "t1", "kind": "compare", "payload": {}, "locality_key": "shard-a"},
                {"task_id": "t2", "kind": "compare", "payload": {}, "locality_key": "shard-b"},
                {"task_id": "t3", "kind": "compare", "payload": {}, "locality_key": "shard-c"},
            ],
            "now": 1.0,
        },
        1,
        1,
    )
    c = sm.apply(
        {
            "op": "CLAIM",
            "worker": "w-host-c",
            "n": 1,
            "partition": None,
            "now": 2.0,
            "lease_ms": 3000,
            "preferred_keys": ["shard-c"],
        },
        2,
        1,
    )
    assert [t["task_id"] for t in c["claimed"]] == ["t3"]


def test_backup_lease_straggler_mitigation():
    sm = AuditStateMachine()
    sm.apply(
        {
            "op": "SUBMIT",
            "run_id": "bk-run",
            "tasks": [{"task_id": "slow-1", "kind": "extract_align", "payload": {}}],
            "now": 10.0,
        },
        1,
        1,
    )
    c1 = sm.apply({"op": "CLAIM", "worker": "w-slow", "n": 1, "partition": None, "now": 10.0, "lease_ms": 5000}, 2, 1)
    tok_primary = c1["claimed"][0]["token"]

    bk = sm.apply(
        {"op": "ISSUE_BACKUP", "task_id": "slow-1", "worker": "w-fast", "now": 12.0, "lease_ms": 5000},
        3,
        1,
    )
    assert bk["issued"] is True
    tok_backup = bk["token"]
    assert tok_backup != tok_primary
    assert sm.backup_leases_issued == 1

    # Backup worker can renew its own backup lease
    ren = sm.apply(
        {
            "op": "RENEW",
            "worker": "w-fast",
            "leases": [{"task_id": "slow-1", "token": tok_backup}],
            "now": 13.0,
            "lease_ms": 5000,
        },
        4,
        1,
    )
    assert ren["renewed"] == ["slow-1"]
    assert ren["rejected"] == []

    # Backup worker NACK is fenced (cannot disrupt primary worker)
    nack_bk = sm.apply(
        {
            "op": "NACK",
            "task_id": "slow-1",
            "worker": "w-fast",
            "token": tok_backup,
            "error": "oops",
            "log": {"started": 12.0, "finished": 13.1},
            "max_attempts": 4,
            "permanent": False,
            "backoff_base": 0.1,
            "now": 13.1,
        },
        5,
        1,
    )
    assert nack_bk["applied"] is False

    # Backup worker finishes FIRST -> wins with late_ack=False
    ack_fast = sm.apply(
        {
            "op": "ACK",
            "task_id": "slow-1",
            "worker": "w-fast",
            "token": tok_backup,
            "results": [{"key": "ea|1", "kind": "extract_align", "data": {"aln": "ACGT"}, "trace": {"w": "w-fast"}}],
            "snapshots": [],
            "log": {"started": 12.0, "finished": 13.5},
            "now": 13.5,
        },
        6,
        1,
    )
    assert ack_fast == {"ok": True, "late_ack": False, "released": []}

    # Primary worker finishes SECOND -> accepted as late_ack=True, 0 conflicts
    ack_slow = sm.apply(
        {
            "op": "ACK",
            "task_id": "slow-1",
            "worker": "w-slow",
            "token": tok_primary,
            "results": [{"key": "ea|1", "kind": "extract_align", "data": {"aln": "ACGT"}, "trace": {"w": "w-slow"}}],
            "snapshots": [],
            "log": {"started": 10.0, "finished": 14.0},
            "now": 14.0,
        },
        7,
        1,
    )
    assert ack_slow == {"ok": True, "late_ack": True, "released": []}
    assert sm.late_acks == 1
    assert sm.results["ea|1"]["conflicts"] == 0


# ---------------------------------------------------------------------------
# 8. TokenBucket & LeaderScheduler
# ---------------------------------------------------------------------------
def test_token_bucket_and_leader_scheduler():
    async def run():
        bucket = TokenBucket(rate=50.0, capacity=2.0)
        w1 = await bucket.acquire()
        w2 = await bucket.acquire()
        w3 = await bucket.acquire()
        assert w1 == 0.0
        assert w2 == 0.0
        assert w3 > 0.0

        sm = AuditStateMachine()
        raft = MockRaftNode("ctl-1", sm, role="leader", term=1, now=500.0)
        sched = LeaderScheduler(raft, sm, expire_interval_s=0.03, grace_s=3.0, max_attempts=3)
        await sched.start()
        try:
            await raft.propose(
                {
                    "op": "SUBMIT",
                    "run_id": "sched-run",
                    "tasks": [{"task_id": "t1", "kind": "provenance", "payload": {}}],
                    "now": raft.clock(),
                }
            )
            await raft.propose(
                {
                    "op": "CLAIM",
                    "worker": "w1",
                    "n": 1,
                    "partition": None,
                    "now": raft.clock(),
                    "lease_ms": 1000,
                }
            )
            assert sm.tasks["t1"]["state"] == "claimed"

            # Advance leader clock past lease expiry (simulating time or clock skew)
            raft.advance_clock(2.0)
            await asyncio.sleep(0.12)
            assert sm.tasks["t1"]["state"] == "pending"
            assert sm.expired_redeliveries == 1
        finally:
            await sched.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 9. ControlAPI HTTP tests (307 redirects, 503, ReadIndex, DAG lifecycle, dashboard)
# ---------------------------------------------------------------------------
def test_control_api_http_redirects_readindex_and_lifecycle():
    async def run():
        # Leader server
        sm_leader = AuditStateMachine()
        raft_leader = MockRaftNode("ctl-1", sm_leader, role="leader", term=2, now=2000.0)
        sched_leader = LeaderScheduler(raft_leader, sm_leader, ncbi_rate=100.0)
        srv_leader = AsyncHTTPServer()
        port_leader = await srv_leader.start("127.0.0.1", 0)
        url_leader = f"http://127.0.0.1:{port_leader}"

        # Follower server pointing to leader
        sm_follower = AuditStateMachine()
        raft_follower = MockRaftNode("ctl-2", sm_follower, role="follower", term=2, leader_id="ctl-1", now=2000.0)
        srv_follower = AsyncHTTPServer()
        port_follower = await srv_follower.start("127.0.0.1", 0)
        url_follower = f"http://127.0.0.1:{port_follower}"

        peer_urls = {"ctl-1": url_leader, "ctl-2": url_follower}
        api_leader = ControlAPI(raft_leader, sm_leader, sched_leader, peer_urls, cache_nodes=["redis://cache-a:6379"])
        api_follower = ControlAPI(raft_follower, sm_follower, None, peer_urls, cache_nodes=["redis://cache-a:6379"])
        api_leader.mount_routes(srv_leader)
        api_follower.mount_routes(srv_follower)

        try:
            # --- Follower 307 redirect on write ---
            st, hdrs, body = await http_request(
                "POST",
                f"{url_follower}/v2/runs",
                json_body={"run_id": "r1", "tasks": []},
            )
            assert st == 307
            assert hdrs["location"] == f"{url_leader}/v2/runs"
            err_json = json.loads(body.decode("utf-8"))
            assert err_json["error"] == "not_leader"
            assert err_json["leader_id"] == "ctl-1"
            assert err_json["leader_url"] == url_leader

            # --- Follower 307 redirect on linearizable GET /v2/status ---
            st, hdrs, _ = await http_request("GET", f"{url_follower}/v2/status")
            assert st == 307
            assert hdrs["location"] == f"{url_leader}/v2/status"

            # --- Follower allows stale status & local debug state ---
            st, _, body = await http_request("GET", f"{url_follower}/v2/status?stale=1")
            assert st == 200
            stale_data = json.loads(body.decode("utf-8"))
            assert stale_data["role"] == "follower"
            assert stale_data["leader_id"] == "ctl-1"
            assert raft_follower.read_index_calls == 0

            st, _, body = await http_request("GET", f"{url_follower}/v2/debug/state")
            assert st == 200
            dbg = json.loads(body.decode("utf-8"))
            assert dbg["node_id"] == "ctl-2"
            assert dbg["applied_stale_fences"] == 0

            # --- Follower returns 503 when leader_id is unknown ---
            raft_follower.leader_id = None
            st, _, body = await http_request("POST", f"{url_follower}/v2/claim", json_body={"worker": "w1"})
            assert st == 503
            assert json.loads(body.decode("utf-8"))["error"] == "no_leader"

            # --- Leader full lifecycle ---
            st, _, body = await http_request(
                "POST",
                f"{url_leader}/v2/workers/register",
                json_body={"worker_id": "w1", "host": "host-1", "pid": 123},
            )
            assert st == 200

            st, _, body = await http_request(
                "POST",
                f"{url_leader}/v2/runs",
                json_body={
                    "run_id": "run-http",
                    "versions": {"pipeline": "2.0"},
                    "tasks": [
                        {"task_id": "ea1", "kind": "extract_align", "payload": {"b": 1}},
                        {"task_id": "cmp1", "kind": "compare", "payload": {"b": 1}, "depends_on": ["ea1"]},
                    ],
                },
            )
            assert st == 200
            sub = json.loads(body.decode("utf-8"))
            assert sub == {"run_id": "run-http", "inserted": 2, "total": 2}

            # Linearizable status uses ReadIndex
            st, _, body = await http_request("GET", f"{url_leader}/v2/status")
            assert st == 200
            assert raft_leader.read_index_calls == 1
            st_data = json.loads(body.decode("utf-8"))
            assert st_data["counts"]["pending"] == 1
            assert st_data["counts"]["blocked"] == 1
            assert st_data["cache_nodes"] == ["redis://cache-a:6379"]

            # Claim ea1
            st, _, body = await http_request(
                "POST",
                f"{url_leader}/v2/claim",
                json_body={"worker": "w1", "n": 2, "lease_ms": 3000},
            )
            assert st == 200
            cl = json.loads(body.decode("utf-8"))
            assert len(cl["claimed"]) == 1
            tok_ea1 = cl["claimed"][0]["token"]

            # Renew ea1
            st, _, body = await http_request(
                "POST",
                f"{url_leader}/v2/renew",
                json_body={"worker": "w1", "leases": [{"task_id": "ea1", "token": tok_ea1}], "lease_ms": 3000},
            )
            assert st == 200
            assert json.loads(body.decode("utf-8"))["renewed"] == ["ea1"]

            # ACK ea1 with outputs -> releases cmp1
            st, _, body = await http_request(
                "POST",
                f"{url_leader}/v2/ack",
                json_body={
                    "task_id": "ea1",
                    "worker": "w1",
                    "token": tok_ea1,
                    "results": [],
                    "snapshots": [],
                    "log": {"started": 2000.0, "finished": 2000.5},
                    "outputs": {"seq1": "ATGC"},
                },
            )
            assert st == 200
            ack_res = json.loads(body.decode("utf-8"))
            assert ack_res == {"ok": True, "late_ack": False, "released": ["cmp1"]}

            # Fetch outputs for ea1
            st, _, body = await http_request("GET", f"{url_leader}/v2/tasks/ea1/outputs")
            assert st == 200
            assert json.loads(body.decode("utf-8")) == {"task_id": "ea1", "outputs": {"seq1": "ATGC"}}

            # Claim cmp1, test stale NACK rejected, then ACK cmp1
            st, _, body = await http_request(
                "POST",
                f"{url_leader}/v2/claim",
                json_body={"worker": "w1", "n": 1, "lease_ms": 3000},
            )
            tok_cmp1 = json.loads(body.decode("utf-8"))["claimed"][0]["token"]

            st, _, body = await http_request(
                "POST",
                f"{url_leader}/v2/nack",
                json_body={"task_id": "cmp1", "worker": "w-old", "token": [1, 999], "error": "stale"},
            )
            assert st == 200
            assert json.loads(body.decode("utf-8")) == {"applied": False, "reason": "stale_token"}

            st, _, body = await http_request(
                "POST",
                f"{url_leader}/v2/ack",
                json_body={
                    "task_id": "cmp1",
                    "worker": "w1",
                    "token": tok_cmp1,
                    "results": [{"key": "cmp|seq1|v2", "kind": "compare", "data": {"mismatch": 0}, "trace": {"w": "w1"}}],
                    "snapshots": [],
                    "log": {"started": 2000.6, "finished": 2000.9},
                },
            )
            assert st == 200

            # Run status & results (both invoke ReadIndex; so does the
            # earlier GET /v2/tasks/ea1/outputs since audit fix F2)
            st, _, body = await http_request("GET", f"{url_leader}/v2/runs/run-http/status")
            assert st == 200
            rs = json.loads(body.decode("utf-8"))
            assert rs["status"] == "complete"
            assert rs["counts"]["done"] == 2
            assert raft_leader.read_index_calls == 3

            st, _, body = await http_request("GET", f"{url_leader}/v2/runs/run-http/results")
            assert st == 200
            rr = json.loads(body.decode("utf-8"))
            assert rr["n_results"] == 1
            assert rr["checksum"] == v1_results_checksum(rr["results"])
            assert raft_leader.read_index_calls == 4

            # NCBI permit
            st, _, body = await http_request("POST", f"{url_leader}/v2/ncbi/permit", json_body={})
            assert st == 200
            assert json.loads(body.decode("utf-8"))["granted"] is True

            # Dashboard HTML route
            st, hdrs, body = await http_request("GET", f"{url_leader}/")
            assert st == 200
            assert "text/html" in hdrs.get("content-type", "")
            html = body.decode("utf-8")
            assert "dsaudit v2" in html
            assert "/v2/status?stale=1" in html
            # The dashboard draws live throughput on a canvas (it used to plot
            # the Raft term and commit index on `raftCanvas`).
            assert "rateCanvas" in html
        finally:
            await srv_leader.stop()
            await srv_follower.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 10. ControlNodeServer end-to-end single-node smoke test with real RaftNode
# ---------------------------------------------------------------------------
def test_control_node_server_single_node_smoke(tmp_path):
    async def run():
        node = ControlNodeServer(
            node_id="ctl-single",
            host="127.0.0.1",
            port=0,
            peers={},
            data_dir=str(tmp_path / "ctl-single"),
            raft_kwargs={"fsync": False},
            scheduler_kwargs={"expire_interval_s": 0.05},
            cache_nodes=["redis://127.0.0.1:6379"],
        )
        await node.start()
        try:
            assert node.port > 0
            assert node.url == f"http://127.0.0.1:{node.port}"

            # Submit, claim, ack over HTTP through real RaftNode
            st, _, body = await http_request(
                "POST",
                f"{node.url}/v2/runs",
                json_body={
                    "run_id": "smoke-1",
                    "tasks": [{"task_id": "s1", "kind": "provenance", "payload": {"a": 1}}],
                },
            )
            assert st == 200
            assert json.loads(body.decode("utf-8"))["inserted"] == 1

            st, _, body = await http_request(
                "POST",
                f"{node.url}/v2/claim",
                json_body={"worker": "w1", "n": 1, "lease_ms": 3000},
            )
            assert st == 200
            tok = json.loads(body.decode("utf-8"))["claimed"][0]["token"]

            st, _, body = await http_request(
                "POST",
                f"{node.url}/v2/ack",
                json_body={
                    "task_id": "s1",
                    "worker": "w1",
                    "token": tok,
                    "results": [{"key": "k|s1", "kind": "provenance", "data": {"ok": 1}, "trace": {}}],
                    "snapshots": [],
                    "log": {"started": 1.0, "finished": 1.2},
                },
            )
            assert st == 200
            assert json.loads(body.decode("utf-8"))["ok"] is True

            st, _, body = await http_request("GET", f"{node.url}/v2/status")
            assert st == 200
            status = json.loads(body.decode("utf-8"))
            assert status["role"] == "leader"
            assert status["counts"]["done"] == 1

            dbg = node.debug_state()
            assert dbg["node_id"] == "ctl-single"
            assert dbg["results_count"] == 1
            assert dbg["applied_stale_fences"] == 0
            assert dbg["state_hash"] == node.sm.state_hash()
        finally:
            await node.stop()

    asyncio.run(run())
