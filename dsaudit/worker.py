"""Worker process: competing consumer of the task queue."""

from __future__ import annotations

import json
import os
import time
import traceback

from .cache import make_cache
from .source import (LiveNcbiSource, PermanentError, RateLimiter,
                     SnapshotSource)
from .store import Store
from .tasks import Ctx, Dataset, execute


def make_source(cfg: dict, run_dir: str):
    if cfg["source"] == "live":
        return LiveNcbiSource(RateLimiter(os.path.join(run_dir, "ncbi.lock"),
                                          cfg.get("ncbi_rate", 3.0)))
    return SnapshotSource(sim_latency_ms=cfg.get("sim_latency_ms", 0.0))


def run_task(task: dict, ctx: Ctx, attempt: int):
    """Execute one task and measure what it cost. -> (results, log)."""
    st = ctx.cache.stats
    before = st.snapshot()
    req0 = ctx.source.requests
    ctx.new_snapshots = []
    t0 = time.time()
    results = execute(task, ctx, attempt)
    t1 = time.time()
    after = st.snapshot()
    return results, {
        "kind": task["kind"], "attempt": attempt, "started": t0,
        "finished": t1, "cache_hits": after[0] - before[0],
        "cache_misses": after[1] - before[1],
        "cache_stale": after[2] - before[2],
        "cache_s": after[4] - before[4],
        "upstream_requests": ctx.source.requests - req0}


def worker_main(worker_id: str, index: int, run_dir: str, cfg: dict):
    store = Store(os.path.join(run_dir, "audit.db"))
    store.register_worker(worker_id, os.getpid())
    ctx = Ctx(make_source(cfg, run_dir),
              make_cache(cfg["cache"], cfg.get("redis_url")),
              Dataset(scale=cfg["scale"], max_seqs=cfg["max_seqs"]),
              worker=worker_id, inject_every=cfg.get("inject_every", 0))
    partition = index if cfg["mode"] == "static" else None
    pending: list = []
    idle_poll = 0.01

    while True:
        if not pending:
            pending = store.claim(worker_id, cfg["prefetch"], cfg["lease_s"],
                                  cfg["max_attempts"], partition)
            if not pending:
                if store.remaining(partition) == 0:
                    break                       # queue drained for my scope
                time.sleep(idle_poll)           # others in flight / backoff
                continue
        row = pending.pop(0)
        task = {"task_id": row["task_id"], "kind": row["kind"],
                "payload": json.loads(row["payload"])}
        attempt = row["attempts"]
        t0 = time.time()
        try:
            results, log = run_task(task, ctx, attempt)
        except Exception as e:                  # bounded retry, never silent
            transient = not isinstance(e, PermanentError)
            log = {"kind": task["kind"], "attempt": attempt, "started": t0,
                   "finished": time.time()}
            msg = f"{type(e).__name__}: {e}"
            store.nack(task["task_id"], worker_id, msg, log,
                       cfg["max_attempts"] if transient else attempt)
            if not transient or cfg.get("debug"):
                traceback.print_exc()
            continue
        store.ack(task["task_id"], worker_id, results, log, ctx.new_snapshots)
    store.close()
