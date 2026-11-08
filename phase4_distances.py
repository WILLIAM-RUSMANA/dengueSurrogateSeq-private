#!/usr/bin/env python3
"""
PHASE 4, steps 3-6 -- alignment, distances, benchmark, overlay.

3. MAFFT alignment per serotype, on the TRIMMED prM-E / E regions only
   (full genomes are never aligned).
4. Normalised Hamming distance -- mismatch proportion over columns where
   both sequences have a non-gap character -- from every circulating
   sequence to every candidate reference for that serotype.
5. Between-"genotype" pairwise distances as a benchmark distribution.
   NCBI Virus genotype labels are not usable here (its Genotype_s field
   carries the serotype digit, and a genotype is parseable from free-text
   Note_s for only 3%/0%/24%/3% of DENV-1/2/3/4), so clusters are derived
   FROM THE DATA and used as a genotype proxy: average-linkage hierarchical
   clustering on the circulating pairwise distance matrix, cut at the
   antimode of that matrix's own distance histogram. The method and the cut
   are reported. Where NCBI labels do exist they are reported alongside.
6. The engineered construct substitutions from the brief are checked against
   each reference, and every position that differs from a reference is mapped
   against E epitope positions taken from the corpus papers themselves (each
   with the PMID that states it).

Subsampling: the brief allows subsampling to 2,000 per genotype if runtime
exceeds 30 minutes. The largest serotype set here is under 800 sequences and
the whole script runs in minutes, so NO SUBSAMPLING WAS APPLIED.

Usage:  python3 phase4_distances.py
Output: data/distances/DENV{n}_to_references.csv
        data/distances/DENV{n}_reference_summary.csv
        data/distances/benchmark_summary.csv
        data/distances/engineered_and_epitopes.csv
        data/aligned/*.fasta
"""

import csv
import os
import subprocess
import sys

import numpy as np
from Bio import SeqIO
from Bio.Seq import Seq
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform

EX_DIR = os.path.join("data", "extracted")
AL_DIR = os.path.join("data", "aligned")
DI_DIR = os.path.join("data", "distances")
GAP = ord("-")

SEROTYPES = ["DENV-1", "DENV-2", "DENV-3", "DENV-4"]

# Which reference each vaccine actually got in the corpus (Phase 1).
REF_ROLE = {
    "AF180818": "TAK-003 DENV-1, as used by PMIDs 39700304 & 42135747",
    "AF180817": "DENV-1 wild-type donor 16007 (Huang's citation); not used "
                "by any corpus paper",
    "KX239894": "CYD-TDV DENV-1", "AY145123": "TV003/Butantan DENV-1",
    "NC_001477": "DENV-1 RefSeq (extraction anchor)",
    "U87412": "TAK-003 DENV-2, as used by PMIDs 39700304 & 42135747",
    "U87411": "cited as 'Qdenga vaccine strain' by PMID 40266131; record "
              "states strain 16681 (unattenuated parent)",
    "KU725663": "second '16681' deposit; not used as a vaccine reference",
    "KU725664": "cited as PDK53 by PMID 40913469",
    "NC_001474": "DENV-2 RefSeq (extraction anchor)",
    "KX239895": "CYD-TDV DENV-2", "AY744149": "TV003/Butantan DENV-2",
    "KU725665": "TAK-003 DENV-3, as used by PMIDs 39700304 & 42135747",
    "KX239896": "CYD-TDV DENV-3",
    "AF349753": "CYD-TDV DENV-3 (PaH881/88), as used by PMID 36962260",
    "AY656170": "TV003/Butantan DENV-3 - cloning-vector record, not "
                "extractable",
    "NC_001475": "DENV-3 RefSeq (extraction anchor)",
    "U18429": "TAK-003 DENV-4, as used by PMIDs 39700304 & 42135747; "
              "1637 bp partial record",
    "KX239897": "CYD-TDV DENV-4", "AF326827": "TV003/Butantan DENV-4",
    "NC_002640": "DENV-4 RefSeq (extraction anchor)",
}

# The TAK-003 reference each serotype's headline comparison uses.
TAK003_REF = {"DENV-1": "AF180818", "DENV-2": "U87412",
              "DENV-3": "KU725665", "DENV-4": "U18429"}

# Engineered construct substitutions listed in the brief. These are present in
# the real TAK-003 construct and absent from any wild-type donor, so a
# published reference sequence should NOT carry them -- that is what is
# checked. Positions are 1-based within the named protein.
ENGINEERED = [
    {"construct": "D2/3", "protein": "E", "pos": 345,
     "wt": "H", "engineered": "L", "serotype": "DENV-3"},
    {"construct": "D2/4", "protein": "C", "pos": 100,
     "wt": "R", "engineered": "S", "serotype": "DENV-4"},
    {"construct": "D2/4", "protein": "E", "pos": 364,
     "wt": "A", "engineered": "V", "serotype": "DENV-4"},
    {"construct": "D2/4", "protein": "E", "pos": 447,
     "wt": "M", "engineered": "L", "serotype": "DENV-4"},
]

# E epitope / antigenically-important positions, each taken from a corpus
# paper's own text. Nothing here is recalled; the quote is in the source
# column so each can be checked.
EPITOPES = [
    ("DENV-1", 52, "1F4", "41762122",
     "'the N52D mutation within the epitope altered the paratope "
     "interaction'"),
    ("DENV-1", 155, "1F4 (HMAb)", "37933502",
     "'mismatches in aa residues at positions E155 and E161 located in the "
     "epitope of the human anti-DENV-1 monoclonal antibody HMAb 1F4'"),
    ("DENV-1", 161, "1F4 (HMAb)", "37933502",
     "'mismatches in aa residues at positions E155 and E161 ... HMAb 1F4'"),
    ("DENV-1", 171, "vaccine-strain comparison", "42135747",
     "'amino acid differences in the envelope protein at positions 52, 155, "
     "and 171'"),
    ("DENV-2", 71, "mAb-targeted epitope site", "40266131",
     "'mismatches at mAb-targeted epitope sites (E71, E149, and E226)'"),
    ("DENV-2", 149, "mAb-targeted epitope site", "40266131",
     "'mismatches at mAb-targeted epitope sites (E71, E149, and E226)'"),
    ("DENV-2", 226, "mAb-targeted epitope site", "40266131",
     "'mismatches at mAb-targeted epitope sites (E71, E149, and E226)'"),
    ("DENV-2", 83, "vaccine-strain comparison", "42135747",
     "'amino acid substitutions in the envelope protein at positions 71, 83, "
     "149, 226, and 362'"),
    ("DENV-2", 362, "vaccine-strain comparison", "42135747",
     "'... positions 71, 83, 149, 226, and 362'"),
    ("DENV-4", 163, "5H2", "42135747",
     "'amino acid changes in the envelope protein at position 163 of 5H2'"),
]


def read_fasta(path):
    names, seqs, sources = [], [], []
    for rec in SeqIO.parse(path, "fasta"):
        names.append(rec.id)
        seqs.append(str(rec.seq).upper())
        sources.append("reference" if "reference" in rec.description
                       else "circulating")
    return names, seqs, sources


def mafft(in_path, out_path):
    if os.path.exists(out_path) and os.path.getsize(out_path) > 1000:
        return out_path
    print(f"    MAFFT -> {os.path.basename(out_path)}", flush=True)
    with open(out_path, "w") as fh:
        p = subprocess.run(["mafft", "--auto", "--quiet", "--thread", "-1",
                            in_path], stdout=fh, stderr=subprocess.PIPE)
    if p.returncode != 0:
        sys.exit(f"MAFFT failed: {p.stderr.decode()[:400]}")
    return out_path


def to_matrix(seqs):
    L = len(seqs[0])
    if any(len(s) != L for s in seqs):
        sys.exit("aligned sequences differ in length")
    return np.frombuffer("".join(seqs).encode(), dtype=np.uint8).reshape(
        len(seqs), L)


def dist_one_to_many(ref_row, mat):
    """Normalised Hamming distance: mismatches / columns non-gap in both."""
    valid = (mat != GAP) & (ref_row != GAP)
    mism = (mat != ref_row) & valid
    n = valid.sum(1)
    with np.errstate(invalid="ignore", divide="ignore"):
        d = np.where(n > 0, mism.sum(1) / np.maximum(n, 1), np.nan)
    return d, n


def pairwise(mat, chunk=64):
    """Full pairwise normalised Hamming distance matrix."""
    n = mat.shape[0]
    D = np.zeros((n, n), dtype=np.float32)
    for i in range(0, n, chunk):
        blk = mat[i:i + chunk][:, None, :]
        valid = (blk != GAP) & (mat[None, :, :] != GAP)
        mism = (blk != mat[None, :, :]) & valid
        cnt = valid.sum(2)
        with np.errstate(invalid="ignore", divide="ignore"):
            D[i:i + chunk] = np.where(cnt > 0,
                                      mism.sum(2) / np.maximum(cnt, 1),
                                      np.nan)
    D = (D + D.T) / 2
    np.fill_diagonal(D, 0.0)
    return D


def antimode(values, bins=120):
    """Lowest-density point between the two largest histogram modes."""
    v = values[np.isfinite(values)]
    if v.size < 20:
        return None, "too few pairs to find an antimode"
    h, edges = np.histogram(v, bins=bins)
    centres = (edges[:-1] + edges[1:]) / 2
    peak1 = int(np.argmax(h))
    # find the largest peak separated from peak1 by at least 8 bins
    mask = np.abs(np.arange(len(h)) - peak1) >= 8
    if not mask.any() or h[mask].max() == 0:
        return None, "distance histogram is unimodal; no antimode"
    peak2 = int(np.arange(len(h))[mask][np.argmax(h[mask])])
    lo, hi = sorted((peak1, peak2))
    valley = lo + int(np.argmin(h[lo:hi + 1]))
    return float(centres[valley]), (
        f"antimode at {centres[valley]:.4f} between histogram modes "
        f"{centres[lo]:.4f} and {centres[hi]:.4f}")


def translate_region(nt):
    s = nt.replace("-", "")
    s = s[:len(s) - len(s) % 3]
    return str(Seq(s).translate())


def main():
    os.makedirs(AL_DIR, exist_ok=True)
    os.makedirs(DI_DIR, exist_ok=True)
    bench_rows, ref_summary_rows, eng_rows = [], [], []

    for sero in SEROTYPES:
        tag = sero.replace("-", "")
        print(f"\n[{sero}]")
        for region in ("E", "prME"):
            src = os.path.join(EX_DIR, f"{tag}_{region}.fasta")
            if not os.path.exists(src):
                continue
            aln = mafft(src, os.path.join(AL_DIR, f"{tag}_{region}.aln.fasta"))
            names, seqs, sources = read_fasta(aln)
            mat = to_matrix(seqs)
            idx = {n: i for i, n in enumerate(names)}
            refs = [n for n, s in zip(names, sources) if s == "reference"]
            circ = [i for i, s in enumerate(sources) if s == "circulating"]
            cmat = mat[circ]
            cnames = [names[i] for i in circ]
            print(f"  {region}: {len(names)} seqs, {mat.shape[1]} columns, "
                  f"{len(refs)} references, {len(circ)} circulating")

            # ---- step 4: distances to every reference ----
            per_ref = {}
            rows = []
            for r in refs:
                d, n = dist_one_to_many(mat[idx[r]], cmat)
                per_ref[r] = d
                for nm, dv, nv in zip(cnames, d, n):
                    rows.append({"serotype": sero, "region": region,
                                 "circulating": nm, "reference": r,
                                 "reference_role": REF_ROLE.get(r, ""),
                                 "distance": f"{dv:.6f}",
                                 "compared_columns": int(nv)})
            out = os.path.join(DI_DIR, f"{tag}_{region}_to_references.csv")
            with open(out, "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)

            print(f"    {'reference':<11}{'role':<10}{'mean':>9}{'median':>9}"
                  f"{'IQR':>9}{'min':>8}{'max':>8}")
            for r in refs:
                d = per_ref[r][np.isfinite(per_ref[r])]
                if d.size == 0:
                    continue
                q1, q3 = np.percentile(d, [25, 75])
                role = "TAK-003" if r == TAK003_REF.get(sero) else ""
                print(f"    {r:<11}{role:<10}{d.mean():>9.5f}"
                      f"{np.median(d):>9.5f}{q3-q1:>9.5f}"
                      f"{d.min():>8.5f}{d.max():>8.5f}")
                ref_summary_rows.append({
                    "serotype": sero, "region": region, "reference": r,
                    "reference_role": REF_ROLE.get(r, ""),
                    "is_tak003_ref": r == TAK003_REF.get(sero),
                    "n_circulating": int(d.size),
                    "mean": f"{d.mean():.6f}", "median": f"{np.median(d):.6f}",
                    "q1": f"{q1:.6f}", "q3": f"{q3:.6f}",
                    "iqr": f"{q3-q1:.6f}",
                    "min": f"{d.min():.6f}", "max": f"{d.max():.6f}",
                })

            # between-reference spread: per circulating sequence, the range
            # of distances it gets depending on which reference is chosen
            stack = np.vstack([per_ref[r] for r in refs])
            spread = np.nanmax(stack, 0) - np.nanmin(stack, 0)
            spread = spread[np.isfinite(spread)]
            print(f"    between-reference spread (all refs): "
                  f"median {np.median(spread):.5f}, "
                  f"mean {spread.mean():.5f}, max {spread.max():.5f}")

            # same, restricted to the TAK-003 candidates only
            tak_cands = [r for r in refs
                         if "TAK-003" in REF_ROLE.get(r, "")
                         or "Qdenga" in REF_ROLE.get(r, "")
                         or "PDK53" in REF_ROLE.get(r, "")
                         or r == "AF180817"]
            tspread = None
            if len(tak_cands) > 1:
                ts = np.vstack([per_ref[r] for r in tak_cands])
                tspread = np.nanmax(ts, 0) - np.nanmin(ts, 0)
                tspread = tspread[np.isfinite(tspread)]
                print(f"    between-reference spread (TAK-003 candidates "
                      f"{','.join(tak_cands)}): median "
                      f"{np.median(tspread):.5f}, max {tspread.max():.5f}")

            # ---- step 5: benchmark, only on E ----
            if region == "E":
                print("    computing circulating pairwise matrix ...",
                      flush=True)
                D = pairwise(cmat)
                tri = D[np.triu_indices_from(D, k=1)]
                cut, how = antimode(tri)
                clusters, nclust, bmed, biqr = None, 0, np.nan, np.nan
                if cut is not None:
                    Dc = np.nan_to_num(D, nan=float(np.nanmax(D)))
                    Z = linkage(squareform(Dc, checks=False), method="average")
                    clusters = fcluster(Z, t=cut, criterion="distance")
                    nclust = len(set(clusters))
                    same = clusters[:, None] == clusters[None, :]
                    iu = np.triu_indices_from(D, k=1)
                    between = D[iu][~same[iu]]
                    between = between[np.isfinite(between)]
                    if between.size:
                        q1, q3 = np.percentile(between, [25, 75])
                        bmed, biqr = float(np.median(between)), float(q3 - q1)
                        print(f"    benchmark: {nclust} data-derived clusters "
                              f"at cut {cut:.5f}; between-cluster distance "
                              f"median {bmed:.5f}, IQR {biqr:.5f} "
                              f"(Q1 {q1:.5f}, Q3 {q3:.5f})")
                else:
                    print(f"    benchmark: NOT COMPUTED -- {how}")

                bench_rows.append({
                    "serotype": sero,
                    "n_circulating": len(circ),
                    "pairs": int(tri.size),
                    "cluster_method": "average-linkage hierarchical "
                                      "clustering on the circulating "
                                      "normalised-Hamming matrix",
                    "cut_basis": how,
                    "cut": "" if cut is None else f"{cut:.6f}",
                    "n_clusters": nclust,
                    "between_cluster_median": "" if np.isnan(bmed)
                                              else f"{bmed:.6f}",
                    "between_cluster_iqr": "" if np.isnan(biqr)
                                           else f"{biqr:.6f}",
                    "between_reference_spread_median_all":
                        f"{np.median(spread):.6f}",
                    "between_reference_spread_max_all":
                        f"{spread.max():.6f}",
                    "between_reference_spread_median_tak003":
                        "" if tspread is None else f"{np.median(tspread):.6f}",
                    "between_reference_spread_max_tak003":
                        "" if tspread is None else f"{tspread.max():.6f}",
                    "subsampled": "no - set under 800 sequences, runtime "
                                  "well under 30 min",
                })

                # ---- step 6: engineered substitutions + epitope overlay ----
                for spec in ENGINEERED:
                    if spec["serotype"] != sero or spec["protein"] != "E":
                        continue
                    for r in refs:
                        prot = translate_region(seqs[idx[r]])
                        obs = (prot[spec["pos"] - 1]
                               if len(prot) >= spec["pos"] else "")
                        eng_rows.append({
                            "serotype": sero, "reference": r,
                            "reference_role": REF_ROLE.get(r, ""),
                            "construct": spec["construct"],
                            "position": f"E-{spec['pos']}",
                            "brief_wild_type": spec["wt"],
                            "brief_engineered": spec["engineered"],
                            "observed_in_reference": obs,
                            "carries_engineered_residue":
                                obs == spec["engineered"],
                            "matches_wild_type": obs == spec["wt"],
                        })

                # epitope overlay against the TAK-003 reference
                tref = TAK003_REF.get(sero)
                if tref in idx:
                    tprot = translate_region(seqs[idx[tref]])
                    eps = [e for e in EPITOPES if e[0] == sero]
                    for _, pos, mab, pmid, quote in eps:
                        if len(tprot) < pos:
                            continue
                        rres = tprot[pos - 1]
                        diff = 0
                        tot = 0
                        for i in circ:
                            cp = translate_region(seqs[i])
                            if len(cp) < pos:
                                continue
                            tot += 1
                            if cp[pos - 1] != rres:
                                diff += 1
                        eng_rows.append({
                            "serotype": sero, "reference": tref,
                            "reference_role": REF_ROLE.get(tref, ""),
                            "construct": f"epitope {mab} (PMID {pmid})",
                            "position": f"E-{pos}",
                            "brief_wild_type": "", "brief_engineered": "",
                            "observed_in_reference": rres,
                            "carries_engineered_residue": "",
                            "matches_wild_type": "",
                            "circulating_differing": diff,
                            "circulating_compared": tot,
                            "fraction_differing":
                                f"{diff/tot:.4f}" if tot else "",
                            "source_quote": quote,
                        })
                        print(f"    epitope E-{pos} ({mab}, PMID {pmid}): "
                              f"ref {tref} has {rres}; {diff}/{tot} "
                              f"circulating differ")

    for path, rws in ((os.path.join(DI_DIR, "reference_summary.csv"),
                       ref_summary_rows),
                      (os.path.join(DI_DIR, "benchmark_summary.csv"),
                       bench_rows),
                      (os.path.join(DI_DIR, "engineered_and_epitopes.csv"),
                       eng_rows)):
        if not rws:
            continue
        keys = sorted({k for r in rws for k in r})
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
            w.writeheader()
            w.writerows(rws)
        print(f"\nwrote {path} ({len(rws)} rows)")


if __name__ == "__main__":
    main()
