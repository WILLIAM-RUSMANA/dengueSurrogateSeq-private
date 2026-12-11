#!/usr/bin/env python3
"""
phase9_corpus_coverage.py -- expand the literature search and put a number on
what the corpus is still missing.

WHY THIS STAGE EXISTS
---------------------
The Stage-2 corpus was PubMed-only (nine free-text queries, 39 unique PMIDs,
12 papers meeting the inclusion rule) and its limitation section could say
only that the corpus was "demonstrably incomplete".  Two things were wrong
with that.

First, the searches were not comparable.  The Stage-2 PubMed queries and the
Europe PMC / Crossref substitute searches share ZERO PMIDs out of 39 and 1,386
respectively.  Two searches aimed at the same inclusion rule that overlap in
no record are not sampling one frame, so neither one's yield says anything
about the other's coverage.  This stage therefore runs ONE harmonised query,
built from explicit concept blocks, against all three sources.

Second, "incomplete" was unquantified.  With a harmonised query, each source
becomes a capture occasion and the overlap pattern estimates how many
qualifying papers exist but were never retrieved.  Two estimators are
reported:

  Lincoln-Petersen   per source pair, with a Chapman small-sample correction.
                     Assumes equal catchability, which indexing practice
                     violates, so it is reported for comparison only.
  Chao's lower bound  N >= S_obs + f1^2 / (2 f2), where f1 and f2 are the
                     numbers of papers found by exactly one and exactly two
                     sources.  Under heterogeneous catchability this is a
                     LOWER bound on richness, which is the honest direction:
                     it says at least how many exist, never how few.

Third, and most important, coverage is only worth knowing if it changes a
conclusion.  Every provenance finding in this work rests on papers that supply
a TAK-003 reference ACCESSION; a paper that compares against TAK-003 without
naming an accession cannot contribute a provenance verdict either way.  So
this stage classifies every retrieved candidate into

  A  meets the inclusion rule AND names a TAK-003 reference accession
     -> could change the provenance results
  B  meets the inclusion rule, names no TAK-003 accession
     -> enlarges the denominator of the "none declares a stand-in" claim,
        cannot change a provenance verdict
  C  does not meet the inclusion rule

and reports the sensitivity of each headline claim to the estimated number of
unseen class-A papers.

NETWORK: this stage needs it and refuses to run without --allow-network.  All
three endpoints are public and unauthenticated.  Results are cached under
data/coverage/cache/ so a rerun is offline and reproducible.

Outputs (data/coverage/):
  harmonised_hits.csv     every record, with the sources that retrieved it
  source_overlap.csv      pairwise and multi-source overlap counts
  capture_recapture.csv   both estimators, with their assumptions stated
  class_counts.csv        A / B / C classification counts per source
  screened_candidates.csv the class-A and class-B candidates, for review
  REPORT.md               prose summary, including the sensitivity statement

Usage:  python phase9_corpus_coverage.py --allow-network
        python phase9_corpus_coverage.py            # offline, from cache
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

OUT_DIR = os.path.join("data", "coverage")
CACHE = os.path.join(OUT_DIR, "cache")
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
CROSSREF = "https://api.crossref.org/works"
UA = "dengue-surrogate-audit/1.0 (academic reproducibility study)"

YEAR_LO, YEAR_HI = 2020, 2026

# ---------------------------------------------------------------------------
# THE HARMONISED QUERY, as three concept blocks.  The same concepts go to
# every source; only the syntax differs.  Block 3 is what makes a paper a
# vaccine-MATCH study rather than a vaccine trial or a review.
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# THE HARMONISED QUERY, as three concept blocks.  The same concepts go to
# every source; only the syntax differs.  Block 3 is what makes a paper a
# vaccine-MATCH study rather than a vaccine trial or a review.
#
# Two mistakes made while tuning this are recorded because they changed the
# yield by two orders of magnitude and both are easy to repeat:
#   (i)  quoting a single word in PubMed forces [All Fields] exact matching
#        and SUPPRESSES MeSH expansion -- "dengue" returns far fewer records
#        than bare dengue (37,177 with expansion).  Single words are
#        therefore left unquoted.
#   (ii) an AND-ed block of quoted multi-word phrases only matches papers
#        using that exact wording.  The comparison block is a wide synonym
#        set, including single-word forms, rather than a few long phrases;
#        the narrow version returned 0 records.
# ---------------------------------------------------------------------------
BLOCK_ORGANISM = ["dengue"]
BLOCK_VACCINE = ["TAK-003", "Qdenga", "DENVax", "CYD-TDV", "Dengvaxia",
                 "TV003", "Butantan-DV", "vaccine strain", "vaccine strains",
                 "vaccine virus"]
BLOCK_COMPARISON = ["identity", "identities", "divergence", "mismatch",
                    "mismatches", "genetic distance", "amino acid substitution",
                    "amino acid substitutions", "amino acid difference",
                    "amino acid differences", "amino acid change",
                    "amino acid changes", "sequence comparison", "epitope",
                    "epitopes", "homology"]


def _or_block(terms, quote_multiword_only=True):
    parts = []
    for t in terms:
        if quote_multiword_only and " " not in t:
            parts.append(t)
        else:
            parts.append(f'"{t}"')
    return "(" + " OR ".join(parts) + ")"


def pubmed_query():
    return (f"{_or_block(BLOCK_ORGANISM)} AND {_or_block(BLOCK_VACCINE)} "
            f"AND {_or_block(BLOCK_COMPARISON)} AND "
            f'("{YEAR_LO}"[dp] : "{YEAR_HI}"[dp])')


def epmc_query():
    return (f"{_or_block(BLOCK_ORGANISM)} AND {_or_block(BLOCK_VACCINE)} "
            f"AND {_or_block(BLOCK_COMPARISON)} AND "
            f"(PUB_YEAR:[{YEAR_LO} TO {YEAR_HI}])")


def crossref_query():
    # Crossref has no Boolean operator on bibliographic search and returns a
    # relevance ranking over the whole index, so its "total-results" is NOT a
    # hit count and is not reported as one.  Only the top-ranked pages are
    # retrieved, which makes this the weakest of the three arms.
    return ("dengue vaccine strain sequence identity envelope amino acid "
            "substitution genetic distance epitope")


# ---------------------------------------------------------------------------

def fetch(url, allow_network, label):
    key = hashlib.sha256(url.encode()).hexdigest()[:24]
    path = os.path.join(CACHE, f"{label}_{key}.cache")
    if os.path.exists(path):
        with open(path, "rb") as fh:
            return fh.read()
    if not allow_network:
        sys.exit(f"no cached response for {label} and --allow-network not "
                 f"given.\n  missing cache file: {path}")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            os.makedirs(CACHE, exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)
            return data
        except Exception as exc:          # noqa: BLE001
            last = exc
            print(f"    [retry {attempt + 1}] {exc}", file=sys.stderr)
            time.sleep(2 ** attempt)
    sys.exit(f"{label} failed after 4 attempts: {last}")


def norm_doi(doi):
    if not doi:
        return ""
    d = doi.strip().lower()
    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", d)
    return d


def search_pubmed(allow_network, retmax=400):
    term = pubmed_query()
    print(f"[PubMed] {term[:110]}...")
    q = urllib.parse.urlencode({"db": "pubmed", "term": term,
                                "retmax": retmax, "retmode": "xml"})
    root = ET.fromstring(fetch(f"{EUTILS}/esearch.fcgi?{q}", allow_network,
                               "pubmed_esearch"))
    count = int(root.findtext("Count", "0"))
    ids = [e.text for e in root.findall(".//IdList/Id")]
    print(f"  Count={count}, retrieved {len(ids)}")
    recs = {}
    for i in range(0, len(ids), 100):
        batch = ids[i:i + 100]
        q = urllib.parse.urlencode({"db": "pubmed", "id": ",".join(batch),
                                    "retmode": "xml"})
        root = ET.fromstring(fetch(f"{EUTILS}/efetch.fcgi?{q}", allow_network,
                                   "pubmed_efetch"))
        for art in root.findall(".//PubmedArticle"):
            pmid = art.findtext(".//PMID", "")
            doi, pmcid = "", ""
            idl = art.find("PubmedData/ArticleIdList")
            for aid in (list(idl) if idl is not None else []):
                if aid.get("IdType") == "doi":
                    doi = aid.text or ""
                elif aid.get("IdType") == "pmc":
                    pmcid = aid.text or ""
            recs[pmid] = {
                "pmid": pmid, "pmcid": pmcid, "doi": norm_doi(doi),
                "year": (art.findtext(".//JournalIssue/PubDate/Year") or ""),
                "journal": (art.findtext(".//Journal/ISOAbbreviation") or ""),
                "title": (art.findtext(".//ArticleTitle") or ""),
                "abstract": " ".join(
                    (e.text or "") for e in
                    art.findall(".//Abstract/AbstractText")).strip(),
            }
        time.sleep(0.4)
    return count, recs


def search_epmc(allow_network, page_size=100, max_pages=8):
    term = epmc_query()
    print(f"[EuropePMC] {term[:110]}...")
    recs, cursor, total = {}, "*", None
    for _ in range(max_pages):
        q = urllib.parse.urlencode({
            "query": term, "format": "json", "pageSize": page_size,
            "cursorMark": cursor, "resultType": "core"})
        data = json.loads(fetch(f"{EPMC}?{q}", allow_network, "epmc"))
        if total is None:
            total = data.get("hitCount", 0)
            print(f"  hitCount={total}")
        results = data.get("resultList", {}).get("result", [])
        if not results:
            break
        for r in results:
            pmid = r.get("pmid", "") or ""
            doi = norm_doi(r.get("doi", ""))
            key = pmid or doi or r.get("id", "")
            recs[key] = {
                "pmid": pmid, "pmcid": r.get("pmcid", "") or "", "doi": doi,
                "year": str(r.get("pubYear", "") or ""),
                "journal": (r.get("journalTitle", "")
                            or r.get("journalInfo", {})
                            .get("journal", {}).get("title", "") or ""),
                "title": r.get("title", "") or "",
                "abstract": r.get("abstractText", "") or "",
            }
        nxt = data.get("nextCursorMark")
        if not nxt or nxt == cursor:
            break
        cursor = nxt
        time.sleep(0.4)
    return total or 0, recs


def search_crossref(allow_network, rows=100, max_pages=4):
    term = crossref_query()
    print(f"[Crossref] {term}")
    recs, total = {}, None
    for page in range(max_pages):
        q = urllib.parse.urlencode({
            "query.bibliographic": term, "rows": rows,
            "offset": page * rows,
            "filter": f"from-pub-date:{YEAR_LO}-01-01,"
                      f"until-pub-date:{YEAR_HI}-12-31,type:journal-article",
            "select": "DOI,title,container-title,issued,abstract"})
        data = json.loads(fetch(f"{CROSSREF}?{q}", allow_network, "crossref"))
        msg = data.get("message", {})
        if total is None:
            total = msg.get("total-results", 0)
            print(f"  index matches (relevance-ranked, NOT a hit count)="
                  f"{total}; retrieving top pages only")
        items = msg.get("items", [])
        if not items:
            break
        for it in items:
            doi = norm_doi(it.get("DOI", ""))
            if not doi:
                continue
            issued = it.get("issued", {}).get("date-parts", [[None]])
            year = str(issued[0][0]) if issued and issued[0] else ""
            recs[doi] = {
                "pmid": "", "pmcid": "", "doi": doi, "year": year,
                "journal": " ".join(it.get("container-title", []) or []),
                "title": " ".join(it.get("title", []) or []),
                "abstract": re.sub(r"<[^>]+>", " ",
                                   it.get("abstract", "") or "").strip(),
            }
        time.sleep(0.4)
    return total or 0, recs


# ------------------------------------------------------------------ screening

VACCINE_RE = re.compile(
    r"TAK-?003|Qdenga|DENVax|CYD-?TDV|Dengvaxia|TV003|Butantan-?DV|"
    r"vaccine strain", re.I)
COMPARISON_RE = re.compile(
    r"genetic distance|sequence identit|nucleotide identit|"
    r"amino acid identit|amino acid substitut|amino acid difference|"
    r"amino[- ]acid change|sequence divergen|vaccine match|mismatch|"
    r"epitope conserv|compared (?:with|to|against) .{0,40}vaccine|"
    r"vaccine .{0,30}(?:reference|strain) sequence", re.I)
ACCESSION_RE = re.compile(r"\b(?:[A-Z]{1,2}\d{5,6}|[A-Z]{2}\d{6}|"
                          r"NC_\d{6})(?:\.\d+)?\b")
TAK003_ACC = {"AF180818", "AF180817", "U87411", "U87412", "KU725663",
              "KU725664", "KU725665", "U18429", "NC_001474"}


def classify(rec):
    """Abstract-level class.  A, B or C with the reason recorded.

    This is a SCREEN, not the inclusion decision: the Stage-2 inclusion rule
    requires a statement in the full text, and a class-A call requires the
    accession to appear in the full text.  Abstracts rarely carry accessions,
    so class A at this stage means "the abstract already names one", which is
    a lower bound on the class-A count.
    """
    text = f"{rec.get('title', '')} {rec.get('abstract', '')}"
    if not re.search(r"dengue", text, re.I):
        return "C", "no dengue term in title or abstract"
    v = VACCINE_RE.search(text)
    if not v:
        return "C", "no vaccine term in title or abstract"
    c = COMPARISON_RE.search(text)
    if not c:
        return "C", f"vaccine term '{v.group(0)}' but no sequence-comparison "\
                    f"term"
    accs = set(a.split(".")[0] for a in ACCESSION_RE.findall(text))
    hit = accs & TAK003_ACC
    if hit:
        return "A", (f"names TAK-003 candidate accession(s) "
                     f"{', '.join(sorted(hit))} in the abstract")
    return "B", (f"vaccine term '{v.group(0)}' and comparison term "
                 f"'{c.group(0)}'; no TAK-003 accession in the abstract")


def fetch_pmc_fulltext(pmcids, allow_network, batch=60):
    """PMC open-access full text for a list of PMCIDs, batched.

    Returns {pmcid: text}.  Records outside the open-access subset come back
    without a body; they are reported as unretrievable rather than silently
    treated as negative, because "no accession found" in a text that was
    never fetched is not evidence.
    """
    out = {}
    ids = [p.replace("PMC", "") for p in pmcids if p]
    for i in range(0, len(ids), batch):
        chunk = ids[i:i + batch]
        q = urllib.parse.urlencode({"db": "pmc", "id": ",".join(chunk),
                                    "retmode": "xml"})
        try:
            raw = fetch(f"{EUTILS}/efetch.fcgi?{q}", allow_network,
                        "pmc_efetch")
        except SystemExit:
            raise
        except Exception as exc:                       # noqa: BLE001
            print(f"    PMC batch {i} failed: {exc}", file=sys.stderr)
            continue
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            print(f"    PMC batch {i} unparseable: {exc}", file=sys.stderr)
            continue
        for art in root.iter("article"):
            # PMC writes pub-id-type="pmcid" (with a "PMC" prefix in the
            # value), NOT "pmc".  Matching on "pmc" silently returns zero
            # full texts for every record, which reads exactly like "the
            # whole set is outside the open-access subset".
            pmcid = ""
            for aid in art.iter("article-id"):
                if aid.get("pub-id-type") in ("pmcid", "pmc"):
                    pmcid = "PMC" + (aid.text or "").replace("PMC", "")
                    break
            body = art.find("body")
            if pmcid:
                text = (" ".join(t for t in art.itertext())
                        if body is not None else "")
                out[pmcid] = re.sub(r"\s+", " ", text)
        print(f"    PMC {min(i + batch, len(ids))}/{len(ids)} fetched, "
              f"{len(out)} with text", flush=True)
        time.sleep(0.4)
    return out


def classify_fulltext(text):
    """Class from FULL text.  This is where a class-A call becomes possible.

    An accession is only counted when it appears within 300 characters of a
    vaccine term, so a TAK-003 accession cited for some unrelated purpose is
    not mistaken for a vaccine reference.
    """
    if not text:
        return None, "full text not retrievable (outside the PMC OA subset)"
    v = VACCINE_RE.search(text)
    if not v:
        return "C", "no vaccine term in the full text"
    c = COMPARISON_RE.search(text)
    if not c:
        return "C", ("vaccine term but no sequence-comparison term in the "
                     "full text")
    hits = set()
    for m in ACCESSION_RE.finditer(text):
        acc = m.group(0).split(".")[0]
        if acc not in TAK003_ACC:
            continue
        lo, hi = max(0, m.start() - 300), m.end() + 300
        if VACCINE_RE.search(text[lo:hi]):
            hits.add(acc)
    if hits:
        return "A", (f"full text names TAK-003 candidate accession(s) "
                     f"{', '.join(sorted(hits))} within 300 characters of a "
                     f"vaccine term")
    return "B", ("full text passes the vaccine-and-comparison screen but "
                 "names no TAK-003 candidate accession near a vaccine term")


# ------------------------------------------------------- capture-recapture

def chapman(n1, n2, m):
    """Lincoln-Petersen with the Chapman small-sample correction."""
    if m < 0:
        return None
    return ((n1 + 1) * (n2 + 1)) / (m + 1) - 1


def chao_lower(f1, f2, s_obs):
    """Chao's lower bound on richness for incidence data."""
    if f2 > 0:
        return s_obs + (f1 ** 2) / (2.0 * f2)
    return s_obs + (f1 * (f1 - 1)) / 2.0


# --------------------------------------------------------------------- main

def run(allow_network):
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(CACHE, exist_ok=True)

    totals, per_source = {}, {}
    totals["PubMed"], per_source["PubMed"] = search_pubmed(allow_network)
    totals["EuropePMC"], per_source["EuropePMC"] = search_epmc(allow_network)
    totals["Crossref"], per_source["Crossref"] = search_crossref(allow_network)
    CROSSREF_TOTAL_IS_HITCOUNT = False

    # ---- unify on a single record key: PMID when known, else normalised DOI
    doi_to_pmid = {}
    for recs in per_source.values():
        for r in recs.values():
            if r["pmid"] and r["doi"]:
                doi_to_pmid[r["doi"]] = r["pmid"]

    unified = {}
    for src, recs in per_source.items():
        for r in recs.values():
            key = r["pmid"] or doi_to_pmid.get(r["doi"], "") or r["doi"]
            if not key:
                continue
            cur = unified.setdefault(key, {**r, "sources": set()})
            cur["sources"].add(src)
            for f in ("pmid", "pmcid", "doi", "year", "journal", "title",
                      "abstract"):
                if not cur.get(f) and r.get(f):
                    cur[f] = r[f]

    print(f"\nunified: {len(unified)} distinct records")

    # ---- classify: abstract screen first, then full text where available
    for key, r in unified.items():
        r["class"], r["class_reason"] = classify(r)
        r["screen_level"] = "abstract"

    pmcids = sorted({r["pmcid"] for r in unified.values() if r["pmcid"]})
    print(f"\nfull-text screen: {len(pmcids)} records have a PMCID")
    texts = fetch_pmc_fulltext(pmcids, allow_network)
    n_up, n_unret = 0, 0
    for r in unified.values():
        if not r["pmcid"]:
            continue
        cls, reason = classify_fulltext(texts.get(r["pmcid"], ""))
        if cls is None:
            n_unret += 1
            r["class_reason"] += "; " + reason
            continue
        r["screen_level"] = "full text"
        if cls != r["class"]:
            n_up += 1
        r["class"], r["class_reason"] = cls, reason
    print(f"  {len(texts)} full texts retrieved; {n_unret} PMCIDs outside "
          f"the OA subset; {n_up} classifications changed")

    # ---- the Stage-2 corpus, for a like-for-like comparison
    stage2 = set()
    p = os.path.join("data", "phase1_search_hits.csv")
    if os.path.exists(p):
        with open(p, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("pmid"):
                    stage2.add(row["pmid"])

    rows = []
    for key, r in sorted(unified.items()):
        rows.append({
            "key": key, "pmid": r["pmid"], "pmcid": r["pmcid"],
            "doi": r["doi"], "year": r["year"], "journal": r["journal"],
            "title": r["title"],
            "sources": "+".join(sorted(r["sources"])),
            "n_sources": len(r["sources"]),
            "class": r["class"], "screen_level": r.get("screen_level", ""),
            "class_reason": r["class_reason"],
            "in_stage2_pubmed_corpus": "yes" if r["pmid"] in stage2 else "no",
        })
    write_csv(rows, "harmonised_hits.csv")

    # ---- overlap
    srcs = ["PubMed", "EuropePMC", "Crossref"]
    sets = {s: {k for k, r in unified.items() if s in r["sources"]}
            for s in srcs}
    ov = []
    for i, a in enumerate(srcs):
        for b in srcs[i + 1:]:
            m = len(sets[a] & sets[b])
            ov.append({
                "pair": f"{a} & {b}", "n_a": len(sets[a]), "n_b": len(sets[b]),
                "overlap": m,
                "jaccard": round(m / max(len(sets[a] | sets[b]), 1), 4),
                "chapman_estimate": ("" if m == 0 else
                                     round(chapman(len(sets[a]), len(sets[b]),
                                                   m), 1)),
                "note": ("zero overlap: the two retrievals cannot be treated "
                         "as samples of one frame, and no two-source "
                         "estimate is defined" if m == 0 else ""),
            })
    # all three
    tri = len(sets["PubMed"] & sets["EuropePMC"] & sets["Crossref"])
    ov.append({"pair": "all three", "n_a": "", "n_b": "", "overlap": tri,
               "jaccard": "", "chapman_estimate": "", "note": ""})
    write_csv(ov, "source_overlap.csv")

    # ---- capture-recapture, on class A+B (the qualifying frame)
    cr = []
    for label, pool in (("all retrieved records", set(unified)),
                        ("class A or B (screen-qualifying)",
                         {k for k, r in unified.items()
                          if r["class"] in ("A", "B")}),
                        ("class A (names a TAK-003 accession)",
                         {k for k, r in unified.items()
                          if r["class"] == "A"})):
        counts = [len(unified[k]["sources"]) for k in pool]
        f1 = sum(1 for c in counts if c == 1)
        f2 = sum(1 for c in counts if c == 2)
        f3 = sum(1 for c in counts if c == 3)
        s_obs = len(pool)
        est = chao_lower(f1, f2, s_obs) if s_obs else 0.0
        cr.append({
            "frame": label, "s_observed": s_obs,
            "f1_found_by_one_source": f1, "f2_found_by_two": f2,
            "f3_found_by_three": f3,
            "chao_lower_bound": round(est, 1),
            "estimated_unseen": round(est - s_obs, 1),
            "coverage_upper_estimate":
                (round(s_obs / est, 4) if est > 0 else ""),
            "assumption": "Chao's bound is valid under heterogeneous "
                          "catchability and is a LOWER bound on richness, so "
                          "coverage here is an UPPER estimate",
        })
    write_csv(cr, "capture_recapture.csv")

    # ---- class counts per source
    cc = []
    for s in srcs:
        for cl in ("A", "B", "C"):
            cc.append({"source": s, "class": cl,
                       "n": sum(1 for k in sets[s]
                                if unified[k]["class"] == cl)})
    for cl in ("A", "B", "C"):
        cc.append({"source": "any source (unified)", "class": cl,
                   "n": sum(1 for r in unified.values()
                            if r["class"] == cl)})
    write_csv(cc, "class_counts.csv")

    # ---- the candidates worth a human read
    cand = [r for r in rows if r["class"] in ("A", "B")]
    cand.sort(key=lambda r: (r["class"], -r["n_sources"], r["year"]))
    write_csv(cand, "screened_candidates.csv")

    write_report(totals, sets, rows, ov, cr, cc, cand, stage2, unified)
    print("\nphase9_corpus_coverage: done")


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


def write_report(totals, sets, rows, ov, cr, cc, cand, stage2, unified):
    L, A = [], None
    A = L.append
    A("# Corpus coverage under a harmonised search\n")
    A("## The query\n")
    A("Three concept blocks, the same for every source:\n")
    A(f"- organism: {', '.join(BLOCK_ORGANISM)}")
    A(f"- vaccine: {', '.join(BLOCK_VACCINE)}")
    A(f"- comparison: {', '.join(BLOCK_COMPARISON)}")
    A(f"\nDate range {YEAR_LO}-{YEAR_HI}. PubMed and Europe PMC take the "
      f"blocks as Boolean. Crossref has no Boolean operator on "
      f"bibliographic search, so it receives a weighted phrase bag; the "
      f"three retrievals are therefore not strictly equivalent and the "
      f"Crossref arm is the weakest. That is stated rather than smoothed "
      f"over, because it inflates the apparent non-overlap.\n")

    A("\n## Yield\n")
    A("| source | reported total | retrieved | class A | class B | class C |")
    A("|---|---|---|---|---|---|")
    for s in ("PubMed", "EuropePMC", "Crossref"):
        n = {cl: sum(1 for k in sets[s] if unified[k]["class"] == cl)
             for cl in "ABC"}
        tot = totals.get(s, "")
        if s == "Crossref":
            tot = f"{tot} (index matches, not a hit count)"
        A(f"| {s} | {tot} | {len(sets[s])} | {n['A']} | "
          f"{n['B']} | {n['C']} |")
    nu = {cl: sum(1 for r in unified.values() if r["class"] == cl)
          for cl in "ABC"}
    A(f"| **unified** | | **{len(unified)}** | **{nu['A']}** | "
      f"**{nu['B']}** | **{nu['C']}** |")
    A("\nClass A names a TAK-003 candidate accession in the abstract, "
      "class B passes the vaccine-and-comparison screen without one, "
      "class C fails the screen.\n")

    new_vs_stage2 = sum(1 for r in rows
                        if r["in_stage2_pubmed_corpus"] == "no"
                        and r["class"] in ("A", "B"))
    A(f"Of the screen-qualifying records, {new_vs_stage2} are absent from "
      f"the {len(stage2)}-PMID Stage-2 PubMed corpus.\n")

    A("\n## Source overlap\n")
    A("| pair | n(a) | n(b) | overlap | Jaccard | Chapman estimate | note |")
    A("|---|---|---|---|---|---|---|")
    for r in ov:
        A(f"| {r['pair']} | {r['n_a']} | {r['n_b']} | {r['overlap']} | "
          f"{r['jaccard']} | {r['chapman_estimate']} | {r['note']} |")

    A("\n## Capture-recapture\n")
    A("| frame | observed | f1 | f2 | f3 | Chao lower bound | est. unseen | "
      "coverage (upper est.) |")
    A("|---|---|---|---|---|---|---|---|")
    for r in cr:
        A(f"| {r['frame']} | {r['s_observed']} | "
          f"{r['f1_found_by_one_source']} | {r['f2_found_by_two']} | "
          f"{r['f3_found_by_three']} | {r['chao_lower_bound']} | "
          f"{r['estimated_unseen']} | {r['coverage_upper_estimate']} |")
    A("\nChao's estimator is a lower bound on richness under heterogeneous "
      "catchability, so the coverage figure is an upper estimate: the true "
      "coverage is at most this.\n")

    A("\n## What incomplete coverage can and cannot change\n")
    a_rows = [r for r in cand if r["class"] == "A"]
    cra = next((r for r in cr
                if r["frame"].startswith("class A (")), None)
    A("The findings split by what they depend on.\n")
    A("**Robust to the corpus gap.** Every provenance verdict is a property "
      "of a GenBank record, not of the literature: AF180818 is a PDK-13 "
      "passage derivative, U87411 is strain 16681, and the construction "
      "paper names no accession, whatever else was published. A new paper "
      "cannot change any of these. Nor can it change the distance, "
      "benchmark or construct-gap results, which use sequence data only.\n")
    A("**Sensitive to the corpus gap, in one direction.** The claim that NO "
      "paper declares its stand-in is a claim about all qualifying papers, "
      "so an unseen paper could falsify it. Only a class-A paper could: one "
      "that both qualifies and names a TAK-003 accession.")
    if cra:
        A(f"The harmonised search finds {cra['s_observed']} class-A papers "
          f"on a full-text screen, with a Chao lower bound of "
          f"{cra['chao_lower_bound']} and so about "
          f"{cra['estimated_unseen']} unseen. The claim should therefore be "
          f"read as holding over the papers examined, with that many "
          f"plausible untested cases, not as a universal statement.")
    A("\n**Weakly sensitive.** The counts of accession rows and use-types "
      "scale with the corpus and are descriptive, not inferential; a larger "
      "corpus would move them without changing their direction.\n")

    if a_rows:
        A("\n### Class-A candidates for full-text review\n")
        A("| pmid | year | sources | journal | title |")
        A("|---|---|---|---|---|")
        for r in a_rows[:40]:
            A(f"| {r['pmid']} | {r['year']} | {r['sources']} | "
              f"{r['journal'][:34]} | {r['title'][:78]} |")

    path = os.path.join(OUT_DIR, "REPORT.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    print(f"  wrote {path}")


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--allow-network", action="store_true",
                    help="permit the three public API calls; without it the "
                         "stage runs from data/coverage/cache/ only")
    args = ap.parse_args()
    run(args.allow_network)


if __name__ == "__main__":
    main()
