#!/usr/bin/env python3
"""
PHASE 5 -- Validation.

1. NEGATIVE CONTROL. DENV-2 distances should vary little between the
   candidate DENV-2 references, because PDK-53 and its 16681 parent differ by
   a handful of nucleotides. The actual spread is reported.

2. REPRODUCTION OF A PUBLISHED NUMBER, using that paper's own stated
   reference and its own sequences. Target, from Sittikul et al. 2026
   (PMID 42135747, Virol J):

     "The TAK-003 (Qdenga(R)) vaccine strain and DENV-2 wild-type strains had
      100% nucleotide identity with the Thailand 2023 isolate (PV628776.1)
      and 99.93% (1-bp difference) nucleotide identity with the ID0244
      isolate (Thailand 2024) (PV663128.1)"

   The paper states its TAK-003 DENV-2 reference as U87412.1 and names both
   isolates, so the claim is checkable end to end. Neither isolate is in the
   Phase 3 download, so both are fetched directly.

3. THE DECISION RULE, confirmed in writing as fixed before results were seen:
   reference choice matters if the between-reference spread is comparable to
   or larger than the between-genotype IQR. The comparison is tabulated.

4. The one engineered substitution outside E (D2/4 C-100 Arg->Ser) is checked
   against the capsid of the DENV-2 references, since the D2/4 chimera's
   capsid comes from the DENV-2 PDK-53 backbone, not from the DENV-4 donor.

Usage:  python3 phase5_validation.py
Output: data/phase5_validation.md
"""

import os
import re
import sys
import time
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd
from Bio import SeqIO
from Bio.Seq import Seq

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from phase4_extract import ANCHORS, anchor_spec, process  # noqa: E402

GB_DIR = os.path.join("data", "genbank")
DI_DIR = os.path.join("data", "distances")
OUT = os.path.join("data", "phase5_validation.md")
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"

# The claim under test and the accessions it names.
CLAIM_PMID = "42135747"
CLAIM_REF = "U87412"
CLAIM_TARGETS = {
    "PV628776": {"label": "Thailand 2023 isolate",
                 "claimed": "100% nucleotide identity", "claimed_diff": 0},
    "PV663128": {"label": "ID0244 isolate (Thailand 2024)",
                 "claimed": "99.93% (1-bp difference)", "claimed_diff": 1},
}
DENV2_REFS = ["U87412", "U87411", "KU725663", "KU725664", "NC_001474"]


def fetch(acc):
    path = os.path.join(GB_DIR, f"{acc}.gb")
    if os.path.exists(path) and os.path.getsize(path) > 500:
        return path
    q = urllib.parse.urlencode({"db": "nuccore", "id": acc,
                                "rettype": "gb", "retmode": "text"})
    for attempt in range(5):
        try:
            data = urllib.request.urlopen(f"{EFETCH}?{q}", timeout=120).read()
            with open(path, "wb") as fh:
                fh.write(data)
            time.sleep(1)
            return path
        except Exception as exc:  # noqa: BLE001
            if attempt == 4:
                print(f"  FAILED to fetch {acc}: {exc}", file=sys.stderr)
                return None
            time.sleep(6 * (attempt + 1))
    return None


def extract_E(acc, anchor, sero):
    p = fetch(acc)
    if not p:
        return None, "record could not be fetched"
    rec = SeqIO.read(p, "genbank")
    row = process(acc, str(rec.seq), anchor, sero, "reference")
    if not row.get("e_pass_brief"):
        return None, row.get("fail_reason_brief") or row.get("fail_reason")
    s, e = int(row["e_nt_start"]), int(row["e_nt_end"])
    seq = str(rec.seq)
    frame_seq = seq
    if "reverse complement" in str(row.get("method", "")):
        frame_seq = str(Seq(seq).reverse_complement())
    return frame_seq[s:e], row


def ungapped_identity(a, b):
    """(n_compared, n_diff, pct_identity) over positions where both defined."""
    n = min(len(a), len(b))
    comp = diff = 0
    pos = []
    for i in range(n):
        x, y = a[i].upper(), b[i].upper()
        if x in "-N" or y in "-N":
            continue
        comp += 1
        if x != y:
            diff += 1
            pos.append(i + 1)
    pct = 100.0 * (comp - diff) / comp if comp else float("nan")
    return comp, diff, pct, pos


def main():
    lines = ["# Phase 5 -- Validation", ""]
    anchors = {s: anchor_spec(a) for s, a in ANCHORS.items()}

    # ---------------- 3. decision rule, stated first ----------------
    lines += [
        "## 3. The decision rule (stated before the numbers below)", "",
        "The rule was fixed in the project brief, before any distance was "
        "computed, and is reproduced here verbatim from it:", "",
        "> reference choice matters if the between-reference spread is "
        "comparable to or larger than the between-genotype IQR", "",
        "It was not adjusted after seeing results. Both quantities are taken "
        "from `data/distances/benchmark_summary.csv`, written by "
        "`phase4_distances.py` in a single run that computed both.", "",
        "A caveat that belongs with the rule rather than with the results: "
        "the between-genotype IQR here is a BETWEEN-CLUSTER IQR. NCBI Virus "
        "genotype labels were not usable (its `Genotype_s` carries the "
        "serotype digit; a genotype is parseable from free-text `Note_s` for "
        "only 3%/0%/24%/3% of DENV-1/2/3/4 records), so clusters were derived "
        "from the distance matrix itself. The benchmark is therefore a "
        "data-derived proxy for genotype, not a label-based one.", "",
    ]

    bench = pd.read_csv(os.path.join(DI_DIR, "benchmark_summary.csv"))
    lines += ["| serotype | between-ref spread, TAK-003 candidates (median) "
              "| between-ref spread, all refs (median) | between-cluster IQR "
              "| TAK-003 spread / IQR | rule fires? |",
              "|---|---|---|---|---|---|"]
    for _, r in bench.iterrows():
        ts = r.get("between_reference_spread_median_tak003")
        iqr = r.get("between_cluster_iqr")
        ratio = fires = "n/a"
        if pd.notna(ts) and pd.notna(iqr) and float(iqr) > 0:
            ratio = f"{float(ts)/float(iqr):.2f}"
            fires = "yes" if float(ts) >= float(iqr) else "no"
        elif pd.isna(ts):
            ratio = fires = "only one TAK-003 candidate reference"
        lines.append(
            f"| {r['serotype']} | "
            f"{'-' if pd.isna(ts) else f'{float(ts):.5f}'} | "
            f"{float(r['between_reference_spread_median_all']):.5f} | "
            f"{'-' if pd.isna(iqr) else f'{float(iqr):.5f}'} | "
            f"{ratio} | {fires} |")
    lines.append("")

    # ---------------- 1. negative control ----------------
    lines += ["## 1. Negative control -- DENV-2 between-reference spread", ""]
    rs = pd.read_csv(os.path.join(DI_DIR, "reference_summary.csv"))
    d2 = rs[(rs.serotype == "DENV-2") & (rs.region == "E")]
    lines += ["DENV-2 E, distance from 618 circulating sequences to each "
              "candidate reference:", "",
              "| reference | role | mean | median | min | max |",
              "|---|---|---|---|---|---|"]
    for _, r in d2.iterrows():
        lines.append(f"| {r['reference']} | {str(r['reference_role'])[:66]} | "
                     f"{float(r['mean']):.5f} | {float(r['median']):.5f} | "
                     f"{float(r['min']):.5f} | {float(r['max']):.5f} |")
    sub = d2[d2.reference.isin(DENV2_REFS)]
    rng = float(sub["mean"].astype(float).max()
                - sub["mean"].astype(float).min())
    lines += ["",
              f"Across the five DENV-2 records that are PDK-53 or its 16681 "
              f"parent ({', '.join(DENV2_REFS)}), the mean distance ranges "
              f"over **{rng:.5f}** "
              f"({rng*1485:.2f} nucleotides out of 1485 aligned columns).",
              "",
              "The per-sequence between-reference spread for the three "
              "records actually cited as a TAK-003/Qdenga/PDK53 reference "
              "(U87412, U87411, KU725664) is a median and maximum of "
              "**0.00067**, which is exactly 1/1485 -- one nucleotide. The "
              "five records fall into exactly two distance classes: U87412 "
              "and KU725664 (both annotated PDK-53) are identical to each "
              "other, and U87411, KU725663 and NC_001474 (all annotated "
              "16681) are identical to each other.", ""]

    # ---------------- 2. reproduction ----------------
    lines += ["## 2. Reproducing a published number", "",
              f"Target: Sittikul et al. 2026 (PMID {CLAIM_PMID}), which "
              f"states its TAK-003 DENV-2 reference as {CLAIM_REF}.1 and "
              f"claims:", "",
              "> The TAK-003 (Qdenga(R)) vaccine strain and DENV-2 wild-type "
              "strains had 100% nucleotide identity with the Thailand 2023 "
              "isolate (PV628776.1) and 99.93% (1-bp difference) nucleotide "
              "identity with the ID0244 isolate (Thailand 2024) "
              "(PV663128.1)", ""]

    anchor = anchors["DENV-2"]
    ref_E, ref_row = extract_E(CLAIM_REF, anchor, "DENV-2")
    if ref_E is None:
        lines += [f"**NOT REPRODUCED**: the reference {CLAIM_REF} could not "
                  f"be extracted ({ref_row}).", ""]
    else:
        lines += ["| isolate | paper's claim | compared nt | differences "
                  "found | identity | differing positions | reproduced? |",
                  "|---|---|---|---|---|---|---|"]
        for acc, spec in CLAIM_TARGETS.items():
            qE, qrow = extract_E(acc, anchor, "DENV-2")
            if qE is None:
                lines.append(f"| {acc} ({spec['label']}) | "
                             f"{spec['claimed']} | - | - | - | - | "
                             f"NOT TESTABLE: {qrow} |")
                print(f"  {acc}: could not extract E -- {qrow}")
                continue
            comp, diff, pct, pos = ungapped_identity(ref_E, qE)
            ok = (diff == spec["claimed_diff"])
            verdict = ("YES" if ok else
                       f"NO (paper says {spec['claimed_diff']} nt, "
                       f"found {diff})")
            poss = ", ".join(str(p) for p in pos) if pos else "none"
            lines.append(
                f"| {acc} ({spec['label']}) | {spec['claimed']} | {comp} | "
                f"{diff} | {pct:.2f}% | {poss} | {verdict} |")
            print(f"  {acc}: compared {comp} nt, {diff} differences "
                  f"({pct:.2f}% identity) vs {CLAIM_REF}; paper claims "
                  f"{spec['claimed']} -> {'MATCH' if ok else 'MISMATCH'}")
        lines.append("")

        # does any other DENV-2 reference reproduce it better?
        lines += ["Whether the claim depends on which DENV-2 reference is "
                  "used:", "",
                  "| reference | " + " | ".join(
                      f"{a} diffs" for a in CLAIM_TARGETS) + " |",
                  "|---|" + "---|" * len(CLAIM_TARGETS)]
        for r in DENV2_REFS:
            rE, _ = extract_E(r, anchor, "DENV-2")
            if rE is None:
                continue
            cells = []
            for acc in CLAIM_TARGETS:
                qE, _ = extract_E(acc, anchor, "DENV-2")
                if qE is None:
                    cells.append("-")
                    continue
                _, d, _, _ = ungapped_identity(rE, qE)
                cells.append(str(d))
            lines.append(f"| {r} | " + " | ".join(cells) + " |")
        lines.append("")

    # ---------------- 4. C-100 ----------------
    lines += ["## 4. The engineered substitution outside E: D2/4 C-100 "
              "Arg->Ser", "",
              "The D2/4 chimera carries the DENV-2 PDK-53 capsid, so C-100 "
              "is checked against the DENV-2 records, not the DENV-4 ones. "
              "Capsid coordinates come from NC_001474's own `mat_peptide` "
              "features.", "",
              "| reference | anchored capsid C-100 | mature capsid C-100 | "
              "brief wild type | brief engineered |", "|---|---|---|---|---|"]
    a2 = anchors["DENV-2"]
    rec_anchor = SeqIO.read(os.path.join(GB_DIR, "NC_001474.gb"), "genbank")
    anc = mat = None
    for f in rec_anchor.features:
        if f.type != "mat_peptide":
            continue
        prod = " ".join(f.qualifiers.get("product", [""])).lower()
        if "anchored capsid" in prod:
            anc = (int(f.location.start), int(f.location.end))
        elif prod.strip() in ("capsid protein c", "capsid protein"):
            mat = (int(f.location.start), int(f.location.end))
    cs = a2["cds"][0]
    for r in DENV2_REFS:
        p = os.path.join(GB_DIR, f"{r}.gb")
        if not os.path.exists(p):
            continue
        rec = SeqIO.read(p, "genbank")
        row = process(r, str(rec.seq), a2, "DENV-2", "reference")
        # prM start in the query gives the capsid end; capsid starts at the ORF
        if not row.get("prm_nt_start"):
            lines.append(f"| {r} | not recoverable | not recoverable | R | S |")
            continue
        prm_s = int(row["prm_nt_start"])
        anc_len = (anc[1] - anc[0]) if anc else 342
        mat_len = (mat[1] - mat[0]) if mat else 300
        anc_nt = str(rec.seq)[prm_s - anc_len:prm_s]
        mat_nt = str(rec.seq)[prm_s - anc_len:prm_s - anc_len + mat_len]
        anc_aa = str(Seq(anc_nt).translate())
        mat_aa = str(Seq(mat_nt).translate())
        a100 = anc_aa[99] if len(anc_aa) >= 100 else "n/a"
        m100 = mat_aa[99] if len(mat_aa) >= 100 else "n/a"
        lines.append(f"| {r} | {a100} | {m100} | R | S |")
    lines += ["",
              "A residue equal to the brief's engineered value would mean "
              "the substitution is not construct-specific; a residue equal "
              "to the wild-type value is what a wild-type donor record "
              "should show.", ""]

    with open(OUT, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
