#!/usr/bin/env python3
"""
phase8_construct_gap.py -- how far the best available stand-in still is from
the vaccine construct, using only what the construction literature states.

WHY THIS STAGE EXISTS
---------------------
Stage 2 classified each TAK-003 reference accession as "correct donor",
"attenuated derivative" or "wrong strain".  That wording invites a reading it
does not support: that a "correct donor" record IS the vaccine's sequence.  It
is not.  There are three distinct objects, and only the third is deposited:

  TIER 0  the construct actually in the vial -- the DENVax/TAK-003 master
          virus seed (MVS).  Never deposited in GenBank.  Not sequenced here.
  TIER 1  the documented donor STRAINS: DENV-1 16007, DENV-2 PDK-53,
          DENV-3 16562, DENV-4 1036.  Named in the construction literature,
          which gives no accession for any of them.
  TIER 2  the GenBank RECORDS authors use as stand-ins.  A record is linked to
          a Tier-1 strain only by the strain designation it writes in its own
          /strain, /isolate or definition line.

Crucially, Tier 0 is documented to DIFFER from Tier 1 inside prM/E.  Huang et
al. 2013, Table 3 ("Nucleotide and amino acid substitutions in MVS"), lists for
each manufacturing seed the substitutions carried relative to the designed
clone, and two of them fall in the structural genes a vaccine-match study
measures:

    DENVax-2 (clone F)   A592G   prM-K52E
    DENVax-3 (clone F)   A1603T  E-T223S

(DENVax-1 clone A and DENVax-4 clone F carry no prM/E amino-acid substitution
in that table: NS2A, NS2B, NS4A and silent changes only.)

So even a stand-in that matches its documented donor perfectly is known, from
the manufacturer's own characterisation paper, to differ from the vaccine at
prM-52 for the DENV-2 component and at E-223 for the DENV-3 component.  This
stage CHECKS that in the deposited sequences rather than asserting it: it
translates each candidate record's prM and E, reads the residue at the stated
position, and reports whether the record carries the donor residue (and so
differs from the construct) or the construct residue.

It also reports the three design-level engineered substitutions that phase 4
confirmed, so that the full documented Tier-0/Tier-1 gap is in one table.

NOT CLAIMED: that this is the complete gap.  The construct's prM/E may differ
from the donors at positions no publication states; nothing here can rule that
out, and the output says so per row.  This stage lowers an unknown gap to a
documented lower bound; it does not close it.

Inputs (committed, no network):
  data/extracted/DENV{n}_prME.fasta   prM-E nucleotide slices incl. references
  data/huang2013_report.md            provenance of the quoted Table 3 rows

Outputs:
  data/construct_gap.csv    one row per documented Tier-0 vs Tier-1 difference
  data/provenance_tiers.csv one row per TAK-003 reference accession, with the
                            tier of evidence each provenance claim rests on
  data/CONSTRUCT_GAP.md     prose summary

Usage:  python phase8_construct_gap.py
"""
from __future__ import annotations

import csv
import os
import sys

from Bio import SeqIO
from Bio.Seq import Seq

EX_DIR = os.path.join("data", "extracted")

# prM length per serotype, needed to split the prM-E slice.  The extraction in
# phase4 cuts prM-E as one block using the RefSeq anchor's own mature-peptide
# boundaries, so prM length is the anchor's prM length.
PRM_AA = {"DENV-1": 166, "DENV-2": 166, "DENV-3": 166, "DENV-4": 166}

# Documented Tier-0 (construct) vs Tier-1 (donor) differences inside prM/E.
# Every row is a verbatim quote from the construction literature; nothing is
# recalled.  "donor_aa" is what the donor is expected to carry, "construct_aa"
# what the manufacturing seed carries.
MVS_SUBS = [
    {"serotype": "DENV-2", "component": "DENVax-2 (clone F) MVS",
     "protein": "prM", "pos": 52, "donor_aa": "K", "construct_aa": "E",
     "nt_change": "A592G",
     "source": "Huang et al. 2013, Table 3",
     "quote": "DENVax-2 (F) <0.01% A592G prM-K52E A8803G NS5-I412V",
     "candidates": ["U87412", "KU725664", "U87411", "KU725663",
                    "NC_001474"]},
    {"serotype": "DENV-3", "component": "DENVax-3 (clone F) MVS",
     "protein": "E", "pos": 223, "donor_aa": "T", "construct_aa": "S",
     "nt_change": "A1603T",
     "source": "Huang et al. 2013, Table 3",
     "quote": "DENVax-3 (F) <0.07% A1603T E-T223S A7620G silent",
     "candidates": ["KU725665"]},
]

# Design-level engineering, confirmed in phase 4.  Carried here so one table
# holds the whole documented Tier-0/Tier-1 gap.  wt = residue in the donor,
# engineered = residue in the construct.
DESIGN_SUBS = [
    {"serotype": "DENV-3", "component": "D2/3 chimera design", "protein": "E",
     "pos": 345, "donor_aa": "H", "construct_aa": "L", "nt_change": "",
     "source": "project background; confirmed by phase4_distances.py",
     "quote": "engineered substitution absent from every wild-type donor "
              "record examined",
     "candidates": ["KU725665"]},
    {"serotype": "DENV-4", "component": "D2/4 chimera design", "protein": "E",
     "pos": 447, "donor_aa": "M", "construct_aa": "L", "nt_change": "",
     "source": "project background; confirmed by phase4_distances.py",
     "quote": "engineered substitution absent from every wild-type donor "
              "record examined",
     "candidates": ["U18429"]},
]

# Tier-2 records in use, with what the provenance claim about each actually
# rests on.  "link_evidence" is the ONLY thing that ties the record to a
# Tier-1 strain; in every case it is a free-text designation in the record.
TIERS = [
    {"accession": "AF180818", "serotype": "DENV-1",
     "record_strain": "16007 (PDK-13)", "documented_donor": "16007",
     "tier2_verdict": "passage-attenuated derivative of the donor",
     "link_evidence": "record's own /strain and /note name 16007 and a "
                      "PDK-13 passage series",
     "what_is_verified": "that the record is a dog-kidney passage derivative "
                         "of the named donor strain",
     "what_is_NOT_verified": "that the donor strain's own sequence is this "
                             "minus the passage changes; and the construct's "
                             "DENV-1 prM/E, which is not deposited"},
    {"accession": "AF180817", "serotype": "DENV-1",
     "record_strain": "16007", "documented_donor": "16007",
     "tier2_verdict": "strain designation matches the documented donor",
     "link_evidence": "record's own /strain names 16007 with no passage "
                      "series",
     "what_is_verified": "that the record claims the donor strain",
     "what_is_NOT_verified": "that it equals the construct's DENV-1 prM/E; "
                             "Huang 2013 Table 3 lists no prM/E substitution "
                             "for DENVax-1 clone A, so no documented gap "
                             "exists here, which is not the same as no gap"},
    {"accession": "U87412", "serotype": "DENV-2",
     "record_strain": "PDK-53", "documented_donor": "PDK-53",
     "tier2_verdict": "strain designation matches the documented donor",
     "link_evidence": "record's own /strain and /note name PDK-53 as the "
                      "attenuated derivative of 16681",
     "what_is_verified": "that the record claims the donor strain",
     "what_is_NOT_verified": "the clone level (VV45R is not stated in the "
                             "record); and prM-52, where Huang 2013 Table 3 "
                             "documents the construct carrying Glu and the "
                             "donor Lys"},
    {"accession": "KU725664", "serotype": "DENV-2",
     "record_strain": "PDK53", "documented_donor": "PDK-53",
     "tier2_verdict": "strain designation matches the documented donor",
     "link_evidence": "record's own /strain names PDK53",
     "what_is_NOT_verified": "as U87412; the two records are identical over E",
     "what_is_verified": "that the record claims the donor strain"},
    {"accession": "U87411", "serotype": "DENV-2",
     "record_strain": "16681", "documented_donor": "PDK-53",
     "tier2_verdict": "unattenuated parent of the documented donor",
     "link_evidence": "record's own /strain names 16681, which the cDNA-clone "
                      "paper identifies as the parent of PDK-53",
     "what_is_verified": "that the record is the parent strain, not the donor",
     "what_is_NOT_verified": "nothing further is needed: the record itself "
                             "rules out a donor match"},
    {"accession": "KU725665", "serotype": "DENV-3",
     "record_strain": "16562", "documented_donor": "16562",
     "tier2_verdict": "strain designation matches the documented donor",
     "link_evidence": "record's own /strain names 16562 with no passage "
                      "series",
     "what_is_verified": "that the record claims the donor strain",
     "what_is_NOT_verified": "E-223, where Huang 2013 Table 3 documents the "
                             "construct carrying Ser and the donor Thr; and "
                             "E-345, an engineered design substitution"},
    {"accession": "U18429", "serotype": "DENV-4",
     "record_strain": "isolate 1036", "documented_donor": "1036",
     "tier2_verdict": "strain designation matches the documented donor",
     "link_evidence": "record's own /isolate names 1036",
     "what_is_verified": "that the record claims the donor strain, over the "
                         "1,637 bp it covers (mature M through E only)",
     "what_is_NOT_verified": "E-447, an engineered design substitution; and "
                             "the construction paper names this strain 1034 "
                             "once and 1036 four times"},
]


def load_refs(serotype_digit):
    """Reference slices from the extracted FASTAs, by accession.

    Returns {"prME": {...}, "E": {...}}.  An E position is read from the
    E-only slice, so no prM length has to be assumed and partial records such
    as U18429 -- which covers mature M through E and therefore has no prM-E
    slice -- are still usable for E.
    """
    out = {"prME": {}, "E": {}}
    for region in ("prME", "E"):
        path = os.path.join(EX_DIR, f"DENV{serotype_digit}_{region}.fasta")
        if not os.path.exists(path):
            sys.exit(f"missing {path}; run phase4_extract.py first")
        for rec in SeqIO.parse(path, "fasta"):
            if "reference" in rec.description:
                out[region][rec.id] = str(rec.seq).upper()
    return out


def residue(slices, acc, protein, pos, prm_aa):
    """Residue at 1-based `pos` of `protein` for accession `acc`."""
    if protein == "E":
        nt = slices["E"].get(acc)
        idx = pos - 1
        src = "E slice"
        if nt is None:                      # fall back to the prM-E slice
            nt, idx, src = slices["prME"].get(acc), prm_aa + pos - 1,                 "prM-E slice"
    elif protein == "prM":
        nt = slices["prME"].get(acc)
        idx, src = pos - 1, "prM-E slice"
    else:
        return None, f"unsupported protein {protein}", ""
    if nt is None:
        return None, (f"no extractable {protein}-bearing slice for {acc}; "
                      f"the record is partial over this region"), ""
    aa = str(Seq(nt[:len(nt) // 3 * 3]).translate())
    if idx < 0 or idx >= len(aa):
        return None, (f"position {protein}-{pos} falls outside the "
                      f"{len(aa)} aa translated from this record"), src
    return aa[idx], "", src


def main():
    refs = {}
    for digit, serotype in enumerate(["DENV-1", "DENV-2", "DENV-3", "DENV-4"],
                                     start=1):
        refs[serotype] = load_refs(digit)
        print(f"[{serotype}] {len(refs[serotype]['prME'])} prM-E and "
              f"{len(refs[serotype]['E'])} E reference slices")

    rows = []
    for sub in MVS_SUBS + DESIGN_SUBS:
        kind = "manufacturing-seed substitution (MVS)" \
            if sub in MVS_SUBS else "chimera design substitution"
        for acc in sub["candidates"]:
            sl = refs[sub["serotype"]]
            if acc not in sl["prME"] and acc not in sl["E"]:
                rows.append({
                    "serotype": sub["serotype"], "gap_kind": kind,
                    "component": sub["component"],
                    "position": f"{sub['protein']}-{sub['pos']}",
                    "nt_change": sub["nt_change"],
                    "donor_residue_expected": sub["donor_aa"],
                    "construct_residue": sub["construct_aa"],
                    "accession": acc, "record_residue": "",
                    "record_matches": "record not extractable",
                    "read_from": "",
                    "interpretation": "this record could not be translated "
                                      "over the position, so the gap cannot "
                                      "be checked in it",
                    "source": sub["source"], "quote": sub["quote"],
                })
                continue
            aa, err, src = residue(sl, acc, sub["protein"], sub["pos"],
                                   PRM_AA[sub["serotype"]])
            if aa is None:
                match, interp = "position not covered", err
            elif aa == sub["construct_aa"]:
                match = "carries the CONSTRUCT residue"
                interp = ("this record already matches the construct at this "
                          "position, so the documented gap does not apply "
                          "to it")
            elif aa == sub["donor_aa"]:
                match = "carries the DONOR residue"
                interp = ("the record differs from the construct at this "
                          "position by the amount the construction "
                          "literature documents")
            else:
                match = "carries a third residue"
                interp = ("the record carries neither the documented donor "
                          "nor the documented construct residue")
            rows.append({
                "serotype": sub["serotype"], "gap_kind": kind,
                "component": sub["component"],
                "position": f"{sub['protein']}-{sub['pos']}",
                "nt_change": sub["nt_change"],
                "donor_residue_expected": sub["donor_aa"],
                "construct_residue": sub["construct_aa"],
                "accession": acc, "record_residue": aa or "",
                "record_matches": match, "read_from": src,
                "interpretation": interp,
                "source": sub["source"], "quote": sub["quote"],
            })

    out1 = os.path.join("data", "construct_gap.csv")
    with open(out1, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"  wrote {out1} ({len(rows)} rows)")

    out2 = os.path.join("data", "provenance_tiers.csv")
    cols = ["accession", "serotype", "record_strain", "documented_donor",
            "tier2_verdict", "link_evidence", "what_is_verified",
            "what_is_NOT_verified"]
    with open(out2, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for t in TIERS:
            w.writerow({c: t.get(c, "") for c in cols})
    print(f"  wrote {out2} ({len(TIERS)} rows)")

    # ---- prose summary
    L = ["# The construct is not any deposited record\n",
         "Three objects, one of which is deposited:\n",
         "- **Tier 0**, the TAK-003 / DENVax master virus seed: never "
         "deposited in GenBank.",
         "- **Tier 1**, the documented donor strains 16007, PDK-53, 16562 "
         "and 1036: named in the construction literature, which gives no "
         "accession for any of them.",
         "- **Tier 2**, the GenBank records authors substitute: linked to a "
         "Tier-1 strain only by the designation written in the record's own "
         "free-text fields.\n",
         "Tier 0 is documented to differ from Tier 1 inside prM/E, so a "
         "record that matches its donor perfectly still does not carry the "
         "vaccine's sequence. The table below checks each documented "
         "difference in the deposited sequences.\n",
         "| serotype | position | kind | donor | construct | record | "
         "residue | verdict |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        L.append(f"| {r['serotype']} | {r['position']} | "
                 f"{'MVS' if 'MVS' in r['gap_kind'] else 'design'} | "
                 f"{r['donor_residue_expected']} | {r['construct_residue']} | "
                 f"{r['accession']} | {r['record_residue']} | "
                 f"{r['record_matches']} |")
    L.append("\n## What this does and does not establish\n")
    L.append("Establishes a documented LOWER BOUND on the Tier-0/Tier-1 gap: "
             "at least one prM/E amino acid for the DENV-2 component "
             "(prM-52) and at least two for the DENV-3 component (E-223 from "
             "the manufacturing seed, E-345 from the chimera design).")
    L.append("")
    L.append("Does NOT establish the gap's size. The construct may differ "
             "from the donors at positions no publication states, and "
             "nothing here can exclude that. Only the manufacturer's own "
             "sequence, or a patent sequence listing, would close it.")
    L.append("")
    L.append("Consequence for the audit's wording: \"matches the documented "
             "donor\" is the strongest verdict the deposits support, and it "
             "is a statement about a strain designation, not about the "
             "vaccine. No distance reported in this work, or in any corpus "
             "paper, is a distance to TAK-003.")
    out3 = os.path.join("data", "CONSTRUCT_GAP.md")
    with open(out3, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    print(f"  wrote {out3}")


if __name__ == "__main__":
    main()
