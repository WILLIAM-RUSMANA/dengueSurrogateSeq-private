"""v2 Benchmark, 3-node TCP cluster harness, verification, chaos runner, and plotting suite.

Implements distributed_proj.md §7 (evaluation, fault matrix, I1–I7 verification)
and §6 (model vs measurement comparisons).

All single-machine runs are honestly labelled ``single-host-3node-tcp``.
Simulated retrieval latency runs are explicitly labelled ``simulated``.
"""

from __future__ import annotations

import asyncio
import csv
import json
import math
import os
import shutil
import socket
import statistics
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import models
from .cache import MemoryShard, NullCache, ShardedCache
from .chaos.checker import InvariantReport, check_invariants
from .chaos.faults import FaultInjector, corrupt_wal_record, load_schedule
from .config import DEFAULT_VERSIONS, Versions
from .control.server import ControlNodeServer
from .coordinator import results_checksum
from .net.http import HTTPClientError, http_request
from .raft.log import CorruptLogError
from .raft.rpc import FaultFilter
from .ring import ConsistentHashRing, modulo_remap_fraction
from .source import SnapshotSource
from .tasks import Ctx, Dataset, build_dag_manifest, run_sequential_v2
from .worker_v2 import ControlClient, NetworkWorker

DEPLOYMENT_LABEL = "single-host-3node-tcp"
DEFAULT_SCHEDULE_PATH = (
    Path(__file__).resolve().parent / "chaos" / "schedules" / "tier1_faults.yaml"
)


# ------------------------------------------------------------------ Utilities
def _alloc_free_ports(n: int, host: str = "127.0.0.1") -> list[int]:
    """Allocate ``n`` distinct ephemeral TCP ports on ``host``."""
    socks: list[socket.socket] = []
    ports: list[int] = []
    try:
        for _ in range(n):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind((host, 0))
            ports.append(int(s.getsockname()[1]))
            socks.append(s)
    finally:
        for s in socks:
            s.close()
    return ports


class MutableClock:
    """Wall-clock callable with injectable offset (compatible with FaultInjector)."""

    def __init__(self, skew_s: float = 0.0) -> None:
        self.skew_s: float = float(skew_s)

    def set_skew(self, delta_s: float) -> None:
        self.skew_s = float(delta_s)

    def __call__(self) -> float:
        return time.time() + self.skew_s


def _normalize_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ensure Raft events carry both 'event' and 'type' keys for checker.py I5."""
    out: list[dict[str, Any]] = []
    for ev in events:
        if isinstance(ev, dict):
            copied = dict(ev)
            if "type" not in copied and "event" in copied:
                copied["type"] = copied["event"]
            out.append(copied)
    return out


@dataclass
class RunHandle:
    """Live handles passed to a ``fault_hook`` during ``LocalCluster.submit_and_run``."""

    cluster: "LocalCluster"
    run_id: str
    workers: list[NetworkWorker]
    worker_tasks: list[asyncio.Task[Any]]
    pause_events: list[asyncio.Event]
    cache: Any
    total_tasks: int
    meta: dict[str, Any] = field(default_factory=dict)

    async def wait_progress(
        self,
        min_done: int = 1,
        timeout: float = 15.0,
        poll_s: float = 0.02,
    ) -> int:
        """Wait until at least ``min_done`` tasks are done on the leader."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            leader = self.cluster.leader_node()
            if leader is not None:
                c = leader.sm.counts(run_id=self.run_id)
                if c["done"] >= min_done or (c["done"] + c["failed"] >= c["total"] > 0):
                    return c["done"]
            await asyncio.sleep(poll_s)
        leader = self.cluster.leader_node()
        return leader.sm.counts(run_id=self.run_id)["done"] if leader else 0

    async def wait_worker_active(
        self,
        worker_idx: int = 0,
        timeout: float = 10.0,
        poll_s: float = 0.01,
    ) -> bool:
        """Wait until ``workers[worker_idx]`` holds at least one active lease."""
        deadline = time.monotonic() + timeout
        w = self.workers[worker_idx]
        while time.monotonic() < deadline:
            if w._active_leases:
                return True
            if self.worker_tasks[worker_idx].done():
                return False
            await asyncio.sleep(poll_s)
        return bool(w._active_leases)


# ------------------------------------------------------------------ LocalCluster
class LocalCluster:
    """Real TCP multi-node ``ControlNodeServer`` cluster on loopback ephemeral ports."""

    def __init__(
        self,
        n_nodes: int = 3,
        data_root: str | Path | None = None,
        raft_kwargs: dict[str, Any] | None = None,
        scheduler_kwargs: dict[str, Any] | None = None,
        fault_filter: FaultFilter | None = None,
        cache_nodes: list[str] | None = None,
        clocks: dict[str, Callable[[], float]] | None = None,
        host: str = "127.0.0.1",
    ) -> None:
        if n_nodes < 1:
            raise ValueError("n_nodes must be >= 1")
        self.n_nodes = int(n_nodes)
        self.host = str(host)
        self._owns_data_root = data_root is None
        self.data_root = (
            Path(tempfile.mkdtemp(prefix="dsaudit-v2-ctl-"))
            if data_root is None
            else Path(data_root)
        )
        self.data_root.mkdir(parents=True, exist_ok=True)

        base_raft: dict[str, Any] = {
            "election_timeout_min_ms": 120,
            "election_timeout_max_ms": 240,
            "heartbeat_ms": 40,
            "group_commit_max_batch": 64,
            "group_commit_wait_ms": 1.0,
            "fsync": False,
        }
        if raft_kwargs:
            base_raft.update(raft_kwargs)
        self.raft_kwargs = base_raft

        base_sched: dict[str, Any] = {
            "expire_interval_s": 0.10,
            "grace_s": 1.0,
            "max_attempts": 4,
            "ncbi_rate": 100.0,
        }
        if scheduler_kwargs:
            base_sched.update(scheduler_kwargs)
        self.scheduler_kwargs = base_sched

        self.fault_filter = fault_filter
        self.cache_nodes = list(cache_nodes or [])
        self.clocks: dict[str, Callable[[], float]] = dict(clocks or {})

        self.node_ids: list[str] = [f"ctl-{i + 1}" for i in range(self.n_nodes)]
        self.ports: dict[str, int] = {}
        self.peers: dict[str, str] = {}
        self.nodes: dict[str, ControlNodeServer] = {}
        self._started: bool = False
        self._active_workers: list[NetworkWorker] = []
        self._active_tasks: list[asyncio.Task[Any]] = []

    def _build_node(
        self,
        node_id: str,
        extra_raft_kwargs: dict[str, Any] | None = None,
    ) -> ControlNodeServer:
        rkw = dict(self.raft_kwargs)
        if extra_raft_kwargs:
            rkw.update(extra_raft_kwargs)
        node_dir = self.data_root / node_id
        node_dir.mkdir(parents=True, exist_ok=True)
        return ControlNodeServer(
            node_id=node_id,
            host=self.host,
            port=self.ports[node_id],
            peers=dict(self.peers),
            data_dir=str(node_dir),
            raft_kwargs=rkw,
            scheduler_kwargs=dict(self.scheduler_kwargs),
            fault_filter=self.fault_filter,
            clock=self.clocks.get(node_id),
            cache_nodes=list(self.cache_nodes),
        )

    async def start(self) -> "LocalCluster":
        """Allocate ephemeral ports and start all control nodes in a full TCP mesh."""
        if self._started:
            return self
        last_exc: Exception | None = None
        for _attempt in range(3):
            ports = _alloc_free_ports(self.n_nodes, host=self.host)
            self.ports = {nid: p for nid, p in zip(self.node_ids, ports)}
            self.peers = {
                nid: f"http://{self.host}:{p}" for nid, p in self.ports.items()
            }
            started_nodes: list[ControlNodeServer] = []
            try:
                self.nodes = {nid: self._build_node(nid) for nid in self.node_ids}
                for nid in self.node_ids:
                    node = self.nodes[nid]
                    await node.start()
                    started_nodes.append(node)
                self._started = True
                return self
            except OSError as exc:
                last_exc = exc
                for node in started_nodes:
                    await node.stop()
                self.nodes.clear()
                await asyncio.sleep(0.05)
        raise RuntimeError(f"Failed to start LocalCluster: {last_exc}") from last_exc

    async def __aenter__(self) -> "LocalCluster":
        return await self.start()

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.stop()

    async def stop(self) -> None:
        """Stop all workers and control nodes cleanly with zero leaked asyncio tasks."""
        for w in list(self._active_workers):
            try:
                w.stop()
            except Exception:
                pass
        self._active_workers.clear()

        if self._active_tasks:
            for t in list(self._active_tasks):
                if not t.done():
                    t.cancel()
            await asyncio.gather(*self._active_tasks, return_exceptions=True)
            self._active_tasks.clear()

        for nid in list(self.nodes):
            node = self.nodes[nid]
            try:
                await node.stop()
            except Exception:
                pass
        self._started = False

        if self._owns_data_root and self.data_root.exists():
            shutil.rmtree(self.data_root, ignore_errors=True)

    def urls(self) -> list[str]:
        return [self.peers[nid] for nid in self.node_ids]

    def alive_nodes(self) -> list[ControlNodeServer]:
        return [
            self.nodes[nid]
            for nid in self.node_ids
            if nid in self.nodes and self.nodes[nid]._started
        ]

    def leader_node(
        self,
        exclude_ids: set[str] | None = None,
    ) -> ControlNodeServer | None:
        excl = exclude_ids or set()
        leaders = [
            n
            for n in self.alive_nodes()
            if n.node_id not in excl and n.raft is not None and n.raft.is_leader()
        ]
        if not leaders:
            return None
        return max(leaders, key=lambda n: (n.raft.current_term, n.raft.commit_index))

    def followers(self) -> list[ControlNodeServer]:
        leader = self.leader_node()
        lid = leader.node_id if leader is not None else None
        return [n for n in self.alive_nodes() if n.node_id != lid]

    async def wait_for_leader(
        self,
        timeout: float = 10.0,
        exclude_ids: set[str] | None = None,
        min_term: int = 0,
        require_noop: bool = True,
    ) -> ControlNodeServer:
        """Wait until a leader (optionally excluding ``exclude_ids``) is elected and ready."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            leader = self.leader_node(exclude_ids=exclude_ids)
            if leader is not None and leader.raft.current_term >= min_term:
                if not require_noop or leader.raft._noop_committed.is_set():
                    return leader
            await asyncio.sleep(0.02)
        raise TimeoutError(
            f"No ready Raft leader elected within {timeout:.1f}s "
            f"(alive={[n.node_id for n in self.alive_nodes()]})"
        )

    async def wait_for_convergence(
        self,
        timeout: float = 5.0,
        node_ids: list[str] | None = None,
    ) -> bool:
        """Wait until all alive (or specified) nodes share the same commit/applied index."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if node_ids is not None:
                targets = [
                    self.nodes[nid]
                    for nid in node_ids
                    if nid in self.nodes and self.nodes[nid]._started
                ]
            else:
                targets = self.alive_nodes()
            if len(targets) <= 1:
                if targets and targets[0].raft.last_applied == targets[0].raft.commit_index:
                    return True
                await asyncio.sleep(0.02)
                continue
            commits = {n.raft.commit_index for n in targets if n.raft is not None}
            applied = {n.raft.last_applied for n in targets if n.raft is not None}
            if len(commits) == 1 and commits == applied:
                return True
            await asyncio.sleep(0.02)
        return False

    async def stop_node(self, node_id: str) -> None:
        node = self.nodes[node_id]
        await node.stop()

    async def restart_node(
        self,
        node_id: str,
        extra_raft_kwargs: dict[str, Any] | None = None,
    ) -> ControlNodeServer:
        """Stop (if running) and start a fresh ``ControlNodeServer`` from persistent disk state."""
        old = self.nodes.get(node_id)
        if old is not None and old._started:
            await old.stop()
        new_node = self._build_node(node_id, extra_raft_kwargs=extra_raft_kwargs)
        try:
            await new_node.start()
        except Exception:
            # Release bound TCP listener if RaftNode() failed (e.g. CorruptLogError)
            if new_node.server is not None:
                try:
                    await new_node.server.stop()
                except Exception:
                    pass
            raise
        self.nodes[node_id] = new_node
        return new_node

    def collect_debug_states(self) -> list[dict[str, Any]]:
        """Collect normalized debug_state snapshots from every node for check_invariants()."""
        states: list[dict[str, Any]] = []
        for nid in self.node_ids:
            node = self.nodes[nid]
            st = node.debug_state()
            st["alive"] = bool(node._started)
            st["failed_tasks"] = node.sm.failed_tasks()
            st["events"] = _normalize_events(st.get("events") or [])
            states.append(st)
        return states

    async def submit_run(
        self,
        tasks: list[dict[str, Any]],
        run_id: str | None = None,
        versions: Versions | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rid = run_id or f"run-{int(time.time() * 1000)}"
        v = versions or DEFAULT_VERSIONS
        client = ControlClient(self.urls(), timeout=5.0, max_retries=25)
        try:
            status, body = await client.post(
                "/v2/runs",
                json_body={
                    "run_id": rid,
                    "tasks": tasks,
                    "versions": v.as_dict(),
                    "config": config or {},
                },
            )
        finally:
            await client.close()
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(f"POST /v2/runs failed: status={status} body={body!r}")
        return body

    async def submit_and_run(
        self,
        tasks: list[dict[str, Any]],
        workers: int = 3,
        mode: str = "dynamic",
        cache: Any = None,
        lease_s: float = 2.0,
        batch_cfg: dict[str, Any] | None = None,
        dataset: Dataset | None = None,
        fault_hook: Callable[[RunHandle], Awaitable[Any]] | None = None,
        reference_checksum: str | None = None,
        versions: Versions | None = None,
        run_id: str | None = None,
        sim_latency_ms: float = 0.0,
        timeout_s: float = 60.0,
        worker_cfg_extra: dict[str, Any] | None = None,
        wait_convergence: bool = True,
    ) -> dict[str, Any]:
        """Submit ``tasks``, execute with real ``NetworkWorker``s, and verify I1–I7."""
        await self.wait_for_leader(timeout=10.0)
        rid = run_id or f"run-{int(time.time() * 1000)}-{id(tasks) & 0xFFFF:x}"
        v = versions or DEFAULT_VERSIONS
        submit_cfg = {"mode": mode, "workers": workers, "lease_s": lease_s}
        if batch_cfg:
            submit_cfg.update(batch_cfg)

        t_wall0 = time.perf_counter()
        await self.submit_run(tasks, run_id=rid, versions=v, config=submit_cfg)

        ds = dataset if dataset is not None else Dataset()
        shared_cache = cache if cache is not None else NullCache()
        urls = self.urls()

        worker_objs: list[NetworkWorker] = []
        pause_events: list[asyncio.Event] = []
        base_wcfg: dict[str, Any] = {
            "lease_s": float(lease_s),
            "prefetch": 1,
            "source": "snapshot",
            "sim_latency_ms": float(sim_latency_ms),
            "idle_poll_s": 0.02,
            "http_timeout": 1.2,
            "http_retries": 45,
            "ack_retries": 60,
            "exit_on_empty": True,
            "run_id": rid,
        }
        if batch_cfg:
            base_wcfg.update(batch_cfg)
        if worker_cfg_extra:
            base_wcfg.update(worker_cfg_extra)

        for i in range(workers):
            pe = asyncio.Event()
            pe.set()
            pause_events.append(pe)
            part = i if mode in ("static", "static_rr") else None
            w = NetworkWorker(
                worker_id=f"w{i}",
                control_urls=urls,
                cfg=dict(base_wcfg),
                cache=shared_cache,
                dataset=ds,
                pause_event=pe,
                partition=part,
            )
            worker_objs.append(w)

        worker_tasks = [
            asyncio.create_task(w.run(), name=f"worker-{w.worker_id}")
            for w in worker_objs
        ]
        self._active_workers.extend(worker_objs)
        self._active_tasks.extend(worker_tasks)

        handle = RunHandle(
            cluster=self,
            run_id=rid,
            workers=worker_objs,
            worker_tasks=worker_tasks,
            pause_events=pause_events,
            cache=shared_cache,
            total_tasks=len(tasks),
        )

        fault_task: asyncio.Task[Any] | None = None
        fault_result: Any = None
        if fault_hook is not None:
            fault_task = asyncio.create_task(
                fault_hook(handle), name=f"fault-hook-{rid}"
            )
            self._active_tasks.append(fault_task)

        deadline = time.monotonic() + timeout_s
        timed_out = False
        try:
            while True:
                leader = self.leader_node()
                if leader is not None:
                    c = leader.sm.counts(run_id=rid)
                    if c["total"] > 0 and (c["done"] + c["failed"] == c["total"]):
                        if fault_task is None or fault_task.done():
                            break
                if all(t.done() for t in worker_tasks):
                    if fault_task is None or fault_task.done():
                        break
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
                await asyncio.sleep(0.025)

            # Ensure fault hook completes (if it hasn't timed out)
            if fault_task is not None:
                if not fault_task.done():
                    rem = max(0.5, deadline - time.monotonic())
                    try:
                        fault_result = await asyncio.wait_for(fault_task, timeout=rem)
                    except asyncio.TimeoutError:
                        fault_task.cancel()
                        await asyncio.gather(fault_task, return_exceptions=True)
                else:
                    fault_result = fault_task.result()

            # Let workers finish naturally once terminal state reached, then stop stragglers
            for pe in pause_events:
                pe.set()
            if any(not t.done() for t in worker_tasks):
                done_w, pend_w = await asyncio.wait(worker_tasks, timeout=1.5)
                if pend_w:
                    for w in worker_objs:
                        w.stop()
                    _, still_pend = await asyncio.wait(pend_w, timeout=2.0)
                    for t in still_pend:
                        t.cancel()
                    if still_pend:
                        await asyncio.gather(*still_pend, return_exceptions=True)
            else:
                await asyncio.gather(*worker_tasks, return_exceptions=True)
        finally:
            for w in worker_objs:
                w.stop()
                if w in self._active_workers:
                    self._active_workers.remove(w)
            for t in worker_tasks:
                if t in self._active_tasks:
                    self._active_tasks.remove(t)
            if fault_task is not None and fault_task in self._active_tasks:
                self._active_tasks.remove(fault_task)

        t_wall1 = time.perf_counter()

        if wait_convergence:
            await self.wait_for_convergence(timeout=4.0)

        node_states = self.collect_debug_states()
        client_ack_log: list[str] = []
        for w in worker_objs:
            client_ack_log.extend(w.acked_task_ids)

        inv_report = check_invariants(
            node_states,
            client_ack_log,
            reference_checksum=reference_checksum,
        )

        # Select authoritative node for summary metrics
        alive = [n for n in self.alive_nodes()]
        auth_node = (
            max(
                alive,
                key=lambda n: (
                    n.raft.last_applied if n.raft else 0,
                    n.raft.commit_index if n.raft else 0,
                ),
            )
            if alive
            else self.nodes[self.node_ids[0]]
        )
        summary = auth_node.sm.status_summary(run_id=rid)
        counts = summary["counts"]
        metrics = summary["metrics"]
        upstream_reqs = sum(w.stats.get("upstream_fetches", 0) for w in worker_objs)
        cache_snap = (
            shared_cache.stats.full_snapshot()
            if hasattr(shared_cache, "stats") and hasattr(shared_cache.stats, "full_snapshot")
            else {}
        )
        chits = int(cache_snap.get("hits", 0))
        cmisses = int(cache_snap.get("misses", 0))
        hit_ratio = (chits / (chits + cmisses)) if (chits + cmisses) > 0 else 0.0

        rpc_bytes = sum(
            int(n.raft.rpc_bytes_sent) for n in self.nodes.values() if n.raft is not None
        )
        commit_lats: list[float] = []
        for n in self.nodes.values():
            if n.raft is not None:
                commit_lats.extend(n.raft.commit_latencies_ms)

        return {
            "deployment_label": DEPLOYMENT_LABEL,
            "run_id": rid,
            "mode": mode,
            "workers": workers,
            "n_nodes": self.n_nodes,
            "wall_s": round(t_wall1 - t_wall0, 4),
            "timed_out": timed_out,
            "counts": counts,
            "n_results": metrics["logical_results"],
            "results_checksum": metrics["results_checksum"],
            "conflicts": metrics["conflicts"],
            "extra_writes": metrics["extra_writes_of_same_result"],
            "late_acks": metrics["late_acks"],
            "rejected_nacks": metrics["rejected_nacks"],
            "rejected_renews": metrics["rejected_renews"],
            "expired_redeliveries": metrics["expired_redeliveries"],
            "upstream_requests": upstream_reqs,
            "cache_hits": chits,
            "cache_misses": cmisses,
            "cache_hit_ratio": round(hit_ratio, 4),
            "cache_stats": cache_snap,
            "rpc_bytes_sent": rpc_bytes,
            "commit_lat_p50_ms": (
                round(statistics.median(commit_lats), 3) if commit_lats else 0.0
            ),
            "worker_stats": {w.worker_id: dict(w.stats) for w in worker_objs},
            "client_ack_log": client_ack_log,
            "invariants": inv_report.to_dict(),
            "invariant_report": inv_report,
            "node_states": node_states,
            "fault_meta": handle.meta if handle.meta else fault_result,
        }


# ------------------------------------------------------------------ Verify v2
async def _run_verify_v2_async(
    max_seqs: int = 40,
    batch_size: int = 25,
    workers: int = 3,
    include_extract_align: bool = True,
) -> dict[str, Any]:
    versions = Versions()
    ds = Dataset(max_seqs=max_seqs)
    tasks = build_dag_manifest(
        versions,
        ds,
        batch_size=batch_size,
        mode="dynamic",
        workers=workers,
        include_extract_align=include_extract_align,
        include_aggregate=True,
    )

    t0 = time.perf_counter()
    seq_ctx = Ctx(SnapshotSource(), NullCache(), ds, worker="seq-A")
    seq_results, _seq_logs = run_sequential_v2(tasks, seq_ctx)
    wall_seq_s = time.perf_counter() - t0
    seq_checksum = results_checksum(seq_results)

    shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
    cache = ShardedCache(shards, vnodes=128, singleflight=True)

    async with LocalCluster(n_nodes=3) as cluster:
        dist = await cluster.submit_and_run(
            tasks,
            workers=workers,
            mode="dynamic",
            cache=cache,
            lease_s=2.0,
            dataset=ds,
            reference_checksum=seq_checksum,
            versions=versions,
        )

    identical = dist["results_checksum"] == seq_checksum
    all_passed = bool(dist["invariant_report"].all_passed and identical)
    return {
        "deployment_label": DEPLOYMENT_LABEL,
        "identical": identical,
        "all_passed": all_passed,
        "max_seqs": max_seqs,
        "batch_size": batch_size,
        "workers": workers,
        "include_extract_align": include_extract_align,
        "n_tasks": len(tasks),
        "n_results": dist["n_results"],
        "seq_checksum": seq_checksum,
        "dist_checksum": dist["results_checksum"],
        "wall_seq_s": round(wall_seq_s, 4),
        "wall_dist_s": dist["wall_s"],
        "counts": dist["counts"],
        "cache_stats": dist["cache_stats"],
        "invariants": dist["invariants"],
    }


def run_verify_v2(
    max_seqs: int = 40,
    batch_size: int = 25,
    workers: int = 3,
    include_extract_align: bool = True,
) -> dict[str, Any]:
    """Run Config A vs a real 3-node TCP Raft cluster + ShardedCache and assert parity + I1–I7."""
    result = asyncio.run(
        _run_verify_v2_async(
            max_seqs=max_seqs,
            batch_size=batch_size,
            workers=workers,
            include_extract_align=include_extract_align,
        )
    )
    assert result["identical"], (
        f"Checksum mismatch: seq={result['seq_checksum']} dist={result['dist_checksum']}"
    )
    assert result["all_passed"], f"Invariant failures: {result['invariants']['failures']}"
    return result


# ------------------------------------------------------------------ Chaos Scenarios
BENCH_FAULT_SCENARIOS = [
    "kill_one_worker",
    "pause_worker_2L",
    "kill_follower",
    "kill_leader_during_ack_burst",
    "partition_leader_from_majority",
    "kill_two_of_three_ctl",
    "kill_cache_shard",
    "leader_clock_skew_500ms",
    "netem_5pct_loss_50ms_delay",
    "corrupt_wal_record_on_disk",
]


async def run_fault_scenario(
    scenario_name: str,
    seed: int = 42,
    max_seqs: int = 16,
    batch_size: int = 8,
    lease_s: float = 0.8,
) -> dict[str, Any]:
    """Execute one seeded fault scenario on a real 3-node TCP cluster and verify I1–I7."""
    versions = Versions()
    ds = Dataset(max_seqs=max_seqs)
    tasks = build_dag_manifest(
        versions,
        ds,
        batch_size=batch_size,
        mode="dynamic",
        workers=3,
        include_extract_align=True,
        include_aggregate=True,
    )
    seq_ctx = Ctx(SnapshotSource(), NullCache(), ds, worker="seq-ref")
    seq_results, _ = run_sequential_v2(tasks, seq_ctx)
    seq_checksum = results_checksum(seq_results)

    injector = FaultInjector(mode="local", seed=seed)
    fault_filter = FaultFilter(seed=seed)
    raft_kw: dict[str, Any] = {
        "election_timeout_min_ms": 120,
        "election_timeout_max_ms": 240,
        "heartbeat_ms": 40,
        "fsync": scenario_name == "corrupt_wal_record_on_disk",
        "seed": seed,
    }
    sched_kw: dict[str, Any] = {
        "expire_interval_s": 0.08,
        "grace_s": 0.8,
        "max_attempts": 4,
    }
    clocks: dict[str, Callable[[], float]] = {}
    shards: dict[str, MemoryShard] | None = None
    cache: Any = NullCache()
    worker_extra: dict[str, Any] = {"task_delay_s": 0.015}
    workers = 3

    if scenario_name == "kill_cache_shard":
        shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
        cache = ShardedCache(shards, vnodes=128, singleflight=True)
        worker_extra["task_delay_s"] = 0.01
    elif scenario_name == "leader_clock_skew_500ms":
        clocks = {f"ctl-{i + 1}": MutableClock(0.0) for i in range(3)}
        sched_kw["grace_s"] = 1.5
        lease_s = max(lease_s, 1.2)
    elif scenario_name == "netem_5pct_loss_50ms_delay":
        raft_kw["election_timeout_min_ms"] = 250
        raft_kw["election_timeout_max_ms"] = 450
        raft_kw["heartbeat_ms"] = 60
        worker_extra["task_delay_s"] = 0.0
        injector.inject_netem(fault_filter, delay_ms=25.0, loss_prob=0.05)
    elif scenario_name == "kill_half_workers_one_host":
        workers = 4
    elif scenario_name == "corrupt_wal_record_on_disk":
        worker_extra["task_delay_s"] = 0.0

    # Special flow for WAL corruption scenario (commit -> stop follower -> corrupt -> refuse -> truncate -> catch up)
    if scenario_name == "corrupt_wal_record_on_disk":
        t0 = time.perf_counter()
        async with LocalCluster(
            n_nodes=3,
            raft_kwargs=raft_kw,
            scheduler_kwargs=sched_kw,
            fault_filter=fault_filter,
        ) as cluster:
            res = await cluster.submit_and_run(
                tasks,
                workers=workers,
                mode="dynamic",
                cache=cache,
                lease_s=lease_s,
                dataset=ds,
                reference_checksum=seq_checksum,
                versions=versions,
                worker_cfg_extra=worker_extra,
            )
            followers = cluster.followers()
            target = followers[0]
            wal_path = cluster.data_root / target.node_id / "raft.log"
            await cluster.stop_node(target.node_id)

            t_fault = time.perf_counter()
            flipped_offset = injector.corrupt_wal_record(wal_path, record_index=-1)

            refused = False
            try:
                await cluster.restart_node(
                    target.node_id, extra_raft_kwargs={"truncate_corrupt": False}
                )
            except CorruptLogError:
                refused = True

            await cluster.restart_node(
                target.node_id, extra_raft_kwargs={"truncate_corrupt": True}
            )
            converged = await cluster.wait_for_convergence(timeout=6.0)
            recovery_s = time.perf_counter() - t_fault

            node_states = cluster.collect_debug_states()
            inv = check_invariants(
                node_states,
                res["client_ack_log"],
                reference_checksum=seq_checksum,
            )
            leader = cluster.leader_node()
            recovered = cluster.nodes[target.node_id]
            hash_match = (
                leader is not None
                and recovered.sm.state_hash() == leader.sm.state_hash()
            )
            all_ok = bool(inv.all_passed and refused and converged and hash_match)
            return {
                "scenario": scenario_name,
                "seed": seed,
                "deployment_label": DEPLOYMENT_LABEL,
                "wall_s": round(time.perf_counter() - t0, 4),
                "recovery_s": round(recovery_s, 4),
                "late_acks": res["late_acks"],
                "conflicts": res["conflicts"],
                "parity_ok": res["results_checksum"] == seq_checksum,
                "all_passed": all_ok,
                "invariants": inv.to_dict(),
                "extra": {
                    "corrupted_node": target.node_id,
                    "flipped_offset": flipped_offset,
                    "refused_on_corrupt": refused,
                    "converged": converged,
                    "state_hash_match": hash_match,
                },
            }

    async def _fault_hook(h: RunHandle) -> dict[str, Any]:
        meta: dict[str, Any] = {}
        if scenario_name == "kill_one_worker":
            await h.wait_worker_active(0, timeout=10.0)
            t_f = time.perf_counter()
            await injector.kill_worker(h.worker_tasks[0])
            # Measure time until remaining tasks finish or redelivery occurs
            await h.wait_progress(min(h.total_tasks, 2), timeout=15.0)
            meta["recovery_s"] = round(time.perf_counter() - t_f, 4)

        elif scenario_name == "kill_half_workers_one_host":
            await h.wait_progress(max(1, int(h.total_tasks * 0.2)), timeout=10.0)
            t_f = time.perf_counter()
            await injector.kill_worker(h.worker_tasks[0])
            await injector.kill_worker(h.worker_tasks[1])
            meta["recovery_s"] = round(time.perf_counter() - t_f, 4)

        elif scenario_name == "pause_worker_2L":
            await h.wait_worker_active(0, timeout=10.0)
            t_f = time.perf_counter()
            await injector.pause_worker(h.pause_events[0], duration_s=1.8 * lease_s)
            meta["recovery_s"] = round(time.perf_counter() - t_f, 4)

        elif scenario_name == "partition_one_worker_host":
            await h.wait_worker_active(0, timeout=10.0)
            t_f = time.perf_counter()
            await injector.pause_worker(h.pause_events[0], duration_s=1.8 * lease_s)
            meta["recovery_s"] = round(time.perf_counter() - t_f, 4)

        elif scenario_name == "kill_follower":
            await h.wait_progress(max(1, int(h.total_tasks * 0.25)), timeout=10.0)
            flw = h.cluster.followers()
            if flw:
                t_f = time.perf_counter()
                await injector.kill_node(flw[0])
                meta["killed"] = flw[0].node_id
                meta["recovery_s"] = round(time.perf_counter() - t_f, 4)

        elif scenario_name == "kill_leader_during_ack_burst":
            await h.wait_progress(max(1, int(h.total_tasks * 0.25)), timeout=10.0)
            old_leader = h.cluster.leader_node()
            assert old_leader is not None
            old_id = old_leader.node_id
            old_term = old_leader.raft.current_term
            t_f = time.perf_counter()
            await injector.kill_node(old_leader)
            new_leader = await h.cluster.wait_for_leader(
                timeout=10.0, exclude_ids={old_id}, min_term=old_term + 1
            )
            meta["old_leader"] = old_id
            meta["new_leader"] = new_leader.node_id
            meta["recovery_s"] = round(time.perf_counter() - t_f, 4)

        elif scenario_name == "partition_leader_from_majority":
            await h.wait_progress(max(1, int(h.total_tasks * 0.2)), timeout=10.0)
            old_leader = h.cluster.leader_node()
            assert old_leader is not None
            old_id = old_leader.node_id
            old_term = old_leader.raft.current_term
            t_f = time.perf_counter()
            injector.partition_node(fault_filter, old_id)
            new_leader = await h.cluster.wait_for_leader(
                timeout=10.0, exclude_ids={old_id}, min_term=old_term + 1
            )
            meta["old_leader"] = old_id
            meta["new_leader"] = new_leader.node_id
            meta["recovery_s"] = round(time.perf_counter() - t_f, 4)
            await asyncio.sleep(0.3)
            injector.heal(fault_filter)

        elif scenario_name == "kill_two_of_three_ctl":
            await h.wait_progress(max(1, int(h.total_tasks * 0.2)), timeout=10.0)
            leader = h.cluster.leader_node()
            flw = h.cluster.followers()
            assert leader is not None and len(flw) >= 1
            victims = [leader, flw[0]]
            survivor = flw[1] if len(flw) > 1 else None
            t_f = time.perf_counter()
            for v_node in victims:
                await injector.kill_node(v_node)
            # Confirm CP behavior: survivor cannot commit writes alone
            cp_blocked = False
            if survivor is not None:
                try:
                    st, _hdrs, _body = await http_request(
                        "POST",
                        f"{survivor.url}/v2/workers/register",
                        json_body={"worker_id": "cp-probe"},
                        timeout=0.7,
                    )
                    cp_blocked = st in (307, 503)
                except (TimeoutError, HTTPClientError):
                    cp_blocked = True
            await asyncio.sleep(0.4)
            await h.cluster.restart_node(victims[0].node_id)
            new_leader = await h.cluster.wait_for_leader(timeout=10.0)
            meta["cp_blocked"] = cp_blocked
            meta["restarted"] = victims[0].node_id
            meta["new_leader"] = new_leader.node_id
            meta["recovery_s"] = round(time.perf_counter() - t_f, 4)

        elif scenario_name == "kill_cache_shard":
            await h.wait_progress(max(1, int(h.total_tasks * 0.25)), timeout=10.0)
            assert shards is not None
            t_f = time.perf_counter()
            shards["shard-0"].down = True
            meta["killed_shard"] = "shard-0"
            meta["recovery_s"] = round(time.perf_counter() - t_f, 4)

        elif scenario_name == "leader_clock_skew_500ms":
            await h.wait_progress(max(1, int(h.total_tasks * 0.2)), timeout=10.0)
            leader = h.cluster.leader_node()
            flw = h.cluster.followers()
            assert leader is not None and flw
            skewed_id = flw[0].node_id
            injector.inject_clock_skew(clocks[skewed_id], 0.500)
            t_f = time.perf_counter()
            await injector.kill_node(leader)
            new_leader = await h.cluster.wait_for_leader(
                timeout=10.0, exclude_ids={leader.node_id}
            )
            meta["skewed_node"] = skewed_id
            meta["new_leader"] = new_leader.node_id
            meta["recovery_s"] = round(time.perf_counter() - t_f, 4)

        elif scenario_name == "netem_5pct_loss_50ms_delay":
            meta["delay_ms"] = 50.0
            meta["loss_prob"] = 0.05
            meta["recovery_s"] = 0.0

        else:
            raise ValueError(f"Unknown fault scenario: {scenario_name!r}")

        h.meta.update(meta)
        return meta

    async with LocalCluster(
        n_nodes=3,
        raft_kwargs=raft_kw,
        scheduler_kwargs=sched_kw,
        fault_filter=fault_filter,
        clocks=clocks,
    ) as cluster:
        res = await cluster.submit_and_run(
            tasks,
            workers=workers,
            mode="dynamic",
            cache=cache,
            lease_s=lease_s,
            dataset=ds,
            fault_hook=_fault_hook,
            reference_checksum=seq_checksum,
            versions=versions,
            worker_cfg_extra=worker_extra,
            timeout_s=45.0,
        )

    rec_s = 0.0
    if isinstance(res.get("fault_meta"), dict):
        rec_s = float(res["fault_meta"].get("recovery_s", 0.0) or 0.0)

    return {
        "scenario": scenario_name,
        "seed": seed,
        "deployment_label": DEPLOYMENT_LABEL,
        "wall_s": res["wall_s"],
        "recovery_s": round(rec_s, 4),
        "late_acks": res["late_acks"],
        "conflicts": res["conflicts"],
        "expired_redeliveries": res["expired_redeliveries"],
        "parity_ok": res["results_checksum"] == seq_checksum,
        "all_passed": bool(res["invariant_report"].all_passed),
        "invariants": res["invariants"],
        "extra": res.get("fault_meta") or {},
    }


def run_chaos_suite(
    schedule_path: str | Path | None = None,
    scenario: str | None = None,
    repeats: int = 1,
    max_seqs: int = 16,
    seed: int = 42,
) -> dict[str, Any]:
    """Run one or all chaos fault scenarios from ``tier1_faults.yaml`` and verify I1–I7."""
    path = Path(schedule_path) if schedule_path else DEFAULT_SCHEDULE_PATH
    sched = load_schedule(path) if path.exists() else {"scenarios": []}
    raw_scenarios = sched.get("scenarios") or []

    if scenario:
        selected = [s for s in raw_scenarios if s.get("id") == scenario]
        if not selected:
            selected = [{"id": scenario, "seeds": [seed + i for i in range(repeats)]}]
    else:
        selected = list(raw_scenarios)

    results: list[dict[str, Any]] = []
    for entry in selected:
        sid = str(entry["id"])
        seeds = list(entry.get("seeds") or [])
        for r in range(max(1, int(repeats))):
            s_val = int(seeds[r]) if r < len(seeds) else (seed + r)
            res = asyncio.run(
                run_fault_scenario(sid, seed=s_val, max_seqs=max_seqs)
            )
            results.append(res)

    all_passed = all(r["all_passed"] for r in results)
    return {
        "deployment_label": DEPLOYMENT_LABEL,
        "schedule": str(path),
        "all_passed": all_passed,
        "n_runs": len(results),
        "n_passed": sum(1 for r in results if r["all_passed"]),
        "results": results,
    }


# ------------------------------------------------------------------ Benchmark Suite
async def _exp1_scaling(
    quick: bool,
    reps: int,
    csv_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    max_seqs = 16 if quick else None
    batch_size = 8 if quick else 25
    p_list = [1, 2, 4] if quick else [1, 2, 4, 8]
    versions = Versions()
    ds = Dataset(max_seqs=max_seqs)

    # Config A (sequential baseline)
    tasks_a = build_dag_manifest(
        versions,
        ds,
        batch_size=batch_size,
        mode="sequential",
        workers=1,
        include_extract_align=True,
        include_aggregate=True,
    )
    a_walls: list[float] = []
    seq_checksum = ""
    for rep in range(reps):
        t0 = time.perf_counter()
        res_a, _ = run_sequential_v2(
            tasks_a, Ctx(SnapshotSource(), NullCache(), ds, worker="seq-A")
        )
        w_s = time.perf_counter() - t0
        a_walls.append(w_s)
        seq_checksum = results_checksum(res_a)
        csv_rows.append(
            {
                "experiment": "scaling",
                "deployment": DEPLOYMENT_LABEL,
                "config": "A",
                "mode": "sequential",
                "n_nodes": 0,
                "workers": 1,
                "batch_size": batch_size,
                "rep": rep,
                "wall_s": round(w_s, 4),
                "throughput": round(len(tasks_a) / max(w_s, 1e-6), 2),
                "upstream_requests": "",
                "cache_hit_ratio": "",
                "late_acks": 0,
                "conflicts": 0,
                "parity_ok": True,
                "invariants_ok": True,
                "note": f"max_seqs={max_seqs or 'all'}",
            }
        )
    t_a_med = statistics.median(a_walls)

    configs_spec = [
        ("B", "static", 3, "off"),
        ("B-rr", "static_rr", 3, "off"),
        ("C", "dynamic", 3, "off"),
        ("D", "dynamic", 3, "sharded_sf"),
        ("F", "dynamic", 1, "off"),
    ]

    wall_by_cfg_p: dict[str, dict[int, list[float]]] = {
        c[0]: {p: [] for p in p_list} for c in configs_spec
    }
    invariants_ok = True

    for label, mode, n_nodes, cache_kind in configs_spec:
        for p in p_list:
            tasks = build_dag_manifest(
                versions,
                ds,
                batch_size=batch_size,
                mode=mode,
                workers=p,
                include_extract_align=True,
                include_aggregate=True,
            )
            for rep in range(reps):
                if cache_kind == "sharded_sf":
                    shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
                    cache: Any = ShardedCache(shards, vnodes=128, singleflight=True)
                else:
                    cache = NullCache()
                async with LocalCluster(n_nodes=n_nodes) as cluster:
                    res = await cluster.submit_and_run(
                        tasks,
                        workers=p,
                        mode=mode,
                        cache=cache,
                        lease_s=2.0,
                        dataset=ds,
                        reference_checksum=seq_checksum,
                        versions=versions,
                    )
                wall_by_cfg_p[label][p].append(res["wall_s"])
                inv_ok = bool(res["invariant_report"].all_passed)
                invariants_ok = invariants_ok and inv_ok
                csv_rows.append(
                    {
                        "experiment": "scaling",
                        "deployment": DEPLOYMENT_LABEL,
                        "config": label,
                        "mode": mode,
                        "n_nodes": n_nodes,
                        "workers": p,
                        "batch_size": batch_size,
                        "rep": rep,
                        "wall_s": res["wall_s"],
                        "throughput": round(len(tasks) / max(res["wall_s"], 1e-6), 2),
                        "upstream_requests": res["upstream_requests"],
                        "cache_hit_ratio": res["cache_hit_ratio"],
                        "late_acks": res["late_acks"],
                        "conflicts": res["conflicts"],
                        "parity_ok": res["results_checksum"] == seq_checksum,
                        "invariants_ok": inv_ok,
                        "note": f"max_seqs={max_seqs or 'all'}",
                    }
                )

    medians: dict[str, dict[str, float]] = {"A": {"1": round(t_a_med, 4)}}
    speedups: dict[str, dict[str, float]] = {}
    for label, _, _, _ in configs_spec:
        medians[label] = {}
        speedups[label] = {}
        for p in p_list:
            med = statistics.median(wall_by_cfg_p[label][p])
            medians[label][str(p)] = round(med, 4)
            speedups[label][str(p)] = round(t_a_med / max(med, 1e-6), 4)

    # Fit Amdahl's law to Config C relative to Config C at p=1 (isolating scaling from Raft fixed base)
    c_p1 = medians["C"]["1"]
    c_rel_speedups = [max(0.05, c_p1 / max(medians["C"][str(p)], 1e-6)) for p in p_list]
    amdahl = models.amdahl_fit(p_list, c_rel_speedups)
    gustafson = models.gustafson_speedup(p_list, amdahl["f"])

    return {
        "p_list": p_list,
        "max_seqs": max_seqs,
        "batch_size": batch_size,
        "seq_wall_s": round(t_a_med, 4),
        "seq_checksum": seq_checksum,
        "medians_wall_s": medians,
        "speedup_vs_A": speedups,
        "c_relative_speedups": [round(x, 4) for x in c_rel_speedups],
        "amdahl_fit": amdahl,
        "gustafson_speedup": (
            [round(x, 4) for x in gustafson]
            if isinstance(gustafson, list)
            else [round(float(gustafson), 4)]
        ),
        "invariants_ok": invariants_ok,
    }


async def _exp2_granularity(
    quick: bool,
    reps: int,
    csv_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    max_seqs = 40 if quick else None
    batch_sizes = [1, 5, 25, 100, 500]
    p = 4
    versions = Versions()
    ds = Dataset(max_seqs=max_seqs)
    total_seqs = sum(len(ds.seq_ids(s)) for s in ("DENV-1", "DENV-2", "DENV-3", "DENV-4"))

    # Sequential reference checksum (compare only so batch_size sweep matches §6.2 cleanly)
    ref_tasks = build_dag_manifest(
        versions,
        ds,
        batch_size=25,
        mode="sequential",
        workers=1,
        include_extract_align=False,
        include_aggregate=False,
        kinds=("compare",),
    )
    t_seq0 = time.perf_counter()
    seq_res, _ = run_sequential_v2(
        ref_tasks, Ctx(SnapshotSource(), NullCache(), ds, worker="seq-gran")
    )
    t_seq = time.perf_counter() - t_seq0
    seq_checksum = results_checksum(seq_res)

    measured: dict[int, list[float]] = {b: [] for b in batch_sizes}
    n_tasks_by_b: dict[int, int] = {}
    invariants_ok = True

    for b in batch_sizes:
        tasks = build_dag_manifest(
            versions,
            ds,
            batch_size=b,
            mode="dynamic",
            workers=p,
            include_extract_align=False,
            include_aggregate=False,
            kinds=("compare",),
        )
        n_tasks_by_b[b] = len(tasks)
        for rep in range(reps):
            async with LocalCluster(n_nodes=3) as cluster:
                res = await cluster.submit_and_run(
                    tasks,
                    workers=p,
                    mode="dynamic",
                    cache=NullCache(),
                    lease_s=2.0,
                    dataset=ds,
                    reference_checksum=seq_checksum,
                    versions=versions,
                )
            measured[b].append(res["wall_s"])
            inv_ok = bool(res["invariant_report"].all_passed)
            invariants_ok = invariants_ok and inv_ok
            csv_rows.append(
                {
                    "experiment": "granularity",
                    "deployment": DEPLOYMENT_LABEL,
                    "config": "C",
                    "mode": "dynamic",
                    "n_nodes": 3,
                    "workers": p,
                    "batch_size": b,
                    "rep": rep,
                    "wall_s": res["wall_s"],
                    "throughput": round(len(tasks) / max(res["wall_s"], 1e-6), 2),
                    "upstream_requests": res["upstream_requests"],
                    "cache_hit_ratio": "",
                    "late_acks": res["late_acks"],
                    "conflicts": res["conflicts"],
                    "parity_ok": res["results_checksum"] == seq_checksum,
                    "invariants_ok": inv_ok,
                    "note": f"N={total_seqs}",
                }
            )

    med_by_b = {b: round(statistics.median(measured[b]), 4) for b in batch_sizes}
    best_b = min(batch_sizes, key=lambda b: med_by_b[b])

    # Estimate per-item cost t and per-task Raft+HTTP overhead c from measurements
    t_item = max(1e-5, t_seq / max(total_seqs, 1))
    # From b=1 vs b=25: excess time at b=1 is roughly N*c/(1*p)
    c_est = max(
        0.001,
        (med_by_b[1] - min(med_by_b[25], med_by_b[100])) * p / max(total_seqs, 1),
    )
    opt = models.optimal_granularity(N=total_seqs, t=t_item, c=c_est, p=p)
    predicted_by_b = {b: round(opt["predict"](b), 4) for b in batch_sizes}

    return {
        "N": total_seqs,
        "p": p,
        "batch_sizes": batch_sizes,
        "n_tasks_by_b": {str(k): v for k, v in n_tasks_by_b.items()},
        "measured_wall_s": {str(k): v for k, v in med_by_b.items()},
        "predicted_wall_s": {str(k): v for k, v in predicted_by_b.items()},
        "measured_best_b": best_b,
        "model_b_star": round(opt["b_star"], 2),
        "model_t_min_s": round(opt["t_min"], 4),
        "estimated_t_s": round(t_item, 6),
        "estimated_c_s": round(c_est, 6),
        "invariants_ok": invariants_ok,
    }


async def _exp3_consensus_overhead(
    quick: bool,
    reps: int,
    csv_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    batch_list = [1, 8, 64]
    rtt_list_ms = [0.0, 10.0, 50.0]
    results_grid: list[dict[str, Any]] = []

    # Measure baseline single-node (Config F, n=1, RTT=0)
    f_throughputs: list[float] = []
    for rep in range(reps):
        async with LocalCluster(
            n_nodes=1,
            raft_kwargs={"group_commit_max_batch": 64, "group_commit_wait_ms": 1.0, "fsync": False},
        ) as cluster:
            leader = await cluster.wait_for_leader()
            n_cmds = 64
            t0 = time.perf_counter()
            await asyncio.gather(
                *[leader.raft.propose({"op": "NOOP", "now": time.time()}) for _ in range(n_cmds)]
            )
            dt = max(time.perf_counter() - t0, 1e-6)
            tps = n_cmds / dt
            f_throughputs.append(tps)
            csv_rows.append(
                {
                    "experiment": "consensus_overhead",
                    "deployment": DEPLOYMENT_LABEL,
                    "config": "F",
                    "mode": "propose_burst",
                    "n_nodes": 1,
                    "workers": n_cmds,
                    "batch_size": 64,
                    "rep": rep,
                    "wall_s": round(dt, 4),
                    "throughput": round(tps, 2),
                    "upstream_requests": "",
                    "cache_hit_ratio": "",
                    "late_acks": 0,
                    "conflicts": 0,
                    "parity_ok": True,
                    "invariants_ok": True,
                    "note": "rtt_ms=0.0",
                }
            )
    f_tps_med = round(statistics.median(f_throughputs), 2)

    # Calibrate effective local commit service time t_local from n=3, B=1, RTT=0
    t_local_s = 0.002

    for rtt_ms in rtt_list_ms:
        for B in batch_list:
            tps_runs: list[float] = []
            # Keep B=1, RTT=50ms fast (~0.6s) while measuring steady-state throughput
            n_cmds = 10 if (B == 1 and rtt_ms >= 40.0) else (24 if B == 1 else (48 if B == 8 else 64))
            if not quick:
                n_cmds = min(128, n_cmds * 2)
            for rep in range(reps):
                ff = FaultFilter(seed=42 + rep)
                if rtt_ms > 0.0:
                    # One-way delay = RTT / 2 (round-trip ≈ RTT)
                    ff.set_netem(delay_ms=rtt_ms / 2.0, loss_prob=0.0)
                wait_ms = 0.5 if B == 1 else 4.0
                async with LocalCluster(
                    n_nodes=3,
                    raft_kwargs={
                        "group_commit_max_batch": B,
                        "group_commit_wait_ms": wait_ms,
                        "heartbeat_ms": max(40, int(rtt_ms + 30)),
                        "election_timeout_min_ms": max(150, int(rtt_ms * 4 + 120)),
                        "election_timeout_max_ms": max(300, int(rtt_ms * 6 + 240)),
                        "fsync": False,
                    },
                    fault_filter=ff,
                ) as cluster:
                    leader = await cluster.wait_for_leader(timeout=10.0)
                    t0 = time.perf_counter()
                    if B == 1:
                        # Sequential proposals measure unbatched 1-command-per-RTT throughput
                        for _ in range(n_cmds):
                            await leader.raft.propose({"op": "NOOP", "now": time.time()})
                    else:
                        await asyncio.gather(
                            *[
                                leader.raft.propose({"op": "NOOP", "now": time.time()})
                                for _ in range(n_cmds)
                            ]
                        )
                    dt = max(time.perf_counter() - t0, 1e-6)
                    tps = n_cmds / dt
                    tps_runs.append(tps)
                    csv_rows.append(
                        {
                            "experiment": "consensus_overhead",
                            "deployment": DEPLOYMENT_LABEL,
                            "config": f"Raft3-B{B}",
                            "mode": "propose_burst",
                            "n_nodes": 3,
                            "workers": n_cmds,
                            "batch_size": B,
                            "rep": rep,
                            "wall_s": round(dt, 4),
                            "throughput": round(tps, 2),
                            "upstream_requests": "",
                            "cache_hit_ratio": "",
                            "late_acks": 0,
                            "conflicts": 0,
                            "parity_ok": True,
                            "invariants_ok": True,
                            "note": f"rtt_ms={rtt_ms}",
                        }
                    )
            med_tps = statistics.median(tps_runs)
            if rtt_ms == 0.0 and B == 1:
                t_local_s = max(0.0005, 1.0 / max(med_tps, 1.0))
            pred_tps = models.raft_commit_throughput(B, rtt_ms / 1000.0, t_local_s)
            results_grid.append(
                {
                    "n_nodes": 3,
                    "B": B,
                    "rtt_ms": rtt_ms,
                    "measured_cmds_per_s": round(med_tps, 2),
                    "model_cmds_per_s": round(pred_tps, 2),
                }
            )

    return {
        "config_F_cmds_per_s": f_tps_med,
        "calibrated_t_local_s": round(t_local_s, 6),
        "batch_sizes": batch_list,
        "rtt_list_ms": rtt_list_ms,
        "grid": results_grid,
    }


async def _exp4_cache_and_hashing(
    quick: bool,
    reps: int,
    csv_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    sim_latency_ms = 15.0  # Explicitly labelled SIMULATED retrieval latency
    versions = Versions()
    ds = Dataset(max_seqs=10)
    tasks = build_dag_manifest(
        versions,
        ds,
        batch_size=10,
        mode="dynamic",
        workers=4,
        include_extract_align=False,
        include_aggregate=False,
        kinds=("provenance", "reference_profile"),
    )
    seq_res, _ = run_sequential_v2(
        tasks, Ctx(SnapshotSource(), NullCache(), ds, worker="seq-cache")
    )
    seq_checksum = results_checksum(seq_res)

    cache_modes = [
        ("off", False, False),
        ("sharded_sf_off", True, False),
        ("sharded_sf_on", True, True),
    ]
    cache_summary: dict[str, dict[str, Any]] = {}
    invariants_ok = True

    for cname, use_sharded, sf in cache_modes:
        upstreams: list[int] = []
        hit_ratios: list[float] = []
        walls: list[float] = []
        coalesced_list: list[int] = []
        for rep in range(reps):
            if use_sharded:
                shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
                cache: Any = ShardedCache(shards, vnodes=128, singleflight=sf)
            else:
                cache = NullCache()
            async with LocalCluster(n_nodes=3) as cluster:
                res = await cluster.submit_and_run(
                    tasks,
                    workers=4,
                    mode="dynamic",
                    cache=cache,
                    lease_s=2.0,
                    dataset=ds,
                    reference_checksum=seq_checksum,
                    versions=versions,
                    sim_latency_ms=sim_latency_ms,
                )
            upstreams.append(res["upstream_requests"])
            hit_ratios.append(res["cache_hit_ratio"])
            walls.append(res["wall_s"])
            coalesced_list.append(int(res["cache_stats"].get("singleflight_coalesced", 0)))
            inv_ok = bool(res["invariant_report"].all_passed)
            invariants_ok = invariants_ok and inv_ok
            csv_rows.append(
                {
                    "experiment": "cache_singleflight",
                    "deployment": DEPLOYMENT_LABEL,
                    "config": cname,
                    "mode": "dynamic",
                    "n_nodes": 3,
                    "workers": 4,
                    "batch_size": 10,
                    "rep": rep,
                    "wall_s": res["wall_s"],
                    "throughput": round(len(tasks) / max(res["wall_s"], 1e-6), 2),
                    "upstream_requests": res["upstream_requests"],
                    "cache_hit_ratio": res["cache_hit_ratio"],
                    "late_acks": res["late_acks"],
                    "conflicts": res["conflicts"],
                    "parity_ok": res["results_checksum"] == seq_checksum,
                    "invariants_ok": inv_ok,
                    "note": f"SIMULATED sim_latency_ms={sim_latency_ms}",
                }
            )
        cache_summary[cname] = {
            "upstream_requests": int(round(statistics.median(upstreams))),
            "cache_hit_ratio": round(statistics.median(hit_ratios), 4),
            "singleflight_coalesced": int(round(statistics.median(coalesced_list))),
            "wall_s": round(statistics.median(walls), 4),
        }

    # Consistent hashing ring sweep V in {1, 16, 128, 256}
    v_list = [1, 16, 128, 256]
    m_shards = 3
    nodes = [f"shard-{i}" for i in range(m_shards)]
    keys = [f"align:seq{i:05d}:NC_001477.1:std=v1" for i in range(2000)]
    expected_remap = models.consistent_hash_expected_remap(m_shards)
    mod_remap = modulo_remap_fraction(nodes, keys, removed_node="shard-0")

    ring_rows: list[dict[str, Any]] = []
    for V in v_list:
        ring = ConsistentHashRing(nodes, vnodes=V)
        imb = ring.imbalance(keys)
        remap = ring.remap_fraction(keys, removed_node="shard-0")
        ring_rows.append(
            {
                "vnodes": V,
                "m": m_shards,
                "imbalance_max_over_mean": round(imb, 4),
                "remap_fraction": round(remap, 4),
                "theory_consistent_1_over_m": round(expected_remap["consistent_hash"], 4),
                "modulo_remap_measured": round(mod_remap, 4),
                "theory_modulo_m_minus_1_over_m": round(expected_remap["modulo"], 4),
            }
        )
        csv_rows.append(
            {
                "experiment": "consistent_hashing",
                "deployment": DEPLOYMENT_LABEL,
                "config": f"V={V}",
                "mode": "ring_sweep",
                "n_nodes": m_shards,
                "workers": 0,
                "batch_size": len(keys),
                "rep": 0,
                "wall_s": 0.0,
                "throughput": "",
                "upstream_requests": "",
                "cache_hit_ratio": "",
                "late_acks": 0,
                "conflicts": 0,
                "parity_ok": True,
                "invariants_ok": True,
                "note": f"imbalance={imb:.4f};remap={remap:.4f};modulo={mod_remap:.4f}",
            }
        )

    return {
        "sim_latency_ms": sim_latency_ms,
        "simulated_label": "SIMULATED retrieval latency (snapshot source)",
        "cache_modes": cache_summary,
        "consistent_hashing": {
            "m": m_shards,
            "n_keys": len(keys),
            "v_list": v_list,
            "rows": ring_rows,
        },
        "invariants_ok": invariants_ok,
    }


async def _exp5_fault_matrix(
    quick: bool,
    reps: int,
    csv_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    max_seqs = 6 if quick else 25
    batch_size = 3 if quick else 15
    fault_reps = 1 if quick else max(2, reps)
    scenario_summaries: list[dict[str, Any]] = []
    all_ok = True

    for idx, sc in enumerate(BENCH_FAULT_SCENARIOS):
        rec_times: list[float] = []
        late_acks_list: list[int] = []
        conflicts_total = 0
        sc_ok = True
        for r in range(fault_reps):
            seed = 1000 + idx * 100 + r
            res = await run_fault_scenario(
                sc,
                seed=seed,
                max_seqs=max_seqs,
                batch_size=batch_size,
                lease_s=0.8,
            )
            rec_times.append(res["recovery_s"])
            late_acks_list.append(res["late_acks"])
            conflicts_total += int(res["conflicts"])
            sc_ok = sc_ok and bool(res["all_passed"])
            all_ok = all_ok and sc_ok
            csv_rows.append(
                {
                    "experiment": "fault_matrix",
                    "deployment": DEPLOYMENT_LABEL,
                    "config": sc,
                    "mode": "chaos",
                    "n_nodes": 3,
                    "workers": 3,
                    "batch_size": batch_size,
                    "rep": r,
                    "wall_s": res["wall_s"],
                    "throughput": "",
                    "upstream_requests": "",
                    "cache_hit_ratio": "",
                    "late_acks": res["late_acks"],
                    "conflicts": res["conflicts"],
                    "parity_ok": res["parity_ok"],
                    "invariants_ok": res["all_passed"],
                    "note": f"recovery_s={res['recovery_s']};seed={seed}",
                }
            )
        scenario_summaries.append(
            {
                "scenario": sc,
                "reps": fault_reps,
                "recovery_s_median": round(statistics.median(rec_times), 4),
                "recovery_s_max": round(max(rec_times), 4),
                "late_acks_total": sum(late_acks_list),
                "conflicts_total": conflicts_total,
                "all_passed": sc_ok,
            }
        )

    bounds = models.recovery_time_bounds(L=0.8, T_x=0.08, T_redo=0.15, T_e_min=0.12, T_e_max=0.24, rtt=0.005, grace=0.8)
    return {
        "scenarios": scenario_summaries,
        "all_passed": all_ok,
        "recovery_bounds": bounds,
    }


# ------------------------------------------------------------------ Plotting
def _generate_plots(summary: dict[str, Any], out_dir: Path) -> list[str]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    written: list[str] = []
    dep_tag = summary.get("deployment_label", DEPLOYMENT_LABEL)

    # 1. scaling.png
    exp1 = summary["experiments"]["scaling"]
    p_list = exp1["p_list"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.2))
    for cfg in ("B", "B-rr", "C", "D", "F"):
        ys = [exp1["medians_wall_s"][cfg][str(p)] for p in p_list]
        ax1.plot(p_list, ys, marker="o", label=cfg)
    ax1.axhline(exp1["seq_wall_s"], linestyle="--", color="black", label="A (seq)")
    ax1.set_title(f"Wall Time vs Workers ({dep_tag})")
    ax1.set_xlabel("Workers (p)")
    ax1.set_ylabel("Wall time (s)")
    ax1.legend(fontsize=8)
    ax1.grid(True, alpha=0.3)

    ax2.plot(p_list, exp1["c_relative_speedups"], marker="o", label="Config C (measured rel.)")
    ax2.plot(p_list, exp1["amdahl_fit"]["predicted"], linestyle="--", label=f"Amdahl fit (f={exp1['amdahl_fit']['f']:.2f})")
    ax2.plot(p_list, exp1["gustafson_speedup"], linestyle=":", label="Gustafson S_G(p)")
    ax2.set_title("Speedup vs Amdahl & Gustafson")
    ax2.set_xlabel("Workers (p)")
    ax2.set_ylabel("Speedup")
    ax2.legend(fontsize=8)
    ax2.grid(True, alpha=0.3)
    fig.tight_layout()
    p_path = out_dir / "scaling.png"
    fig.savefig(p_path, dpi=140)
    plt.close(fig)
    written.append(str(p_path))

    # 2. granularity.png
    exp2 = summary["experiments"]["granularity"]
    bs = exp2["batch_sizes"]
    meas_y = [exp2["measured_wall_s"][str(b)] for b in bs]
    pred_y = [exp2["predicted_wall_s"][str(b)] for b in bs]
    fig, ax = plt.subplots(figsize=(6.5, 4.2))
    ax.plot(bs, meas_y, marker="o", label="Measured (Config C, Raft x3)")
    ax.plot(bs, pred_y, linestyle="--", marker="x", label="§6.2 Model T(b)")
    ax.axvline(exp2["model_b_star"], linestyle=":", color="red", label=f"b* = {exp2['model_b_star']:.1f}")
    ax.set_xscale("log")
    ax.set_title(f"Task Granularity Sweep ({dep_tag})")
    ax.set_xlabel("Batch size b (sequences/task, log scale)")
    ax.set_ylabel("Wall time (s)")
    ax.legend(fontsize=8)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    p_path = out_dir / "granularity.png"
    fig.savefig(p_path, dpi=140)
    plt.close(fig)
    written.append(str(p_path))

    # 3. consensus_overhead.png
    exp3 = summary["experiments"]["consensus_overhead"]
    fig, ax = plt.subplots(figsize=(6.8, 4.2))
    for B in exp3["batch_sizes"]:
        pts = [g for g in exp3["grid"] if g["B"] == B]
        xs = [g["rtt_ms"] for g in pts]
        ys_m = [g["measured_cmds_per_s"] for g in pts]
        ys_t = [g["model_cmds_per_s"] for g in pts]
        line = ax.plot(xs, ys_m, marker="o", label=f"Measured B={B}")
        ax.plot(xs, ys_t, linestyle="--", color=line[0].get_color(), alpha=0.7, label=f"Model B={B}")
    ax.axhline(exp3["config_F_cmds_per_s"], linestyle=":", color="gray", label="Config F (n=1, RTT=0)")
    ax.set_yscale("log")
    ax.set_title(f"Consensus Commit Throughput vs RTT & Group Commit ({dep_tag})")
    ax.set_xlabel("Injected RTT (ms)")
    ax.set_ylabel("Committed commands / s (log)")
    ax.legend(fontsize=7, ncol=2)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    p_path = out_dir / "consensus_overhead.png"
    fig.savefig(p_path, dpi=140)
    plt.close(fig)
    written.append(str(p_path))

    # 4. cache_singleflight.png
    exp4 = summary["experiments"]["cache_and_hashing"]
    cmodes = ["off", "sharded_sf_off", "sharded_sf_on"]
    labels = ["Cache Off", "Sharded (SF off)", "Sharded (SF on)"]
    upstreams = [exp4["cache_modes"][m]["upstream_requests"] for m in cmodes]
    hit_ratios = [exp4["cache_modes"][m]["cache_hit_ratio"] * 100.0 for m in cmodes]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.5, 4.0))
    ax1.bar(labels, upstreams, color=["#888888", "#4C78A8", "#54A24B"])
    ax1.set_title(f"Upstream Requests (SIMULATED {exp4['sim_latency_ms']}ms)")
    ax1.set_ylabel("Upstream fetches")
    ax1.grid(True, axis="y", alpha=0.3)

    ax2.bar(labels, hit_ratios, color=["#888888", "#4C78A8", "#54A24B"])
    ax2.set_title("Cache Hit Ratio (%)")
    ax2.set_ylabel("Hit ratio (%)")
    ax2.set_ylim(0, 105)
    ax2.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    p_path = out_dir / "cache_singleflight.png"
    fig.savefig(p_path, dpi=140)
    plt.close(fig)
    written.append(str(p_path))

    # 5. consistent_hashing.png
    ch = exp4["consistent_hashing"]
    vs = [r["vnodes"] for r in ch["rows"]]
    imbs = [r["imbalance_max_over_mean"] for r in ch["rows"]]
    remaps = [r["remap_fraction"] for r in ch["rows"]]
    th_ch = ch["rows"][0]["theory_consistent_1_over_m"]
    th_mod = ch["rows"][0]["theory_modulo_m_minus_1_over_m"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.8, 4.0))
    ax1.plot(vs, imbs, marker="o", color="#4C78A8")
    ax1.axhline(1.0, linestyle="--", color="gray", label="Ideal (1.0)")
    ax1.set_xscale("log", base=2)
    ax1.set_title(f"Ring Load Imbalance vs Vnodes (m={ch['m']})")
    ax1.set_xlabel("Virtual nodes V (log2)")
    ax1.set_ylabel("max / mean")
    ax1.legend(fontsize=8)
    ax1.grid(True, alpha=0.3)

    ax2.plot(vs, remaps, marker="o", label="Consistent hash (measured)")
    ax2.axhline(th_ch, linestyle="--", color="green", label=f"Theory 1/m = {th_ch:.3f}")
    ax2.axhline(th_mod, linestyle=":", color="red", label=f"Modulo (m-1)/m = {th_mod:.3f}")
    ax2.set_xscale("log", base=2)
    ax2.set_ylim(0, 0.9)
    ax2.set_title("Key Remap Fraction on 1-Shard Failure")
    ax2.set_xlabel("Virtual nodes V (log2)")
    ax2.set_ylabel("Remapped key fraction")
    ax2.legend(fontsize=8)
    ax2.grid(True, alpha=0.3)
    fig.tight_layout()
    p_path = out_dir / "consistent_hashing.png"
    fig.savefig(p_path, dpi=140)
    plt.close(fig)
    written.append(str(p_path))

    # 6. recovery_times.png
    exp5 = summary["experiments"]["fault_matrix"]
    scs = [s["scenario"] for s in exp5["scenarios"]]
    recs = [s["recovery_s_median"] for s in exp5["scenarios"]]
    colors = ["#54A24B" if s["all_passed"] else "#E45756" for s in exp5["scenarios"]]
    fig, ax = plt.subplots(figsize=(9.0, 4.8))
    y_pos = list(range(len(scs)))
    ax.barh(y_pos, recs, color=colors)
    ax.set_yticks(y_pos)
    ax.set_yticklabels(scs, fontsize=8)
    ax.invert_yaxis()
    ax.axvline(
        exp5["recovery_bounds"]["worker_upper_s"],
        linestyle="--",
        color="#4C78A8",
        label=f"Worker bound ({exp5['recovery_bounds']['worker_upper_s']:.2f}s)",
    )
    ax.axvline(
        exp5["recovery_bounds"]["leader_upper_s"],
        linestyle=":",
        color="#F58518",
        label=f"Leader bound ({exp5['recovery_bounds']['leader_upper_s']:.2f}s)",
    )
    ax.set_title(f"Fault Recovery Times & I1–I7 Pass Status ({dep_tag})")
    ax.set_xlabel("Measured recovery time (s)")
    ax.legend(fontsize=8)
    ax.grid(True, axis="x", alpha=0.3)
    fig.tight_layout()
    p_path = out_dir / "recovery_times.png"
    fig.savefig(p_path, dpi=140)
    plt.close(fig)
    written.append(str(p_path))

    return written


# ------------------------------------------------------------------ Markdown Summary
def _write_summary_md(summary: dict[str, Any], out_path: Path) -> None:
    dep = summary["deployment_label"]
    exp1 = summary["experiments"]["scaling"]
    exp2 = summary["experiments"]["granularity"]
    exp3 = summary["experiments"]["consensus_overhead"]
    exp4 = summary["experiments"]["cache_and_hashing"]
    exp5 = summary["experiments"]["fault_matrix"]

    lines: list[str] = [
        f"# dsaudit v2 Benchmark Summary (`{dep}`)",
        "",
        f"- **Deployment label**: `{dep}` (all control nodes and workers run over real loopback TCP sockets on a single host)",
        f"- **Mode**: `{'quick' if summary['quick'] else 'full'}` (`reps={summary['reps']}`)",
        f"- **All invariants (I1–I7) passed**: `{summary['all_invariants_passed']}`",
        f"- **Total benchmark runtime**: `{summary['total_wall_s']:.2f}s`",
        "",
        "## 1. Scaling & Configuration Comparison",
        "",
        f"Sequential baseline (Config A, `max_seqs={exp1['max_seqs'] or 'all'}`, `b={exp1['batch_size']}`): **{exp1['seq_wall_s']:.4f}s**",
        "",
        "| Config | " + " | ".join(f"p={p} wall (s)" for p in exp1["p_list"]) + " |",
        "|---|" + "|".join("---:" for _ in exp1["p_list"]) + "|",
    ]
    for cfg in ("B", "B-rr", "C", "D", "F"):
        vals = " | ".join(f"{exp1['medians_wall_s'][cfg][str(p)]:.4f}" for p in exp1["p_list"])
        lines.append(f"| {cfg} | {vals} |")

    af = exp1["amdahl_fit"]
    lines += [
        "",
        f"- **Amdahl fit (Config C relative speedup)**: `f = {af['f']:.4f}`, `S_inf = {af['s_inf']:.2f}`, `R^2 = {af['r2']:.4f}`",
        f"- **Gustafson scaled speedup** for `p={exp1['p_list']}`: `{exp1['gustafson_speedup']}`",
        "",
        "## 2. Granularity Sweep (Config C, Raft x3, `p=4`)",
        "",
        f"Estimated `t = {exp2['estimated_t_s']}s`, `c = {exp2['estimated_c_s']}s`, `N = {exp2['N']}` → Model `b* = {exp2['model_b_star']}` (measured optimum `b = {exp2['measured_best_b']}`).",
        "",
        "| Batch size `b` | Tasks | Measured wall (s) | §6.2 Model T(b) (s) |",
        "|---:|---:|---:|---:|",
    ]
    for b in exp2["batch_sizes"]:
        lines.append(
            f"| {b} | {exp2['n_tasks_by_b'][str(b)]} | "
            f"{exp2['measured_wall_s'][str(b)]:.4f} | {exp2['predicted_wall_s'][str(b)]:.4f} |"
        )

    lines += [
        "",
        "## 3. Consensus Overhead (Config F vs Raft n=3)",
        "",
        f"Config F (`n=1`, `RTT=0ms`): **{exp3['config_F_cmds_per_s']:.1f} cmds/s**",
        "",
        "| RTT (ms) | Group-commit B | Measured (cmds/s) | §6.6 Model B/(RTT+t) (cmds/s) |",
        "|---:|---:|---:|---:|",
    ]
    for row in exp3["grid"]:
        lines.append(
            f"| {row['rtt_ms']:.0f} | {row['B']} | "
            f"{row['measured_cmds_per_s']:.1f} | {row['model_cmds_per_s']:.1f} |"
        )

    lines += [
        "",
        f"## 4. Cache, Single-Flight (*{exp4['simulated_label']}*, `sim_latency_ms={exp4['sim_latency_ms']}`) & Consistent Hashing",
        "",
        "| Cache Mode | Upstream Requests | Hit Ratio | Coalesced (SF) | Wall (s) |",
        "|---|---:|---:|---:|---:|",
    ]
    for mode_name, vals in exp4["cache_modes"].items():
        lines.append(
            f"| {mode_name} | {vals['upstream_requests']} | {vals['cache_hit_ratio']:.3f} | "
            f"{vals['singleflight_coalesced']} | {vals['wall_s']:.4f} |"
        )

    lines += [
        "",
        f"Consistent-hash ring (`m={exp4['consistent_hashing']['m']}`, `keys={exp4['consistent_hashing']['n_keys']}`):",
        "",
        "| Vnodes V | Imbalance (max/mean) | Remap (measured) | Theory 1/m | Modulo (measured) | Theory (m-1)/m |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for r in exp4["consistent_hashing"]["rows"]:
        lines.append(
            f"| {r['vnodes']} | {r['imbalance_max_over_mean']:.4f} | "
            f"{r['remap_fraction']:.4f} | {r['theory_consistent_1_over_m']:.4f} | "
            f"{r['modulo_remap_measured']:.4f} | {r['theory_modulo_m_minus_1_over_m']:.4f} |"
        )

    lines += [
        "",
        "## 5. Fault-Injection Matrix (I1–I7 Verified)",
        "",
        "| Scenario | Median Recovery (s) | Max Recovery (s) | Late ACKs | Conflicts | I1–I7 Pass |",
        "|---|---:|---:|---:|---:|:---:|",
    ]
    for s in exp5["scenarios"]:
        badge = "PASS" if s["all_passed"] else "FAIL"
        lines.append(
            f"| `{s['scenario']}` | {s['recovery_s_median']:.4f} | "
            f"{s['recovery_s_max']:.4f} | {s['late_acks_total']} | "
            f"{s['conflicts_total']} | {badge} |"
        )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ Public Driver
async def _run_bench_v2_async(
    out_dir: str | Path = "bench_results/v2",
    quick: bool = True,
    reps: int | None = None,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    n_reps = int(reps) if reps is not None else (1 if quick else 3)
    csv_rows: list[dict[str, Any]] = []

    t_start = time.perf_counter()
    exp1 = await _exp1_scaling(quick=quick, reps=n_reps, csv_rows=csv_rows)
    exp2 = await _exp2_granularity(quick=quick, reps=n_reps, csv_rows=csv_rows)
    exp3 = await _exp3_consensus_overhead(quick=quick, reps=n_reps, csv_rows=csv_rows)
    exp4 = await _exp4_cache_and_hashing(quick=quick, reps=n_reps, csv_rows=csv_rows)
    exp5 = await _exp5_fault_matrix(quick=quick, reps=n_reps, csv_rows=csv_rows)
    total_wall_s = time.perf_counter() - t_start

    all_inv_ok = bool(
        exp1["invariants_ok"]
        and exp2["invariants_ok"]
        and exp4["invariants_ok"]
        and exp5["all_passed"]
    )

    summary: dict[str, Any] = {
        "deployment_label": DEPLOYMENT_LABEL,
        "quick": bool(quick),
        "reps": n_reps,
        "total_wall_s": round(total_wall_s, 3),
        "all_invariants_passed": all_inv_ok,
        "experiments": {
            "scaling": exp1,
            "granularity": exp2,
            "consensus_overhead": exp3,
            "cache_and_hashing": exp4,
            "fault_matrix": exp5,
        },
        "models_baseline": models.summarize_models(),
    }

    # Write CSV
    csv_path = out / "bench_v2_runs.csv"
    fieldnames = [
        "experiment",
        "deployment",
        "config",
        "mode",
        "n_nodes",
        "workers",
        "batch_size",
        "rep",
        "wall_s",
        "throughput",
        "upstream_requests",
        "cache_hit_ratio",
        "late_acks",
        "conflicts",
        "parity_ok",
        "invariants_ok",
        "note",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for row in csv_rows:
            w.writerow(row)

    # Generate 6 Matplotlib PNG plots
    plots = _generate_plots(summary, out)
    summary["artifacts"] = {
        "csv": str(csv_path),
        "summary_json": str(out / "summary.json"),
        "summary_md": str(out / "summary.md"),
        "plots": plots,
    }

    # Write summary.json & summary.md
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, default=str), encoding="utf-8"
    )
    _write_summary_md(summary, out / "summary.md")
    return summary


def run_bench_v2(
    out_dir: str = "bench_results/v2",
    quick: bool = True,
    reps: int | None = None,
) -> dict[str, Any]:
    """Run all 5 v2 benchmark suites, write CSV/JSON/MD summaries and 6 PNG figures."""
    return asyncio.run(_run_bench_v2_async(out_dir=out_dir, quick=quick, reps=reps))
