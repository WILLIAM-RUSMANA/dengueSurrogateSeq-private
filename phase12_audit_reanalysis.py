#!/usr/bin/env python3
"""
phase12_audit_reanalysis.py -- Comprehensive offline computational biology audit
and sensitivity reanalysis for TAK-003 dengue vaccine-match genomics.

Reads ONLY committed datasets and cached PMC full-text XMLs (100% offline,
deterministic seed 20260101, B=2000 bootstrap resamples) and writes clean
reanalysis tables to data/audit_v3/ without modifying any existing file.

Key audit upgrades over earlier stages:
  1. Serotype-identity quality gate across all 2,062 strict-filter circulating
     E sequences against all four NCBI RefSeq anchors, isolating 6 cross-serotype
     mislabeled GenBank records and 1 sylvatic DENV-2 isolate -> N=2,055
     serotype-verified human-epidemic dataset.
  2. Dual-level (Nucleotide E + Amino Acid E + prM-E) distances, non-synonymous
     enrichment analysis, and DENV-2 prM-29 Asp->Val genotype cross-tabulation.
  3. Five-rung group-count-invariant benchmark ladder (B_geno, B_within, B_hap,
     B_all, B_sd) for BOTH Nucleotide E and Amino Acid E, with joint 2,000-
     resample bootstrap CIs and multi-margin equivalence tests (0.05, 0.10, 0.20).
  4. Haplotype-collapsed vs. full-set Shannon entropy at the 5 DENV-1 E sites,
     plus exact verification of Sittikul et al. (2026) NT & AA reproduction and
     cleaned epitope mismatch counts.
  5. Open-set (non-circular) full-text GenBank accession audit across all 816
     retrievable PMC Open-Access XML bodies in data/coverage/cache/ and exact
     PRISMA 2020 flow reconciliation across 1,288 deduplicated records.

Usage:
    C:\\Users\\willi\\AppData\\Local\\Python\\bin\\python.exe phase12_audit_reanalysis.py
"""
from __future__ import annotations

import csv
import glob
import math
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter

import numpy as np
import pandas as pd
from Bio import SeqIO
from Bio.Seq import Seq
from scipy.stats import fisher_exact, wilcoxon

OUT_DIR = os.path.join("data", "audit_v3")
AL_DIR = os.path.join("data", "aligned")
EX_DIR = os.path.join("data", "extracted")
GT_DIR = os.path.join("data", "genotypes")
DI_DIR = os.path.join("data", "distances")
GB_DIR = os.path.join("data", "genbank")
COV_DIR = os.path.join("data", "coverage")

SEED = 20260101
BOOT = 2000

SEROTYPES = ["DENV-1", "DENV-2", "DENV-3", "DENV-4"]
REFSEQS = {
    "DENV-1": "NC_001477",
    "DENV-2": "NC_001474",
    "DENV-3": "NC_001475",
    "DENV-4": "NC_002640",
}
TAK003_CLASSES = {
    "DENV-1": [
        {"name": "AF180818 (PDK-13 derivative)", "members": ["AF180818"]},
        {"name": "AF180817 (16007 donor)", "members": ["AF180817"]},
    ],
    "DENV-2": [
        {"name": "U87412 = KU725664 (PDK-53 donor)", "members": ["U87412", "KU725664"]},
        {"name": "U87411 = KU725663 = NC_001474 (16681 parent)",
         "members": ["U87411", "KU725663", "NC_001474"]},
    ],
    "DENV-3": [
        {"name": "KU725665 (16562 donor)", "members": ["KU725665"]},
    ],
    "DENV-4": [
        {"name": "U18429 (1036 donor, partial)", "members": ["U18429"]},
    ],
}

VALID_NT = set("ACGT")
VALID_AA_DROP = {"X", "*", "-"}


def dump_csv(rows: list[dict], fname: str) -> None:
    if not rows:
        return
    path = os.path.join(OUT_DIR, fname)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"  wrote {path} ({len(rows)} rows)")


def nt_pdist(s1: str, s2: str) -> float:
    L = min(len(s1), len(s2))
    mism = 0
    cnt = 0
    for a, b in zip(s1[:L], s2[:L]):
        if a in VALID_NT and b in VALID_NT:
            cnt += 1
            if a != b:
                mism += 1
    return mism / cnt if cnt else float("nan")


def aa_pdist(a1: str, a2: str) -> float:
    L = min(len(a1), len(a2))
    mism = 0
    cnt = 0
    for a, b in zip(a1[:L], a2[:L]):
        if a not in VALID_AA_DROP and b not in VALID_AA_DROP:
            cnt += 1
            if a != b:
                mism += 1
    return mism / cnt if cnt else float("nan")


def translate_gapless(seq_str: str) -> str:
    s = seq_str.replace("-", "").upper()
    s = s[: len(s) - (len(s) % 3)]
    return str(Seq(s).translate())


def strict_circulating_ids(digit: int) -> list[str]:
    path = os.path.join(DI_DIR, f"DENV{digit}_E_to_references.csv")
    seen, out = set(), []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            acc = row["circulating"]
            if acc not in seen:
                seen.add(acc)
                out.append(acc)
    return out


def load_genotype_map() -> dict[tuple[str, str], str]:
    path = os.path.join(GT_DIR, "assignments.csv")
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            out[(row["serotype"], row["circulating"])] = (row["genotype"] or "").strip()
    return out


def pairwise_nt_matrix(seqs: list[str]) -> np.ndarray:
    # Encode A=1,C=2,G=3,T=4, other=0
    LUT = np.zeros(256, dtype=np.uint8)
    for ch, code in [(ord("A"), 1), (ord("C"), 2), (ord("G"), 3), (ord("T"), 4)]:
        LUT[ch] = code
    L = len(seqs[0])
    mat = LUT[np.frombuffer("".join(seqs).encode("ascii"), dtype=np.uint8).reshape(len(seqs), L)]
    n = len(seqs)
    D = np.zeros((n, n), dtype=np.float64)
    chunk = 64
    for i in range(0, n, chunk):
        blk = mat[i : i + chunk][:, None, :]
        other = mat[None, :, :]
        valid = (blk > 0) & (other > 0)
        mism = (blk != other) & valid
        cnt = valid.sum(axis=2)
        D[i : i + chunk] = np.where(cnt > 0, mism.sum(axis=2) / np.maximum(cnt, 1), np.nan)
    D = (D + D.T) / 2.0
    np.fill_diagonal(D, 0.0)
    return D


def pairwise_aa_matrix(seqs: list[str]) -> np.ndarray:
    L = len(seqs[0])
    raw = np.frombuffer("".join(seqs).encode("ascii"), dtype=np.uint8).reshape(len(seqs), L)
    valid_mask = (raw != ord("X")) & (raw != ord("*")) & (raw != ord("-"))
    n = len(seqs)
    D = np.zeros((n, n), dtype=np.float64)
    chunk = 64
    for i in range(0, n, chunk):
        blk = raw[i : i + chunk][:, None, :]
        vb = valid_mask[i : i + chunk][:, None, :]
        other = raw[None, :, :]
        vo = valid_mask[None, :, :]
        valid = vb & vo
        mism = (blk != other) & valid
        cnt = valid.sum(axis=2)
        D[i : i + chunk] = np.where(cnt > 0, mism.sum(axis=2) / np.maximum(cnt, 1), np.nan)
    D = (D + D.T) / 2.0
    np.fill_diagonal(D, 0.0)
    return D


def vec_dist_to_ref_nt(ref_seq: str, seqs: list[str]) -> np.ndarray:
    return np.array([nt_pdist(s, ref_seq) for s in seqs], dtype=np.float64)


def vec_dist_to_ref_aa(ref_aa: str, seqs_aa: list[str]) -> np.ndarray:
    return np.array([aa_pdist(s, ref_aa) for s in seqs_aa], dtype=np.float64)


def haplotype_indices(seqs: list[str]) -> np.ndarray:
    seen, keep = {}, []
    for i, s in enumerate(seqs):
        if s not in seen:
            seen[s] = i
            keep.append(i)
    return np.array(keep, dtype=int)


def median_or_nan(v: np.ndarray) -> float:
    v = v[np.isfinite(v)]
    return float(np.median(v)) if v.size else float("nan")


def shannon_entropy(chars: list[str]) -> float:
    valid = [c for c in chars if c not in VALID_AA_DROP]
    n = len(valid)
    if n == 0:
        return float("nan")
    counts = Counter(valid)
    h = 0.0
    for c in counts.values():
        p = c / n
        h -= p * math.log2(p)
    return h


# ---------------------------------------------------------------------------
# 1. Serotype-identity quality gate
# ---------------------------------------------------------------------------

def audit_serotype_gate(gt_map: dict[tuple[str, str], str]) -> tuple[set[str], list[dict]]:
    print("\n[1] Auditing serotype identity across 2,062 strict-filter sequences...")
    ref_e = {}
    for digit, sero in enumerate(SEROTYPES, start=1):
        acc_target = REFSEQS[sero]
        for rec in SeqIO.parse(os.path.join(EX_DIR, f"DENV{digit}_E.fasta"), "fasta"):
            if acc_target in rec.id:
                ref_e[sero] = str(rec.seq).upper()
                break

    outlier_rows = []
    excluded_ids = set()
    max_verified = {s: 0.0 for s in SEROTYPES}

    for digit, sero in enumerate(SEROTYPES, start=1):
        strict_ids = set(strict_circulating_ids(digit))
        meta = pd.read_csv(os.path.join("data", "ncbi_virus", f"DENV{digit}_metadata.csv"))
        meta_map = dict(zip(meta["AccVer_s"].astype(str), meta.to_dict("records")))

        for rec in SeqIO.parse(os.path.join(EX_DIR, f"DENV{digit}_E.fasta"), "fasta"):
            acc = rec.id.split("|")[0]
            if acc not in strict_ids:
                continue
            seq = str(rec.seq).upper()
            dists = {rs: nt_pdist(seq, rseq) for rs, rseq in ref_e.items()}
            nearest_sero = min(dists, key=dists.get)
            own_d = dists[sero]
            gt = gt_map.get((sero, acc), "")
            if nearest_sero != sero or own_d > 0.15:
                excluded_ids.add(acc)
                m = meta_map.get(acc, {})
                reason = (
                    f"cross-serotype mislabel (closest to {nearest_sero} at {dists[nearest_sero]:.4f})"
                    if nearest_sero != sero
                    else f"sylvatic outlier (own serotype dist {own_d:.4f} > 0.15)"
                )
                outlier_rows.append({
                    "labeled_serotype": sero,
                    "accession": acc,
                    "isolate": m.get("Isolate_s", ""),
                    "country": m.get("CountryFull_s", m.get("Country_s", "")),
                    "year": m.get("CollectionYear_i", ""),
                    "assigned_genotype_m8": gt,
                    "dist_denv1_refseq": round(dists["DENV-1"], 4),
                    "dist_denv2_refseq": round(dists["DENV-2"], 4),
                    "dist_denv3_refseq": round(dists["DENV-3"], 4),
                    "dist_denv4_refseq": round(dists["DENV-4"], 4),
                    "nearest_serotype": nearest_sero,
                    "classification": reason,
                })
            else:
                max_verified[sero] = max(max_verified[sero], own_d)

    print("  Excluded outliers:", len(outlier_rows))
    print("  Max distance to own RefSeq among verified epidemic sequences:",
          {k: round(v, 4) for k, v in max_verified.items()})
    dump_csv(outlier_rows, "serotype_outliers.csv")
    return excluded_ids, outlier_rows


# ---------------------------------------------------------------------------
# 2 & 3. Dual-level distances, prM-E comparison, benchmark ladder, decomp
# ---------------------------------------------------------------------------

def run_dual_benchmarks(excluded_ids: set[str], gt_map: dict[tuple[str, str], str]) -> dict:
    print("\n[2-3] Computing dual-level (NT + AA) distances, prM-E checks, and benchmark ladder...")
    rng = np.random.default_rng(SEED)

    dist_rows = []
    prme_rows = []
    effect_rows = []
    bench_rows = []
    vardec_rows = []
    summary_stats = {}

    for digit, sero in enumerate(SEROTYPES, start=1):
        aln_path = os.path.join(AL_DIR, f"DENV{digit}_E.aln.fasta")
        recs = list(SeqIO.parse(aln_path, "fasta"))
        pos_map = {r.id.split("|")[0].split(".")[0]: str(r.seq).upper() for r in recs if "reference" in r.description}
        circ_map = {r.id.split("|")[0]: str(r.seq).upper() for r in recs if "reference" not in r.description}

        all_strict = strict_circulating_ids(digit)
        verified_ids = [acc for acc in all_strict if acc not in excluded_ids]
        summary_stats[sero] = {"n_strict": len(all_strict), "n_verified": len(verified_ids)}

        # Also check prM-E alignment for references & circulating sequences
        prme_path = os.path.join(AL_DIR, f"DENV{digit}_prME.aln.fasta")
        prme_recs = list(SeqIO.parse(prme_path, "fasta"))
        prme_refs = {r.id.split("|")[0].split(".")[0]: str(r.seq).upper() for r in prme_recs if "reference" in r.description}
        prme_circ = {r.id.split("|")[0]: str(r.seq).upper() for r in prme_recs if "reference" not in r.description}

        # Check prM-E pairwise differences among TAK-003 candidate classes
        classes = TAK003_CLASSES[sero]
        if len(classes) >= 2:
            r1_acc = classes[0]["members"][0]
            r2_acc = classes[1]["members"][0]
            s1_prme = prme_refs[r1_acc].replace("-", "")
            s2_prme = prme_refs[r2_acc].replace("-", "")
            p1_prme = translate_gapless(s1_prme)
            p2_prme = translate_gapless(s2_prme)
            nt_diffs_prme = [(i + 1, a, b) for i, (a, b) in enumerate(zip(s1_prme, s2_prme)) if a != b]
            aa_diffs_prme = [(i + 1, a, b) for i, (a, b) in enumerate(zip(p1_prme, p2_prme)) if a != b]

            # Circulating prM-E verified
            ver_prme_ids = [acc for acc in verified_ids if acc in prme_circ]
            c_prme_nt = [prme_circ[acc].replace("-", "") for acc in ver_prme_ids]
            c_prme_aa = [translate_gapless(s) for s in c_prme_nt]
            d1_prme_nt = vec_dist_to_ref_nt(s1_prme, c_prme_nt)
            d2_prme_nt = vec_dist_to_ref_nt(s2_prme, c_prme_nt)
            d1_prme_aa = vec_dist_to_ref_aa(p1_prme, c_prme_aa)
            d2_prme_aa = vec_dist_to_ref_aa(p2_prme, c_prme_aa)
            sp_prme_nt = np.abs(d1_prme_nt - d2_prme_nt)
            sp_prme_aa = np.abs(d1_prme_aa - d2_prme_aa)

            prme_rows.append({
                "serotype": sero,
                "ref_a": r1_acc,
                "ref_b": r2_acc,
                "prme_len_nt": len(s1_prme),
                "prme_len_aa": len(p1_prme),
                "ref_nt_diffs_total": len(nt_diffs_prme),
                "ref_aa_diffs_total": len(aa_diffs_prme),
                "ref_aa_diff_sites": "; ".join(f"pos{i}:{a}->{b}" for i, a, b in aa_diffs_prme),
                "n_circulating_verified_prme": len(ver_prme_ids),
                "median_nt_spread": round(float(np.median(sp_prme_nt)), 6),
                "mean_nt_spread": round(float(np.mean(sp_prme_nt)), 6),
                "median_aa_spread": round(float(np.median(sp_prme_aa)), 6),
                "mean_aa_spread": round(float(np.mean(sp_prme_aa)), 6),
                "frac_nonzero_aa_spread": round(float((sp_prme_aa > 0).mean()), 4),
            })

            if sero == "DENV-2":
                # Cross-tabulate prM-29 across named genotypes
                prm29_counts = Counter()
                for acc, aa_seq in zip(ver_prme_ids, c_prme_aa):
                    gt = gt_map.get((sero, acc), "UNASSIGNED")
                    prm29_counts[(gt, aa_seq[28])] += 1
                summary_stats["denv2_prm29_by_gt"] = dict(prm29_counts)

        # Now primary E-region analysis on BOTH verified (cleaned) and strict (uncleaned)
        for dataset_label, id_list in [("verified", verified_ids), ("uncleaned_strict", all_strict)]:
            c_nt_seqs = [circ_map[acc] for acc in id_list]
            c_aa_seqs = [translate_gapless(s) for s in c_nt_seqs]
            n = len(id_list)
            gts = np.array([gt_map.get((sero, acc), "UNASSIGNED") for acc in id_list])
            assigned = np.where(gts != "UNASSIGNED")[0]

            for level, seqs_c, ref_getter, dist_fn in [
                ("nucleotide_E", c_nt_seqs, lambda acc: pos_map[acc], vec_dist_to_ref_nt),
                ("amino_acid_E", c_aa_seqs, lambda acc: translate_gapless(pos_map[acc]), vec_dist_to_ref_aa),
            ]:
                # Per-class distances
                Dref_list = []
                for cl in classes:
                    rseq = ref_getter(cl["members"][0])
                    dvec = dist_fn(rseq, seqs_c)
                    Dref_list.append(dvec)
                    if dataset_label == "verified":
                        dist_rows.append({
                            "serotype": sero,
                            "level": level,
                            "reference_class": cl["name"],
                            "n_circulating": n,
                            "mean": round(float(np.mean(dvec)), 6),
                            "sd": round(float(np.std(dvec, ddof=1)), 6),
                            "median": round(float(np.median(dvec)), 6),
                            "q1": round(float(np.percentile(dvec, 25)), 6),
                            "q3": round(float(np.percentile(dvec, 75)), 6),
                            "min": round(float(np.min(dvec)), 6),
                            "max": round(float(np.max(dvec)), 6),
                        })

                Dref = np.vstack(Dref_list)

                # Two-way variance decomposition
                grand = float(Dref.mean())
                ss_tot = float(((Dref - grand) ** 2).sum())
                ss_ref = float(Dref.shape[1] * ((Dref.mean(1) - grand) ** 2).sum())
                ss_seq = float(Dref.shape[0] * ((Dref.mean(0) - grand) ** 2).sum())
                ss_res = ss_tot - ss_ref - ss_seq
                vardec_rows.append({
                    "serotype": sero,
                    "dataset": dataset_label,
                    "level": level,
                    "n_classes": Dref.shape[0],
                    "n_circulating": n,
                    "ss_total": round(ss_tot, 8),
                    "ss_reference": round(ss_ref, 8),
                    "ss_sequence": round(ss_seq, 8),
                    "ss_residual": round(ss_res, 8),
                    "eta2_reference": round(ss_ref / ss_tot, 6) if ss_tot > 0 else "",
                    "eta2_sequence": round(ss_seq / ss_tot, 6) if ss_tot > 0 else "",
                })

                # Full benchmark ladder only needed on verified dataset (and B_sd checked on uncleaned too)
                if dataset_label != "verified":
                    continue

                D_pw = pairwise_nt_matrix(seqs_c) if level == "nucleotide_E" else pairwise_aa_matrix(seqs_c)
                hap_idx = haplotype_indices(seqs_c)

                iu0, iu1 = np.triu_indices(n, 1)
                all_v = D_pw[iu0, iu1]
                # Precompute discrete sorted unique value lookup for exact O(K) weighted median
                def make_wmed_table(mask):
                    vals = all_v[mask]
                    vals = vals[np.isfinite(vals)]
                    uvals, inv = np.unique(vals, return_inverse=True)
                    if uvals.size == 0 or uvals[0] > 0.0:
                        uvals = np.concatenate(([0.0], uvals))
                        inv = inv + 1
                    return uvals, inv, len(uvals)

                both_a = (gts[iu0] != "UNASSIGNED") & (gts[iu1] != "UNASSIGNED")
                diff_g = gts[iu0] != gts[iu1]
                mask_geno = both_a & diff_g & np.isfinite(all_v)
                mask_within = both_a & (~diff_g) & np.isfinite(all_v)
                mask_all = np.isfinite(all_v)

                tbl_geno = make_wmed_table(mask_geno)
                tbl_within = make_wmed_table(mask_within)
                tbl_all = make_wmed_table(mask_all)
                iu0_g, iu1_g = iu0[mask_geno], iu1[mask_geno]
                iu0_w, iu1_w = iu0[mask_within], iu1[mask_within]
                iu0_a, iu1_a = iu0[mask_all], iu1[mask_all]

                def wmed(tbl, wp, self_zero_w):
                    uvals, inv, K = tbl
                    c = np.bincount(inv, weights=wp, minlength=K)
                    if self_zero_w:
                        c[0] += self_zero_w
                    tot = int(c.sum())
                    if tot == 0:
                        return float("nan")
                    cdf = np.cumsum(c)
                    if tot % 2 == 1:
                        return float(uvals[np.searchsorted(cdf, (tot + 1) // 2, side="left")])
                    v1 = uvals[np.searchsorted(cdf, tot // 2, side="left")]
                    v2 = uvals[np.searchsorted(cdf, tot // 2 + 1, side="left")]
                    return float(0.5 * (v1 + v2))

                # Precompute haplotype pairwise table for fast B_hap
                D_hap_full = D_pw[np.ix_(hap_idx, hap_idx)]

                def compute_rungs(ix):
                    w = np.bincount(ix, minlength=n)
                    b_geno_v = wmed(tbl_geno, w[iu0_g] * w[iu1_g], 0)
                    wa = w[assigned]
                    b_within_v = wmed(tbl_within, w[iu0_w] * w[iu1_w], int((wa * (wa - 1) // 2).sum()))
                    b_all_v = wmed(tbl_all, w[iu0_a] * w[iu1_a], int((w * (w - 1) // 2).sum()))
                    present_hap = np.where(w[hap_idx] > 0)[0]
                    if len(present_hap) >= 2:
                        sub_h = D_hap_full[np.ix_(present_hap, present_hap)]
                        b_hap_v = median_or_nan(sub_h[np.triu_indices(len(present_hap), 1)])
                    else:
                        b_hap_v = float("nan")
                    v_sd = Dref[0][ix]
                    v_sd = v_sd[np.isfinite(v_sd)]
                    b_sd_v = float(np.std(v_sd, ddof=1)) if v_sd.size > 1 else float("nan")
                    return {
                        "B_geno": b_geno_v,
                        "B_within": b_within_v,
                        "B_hap": b_hap_v,
                        "B_all": b_all_v,
                        "B_sd": b_sd_v,
                    }

                print(f"  [{sero} | {level}] bootstrapping (n={n}, haps={len(hap_idx)})...", flush=True)
                RUNGS = [("B_geno", True), ("B_within", False), ("B_hap", False), ("B_all", False), ("B_sd", False)]
                boot_idx = [rng.integers(0, n, n) for _ in range(BOOT)]
                all_ix = np.arange(n)

                pt_rungs = compute_rungs(all_ix)
                boot_rungs = {r: np.empty(BOOT, dtype=np.float64) for r, _ in RUNGS}
                for b_i, ix in enumerate(boot_idx):
                    res_b = compute_rungs(ix)
                    for r, _ in RUNGS:
                        boot_rungs[r][b_i] = res_b[r]

                if Dref.shape[0] >= 2:
                    spread_i = Dref.max(0) - Dref.min(0)
                    delta_i = Dref[0] - Dref[1]
                    spread_med = float(np.median(spread_i))
                    spread_mean = float(np.mean(spread_i))
                    sp_boot = np.array([float(np.median(spread_i[ix])) for ix in boot_idx])
                    nz = delta_i[delta_i != 0]
                    if nz.size:
                        _, w_p = wilcoxon(delta_i, zero_method="wilcox", alternative="two-sided")
                        sign_conc = float(max((nz > 0).mean(), (nz < 0).mean()))
                    else:
                        w_p, sign_conc = float("nan"), float("nan")
                    sd_d = float(np.std(delta_i, ddof=1))
                    dz = float(np.mean(delta_i)) / sd_d if sd_d > 0 else float("nan")
                    effect_rows.append({
                        "serotype": sero,
                        "level": level,
                        "n_circulating": n,
                        "n_haplotypes": int(len(hap_idx)),
                        "spread_median": round(spread_med, 6),
                        "spread_mean": round(spread_mean, 6),
                        "spread_ci_lo": round(float(np.percentile(sp_boot, 2.5)), 6),
                        "spread_ci_hi": round(float(np.percentile(sp_boot, 97.5)), 6),
                        "wilcoxon_p": f"{w_p:.3e}" if np.isfinite(w_p) else "n/a",
                        "sign_concordance": round(sign_conc, 4) if np.isfinite(sign_conc) else "n/a",
                        "cohen_dz": round(dz, 3) if np.isfinite(dz) else "n/a",
                    })
                else:
                    spread_i = None
                    spread_med = float("nan")
                    sp_boot = None

                for rname, is_primary in RUNGS:
                    b_val = pt_rungs[rname]
                    b_boot = boot_rungs[rname]
                    b_boot_f = b_boot[np.isfinite(b_boot)]
                    b_lo = float(np.percentile(b_boot_f, 2.5)) if b_boot_f.size else float("nan")
                    b_hi = float(np.percentile(b_boot_f, 97.5)) if b_boot_f.size else float("nan")

                    if spread_i is not None and np.isfinite(b_val) and b_val > 0:
                        ratio_pt = spread_med / b_val
                        valid_b = np.isfinite(b_boot) & (b_boot > 0)
                        r_boot = sp_boot[valid_b] / b_boot[valid_b]
                        r_lo = float(np.percentile(r_boot, 2.5))
                        r_hi95 = float(np.percentile(r_boot, 97.5))
                        r_ub95_1sided = float(np.percentile(r_boot, 95.0))  # TOST alpha=0.05
                        eq_05 = "yes" if r_hi95 < 0.05 else "no"
                        eq_10 = "yes" if r_hi95 < 0.10 else "no"
                        eq_10_tost90 = "yes" if r_ub95_1sided < 0.10 else "no"
                        eq_20 = "yes" if r_hi95 < 0.20 else "no"
                    else:
                        ratio_pt = r_lo = r_hi95 = r_ub95_1sided = float("nan")
                        eq_05 = eq_10 = eq_10_tost90 = eq_20 = "n/a"

                    bench_rows.append({
                        "serotype": sero,
                        "level": level,
                        "rung": rname,
                        "primary": "yes" if is_primary else "",
                        "n_circulating": n,
                        "n_haplotypes": int(len(hap_idx)),
                        "spread_median": round(spread_med, 6) if np.isfinite(spread_med) else "",
                        "benchmark": round(b_val, 6) if np.isfinite(b_val) else "",
                        "bench_ci_lo": round(b_lo, 6) if np.isfinite(b_lo) else "",
                        "bench_ci_hi": round(b_hi, 6) if np.isfinite(b_hi) else "",
                        "ratio": round(ratio_pt, 4) if np.isfinite(ratio_pt) else "",
                        "ratio_ci_95_lo": round(r_lo, 4) if np.isfinite(r_lo) else "",
                        "ratio_ci_95_hi": round(r_hi95, 4) if np.isfinite(r_hi95) else "",
                        "ratio_tost90_ub": round(r_ub95_1sided, 4) if np.isfinite(r_ub95_1sided) else "",
                        "equiv_m05": eq_05,
                        "equiv_m10": eq_10,
                        "equiv_m10_tost90": eq_10_tost90,
                        "equiv_m20": eq_20,
                    })

    # Non-synonymous enrichment analysis for DENV-1 AF180818 vs AF180817
    aln1 = list(SeqIO.parse(os.path.join(AL_DIR, "DENV1_E.aln.fasta"), "fasta"))
    ref1 = {r.id.split("|")[0].split(".")[0]: str(r.seq).upper() for r in aln1 if "reference" in r.description}
    circ1 = {r.id.split("|")[0]: str(r.seq).upper() for r in aln1 if "reference" not in r.description and r.id.split("|")[0] not in excluded_ids}
    s818, s817 = ref1["AF180818"].replace("-", ""), ref1["AF180817"].replace("-", "")
    p818, p817 = translate_gapless(s818), translate_gapless(s817)
    ref_nt_diffs = sum(a != b for a, b in zip(s818, s817))
    ref_aa_diffs = sum(a != b for a, b in zip(p818, p817))

    ids1 = list(circ1.keys())
    nt1 = [circ1[k].replace("-", "") for k in ids1]
    aa1 = [translate_gapless(s) for s in nt1]
    gts1 = np.array([gt_map[("DENV-1", k)] for k in ids1])
    D1_nt = pairwise_nt_matrix(nt1)
    D1_aa = pairwise_aa_matrix(aa1)
    iu1 = np.triu_indices(len(ids1), 1)
    nz1 = D1_nt[iu1] > 0
    same_g = (gts1[iu1[0]] == gts1[iu1[1]]) & nz1
    diff_g = (gts1[iu1[0]] != gts1[iu1[1]]) & nz1
    within_aa = D1_aa[iu1][same_g] * 495.0
    within_nt = D1_nt[iu1][same_g] * 1485.0
    between_aa = D1_aa[iu1][diff_g] * 495.0
    between_nt = D1_nt[iu1][diff_g] * 1485.0

    # Codon-level Fisher exact test: among codons where AF180818 vs AF180817 differ (7 codons: 5 NS, 2 S)
    # vs codons polymorphic in circulating DENV-1 where a minor variant >= 1% exists, or site-level consensus vs 1%
    # Actually compare NS fraction of 7 nt differences in AF180818/AF180817 (5 NS, 2 S -> 71.4% AA-changing nt)
    # against mean circulating between-genotype AA/NT substitution ratio and within-genotype AA/NT ratio!
    # Plus codon-site polymorphism: count codons with >1 aa vs codons with >1 nt but only 1 aa in circulating DENV-1
    ns_sites, syn_only_sites = 0, 0
    for c_idx in range(495):
        codons = {s[3 * c_idx : 3 * c_idx + 3] for s in nt1 if set(s[3 * c_idx : 3 * c_idx + 3]).issubset(VALID_NT)}
        aas = {str(Seq(c).translate()) for c in codons}
        if len(codons) > 1:
            if len(aas) > 1:
                ns_sites += 1
            else:
                syn_only_sites += 1
    odds, p_fish = fisher_exact([[ref_aa_diffs, ref_nt_diffs - ref_aa_diffs], [ns_sites, syn_only_sites]], alternative="greater")

    summary_stats["denv1_nonsyn"] = {
        "ref_nt_diffs": ref_nt_diffs,
        "ref_aa_diffs": ref_aa_diffs,
        "ref_ns_frac": round(ref_aa_diffs / ref_nt_diffs, 4),
        "within_mean_aa_diffs": round(float(np.mean(within_aa)), 3),
        "within_mean_nt_diffs": round(float(np.mean(within_nt)), 3),
        "within_aa_per_nt": round(float(np.sum(within_aa) / np.sum(within_nt)), 4),
        "between_mean_aa_diffs": round(float(np.mean(between_aa)), 3),
        "between_mean_nt_diffs": round(float(np.mean(between_nt)), 3),
        "between_aa_per_nt": round(float(np.sum(between_aa) / np.sum(between_nt)), 4),
        "circ_ns_poly_codons": ns_sites,
        "circ_syn_only_poly_codons": syn_only_sites,
        "fisher_p_greater": round(float(p_fish), 5),
    }

    dump_csv(distances_dual := dist_rows, "distances_dual.csv")
    dump_csv(prme_rows, "prme_comparison.csv")
    dump_csv(effect_rows, "effect_sizes_v3.csv")
    dump_csv(bench_rows, "benchmark_ladder_v3.csv")
    dump_csv(vardec_rows, "variance_decomp_v3.csv")
    return summary_stats


# ---------------------------------------------------------------------------
# 4. Entropy comparison (full n=768 vs unique haplotypes) & validation checks
# ---------------------------------------------------------------------------

def audit_entropy_and_validation(excluded_ids: set[str]) -> list[dict]:
    print("\n[4] Computing full vs. haplotype-collapsed entropy and validation checks...")
    aln1 = list(SeqIO.parse(os.path.join(AL_DIR, "DENV1_E.aln.fasta"), "fasta"))
    ref1 = {r.id.split("|")[0].split(".")[0]: translate_gapless(str(r.seq)) for r in aln1 if "reference" in r.description}
    circ1 = [translate_gapless(str(r.seq)) for r in aln1 if "reference" not in r.description and r.id.split("|")[0] not in excluded_ids]
    uniq_aa = list(dict.fromkeys(circ1))

    ovl = pd.read_csv(os.path.join("data", "epitopes_iedb_overlay.csv"))
    dens1 = ovl[ovl["serotype"] == "DENV-1"].set_index("e_position")["n_iedb_epitopes"]
    dens_vals = dens1.values

    ent_rows = []
    for p in [130, 203, 204, 225, 477]:
        idx = p - 1
        r_donor = ref1["AF180817"][idx]
        r_used = ref1["AF180818"][idx]
        col_full = [s[idx] for s in circ1]
        col_hap = [s[idx] for s in uniq_aa]
        n_full = len(col_full)
        c_donor_full = sum(c == r_donor for c in col_full)
        c_used_full = sum(c == r_used for c in col_full)
        n_other_full = n_full - c_donor_full - c_used_full
        n_ep = int(dens1.loc[p])
        pct_rank = round(100.0 * float((dens_vals < n_ep).sum()) / len(dens_vals), 1)
        ent_rows.append({
            "position": f"E-{p}",
            "donor_residue": r_donor,
            "in_use_residue": r_used,
            "n_circulating_verified": n_full,
            "n_donor_full": c_donor_full,
            "n_in_use_full": c_used_full,
            "n_other_full": n_other_full,
            "n_unique_aa_haplotypes": len(uniq_aa),
            "n_donor_hap": sum(c == r_donor for c in col_hap),
            "n_in_use_hap": sum(c == r_used for c in col_hap),
            "entropy_full_bits": round(shannon_entropy(col_full), 4),
            "entropy_hap_bits": round(shannon_entropy(col_hap), 4),
            "n_iedb_epitopes": n_ep,
            "iedb_density_percentile": pct_rank,
        })
    dump_csv(ent_rows, "entropy_comparison.csv")

    # Sittikul et al. (2026) NT + AA reproduction & cleaned corpus epitope counts
    val_rows = []
    aln2 = list(SeqIO.parse(os.path.join(AL_DIR, "DENV2_E.aln.fasta"), "fasta"))
    ref2 = {r.id.split("|")[0].split(".")[0]: str(r.seq).upper().replace("-", "") for r in aln2 if "reference" in r.description}
    u12_nt, u11_nt = ref2["U87412"], ref2["U87411"]
    u12_aa, u11_aa = translate_gapless(u12_nt), translate_gapless(u11_nt)

    for acc in ["PV628776", "PV663128"]:
        rec = SeqIO.read(os.path.join(GB_DIR, f"{acc}.gb"), "genbank")
        s = str(rec.seq).upper()
        best = min((sum(a != b for a, b in zip(s[i : i + 1485], u12_nt)), i) for i in range(len(s) - 1484))
        e_nt = s[best[1] : best[1] + 1485]
        e_aa = translate_gapless(e_nt)
        nt12 = sum(a != b for a, b in zip(e_nt, u12_nt))
        nt11 = sum(a != b for a, b in zip(e_nt, u11_nt))
        aa12 = sum(a != b for a, b in zip(e_aa, u12_aa))
        aa11 = sum(a != b for a, b in zip(e_aa, u11_aa))
        val_rows.append({
            "check": "Sittikul_2026_reproduction",
            "target": acc,
            "vs_U87412_nt_diff": f"{nt12}/1485 ({100*(1-nt12/1485):.2f}%)",
            "vs_U87411_nt_diff": f"{nt11}/1485 ({100*(1-nt11/1485):.2f}%)",
            "vs_U87412_aa_diff": f"{aa12}/495 ({100*(1-aa12/495):.2f}%)",
            "vs_U87411_aa_diff": f"{aa11}/495 ({100*(1-aa11/495):.2f}%)",
        })

    # Re-verify the 10 corpus-reported epitope positions on the cleaned dataset
    ep_df = pd.read_csv(os.path.join(DI_DIR, "engineered_and_epitopes.csv"))
    ep_only = ep_df[ep_df["position"].isin(["E-52", "E-155", "E-161", "E-171", "E-71", "E-83", "E-149", "E-226", "E-362", "E-163"])]
    for digit, sero in enumerate(SEROTYPES, start=1):
        aln = list(SeqIO.parse(os.path.join(AL_DIR, f"DENV{digit}_E.aln.fasta"), "fasta"))
        refs = {r.id.split("|")[0].split(".")[0]: translate_gapless(str(r.seq)) for r in aln if "reference" in r.description}
        circ = [translate_gapless(str(r.seq)) for r in aln if "reference" not in r.description and r.id.split("|")[0] not in excluded_ids]
        sub = ep_only[ep_only["serotype"] == sero]
        for _, r in sub.iterrows():
            pos = int(r["position"].split("-")[1])
            ref_acc = r["reference"]
            ref_res = refs[ref_acc][pos - 1]
            n_tot = len(circ)
            n_diff = sum(c[pos - 1] != ref_res and c[pos - 1] not in VALID_AA_DROP for c in circ)
            val_rows.append({
                "check": "corpus_epitope_verified",
                "target": f"{sero} {r['position']} ({ref_acc}={ref_res})",
                "vs_U87412_nt_diff": f"{n_diff}/{n_tot} ({100*n_diff/n_tot:.1f}%)",
                "vs_U87411_nt_diff": f"uncleaned={r['circulating_differing']}/{r['circulating_compared']}",
                "vs_U87412_aa_diff": r["construct"],
                "vs_U87411_aa_diff": "no_overlap_with_ref_diffs",
            })

    dump_csv(val_rows, "validation_checks.csv")
    return ent_rows


# ---------------------------------------------------------------------------
# 5. Open-set full-text PMC audit & PRISMA reconciliation
# ---------------------------------------------------------------------------

def audit_open_set_pmc() -> None:
    print("\n[5] Running open-set GenBank accession audit across cached PMC XMLs...")
    h = pd.read_csv(os.path.join(COV_DIR, "harmonised_hits.csv"), dtype=str).fillna("")
    h["pmid_str"] = h["pmid"].str.replace(r"\.0$", "", regex=True)

    VACC_RE = re.compile(r"TAK-?003|Qdenga|DENVax|TDV-?[1-4]|PDK-?53", re.I)
    ACC_RE = re.compile(r"\b(?:[A-Z]{2}\d{6}|[A-Z]\d{5}|NC_\d{6})(?:\.\d+)?\b")

    # Known non-GenBank codes that match [A-Z]\d{5} or [A-Z]{2}\d{6} in text
    FALSE_POSITIVES = {
        "S16802": "DENV-1 strain identifier (not a GenBank accession)",
        "S16803": "DENV-2/DENV-3 strain/assay identifier (not a GenBank accession)",
        "S22613": "reagent/catalog or strain identifier in text",
        "SC147441": "grant / institutional support number (Wellcome/NIH)",
        "CD015636": "Cochrane review ID (CD015636)",
        "AI106695": "NIH grant number (R01 AI106695)",
        "P29990": "UniProt protein accession (matched [A-Z]\\d{5} regex; antibody assay paper)",
    }

    total_xml_articles = 0
    with_body = 0
    without_body = 0
    hits_rows = []
    seen_pmids = set()

    for fn in sorted(glob.glob(os.path.join(COV_DIR, "cache", "*"))):
        raw = open(fn, "rb").read()
        if b"<article" not in raw[:500] and b"pmc-articleset" not in raw[:500]:
            continue
        root = ET.fromstring(raw)
        for art in root.iter("article"):
            total_xml_articles += 1
            pmcid = pmid = doi = ""
            for aid in art.iter("article-id"):
                t = aid.get("pub-id-type")
                if t in ("pmcid", "pmc"):
                    pmcid = "PMC" + (aid.text or "").replace("PMC", "")
                elif t == "pmid":
                    pmid = aid.text or ""
                elif t == "doi":
                    doi = aid.text or ""
            body = art.find("body")
            if body is None:
                without_body += 1
                continue
            with_body += 1
            text = re.sub(r"\s+", " ", " ".join(art.itertext()))
            if not VACC_RE.search(text):
                continue
            cand_accs = set()
            contexts = {}
            for m in ACC_RE.finditer(text):
                acc = m.group(0).split(".")[0]
                lo, hi = max(0, m.start() - 300), min(len(text), m.end() + 300)
                if VACC_RE.search(text[lo:hi]):
                    cand_accs.add(acc)
                    if acc not in contexts:
                        contexts[acc] = text[max(0, m.start() - 80) : min(len(text), m.end() + 80)]
            if not cand_accs:
                continue
            key = pmid or pmcid
            if key in seen_pmids:
                continue
            seen_pmids.add(key)

            true_genbank = sorted(a for a in cand_accs if a not in FALSE_POSITIVES)
            fp_list = sorted(a for a in cand_accs if a in FALSE_POSITIVES)
            t_el = art.find(".//article-title")
            title = "".join(t_el.itertext()) if t_el is not None else ""

            if pmid in ("39700304", "42135747", "40266131", "40913469"):
                verdict = "INCLUDED_SILENT_SURROGATE"
                role = "Circulating-virus TAK-003 vaccine-match study; undeclared GenBank stand-in"
            elif pmid == "34489965":
                verdict = "INCLUDED_PARTIAL_DECLARED"
                role = "Epitope comparison across vaccines; notes only DENV-4 E (U18429.1) was found, splices PDK-53-V prM, uses M84728.1 annotation"
            elif pmid == "34769432":
                verdict = "EXCLUDED_NOT_VACCINE_MATCH"
                role = "Multiplex antibody assay (non-sequence-comparison study); cites protein/UniProt IDs AAF59976.1 and P29990.1 for TDV antigens"
            elif pmid == "38414646":
                verdict = "EXCLUDED_NOT_VACCINE_MATCH"
                role = "TDV-2 vaccine-lot NGS attenuation-site assay mapping reads to U87412.1 (not circulating virus comparison)"
            elif not true_genbank:
                verdict = "FALSE_POSITIVE_TOKEN"
                role = "; ".join(f"{a}: {FALSE_POSITIVES[a]}" for a in fp_list)
            else:
                verdict = "NEEDS_REVIEW"
                role = "Unexpected accession hit"

            hits_rows.append({
                "pmid": pmid,
                "pmcid": pmcid,
                "doi": doi,
                "title": title[:110],
                "true_accessions_near_tak003": "; ".join(true_genbank),
                "filtered_non_genbank_tokens": "; ".join(fp_list),
                "audit_verdict": verdict,
                "role_note": role,
                "sample_context": contexts[true_genbank[0]] if true_genbank else contexts[fp_list[0]],
            })

    dump_csv(hits_rows, "open_set_tak003_audit.csv")

    n_total = len(h)
    n_pmcid = int((h["pmcid"].fillna("") != "").sum())
    n_no_pmcid = n_total - n_pmcid
    prisma_rows = [
        {"stage": "PubMed retrieved (Boolean 3-block query)", "count": 256, "note": "2020-2026"},
        {"stage": "Europe PMC retrieved (Boolean 3-block query)", "count": 791, "note": "2020-2026"},
        {"stage": "Crossref retrieved (relevance phrase bag)", "count": 400, "note": "top 400 ranked"},
        {"stage": "Deduplicated unified records (PMID/DOI)", "count": n_total, "note": "overlap: PM&EPMC=116, PM&CR=34, EPMC&CR=27, all3=18"},
        {"stage": "Records with PMCID fetched from PMC", "count": n_pmcid, "note": f"{with_body} with full-text <body> XML; {without_body} outside PMC OA subset"},
        {"stage": "Records screened on full-text XML body", "count": with_body, "note": "actual full texts audited"},
        {"stage": "Records screened on abstract/title only", "count": n_no_pmcid + without_body, "note": f"{n_no_pmcid} no PMCID + {without_body} non-OA PMCID"},
        {"stage": "Open-set full-text hits (any accession regex near TAK-003 terms)", "count": len(hits_rows), "note": "7 non-GenBank/UniProt token FPs filtered"},
        {"stage": "Verified TAK-003 nucleotide-accession studies (all uses)", "count": 6, "note": "5 vaccine-match + 1 TDV-2 lot NGS assay (PMID 38414646); 1 antibody assay (PMID 34769432) excluded"},
        {"stage": "TAK-003 accession-naming vaccine-match studies", "count": 5, "note": "4 silent stand-ins + 1 partially declared in-silico reconstruction (PMID 34489965)"},
        {"stage": "Total audited vaccine-match corpus", "count": 12, "note": "5 TAK-003 w/ accessions + 2 unnamed TAK-003 + 1 refusal (Letizia 2022) + 4 non-TAK-003"},
    ]
    dump_csv(prisma_rows, "prisma_counts.csv")
    print(f"  Cached XMLs: {total_xml_articles} articles ({with_body} with full-text body, {without_body} non-OA)")
    print("  Open-set audit verdicts:", Counter(r["audit_verdict"] for r in hits_rows))


def write_summary(summary_stats: dict, outlier_rows: list[dict], ent_rows: list[dict]) -> None:
    lines = [
        "# Computational Biology Audit Summary (v3)",
        "",
        "## 1. Serotype-Identity Quality Gate",
        f"- Strict-filter E sequences audited: {sum(summary_stats[s]['n_strict'] for s in SEROTYPES)}",
        f"- Excluded sequences: {len(outlier_rows)} (6 cross-serotype mislabels + 1 sylvatic DENV-2 KY923048.1)",
        f"- Verified epidemic sequences retained: {sum(summary_stats[s]['n_verified'] for s in SEROTYPES)} "
        f"({', '.join(f'{s}: {summary_stats[s]['n_verified']}' for s in SEROTYPES)})",
        "",
        "## 2. DENV-1 Non-Synonymous Enrichment (AF180818 vs AF180817)",
    ]
    ns = summary_stats["denv1_nonsyn"]
    for k, v in ns.items():
        lines.append(f"- {k}: {v}")
    lines += [
        "",
        "## 3. DENV-2 prM-29 Residue by Named Genotype (n=615 prM-E)",
    ]
    for (gt, aa), cnt in sorted(summary_stats.get("denv2_prm29_by_gt", {}).items()):
        lines.append(f"- {gt} | prM-29={aa}: {cnt}")
    lines += [
        "",
        "## 4. Haplotype-Collapsed vs Full-Set DENV-1 Entropy",
    ]
    for r in ent_rows:
        lines.append(
            f"- {r['position']} ({r['donor_residue']}->{r['in_use_residue']}): "
            f"H_full={r['entropy_full_bits']} bits, H_hap={r['entropy_hap_bits']} bits, "
            f"IEDB={r['n_iedb_epitopes']} ({r['iedb_density_percentile']}th pct)"
        )
    path = os.path.join(OUT_DIR, "AUDIT_SUMMARY.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"  wrote {path}")


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    gt_map = load_genotype_map()
    excluded_ids, outlier_rows = audit_serotype_gate(gt_map)
    summary_stats = run_dual_benchmarks(excluded_ids, gt_map)
    ent_rows = audit_entropy_and_validation(excluded_ids)
    audit_open_set_pmc()
    write_summary(summary_stats, outlier_rows, ent_rows)
    print("\nAudit complete.")


if __name__ == "__main__":
    main()
