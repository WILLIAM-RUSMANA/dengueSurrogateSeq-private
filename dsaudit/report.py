"""Aggregation, scientific-parity checks and the audit report."""

from __future__ import annotations

import csv
import os
import statistics
from collections import defaultdict

from .config import (LEGACY_DIST_DIR, LEGACY_PROVENANCE_CSV, SEROTYPES,
                     TAK003_CANDIDATES, epitope_positions)
from .coordinator import results_checksum


# ---------------------------------------------------------------- parity
def compare_results(a: dict, b: dict) -> dict:
    """Record-by-record parity between two result sets (logical key -> data)."""
    only_a = sorted(set(a) - set(b))
    only_b = sorted(set(b) - set(a))
    differ = sorted(k for k in set(a) & set(b) if a[k] != b[k])
    return {"records_a": len(a), "records_b": len(b),
            "only_in_a": len(only_a), "only_in_b": len(only_b),
            "differing": len(differ),
            "identical": not (only_a or only_b or differ),
            "checksum_a": results_checksum(a),
            "checksum_b": results_checksum(b),
            "examples": (only_a[:3] + only_b[:3] + differ[:3])}


# --------------------------------------------------------------- tables
def _by_kind(results: dict, prefix: str):
    return [v for k, v in results.items() if k.startswith(prefix + "|")]


def provenance_table(results: dict) -> list[dict]:
    """One row per accession-use occurrence, ordered for reading."""
    rows = _by_kind(results, "prov")
    return sorted(rows, key=lambda r: (r["accession_cited"], r["pmid"],
                                       r["occurrence_id"]))


def accession_verdicts(results: dict) -> dict:
    """accession (unversioned) -> (verdict, set of PMIDs). Checks consistency."""
    out: dict[str, dict] = {}
    for r in _by_kind(results, "prov"):
        acc = r["accession_version"].rsplit(".", 1)[0]
        e = out.setdefault(acc, {"verdicts": set(), "pmids": set(),
                                 "strain": r["strain"],
                                 "isolate": r["isolate"],
                                 "definition": r["definition"],
                                 "length_bp": r["length_bp"],
                                 "used_for": r["used_for"]})
        e["verdicts"].add(r["verdict"])
        if r["pmid"] != "CONTROL":
            e["pmids"].add(r["pmid"])
    return out


def distance_summary(results: dict) -> list[dict]:
    """Per serotype x reference: n, mean/median nt and aa distance."""
    groups = defaultdict(list)
    for r in _by_kind(results, "cmp"):
        if r["status"] != "OK":
            continue
        groups[(r["serotype"], r["reference"])].append(r)
    out = []
    for (s, ref), rs in sorted(groups.items()):
        # replicas (#r) are synthetic duplicates: exclude from statistics
        base = [x for x in rs if "#r" not in x["seq_id"]]
        nt = [x["nt_mismatch"] / x["nt_columns"] for x in base]
        aa = [x["aa_mismatch"] / x["aa_columns"] for x in base
              if x["aa_columns"]]
        if not nt:
            continue
        out.append({"serotype": s, "reference": ref, "n": len(nt),
                    "nt_mean": statistics.fmean(nt),
                    "nt_median": statistics.median(nt),
                    "aa_mean": statistics.fmean(aa) if aa else None,
                    "aa_median": statistics.median(aa) if aa else None})
    return out


def reference_sensitivity(results: dict) -> list[dict]:
    """Per-sequence spread of nt distance across the TAK-003 candidate set."""
    per_seq = defaultdict(dict)
    for r in _by_kind(results, "cmp"):
        if r["status"] == "OK" and "#r" not in r["seq_id"]:
            per_seq[(r["serotype"], r["seq_id"])][r["reference"]] = \
                r["nt_mismatch"] / r["nt_columns"]
    out = []
    for s in SEROTYPES:
        cands = TAK003_CANDIDATES[s]
        spreads = []
        for (ss, _), d in per_seq.items():
            if ss != s:
                continue
            vals = [d[c] for c in cands if c in d]
            if len(vals) >= 2:
                spreads.append(max(vals) - min(vals))
        out.append({"serotype": s, "candidates": ",".join(cands),
                    "n_sequences": len(spreads),
                    "median_spread": statistics.median(spreads)
                    if spreads else None,
                    "max_spread": max(spreads) if spreads else None,
                    "testable": len(cands) >= 2})
    return out


def epitope_counts(results: dict) -> list[dict]:
    """How many circulating sequences differ at each curated epitope position."""
    cnt = defaultdict(int)
    tot = defaultdict(int)
    for r in _by_kind(results, "cmp"):
        if r["status"] != "OK" or "#r" in r["seq_id"]:
            continue
        tot[(r["serotype"], r["reference"])] += 1
        for p in r["epitope_mismatch_positions"]:
            cnt[(r["serotype"], r["reference"], p)] += 1
    out = []
    for (s, ref), n in sorted(tot.items()):
        for p in epitope_positions(s):
            out.append({"serotype": s, "reference": ref, "position": p,
                        "differing": cnt.get((s, ref, p), 0), "compared": n})
    return out


def engineered_catalogue(results: dict) -> list[dict]:
    out = []
    for r in _by_kind(results, "refprof"):
        for e in r["engineered"]:
            out.append({"serotype": r["serotype"], "reference": r["accession"],
                        **e})
    return sorted(out, key=lambda r: (r["serotype"], r["position"],
                                      r["reference"]))


def write_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def write_report(results: dict, out_dir: str):
    os.makedirs(out_dir, exist_ok=True)
    write_csv(os.path.join(out_dir, "provenance_occurrences.csv"),
              provenance_table(results))
    write_csv(os.path.join(out_dir, "distance_summary.csv"),
              distance_summary(results))
    write_csv(os.path.join(out_dir, "reference_sensitivity.csv"),
              reference_sensitivity(results))
    write_csv(os.path.join(out_dir, "epitope_mismatch_counts.csv"),
              epitope_counts(results))
    write_csv(os.path.join(out_dir, "engineered_catalogue.csv"),
              engineered_catalogue(results))


# --------------------------------------------- parity with the legacy scripts
def verify_against_legacy(results: dict) -> dict:
    """Cross-check against the saved outputs of the sequential Phase 2/4 scripts.

    Checks: (1) per-accession provenance verdicts vs provenance.csv; (2) nt
    distances per (circulating, reference) vs data/distances/*_E_to_references;
    (3) engineered-residue observations vs engineered_and_epitopes.csv;
    (4) epitope-differing counts vs the same file.
    """
    out = {}

    # 1. provenance
    legacy = {r["accession"]: r for r in
              csv.DictReader(open(LEGACY_PROVENANCE_CSV, encoding="utf-8", newline=""))}
    mine = accession_verdicts(results)
    bad, checked, inconsistent = [], 0, []
    for acc, e in mine.items():
        if len(e["verdicts"]) > 1:
            inconsistent.append(acc)
        L = legacy.get(acc)
        if not L:
            bad.append((acc, "missing in legacy"))
            continue
        checked += 1
        v = next(iter(e["verdicts"]))
        if (v != L["verdict"] or e["strain"] != L["strain"]
                or e["isolate"] != L["isolate"]
                or e["definition"] != L["definition"]
                or str(e["length_bp"]) != L["length_bp"]):
            bad.append((acc, f"{v} vs {L['verdict']}"))
    out["provenance"] = {"accessions_checked": checked,
                         "mismatches": bad,
                         "occurrence_inconsistent": inconsistent,
                         "legacy_accessions_not_audited": sorted(
                             set(legacy) - set(mine))}

    # 2. distances
    mine_d = {}
    for r in _by_kind(results, "cmp"):
        if r["status"] == "OK" and "#r" not in r["seq_id"]:
            mine_d[(r["seq_id"], r["reference"])] = round(
                r["nt_mismatch"] / r["nt_columns"], 6)
    tot = match = 0
    per_sero = {}
    unmatched = []
    unequal_seqs = set()
    for s in SEROTYPES:
        p = os.path.join(LEGACY_DIST_DIR, f"DENV{s[-1]}_E_to_references.csv")
        if not os.path.exists(p):
            continue
        n = m = 0
        for r in csv.DictReader(open(p, encoding="utf-8", newline="")):
            k = (r["circulating"], r["reference"])
            if k not in mine_d:
                continue
            n += 1
            if abs(mine_d[k] - float(r["distance"])) < 1.5e-6:
                m += 1
            else:
                unequal_seqs.add(r["circulating"])
                if len(unmatched) < 5:
                    unmatched.append((k, mine_d[k], float(r["distance"])))
        per_sero[s] = {"compared": n, "equal": m}
        tot += n
        match += m
    out["distances"] = {"compared": tot, "equal": match, "per_serotype":
                        per_sero, "examples_unequal": unmatched,
                        "sequences_with_unequal_distance": sorted(unequal_seqs),
                        "mine_total": len(mine_d)}

    # 3 + 4. engineered residues and epitope counts
    p = os.path.join(LEGACY_DIST_DIR, "engineered_and_epitopes.csv")
    eng = {(r["reference"], int(r["position"])): r
           for r in engineered_catalogue(results)}
    cnt = {(r["serotype"], r["reference"], r["position"]): r
           for r in epitope_counts(results)}
    e_ok = e_n = p_ok = p_n = 0
    e_bad, p_bad = [], []
    for r in csv.DictReader(open(p, encoding="utf-8", newline="")):
        pos = int(r["position"].split("-")[1])
        if r["construct"] in ("D2/3", "D2/4"):
            mr = eng.get((r["reference"], pos))
            if mr is None:
                continue
            e_n += 1
            if mr["observed"] == r["observed_in_reference"]:
                e_ok += 1
            else:
                e_bad.append((r["reference"], pos))
        elif r["circulating_differing"]:
            mr = cnt.get((r["serotype"], r["reference"], pos))
            if mr is None:
                continue
            p_n += 1
            if mr["differing"] == int(r["circulating_differing"]):
                p_ok += 1
            else:
                p_bad.append((r["reference"], pos, mr["differing"],
                              r["circulating_differing"]))
    out["engineered"] = {"compared": e_n, "equal": e_ok, "mismatches": e_bad}
    out["epitopes"] = {"compared": p_n, "equal": p_ok, "mismatches": p_bad}
    return out
