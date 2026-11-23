"""Coordinator: builds the manifest, runs one configuration, collects metrics.

Configurations (proposal section 4.9):
  A  mode=sequential                          single process, no queue, no cache
  B  mode=static,  cache=off                  fixed block partition, 1 per worker
  C  mode=dynamic, cache=off                  shared queue, competing consumers
  D  mode=dynamic, cache=redis                C plus the version-aware cache
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing as mp
import os
import shutil
import signal
import socket
import subprocess
import time
from dataclasses import asdict, dataclass, field

from .cache import make_cache
from .config import DEFAULT_VERSIONS, Versions
from .store import Store, canonical
from .tasks import Ctx, Dataset, build_manifest
from .worker import make_source, run_task, worker_main


@dataclass
class RunConfig:
    mode: str = "dynamic"            # sequential | static | dynamic
    workers: int = 4
    cache: str = "off"               # off | redis
    batch_size: int = 25
    prefetch: int = 1                # bounded: no worker hoards a backlog
    lease_s: float = 30.0
    max_attempts: int = 4
    source: str = "snapshot"         # snapshot | live
    sim_latency_ms: float = 0.0      # SIMULATED retrieval latency (snapshot)
    scale: int = 1                   # >1 replicates sequences: SYNTHETIC
    max_seqs: int | None = None      # nested subset: first N per serotype
    kinds: tuple = ("provenance", "reference_profile", "compare")
    run_dir: str = "runs/run"
    redis_url: str | None = None     # None: start a private redis-server
    keep_cache: bool = False         # do not flush Redis before the run
    kill_worker: bool = False        # failure injection (dynamic/static)
    kill_at: float = 0.3             # fraction of tasks done before the kill
    respawn: bool = False
    timeout_s: float = 900.0
    inject_every: int = 0            # test hook: transient fault on 1st attempt
    versions: Versions = field(default_factory=lambda: DEFAULT_VERSIONS)

    def worker_cfg(self) -> dict:
        d = asdict(self)
        d.pop("versions")
        return d


# --------------------------------------------------------------- utilities
def results_checksum(results: dict) -> str:
    """SHA-256 over every logical result's scientific content, key-sorted."""
    h = hashlib.sha256()
    for k in sorted(results):
        h.update(k.encode())
        h.update(b"\t")
        h.update(canonical(results[k]).encode())
        h.update(b"\n")
    return h.hexdigest()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PrivateRedis:
    """A throwaway redis-server for one run (no persistence)."""

    def __init__(self, maxmemory="512mb"):
        exe = shutil.which("redis-server")
        if not exe:
            raise RuntimeError("redis-server not found; use cache=off or "
                               "pass --redis-url")
        self.port = _free_port()
        self.proc = subprocess.Popen(
            [exe, "--port", str(self.port), "--bind", "127.0.0.1",
             "--save", "", "--appendonly", "no", "--maxmemory", maxmemory,
             "--maxmemory-policy", "allkeys-lru"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.url = f"redis://127.0.0.1:{self.port}/0"
        import redis
        r = redis.Redis.from_url(self.url)
        for _ in range(100):
            try:
                r.ping()
                return
            except Exception:
                time.sleep(0.05)
        raise RuntimeError("redis-server did not start")

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=5)


def redis_stats(url):
    import redis
    i = redis.Redis.from_url(url).info()
    return {"keyspace_hits": i.get("keyspace_hits", 0),
            "keyspace_misses": i.get("keyspace_misses", 0),
            "evicted_keys": i.get("evicted_keys", 0),
            "total_commands": i.get("total_commands_processed", 0)}


# ------------------------------------------------------------- sequential
def run_sequential(cfg: RunConfig, tasks: list, dataset: Dataset):
    """Reference implementation: same task functions, one process, no queue."""
    ctx = Ctx(make_source(cfg.worker_cfg(), cfg.run_dir),
              make_cache("off"), dataset, worker="sequential")
    results, nlog = {}, []
    for t in tasks:
        res, log = run_task(t, ctx, 1)
        for r in res:
            results[r["key"]] = r["data"]
        nlog.append(log)
    return results, nlog


# ------------------------------------------------------------ distributed
def run_distributed(cfg: RunConfig, tasks: list):
    os.makedirs(cfg.run_dir, exist_ok=True)
    db = os.path.join(cfg.run_dir, "audit.db")
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(db + ext):
            os.remove(db + ext)
    store = Store(db)
    store.set_meta("config", {**cfg.worker_cfg(),
                              "versions": cfg.versions.as_dict()})

    n = len(tasks)
    if cfg.mode == "static":
        for i, t in enumerate(tasks):     # contiguous blocks, fixed up front
            t["partition"] = i * cfg.workers // n
    store.submit(tasks)

    wcfg = cfg.worker_cfg()
    rds = None
    if cfg.cache == "redis":
        if cfg.redis_url:
            wcfg["redis_url"] = cfg.redis_url
        else:
            rds = PrivateRedis()
            wcfg["redis_url"] = rds.url
        if not cfg.keep_cache:
            import redis
            redis.Redis.from_url(wcfg["redis_url"]).flushall()
        rstats0 = redis_stats(wcfg["redis_url"])

    ctx = mp.get_context(
        "fork" if "fork" in mp.get_all_start_methods() else "spawn")
    procs: dict[str, mp.Process] = {}

    def spawn(i, wid):
        p = ctx.Process(target=worker_main,
                        args=(wid, i, cfg.run_dir, wcfg), name=wid)
        p.start()
        procs[wid] = p
        return wid

    t_start = time.time()
    for i in range(cfg.workers):
        spawn(i, f"w{i}")

    kill = {"done": False, "time": None, "victim": None, "inflight": None}
    status = "complete"
    try:
        while True:
            c = store.counts()
            if c["done"] + c["failed"] == c["total"]:
                break
            if cfg.kill_worker and not kill["done"] and \
                    c["done"] >= cfg.kill_at * c["total"]:
                inflight = store.inflight_by_worker()
                live = {w: k for w, k in inflight.items()
                        if w in procs and procs[w].is_alive()}
                if live:
                    victim = max(live, key=live.get)
                    procs[victim].kill()      # SIGKILL on POSIX, TerminateProcess on Windows
                    kill.update(done=True, time=time.time(), victim=victim,
                                inflight=live[victim])
                    if cfg.respawn:      # replacement inherits the partition
                        spawn(int(victim[1:]), victim + "r")
            if time.time() - t_start > cfg.timeout_s:
                status = "timeout"
                break
            if all(not p.is_alive() for p in procs.values()):
                c = store.counts()
                if c["done"] + c["failed"] < c["total"]:
                    status = "stranded"     # e.g. static partition's owner died
                break
            time.sleep(0.005)
    finally:
        for p in procs.values():
            p.join(timeout=5)
            if p.is_alive():
                p.kill()
    t_end = time.time()

    extra = {}
    if rds or cfg.cache == "redis":
        r1 = redis_stats(wcfg["redis_url"])
        extra["redis"] = {k: r1[k] - rstats0[k] for k in r1}
    if rds:
        rds.stop()
    return store, {"t_start": t_start, "t_end": t_end, "status": status,
                   "kill": kill, **extra}


# ---------------------------------------------------------------- metrics
def distributed_metrics(store: Store, cfg: RunConfig, timing: dict) -> dict:
    db = store.db
    c = store.counts()
    log = [dict(r) for r in db.execute("SELECT * FROM task_log")]
    ok = [r for r in log if r["outcome"] == "ok"]
    first = min((r["started"] for r in log), default=timing["t_start"])
    last = max((r["finished"] for r in log), default=timing["t_end"])

    busy: dict[str, float] = {}
    for r in log:
        busy[r["worker"]] = busy.get(r["worker"], 0.0) + (
            r["finished"] - r["started"])
    for i in range(cfg.workers):
        busy.setdefault(f"w{i}", 0.0)
    vals = list(busy.values())
    mean_busy = sum(vals) / len(vals) if vals else 0.0
    makespan = last - first
    hits = sum(r["cache_hits"] or 0 for r in ok)
    miss = sum(r["cache_misses"] or 0 for r in ok)

    done_attempts = {}
    for r in ok:
        done_attempts[r["task_id"]] = done_attempts.get(r["task_id"], 0) + 1
    redelivered = [r["task_id"] for r in db.execute(
        "SELECT task_id FROM tasks WHERE attempts>1")]
    w = db.execute("SELECT SUM(write_count-1) x, SUM(conflicts) y, "
                   "COUNT(*) n FROM results").fetchone()

    m = {
        "tasks_total": c["total"], "tasks_done": c["done"],
        "tasks_failed": c["failed"], "status": timing["status"],
        "wall_s": timing["t_end"] - timing["t_start"],
        "makespan_s": makespan,
        "startup_s": first - timing["t_start"],
        "throughput_tasks_per_s": c["done"] / (timing["t_end"]
                                               - timing["t_start"]),
        "worker_busy_s": {k: round(v, 4) for k, v in sorted(busy.items())},
        "busy_mean_s": mean_busy,
        "imbalance_ratio": (max(vals) / mean_busy) if mean_busy else None,
        "utilisation": (sum(vals) / (len(vals) * makespan))
        if makespan > 0 and vals else None,
        "cache_hits": hits, "cache_misses": miss,
        "cache_hit_ratio": hits / (hits + miss) if hits + miss else None,
        "cache_stale_rejected": sum(r["cache_stale"] or 0 for r in ok),
        "cache_lookup_s": sum(r["cache_s"] or 0 for r in ok),
        "upstream_requests": sum(r["upstream_requests"] or 0 for r in log),
        "attempts_total": len(log),
        "attempt_errors": sum(r["outcome"] == "error" for r in log),
        "tasks_redelivered": len(redelivered),
        "tasks_completed_more_than_once": sum(
            1 for v in done_attempts.values() if v > 1),
        "logical_results": w["n"],
        "extra_writes_of_same_result": w["x"] or 0,
        "conflicting_writes": w["y"] or 0,
        "snapshots_persisted": db.execute(
            "SELECT COUNT(*) FROM snapshots").fetchone()[0],
    }
    k = timing["kill"]
    if k["done"]:
        rec = db.execute(
            "SELECT MAX(l.finished) f FROM task_log l JOIN tasks t "
            "ON t.task_id=l.task_id WHERE l.outcome='ok' AND t.attempts>1"
        ).fetchone()["f"]
        m["kill"] = {"victim": k["victim"], "inflight_at_kill": k["inflight"],
                     "kill_after_s": k["time"] - timing["t_start"],
                     "last_redelivered_task_done_after_kill_s":
                     (rec - k["time"]) if rec else None}
    if "redis" in timing:
        m["redis"] = timing["redis"]
    return m


# -------------------------------------------------------------------- run
def run(cfg: RunConfig, verbose: bool = False) -> dict:
    """Run one configuration end to end. Returns a summary dict."""
    dataset = Dataset(scale=cfg.scale, max_seqs=cfg.max_seqs)
    t0 = time.time()
    tasks = build_manifest(cfg.versions, dataset, cfg.batch_size,
                           cfg.kinds)
    manifest_s = time.time() - t0

    summary = {"config": {**cfg.worker_cfg(),
                          "versions": cfg.versions.as_dict()},
               "manifest_s": manifest_s, "n_tasks": len(tasks)}

    if cfg.mode == "sequential":
        t1 = time.time()
        results, log = run_sequential(cfg, tasks, dataset)
        t2 = time.time()
        summary["metrics"] = {
            "status": "complete", "tasks_total": len(tasks),
            "tasks_done": len(tasks), "wall_s": t2 - t1,
            "throughput_tasks_per_s": len(tasks) / (t2 - t1),
            "upstream_requests": sum(r["upstream_requests"] for r in log),
            "logical_results": len(results)}
        store = None
    else:
        store, timing = run_distributed(cfg, tasks)
        summary["metrics"] = distributed_metrics(store, cfg, timing)
        results = store.results_data()
        summary["failed_tasks"] = store.failed_tasks()

    summary["checksum"] = results_checksum(results)
    summary["n_results"] = len(results)
    os.makedirs(cfg.run_dir, exist_ok=True)
    with open(os.path.join(cfg.run_dir, "run_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, default=str)
    if store:
        store.close()
    summary["_results"] = results
    return summary
