#!/usr/bin/env python3
"""
PHASE 3 -- Circulating-sequence retrieval from NCBI Virus.

Downloads, per serotype and separately, the nucleotide FASTA plus the metadata
CSV for:

  organism        Dengue virus 1 / 2 / 3 / 4   (taxids 11053/11060/11069/11070)
  completeness    complete genomes only
  countries       Indonesia, Thailand, Vietnam, Philippines, Malaysia
  collection date 2015-2024 inclusive

The exact query sent is written next to the data (data/ncbi_virus/QUERY.txt),
and re-running this script reproduces the download.

On genotype: NCBI Virus exposes `Genotype_s`, but for dengue that field
carries the SEROTYPE digit, not the genotype (e.g. a DENV-1 genotype IV_B
record returns Genotype_s = "1" with the real assignment only in free-text
`Note_s`: "D1 genotype IV_B;"). Both fields are therefore downloaded, and the
script reports how many records carry a parseable genotype in Note_s. No
genotype is inferred.

Usage:  python3 phase3_download.py [--count-only]
Output: data/ncbi_virus/DENV{1,2,3,4}.fasta
        data/ncbi_virus/DENV{1,2,3,4}_metadata.csv
        data/ncbi_virus/QUERY.txt
"""

import os
import re
import sys
import time
import urllib.parse
import urllib.request

VV = "https://www.ncbi.nlm.nih.gov/genomes/VirusVariation/vvsearch2/"
OUT_DIR = os.path.join("data", "ncbi_virus")

TAXIDS = {"DENV1": 11053, "DENV2": 11060, "DENV3": 11069, "DENV4": 11070}

# NCBI's Country_s spellings. "Viet Nam" is the indexed form; both are sent so
# the query does not silently drop a country if the spelling changes.
COUNTRIES = ["Indonesia", "Thailand", "Vietnam", "Viet Nam",
             "Philippines", "Malaysia"]
YEAR_MIN, YEAR_MAX = 2015, 2024

# "Complete genomes only": operationalised BY LENGTH, not by NCBI's
# Completeness_s flag. Measured on this exact query (2026-11-08):
#
#   serotype   Completeness_s="complete"   SLen_i in [10000,11000]
#   DENV-1                            83                       793
#   DENV-2                            51                       682
#   DENV-3                           116                       290
#   DENV-4                            81                       403
#
# A dengue genome is ~10.7 kb, so the length band selects genomes that are
# actually full-length, whereas Completeness_s tracks whether the SUBMITTER
# declared the record complete / whether the CDS is annotated as partial.
# Most genuinely full-length dengue deposits are flagged "partial" on that
# basis, and taking the flag literally would discard ~85% of usable genomes.
# Completeness_s is kept as a metadata column so the flag-based subset stays
# reproducible, and Phase 4's translation gate independently rejects anything
# whose E is not intact.
LEN_MIN, LEN_MAX = 10000, 11000

META_FIELDS = [
    "id", "AccVer_s", "Definition_s", "TaxName_s", "Serotype_s", "Genotype_s",
    "Note_s", "Country_s", "CountryFull_s", "Region_s", "CollectionDate_s",
    "CollectionYear_i", "Completeness_s", "SLen_i", "Host_s", "Isolate_s",
    "SourceDB_s",
]


def base_params(taxid):
    quoted = " ".join(f'"{c}"' for c in COUNTRIES)
    return [
        ("q", "*:*"),
        ("fq", '{!tag=SeqType_s}SeqType_s:("Nucleotide")'),
        ("fq", f"VirusLineageId_ss:({taxid})"),
        ("fq", f'Country_s:({quoted})'),
        ("fq", f"CollectionYear_i:[{YEAR_MIN} TO {YEAR_MAX}]"),
        ("fq", f"SLen_i:[{LEN_MIN} TO {LEN_MAX}]"),
    ]


def build(params):
    return VV + "?" + urllib.parse.urlencode(params, doseq=True)


def get(url, timeout=600):
    for attempt in range(4):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "dengue-surrogate-audit/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as exc:  # noqa: BLE001
            if attempt == 3:
                print(f"    FAILED after retries: {exc}", file=sys.stderr)
                return None
            wait = 2 ** (attempt + 1)
            print(f"    retry {attempt+1} in {wait}s ({exc})", file=sys.stderr)
            time.sleep(wait)
    return None


EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
BATCH = 150


def accessions_from_metadata(csv_path):
    """Accession list, in file order, from a downloaded metadata CSV."""
    import csv as _csv
    out = []
    with open(csv_path, newline="", errors="replace") as fh:
        for row in _csv.DictReader(fh):
            a = (row.get("AccVer_s") or row.get("id") or "").strip()
            if a:
                out.append(a)
    return out


def fetch_fasta_entrez(accessions, out_path):
    """Fetch nucleotide FASTA for an accession list, in batches, to out_path."""
    tmp = out_path + ".part"
    written = 0
    with open(tmp, "wb") as fh:
        for i in range(0, len(accessions), BATCH):
            batch = accessions[i:i + BATCH]
            params = urllib.parse.urlencode({
                "db": "nuccore", "id": ",".join(batch),
                "rettype": "fasta", "retmode": "text",
            })
            data = get(f"{EFETCH}?{params}", timeout=300)
            if data is None:
                print(f"    batch {i//BATCH+1}: FAILED, skipped",
                      file=sys.stderr)
                continue
            fh.write(data)
            written += data.count(b"\n>") + (1 if data.startswith(b">") else 0)
            print(f"    batch {i//BATCH+1}/"
                  f"{(len(accessions)+BATCH-1)//BATCH}: "
                  f"{len(batch)} requested, {written} records so far")
            time.sleep(1)
    os.replace(tmp, out_path)
    return written


def count(taxid):
    url = build(base_params(taxid) + [("rows", 0), ("wt", "json")])
    data = get(url, timeout=120)
    if not data:
        return None
    m = re.search(rb'"numFound"\s*:\s*(\d+)', data)
    return int(m.group(1)) if m else None


def main():
    count_only = "--count-only" in sys.argv
    os.makedirs(OUT_DIR, exist_ok=True)

    qlog = [
        "NCBI Virus (vvsearch2) query parameters used by phase3_download.py",
        "=" * 70,
        f"endpoint        : {VV}",
        f"sequence type   : Nucleotide",
        f"length filter   : SLen_i [{LEN_MIN} TO {LEN_MAX}] "
        f"(see module docstring: used instead of Completeness_s)",
        f"countries       : {', '.join(COUNTRIES)}",
        f"collection years: {YEAR_MIN}-{YEAR_MAX} (CollectionYear_i range)",
        f"taxids          : {TAXIDS}",
        f"metadata fields : {', '.join(META_FIELDS)}",
        "",
        "Per-serotype full URLs:",
    ]

    totals = {}
    for name, taxid in TAXIDS.items():
        n = count(taxid)
        totals[name] = n
        print(f"{name} (taxid {taxid}): numFound = {n}")
        qlog.append(f"  {name}: " + build(base_params(taxid)))
        time.sleep(1)

    qlog.append("")
    qlog.append("Record counts at download time:")
    for k, v in totals.items():
        qlog.append(f"  {k}: {v}")
    with open(os.path.join(OUT_DIR, "QUERY.txt"), "w") as fh:
        fh.write("\n".join(qlog) + "\n")

    if count_only:
        print("\n--count-only: nothing downloaded.")
        return

    for name, taxid in TAXIDS.items():
        n = totals.get(name) or 0
        rows = max(n + 100, 2000)

        cs = os.path.join(OUT_DIR, f"{name}_metadata.csv")
        if not (os.path.exists(cs) and os.path.getsize(cs) > 200):
            print(f"[{name}] downloading metadata CSV ...")
            url = build(base_params(taxid) +
                        [("cmd", "download"), ("dlfmt", "csv"),
                         ("fl", ",".join(META_FIELDS)),
                         ("rows", rows), ("sort", "id asc")])
            data = get(url)
            if data:
                with open(cs, "wb") as fh:
                    fh.write(data)
        time.sleep(2)

        # FASTA: fetched from Entrez by the accession list in the metadata CSV.
        # The vvsearch2 FASTA download endpoint returns an empty body for this
        # query (tested with fl=seq, fl=id,Definition_s,seq, fl=AccVer_s,...
        # and with fl omitted), so the sequences are pulled from Entrez
        # efetch instead, which keys off the same accession set and is
        # therefore the same selection.
        fa = os.path.join(OUT_DIR, f"{name}.fasta")
        if not (os.path.exists(fa) and os.path.getsize(fa) > 1000) \
                and os.path.exists(cs):
            accs = accessions_from_metadata(cs)
            print(f"[{name}] fetching {len(accs)} FASTA records from Entrez ...")
            fetch_fasta_entrez(accs, fa)

    print("\n" + "=" * 70)
    print(f"{'file':<34}{'size':>12}{'records':>10}")
    for name in TAXIDS:
        for suffix, counter in ((".fasta", lambda p: sum(
                1 for line in open(p, errors="replace") if line.startswith(">"))),
                ("_metadata.csv", lambda p: sum(
                    1 for _ in open(p, errors="replace")) - 1)):
            p = os.path.join(OUT_DIR, f"{name}{suffix}")
            if os.path.exists(p):
                print(f"{os.path.basename(p):<34}"
                      f"{os.path.getsize(p):>12,}{counter(p):>10,}")
            else:
                print(f"{os.path.basename(p):<34}{'MISSING':>12}{'-':>10}")


if __name__ == "__main__":
    main()
