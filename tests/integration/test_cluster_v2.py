"""End-to-end 3-node TCP cluster integration tests and fault matrix (distributed_proj.md §7.4–§7.5).

Every test runs real TCP ``ControlNodeServer`` instances on ephemeral loopback
ports (``127.0.0.1:0``) with ``NetworkWorker``s, ``ShardedCache``,
``FaultInjector``, and verifies scientific parity (Config A SHA-256) plus
automated invariants I1–I7 via ``check_invariants()``.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from dsaudit.bench_v2 import LocalCluster, MutableClock, RunHandle
from dsaudit.cache import MemoryShard, NullCache, ShardedCache
from dsaudit.chaos.checker import check_invariants
from dsaudit.chaos.faults import FaultInjector
from dsaudit.config import Versions
from dsaudit.coordinator import results_checksum
from dsaudit.net.http import HTTPClientError, http_request
from dsaudit.raft.log import CorruptLogError
from dsaudit.raft.rpc import FaultFilter
from dsaudit.source import SnapshotSource
from dsaudit.tasks import Ctx, Dataset, build_dag_manifest, run_sequential_v2
from dsaudit.worker_v2 import ControlClient


_SEQ_CACHE: dict[tuple, tuple[Versions, Dataset, list[dict[str, Any]], str]] = {}


def _seq_reference(
    max_seqs: int = 8,
    batch_size: int = 4,
    mode: str = "dynamic",
    workers: int = 3,
    include_extract_align: bool = True,
    include_aggregate: bool = True,
) -> tuple[Versions, Dataset, list[dict[str, Any]], str]:
    key = (max_seqs, batch_size, mode, workers, include_extract_align, include_aggregate)
    if key in _SEQ_CACHE:
        versions, ds, tasks, sha = _SEQ_CACHE[key]
        return versions, ds, [dict(t) for t in tasks], sha
    versions = Versions()
    ds = Dataset(max_seqs=max_seqs)
    tasks = build_dag_manifest(
        versions,
        ds,
        batch_size=batch_size,
        mode=mode,
        workers=workers,
        include_extract_align=include_extract_align,
        include_aggregate=include_aggregate,
    )
    ctx = Ctx(SnapshotSource(), NullCache(), ds, worker="seq-A")
    seq_results, _ = run_sequential_v2(tasks, ctx)
    sha = results_checksum(seq_results)
    _SEQ_CACHE[key] = (versions, ds, tasks, sha)
    return versions, ds, [dict(t) for t in tasks], sha


# ------------------------------------------------------------------ 1. E2E DAG
def test_e2e_3node_dag_parity_and_invariants(tmp_path):
    """Full 5-kind DAG on 3-node TCP Raft cluster == Config A SHA-256 & I1–I7 pass."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=8, batch_size=4, mode="dynamic", workers=3
        )
        kinds_present = {t["kind"] for t in tasks}
        assert kinds_present == {
            "provenance",
            "reference_profile",
            "extract_align",
            "compare",
            "aggregate",
        }

        async with LocalCluster(n_nodes=3, data_root=tmp_path / "c1") as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                cache=NullCache(),
                lease_s=1.2,
                dataset=ds,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"prefetch": 2},
            )

        assert not res["timed_out"]
        assert res["counts"]["done"] == len(tasks)
        assert res["counts"]["failed"] == 0
        assert res["results_checksum"] == seq_sha
        assert res["conflicts"] == 0
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# -------------------------------------------------------- 2. Configs B, B-rr, C, D, F
def test_configs_b_brr_c_d_f_parity(tmp_path):
    """Configs B, B-rr, C, D (sharded+SF), and F (1-node) all match Config A & I1–I7."""

    async def _run():
        versions, ds, _base, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="sequential", workers=1
        )

        matrix = [
            ("B", "static", 3, False),
            ("B-rr", "static_rr", 3, False),
            ("C", "dynamic", 3, False),
            ("D", "dynamic", 3, True),
            ("F", "dynamic", 1, False),
        ]

        for label, mode, n_nodes, use_cache in matrix:
            tasks = build_dag_manifest(
                versions, ds, batch_size=2, mode=mode, workers=3
            )
            if use_cache:
                shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
                cache: Any = ShardedCache(shards, vnodes=128, singleflight=True)
            else:
                cache = NullCache()

            async with LocalCluster(
                n_nodes=n_nodes, data_root=tmp_path / f"cfg_{label}"
            ) as cluster:
                res = await cluster.submit_and_run(
                    tasks,
                    workers=3,
                    mode=mode,
                    cache=cache,
                    lease_s=1.2,
                    dataset=ds,
                    reference_checksum=seq_sha,
                    versions=versions,
                    worker_cfg_extra={"prefetch": 2},
                )

            assert res["results_checksum"] == seq_sha, f"Config {label} parity mismatch"
            assert res["invariant_report"].all_passed, (
                f"Config {label} invariant failure: {res['invariants']['failures']}"
            )
            if use_cache:
                assert res["cache_hits"] > 0

    asyncio.run(_run())


# --------------------------------------------------------- 3. Fault: worker kill
def test_fault_worker_kill(tmp_path):
    """Killing one worker mid-run redelivers via lease expiry with parity == A & I1–I7."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        injector = FaultInjector(mode="local", seed=101)

        async def _hook(h: RunHandle):
            active = await h.wait_worker_active(0, timeout=10.0)
            assert active, "worker 0 never claimed a task before kill"
            await injector.kill_worker(h.worker_tasks[0])
            h.meta["killed"] = "w0"

        async with LocalCluster(
            n_nodes=3,
            data_root=tmp_path / "wkill",
            scheduler_kwargs={"expire_interval_s": 0.08, "grace_s": 0.6},
        ) as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                lease_s=0.6,
                dataset=ds,
                fault_hook=_hook,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"task_delay_s": 0.02, "prefetch": 2},
            )

        assert res["results_checksum"] == seq_sha
        assert res["counts"]["done"] == len(tasks)
        assert res["expired_redeliveries"] >= 1
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# ---------------------------------------------- 4. Fault: worker pause -> late ACK
def test_fault_worker_pause_late_ack(tmp_path):
    """Pausing a worker > 1.5*L triggers redelivery, late_ack >= 1, conflicts == 0, I1–I7."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        injector = FaultInjector(mode="local", seed=301)
        lease_s = 0.6

        async def _hook(h: RunHandle):
            active = await h.wait_worker_active(0, timeout=10.0)
            assert active, "worker 0 never held a lease before pause"
            await injector.pause_worker(h.pause_events[0], duration_s=1.8 * lease_s)
            h.meta["paused"] = True

        async with LocalCluster(
            n_nodes=3,
            data_root=tmp_path / "wpause",
            scheduler_kwargs={"expire_interval_s": 0.07, "grace_s": 0.5},
        ) as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                lease_s=lease_s,
                dataset=ds,
                fault_hook=_hook,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"task_delay_s": 0.02},
            )

        assert res["results_checksum"] == seq_sha
        assert res["late_acks"] >= 1, f"expected late_ack >= 1, got {res['late_acks']}"
        assert res["conflicts"] == 0
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# --------------------------------------------------------- 5. Fault: follower kill
def test_fault_follower_kill(tmp_path):
    """Stopping one follower mid-run completes uninterrupted with parity == A & I1–I7."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        injector = FaultInjector(mode="local", seed=401)

        async def _hook(h: RunHandle):
            await h.wait_progress(min_done=max(2, len(tasks) // 4), timeout=10.0)
            flw = h.cluster.followers()
            assert flw, "expected at least one follower"
            await injector.kill_node(flw[0])
            h.meta["killed_follower"] = flw[0].node_id

        async with LocalCluster(n_nodes=3, data_root=tmp_path / "fkill") as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                lease_s=1.0,
                dataset=ds,
                fault_hook=_hook,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"task_delay_s": 0.015, "prefetch": 2},
            )

        assert res["fault_meta"].get("killed_follower") is not None
        assert res["results_checksum"] == seq_sha
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# --------------------------------------------------- 6. Fault: leader kill mid-run
def test_fault_leader_kill_mid_run(tmp_path):
    """Killing active Raft leader mid-run triggers failover, zero ACK loss (I7), parity == A."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        injector = FaultInjector(mode="local", seed=501)

        async def _hook(h: RunHandle):
            await h.wait_progress(min_done=max(2, len(tasks) // 4), timeout=10.0)
            old_leader = h.cluster.leader_node()
            assert old_leader is not None
            old_id = old_leader.node_id
            old_term = old_leader.raft.current_term
            await injector.kill_node(old_leader)
            new_leader = await h.cluster.wait_for_leader(
                timeout=10.0, exclude_ids={old_id}, min_term=old_term + 1
            )
            h.meta["old_leader"] = old_id
            h.meta["new_leader"] = new_leader.node_id
            h.meta["new_term"] = new_leader.raft.current_term

        async with LocalCluster(
            n_nodes=3,
            data_root=tmp_path / "lkill",
            scheduler_kwargs={"expire_interval_s": 0.08, "grace_s": 0.8},
        ) as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                lease_s=1.0,
                dataset=ds,
                fault_hook=_hook,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"task_delay_s": 0.015, "prefetch": 2},
            )

        assert res["fault_meta"]["new_leader"] != res["fault_meta"]["old_leader"]
        assert res["results_checksum"] == seq_sha
        assert res["invariants"]["checks"]["I7"]["passed"]
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# ----------------------------------------- 7. Fault: leader partition & fencing
def test_fault_leader_partition_and_fencing(tmp_path):
    """Isolating leader elects new majority leader; stale NACK/RENEW rejected (I6); heal converges."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        fault_filter = FaultFilter(seed=601)
        injector = FaultInjector(mode="local", seed=601)

        async def _hook(h: RunHandle):
            await h.wait_progress(min_done=max(2, len(tasks) // 5), timeout=10.0)
            old_leader = h.cluster.leader_node()
            assert old_leader is not None
            old_id = old_leader.node_id
            old_term = old_leader.raft.current_term

            # Isolate old leader from majority
            injector.partition_node(fault_filter, old_id)
            new_leader = await h.cluster.wait_for_leader(
                timeout=10.0, exclude_ids={old_id}, min_term=old_term + 1
            )

            # Verify stale-token NACK and RENEW are rejected on the new leader (I6)
            target_tid = tasks[0]["task_id"]
            stale_tok = [old_term, 999999]
            client = ControlClient([new_leader.url], timeout=3.0, max_retries=5)
            try:
                st_nack, nack_resp = await client.post(
                    "/v2/nack",
                    json_body={
                        "task_id": target_tid,
                        "worker": "stale-worker",
                        "token": stale_tok,
                        "error": "stale fence probe",
                    },
                )
                st_renew, renew_resp = await client.post(
                    "/v2/renew",
                    json_body={
                        "worker": "stale-worker",
                        "leases": [{"task_id": target_tid, "token": stale_tok}],
                        "lease_ms": 2000,
                    },
                )
            finally:
                await client.close()

            assert st_nack == 200 and nack_resp.get("applied") is False
            assert st_renew == 200 and target_tid in (renew_resp.get("rejected") or [])

            # Heal partition and verify old leader steps down
            injector.heal(fault_filter)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if not old_leader.raft.is_leader():
                    break
                await asyncio.sleep(0.03)
            assert not old_leader.raft.is_leader(), "old leader failed to step down after heal"

            h.meta["old_leader"] = old_id
            h.meta["new_leader"] = new_leader.node_id

        async with LocalCluster(
            n_nodes=3,
            data_root=tmp_path / "lpart",
            fault_filter=fault_filter,
            scheduler_kwargs={"expire_interval_s": 0.08, "grace_s": 0.8},
        ) as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                lease_s=1.0,
                dataset=ds,
                fault_hook=_hook,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"task_delay_s": 0.015, "prefetch": 2},
            )
            converged = await cluster.wait_for_convergence(timeout=5.0)
            assert converged
            hashes = {n.sm.state_hash() for n in cluster.alive_nodes()}
            assert len(hashes) == 1, f"divergent state hashes after heal: {hashes}"

        assert res["rejected_nacks"] >= 1
        assert res["rejected_renews"] >= 1
        assert res["results_checksum"] == seq_sha
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# ------------------------------------ 8. Fault: 2-of-3 quorum loss (CP) & recovery
def test_fault_quorum_loss_cp_and_recovery(tmp_path):
    """Killing 2 of 3 control nodes halts writes (CP); restarting 1 restores quorum & parity."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        injector = FaultInjector(mode="local", seed=801)

        async def _hook(h: RunHandle):
            await h.wait_progress(min_done=max(2, len(tasks) // 4), timeout=10.0)
            leader = h.cluster.leader_node()
            flw = h.cluster.followers()
            assert leader is not None and len(flw) == 2
            victim_a, victim_b = leader, flw[0]
            survivor = flw[1]

            await injector.kill_node(victim_a)
            await injector.kill_node(victim_b)

            # CP check: sole survivor MUST NOT commit writes while quorum is lost
            cp_halted = False
            try:
                status, _hdrs, _body = await http_request(
                    "POST",
                    f"{survivor.url}/v2/workers/register",
                    json_body={"worker_id": "cp-check"},
                    timeout=0.7,
                )
                cp_halted = status in (307, 503)
            except (TimeoutError, HTTPClientError):
                cp_halted = True
            assert cp_halted, "CP violation: write succeeded with only 1 of 3 nodes alive!"

            # Restart one killed node to restore 2-of-3 quorum
            await h.cluster.restart_node(victim_a.node_id)
            new_leader = await h.cluster.wait_for_leader(timeout=10.0)
            h.meta["cp_halted"] = cp_halted
            h.meta["restarted"] = victim_a.node_id
            h.meta["new_leader"] = new_leader.node_id

        async with LocalCluster(
            n_nodes=3,
            data_root=tmp_path / "quorum",
            scheduler_kwargs={"expire_interval_s": 0.08, "grace_s": 1.0},
        ) as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                lease_s=1.2,
                dataset=ds,
                fault_hook=_hook,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"task_delay_s": 0.015, "prefetch": 2},
            )

        assert res["fault_meta"]["cp_halted"] is True
        assert res["results_checksum"] == seq_sha
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# --------------------------------------------------- 9. Fault: cache shard kill
def test_fault_cache_shard_kill(tmp_path):
    """Taking down 1 of 3 MemoryShards mid-run remaps transparently with parity == A & I1–I7."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
        cache = ShardedCache(shards, vnodes=128, singleflight=True)

        async def _hook(h: RunHandle):
            await h.wait_progress(min_done=max(2, len(tasks) // 4), timeout=10.0)
            shards["shard-0"].down = True
            h.meta["shard_down"] = "shard-0"

        async with LocalCluster(n_nodes=3, data_root=tmp_path / "ckill") as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                cache=cache,
                lease_s=1.2,
                dataset=ds,
                fault_hook=_hook,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"task_delay_s": 0.01, "prefetch": 2},
            )

        assert res["cache_stats"]["shard_errors"] >= 1
        assert res["cache_stats"]["remaps"] >= 1
        assert res["results_checksum"] == seq_sha
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# ------------------------------------------ 10. Fault: clock skew + failover
def test_fault_clock_skew_and_failover(tmp_path):
    """+0.5s clock skew on a node + leader failover preserves live leases & I1–I7."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        clocks = {f"ctl-{i + 1}": MutableClock(0.0) for i in range(3)}
        injector = FaultInjector(mode="local", seed=1001)

        async def _hook(h: RunHandle):
            await h.wait_progress(min_done=max(2, len(tasks) // 4), timeout=10.0)
            leader = h.cluster.leader_node()
            flw = h.cluster.followers()
            assert leader is not None and flw
            # Skew a follower by +0.5s and kill current leader to force failover
            skewed_id = flw[0].node_id
            injector.inject_clock_skew(clocks[skewed_id], 0.500)
            await injector.kill_node(leader)
            new_leader = await h.cluster.wait_for_leader(
                timeout=10.0, exclude_ids={leader.node_id}
            )
            h.meta["skewed_node"] = skewed_id
            h.meta["new_leader"] = new_leader.node_id

        async with LocalCluster(
            n_nodes=3,
            data_root=tmp_path / "skew",
            clocks=clocks,
            scheduler_kwargs={"expire_interval_s": 0.08, "grace_s": 1.5},
        ) as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                lease_s=1.2,
                dataset=ds,
                fault_hook=_hook,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"task_delay_s": 0.015, "prefetch": 2},
            )

        assert res["results_checksum"] == seq_sha
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# ----------------------------------------- 11. Fault: netem delay & packet loss
def test_fault_netem_delay_and_loss(tmp_path):
    """20 ms delay + 5% packet loss on FaultFilter completes cleanly with parity == A & I1–I7."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        fault_filter = FaultFilter(seed=1101)
        injector = FaultInjector(mode="local", seed=1101)
        injector.inject_netem(fault_filter, delay_ms=20.0, loss_prob=0.05)

        async with LocalCluster(
            n_nodes=3,
            data_root=tmp_path / "netem",
            fault_filter=fault_filter,
            raft_kwargs={
                "election_timeout_min_ms": 220,
                "election_timeout_max_ms": 400,
                "heartbeat_ms": 60,
                "seed": 1101,
            },
        ) as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                lease_s=1.5,
                dataset=ds,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"prefetch": 2},
            )

        assert res["results_checksum"] == seq_sha
        assert res["invariant_report"].all_passed, res["invariants"]["failures"]

    asyncio.run(_run())


# -------------------------------- 12. Fault: WAL CRC corruption & recovery
def test_fault_wal_crc_corruption_and_recovery(tmp_path):
    """Corrupting follower raft.log triggers CorruptLogError; truncate_corrupt=True catches up (I4)."""

    async def _run():
        versions, ds, tasks, seq_sha = _seq_reference(
            max_seqs=4, batch_size=2, mode="dynamic", workers=3
        )
        injector = FaultInjector(mode="local", seed=1201)

        async with LocalCluster(
            n_nodes=3,
            data_root=tmp_path / "wal",
            raft_kwargs={"fsync": True, "seed": 1201},
        ) as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=3,
                mode="dynamic",
                lease_s=1.2,
                dataset=ds,
                reference_checksum=seq_sha,
                versions=versions,
                worker_cfg_extra={"prefetch": 2},
            )
            assert res["results_checksum"] == seq_sha

            followers = cluster.followers()
            assert followers
            victim = followers[0]
            wal_path = cluster.data_root / victim.node_id / "raft.log"
            assert wal_path.exists() and wal_path.stat().st_size > 0

            # Stop follower and corrupt its last WAL record
            await cluster.stop_node(victim.node_id)
            flipped_offset = injector.corrupt_wal_record(wal_path, record_index=-1)
            assert flipped_offset >= 0

            # Default restart (truncate_corrupt=False) MUST detect CRC32 mismatch and refuse
            with pytest.raises(CorruptLogError):
                await cluster.restart_node(
                    victim.node_id, extra_raft_kwargs={"truncate_corrupt": False}
                )

            # Restart with truncate_corrupt=True -> truncates corrupt tail and catches up from leader
            recovered = await cluster.restart_node(
                victim.node_id, extra_raft_kwargs={"truncate_corrupt": True}
            )
            assert recovered.raft.log.truncated_bytes > 0

            converged = await cluster.wait_for_convergence(timeout=6.0)
            assert converged, "recovered follower did not converge with leader"

            leader = cluster.leader_node()
            assert leader is not None
            assert recovered.sm.state_hash() == leader.sm.state_hash()
            assert recovered.raft.log_digest() == leader.raft.log_digest()

            inv = check_invariants(
                cluster.collect_debug_states(),
                res["client_ack_log"],
                reference_checksum=seq_sha,
            )
            assert inv.all_passed, inv.failures

    asyncio.run(_run())
