#!/usr/bin/env python3
"""
phase10_passage_biology.py -- what the DENV-1 reference substitutions are,
biologically, and what they are not.

WHY THIS STAGE EXISTS
---------------------
Stage 2 found that AF180818, the record two corpus papers use as the TAK-003
DENV-1 reference, differs from the uncited donor record AF180817 at five E
residues (130, 203, 204, 225, 477), and that at four of them AF180818 carries
a residue essentially absent from circulating virus.  It then offered
"cell-culture adaptation" as "the parsimonious reading", with deposit-level
sequencing differences as "a less likely alternative", and could not
distinguish the two.  An untested preference between two explanations is not a
result, and the immunological reading was left implicit.

This stage settles what can be settled and bounds what cannot, using three
tests that need no new assumptions.

  TEST 1  INDEPENDENT-DEPOSIT CONTROL.  AF180817 and AF180818 came from one
          submission, so a shared sequencing artefact cannot be excluded from
          those two records alone.  GenBank holds further, independent
          deposits of strain 16007 (MW945844, PZ454037).  If an independent
          16007 deposit carries AF180817's residue at the five positions, the
          AF180818 residues are specific to the PDK-13 derivative and not an
          artefact of the original submission.

  TEST 2  CONVERGENCE IN AN INDEPENDENT PASSAGE SERIES.  GenBank also holds a
          second, unrelated DENV-1 primary-dog-kidney series: clone 45AZ5
          (U88536) and its PDK-27 derivative (U88537), with their WestPac
          parent (U88535).  If dog-kidney passage of a different DENV-1 strain
          changes E at the same positions, that is convergent selection and
          not a property of one deposit.  If it changes E at different
          positions, passage adaptation is supported in general while
          position-level convergence is not, and the report says so.

  TEST 3  NATURAL CONSTRAINT.  Per-position amino-acid Shannon entropy and
          consensus across the 770 circulating DENV-1 E sequences, so that
          "essentially absent from circulating virus" becomes a number and is
          read against how variable each position is in nature.

STRUCTURAL CONTEXT IS DELIBERATELY COARSE.  Exact DI/DII/DIII boundaries are
reported inconsistently, so this stage does NOT assign domains.  It reports
only two things that are unambiguous in the structural literature: whether a
position falls inside the soluble ectodomain fragment sE (residues 1-400,
Modis et al.), which is what antibody-accessible surface structures resolve,
and whether it falls in the C-terminal stem-anchor region beyond it.  The
fusion peptide (residues 98-110) is flagged where relevant.

WHAT THIS STAGE REFUSES TO CONCLUDE.  No immunological significance is
inferred.  A substitution being in sE does not make it an epitope, an entropy
of zero does not make it functionally essential, and none of these tests
measures antibody binding or neutralisation.  The output states, per row,
which inference each number does and does not support.

NETWORK: needs it for the five extra GenBank records, cached afterwards.

Outputs:
  data/passage/extra_records.csv     the fetched records and their E lengths
  data/passage/independent_deposit.csv   Test 1
  data/passage/passage_convergence.csv   Test 2
  data/passage/position_constraint.csv   Test 3, plus charge and sE context
  data/passage/REPORT.md

Usage:  python phase10_passage_biology.py --allow-network
        python phase10_passage_biology.py           # offline, from cache
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter

import numpy as np
from Bio import SeqIO
from Bio.Seq import Seq

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phase4_extract as p4                                   # noqa: E402

OUT_DIR = os.path.join("data", "passage")
CACHE = os.path.join(OUT_DIR, "cache")
GB_DIR = os.path.join("data", "genbank")
AL_DIR = os.path.join("data", "aligned")
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
UA = "dengue-surrogate-audit/1.0 (academic reproducibility study)"

# The five E positions at which AF180818 and AF180817 differ (phase 0).
POSITIONS = [130, 203, 204, 225, 477]
DONOR, USED = "AF180817", "AF180818"

# Extra records, with the role each plays in the tests above.
EXTRA = {
    "MW945844": ("independent deposit of strain 16007", "test1"),
    "PZ454037": ("further 16007 deposit (isolate 16007-0-1)", "test1"),
    "U88535": ("DENV-1 clone WestPac, parent of 45AZ5", "test2"),
    "U88536": ("DENV-1 clone 45AZ5", "test2"),
    "U88537": ("DENV-1 clone 45AZ5-PDK27, dog-kidney passage 27", "test2"),
}

# sE, the crystallised soluble ectodomain fragment: residues 1-400 (Modis et
# al.).  Beyond it lies the stem plus the two-helix transmembrane anchor.  The
# fusion peptide is residues 98-110.  No DI/DII/DIII boundary is asserted.
SE_LAST = 400
FUSION_PEPTIDE = (98, 110)

# Side-chain classes, used only to describe a substitution, never to infer
# function.
CHARGE = {**{a: "+" for a in "KRH"}, **{a: "-" for a in "DE"}}
POLAR = set("STNQCYG")


def side_chain(aa):
    if aa in CHARGE:
        return f"charged {CHARGE[aa]}"
    if aa in POLAR:
        return "polar/small"
    return "hydrophobic"


def fetch_gb(acc, allow_network):
    """One GenBank record, cached under data/passage/cache/."""
    path = os.path.join(CACHE, f"{acc}.gb")
    if os.path.exists(path) and os.path.getsize(path) > 500:
        return path
    if not allow_network:
        sys.exit(f"{acc} not cached and --allow-network not given "
                 f"(expected {path})")
    q = urllib.parse.urlencode({"db": "nuccore", "id": acc,
                                "rettype": "gb", "retmode": "text"})
    url = f"{EUTILS}/efetch.fcgi?{q}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            if len(data) < 500:
                raise RuntimeError(f"short response ({len(data)} bytes)")
            os.makedirs(CACHE, exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)
            time.sleep(0.4)
            return path
        except Exception as exc:                              # noqa: BLE001
            last = exc
            print(f"    [retry {attempt + 1}] {acc}: {exc}", file=sys.stderr)
            time.sleep(2 ** attempt)
    sys.exit(f"could not fetch {acc}: {last}")


def extract_e_protein(acc, path, anchor):
    """Translated E for one record, via the same projection phase 4 uses."""
    rec = SeqIO.read(path, "genbank")
    frame, prot, n_aa = p4.longest_orf(rec.seq)
    if n_aa < 1000:
        return None, (f"longest ORF is {n_aa} aa; too short to project "
                      f"polyprotein boundaries")
    targets = {"e_start": anchor["e_aa"][0], "e_end": anchor["e_aa"][1]}
    proj, score = p4.project(prot, anchor, targets)
    s, e = proj.get("e_start"), proj.get("e_end")
    if s is None or e is None or e <= s:
        return None, "E boundaries did not project onto this record"
    aa = prot[s:e]
    return aa, (f"projected E {len(aa)} aa from a {n_aa} aa ORF "
                f"(alignment score {score:.0f})")


E_NT_LEN = 1485          # DENV-1 E: 495 aa, enforced by the phase-4 gate


def _translate(nt):
    """Translate an ungapped E slice, mapping any ambiguous codon to X."""
    nt = nt[:len(nt) // 3 * 3]
    aa = []
    for i in range(0, len(nt), 3):
        codon = nt[i:i + 3]
        try:
            aa.append(str(Seq(codon).translate()))
        except Exception:                                     # noqa: BLE001
            aa.append("X")
    return "".join(aa)


def _extracted_e():
    """The UNALIGNED E slices, which are gap-free and exactly 495 aa.

    The aligned FASTA is unusable here: it carries gap characters, so
    translating it raises, and stripping the gaps would shift every position
    after the first indel -- which would silently move the five positions
    under test.  The extracted slices passed the phase-4 gate (anchor length,
    Met start, no internal stop), so position i of every one of them is
    position i of E.
    """
    path = os.path.join("data", "extracted", "DENV1_E.fasta")
    circ, refs = {}, {}
    for rec in SeqIO.parse(path, "fasta"):
        nt = str(rec.seq).upper()
        tgt = refs if "reference" in rec.description else circ
        tgt[rec.id] = nt
    return circ, refs


def ref_e_from_extracted():
    """Translated E for AF180817 / AF180818 from the extracted slices."""
    _circ, refs = _extracted_e()
    out = {}
    for a in (DONOR, USED):
        if a in refs and len(refs[a]) == E_NT_LEN:
            out[a] = _translate(refs[a])
    return out


def circulating_e_proteins():
    """Translated E for the strict-filter circulating DENV-1 set."""
    keep = set()
    with open(os.path.join("data", "distances",
                           "DENV1_E_to_references.csv"),
              newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            keep.add(row["circulating"])
    circ, _refs = _extracted_e()
    prots, skipped = [], 0
    for name, nt in circ.items():
        if name not in keep:
            continue
        if len(nt) != E_NT_LEN:
            skipped += 1
            continue
        prots.append(_translate(nt))
    if skipped:
        print(f"    {skipped} circulating slices skipped: not {E_NT_LEN} nt")
    return prots


def run(allow_network):
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(CACHE, exist_ok=True)

    anchor = p4.anchor_spec("NC_001477")
    print(f"anchor NC_001477: E is {anchor['e_len_aa']} aa")

    refs = ref_e_from_extracted()
    for a in (DONOR, USED):
        if a not in refs:
            sys.exit(f"{a} not found in the extracted DENV-1 E slices")
    print(f"{DONOR}: {len(refs[DONOR])} aa, {USED}: {len(refs[USED])} aa")

    # ---- fetch and extract the extra records
    extra_prot, rows_extra = {}, []
    for acc, (role, test) in EXTRA.items():
        print(f"[{acc}] {role}")
        path = fetch_gb(acc, allow_network)
        rec = SeqIO.read(path, "genbank")
        aa, note = extract_e_protein(acc, path, anchor)
        if aa:
            extra_prot[acc] = aa
        rows_extra.append({
            "accession": acc, "role": role, "test": test,
            "definition": rec.description[:110],
            "strain_or_isolate": " | ".join(
                rec.features[0].qualifiers.get("strain", [])
                + rec.features[0].qualifiers.get("isolate", [])
                + rec.features[0].qualifiers.get("clone", []))[:70],
            "length_bp": len(rec.seq),
            "e_aa_extracted": len(aa) if aa else 0,
            "note": note,
        })
        print(f"    {note}")
    write_csv(rows_extra, "extra_records.csv")

    # ---- strain-identity gate for the Test-1 records
    #
    # A record whose /isolate reads "16007" is not thereby strain 16007.  That
    # is this paper's own thesis applied to its own controls, so it is tested
    # rather than trusted: a deposit qualifies as an independent deposit of
    # the donor strain only if its E differs from the donor record at no more
    # than IDENTITY_MAX_AA residues.  The threshold is set at 2 % of E (9 of
    # 495), well above the five-residue passage difference under study and far
    # below between-genotype divergence, and it is fixed here before the
    # numbers are read.
    IDENTITY_MAX_AA = int(0.02 * len(refs[DONOR]))
    ident = []
    for acc in [a for a, (_r, t) in EXTRA.items() if t == "test1"]:
        aa = extra_prot.get(acc)
        if aa is None:
            ident.append({"accession": acc, "e_aa_diff_vs_donor": "",
                          "threshold": IDENTITY_MAX_AA, "qualifies": "no",
                          "reason": "E not extractable"})
            continue
        n = min(len(aa), len(refs[DONOR]))
        m = sum(1 for i in range(n)
                if aa[i] != refs[DONOR][i] and "X" not in (aa[i],
                                                           refs[DONOR][i]))
        ok = m <= IDENTITY_MAX_AA
        ident.append({
            "accession": acc, "e_aa_diff_vs_donor": f"{m}/{n}",
            "threshold": IDENTITY_MAX_AA,
            "qualifies": "yes" if ok else "no",
            "reason": ("E is within the identity gate of the donor record, so "
                       "this is an independent deposit of the same virus"
                       if ok else
                       "E is too divergent to be the donor strain: the "
                       "matching /isolate designation is an identifier "
                       "collision, not provenance, so this record is excluded "
                       "from Test 1"),
        })
        print(f"    identity gate {acc}: {m}/{n} aa vs {DONOR} "
              f"(max {IDENTITY_MAX_AA}) -> "
              f"{'qualifies' if ok else 'EXCLUDED'}")
    write_csv(ident, "strain_identity_gate.csv")
    qualified = {r["accession"] for r in ident if r["qualifies"] == "yes"}

    # ---- TEST 1: independent deposits of strain 16007
    t1 = []
    for acc in sorted(qualified):
        aa = extra_prot.get(acc)
        for pos in POSITIONS:
            d = refs[DONOR][pos - 1]
            u = refs[USED][pos - 1]
            if aa is None or pos > len(aa):
                got, verdict = "", "not covered by this record"
            else:
                got = aa[pos - 1]
                if got == d and d != u:
                    verdict = ("agrees with the DONOR record, so the "
                               "AF180818 residue is specific to the PDK-13 "
                               "derivative")
                elif got == u and d != u:
                    verdict = ("agrees with the record IN USE, so a "
                               "submission-level sequencing difference "
                               "cannot be excluded at this position")
                else:
                    verdict = "a third residue; neither hypothesis supported"
            t1.append({
                "accession": acc, "position": f"E-{pos}",
                "donor_residue": d, "in_use_residue": u,
                "independent_deposit_residue": got, "verdict": verdict,
            })
    write_csv(t1, "independent_deposit.csv")

    # ---- TEST 2: independent dog-kidney passage series
    t2 = []
    pair = ("U88536", "U88537")      # 45AZ5 -> 45AZ5-PDK27
    if all(p in extra_prot for p in pair):
        a, b = extra_prot[pair[0]], extra_prot[pair[1]]
        n = min(len(a), len(b))
        diffs = [(i + 1, a[i], b[i]) for i in range(n) if a[i] != b[i]]
        five = set(POSITIONS)
        for pos, x, y in diffs:
            t2.append({
                "comparison": "U88536 (45AZ5) vs U88537 (45AZ5-PDK27)",
                "position": f"E-{pos}", "parent_residue": x,
                "passaged_residue": y,
                "also_differs_in_16007_pair":
                    "yes" if pos in five else "no",
                "in_sE_1_400": "yes" if pos <= SE_LAST else
                               "no (stem-anchor region)",
            })
        shared = sorted(five & {p for p, _x, _y in diffs})
        print(f"  independent PDK series: {len(diffs)} E differences; "
              f"shared with the 16007 pair: {shared or 'none'}")
        # magnitude context: the same comparison against the WestPac parent,
        # so the passage step can be told apart from the clone-selection step
        if "U88535" in extra_prot:
            w = extra_prot["U88535"]
            for lbl, s in (("U88536 (45AZ5) vs U88535 (WestPac parent)", a),
                           ("U88537 (45AZ5-PDK27) vs U88535 (WestPac)", b)):
                k = min(len(s), len(w))
                m = sum(1 for i in range(k)
                        if s[i] != w[i] and "X" not in (s[i], w[i]))
                t2.append({
                    "comparison": lbl, "position": f"{m} E differences",
                    "parent_residue": "", "passaged_residue": "",
                    "also_differs_in_16007_pair":
                        "context only: separates the 27 passages from the "
                        "clone-selection step that preceded them",
                    "in_sE_1_400": "",
                })
        t2.append({
            "comparison": "SUMMARY", "position": f"{len(diffs)} E differences",
            "parent_residue": "", "passaged_residue": "",
            "also_differs_in_16007_pair":
                (f"positions shared with the 16007 pair: "
                 f"{', '.join('E-' + str(p) for p in shared)}" if shared
                 else "no position is shared with the 16007 pair"),
            "in_sE_1_400": "",
        })
    else:
        t2.append({"comparison": "not performed", "position": "",
                   "parent_residue": "", "passaged_residue": "",
                   "also_differs_in_16007_pair":
                       "one or both of U88536 / U88537 could not be "
                       "extracted",
                   "in_sE_1_400": ""})
    write_csv(t2, "passage_convergence.csv")

    # ---- TEST 3: natural constraint at each position
    circ = circulating_e_proteins()
    print(f"  {len(circ)} circulating DENV-1 E translations")
    t3 = []
    for pos in POSITIONS:
        col = [p[pos - 1] for p in circ if pos <= len(p) and p[pos - 1] != "X"]
        cnt = Counter(col)
        total = sum(cnt.values())
        ent = -sum((c / total) * math.log2(c / total)
                   for c in cnt.values()) if total else float("nan")
        cons, cons_n = (cnt.most_common(1)[0] if cnt else ("", 0))
        d, u = refs[DONOR][pos - 1], refs[USED][pos - 1]
        in_se = pos <= SE_LAST
        fp = FUSION_PEPTIDE[0] <= pos <= FUSION_PEPTIDE[1]
        t3.append({
            "position": f"E-{pos}",
            "donor_residue": d, "in_use_residue": u,
            "substitution": f"{d}->{u}",
            "side_chain_change": f"{side_chain(d)} -> {side_chain(u)}",
            "charge_change": ("yes: "
                              f"{CHARGE.get(d, '0')} -> {CHARGE.get(u, '0')}"
                              if CHARGE.get(d, "0") != CHARGE.get(u, "0")
                              else "no"),
            "n_circulating_scored": total,
            "consensus_residue": cons, "consensus_n": cons_n,
            "consensus_fraction": round(cons_n / total, 4) if total else "",
            "n_with_donor_residue": cnt.get(d, 0),
            "n_with_in_use_residue": cnt.get(u, 0),
            "n_distinct_residues": len(cnt),
            "shannon_entropy_bits": round(ent, 4),
            "structural_context":
                ("inside sE (residues 1-400), the fragment resolved in "
                 "soluble-ectodomain structures" if in_se else
                 "beyond sE: stem / transmembrane-anchor region, not part of "
                 "the soluble ectodomain"),
            "in_fusion_peptide_98_110": "yes" if fp else "no",
            "supports": "that the record in use carries a residue rare or "
                        "absent in circulating virus at a position of the "
                        "stated natural variability",
            "does_NOT_support": "any claim about antibody binding, "
                                "neutralisation or epitope status: no "
                                "immunological measurement is made here",
        })
    write_csv(t3, "position_constraint.csv")

    write_report(rows_extra, t1, t2, t3, refs, ident)
    print("\nphase10_passage_biology: done")


def write_csv(rows, name):
    if not rows:
        print(f"  (no rows for {name})")
        return
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"  wrote {path} ({len(rows)} rows)")


def write_report(extra, t1, t2, t3, refs, ident):
    L = []
    A = L.append
    A("# The DENV-1 reference substitutions: what they are, and what they "
      "are not\n")

    A("## Records brought in for the tests\n")
    A("| accession | role | length | E aa | note |")
    A("|---|---|---|---|---|")
    for r in extra:
        A(f"| {r['accession']} | {r['role']} | {r['length_bp']} | "
          f"{r['e_aa_extracted']} | {r['note']} |")

    A("\n## Test 1 -- independent deposits of strain 16007\n")
    A("AF180817 and AF180818 share a submission, so those two records alone "
      "cannot separate passage change from a sequencing difference. An "
      "independent 16007 deposit can.\n")
    A("| record | position | donor | in use | independent deposit | verdict |")
    A("|---|---|---|---|---|---|")
    for r in t1:
        A(f"| {r['accession']} | {r['position']} | {r['donor_residue']} | "
          f"{r['in_use_residue']} | {r['independent_deposit_residue']} | "
          f"{r['verdict']} |")

    A("\n## Test 2 -- an independent dog-kidney passage series\n")
    A("Clone 45AZ5 and its PDK-27 derivative are a second, unrelated DENV-1 "
      "primary-dog-kidney series.\n")
    A("| comparison | position | parent | passaged | shared with 16007 pair | "
      "in sE |")
    A("|---|---|---|---|---|---|")
    for r in t2:
        A(f"| {r['comparison']} | {r['position']} | {r['parent_residue']} | "
          f"{r['passaged_residue']} | {r['also_differs_in_16007_pair']} | "
          f"{r['in_sE_1_400']} |")

    A("\n## Test 3 -- natural constraint, side chain and structural "
      "context\n")
    A("| position | substitution | side chain | charge | consensus (n) | "
      "with in-use residue | distinct aa | entropy (bits) | context |")
    A("|---|---|---|---|---|---|---|---|---|")
    for r in t3:
        A(f"| {r['position']} | {r['substitution']} | "
          f"{r['side_chain_change']} | {r['charge_change']} | "
          f"{r['consensus_residue']} ({r['consensus_n']}/"
          f"{r['n_circulating_scored']}) | {r['n_with_in_use_residue']} | "
          f"{r['n_distinct_residues']} | {r['shannon_entropy_bits']} | "
          f"{'sE' if 'inside sE' in r['structural_context'] else 'stem-anchor'}"
          f" |")

    A("\n## Reading\n")
    A("**What the measurement supports.** A study using AF180818 compares "
      "circulating virus against a record that carries, at four of five "
      "differing E positions, a residue that is rare or absent in the "
      "circulating set. Those four mismatches are counted against nearly "
      "every sequence examined and are a property of the reference, not of "
      "the viruses being studied. One of the five, E-477, lies beyond sE in "
      "the stem-anchor region and so is outside the surface that "
      "soluble-ectodomain structures resolve.\n")
    A("**What it does not support.** Nothing here measures antibody binding "
      "or neutralisation, so no immunological consequence follows. Low "
      "entropy at a position is evidence of conservation in the sampled "
      "set, not of functional necessity; sampling is regional and "
      "redundant, which depresses entropy on its own. Being inside sE does "
      "not make a residue an epitope, and the corpus-derived epitope "
      "overlay found no overlap with these five positions at all. No claim "
      "is made that any published vaccine-effectiveness conclusion is "
      "affected.\n")
    A("**What remains open.** Whether these substitutions arose during "
      "dog-kidney passage is addressed by tests 1 and 2 rather than "
      "asserted, and the table above is the answer; where a test is "
      "negative or not performed, the alternative explanation stays live.\n")

    path = os.path.join(OUT_DIR, "REPORT.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    print(f"  wrote {path}")


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--allow-network", action="store_true",
                    help="permit GenBank efetch for the five extra records")
    args = ap.parse_args()
    run(args.allow_network)


if __name__ == "__main__":
    main()
