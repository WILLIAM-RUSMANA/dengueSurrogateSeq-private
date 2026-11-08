#!/usr/bin/env python3
"""
PHASE 0 -- Does the DENV-1 reference substitution have numerical consequences?

Compares the two DENV-1 GenBank records relevant to TAK-003:

  AF180817 = Dengue virus type 1 strain 16007            (the wild-type donor
                                                          Huang cites)
  AF180818 = Dengue virus type 1 strain 16007 (PDK-13)   (a passage derivative
                                                          of that donor)

Reports, separately for prM, for E, and for the rest of the genome:
  - nucleotide differences: count and positions
  - amino-acid differences: count, position, and change (e.g. E-123 Ala->Val)

No coordinate, sequence or strain identity is taken from memory. prM and E are
located from each record's OWN mat_peptide feature annotations; the script
states the basis it used and refuses to guess if annotation is absent.

Sanity check (hard gate): each extracted E must translate to 495 aa with no
internal stop codon. If not, the script stops and reports instead of proceeding.

Usage:  python3 compare_denv1_refs.py
Inputs: data/genbank/AF180817.gb, data/genbank/AF180818.gb
        (downloaded from NCBI Entrez on first run if absent)
Output: stdout report + data/phase0_denv1_differences.csv
"""

import csv
import os
import sys
import time
import urllib.request

from Bio import SeqIO
from Bio.Data.IUPACData import protein_letters_1to3

ACCESSIONS = ["AF180817", "AF180818"]
GB_DIR = os.path.join("data", "genbank")
OUT_CSV = os.path.join("data", "phase0_denv1_differences.csv")
EFETCH = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
          "?db=nuccore&id={acc}&rettype=gb&retmode=text")

# prM and E are identified by matching these substrings against each
# mat_peptide's own /product text (lowercased). Nothing is positional.
PRM_PRODUCT_KEYS = ("prm", "pr-m", "premembrane", "pre-membrane", "prm protein")
E_PRODUCT_KEYS = ("envelope",)


def three(aa):
    """One-letter amino acid -> three-letter, for readable change strings."""
    return protein_letters_1to3.get(aa.upper(), aa)


def ensure_records():
    """Download the GenBank flatfiles from NCBI if they are not already here."""
    os.makedirs(GB_DIR, exist_ok=True)
    for acc in ACCESSIONS:
        path = os.path.join(GB_DIR, f"{acc}.gb")
        if os.path.exists(path) and os.path.getsize(path) > 1000:
            continue
        print(f"[fetch] {acc} from NCBI Entrez ...", file=sys.stderr)
        with urllib.request.urlopen(EFETCH.format(acc=acc), timeout=60) as r:
            data = r.read()
        with open(path, "wb") as fh:
            fh.write(data)
        time.sleep(1)  # stay well under NCBI's rate limit


def qual(feat, key):
    """A feature qualifier verbatim, or the string ABSENT."""
    v = feat.qualifiers.get(key)
    return "; ".join(v) if v else "ABSENT"


def load(acc):
    path = os.path.join(GB_DIR, f"{acc}.gb")
    rec = SeqIO.read(path, "genbank")
    mats = [f for f in rec.features if f.type == "mat_peptide"]
    cds = [f for f in rec.features if f.type == "CDS"]
    return {
        "acc": acc,
        "rec": rec,
        "seq": str(rec.seq).upper(),
        "mats": mats,
        "cds": cds[0] if cds else None,
    }


def find_mat(mats, keys, label):
    """Find the mat_peptide whose /product matches one of `keys`."""
    hits = [f for f in mats
            if any(k in qual(f, "product").lower() for k in keys)]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        sys.exit(f"STOP: no mat_peptide /product matches {label}. "
                 f"Annotation insufficient; coordinates not guessed.")
    sys.exit(f"STOP: {len(hits)} mat_peptide features match {label} "
             f"({[qual(f,'product') for f in hits]}). Ambiguous; UNCERTAIN.")


def span(feat):
    return int(feat.location.start), int(feat.location.end)


def describe(r):
    rec = r["rec"]
    src = [f for f in rec.features if f.type == "source"]
    src = src[0] if src else None
    print(f"\n--- {r['acc']} ---")
    print(f"  length           : {len(rec.seq)} bp")
    print(f"  DEFINITION       : {rec.description}")
    print(f"  ORGANISM         : {rec.annotations.get('organism', 'ABSENT')}")
    if src:
        print(f"  /strain          : {qual(src, 'strain')}")
        print(f"  /isolate         : {qual(src, 'isolate')}")
        print(f"  /country         : {qual(src, 'country')}")
        print(f"  /collection_date : {qual(src, 'collection_date')}")
        print(f"  /note            : {qual(src, 'note')}")
    titles = [ref.title for ref in rec.annotations.get("references", [])
              if ref.title and ref.title != "Direct Submission"]
    print(f"  REFERENCE titles : {titles if titles else 'ABSENT'}")


def main():
    ensure_records()
    recs = {acc: load(acc) for acc in ACCESSIONS}
    a, b = recs[ACCESSIONS[0]], recs[ACCESSIONS[1]]

    print("=" * 72)
    print("PHASE 0 -- DENV-1 reference comparison: "
          f"{a['acc']} vs {b['acc']}")
    print("=" * 72)
    for r in (a, b):
        describe(r)

    # ---------------------------------------------------------------
    # Establish that a position-by-position comparison is legitimate.
    # ---------------------------------------------------------------
    print("\n" + "-" * 72)
    print("BASIS FOR POSITIONAL COMPARISON")
    print("-" * 72)
    same_len = len(a["seq"]) == len(b["seq"])
    print(f"  equal sequence length           : {same_len} "
          f"({len(a['seq'])} vs {len(b['seq'])})")

    mats_a = {qual(f, "product"): span(f) for f in a["mats"]}
    mats_b = {qual(f, "product"): span(f) for f in b["mats"]}
    same_mats = mats_a == mats_b
    print(f"  identical mat_peptide coordinates: {same_mats} "
          f"({len(mats_a)} vs {len(mats_b)} features)")

    cds_a = span(a["cds"]) if a["cds"] else None
    cds_b = span(b["cds"]) if b["cds"] else None
    same_cds = cds_a == cds_b
    print(f"  identical CDS span              : {same_cds} "
          f"({cds_a} vs {cds_b})")

    if not (same_len and same_mats and same_cds):
        sys.exit("\nSTOP: the two records are not positionally homologous "
                 "(length, mat_peptide coordinates or CDS span differ). "
                 "An alignment step would be required; reporting UNCERTAIN "
                 "rather than comparing by index.")
    print("\n  => Same length, same CDS span, and all 10 mat_peptide features")
    print("     at identical coordinates: no indels, so genome position i in")
    print("     one record is homologous to position i in the other. Direct")
    print("     index comparison is valid and no alignment is needed.")

    # ---------------------------------------------------------------
    # prM and E coordinates, from each record's own annotation.
    # ---------------------------------------------------------------
    prm_a, prm_b = (find_mat(r["mats"], PRM_PRODUCT_KEYS, "prM") for r in (a, b))
    e_a, e_b = (find_mat(r["mats"], E_PRODUCT_KEYS, "E") for r in (a, b))
    prm_s, prm_e = span(prm_a)
    e_s, e_e = span(e_a)
    cds_s, cds_e = cds_a

    print("\n" + "-" * 72)
    print("REGION COORDINATES (from the records' own mat_peptide features)")
    print("-" * 72)
    print(f"  prM : {prm_s}-{prm_e} 0-based half-open "
          f"= {prm_s+1}-{prm_e} 1-based, {prm_e-prm_s} nt  "
          f"(/product = {qual(prm_a, 'product')})")
    print(f"  E   : {e_s}-{e_e} 0-based half-open "
          f"= {e_s+1}-{e_e} 1-based, {e_e-e_s} nt  "
          f"(/product = {qual(e_a, 'product')})")
    print(f"  CDS : {cds_s}-{cds_e} 0-based half-open "
          f"= {cds_s+1}-{cds_e} 1-based, {cds_e-cds_s} nt")
    assert span(prm_a) == span(prm_b) and span(e_a) == span(e_b)

    # ---------------------------------------------------------------
    # HARD GATE: E must translate to 495 aa with no internal stop.
    # ---------------------------------------------------------------
    print("\n" + "-" * 72)
    print("SANITY CHECK -- E must translate to 495 aa, no internal stop")
    print("-" * 72)
    e_prot = {}
    gate_ok = True
    for r, feat in ((a, e_a), (b, e_b)):
        nt = feat.extract(r["rec"].seq)
        aa = str(nt.translate())
        body = aa[:-1] if aa.endswith("*") else aa
        internal_stop = "*" in body
        ok = (len(aa) == 495) and not internal_stop
        gate_ok &= ok
        e_prot[r["acc"]] = aa
        print(f"  {r['acc']}: nt={len(nt)}  aa={len(aa)}  "
              f"first10={aa[:10]}  internal_stop={internal_stop}  "
              f"-> {'PASS' if ok else 'FAIL'}")
    if not gate_ok:
        sys.exit("\nSTOP: E did not translate to 495 aa without internal "
                 "stops. Not proceeding, as instructed.")
    print("  => GATE PASSED for both records.")

    # ---------------------------------------------------------------
    # Nucleotide differences, partitioned prM / E / rest.
    # ---------------------------------------------------------------
    sa, sb = a["seq"], b["seq"]
    nt_rows = []
    for i, (x, y) in enumerate(zip(sa, sb)):
        if x == y:
            continue
        if prm_s <= i < prm_e:
            region, local = "prM", i - prm_s + 1
        elif e_s <= i < e_e:
            region, local = "E", i - e_s + 1
        else:
            region, local = "rest", None
            for f in a["mats"]:
                s, e = span(f)
                if s <= i < e:
                    region = f"rest:{qual(f, 'product')}"
                    local = i - s + 1
                    break
            else:
                region = ("rest:5'UTR" if i < cds_s else
                          "rest:3'UTR" if i >= cds_e else "rest:CDS-unannotated")
        nt_rows.append({
            "level": "nt",
            "region_group": ("prM" if region == "prM"
                             else "E" if region == "E" else "rest"),
            "region": region,
            "genome_pos_1based": i + 1,
            "local_pos": local if local is not None else "",
            f"{a['acc']}": x,
            f"{b['acc']}": y,
            "change": f"{x}->{y}",
        })

    # ---------------------------------------------------------------
    # Amino-acid differences over the polyprotein, mapped to regions.
    # ---------------------------------------------------------------
    pa = str(a["cds"].extract(a["rec"].seq).translate())
    pb = str(b["cds"].extract(b["rec"].seq).translate())
    if len(pa) != len(pb):
        sys.exit("STOP: translated polyproteins differ in length; UNCERTAIN.")

    # map each mat_peptide to its protein-coordinate offset within the CDS
    prot_regions = []
    for f in a["mats"]:
        s, e = span(f)
        if (s - cds_s) % 3 != 0:
            sys.exit(f"STOP: mat_peptide {qual(f,'product')} is not in frame "
                     f"with the CDS; UNCERTAIN.")
        prot_regions.append((qual(f, "product"),
                             (s - cds_s) // 3, (e - cds_s) // 3))

    prm_prod, e_prod = qual(prm_a, "product"), qual(e_a, "product")
    aa_rows = []
    for j, (x, y) in enumerate(zip(pa, pb)):
        if x == y:
            continue
        region, local = "rest:CDS-unannotated", None
        for prod, s, e in prot_regions:
            if s <= j < e:
                local = j - s + 1
                if prod == prm_prod:
                    region = "prM"
                elif prod == e_prod:
                    region = "E"
                else:
                    region = f"rest:{prod}"
                break
        group = "prM" if region == "prM" else "E" if region == "E" else "rest"
        label = ("prM" if group == "prM" else "E" if group == "E"
                 else region.split(":", 1)[1])
        aa_rows.append({
            "level": "aa",
            "region_group": group,
            "region": region,
            "genome_pos_1based": cds_s + j * 3 + 1,
            "local_pos": local if local is not None else "",
            f"{a['acc']}": x,
            f"{b['acc']}": y,
            "change": (f"{label}-{local} {three(x)}->{three(y)}"
                       if local is not None else f"{three(x)}->{three(y)}"),
        })

    # ---------------------------------------------------------------
    # Report.
    # ---------------------------------------------------------------
    def show(rows, group, level):
        sel = [r for r in rows if r["region_group"] == group and r["level"] == level]
        print(f"\n  {level.upper()} differences in {group}: {len(sel)}")
        if not sel:
            print("    (none)")
            return len(sel)
        for r in sel:
            if level == "nt":
                extra = (f"  [{r['region']}"
                         + (f" pos {r['local_pos']}]" if r["local_pos"] != "" else "]"))
                print(f"    genome {r['genome_pos_1based']:>6}  "
                      f"{r['change']}{extra}")
            else:
                print(f"    genome {r['genome_pos_1based']:>6}  {r['change']}")
        return len(sel)

    print("\n" + "=" * 72)
    print(f"RESULTS -- {a['acc']} (ref) vs {b['acc']} (query)")
    print("=" * 72)
    counts = {}
    for group in ("prM", "E", "rest"):
        print("\n" + "-" * 72)
        print(f"REGION: {group}")
        print("-" * 72)
        counts[(group, "nt")] = show(nt_rows, group, "nt")
        counts[(group, "aa")] = show(aa_rows, group, "aa")

    print("\n" + "=" * 72)
    print("SUMMARY -- the three difference counts")
    print("=" * 72)
    print(f"  {'region':<8} {'nt diffs':>10} {'aa diffs':>10}")
    for group in ("prM", "E", "rest"):
        print(f"  {group:<8} {counts[(group,'nt')]:>10} {counts[(group,'aa')]:>10}")
    print(f"  {'TOTAL':<8} "
          f"{sum(counts[(g,'nt')] for g in ('prM','E','rest')):>10} "
          f"{sum(counts[(g,'aa')] for g in ('prM','E','rest')):>10}")

    print(f"\n  prM+E nt differences : "
          f"{counts[('prM','nt')] + counts[('E','nt')]}")
    print(f"  prM+E aa differences : "
          f"{counts[('prM','aa')] + counts[('E','aa')]}")
    print("\n  Note on interpretation scope: prM+E is the portion of these")
    print("  records that corresponds to what the TAK-003 DENV-1 component")
    print("  actually carries. Differences in 'rest' lie in the DENV-2 PDK-53")
    print("  backbone region of the real construct and are therefore not part")
    print("  of the vaccine's DENV-1-derived sequence.")

    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    fields = ["level", "region_group", "region", "genome_pos_1based",
              "local_pos", a["acc"], b["acc"], "change"]
    with open(OUT_CSV, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in nt_rows + aa_rows:
            w.writerow(r)
    print(f"\n  per-difference table written to {OUT_CSV} "
          f"({len(nt_rows) + len(aa_rows)} rows)")


if __name__ == "__main__":
    main()
