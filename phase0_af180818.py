#!/usr/bin/env python3
"""
Phase 0, network-free portion.

Phase 0 as specified requires AF180817 AND AF180818. AF180817 is not present in
this repository and NCBI is unreachable from this container, so the two-record
comparison cannot be run. This script reports everything that CAN be derived
from AF180818 alone, from the record's own text and features:

  - verbatim metadata (DEFINITION, /strain, /note, length)
  - prM and E coordinates taken from the record's OWN mat_peptide features
  - the Phase 0 sanity check: does E translate to 495 aa with no internal stop

Input : surrogates.gb  (8-record GenBank flatfile already in the repo)
Output: stdout only; no network access, no hardcoded coordinates.
"""
import sys
from Bio import SeqIO

GB = "surrogates.gb"
TARGET = "AF180818"

def q(feat, key):
    """Return a feature qualifier verbatim, or the string ABSENT."""
    v = feat.qualifiers.get(key)
    return "; ".join(v) if v else "ABSENT"

def main():
    rec = None
    for r in SeqIO.parse(GB, "genbank"):
        if r.name == TARGET or r.id.split(".")[0] == TARGET:
            rec = r
            break
    if rec is None:
        sys.exit(f"{TARGET} not found in {GB}")

    print("=" * 68)
    print(f"PHASE 0 (partial) — {TARGET}")
    print("=" * 68)
    print(f"length            : {len(rec.seq)} bp")
    print(f"DEFINITION        : {rec.description}")
    print(f"ORGANISM          : {rec.annotations.get('organism','ABSENT')}")

    src = [f for f in rec.features if f.type == "source"]
    if src:
        print(f"/strain           : {q(src[0],'strain')}")
        print(f"/isolate          : {q(src[0],'isolate')}")
        print(f"/country          : {q(src[0],'country')}")
        print(f"/collection_date  : {q(src[0],'collection_date')}")
        print(f"/note (source)    : {q(src[0],'note')}")

    # any /note anywhere in the record, verbatim
    print("\n-- all /note qualifiers in record (verbatim) --")
    found_note = False
    for f in rec.features:
        if "note" in f.qualifiers:
            for n in f.qualifiers["note"]:
                print(f"  [{f.type}] {n}")
                found_note = True
    if not found_note:
        print("  ABSENT")

    print("\n-- REFERENCE titles --")
    refs = rec.annotations.get("references", [])
    if not refs:
        print("  ABSENT")
    for r in refs:
        print(f"  {r.title or 'ABSENT'}")

    # ---- coordinates from the record's OWN mat_peptide features ----
    print("\n-- mat_peptide features present in this record --")
    mats = [f for f in rec.features if f.type == "mat_peptide"]
    if not mats:
        print("  ABSENT — coordinates would have to be derived from the CDS")
    for f in mats:
        s, e = int(f.location.start), int(f.location.end)
        print(f"  {q(f,'product'):<28} {s}-{e} (0-based half-open), {e-s} nt")

    def grab(name_substrings):
        """Find a mat_peptide whose /product contains any of the substrings."""
        for f in mats:
            prod = q(f, "product").lower()
            if any(ss in prod for ss in name_substrings):
                return f
        return None

    prm = grab(["prm", "pr-m", "premembrane", "pre-membrane"])
    env = grab(["envelope"])
    # 'E' alone is ambiguous; only accept an exact 'E' product as a fallback
    if env is None:
        for f in mats:
            if q(f, "product").strip().upper() in ("E", "E PROTEIN"):
                env = f
                break

    print("\n-- extraction --")
    for label, feat in (("prM", prm), ("E", env)):
        if feat is None:
            print(f"  {label}: NOT ANNOTATED in this record — UNCERTAIN, not guessed")
            continue
        s, e = int(feat.location.start), int(feat.location.end)
        nt = feat.extract(rec.seq)
        aa = nt.translate()
        internal_stop = "*" in str(aa)[:-1] if str(aa).endswith("*") else "*" in str(aa)
        print(f"  {label}: coords {s}-{e} (0-based half-open) from its own mat_peptide")
        print(f"      product   = {q(feat,'product')}")
        print(f"      nt length = {len(nt)}")
        print(f"      aa length = {len(aa)}")
        print(f"      first 10 aa = {str(aa)[:10]}")
        print(f"      internal stop codon: {internal_stop}")
        if label == "E":
            ok = (len(aa) == 495) and not internal_stop
            print(f"\n  PHASE 0 SANITY CHECK (E == 495 aa, no internal stop): "
                  f"{'PASS' if ok else 'FAIL'}")

    print("\n-- what is still missing for Phase 0 --")
    print("  AF180817 is absent from this repository and NCBI is unreachable")
    print("  from this container, so the AF180817-vs-AF180818 nucleotide and")
    print("  amino-acid difference counts CANNOT be computed. Reported as")
    print("  BLOCKED, not estimated.")

if __name__ == "__main__":
    main()
