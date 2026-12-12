"""Command line: run one configuration, verify, or benchmark."""

from __future__ import annotations

import argparse
import json
import sys

from .config import Versions
from .coordinator import RunConfig, run
from .report import compare_results, verify_against_legacy, write_report

PRESETS = {   # proposal section 4.9
    "A": dict(mode="sequential", cache="off"),
    "B": dict(mode="static", cache="off"),
    "C": dict(mode="dynamic", cache="off"),
    "D": dict(mode="dynamic", cache="redis"),
}


def add_run_args(p):
    p.add_argument("--config", choices=sorted(PRESETS),
                   help="preset A (sequential), B (static), C (dynamic), "
                        "D (dynamic + cache)")
    p.add_argument("--mode", choices=["sequential", "static", "dynamic"])
    p.add_argument("--cache", choices=["off", "redis"])
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--batch-size", type=int, default=25,
                   help="circulating sequences per compare task")
    p.add_argument("--prefetch", type=int, default=1)
    p.add_argument("--lease-s", type=float, default=30.0)
    p.add_argument("--source", choices=["snapshot", "live"],
                   default="snapshot")
    p.add_argument("--sim-latency-ms", type=float, default=0.0,
                   help="SIMULATED retrieval latency for snapshot source")
    p.add_argument("--scale", type=int, default=1,
                   help=">1 replicates sequences (SYNTHETIC load)")
    p.add_argument("--max-seqs", type=int, default=None,
                   help="use only the first N circulating seqs per serotype")
    p.add_argument("--kinds", default="provenance,reference_profile,compare")
    p.add_argument("--out", default="runs/run")
    p.add_argument("--redis-url", default=None)
    p.add_argument("--keep-cache", action="store_true")
    p.add_argument("--kill-worker", action="store_true",
                   help="SIGKILL the busiest worker mid-run")
    p.add_argument("--kill-at", type=float, default=0.3)
    p.add_argument("--respawn", action="store_true")
    p.add_argument("--timeout-s", type=float, default=900.0)
    p.add_argument("--pipeline-version", default=None)


def cfg_from_args(a) -> RunConfig:
    d = dict(PRESETS[a.config]) if a.config else {}
    mode = a.mode or d.get("mode", "dynamic")
    cache = a.cache or d.get("cache", "off")
    v = Versions(pipeline=a.pipeline_version) if a.pipeline_version \
        else Versions()
    return RunConfig(
        mode=mode, cache=cache, workers=a.workers, batch_size=a.batch_size,
        prefetch=a.prefetch, lease_s=a.lease_s, source=a.source,
        sim_latency_ms=a.sim_latency_ms, scale=a.scale, max_seqs=a.max_seqs,
        kinds=tuple(a.kinds.split(",")), run_dir=a.out,
        redis_url=a.redis_url, keep_cache=a.keep_cache,
        kill_worker=a.kill_worker, kill_at=a.kill_at, respawn=a.respawn,
        timeout_s=a.timeout_s, versions=v)


def cmd_run(a):
    cfg = cfg_from_args(a)
    s = run(cfg)
    m = s["metrics"]
    print(f"mode={cfg.mode} cache={cfg.cache} workers="
          f"{cfg.workers if cfg.mode != 'sequential' else 1} "
          f"batch={cfg.batch_size}")
    print(f"  status      {m['status']}  tasks {m['tasks_done']}/"
          f"{m['tasks_total']}  failed {m.get('tasks_failed', 0)}")
    print(f"  wall        {m['wall_s']:.3f}s   throughput "
          f"{m['throughput_tasks_per_s']:.1f} tasks/s")
    if "imbalance_ratio" in m:
        print(f"  imbalance   {m['imbalance_ratio']:.3f}  utilisation "
              f"{m['utilisation']:.2f}  busy/worker "
              f"{list(m['worker_busy_s'].values())}")
        print(f"  cache       hits {m['cache_hits']}  misses "
              f"{m['cache_misses']}  ratio {m['cache_hit_ratio']}")
        print(f"  upstream    {m['upstream_requests']} requests   "
              f"redelivered {m['tasks_redelivered']}   extra writes "
              f"{m['extra_writes_of_same_result']}   conflicts "
              f"{m['conflicting_writes']}")
        if "kill" in m:
            print(f"  kill        {m['kill']}")
    print(f"  results     {s['n_results']}  sha256 {s['checksum'][:16]}…")
    write_report(s["_results"], f"{cfg.run_dir}/report")
    print(f"  report      {cfg.run_dir}/report/")
    return 0 if m["status"] == "complete" else 2


def cmd_verify(a):
    """Run the sequential reference and one distributed config; compare them,
    then compare both against the saved Phase 2/4 outputs."""
    seq = run(RunConfig(mode="sequential", run_dir=a.out + "/seq",
                        max_seqs=a.max_seqs))
    cfg = cfg_from_args(a)
    cfg.run_dir = a.out + "/dist"
    dist = run(cfg)
    par = compare_results(seq["_results"], dist["_results"])
    print("sequential vs distributed:")
    print(json.dumps(par, indent=2))
    ok = par["identical"]
    if a.max_seqs is None and a.scale == 1:
        leg = verify_against_legacy(dist["_results"])
        print("distributed vs legacy Phase 2/4 outputs:")
        print(json.dumps(leg, indent=2, default=list))
    return 0 if ok else 1


def cmd_ctl(a):
    """Launch a v2 replicated control-plane node (ControlNodeServer)."""
    import asyncio
    from .control.server import _serve_forever

    try:
        asyncio.run(_serve_forever(a))
    except KeyboardInterrupt:
        return 0
    return 0


def cmd_worker(a):
    """Launch a v2 networked HTTP worker (NetworkWorker)."""
    import asyncio
    from .worker_v2 import NetworkWorker

    urls = [u.strip() for u in a.control_urls.split(",") if u.strip()]
    pref_keys = (
        [k.strip() for k in a.preferred_keys.split(",") if k.strip()]
        if a.preferred_keys
        else None
    )
    shard_urls = (
        [u.strip() for u in a.shard_urls.split(",") if u.strip()]
        if a.shard_urls
        else None
    )
    cfg = {
        "lease_s": a.lease_s,
        "prefetch": a.prefetch,
        "source": a.source,
        "sim_latency_ms": a.sim_latency_ms,
        "cache": a.cache,
        "redis_url": a.redis_url,
        "shard_urls": shard_urls,
        "scale": a.scale,
        "max_seqs": a.max_seqs,
        "partition": a.partition,
        "preferred_keys": pref_keys,
        "inject_every": a.inject_every,
        "idle_poll_s": a.idle_poll_s,
        "exit_on_empty": not a.keep_alive,
        "debug": a.debug,
    }
    w = NetworkWorker(
        worker_id=a.worker_id,
        control_urls=urls,
        cfg=cfg,
        event_log_path=a.event_log,
        partition=a.partition,
        preferred_keys=pref_keys,
    )
    try:
        stats = asyncio.run(w.run())
        print(json.dumps(stats, indent=2, default=str))
    except KeyboardInterrupt:
        return 0
    return 0


def cmd_verify_v2(a):
    """Run v2 parity check (Config A vs 3-node TCP Raft cluster + ShardedCache + I1–I7)."""
    import asyncio
    from .bench_v2 import _run_verify_v2_async

    res = asyncio.run(
        _run_verify_v2_async(
            max_seqs=a.max_seqs,
            batch_size=a.batch_size,
            workers=a.workers,
            include_extract_align=not a.no_extract_align,
        )
    )
    print(json.dumps(res, indent=2, default=str))
    return 0 if (res["identical"] and res["all_passed"]) else 1


def cmd_chaos(a):
    """Run v2 fault-injection scenarios from tier1_faults.yaml and verify I1–I7."""
    from .bench_v2 import run_chaos_suite

    res = run_chaos_suite(
        schedule_path=a.schedule,
        scenario=a.scenario,
        repeats=a.repeats,
        max_seqs=a.max_seqs,
        seed=a.seed,
    )
    print(json.dumps(res, indent=2, default=str))
    return 0 if res["all_passed"] else 1


def cmd_bench_v2(a):
    """Run the v2 benchmark & plotting suite."""
    from .bench_v2 import run_bench_v2

    quick = not a.full
    summary = run_bench_v2(out_dir=a.out, quick=quick, reps=a.reps)
    print(
        json.dumps(
            {
                "deployment_label": summary["deployment_label"],
                "quick": summary["quick"],
                "reps": summary["reps"],
                "total_wall_s": summary["total_wall_s"],
                "all_invariants_passed": summary["all_invariants_passed"],
                "artifacts": summary["artifacts"],
            },
            indent=2,
            default=str,
        )
    )
    return 0 if summary["all_invariants_passed"] else 1


def cmd_submit(a):
    """Submit a run to an already-running cluster (e.g. Docker) and wait."""
    import asyncio
    from .submit import submit_remote

    urls = [u.strip() for u in a.control_urls.split(",") if u.strip()]
    res = asyncio.run(
        submit_remote(
            urls,
            max_seqs=a.max_seqs or None,
            batch_size=a.batch_size,
            workers=a.workers,
            mode="dynamic",
            include_extract_align=not a.no_extract_align,
            run_id=a.run_id,
            timeout_s=a.timeout_s,
            check_parity=not a.no_parity,
        )
    )
    print(json.dumps(res, indent=2, default=str))
    return 0 if res["ok"] else 1


def cmd_models(a):
    """Print §6 analytical model predictions as JSON."""
    from .models import summarize_models

    print(json.dumps(summarize_models(), indent=2, default=str))
    return 0


def _add_v2_subcommands(sub):
    import os
    import socket

    # ctl
    p_ctl = sub.add_parser("ctl", help="run a v2 replicated control-plane node")
    p_ctl.add_argument("--id", required=True, help="Unique node ID (e.g., ctl-1)")
    p_ctl.add_argument("--host", default="0.0.0.0", help="Bind host address")
    p_ctl.add_argument("--port", type=int, default=8001, help="Bind TCP port")
    p_ctl.add_argument(
        "--peers",
        default="",
        help="Comma-separated id=url list or JSON dict of peer control nodes",
    )
    p_ctl.add_argument("--data-dir", default="", help="Persistent Raft log directory")
    p_ctl.add_argument(
        "--cache-nodes",
        default="",
        help="Comma-separated list of Redis cache shard URLs for dashboard display",
    )
    p_ctl.add_argument("--election-min-ms", type=int, default=None)
    p_ctl.add_argument("--election-max-ms", type=int, default=None)
    p_ctl.add_argument("--heartbeat-ms", type=int, default=None)
    p_ctl.add_argument("--grace-s", type=float, default=3.0)
    p_ctl.add_argument("--ncbi-rate", type=float, default=3.0)
    p_ctl.add_argument("--enable-backup-tasks", action="store_true")
    p_ctl.add_argument("--no-fsync", action="store_true")
    p_ctl.set_defaults(fn=cmd_ctl)

    # worker
    p_w = sub.add_parser("worker", help="run a v2 networked HTTP worker")
    p_w.add_argument(
        "--worker-id",
        default=f"w-{socket.gethostname()}-{os.getpid()}",
        help="Unique worker identifier",
    )
    p_w.add_argument(
        "--control-urls",
        required=True,
        help="Comma-separated list of control-plane base URLs",
    )
    p_w.add_argument("--lease-s", type=float, default=5.0)
    p_w.add_argument("--prefetch", type=int, default=1)
    p_w.add_argument("--source", choices=("snapshot", "live"), default="snapshot")
    p_w.add_argument("--sim-latency-ms", type=float, default=0.0)
    p_w.add_argument(
        "--cache", choices=("off", "memory", "redis", "sharded"), default="off"
    )
    p_w.add_argument("--redis-url", default=None)
    p_w.add_argument("--shard-urls", default=None)
    p_w.add_argument("--scale", type=int, default=1)
    p_w.add_argument("--max-seqs", type=int, default=None)
    p_w.add_argument("--partition", type=int, default=None)
    p_w.add_argument("--preferred-keys", default=None)
    p_w.add_argument("--event-log", default=None)
    p_w.add_argument("--inject-every", type=int, default=0)
    p_w.add_argument("--idle-poll-s", type=float, default=0.05)
    p_w.add_argument("--keep-alive", action="store_true", default=False)
    p_w.add_argument("--debug", action="store_true", default=False)
    p_w.set_defaults(fn=cmd_worker)

    # verify-v2
    p_v2 = sub.add_parser(
        "verify-v2",
        help="verify Config A vs 3-node TCP Raft cluster + ShardedCache (I1–I7)",
    )
    p_v2.add_argument("--max-seqs", type=int, default=40)
    p_v2.add_argument("--batch-size", type=int, default=25)
    p_v2.add_argument("--workers", type=int, default=3)
    p_v2.add_argument("--no-extract-align", action="store_true", default=False)
    p_v2.set_defaults(fn=cmd_verify_v2)

    # chaos
    p_ch = sub.add_parser(
        "chaos", help="run fault-matrix scenarios and verify invariants I1–I7"
    )
    p_ch.add_argument(
        "--schedule",
        default=None,
        help="Path to chaos YAML schedule (default: tier1_faults.yaml)",
    )
    p_ch.add_argument(
        "--scenario",
        default=None,
        help="Run a single scenario ID (e.g., kill_leader_during_ack_burst)",
    )
    p_ch.add_argument("--repeats", type=int, default=1)
    p_ch.add_argument("--max-seqs", type=int, default=16)
    p_ch.add_argument("--seed", type=int, default=42)
    p_ch.set_defaults(fn=cmd_chaos)

    # bench-v2
    p_b2 = sub.add_parser(
        "bench-v2", help="run the v2 benchmark & plotting suite"
    )
    mode_grp = p_b2.add_mutually_exclusive_group()
    mode_grp.add_argument("--quick", action="store_true", default=True)
    mode_grp.add_argument("--full", action="store_true", default=False)
    p_b2.add_argument("--out", default="bench_results/v2")
    p_b2.add_argument("--reps", type=int, default=None)
    p_b2.set_defaults(fn=cmd_bench_v2)

    # submit (to a running cluster, e.g. the Docker deployment)
    p_sub = sub.add_parser(
        "submit", help="submit a run to a running cluster and wait for it"
    )
    p_sub.add_argument(
        "--control-urls",
        default=os.environ.get(
            "CONTROL_URLS", "http://ctl-1:8000,http://ctl-2:8000,http://ctl-3:8000"
        ),
    )
    p_sub.add_argument("--max-seqs", type=int, default=20,
                       help="circulating seqs per serotype (0 = all)")
    p_sub.add_argument("--batch-size", type=int, default=25)
    p_sub.add_argument("--workers", type=int, default=3)
    p_sub.add_argument("--no-extract-align", action="store_true", default=False)
    p_sub.add_argument("--run-id", default=None)
    p_sub.add_argument("--timeout-s", type=float, default=600.0)
    p_sub.add_argument("--no-parity", action="store_true", default=False,
                       help="skip the in-process sequential parity check")
    p_sub.set_defaults(fn=cmd_submit)

    # models
    p_mod = sub.add_parser("models", help="print §6 analytical model predictions")
    p_mod.set_defaults(fn=cmd_models)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dsaudit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one configuration")
    add_run_args(r)
    r.set_defaults(fn=cmd_run)
    v = sub.add_parser("verify", help="parity checks")
    add_run_args(v)
    v.set_defaults(fn=cmd_verify)
    from .bench import add_bench_parser
    add_bench_parser(sub)
    _add_v2_subcommands(sub)
    a = ap.parse_args(argv)
    return a.fn(a)
