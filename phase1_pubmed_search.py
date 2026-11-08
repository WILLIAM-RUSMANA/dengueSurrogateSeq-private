#!/usr/bin/env python3
"""
PHASE 1a -- Literature search.

Runs the three specified queries against PubMed via NCBI E-utilities,
restricted to 2020 onward, and records every hit with its PMID, PMCID (if the
full text is in PubMed Central), DOI, journal, year and title.

Scopus is NOT searched: this container has no Scopus access (subscription
database, host not reachable). That is reported as a gap, not worked around.

Usage:  python3 phase1_pubmed_search.py
Output: data/phase1_search_hits.csv   (one row per unique PMID per query)
        stdout summary
"""

import csv
import os
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
OUT_CSV = os.path.join("data", "phase1_search_hits.csv")

# Q1-Q3 are the three queries specified in the project brief, verbatim.
# S1-S6 are supplementary broadenings added because Q2 as written returned
# PubMed Count = 0 (the quoted phrase "vaccine strain" co-occurring with
# "genetic distance" and "circulating" matches no indexed record), and Q1+Q3
# together yielded only 11 unique PMIDs -- short of the 8-10 papers that
# actually compute a circulating-vs-vaccine distance. Every supplementary
# query is recorded here so the corpus is reproducible.
QUERIES = {
    "Q1": '(TAK-003 OR Qdenga OR DENVax) AND (envelope OR "amino acid") AND vaccine',
    "Q2": 'dengue "vaccine strain" genetic distance circulating',
    "Q3": 'dengue vaccine mismatch epitope substitution',
    "S1": 'dengue AND "vaccine strain*" AND (circulating OR circulation)',
    "S2": 'dengue virus AND vaccine AND (envelope OR "E protein") AND "amino acid" AND (genotype OR lineage)',
    "S3": 'dengue AND (TAK-003 OR Qdenga OR CYD-TDV OR Dengvaxia OR TV003) AND sequence AND comparison',
    "S4": 'dengue virus genetic diversity vaccine coverage envelope sequence',
    "S5": 'dengue AND "vaccine" AND ("genetic distance" OR "sequence identity" OR "nucleotide identity" OR divergence) AND envelope',
    "S6": 'dengue AND vaccine AND epitope AND (conservation OR conserved) AND circulating strains',
}
MINDATE = "2020"
MAXDATE = "2026"
RETMAX = 200


def get(url):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except Exception as exc:  # noqa: BLE001
            if attempt == 3:
                raise
            print(f"  [retry {attempt+1}] {exc}", file=sys.stderr)
            time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def esearch(term):
    q = urllib.parse.urlencode({
        "db": "pubmed", "term": term, "retmax": RETMAX,
        "datetype": "pdat", "mindate": MINDATE, "maxdate": MAXDATE,
        "retmode": "xml",
    })
    root = ET.fromstring(get(f"{EUTILS}/esearch.fcgi?{q}"))
    count = root.findtext("Count", "0")
    ids = [e.text for e in root.findall(".//IdList/Id")]
    return count, ids


def efetch_details(pmids):
    """Pull journal, year, title, DOI, PMCID for a batch of PMIDs."""
    if not pmids:
        return {}
    q = urllib.parse.urlencode({
        "db": "pubmed", "id": ",".join(pmids), "retmode": "xml",
    })
    root = ET.fromstring(get(f"{EUTILS}/efetch.fcgi?{q}"))
    out = {}
    for art in root.findall(".//PubmedArticle"):
        pmid = art.findtext(".//PMID", "")
        journal = art.findtext(".//Journal/ISOAbbreviation") or \
            art.findtext(".//Journal/Title") or "ABSENT"
        year = (art.findtext(".//JournalIssue/PubDate/Year")
                or art.findtext(".//JournalIssue/PubDate/MedlineDate")
                or "ABSENT")
        title = art.findtext(".//ArticleTitle") or "ABSENT"
        doi, pmcid = "ABSENT", "ABSENT"
        # Only the article's OWN PubmedData/ArticleIdList. A './/' search here
        # also matches ArticleIdLists inside the reference list, which assigns
        # other papers' PMC/DOI ids to this record.
        idlist = art.find("PubmedData/ArticleIdList")
        for aid in (list(idlist) if idlist is not None else []):
            t = aid.get("IdType")
            if t == "doi":
                doi = aid.text or "ABSENT"
            elif t == "pmc":
                pmcid = aid.text or "ABSENT"
        abstract = " ".join(
            (e.text or "") for e in art.findall(".//Abstract/AbstractText")
        ).strip() or "ABSENT"
        out[pmid] = {
            "pmid": pmid, "journal": journal, "year": year, "title": title,
            "doi": doi, "pmcid": pmcid, "abstract": abstract,
        }
    return out


def main():
    os.makedirs("data", exist_ok=True)
    rows, seen_detail = [], {}

    for qid, term in QUERIES.items():
        print(f"\n[{qid}] {term}")
        count, ids = esearch(term)
        print(f"  PubMed Count = {count}; retrieved {len(ids)} PMIDs "
              f"(retmax={RETMAX}, {MINDATE}-{MAXDATE})")
        time.sleep(1)
        for i in range(0, len(ids), 50):
            batch = ids[i:i + 50]
            seen_detail.update(efetch_details(batch))
            time.sleep(1)
        for pmid in ids:
            d = seen_detail.get(pmid)
            if not d:
                continue
            rows.append({"query": qid, **d})

    fields = ["query", "pmid", "pmcid", "doi", "year", "journal", "title",
              "abstract"]
    with open(OUT_CSV, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow(r)

    uniq = {r["pmid"] for r in rows}
    with_pmc = {r["pmid"] for r in rows if r["pmcid"] != "ABSENT"}
    print(f"\n{'='*70}")
    print(f"total hit rows        : {len(rows)}")
    print(f"unique PMIDs          : {len(uniq)}")
    print(f"unique with PMC fulltext: {len(with_pmc)}")
    print(f"written to {OUT_CSV}")
    print("\nNOTE: Scopus not searched -- no access from this container.")


if __name__ == "__main__":
    main()
