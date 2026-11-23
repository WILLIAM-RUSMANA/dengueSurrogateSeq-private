"""Benchmark harness for the proposal's evaluation plan (section 4.9).

Experiments (each repeated, medians + range reported):
  scaling      configs A/B/C/D x worker counts, on two workloads
  granularity  batch size sweep (config C)
  datasize     nested subsets, sequential vs dynamic: where is the break-even?
  failure      SIGKILL a worker mid-run; output must equal the no-failure run
  cache        cold vs warm cache; stale-version safety is in tests/

Workloads
  compute   committed snapshots, no added latency. Pure computation + queue.
  latency   as above plus a SIMULATED fixed per-request retrieval delay, a
            stand-in for NCBI round trips. It is a parameter, not a
            measurement of the real service; live NCBI runs are kept apart.
"""

from __future__ import annotations

import csv
import json
import os
import platform
import statistics
import sys
import time
from collections import defaultdict

from .coordinator import RunConfig, run

PRESETS = {
    "A": dict(mode="sequential", cache="off"),
    "B": dict(mode="static", cache="off"),
    "C": dict(mode="dynamic", cache="off"),
    "D": dict(mode="dynamic", cache="redis"),
}
WORKLOADS = {
    "compute": dict(sim_latency_ms=0.0),
    "latency": dict(sim_latency_ms=30.0),
}
FIELDS = ["experiment", "workload", "label", "mode", "cache", "workers",
          "batch_size", "max_seqs", "scale", "sim_latency_ms", "rep",
          "status", "tasks_done", "tasks_total", "wall_s", "makespan_s",
          "startup_s", "throughput", "imbalance", "utilisation",
          "cache_hit_ratio", "cache_hits", "cache_misses",
          "upstream_requests", "redelivered", "extra_writes", "conflicts",
          "n_results", "checksum", "parity_ok", "note"]


def _row(experiment, workload, label, cfg, rep, s, ref_checksum, note=""):
    m = s["metrics"]
    return {
        "experiment": experiment, "workload": workload, "label": label,
        "mode": cfg.mode, "cache": cfg.cache,
        "workers": 1 if cfg.mode == "sequential" else cfg.workers,
        "batch_size": cfg.batch_size, "max_seqs": cfg.max_seqs or "",
        "scale": cfg.scale, "sim_latency_ms": cfg.sim_latency_ms, "rep": rep,
        "status": m["status"], "tasks_done": m["tasks_done"],
        "tasks_total": m["tasks_total"], "wall_s": round(m["wall_s"], 4),
        "makespan_s": round(m.get("makespan_s", m["wall_s"]), 4),
        "startup_s": round(m.get("startup_s", 0.0), 4),
        "throughput": round(m["throughput_tasks_per_s"], 2),
        "imbalance": _r(m.get("imbalance_ratio")),
        "utilisation": _r(m.get("utilisation")),
        "cache_hit_ratio": _r(m.get("cache_hit_ratio")),
        "cache_hits": m.get("cache_hits", ""),
        "cache_misses": m.get("cache_misses", ""),
        "upstream_requests": m.get("upstream_requests", ""),
        "redelivered": m.get("tasks_redelivered", ""),
        "extra_writes": m.get("extra_writes_of_same_result", ""),
        "conflicts": m.get("conflicting_writes", ""),
        "n_results": s["n_results"], "checksum": s["checksum"][:16],
        "parity_ok": (s["checksum"][:16] == ref_checksum[:16])
        if ref_checksum else "",
        "note": note,
    }


def _r(x):
    return "" if x is None else round(x, 4)


class Bench:
    def __init__(self, out_dir: str, reps: int, log=print):
        self.out, self.reps, self.log = out_dir, reps, log
        self.rows: list[dict] = []
        self.refsum: dict = {}        # (workload, max_seqs, scale) -> checksum
        os.makedirs(out_dir, exist_ok=True)

    def one(self, experiment, workload, label, rep, note="", **kw):
        base = dict(WORKLOADS[workload])
        base.update(PRESETS[label[0]] if label[0] in PRESETS else {})
        base.update(kw)
        cfg = RunConfig(run_dir=os.path.join(self.out, "runs", "tmp"), **base)
        s = run(cfg)
        refkey = (workload, cfg.max_seqs, cfg.scale)
        if cfg.mode == "sequential" and refkey not in self.refsum:
            self.refsum[refkey] = s["checksum"]
        row = _row(experiment, workload, label, cfg, rep, s,
                   self.refsum.get(refkey), note)
        self.rows.append(row)
        self.log(f"  {experiment:<11}{workload:<8}{label:<3} p={row['workers']}"
                 f" b={row['batch_size']:<4} n={row['max_seqs'] or 'all':<4}"
                 f" rep{rep}  wall={row['wall_s']:>8.3f}s  "
                 f"{row['status']}  parity={row['parity_ok']}")
        return s, row

    def ref(self, workload, **kw):
        """Make sure the sequential checksum for this workload exists."""
        refkey = (workload, kw.get("max_seqs"), kw.get("scale", 1))
        if refkey not in self.refsum:
            self.one("reference", workload, "A", 0, **kw)

    # ---------------------------------------------------------- experiments
    def scaling(self, workers=(1, 2, 4, 8), workloads=("compute", "latency")):
        for w in workloads:
            self.ref(w)
            for rep in range(self.reps):
                self.one("scaling", w, "A", rep)
                for label in "BCD":
                    for p in workers:
                        self.one("scaling", w, label, rep, workers=p)

    def granularity(self, sizes=(1, 5, 25, 100, 500), workers=4):
        # batch=1 under simulated latency issues ~10k retrievals per run, so
        # the latency workload skips it and uses a single repeat.
        for w, szs, reps in (("compute", sizes, self.reps),
                             ("latency", tuple(x for x in sizes if x >= 5), 1)):
            self.ref(w)
            for rep in range(reps):
                for b in szs:
                    self.one("granularity", w, "C", rep, workers=workers,
                             batch_size=b)

    def datasize(self, sizes=(25, 50, 100, 200, 400, None), workers=4):
        for n in sizes:
            self.ref("compute", max_seqs=n)
            for rep in range(self.reps):
                self.one("datasize", "compute", "A", rep, max_seqs=n)
                self.one("datasize", "compute", "C", rep, workers=workers,
                         max_seqs=n)
                self.one("datasize", "compute", "D", rep, workers=workers,
                         max_seqs=n)

    def scale_up(self, scales=(1, 3, 5), workers=(1, 2, 4)):
        """SYNTHETIC: sequences replicated to emulate a larger corpus."""
        for sc in scales:
            self.ref("compute", scale=sc)
            for rep in range(self.reps):
                self.one("scale_up", "compute", "A", rep, scale=sc,
                         note="synthetic replication")
                for p in workers:
                    self.one("scale_up", "compute", "C", rep, workers=p,
                             scale=sc, note="synthetic replication")

    def failure(self, workers=4):
        for w in ("compute", "latency"):
            self.ref(w)
            for rep in range(self.reps):
                self.one("failure", w, "C", rep, workers=workers,
                         note="no failure")
                self.one("failure", w, "C", rep, workers=workers,
                         kill_worker=True, lease_s=2.0,
                         note="dynamic, SIGKILL one worker, no respawn")
                self.one("failure", w, "D", rep, workers=workers,
                         kill_worker=True, lease_s=2.0,
                         note="dynamic+cache, SIGKILL one worker, no respawn")
            # static partitioning has no redelivery to other partitions
            self.one("failure", w, "B", 0, workers=workers, kill_worker=True,
                     lease_s=2.0, timeout_s=60,
                     note="static, SIGKILL one worker, no respawn")
            self.one("failure", w, "B", 0, workers=workers, kill_worker=True,
                     lease_s=2.0, respawn=True, timeout_s=60,
                     note="static, SIGKILL one worker, WITH respawn")

    def cache(self, workers=4):
        from .coordinator import PrivateRedis
        for w in ("compute", "latency"):
            self.ref(w)
            for rep in range(self.reps):
                self.one("cache", w, "C", rep, workers=workers,
                         note="cache off")
                self.one("cache", w, "D", rep, workers=workers,
                         note="cold cache")
                rds = PrivateRedis()
                try:
                    self.one("cache", w, "D", rep, workers=workers,
                             redis_url=rds.url, note="cold cache, shared")
                    self.one("cache", w, "D", rep, workers=workers,
                             redis_url=rds.url, keep_cache=True,
                             note="warm cache (second run, same Redis)")
                finally:
                    rds.stop()

    # --------------------------------------------------------------- output
    def save(self):
        p = os.path.join(self.out, "bench_runs.csv")
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(self.rows)
        return p


# ------------------------------------------------------------------ summary
def _med(xs):
    xs = [x for x in xs if x != ""]
    return statistics.median(xs) if xs else None


def _fmt(x, nd=3):
    return "–" if x is None else f"{x:.{nd}f}"


def summarise(rows: list[dict], meta: dict) -> str:
    L = []
    L.append("# dsaudit benchmark summary\n")
    L.append(f"Host: {meta['host']}, {meta['cpus']} CPU cores, Python "
             f"{meta['python']}. **Single-host parallelism: every number below "
             f"comes from processes on one machine, not from multi-host "
             f"scale-out.** Medians over {meta['reps']} repeats "
             f"(range in brackets). `latency` workload = SIMULATED "
             f"{WORKLOADS['latency']['sim_latency_ms']:.0f} ms per upstream "
             f"retrieval.\n")

    def grp(exp, keyf):
        g = defaultdict(list)
        for r in rows:
            if r["experiment"] == exp:
                g[keyf(r)].append(r)
        return g

    # ---- parity
    allr = [r for r in rows if r["parity_ok"] != ""]
    bad = [r for r in allr if r["parity_ok"] is False
           and r["status"] == "complete"]
    L.append("## Scientific parity\n")
    L.append(f"{len(allr)} runs compared with the sequential reference "
             f"(SHA-256 over every logical result); "
             f"**{len([r for r in allr if r['parity_ok'] is True])} "
             f"identical**, {len(bad)} complete runs differing, "
             f"{len([r for r in allr if r['status'] != 'complete'])} "
             f"incomplete (see failure table).\n")

    # ---- scaling
    for wl in ("compute", "latency"):
        g = grp("scaling", lambda r: (r["workload"], r["label"],
                                      int(r["workers"])))
        keys = [k for k in g if k[0] == wl]
        if not keys:
            continue
        A = _med([r["wall_s"] for r in g.get((wl, "A", 1), [])])
        L.append(f"## Scaling — `{wl}` workload\n")
        L.append(f"Sequential A: **{_fmt(A)} s** "
                 f"(tasks: {g[(wl,'A',1)][0]['tasks_total']}).\n")
        L.append("| config | p | wall s [min–max] | S(p)=T(1)/T(p) | E(p) | "
                 "vs A | imbalance | utilis. | hit ratio | upstream |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for label in "BCD":
            t1 = _med([r["wall_s"] for r in g.get((wl, label, 1), [])])
            for p in sorted({k[2] for k in keys if k[1] == label}):
                rs = g[(wl, label, p)]
                t = _med([r["wall_s"] for r in rs])
                lo = min(r["wall_s"] for r in rs)
                hi = max(r["wall_s"] for r in rs)
                S = t1 / t if t1 and t else None
                L.append(
                    f"| {label} | {p} | {_fmt(t)} [{lo:.3f}–{hi:.3f}] | "
                    f"{_fmt(S, 2)} | {_fmt(S / p if S else None, 2)} | "
                    f"{_fmt(A / t if A and t else None, 2)}× | "
                    f"{_fmt(_med([r['imbalance'] for r in rs]), 2)} | "
                    f"{_fmt(_med([r['utilisation'] for r in rs]), 2)} | "
                    f"{_fmt(_med([r['cache_hit_ratio'] for r in rs]), 3)} | "
                    f"{_fmt(_med([r['upstream_requests'] for r in rs]), 0)} |")
        L.append("")

    # ---- granularity
    g = grp("granularity", lambda r: (r["workload"], int(r["batch_size"])))
    if g:
        L.append("## Task granularity — config C, 4 workers\n")
        L.append("| workload | batch size | tasks | wall s [min–max] | "
                 "throughput tasks/s | imbalance | utilis. |")
        L.append("|---|---|---|---|---|---|---|")
        for k in sorted(g):
            rs = g[k]
            L.append(f"| {k[0]} | {k[1]} | {rs[0]['tasks_total']} | "
                     f"{_fmt(_med([r['wall_s'] for r in rs]))} "
                     f"[{min(r['wall_s'] for r in rs):.3f}–"
                     f"{max(r['wall_s'] for r in rs):.3f}] | "
                     f"{_fmt(_med([r['throughput'] for r in rs]), 1)} | "
                     f"{_fmt(_med([r['imbalance'] for r in rs]), 2)} | "
                     f"{_fmt(_med([r['utilisation'] for r in rs]), 2)} |")
        L.append("")

    # ---- datasize
    g = grp("datasize", lambda r: (str(r["max_seqs"] or "all"), r["label"]))
    if g:
        L.append("## Data size and break-even — compute workload, 4 workers\n")
        L.append("`n` = first n circulating sequences per serotype "
                 "(nested subsets of the real data).\n")
        L.append("| n per serotype | tasks | A s | C s | D s | C vs A | "
                 "D vs A |")
        L.append("|---|---|---|---|---|---|---|")
        sizes = sorted({k[0] for k in g},
                       key=lambda x: (x == "all", int(x) if x != "all" else 0))
        for n in sizes:
            a = _med([r["wall_s"] for r in g[(n, "A")]])
            c = _med([r["wall_s"] for r in g[(n, "C")]])
            d = _med([r["wall_s"] for r in g[(n, "D")]])
            L.append(f"| {n} | {g[(n,'A')][0]['tasks_total']} | {_fmt(a)} | "
                     f"{_fmt(c)} | {_fmt(d)} | {_fmt(a / c if a and c else None, 2)}× | "
                     f"{_fmt(a / d if a and d else None, 2)}× |")
        L.append("")

    # ---- scale up
    g = grp("scale_up", lambda r: (int(r["scale"]), r["label"],
                                   int(r["workers"])))
    if g:
        L.append("## Synthetic scale-up — compute workload\n")
        L.append("Sequences replicated ×k (**synthetic**, to emulate a "
                 "larger corpus; not new biological data).\n")
        L.append("| ×k | tasks | A s | C p=1 s | C p=2 s | C p=4 s | "
                 "speed-up p=4 vs A |")
        L.append("|---|---|---|---|---|---|---|")
        for sc in sorted({k[0] for k in g}):
            a = _med([r["wall_s"] for r in g[(sc, "A", 1)]])
            ps = {p: _med([r["wall_s"] for r in g[(sc, "C", p)]])
                  for p in (1, 2, 4) if (sc, "C", p) in g}
            L.append(f"| {sc} | {g[(sc,'A',1)][0]['tasks_total']} | "
                     f"{_fmt(a)} | {_fmt(ps.get(1))} | {_fmt(ps.get(2))} | "
                     f"{_fmt(ps.get(4))} | "
                     f"{_fmt(a / ps[4] if a and ps.get(4) else None, 2)}× |")
        L.append("")

    # ---- failure
    fr = [r for r in rows if r["experiment"] == "failure"]
    if fr:
        L.append("## Fault tolerance — SIGKILL one of 4 workers mid-run\n")
        L.append("| workload | scenario | status | tasks done/total | wall s | "
                 "redelivered | extra writes | conflicts | output = "
                 "no-failure run |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for r in fr:
            L.append(f"| {r['workload']} | {r['label']}: {r['note']} | "
                     f"{r['status']} | {r['tasks_done']}/{r['tasks_total']} | "
                     f"{r['wall_s']:.2f} | {r['redelivered']} | "
                     f"{r['extra_writes']} | {r['conflicts']} | "
                     f"{r['parity_ok']} |")
        L.append("")

    # ---- cache
    g = grp("cache", lambda r: (r["workload"], r["note"]))
    if g:
        L.append("## Caching — 4 workers\n")
        L.append("| workload | setting | wall s [min–max] | hit ratio | "
                 "upstream requests |")
        L.append("|---|---|---|---|---|")
        for k in sorted(g):
            rs = g[k]
            L.append(f"| {k[0]} | {k[1]} | "
                     f"{_fmt(_med([r['wall_s'] for r in rs]))} "
                     f"[{min(r['wall_s'] for r in rs):.3f}–"
                     f"{max(r['wall_s'] for r in rs):.3f}] | "
                     f"{_fmt(_med([r['cache_hit_ratio'] for r in rs]), 3)} | "
                     f"{_fmt(_med([r['upstream_requests'] for r in rs]), 0)} |")
        L.append("")
    return "\n".join(L)


# --------------------------------------------------------------------- CLI
def add_bench_parser(sub):
    b = sub.add_parser("bench", help="run the evaluation experiments")
    b.add_argument("--experiments", default="scaling,granularity,datasize,"
                   "scale_up,failure,cache")
    b.add_argument("--reps", type=int, default=3)
    b.add_argument("--out", default="bench_results")
    b.add_argument("--workers", default="1,2,4,8")
    b.set_defaults(fn=cmd_bench)


def cmd_bench(a):
    bn = Bench(a.out, a.reps)
    t0 = time.time()
    for e in a.experiments.split(","):
        print(f"== {e}", flush=True)
        if e == "scaling":
            bn.scaling(workers=tuple(int(x) for x in a.workers.split(",")))
        else:
            getattr(bn, e)()
    bn.save()
    meta = {"host": platform.platform(), "cpus": os.cpu_count(),
            "python": platform.python_version(), "reps": a.reps,
            "elapsed_s": time.time() - t0}
    md = summarise(bn.rows, meta)
    with open(os.path.join(a.out, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write(md)
    with open(os.path.join(a.out, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    print(md)
    return 0
