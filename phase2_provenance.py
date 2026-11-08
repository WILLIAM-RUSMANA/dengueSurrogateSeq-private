#!/usr/bin/env python3
"""
PHASE 2 -- Provenance verification of every VACCINE REFERENCE accession.

Fetches the GenBank record for each accession that Phase 1 classified as a
VACCINE REFERENCE, logs what the record itself states, and assigns a verdict
against the documented TAK-003 donors.

Documented TAK-003 donors (from the construction literature named in the
project brief: Huang 2000, 2003, 2013; Osorio 2011; Takeda patents):

  DENV-1  wild-type strain 16007        (Huang cites AF180817)
  DENV-2  PDK-53, clone-derived VV45R   (U87412 is plain PDK-53)
  DENV-3  wild-type strain 16562
  DENV-4  wild-type strain 1036

Verdicts:
  CORRECT DONOR          record names the documented donor strain, no
                         additional attenuating passage designation
  ATTENUATED DERIVATIVE  record names the donor lineage but as a passage /
                         attenuated derivative where the donor is wild type
  WRONG STRAIN           record names a different strain
  UNVERIFIABLE           record states no strain that can be matched either way

Accessions used as references for OTHER vaccines (CYD-TDV/Dengvaxia,
TV003/Butantan-DV) are logged with the same metadata but verdict
NOT ASSESSED, because the brief specifies donors for TAK-003 only; judging
them against TAK-003's donors would be a category error.

Nothing is inferred from memory: every field is read out of the fetched
record, and a missing qualifier is written as ABSENT.

Usage:  python3 phase2_provenance.py
Output: provenance.csv, data/genbank/<ACC>.gb
"""

import csv
import os
import re
import sys
import time
import urllib.request

import pandas as pd
from Bio import SeqIO

GB_DIR = os.path.join("data", "genbank")
CORPUS = "corpus.csv"
OUT = "provenance.csv"
EFETCH = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
          "?db=nuccore&id={acc}&rettype=gb&retmode=text")

# Which vaccine each reference accession was used for, taken from Phase 1's
# justification quotes (the nearest vaccine name to the accession).
VACCINE_OF = {
    "AF180818": "TAK-003", "U87412": "TAK-003", "U87411": "TAK-003",
    "KU725664": "TAK-003", "KU725665": "TAK-003", "U18429": "TAK-003",
    "KX239894": "CYD-TDV", "KX239895": "CYD-TDV", "KX239896": "CYD-TDV",
    "KX239897": "CYD-TDV", "AF349753": "CYD-TDV",
    "AY145123": "TV003/Butantan", "AY744149": "TV003/Butantan",
    "AY656170": "TV003/Butantan", "AF326827": "TV003/Butantan",
}

# Extra records fetched for comparison even though no paper used them as a
# vaccine reference: the true wild-type DENV-1 donor, and the second "16681"
# deposit, so the verdicts can be read against them.
ALSO_FETCH = {
    "AF180817": "not used as a vaccine reference by any corpus paper; "
                "fetched because Huang cites it as the DENV-1 donor",
    "KU725663": "not used as a vaccine reference by any corpus paper; "
                "fetched because it is the other KU7256xx DENV-2 deposit",
}

DONORS = {
    "DENV-1": {"strain": "16007", "kind": "wild type"},
    "DENV-2": {"strain": "PDK-53", "kind": "attenuated (VV45R clone)"},
    "DENV-3": {"strain": "16562", "kind": "wild type"},
    "DENV-4": {"strain": "1036", "kind": "wild type"},
}

# NAMED ATTENUATING passage series only. The bare word "passage" must not be
# used here: nearly every arbovirus deposit carries some propagation history
# (AF180817's /note is "mosquito-2/LLC-MK2-1 passaged virus", which is routine
# amplification of the wild-type isolate, not attenuation), whereas PDK-nn /
# PGMK-nn / FRhL name the serial-passage series that produced an attenuated
# derivative. AF180818 carries "16007 (PDK-13)" in /strain itself.
PASSAGE_RE = re.compile(r"PDK[-\s]?\d+|PGMK[-\s]?\d+|\bFRhL\b", re.I)

# Generic propagation history, recorded as a caveat but NOT treated as
# attenuation.
PROPAGATION_RE = re.compile(
    r"passag\w*|cell culture|LLC-MK2|C6/36|Vero|mosquito-\d+", re.I)


def get(url, timeout=90):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return r.read()
        except Exception as exc:  # noqa: BLE001
            if attempt == 3:
                print(f"  FAILED {exc}", file=sys.stderr)
                return None
            time.sleep(2 ** attempt)
    return None


def ensure(acc):
    os.makedirs(GB_DIR, exist_ok=True)
    path = os.path.join(GB_DIR, f"{acc}.gb")
    if os.path.exists(path) and os.path.getsize(path) > 500:
        return path
    print(f"[fetch] {acc}", file=sys.stderr)
    data = get(EFETCH.format(acc=acc))
    if not data:
        return None
    with open(path, "wb") as fh:
        fh.write(data)
    time.sleep(1)
    return path


def qual(feat, key):
    if feat is None:
        return "ABSENT"
    v = feat.qualifiers.get(key)
    return "; ".join(v) if v else "ABSENT"


def serotype_of(rec):
    """Serotype as the RECORD states it; never inferred from the accession."""
    blob = " ".join([
        rec.description, rec.annotations.get("organism", ""),
        " ".join(f.qualifiers.get("serotype", [""])[0]
                 for f in rec.features if f.type == "source"),
    ])
    m = re.search(r"(?:dengue\s*(?:virus)?\s*(?:type|serotype)?\s*|DENV[-\s]?)"
                  r"([1-4])\b", blob, re.I)
    if m:
        return f"DENV-{m.group(1)}"
    m = re.search(r"\btype\s*([1-4])\b", blob, re.I)
    return f"DENV-{m.group(1)}" if m else "NOT STATED"


def verdict_for(sero, strain, isolate, definition, note):
    """Assign a verdict from the record's own text, with the reason."""
    if sero not in DONORS:
        return ("UNVERIFIABLE",
                f"record does not state a serotype that maps to a documented "
                f"donor (serotype read as '{sero}')")

    want = DONORS[sero]["strain"]
    hay = " | ".join(x for x in (strain, isolate, definition, note)
                     if x and x != "ABSENT")
    if not hay:
        return ("UNVERIFIABLE",
                "no /strain, /isolate, DEFINITION or /note text to match")

    names_donor = re.search(rf"\b{re.escape(want)}\b", hay, re.I) is not None
    passage = PASSAGE_RE.search(hay)

    prop = PROPAGATION_RE.search(hay)
    prop_note = (f" [record also states propagation history: "
                 f"'{prop.group(0)}'; not treated as attenuation]"
                 if prop else "")

    if sero == "DENV-2":
        # Here the documented donor IS the attenuated PDK-53 (clone VV45R).
        if re.search(r"PDK[-\s]?53", hay, re.I):
            vv = re.search(r"VV45R", hay, re.I)
            return ("CORRECT DONOR",
                    f"names PDK-53 ('{hay[:150]}')"
                    + ("; VV45R clone stated" if vv else
                       "; VV45R clone NOT stated in the record, so the "
                       "clone-level identity remains unverifiable"))
        if re.search(r"\b16681\b", hay, re.I):
            return ("WRONG STRAIN",
                    f"names 16681, the unattenuated parent, not the PDK-53 "
                    f"vaccine derivative ('{hay[:150]}')")
        return ("UNVERIFIABLE",
                f"neither PDK-53 nor 16681 appears in the record text "
                f"('{hay[:150]}')")

    # DENV-1, -3, -4: the documented donor is the WILD TYPE isolate.
    if names_donor and passage:
        return ("ATTENUATED DERIVATIVE",
                f"names donor {want} but carries attenuating passage "
                f"designation '{passage.group(0)}' ('{hay[:150]}')")
    if names_donor:
        return ("CORRECT DONOR",
                f"names donor {want} with no attenuating passage "
                f"designation ('{hay[:150]}'){prop_note}")
    return ("WRONG STRAIN",
            f"does not name donor {want} anywhere in /strain, /isolate, "
            f"DEFINITION or /note ('{hay[:150]}')")


def main():
    corpus = pd.read_csv(CORPUS, dtype=str)
    vr = corpus[corpus.use_type == "VACCINE REFERENCE"]
    accs = sorted({re.sub(r"\.\d+$", "", a) for a in vr.accession})
    print(f"VACCINE REFERENCE accessions from Phase 1: {len(accs)}")
    print(f"  {', '.join(accs)}")

    rows = []
    for acc in accs + [a for a in ALSO_FETCH if a not in accs]:
        path = ensure(acc)
        if not path:
            rows.append({"accession": acc, "fetch": "FAILED",
                         "verdict": "UNVERIFIABLE",
                         "verdict_basis": "record could not be fetched"})
            continue
        rec = SeqIO.read(path, "genbank")
        src = next((f for f in rec.features if f.type == "source"), None)

        strain = qual(src, "strain")
        isolate = qual(src, "isolate")
        notes = [n for f in rec.features for n in f.qualifiers.get("note", [])]
        note = "; ".join(notes) if notes else "ABSENT"
        titles = [r.title for r in rec.annotations.get("references", [])
                  if r.title and r.title.strip() != "Direct Submission"]

        sero = serotype_of(rec)
        used_for = VACCINE_OF.get(acc, "NOT USED AS A VACCINE REFERENCE")

        if used_for == "TAK-003":
            v, basis = verdict_for(sero, strain, isolate,
                                   rec.description, note)
        elif acc in ALSO_FETCH:
            v, basis = verdict_for(sero, strain, isolate,
                                   rec.description, note)
            basis = f"{ALSO_FETCH[acc]}; verdict computed for comparison: {basis}"
        else:
            v = "NOT ASSESSED"
            basis = (f"used as a reference for {used_for}, not TAK-003; the "
                     f"brief documents donors for TAK-003 only")

        papers = sorted(set(vr[vr.accession.str.startswith(acc)].pmid)) \
            if acc in set(re.sub(r"\.\d+$", "", a) for a in vr.accession) else []

        rows.append({
            "accession": acc,
            "used_as_reference_for": used_for,
            "cited_by_pmids": ",".join(papers) if papers else "NONE",
            "serotype_per_record": sero,
            "definition": rec.description,
            "organism": rec.annotations.get("organism", "ABSENT"),
            "strain": strain,
            "isolate": isolate,
            "note": note,
            "length_bp": len(rec.seq),
            "molecule_type": rec.annotations.get("molecule_type", "ABSENT"),
            "reference_titles": " || ".join(titles) if titles else "ABSENT",
            "expected_donor": (DONORS.get(sero, {}).get("strain", "n/a")
                               if used_for == "TAK-003" or acc in ALSO_FETCH
                               else "n/a"),
            "verdict": v,
            "verdict_basis": basis,
        })

    with open(OUT, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    df = pd.DataFrame(rows)
    print(f"\n{OUT}: {len(df)} rows\n")
    print("=" * 78)
    print("TAK-003 REFERENCES  (the accessions whose correctness is at issue)")
    print("=" * 78)
    tak = df[df.used_as_reference_for == "TAK-003"].sort_values(
        "serotype_per_record")
    for _, r in tak.iterrows():
        print(f"\n  {r['accession']}  [{r['serotype_per_record']}]  "
              f"{r['length_bp']} bp   cited by PMIDs {r['cited_by_pmids']}")
        print(f"    DEFINITION : {r['definition'][:94]}")
        print(f"    /strain    : {r['strain']}")
        print(f"    /isolate   : {r['isolate']}")
        print(f"    /note      : {str(r['note'])[:94]}")
        print(f"    expected   : donor {r['expected_donor']}")
        print(f"    VERDICT    : {r['verdict']}")
        print(f"      basis    : {str(r['verdict_basis'])[:190]}")

    print("\n" + "=" * 78)
    print("FETCHED FOR COMPARISON (not used as a vaccine reference)")
    print("=" * 78)
    for _, r in df[df.accession.isin(ALSO_FETCH)].iterrows():
        print(f"  {r['accession']}  [{r['serotype_per_record']}]  "
              f"{r['length_bp']} bp  /strain={r['strain']}  "
              f"-> {r['verdict']}")

    print("\n" + "=" * 78)
    print("OTHER VACCINES' REFERENCES (metadata logged, verdict NOT ASSESSED)")
    print("=" * 78)
    for _, r in df[df.verdict == "NOT ASSESSED"].sort_values(
            ["used_as_reference_for", "serotype_per_record"]).iterrows():
        print(f"  {r['accession']:<10} {r['used_as_reference_for']:<16}"
              f"{r['serotype_per_record']:<9} {r['length_bp']:>6} bp  "
              f"/strain={str(r['strain'])[:34]}")

    print("\nverdict counts:")
    print(df.verdict.value_counts().to_string())


if __name__ == "__main__":
    main()
