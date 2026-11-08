#!/usr/bin/env python3
"""
PHASE 1b -- Full-text retrieval.

Fetches the PubMed Central full-text XML for every search hit that has a PMCID,
and records which ones actually came back with a body (the PMC open-access
subset) rather than metadata only. Papers whose full text is not in the PMC OA
subset are reported as NOT RETRIEVABLE rather than guessed at.

Local PDFs already in the repository are also indexed here, matched to their
PMID by DOI, so the corpus can draw on both sources.

Usage:  python3 phase1_fetch_fulltext.py
Output: data/fulltext/PMCxxxxx.xml   (one per retrievable paper)
        data/phase1_fulltext_index.csv
"""

import csv
import os
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import pandas as pd

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
HITS = os.path.join("data", "phase1_search_hits.csv")
FT_DIR = os.path.join("data", "fulltext")
OUT_CSV = os.path.join("data", "phase1_fulltext_index.csv")

# Local PDFs already in the repository, keyed by the DOI they correspond to.
# Verified by reading each PDF's first page (title/journal) in this session.
LOCAL_PDFS = {
    "10.1186/s12985-026-03194-2": "12985_2026_Article_3194.pdf",
    "10.3201/eid2806.212491": "21-2491.pdf",
    "10.3389/fmicb.2025.1607085": "fmicb-16-1607085.pdf",
    "10.1371/journal.pntd.0012697": "journal.pntd.0012697.pdf",
}


def get(url):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                return r.read()
        except Exception as exc:  # noqa: BLE001
            if attempt == 3:
                print(f"  FAILED: {exc}", file=sys.stderr)
                return None
            time.sleep(2 ** attempt)
    return None


def body_text_len(xml_bytes):
    """Return length of extracted <body> text, or 0 if there is no body."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return 0
    body = root.find(".//body")
    if body is None:
        return 0
    return len("".join(body.itertext()).strip())


def main():
    os.makedirs(FT_DIR, exist_ok=True)
    hits = pd.read_csv(HITS).drop_duplicates("pmid")
    rows = []

    for _, h in hits.iterrows():
        pmid = str(h["pmid"])
        pmcid = str(h["pmcid"])
        doi = str(h["doi"])
        local = LOCAL_PDFS.get(doi, "")
        xml_path, blen, status = "", 0, ""

        if pmcid and pmcid != "ABSENT":
            xml_path = os.path.join(FT_DIR, f"{pmcid}.xml")
            if not (os.path.exists(xml_path) and os.path.getsize(xml_path) > 500):
                q = urllib.parse.urlencode(
                    {"db": "pmc", "id": pmcid, "retmode": "xml"})
                data = get(f"{EUTILS}/efetch.fcgi?{q}")
                time.sleep(1)
                if data:
                    with open(xml_path, "wb") as fh:
                        fh.write(data)
            if os.path.exists(xml_path):
                with open(xml_path, "rb") as fh:
                    blen = body_text_len(fh.read())
            status = ("PMC FULL TEXT" if blen > 3000
                      else "PMC METADATA ONLY (not in OA subset)")
            if blen == 0:
                xml_path = ""
        else:
            status = "NO PMCID"

        if local:
            status += " + LOCAL PDF"

        rows.append({
            "pmid": pmid, "pmcid": pmcid, "doi": doi,
            "year": h["year"], "journal": h["journal"], "title": h["title"],
            "pmc_xml": xml_path, "pmc_body_chars": blen,
            "local_pdf": local, "fulltext_status": status,
        })
        print(f"  PMID {pmid:<9} {pmcid:<12} body={blen:>7}  {status}")

    with open(OUT_CSV, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    full = [r for r in rows if r["pmc_body_chars"] > 3000]
    print(f"\n{'='*70}")
    print(f"papers with retrievable full text (PMC OA): {len(full)}/{len(rows)}")
    print(f"papers with a local PDF in the repo       : "
          f"{sum(1 for r in rows if r['local_pdf'])}")
    print(f"index written to {OUT_CSV}")


if __name__ == "__main__":
    main()
