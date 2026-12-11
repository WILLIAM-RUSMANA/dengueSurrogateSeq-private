#!/usr/bin/env python3
"""
phase7_benchmark.py -- corrected statistical benchmark for RQ4.

WHY THIS STAGE EXISTS
---------------------
The Stage-2 decision rule compared the between-reference spread against the
INTERQUARTILE RANGE of a between-group pairwise-distance distribution.  That
statistic is not a property of the viruses: the IQR of a between-group
distance distribution shrinks as the number of groups falls, because with two
groups every "between-group" pair is one and the same comparison.  The DENV-1
ratio therefore rose from 0.056 (13 data-derived clusters) to 0.556 (2 named
genotypes) with no change whatever in the underlying sequences, and the
pre-fixed rule "fired" on that artifact alone.

This stage replaces it with four things the earlier benchmark lacked:

  1. A BENCHMARK LADDER, NO MEMBER OF WHICH DEPENDS ON A GROUP COUNT.  RQ4 as
     pre-registered asks whether reference choice is large "relative to
     natural between-genotype variation", so the PRIMARY benchmark is the
     median pairwise distance between two circulating viruses of DIFFERENT
     named genotypes (B_geno).  A median does not shrink as groups are merged,
     and the labels come from a declared-genotype panel rather than from a
     dendrogram cut.  Four further benchmarks answer narrower questions at
     smaller scales and are reported with equal prominence, because the
     honest answer turns out to be scale-dependent:
       B_within  median distance between two circulating viruses of the SAME
                 genotype -- the scale at which surveillance papers actually
                 compare isolates;
       B_all     median over all circulating pairs;
       B_hap     the same after collapsing identical E sequences to unique
                 haplotypes, which removes outbreak-sampling redundancy;
       B_sd      SD of the circulating-to-reference distances that reference
                 choice perturbs.
     Dendrogram-derived groups are abandoned entirely, in the IQR form and in
     the median form, because the sweep in item 4 shows both are unstable.

  2. UNCERTAINTY.  Every effect, benchmark and ratio carries a 95 % bootstrap
     confidence interval over circulating sequences (B resamples, fixed seed).
     The Stage-2 analysis reported point estimates only and then thresholded
     them, which is what let a single artifact flip a binary verdict.

  3. SIGNIFICANCE SEPARATED FROM MAGNITUDE.  Reference choice shifts distances
     with near-perfect consistency (paired Wilcoxon, sign concordance), so a
     null-hypothesis test is guaranteed to reject and answers nothing.  The
     scientific question is magnitude, so the primary inference is an
     EQUIVALENCE test (TOST-style, one-sided bootstrap) against a margin fixed
     here before the numbers are read: delta = 0.10 x benchmark.  Reading: a
     reference swap is practically negligible at a given scale if it moves a
     measured distance by less than a tenth of that scale.  The test is run
     against every rung of the ladder, so the scale-dependence of the answer
     is reported rather than hidden behind one denominator.

  4. A DIAGNOSTIC OF THE OLD STATISTIC.  The group-count sweep cuts each
     serotype's own dendrogram at k = 2..30 groups and recomputes both the
     IQR-based and median-based ratios.  If the IQR-based ratio varies by an
     order of magnitude across k while the median-based ratio is flat, the
     Stage-2 "firing" is demonstrated to be an artifact rather than argued to
     be one.

Inputs (all committed, no network):
  data/aligned/DENV{n}_E.aln.fasta        aligned E, circulating + references
  data/distances/DENV{n}_E_to_references.csv   the strict-filter sequence set
  data/genotypes/assignments.csv          named-genotype labels (M8)

Outputs (data/benchmark2/):
  effect_sizes.csv      per-serotype reference-choice effect + bootstrap CI
  benchmarks.csv        one row per ladder rung, value + bootstrap CI
  decision_rule2.csv    ratio and equivalence verdict on every rung
  groupcount_sweep.csv  ratio vs number of groups, k = 2..30
  variance_decomp.csv   two-way variance decomposition, eta^2 for reference
  pair_distance_summary.csv  circulating pairwise distance distribution
  REPORT.md             prose summary of every number above

Usage:  python phase7_benchmark.py [--boot 2000] [--seed 20260101]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

import numpy as np
from Bio import SeqIO
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform
from scipy.stats import wilcoxon

AL_DIR = os.path.join("data", "aligned")
DI_DIR = os.path.join("data", "distances")
GT_DIR = os.path.join("data", "genotypes")
OUT_DIR = os.path.join("data", "benchmark2")
GAP = ord("-")

SEROTYPES = ["DENV-1", "DENV-2", "DENV-3", "DENV-4"]

# TAK-003 candidate reference CLASSES.  Records inside one class are identical
# over E, so they are one candidate, not several: counting them separately
# would inflate the spread with duplicate deposits.  Provenance verdict is
# carried here so the report can say what each class is.
TAK003_CLASSES = {
    "DENV-1": [
        {"name": "AF180818 (PDK-13 derivative, as used)",
         "members": ["AF180818"], "verdict": "passage-attenuated derivative"},
        {"name": "AF180817 (strain 16007, documented donor)",
         "members": ["AF180817"], "verdict": "matches documented donor"},
    ],
    "DENV-2": [
        {"name": "U87412 = KU725664 (PDK-53, documented donor)",
         "members": ["U87412", "KU725664"],
         "verdict": "matches documented donor"},
        {"name": "U87411 = KU725663 = NC_001474 (strain 16681, parent)",
         "members": ["U87411", "KU725663", "NC_001474"],
         "verdict": "unattenuated parent of the documented donor"},
    ],
    "DENV-3": [
        {"name": "KU725665 (strain 16562, documented donor)",
         "members": ["KU725665"], "verdict": "matches documented donor"},
    ],
    "DENV-4": [
        {"name": "U18429 (isolate 1036, documented donor; partial record)",
         "members": ["U18429"], "verdict": "matches documented donor"},
    ],
}

# Fixed BEFORE the numbers below were computed (see module docstring item 3).
EQUIV_MARGIN_FRACTION = 0.10
BOOT_DEFAULT = 2000
SEED_DEFAULT = 20260101
SWEEP_K = list(range(2, 31))


# --------------------------------------------------------------- primitives

def read_aln(path):
    names, seqs, roles = [], [], []
    for rec in SeqIO.parse(path, "fasta"):
        names.append(rec.id)
        seqs.append(str(rec.seq).upper())
        roles.append("reference" if "reference" in rec.description
                     else "circulating")
    L = {len(s) for s in seqs}
    if len(L) != 1:
        sys.exit(f"{path}: aligned sequences differ in length")
    mat = np.frombuffer("".join(seqs).encode(), dtype=np.uint8).reshape(
        len(seqs), L.pop())
    return names, mat, roles


def pairwise(mat, chunk=48):
    """Normalised Hamming: mismatches / columns non-gap in BOTH sequences.

    Identical definition to phase4_distances.pairwise, repeated here so this
    stage can be read and audited on its own.
    """
    n = mat.shape[0]
    D = np.zeros((n, n), dtype=np.float64)
    for i in range(0, n, chunk):
        blk = mat[i:i + chunk][:, None, :]
        other = mat[None, :, :]
        valid = (blk != GAP) & (other != GAP)
        mism = (blk != other) & valid
        cnt = valid.sum(2)
        with np.errstate(invalid="ignore", divide="ignore"):
            D[i:i + chunk] = np.where(cnt > 0,
                                      mism.sum(2) / np.maximum(cnt, 1),
                                      np.nan)
    D = (D + D.T) / 2.0
    np.fill_diagonal(D, 0.0)
    return D


def dist_to_ref(ref_row, mat):
    valid = (mat != GAP) & (ref_row != GAP)
    mism = (mat != ref_row) & valid
    cnt = valid.sum(1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(cnt > 0, mism.sum(1) / np.maximum(cnt, 1), np.nan)


def boot_ci(stat_fn, n, rng, boot, *arrays):
    """Percentile bootstrap over the circulating-sequence index."""
    vals = np.empty(boot)
    for b in range(boot):
        idx = rng.integers(0, n, n)
        vals[b] = stat_fn(*[a[idx] for a in arrays])
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        return np.nan, np.nan, vals
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5)), vals


def strict_set(serotype_digit):
    path = os.path.join(DI_DIR, f"DENV{serotype_digit}_E_to_references.csv")
    names = []
    seen = set()
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            acc = row["circulating"]
            if acc not in seen:
                seen.add(acc)
                names.append(acc)
    return names


def genotype_labels(serotype):
    lab = {}
    path = os.path.join(GT_DIR, "assignments.csv")
    if not os.path.exists(path):
        return lab
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["serotype"] == serotype:
                g = (row.get("genotype") or "").strip()
                if g and g != "UNASSIGNED":
                    lab[row["circulating"]] = g
    return lab


def between_group_values(D, groups):
    """Pairwise distances whose two members carry different group labels."""
    g = np.asarray(groups)
    n = len(g)
    iu = np.triu_indices(n, 1)
    diff = g[iu[0]] != g[iu[1]]
    return D[iu][diff]


def within_group_values(D, groups):
    """Pairwise distances whose two members carry the same group label."""
    g = np.asarray(groups)
    n = len(g)
    iu = np.triu_indices(n, 1)
    same = g[iu[0]] == g[iu[1]]
    return D[iu][same]


def haplotype_representatives(mat):
    """One index per distinct E sequence, collapsing exact duplicates.

    Outbreak and cluster sampling deposits many identical or near-identical
    genomes, which drags any all-pairs summary toward zero.  Collapsing exact
    duplicates is the minimal, assumption-free correction; it is reported
    alongside the uncollapsed value, not instead of it.
    """
    seen, keep = {}, []
    for i in range(mat.shape[0]):
        key = mat[i].tobytes()
        if key not in seen:
            seen[key] = i
            keep.append(i)
    return np.array(keep)


def median_or_nan(v):
    v = np.asarray(v)
    v = v[np.isfinite(v)]
    return float(np.median(v)) if v.size else np.nan


# --------------------------------------------------------------- main stage

def run(boot, seed):
    os.makedirs(OUT_DIR, exist_ok=True)
    rng = np.random.default_rng(seed)

    effects, benches, rules, sweeps, vardec, pairsum = [], [], [], [], [], []

    for digit, serotype in enumerate(SEROTYPES, start=1):
        aln = os.path.join(AL_DIR, f"DENV{digit}_E.aln.fasta")
        if not os.path.exists(aln):
            sys.exit(f"missing {aln}; run phase4_distances.py first")
        print(f"[{serotype}] reading {aln}", flush=True)
        names, mat, roles = read_aln(aln)
        pos = {nm: i for i, nm in enumerate(names)}

        keep = strict_set(digit)
        missing = [k for k in keep if k not in pos]
        if missing:
            sys.exit(f"{serotype}: {len(missing)} strict-filter sequences "
                     f"absent from the alignment, e.g. {missing[:3]}")
        cidx = np.array([pos[k] for k in keep])
        cmat = mat[cidx]
        n = len(keep)
        print(f"[{serotype}] {n} circulating sequences, "
              f"{mat.shape[1]} aligned columns", flush=True)

        # ---- 1. circulating pairwise distances: the label-free benchmark
        D = pairwise(cmat)
        iu = np.triu_indices(n, 1)
        pd_all = D[iu]
        pd_all = pd_all[np.isfinite(pd_all)]
        pair_median = float(np.median(pd_all))
        pair_q1, pair_q3 = (float(np.percentile(pd_all, 25)),
                            float(np.percentile(pd_all, 75)))
        pairsum.append({
            "serotype": serotype, "n_circulating": n, "n_pairs": pd_all.size,
            "median": round(pair_median, 6),
            "q1": round(pair_q1, 6), "q3": round(pair_q3, 6),
            "iqr": round(pair_q3 - pair_q1, 6),
            "mean": round(float(pd_all.mean()), 6),
            "sd": round(float(pd_all.std(ddof=1)), 6),
            "p05": round(float(np.percentile(pd_all, 5)), 6),
            "p95": round(float(np.percentile(pd_all, 95)), 6),
        })

        # ---- 2. distances to each TAK-003 candidate CLASS
        classes = TAK003_CLASSES[serotype]
        class_d, class_names = [], []
        for cl in classes:
            member_d = []
            for acc in cl["members"]:
                if acc not in pos:
                    continue
                member_d.append(dist_to_ref(mat[pos[acc]], cmat))
            if not member_d:
                sys.exit(f"{serotype}: no member of class {cl['name']} "
                         f"found in the alignment")
            M = np.vstack(member_d)
            # members of a class are identical over E; verify, do not assume
            if M.shape[0] > 1:
                spread_within = float(np.nanmax(M.max(0) - M.min(0)))
                if spread_within > 1e-12:
                    print(f"  WARNING {serotype} class '{cl['name']}' members "
                          f"differ by up to {spread_within:.6f}; using mean",
                          flush=True)
            class_d.append(M.mean(0))
            class_names.append(cl["name"])
        Dref = np.vstack(class_d)            # (n_classes, n_circulating)

        # ---- 3. between-reference spread (the quantity under test)
        if Dref.shape[0] >= 2:
            spread_i = Dref.max(0) - Dref.min(0)
            spread_med = float(np.median(spread_i))
            s_lo, s_hi, _ = boot_ci(lambda a: float(np.median(a)), n, rng,
                                    boot, spread_i)
            # paired effect between the two classes that are actually in use
            delta_i = Dref[0] - Dref[1]
            eff_med = float(np.median(delta_i))
            eff_mean = float(np.mean(delta_i))
            e_lo, e_hi, _ = boot_ci(lambda a: float(np.median(a)), n, rng,
                                    boot, delta_i)
            nz = delta_i[delta_i != 0]
            if nz.size:
                w_stat, w_p = wilcoxon(delta_i, zero_method="wilcox",
                                       alternative="two-sided")
                sign_conc = float(max((nz > 0).mean(), (nz < 0).mean()))
            else:
                w_stat, w_p, sign_conc = np.nan, np.nan, np.nan
            # Cohen's d_z for the paired difference
            sd_delta = float(np.std(delta_i, ddof=1))
            dz = eff_mean / sd_delta if sd_delta > 0 else np.inf
        else:
            spread_i = None
            spread_med = e_lo = e_hi = s_lo = s_hi = np.nan
            eff_med = eff_mean = np.nan
            w_stat = w_p = sign_conc = dz = np.nan
            nz = np.array([])

        effects.append({
            "serotype": serotype,
            "n_tak003_classes": Dref.shape[0],
            "classes": " | ".join(class_names),
            "n_circulating": n,
            "spread_median": "" if np.isnan(spread_med) else round(spread_med, 6),
            "spread_ci_lo": "" if np.isnan(s_lo) else round(s_lo, 6),
            "spread_ci_hi": "" if np.isnan(s_hi) else round(s_hi, 6),
            "paired_effect_median": "" if np.isnan(eff_med) else round(eff_med, 6),
            "paired_effect_mean": "" if np.isnan(eff_mean) else round(eff_mean, 6),
            "paired_effect_ci_lo": "" if np.isnan(e_lo) else round(e_lo, 6),
            "paired_effect_ci_hi": "" if np.isnan(e_hi) else round(e_hi, 6),
            "wilcoxon_p": "" if not np.isfinite(w_p) else f"{w_p:.3e}",
            "sign_concordance": "" if np.isnan(sign_conc) else round(sign_conc, 4),
            "cohen_dz": "" if not np.isfinite(dz) else round(dz, 3),
            "n_nonzero_pairs": int(nz.size),
            "note": ("single TAK-003 candidate reference: effect not "
                     "estimable" if Dref.shape[0] < 2 else ""),
        })

        # ---- 4. the benchmark ladder, every rung with a bootstrap CI
        labels = genotype_labels(serotype)
        lab_arr = np.array([labels.get(k, "UNASSIGNED") for k in keep])
        assigned = np.where(lab_arr != "UNASSIGNED")[0]
        hap_idx = haplotype_representatives(cmat)
        print(f"[{serotype}] {len(hap_idx)} unique E haplotypes of {n}; "
              f"{len(set(lab_arr[assigned]))} named genotypes", flush=True)

        def sub_pairs(idx_rows):
            k = len(idx_rows)
            if k < 2:
                return np.array([])
            sub = D[np.ix_(idx_rows, idx_rows)]
            return sub[np.triu_indices(k, 1)]

        def b_geno(idx_rows):
            a = np.intersect1d(idx_rows, assigned)
            if len(a) < 2:
                return np.nan
            return median_or_nan(between_group_values(D[np.ix_(a, a)],
                                                      lab_arr[a]))

        def b_within(idx_rows):
            a = np.intersect1d(idx_rows, assigned)
            if len(a) < 2:
                return np.nan
            return median_or_nan(within_group_values(D[np.ix_(a, a)],
                                                     lab_arr[a]))

        def b_all(idx_rows):
            return median_or_nan(sub_pairs(idx_rows))

        def b_hap(idx_rows):
            return median_or_nan(sub_pairs(np.intersect1d(idx_rows, hap_idx)))

        def b_sd(idx_rows):
            v = Dref[0][idx_rows]
            v = v[np.isfinite(v)]
            return float(np.std(v, ddof=1)) if v.size > 1 else np.nan

        LADDER = [
            ("B_geno", "median distance between two circulating viruses of "
                       "different named genotypes", b_geno, True),
            ("B_within", "median distance between two circulating viruses of "
                         "the same named genotype", b_within, False),
            ("B_all", "median over all circulating pairs", b_all, False),
            ("B_hap", "median over all pairs of unique E haplotypes",
             b_hap, False),
            ("B_sd", "SD of the circulating-to-reference distances",
             b_sd, False),
        ]

        all_idx = np.arange(n)
        boot_idx = [rng.integers(0, n, n) for _ in range(boot)]
        rung_point, rung_boot = {}, {}
        for key, _desc, fn, _primary in LADDER:
            rung_point[key] = fn(all_idx)
            bv = np.array([fn(ix) for ix in boot_idx])
            rung_boot[key] = bv[np.isfinite(bv)]

        legacy_geno_vals = between_group_values(D[np.ix_(assigned, assigned)],
                                                lab_arr[assigned])
        legacy_geno_vals = legacy_geno_vals[np.isfinite(legacy_geno_vals)]
        legacy_iqr = (float(np.percentile(legacy_geno_vals, 75) -
                            np.percentile(legacy_geno_vals, 25))
                      if legacy_geno_vals.size else np.nan)

        for key, desc, _fn, primary in LADDER:
            bv = rung_boot[key]
            benches.append({
                "serotype": serotype, "rung": key,
                "primary": "yes" if primary else "",
                "definition": desc,
                "value": round(rung_point[key], 6),
                "ci_lo": round(float(np.percentile(bv, 2.5)), 6) if bv.size else "",
                "ci_hi": round(float(np.percentile(bv, 97.5)), 6) if bv.size else "",
                "group_count_invariant": "yes",
                "n_circulating": n,
                "n_haplotypes": int(len(hap_idx)),
                "n_named_genotypes": int(len(set(lab_arr[assigned]))),
            })
        benches.append({
            "serotype": serotype, "rung": "legacy_between_genotype_IQR",
            "primary": "", "definition":
                "Stage-2 denominator, retained only to show it is "
                "group-count dependent; not used for inference",
            "value": "" if np.isnan(legacy_iqr) else round(legacy_iqr, 6),
            "ci_lo": "", "ci_hi": "",
            "group_count_invariant": "NO",
            "n_circulating": n, "n_haplotypes": int(len(hap_idx)),
            "n_named_genotypes": int(len(set(lab_arr[assigned]))),
        })

        # ---- 5. ratio and equivalence test on every rung
        for key, desc, _fn, primary in LADDER:
            bench = rung_point[key]
            if Dref.shape[0] < 2 or not np.isfinite(bench) or bench <= 0:
                rules.append({
                    "serotype": serotype, "rung": key,
                    "primary": "yes" if primary else "",
                    "spread_median": "" if np.isnan(spread_med)
                                     else round(spread_med, 6),
                    "benchmark": "" if not np.isfinite(bench)
                                 else round(bench, 6),
                    "ratio": "", "ratio_ci_lo": "", "ratio_ci_hi": "",
                    "equivalence_margin": "", "abs_effect_upper95": "",
                    "equivalence_passes": "",
                    "verdict": "not estimable: one TAK-003 candidate "
                               "reference" if Dref.shape[0] < 2
                               else "benchmark undefined",
                })
                continue
            fn = dict((k, f) for k, _d, f, _p in LADDER)[key]
            rv, av = [], []
            for ix in boot_idx:
                den = fn(ix)
                num = float(np.median(spread_i[ix]))
                if np.isfinite(den) and den > 0:
                    rv.append(num / den)
                av.append(abs(float(np.median(delta_i[ix]))))
            rv = np.array(rv)
            av = np.array(av)
            margin = EQUIV_MARGIN_FRACTION * bench
            ub95 = float(np.percentile(av[np.isfinite(av)], 95))
            equivalent = bool(ub95 < margin)
            rules.append({
                "serotype": serotype, "rung": key,
                "primary": "yes" if primary else "",
                "spread_median": round(spread_med, 6),
                "benchmark": round(bench, 6),
                "ratio": round(spread_med / bench, 4),
                "ratio_ci_lo": round(float(np.percentile(rv, 2.5)), 4),
                "ratio_ci_hi": round(float(np.percentile(rv, 97.5)), 4),
                "equivalence_margin": round(margin, 6),
                "abs_effect_upper95": round(ub95, 6),
                "equivalence_passes": "yes" if equivalent else "no",
                "verdict": ("negligible at this scale" if equivalent
                            else "not negligible at this scale"),
            })

        # ---- 6. group-count sweep: the diagnostic of the legacy statistic
        if Dref.shape[0] >= 2:
            Dc = np.nan_to_num(D, nan=float(np.nanmax(D)))
            Z = linkage(squareform(Dc, checks=False), method="average")
            for k in SWEEP_K:
                cl = fcluster(Z, t=k, criterion="maxclust")
                if len(set(cl)) < 2:
                    continue
                bv = between_group_values(D, cl)
                bv = bv[np.isfinite(bv)]
                if bv.size < 10:
                    continue
                g_iqr = float(np.percentile(bv, 75) - np.percentile(bv, 25))
                g_med = float(np.median(bv))
                sweeps.append({
                    "serotype": serotype, "k_requested": k,
                    "k_actual": int(len(set(cl))),
                    "between_group_pairs": int(bv.size),
                    "between_group_iqr": round(g_iqr, 6),
                    "between_group_median": round(g_med, 6),
                    "ratio_vs_iqr": (round(spread_med / g_iqr, 4)
                                     if g_iqr > 0 else ""),
                    "ratio_vs_median": round(spread_med / g_med, 4),
                })

        # ---- 7. two-way variance decomposition over sequences x references
        #        (sum of squares; eta^2 for the reference factor)
        X = Dref                              # rows = references, cols = seqs
        grand = float(X.mean())
        ss_total = float(((X - grand) ** 2).sum())
        ss_ref = float(X.shape[1] * ((X.mean(1) - grand) ** 2).sum())
        ss_seq = float(X.shape[0] * ((X.mean(0) - grand) ** 2).sum())
        ss_resid = ss_total - ss_ref - ss_seq
        vardec.append({
            "serotype": serotype,
            "n_reference_classes": X.shape[0], "n_circulating": n,
            "ss_total": round(ss_total, 8),
            "ss_reference": round(ss_ref, 8),
            "ss_sequence": round(ss_seq, 8),
            "ss_residual": round(ss_resid, 8),
            "eta2_reference": (round(ss_ref / ss_total, 6)
                               if ss_total > 0 else ""),
            "eta2_sequence": (round(ss_seq / ss_total, 6)
                              if ss_total > 0 else ""),
            "note": ("not estimable with one reference class"
                     if X.shape[0] < 2 else ""),
        })

    # ------------------------------------------------------------- write out
    def dump(rows, fname):
        if not rows:
            return
        path = os.path.join(OUT_DIR, fname)
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print(f"  wrote {path} ({len(rows)} rows)")

    dump(effects, "effect_sizes.csv")
    dump(benches, "benchmarks.csv")
    dump(rules, "decision_rule2.csv")
    dump(sweeps, "groupcount_sweep.csv")
    dump(vardec, "variance_decomp.csv")
    dump(pairsum, "pair_distance_summary.csv")

    with open(os.path.join(OUT_DIR, "params.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"bootstrap_resamples": boot, "seed": seed,
                   "equivalence_margin_fraction": EQUIV_MARGIN_FRACTION,
                   "equivalence_margin_basis": "fraction x the benchmark on "
                                               "each ladder rung",
                   "primary_rung": "B_geno",
                   "sweep_k": [SWEEP_K[0], SWEEP_K[-1]],
                   "distance": "normalised Hamming over aligned E, "
                               "columns non-gap in both sequences"}, fh,
                  indent=2)

    write_report(effects, benches, rules, sweeps, vardec, pairsum, boot, seed)
    print("\nphase7_benchmark: done")


def write_report(effects, benches, rules, sweeps, vardec, pairsum, boot, seed):
    L = []
    A = L.append
    A("# Corrected statistical benchmark (phase 7)\n")
    A(f"Bootstrap resamples: {boot}; seed: {seed}; equivalence margin: "
      f"{EQUIV_MARGIN_FRACTION:.2f} x the benchmark on each rung, the "
      f"fraction fixed before the numbers were read. Distance is the "
      f"normalised Hamming distance over aligned E, counting columns "
      f"non-gap in both sequences.\n")

    A("\n## Why the Stage-2 benchmark was replaced\n")
    A("The Stage-2 rule divided the between-reference spread by the IQR of a")
    A("between-group pairwise-distance distribution. That denominator depends")
    A("on how many groups the circulating set is cut into, which is an")
    A("analyst choice, not a property of the viruses. The sweep below")
    A("quantifies the dependence.\n")

    for s in sweeps and sorted({r["serotype"] for r in sweeps}) or []:
        rows = [r for r in sweeps if r["serotype"] == s]
        iqr_ratios = [float(r["ratio_vs_iqr"]) for r in rows
                      if r["ratio_vs_iqr"] != ""]
        med_ratios = [float(r["ratio_vs_median"]) for r in rows]
        if not iqr_ratios:
            continue
        A(f"- **{s}**: cutting the same dendrogram at k = 2..30 groups moves "
          f"the IQR-based ratio over {min(iqr_ratios):.3f}-"
          f"{max(iqr_ratios):.3f} (a factor of "
          f"{max(iqr_ratios)/max(min(iqr_ratios),1e-9):.1f}) and the "
          f"median-based ratio over {min(med_ratios):.4f}-"
          f"{max(med_ratios):.4f} (a factor of "
          f"{max(med_ratios)/max(min(med_ratios),1e-9):.1f}), with no change "
          f"whatever in the sequences.")
    A("")
    A("Both forms are unstable, so the fix is not to swap IQR for median on")
    A("dendrogram-derived groups: it is to stop deriving the groups from the")
    A("data being measured. Average linkage at small k splits off the single")
    A("most divergent sequence rather than the genotypes, which is why the")
    A("median-based ratio is also unstable at the low-k end. The ladder in")
    A("the next section therefore uses declared genotype labels or no groups")
    A("at all.\n")

    A("\n## Reference-choice effect\n")
    A("| serotype | classes | median spread (95% CI) | paired median effect "
      "(95% CI) | Wilcoxon p | sign concordance | Cohen d_z |")
    A("|---|---|---|---|---|---|---|")
    for r in effects:
        A(f"| {r['serotype']} | {r['n_tak003_classes']} | "
          f"{r['spread_median']} ({r['spread_ci_lo']}, {r['spread_ci_hi']}) | "
          f"{r['paired_effect_median']} ({r['paired_effect_ci_lo']}, "
          f"{r['paired_effect_ci_hi']}) | {r['wilcoxon_p']} | "
          f"{r['sign_concordance']} | {r['cohen_dz']} |")
    A("\nA tiny Wilcoxon p with near-unity sign concordance is expected and")
    A("uninformative: two references differ at fixed positions, so almost")
    A("every circulating sequence moves the same way. Consistency is not")
    A("magnitude, which is why the primary inference is an equivalence test.\n")

    A("\n## The benchmark ladder\n")
    A("| serotype | rung | primary | value (95% CI) | group-count invariant |")
    A("|---|---|---|---|---|")
    for r in benches:
        ci = (f" ({r['ci_lo']}, {r['ci_hi']})"
              if r["ci_lo"] != "" else "")
        A(f"| {r['serotype']} | {r['rung']} | {r['primary']} | "
          f"{r['value']}{ci} | {r['group_count_invariant']} |")
    A("\nB_geno is the rung that matches RQ4 as pre-registered "
      "(\"relative to natural between-genotype variation\") and is the "
      "primary. The others are reported because the answer is "
      "scale-dependent, which is a result, not a hedge.\n")

    A("\n## Decision rule, restated as an equivalence test per rung\n")
    A("| serotype | rung | primary | spread | benchmark | ratio (95% CI) | "
      "margin | upper 95% on effect | equivalence | verdict |")
    A("|---|---|---|---|---|---|---|---|---|---|")
    for r in rules:
        ci = (f" ({r['ratio_ci_lo']}, {r['ratio_ci_hi']})"
              if r["ratio_ci_lo"] != "" else "")
        A(f"| {r['serotype']} | {r['rung']} | {r['primary']} | "
          f"{r['spread_median']} | {r['benchmark']} | {r['ratio']}{ci} | "
          f"{r['equivalence_margin']} | {r['abs_effect_upper95']} | "
          f"{r['equivalence_passes']} | {r['verdict']} |")

    A("\n## Variance decomposition\n")
    A("| serotype | eta^2 reference | eta^2 sequence | note |")
    A("|---|---|---|---|")
    for r in vardec:
        A(f"| {r['serotype']} | {r['eta2_reference']} | "
          f"{r['eta2_sequence']} | {r['note']} |")

    A("\n## Circulating pairwise distance distribution\n")
    A("| serotype | n | pairs | median | IQR | 5th-95th |")
    A("|---|---|---|---|---|---|")
    for r in pairsum:
        A(f"| {r['serotype']} | {r['n_circulating']} | {r['n_pairs']} | "
          f"{r['median']} | {r['iqr']} | {r['p05']}-{r['p95']} |")

    path = os.path.join(OUT_DIR, "REPORT.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    print(f"  wrote {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--boot", type=int, default=BOOT_DEFAULT,
                    help=f"bootstrap resamples (default {BOOT_DEFAULT})")
    ap.add_argument("--seed", type=int, default=SEED_DEFAULT,
                    help=f"RNG seed (default {SEED_DEFAULT})")
    args = ap.parse_args()
    run(args.boot, args.seed)


if __name__ == "__main__":
    main()
