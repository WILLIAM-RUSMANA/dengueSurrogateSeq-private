"""Comprehensive test suite for dsaudit.raft (Ongaro & Ousterhout 2014).

Covers:
- PersistentLog (meta.json, WAL framing/CRC32, truncation, snapshots, term_at)
- Single-node fast path
- 3-node and 5-node leader election & Invariant I5 (election safety)
- Log replication, Invariant I4 (log matching), and group commit batching
- Raft §5.4.2 Figure 8 commit rule
- Leader crash & re-election; partitioned old leader cannot commit and steps down on heal
- 2-of-3 quorum loss (CP behavior) and clean recovery on restart
- Disk crash recovery (meta + WAL replay)
- Corrupt WAL CRC detection (`CorruptLogError`) and `truncate_corrupt=True` catch-up
- Snapshot compaction & `InstallSnapshot` RPC to a lagging follower
- Linearizable `ReadIndex` on active leader vs `NotLeaderError` on deposed partitioned leader
- Real TCP `HttpTransport` 3-node cluster smoke test
- `PySyncObjConsensus` graceful ImportError fallback
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from dsaudit.net.http import AsyncHTTPServer
from dsaudit.raft import (
    CorruptLogError,
    FaultFilter,
    HttpTransport,
    InMemoryTransport,
    LogEntry,
    NotLeaderError,
    PersistentLog,
    PySyncObjConsensus,
    RaftConfig,
    RaftNode,
)


# ---------------------------------------------------------------------------
# Deterministic KV state machine used across Raft tests
# ---------------------------------------------------------------------------
class KVStateMachine:
    """Minimal deterministic key-value state machine satisfying the Raft protocol."""

    def __init__(self) -> None:
        self.kv: dict[str, Any] = {}
        self.applied: list[tuple[int, int, Any]] = []

    def apply(self, command: dict[str, Any], index: int, term: int) -> Any:
        self.applied.append((index, term, command))
        op = command.get("op")
        if op == "NOOP":
            return {"ok": True, "op": "NOOP", "index": index, "term": term}
        if op == "SET":
            k = str(command["k"])
            v = command["v"]
            self.kv[k] = v
            return {"ok": True, "k": k, "v": v, "index": index}
        if op == "INC":
            k = str(command["k"])
            delta = int(command.get("delta", 1))
            self.kv[k] = int(self.kv.get(k, 0)) + delta
            return {"ok": True, "k": k, "v": self.kv[k], "index": index}
        if op == "DEL":
            k = str(command["k"])
            existed = k in self.kv
            self.kv.pop(k, None)
            return {"ok": True, "k": k, "deleted": existed, "index": index}
        return {"ok": True, "index": index}

    def snapshot(self) -> bytes:
        return json.dumps(self.kv, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def restore(self, data: bytes) -> None:
        self.kv = json.loads(data.decode("utf-8"))

    def state_hash(self) -> str:
        return hashlib.sha256(self.snapshot()).hexdigest()


# ---------------------------------------------------------------------------
# Cluster helpers
# ---------------------------------------------------------------------------
def _make_inmem_cluster(
    tmp_path: Path,
    n: int = 3,
    *,
    fsync: bool = False,
    snapshot_threshold: int = 10000,
    group_commit_max_batch: int = 64,
    group_commit_wait_ms: float = 2.0,
    election_min_ms: int = 60,
    election_max_ms: int = 120,
    heartbeat_ms: int = 20,
    seed: int = 42,
    fault_filter: FaultFilter | None = None,
) -> tuple[dict[str, RaftNode], dict[str, KVStateMachine], InMemoryTransport, FaultFilter]:
    ff = fault_filter if fault_filter is not None else FaultFilter(seed=seed)
    transport = InMemoryTransport(fault_filter=ff)
    node_ids = [f"n{i}" for i in range(1, n + 1)]
    urls = {nid: f"http://127.0.0.1:{9000 + i}" for i, nid in enumerate(node_ids, start=1)}

    nodes: dict[str, RaftNode] = {}
    sms: dict[str, KVStateMachine] = {}
    for nid in node_ids:
        peers = {k: v for k, v in urls.items() if k != nid}
        cfg = RaftConfig(
            node_id=nid,
            self_url=urls[nid],
            peers=peers,
            data_dir=str(tmp_path / nid),
            election_timeout_min_ms=election_min_ms,
            election_timeout_max_ms=election_max_ms,
            heartbeat_ms=heartbeat_ms,
            group_commit_max_batch=group_commit_max_batch,
            group_commit_wait_ms=group_commit_wait_ms,
            snapshot_threshold=snapshot_threshold,
            fsync=fsync,
            seed=seed,
        )
        sm = KVStateMachine()
        node = RaftNode(cfg, sm, transport)
        transport.register(nid, node)
        nodes[nid] = node
        sms[nid] = sm
    return nodes, sms, transport, ff


async def _wait_for_leader(
    nodes: dict[str, RaftNode],
    *,
    exclude: set[str] | None = None,
    min_term: int = 1,
    timeout: float = 5.0,
) -> RaftNode:
    exclude = exclude or set()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        leaders = [
            n
            for nid, n in nodes.items()
            if nid not in exclude and n.is_leader() and n.current_term >= min_term
        ]
        if len(leaders) == 1:
            return leaders[0]
        await asyncio.sleep(0.015)
    roles = {nid: (n.role, n.current_term) for nid, n in nodes.items()}
    raise AssertionError(f"Timed out waiting for leader (exclude={exclude}, roles={roles})")


async def _wait_until(predicate, timeout: float = 5.0, desc: str = "condition") -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.015)
    raise AssertionError(f"Timed out waiting for {desc}")


def _assert_election_safety_i5(nodes: dict[str, RaftNode]) -> None:
    """Invariant I5: at most one leader elected per term across all node event logs."""
    leader_by_term: dict[int, str] = {}
    for node in nodes.values():
        for ev in node.events:
            if ev.get("event") == "leader_elected":
                term = int(ev["term"])
                nid = str(ev["node_id"])
                if term in leader_by_term:
                    assert leader_by_term[term] == nid, (
                        f"I5 VIOLATION: term {term} had leaders {leader_by_term[term]} and {nid}"
                    )
                else:
                    leader_by_term[term] = nid


# ---------------------------------------------------------------------------
# 1. PersistentLog unit tests
# ---------------------------------------------------------------------------
def test_persistent_log_basics_snapshot_and_term_at(tmp_path: Path):
    log = PersistentLog(tmp_path / "wal", fsync=True)
    assert log.current_term == 0
    assert log.voted_for is None
    assert log.last_index == 0
    assert log.last_term == 0
    assert log.term_at(0) == 0

    log.set_meta(3, "n1")
    log.append(
        [
            LogEntry(1, 1, {"op": "SET", "k": "a", "v": 1}),
            LogEntry(2, 2, {"op": "SET", "k": "b", "v": 2}),
            LogEntry(3, 3, {"op": "SET", "k": "c", "v": 3}),
        ]
    )
    assert log.last_index == 3
    assert log.last_term == 3
    assert log.term_at(2) == 2
    assert log.entry_at(2).command == {"op": "SET", "k": "b", "v": 2}
    assert [e.index for e in log.entries_from(2)] == [2, 3]

    # Truncate and verify reload
    log.truncate_from(3)
    assert log.last_index == 2
    assert log.entry_at(3) is None

    reopened = PersistentLog(tmp_path / "wal", fsync=True)
    assert reopened.current_term == 3
    assert reopened.voted_for == "n1"
    assert reopened.last_index == 2
    assert reopened.term_at(2) == 2

    # Save snapshot at index 2 (term 2) and verify term_at(snapshot_index) == snapshot_term
    reopened.append([LogEntry(3, 3, {"op": "SET", "k": "d", "v": 4})])
    reopened.save_snapshot(2, 2, b'{"a":1,"b":2}')
    assert reopened.snapshot_index == 2
    assert reopened.snapshot_term == 2
    assert reopened.term_at(0) == 0
    assert reopened.term_at(2) == 2
    assert reopened.entry_at(2) is None
    assert reopened.entry_at(3).command == {"op": "SET", "k": "d", "v": 4}
    assert reopened.load_snapshot() == (2, 2, b'{"a":1,"b":2}')

    reopened2 = PersistentLog(tmp_path / "wal", fsync=True)
    assert reopened2.snapshot_index == 2
    assert reopened2.snapshot_term == 2
    assert reopened2.term_at(2) == 2
    assert reopened2.last_index == 3
    assert reopened2.load_snapshot() == (2, 2, b'{"a":1,"b":2}')


# ---------------------------------------------------------------------------
# 2. Single-node fast path
# ---------------------------------------------------------------------------
def test_single_node_mode_immediate_leader_and_recovery(tmp_path: Path):
    async def run():
        d = tmp_path / "solo"
        tr = InMemoryTransport()
        sm1 = KVStateMachine()
        cfg = RaftConfig(node_id="solo", self_url="http://127.0.0.1:9100", peers={}, data_dir=str(d), fsync=True)
        n1 = RaftNode(cfg, sm1, tr)
        await n1.start()
        try:
            assert n1.is_leader()
            assert n1.leader_url() == "http://127.0.0.1:9100"
            res = await n1.propose({"op": "SET", "k": "hello", "v": "world"})
            assert res["ok"] is True
            ridx = await n1.read_index()
            assert ridx >= 2
            assert sm1.kv == {"hello": "world"}
        finally:
            await n1.stop()

        # Restart single node from disk and verify full state replay
        sm2 = KVStateMachine()
        n2 = RaftNode(cfg, sm2, tr)
        await n2.start()
        try:
            assert n2.is_leader()
            assert sm2.kv == {"hello": "world"}
        finally:
            await n2.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 3. 3-node and 5-node election + I5 election safety
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("cluster_size", [3, 5])
def test_election_and_i5_safety(tmp_path: Path, cluster_size: int):
    async def run():
        nodes, sms, _tr, _ff = _make_inmem_cluster(tmp_path, n=cluster_size, seed=100 + cluster_size)
        for n in nodes.values():
            await n.start()
        try:
            leader = await _wait_for_leader(nodes)
            assert leader.is_leader()
            assert leader.current_term >= 1
            assert any(ev["event"] == "leader_elected" for ev in leader.events)
            ev = [e for e in leader.events if e["event"] == "leader_elected"][-1]
            assert set(["node_id", "term", "ts", "election_ms", "rounds"]).issubset(ev.keys())

            # Followers must recognize the leader and reject proposals with NotLeaderError + hint
            followers = [n for n in nodes.values() if n.node_id != leader.node_id]
            await _wait_until(
                lambda: all(f.leader_id == leader.node_id for f in followers),
                desc="followers recognize leader",
            )
            with pytest.raises(NotLeaderError) as exc_info:
                await followers[0].propose({"op": "SET", "k": "x", "v": 1})
            assert exc_info.value.leader_id == leader.node_id
            assert exc_info.value.leader_url == leader.config.self_url

            _assert_election_safety_i5(nodes)
        finally:
            for n in nodes.values():
                await n.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 4. Replication + I4 log matching + group commit batching
# ---------------------------------------------------------------------------
def test_replication_i4_log_matching_and_group_commit(tmp_path: Path):
    async def run():
        nodes, sms, _tr, _ff = _make_inmem_cluster(
            tmp_path,
            n=3,
            group_commit_max_batch=64,
            group_commit_wait_ms=10.0,
            seed=201,
        )
        for n in nodes.values():
            await n.start()
        try:
            leader = await _wait_for_leader(nodes)

            # Wait for initial NOOP commit
            await leader.read_index()

            # Fire 30 concurrent proposals -> must coalesce into far fewer WAL batches
            coros = [
                leader.propose({"op": "SET", "k": f"k{i}", "v": i})
                for i in range(30)
            ]
            results = await asyncio.gather(*coros)
            assert len(results) == 30
            assert all(r["ok"] for r in results)

            # Verify group commit coalesced multiple proposals into batches
            assert leader.group_commit_entries == 30
            assert leader.group_commit_batches < 30
            assert len(leader.commit_latencies_ms) == 30
            assert leader.rpc_bytes_sent > 0

            # Wait for all replicas to catch up
            target_commit = leader.commit_index
            await _wait_until(
                lambda: all(n.last_applied >= target_commit for n in nodes.values()),
                desc="all nodes apply committed entries",
            )

            # Invariant I4: identical committed log digest & state hash across every node
            digests = {n.log.committed_digest(target_commit) for n in nodes.values()}
            hashes = {sm.state_hash() for sm in sms.values()}
            assert len(digests) == 1, f"I4 digest mismatch: {digests}"
            assert len(hashes) == 1, f"I4 state hash mismatch: {hashes}"
            for sm in sms.values():
                assert len(sm.kv) == 30
                assert sm.kv["k29"] == 29

            _assert_election_safety_i5(nodes)
        finally:
            for n in nodes.values():
                await n.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 5. Raft §5.4.2 Figure 8 commit rule test
# ---------------------------------------------------------------------------
def test_raft_figure8_old_term_entry_not_committed_until_current_term(tmp_path: Path):
    """Prove Raft §5.4.2: replicating an old-term entry onto a majority under a
    new-term leader MUST NOT advance commit_index until a current-term entry
    is replicated on a majority.
    """
    async def run():
        # Pre-populate persistent logs matching Ongaro & Ousterhout Figure 8(c):
        # - n1 (term 4): [(1, t=1), (2, t=2)]
        # - n2 (term 2): [(1, t=1)]
        # - n3 (term 3): [(1, t=1), (2, t=3)]  (isolated during this step)
        log1 = PersistentLog(tmp_path / "n1", fsync=False)
        log1.set_meta(4, "n1")
        log1.append(
            [
                LogEntry(1, 1, {"op": "SET", "k": "init", "v": 1}),
                LogEntry(2, 2, {"op": "SET", "k": "fig8", "v": "old_term_2"}),
            ]
        )

        log2 = PersistentLog(tmp_path / "n2", fsync=False)
        log2.set_meta(2, "n1")
        log2.append([LogEntry(1, 1, {"op": "SET", "k": "init", "v": 1})])

        log3 = PersistentLog(tmp_path / "n3", fsync=False)
        log3.set_meta(3, "n3")
        log3.append(
            [
                LogEntry(1, 1, {"op": "SET", "k": "init", "v": 1}),
                LogEntry(2, 3, {"op": "SET", "k": "fig8", "v": "other_term_3"}),
            ]
        )

        ff = FaultFilter(seed=8)
        ff.isolate("n3")  # n3 unreachable while n1 replicates to n2
        nodes, sms, _tr, _ff = _make_inmem_cluster(
            tmp_path,
            n=3,
            election_min_ms=5000,  # suppress spontaneous elections while constructing Fig 8
            election_max_ms=6000,
            heartbeat_ms=20,
            fault_filter=ff,
        )

        n1, n2, n3 = nodes["n1"], nodes["n2"], nodes["n3"]
        # Disable auto-NOOP on n1 so we can inspect commit_index BEFORE any term-4 entry exists
        n1._auto_noop = False

        await n1.start()
        await n2.start()
        await n3.start()
        try:
            # Promote n1 directly to leader in term 4 (having won votes in term 4)
            n1.role = "candidate"
            n1._become_leader(4)
            # Trigger replication of entry (2, term=2) to n2
            n1.next_index["n2"] = 2
            n1._wake_replicators()

            # Wait until n2 has replicated index 2 (term=2) from n1
            await _wait_until(
                lambda: n1.match_index.get("n2", 0) >= 2 and n2.log.last_index == 2,
                desc="n2 replicates old-term entry index 2",
            )
            # Give a couple extra heartbeat ticks to make sure commit_index stays frozen
            await asyncio.sleep(0.08)

            # CRITICAL §5.4.2 ASSERTION:
            # Majority ({n1, n2}) holds (index=2, term=2), yet n1 is in term 4.
            # commit_index MUST remain < 2 (specifically 0) and "fig8" MUST NOT be applied!
            assert n2.log.term_at(2) == 2
            assert n1.match_index["n2"] == 2
            assert n1.commit_index < 2, (
                f"§5.4.2 VIOLATION: old-term entry at index 2 committed prematurely "
                f"(commit_index={n1.commit_index})"
            )
            assert "fig8" not in sms["n1"].kv

            # Now append and replicate a CURRENT-TERM (term 4) entry at index 3!
            res = await n1.propose({"op": "SET", "k": "curr", "v": "term_4"})
            assert res["ok"] is True

            # Once term-4 entry at index 3 commits, BOTH index 2 and index 3 commit safely!
            assert n1.commit_index == 3
            assert n1.last_applied == 3
            assert sms["n1"].kv["fig8"] == "old_term_2"
            assert sms["n1"].kv["curr"] == "term_4"

            # Heal n3: n3's conflicting (2, term=3) must be truncated and replaced by (2, t=2), (3, t=4)
            ff.heal()
            await _wait_until(
                lambda: n3.last_applied == 3 and sms["n3"].state_hash() == sms["n1"].state_hash(),
                desc="n3 overwrites conflicting term-3 entry and converges",
            )
            assert n3.log.term_at(2) == 2
            assert n3.log.term_at(3) == 4
            assert sms["n3"].kv == sms["n1"].kv
        finally:
            for n in nodes.values():
                await n.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 6. Leader crash & re-election; partitioned old leader steps down on heal
# ---------------------------------------------------------------------------
def test_leader_crash_reelection_and_partitioned_old_leader(tmp_path: Path):
    async def run():
        nodes, sms, _tr, ff = _make_inmem_cluster(tmp_path, n=3, seed=303)
        for n in nodes.values():
            await n.start()
        try:
            leader1 = await _wait_for_leader(nodes)
            await leader1.propose({"op": "SET", "k": "phase", "v": 1})

            # Part A: Partition the old leader from the majority
            old_id = leader1.node_id
            old_term = leader1.current_term
            ff.isolate(old_id)

            # Majority must elect a new leader in a higher term
            leader2 = await _wait_for_leader(nodes, exclude={old_id}, min_term=old_term + 1)
            assert leader2.node_id != old_id
            assert leader2.current_term > old_term

            # Partitioned old leader CANNOT commit writes
            with pytest.raises((TimeoutError, NotLeaderError)):
                await leader1.propose({"op": "SET", "k": "stale", "v": 999}, timeout=0.25)

            # New leader commits cleanly on the majority
            await leader2.propose({"op": "SET", "k": "phase", "v": 2})

            # Heal partition -> old leader must step down, discard uncommitted entry, and converge
            ff.heal()
            await _wait_until(
                lambda: not leader1.is_leader()
                and leader1.leader_id == leader2.node_id
                and sms[old_id].kv.get("phase") == 2,
                desc="old leader steps down and converges after heal",
            )
            assert "stale" not in sms[old_id].kv
            assert sms[old_id].state_hash() == sms[leader2.node_id].state_hash()

            # Part B: Hard-crash (stop) leader2 and verify re-election among remaining 2 nodes
            crashed_id = leader2.node_id
            crashed_term = leader2.current_term
            await leader2.stop()

            leader3 = await _wait_for_leader(nodes, exclude={crashed_id}, min_term=crashed_term + 1)
            await leader3.propose({"op": "SET", "k": "phase", "v": 3})
            assert sms[leader3.node_id].kv["phase"] == 3

            _assert_election_safety_i5(nodes)
        finally:
            for n in nodes.values():
                await n.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 7. 2-of-3 quorum loss halts writes (CP) and resumes cleanly on restart
# ---------------------------------------------------------------------------
def test_quorum_loss_halts_writes_and_resumes_on_restart(tmp_path: Path):
    async def run():
        nodes, sms, transport, _ff = _make_inmem_cluster(tmp_path, n=3, fsync=True, seed=404)
        for n in nodes.values():
            await n.start()
        try:
            leader = await _wait_for_leader(nodes)
            await leader.propose({"op": "SET", "k": "durable", "v": "before_loss"})
            await _wait_until(
                lambda: all(sm.kv.get("durable") == "before_loss" for sm in sms.values()),
                desc="all 3 nodes commit initial value",
            )

            # Stop 2 of 3 nodes (leaving only the former leader alive)
            followers = [nid for nid in nodes if nid != leader.node_id]
            for fid in followers:
                await nodes[fid].stop()

            # Remaining 1-of-3 node MUST NOT commit writes (CP behavior)
            with pytest.raises((TimeoutError, NotLeaderError)):
                await leader.propose({"op": "SET", "k": "blocked", "v": 1}, timeout=0.3)

            # Restart one stopped node from its persistent data_dir -> restores 2-of-3 quorum
            restarted_id = followers[0]
            old_cfg = nodes[restarted_id].config
            new_sm = KVStateMachine()
            restarted = RaftNode(old_cfg, new_sm, transport)
            transport.register(restarted_id, restarted)
            nodes[restarted_id] = restarted
            sms[restarted_id] = new_sm
            await restarted.start()

            active_leader = await _wait_for_leader(nodes, exclude={followers[1]})
            await active_leader.propose({"op": "SET", "k": "resumed", "v": "after_quorum"})

            await _wait_until(
                lambda: sms[restarted_id].kv.get("resumed") == "after_quorum"
                and sms[restarted_id].kv.get("durable") == "before_loss",
                desc="restarted node replays old state and applies new write",
            )
            assert sms[restarted_id].kv["durable"] == "before_loss"
            assert sms[restarted_id].kv["resumed"] == "after_quorum"
        finally:
            for n in nodes.values():
                await n.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 8. Disk crash recovery (meta + WAL replay)
# ---------------------------------------------------------------------------
def test_disk_crash_recovery_meta_and_wal_replay(tmp_path: Path):
    async def run():
        nodes, sms, transport, _ff = _make_inmem_cluster(tmp_path, n=3, fsync=True, seed=505)
        for n in nodes.values():
            await n.start()
        try:
            leader = await _wait_for_leader(nodes)
            for i in range(10):
                await leader.propose({"op": "SET", "k": f"item_{i}", "v": i * 10})

            target_commit = leader.commit_index
            await _wait_until(
                lambda: all(n.last_applied >= target_commit for n in nodes.values()),
                desc="all nodes apply 10 items",
            )
            expected_kv = dict(sms[leader.node_id].kv)
            expected_hash = sms[leader.node_id].state_hash()
            saved_configs = {nid: n.config for nid, n in nodes.items()}
            saved_terms = {nid: n.current_term for nid, n in nodes.items()}
        finally:
            for n in nodes.values():
                await n.stop()

        # Reconstruct entire 3-node cluster strictly from disk (fresh state machines)
        tr2 = InMemoryTransport()
        nodes2: dict[str, RaftNode] = {}
        sms2: dict[str, KVStateMachine] = {}
        for nid, cfg in saved_configs.items():
            sm = KVStateMachine()
            node = RaftNode(cfg, sm, tr2)
            assert node.current_term == saved_terms[nid]
            assert node.log.last_index >= 10
            tr2.register(nid, node)
            nodes2[nid] = node
            sms2[nid] = sm
            await node.start()
        try:
            leader2 = await _wait_for_leader(nodes2)
            await leader2.read_index()
            await _wait_until(
                lambda: all(sm.state_hash() == expected_hash for sm in sms2.values()),
                desc="all recovered nodes replay WAL to exact pre-crash state",
            )
            for sm in sms2.values():
                assert sm.kv == expected_kv
        finally:
            for n in nodes2.values():
                await n.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 9. Corrupt WAL record CRC detection & truncate_corrupt=True catch-up
# ---------------------------------------------------------------------------
def test_corrupt_wal_crc_detection_and_truncate_catchup(tmp_path: Path):
    async def run():
        nodes, sms, transport, _ff = _make_inmem_cluster(tmp_path, n=3, fsync=True, seed=606)
        for n in nodes.values():
            await n.start()
        try:
            leader = await _wait_for_leader(nodes)
            for i in range(8):
                await leader.propose({"op": "SET", "k": f"c{i}", "v": i})

            target_commit = leader.commit_index
            await _wait_until(
                lambda: all(n.last_applied >= target_commit for n in nodes.values()),
                desc="all nodes replicate 8 entries",
            )
            expected_hash = sms[leader.node_id].state_hash()

            # Stop one follower and flip a byte inside the last WAL record on disk
            victim_id = [nid for nid in nodes if nid != leader.node_id][0]
            victim = nodes[victim_id]
            victim_dir = Path(victim.config.data_dir)
            await victim.stop()

            wal_path = victim_dir / "raft.log"
            raw = bytearray(wal_path.read_bytes())
            assert len(raw) > 20
            raw[-3] ^= 0xFF  # corrupt payload byte -> CRC32 mismatch
            wal_path.write_bytes(bytes(raw))

            # Default mode (truncate_corrupt=False) MUST raise CorruptLogError
            with pytest.raises(CorruptLogError):
                PersistentLog(victim_dir, fsync=True, truncate_corrupt=False)

            # With truncate_corrupt=True, node truncates corrupt tail and catches up from leader!
            repair_cfg = RaftConfig(
                node_id=victim_id,
                self_url=victim.config.self_url,
                peers=dict(victim.config.peers),
                data_dir=str(victim_dir),
                election_timeout_min_ms=60,
                election_timeout_max_ms=120,
                heartbeat_ms=20,
                fsync=True,
                truncate_corrupt=True,
                seed=606,
            )
            repaired_sm = KVStateMachine()
            repaired = RaftNode(repair_cfg, repaired_sm, transport)
            assert repaired.log.truncated_bytes > 0
            transport.register(victim_id, repaired)
            nodes[victim_id] = repaired
            sms[victim_id] = repaired_sm
            await repaired.start()

            await _wait_until(
                lambda: repaired.last_applied >= target_commit
                and repaired_sm.state_hash() == expected_hash,
                desc="truncated follower catches up from leader",
            )
            assert repaired_sm.kv == sms[leader.node_id].kv
        finally:
            for n in nodes.values():
                await n.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 10. Snapshot compaction + InstallSnapshot to a lagging follower
# ---------------------------------------------------------------------------
def test_snapshot_compaction_and_install_snapshot_to_lagging_follower(tmp_path: Path):
    async def run():
        nodes, sms, _tr, ff = _make_inmem_cluster(
            tmp_path,
            n=3,
            fsync=True,
            snapshot_threshold=15,
            seed=707,
        )
        for n in nodes.values():
            await n.start()
        try:
            leader = await _wait_for_leader(nodes)
            await leader.propose({"op": "SET", "k": "base", "v": 0})

            # Isolate one follower so it falls far behind while leader compacts its log
            laggard_id = [nid for nid in nodes if nid != leader.node_id][0]
            ff.isolate(laggard_id)

            for i in range(1, 35):
                await leader.propose({"op": "SET", "k": f"s{i}", "v": i})

            # Leader must have auto-compacted past snapshot_threshold
            assert leader.log.snapshot_index >= 15
            assert leader.log.term_at(leader.log.snapshot_index) == leader.log.snapshot_term
            assert (Path(leader.config.data_dir) / "snapshot.bin").exists()

            # Heal laggard: leader's next_index[laggard] <= snapshot_index -> InstallSnapshot!
            ff.heal()
            target_commit = leader.commit_index
            await _wait_until(
                lambda: nodes[laggard_id].last_applied >= target_commit
                and sms[laggard_id].state_hash() == sms[leader.node_id].state_hash(),
                desc="lagging follower catches up via InstallSnapshot",
            )
            assert nodes[laggard_id].log.snapshot_index >= 15
            assert sms[laggard_id].kv == sms[leader.node_id].kv
            assert len(sms[laggard_id].kv) == 35
        finally:
            for n in nodes.values():
                await n.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 11. ReadIndex on active leader vs NotLeaderError on partitioned deposed leader
# ---------------------------------------------------------------------------
def test_read_index_active_vs_partitioned_deposed_leader(tmp_path: Path):
    async def run():
        nodes, _sms, _tr, ff = _make_inmem_cluster(tmp_path, n=3, seed=808)
        for n in nodes.values():
            await n.start()
        try:
            leader = await _wait_for_leader(nodes)
            await leader.propose({"op": "SET", "k": "r", "v": 1})

            # Active leader ReadIndex succeeds and returns committed index
            ridx = await leader.read_index(timeout=2.0)
            assert ridx >= leader.commit_index

            # Partition the leader so it is deposed by the majority
            old_id = leader.node_id
            old_term = leader.current_term
            ff.isolate(old_id)
            new_leader = await _wait_for_leader(nodes, exclude={old_id}, min_term=old_term + 1)

            # Old leader still thinks it is leader until healed, yet ReadIndex MUST fail with NotLeaderError!
            with pytest.raises(NotLeaderError):
                await leader.read_index(timeout=0.35)

            # New leader ReadIndex succeeds
            new_ridx = await new_leader.read_index(timeout=2.0)
            assert new_ridx >= new_leader.commit_index
        finally:
            for n in nodes.values():
                await n.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 12. Real TCP HttpTransport 3-node cluster smoke test
# ---------------------------------------------------------------------------
def test_http_transport_three_node_tcp_cluster(tmp_path: Path):
    async def run():
        servers = {f"n{i}": AsyncHTTPServer() for i in range(1, 4)}
        ports: dict[str, int] = {}
        urls: dict[str, str] = {}
        for nid, srv in servers.items():
            port = await srv.start("127.0.0.1", 0)
            ports[nid] = port
            urls[nid] = f"http://127.0.0.1:{port}"

        ff = FaultFilter(seed=909)
        nodes: dict[str, RaftNode] = {}
        sms: dict[str, KVStateMachine] = {}
        for nid in servers:
            peers = {k: v for k, v in urls.items() if k != nid}
            transport = HttpTransport(node_id=nid, peers=peers, fault_filter=ff, timeout=1.0)
            cfg = RaftConfig(
                node_id=nid,
                self_url=urls[nid],
                peers=peers,
                data_dir=str(tmp_path / nid),
                election_timeout_min_ms=120,
                election_timeout_max_ms=240,
                heartbeat_ms=40,
                snapshot_threshold=1000,
                fsync=False,
                seed=909,
            )
            sm = KVStateMachine()
            node = RaftNode(cfg, sm, transport)
            HttpTransport.mount_routes(servers[nid], node)
            nodes[nid] = node
            sms[nid] = sm

        try:
            for n in nodes.values():
                await n.start()

            leader = await _wait_for_leader(nodes, timeout=6.0)
            results = await asyncio.gather(
                *[leader.propose({"op": "SET", "k": f"tcp_{i}", "v": i}) for i in range(10)]
            )
            assert all(r["ok"] for r in results)

            ridx = await leader.read_index(timeout=3.0)
            assert ridx >= leader.commit_index
            assert leader.rpc_bytes_sent > 0

            target_commit = leader.commit_index
            await _wait_until(
                lambda: all(n.last_applied >= target_commit for n in nodes.values()),
                timeout=6.0,
                desc="all TCP nodes apply committed entries",
            )
            hashes = {sm.state_hash() for sm in sms.values()}
            assert len(hashes) == 1
            for sm in sms.values():
                assert len(sm.kv) == 10
                assert sm.kv["tcp_9"] == 9

            st = leader.status()
            assert st["role"] == "leader"
            assert st["node_id"] == leader.node_id
            _assert_election_safety_i5(nodes)
        finally:
            for n in nodes.values():
                await n.stop()
            for srv in servers.values():
                await srv.stop()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 13. FaultFilter netem/pause & PySyncObjConsensus fallback
# ---------------------------------------------------------------------------
def test_fault_filter_and_pysyncobj_adapter():
    ff = FaultFilter(seed=1)
    assert not ff.should_drop("n1", "n2")
    assert ff.get_delay_s("n1", "n2") == 0.0

    ff.partition({"n1"}, {"n2", "n3"})
    assert ff.should_drop("n1", "n2")
    assert ff.should_drop("n3", "n1")
    assert not ff.should_drop("n2", "n3")

    ff.pause("n2")
    assert ff.should_drop("n2", "n3")
    ff.resume("n2")
    assert not ff.should_drop("n2", "n3")

    ff.heal()
    assert not ff.should_drop("n1", "n2")

    ff.set_netem(delay_ms=25.0, loss_prob=1.0, seed=7)
    assert ff.get_delay_s("n1", "n2") == pytest.approx(0.025)
    assert ff.should_drop("n1", "n2")

    # PySyncObj is not installed in the test environment -> graceful ImportError
    with pytest.raises(ImportError, match="pysyncobj"):
        PySyncObjConsensus(RaftConfig(node_id="n1"), KVStateMachine())
