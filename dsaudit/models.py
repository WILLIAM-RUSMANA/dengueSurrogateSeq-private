"""Analytical performance, consensus, availability, and caching models (§6).

Every experiment in dsaudit v2 starts from a quantitative prediction defined here
so measured values can be compared directly against theory:
  6.1 Amdahl's law least-squares fit and Gustafson's scaled speedup
  6.2 Optimal task granularity b* = sqrt(N*c / (p*t))
  6.3 Worker and leader crash recovery time bounds + split-vote probability
  6.4 Quorum availability A(n) for n control nodes
  6.5 Consistent hashing vs modulo key remap fraction
  6.6 Raft group-commit replication throughput B / (RTT + t_fsync)
  6.7 Spurious redelivery probability and backup-task duplicate bound
"""

from __future__ import annotations

import math
import random
from typing import Callable, Iterable, Sequence


def _golden_section_min(
    fn: Callable[[float], float],
    lo: float = 0.0,
    hi: float = 1.0,
    tol: float = 1e-12,
    max_iter: int = 200,
) -> float:
    """Pure-stdlib bounded 1D minimization on [lo, hi] via golden-section search."""
    phi = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = lo, hi
    c = b - phi * (b - a)
    d = a + phi * (b - a)
    fc, fd = fn(c), fn(d)
    for _ in range(max_iter):
        if (b - a) < tol:
            break
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - phi * (b - a)
            fc = fn(c)
        else:
            a, c, fc = c, d, fd
            d = a + phi * (b - a)
            fd = fn(d)
    mid = 0.5 * (a + b)
    candidates = [(fn(lo), lo), (fn(hi), hi), (fn(mid), mid)]
    return min(candidates, key=lambda x: x[0])[1]


# ------------------------------------------------------------------ 6.1 Amdahl / Gustafson
def amdahl_fit(p_list: Sequence[int], s_list: Sequence[float]) -> dict:
    """Least-squares fit of serial fraction f in S(p) = 1 / (f + (1 - f)/p).

    Args:
        p_list: Worker counts p >= 1.
        s_list: Observed speedups S(p) > 0.

    Returns:
        {"f": float, "s_inf": float, "predicted": list[float], "r2": float}
    """
    if len(p_list) != len(s_list) or len(p_list) == 0:
        raise ValueError("p_list and s_list must have the same non-zero length")
    ps = [float(p) for p in p_list]
    ss = [float(s) for s in s_list]
    if any(p < 1.0 for p in ps):
        raise ValueError("all worker counts p must be >= 1")
    if any(s <= 0.0 for s in ss):
        raise ValueError("all speedups s must be > 0")

    def pred(p: float, f: float) -> float:
        return 1.0 / (f + (1.0 - f) / p)

    def sse(f: float) -> float:
        return sum((s - pred(p, f)) ** 2 for p, s in zip(ps, ss))

    f_hat = _golden_section_min(sse, 0.0, 1.0)
    predicted = [pred(p, f_hat) for p in ps]
    s_mean = sum(ss) / len(ss)
    ss_res = sum((s - y) ** 2 for s, y in zip(ss, predicted))
    ss_tot = sum((s - s_mean) ** 2 for s in ss)
    if ss_tot == 0.0:
        r2 = 1.0 if ss_res == 0.0 else 0.0
    else:
        r2 = 1.0 - (ss_res / ss_tot)
    s_inf = (1.0 / f_hat) if f_hat > 0.0 else float("inf")
    return {
        "f": float(f_hat),
        "s_inf": float(s_inf),
        "predicted": predicted,
        "r2": float(r2),
    }


def gustafson_speedup(p: int | float | Iterable[int | float], f: float) -> float | list[float]:
    """Gustafson's scaled speedup: S_G(p) = p - f * (p - 1)."""
    if not (0.0 <= f <= 1.0):
        raise ValueError("serial fraction f must be in [0, 1]")
    if isinstance(p, (int, float)):
        if p < 1:
            raise ValueError("p must be >= 1")
        return float(p - f * (p - 1))
    out: list[float] = []
    for pi in p:
        if pi < 1:
            raise ValueError("all p must be >= 1")
        out.append(float(pi - f * (pi - 1)))
    return out


# ------------------------------------------------------------------ 6.2 Optimal granularity
def optimal_granularity(N: int, t: float, c: float, p: int) -> dict:
    """Optimal batch size model (§6.2): T(b) = N*t/p + N*c/(b*p) + b*t.

    Minimized at b* = sqrt(N*c / (p*t)).

    Returns:
        {"b_star": float, "t_min": float, "predict": Callable[[float], float]}
    """
    if N <= 0:
        raise ValueError("N must be > 0")
    if t <= 0.0:
        raise ValueError("per-item cost t must be > 0")
    if c < 0.0:
        raise ValueError("per-task overhead c must be >= 0")
    if p <= 0:
        raise ValueError("worker count p must be > 0")

    def predict(b: float) -> float:
        if b <= 0.0:
            raise ValueError("batch size b must be > 0")
        return float((N * t) / p + (N * c) / (b * p) + b * t)

    b_star = math.sqrt((N * c) / (p * t)) if c > 0.0 else 1.0
    t_min = predict(b_star)
    return {
        "b_star": float(b_star),
        "t_min": float(t_min),
        "predict": predict,
    }


# ------------------------------------------------------------------ 6.3 Recovery time & split vote
def recovery_time_bounds(
    L: float,
    T_x: float,
    T_redo: float,
    T_e_min: float = 0.15,
    T_e_max: float = 0.30,
    rtt: float = 0.005,
    grace: float | None = None,
) -> dict:
    """Worker-crash and leader-crash recovery time bounds (§6.3).

    Worker crash:
        T_rec = T_detect + T_requeue + T_redo, with T_detect <= L, T_requeue <= T_x.
    Leader crash:
        T_rec = T_e + T_elect + G, with T_e in [T_e_min, T_e_max], T_elect ~ rtt,
        and grace period G (defaults to L per §4.3).
    """
    if L < 0 or T_x < 0 or T_redo < 0 or T_e_min < 0 or T_e_max < T_e_min or rtt < 0:
        raise ValueError("invalid timing parameters")
    G = L if grace is None else float(grace)
    if G < 0:
        raise ValueError("grace period must be >= 0")

    worker_min = float(T_redo)
    worker_expected = float(0.5 * L + 0.5 * T_x + T_redo)
    worker_upper = float(L + T_x + T_redo)

    elect_min = float(T_e_min + rtt)
    elect_expected = float(0.5 * (T_e_min + T_e_max) + rtt)
    elect_upper = float(T_e_max + rtt)

    leader_min = float(elect_min + G)
    leader_expected = float(elect_expected + G)
    leader_upper = float(elect_upper + G)

    return {
        "worker": {
            "min_s": worker_min,
            "expected_s": worker_expected,
            "upper_s": worker_upper,
            "t_detect_max_s": float(L),
            "t_requeue_max_s": float(T_x),
            "t_redo_s": float(T_redo),
        },
        "leader": {
            "min_s": leader_min,
            "expected_s": leader_expected,
            "upper_s": leader_upper,
            "election_min_s": elect_min,
            "election_expected_s": elect_expected,
            "election_upper_s": elect_upper,
            "grace_s": G,
            "rtt_s": float(rtt),
        },
        "worker_min_s": worker_min,
        "worker_expected_s": worker_expected,
        "worker_upper_s": worker_upper,
        "leader_min_s": leader_min,
        "leader_expected_s": leader_expected,
        "leader_upper_s": leader_upper,
        "leader_election_upper_s": elect_upper,
    }


def split_vote_probability(
    n_candidates: int,
    rtt_s: float,
    timeout_window_s: float = 0.15,
    trials: int = 10000,
    seed: int = 42,
) -> dict:
    """Analytic and Monte Carlo split-vote probability for Raft election timeouts (§6.3).

    With n independent candidates drawing T_i ~ Uniform(0, W), a contending candidate
    starts an election before receiving the earliest candidate's RequestVote if the gap
    between the 1st and 2nd order statistics satisfies T_(2) - T_(1) <= rtt_s.
    Exact closed form: P(T_(2) - T_(1) <= d) = 1 - (1 - min(d / W, 1))^n for n >= 2.
    """
    if n_candidates < 1:
        raise ValueError("n_candidates must be >= 1")
    if rtt_s < 0.0:
        raise ValueError("rtt_s must be >= 0")
    if timeout_window_s <= 0.0:
        raise ValueError("timeout_window_s must be > 0")
    if trials < 1:
        raise ValueError("trials must be >= 1")

    if n_candidates == 1:
        analytic = 0.0
        mc = 0.0
    else:
        u = min(rtt_s / timeout_window_s, 1.0)
        analytic = 1.0 - (1.0 - u) ** n_candidates
        rng = random.Random(seed)
        splits = 0
        for _ in range(trials):
            t1 = timeout_window_s + 1.0
            t2 = timeout_window_s + 1.0
            for _ in range(n_candidates):
                x = rng.random() * timeout_window_s
                if x < t1:
                    t2 = t1
                    t1 = x
                elif x < t2:
                    t2 = x
            if (t2 - t1) <= rtt_s:
                splits += 1
        mc = splits / trials

    return {
        "n_candidates": int(n_candidates),
        "rtt_s": float(rtt_s),
        "timeout_window_s": float(timeout_window_s),
        "analytic": float(analytic),
        "monte_carlo": float(mc),
        "trials": int(trials),
        "seed": int(seed),
    }


# ------------------------------------------------------------------ 6.4 Quorum availability
def quorum_availability(n: int, q: float) -> float:
    """Exact quorum availability A(n) = sum_{k=0}^{floor((n-1)/2)} C(n,k) q^k (1-q)^(n-k)."""
    if n < 1:
        raise ValueError("cluster size n must be >= 1")
    if not (0.0 <= q <= 1.0):
        raise ValueError("failure probability q must be in [0, 1]")
    f = (n - 1) // 2
    total = 0.0
    for k in range(f + 1):
        total += math.comb(n, k) * (q ** k) * ((1.0 - q) ** (n - k))
    return float(min(1.0, max(0.0, total)))


# ------------------------------------------------------------------ 6.5 Consistent hashing
def consistent_hash_expected_remap(m: int) -> dict:
    """Expected fraction of keys remapped when 1 of m shards leaves (§6.5)."""
    if m < 1:
        raise ValueError("shard count m must be >= 1")
    return {
        "consistent_hash": float(1.0 / m),
        "modulo": float((m - 1) / m),
    }


# ------------------------------------------------------------------ 6.6 Raft commit throughput
def raft_commit_throughput(B: int, rtt_s: float, t_fsync_s: float) -> float:
    """Predicted Raft group-commit throughput: B / (RTT + t_fsync) commands/sec (§6.6)."""
    if B < 1:
        raise ValueError("batch size B must be >= 1")
    if rtt_s < 0.0 or t_fsync_s < 0.0:
        raise ValueError("rtt_s and t_fsync_s must be >= 0")
    denom = rtt_s + t_fsync_s
    if denom <= 0.0:
        raise ValueError("rtt_s + t_fsync_s must be > 0")
    return float(B / denom)


# ------------------------------------------------------------------ 6.7 Duplicates
def spurious_redelivery_prob(
    lease_s: float,
    renew_interval_s: float,
    jitter_mean_s: float,
    jitter_std_s: float,
) -> float:
    """Probability a live worker misses renewal before lease expiry due to jitter/GC (§6.7).

    With lease L and renewal period r, remaining slack after initiating renewal is
    slack = L - r. Modeling renewal/GC delay J ~ Normal(jitter_mean_s, jitter_std_s^2),
    returns P(J > slack) = 0.5 * erfc((slack - jitter_mean_s) / (jitter_std_s * sqrt(2))).
    """
    if lease_s <= 0.0:
        raise ValueError("lease_s must be > 0")
    if renew_interval_s <= 0.0:
        raise ValueError("renew_interval_s must be > 0")
    if jitter_std_s < 0.0:
        raise ValueError("jitter_std_s must be >= 0")
    if renew_interval_s > lease_s:
        return 1.0
    slack = lease_s - renew_interval_s
    if jitter_std_s == 0.0:
        return 1.0 if jitter_mean_s >= slack else 0.0
    z = (slack - jitter_mean_s) / (jitter_std_s * math.sqrt(2.0))
    return float(min(1.0, max(0.0, 0.5 * math.erfc(z))))


def backup_duplicate_bound(n_stragglers: int) -> int:
    """Upper bound on duplicate executions under one-backup-per-straggler policy (§4.4, §6.7)."""
    if n_stragglers < 0:
        raise ValueError("n_stragglers must be >= 0")
    return int(n_stragglers)


# ------------------------------------------------------------------ Summary
def summarize_models() -> dict:
    """Compute baseline analytical predictions for all §6 models (JSON-serializable)."""
    amdahl_v1 = amdahl_fit([1, 2, 4], [1.0, 1.89, 3.14])
    f_v1 = amdahl_v1["f"]
    gustafson_table = {
        str(p): gustafson_speedup(p, f_v1) for p in (1, 2, 4, 8, 16, 32)
    }

    gran_v1 = optimal_granularity(N=2062, t=0.0006, c=0.006, p=4)
    gran_v2_compare = optimal_granularity(N=2062, t=0.0006, c=0.020, p=4)
    gran_v2_mafft = optimal_granularity(N=2062, t=0.025, c=0.020, p=4)

    recovery = recovery_time_bounds(L=3.0, T_x=0.5, T_redo=0.5, rtt=0.005)
    split_vote = split_vote_probability(n_candidates=3, rtt_s=0.005, timeout_window_s=0.15)

    quorum_table = {}
    for q in (0.01, 0.05, 0.10):
        quorum_table[f"q={q:.2f}"] = {
            f"A({n})": quorum_availability(n, q) for n in (1, 3, 5)
        }

    ch_table = {str(m): consistent_hash_expected_remap(m) for m in (3, 5, 10)}

    raft_grid = {}
    for rtt_ms in (0.0, 10.0, 50.0):
        raft_grid[f"rtt_{int(rtt_ms)}ms"] = {
            f"B={B}": raft_commit_throughput(B, rtt_ms / 1000.0, 0.002)
            for B in (1, 8, 64, 256)
        }

    return {
        "amdahl_v1": amdahl_v1,
        "gustafson_v1_f": gustafson_table,
        "granularity": {
            "v1_calibration": {
                "N": 2062,
                "t_s": 0.0006,
                "c_s": 0.006,
                "p": 4,
                "b_star": gran_v1["b_star"],
                "t_min_s": gran_v1["t_min"],
            },
            "v2_raft_compare": {
                "N": 2062,
                "t_s": 0.0006,
                "c_s": 0.020,
                "p": 4,
                "b_star": gran_v2_compare["b_star"],
                "t_min_s": gran_v2_compare["t_min"],
            },
            "v2_raft_mafft": {
                "N": 2062,
                "t_s": 0.025,
                "c_s": 0.020,
                "p": 4,
                "b_star": gran_v2_mafft["b_star"],
                "t_min_s": gran_v2_mafft["t_min"],
            },
        },
        "recovery": recovery,
        "split_vote": split_vote,
        "quorum_availability": quorum_table,
        "consistent_hashing": ch_table,
        "raft_commit_throughput": raft_grid,
        "duplicates": {
            "spurious_redelivery_prob": spurious_redelivery_prob(3.0, 1.0, 0.02, 0.01),
            "backup_duplicate_bound_2_stragglers": backup_duplicate_bound(2),
        },
    }
