#!/usr/bin/env python3
"""
PHASE 1f (M2) -- the Scopus search that Phase 1 could not run, and the openly
reachable SUBSTITUTES for it.

THE SUBSTITUTES ARE NOT EQUIVALENT TO SCOPUS. Scopus indexes a different set
of records, with different field semantics and its own ranking. Europe PMC
(which re-indexes PubMed/MEDLINE plus PMC, preprints, agricola and others),
Crossref (DOI registry; no abstracts for most records, relevance-ranked free
text, no boolean) and Semantic Scholar (keyword relevance, no boolean) will
each miss papers Scopus would find and return papers it would not. A null
result here does not show the corpus is complete.

Step 1  Scopus: one request to the Elsevier Search API and one to the Scopus
        web UI, no credentials supplied (none exist). Status line, the
        service's own status header and body are printed verbatim.
Step 2  The nine queries QUERIES from phase1_pubmed_search.py are IMPORTED,
        not retyped, and sent verbatim to Europe PMC (boolean supported;
        2020-2026 publication-year filter appended, as in Phase 1), and as
        free text to Crossref and Semantic Scholar (filter 2020-2026).
Step 3  Anything not already among the Phase 1 hits (data/phase1_search_hits.csv,
        by PMID or DOI) is "new". New records are screened:

        PRE-DECLARED SCREEN (fixed before any result was seen)
          a) title+abstract mention dengue, AND
          b) a vaccine name (phase1_build_corpus.VACCINE_NAME, plus
             LAV-TDV / TV005 / Butantan / "vaccine strain"), AND
          c) a comparison cue (compar|differ|mismatch|identity|distance|
             match|diverg|substitution|conserv|similar) AND a sequence cue
             (sequence|genom|strain|isolate|envelope|amino acid|nucleotide|
             epitope|serotype).
          Records with no abstract are screened on title alone against (a)+(b).
          For screened-in records with a PMC id, the Europe PMC full text is
          read and every sentence satisfying (b)+(c) is listed.
        The inclusion rule itself is Phase 1's, unchanged: the paper must
        state that it compared sequences it studied against at least one named
        dengue vaccine. Whether a listed sentence meets it is a HUMAN reading
        of the printed sentence; this script only surfaces candidates.
        A paper whose abstract fails the screen and which has no open full text
        is NOT read, and could qualify unseen: a stated limitation.

No corpus file is modified or expanded.

Rate limits: <= 3 requests/s everywhere (sleep 0.4 s); Semantic Scholar is
retried on HTTP 429 with 5/10/20 s back-off and the failure is recorded.

Usage:  python3 phase1_substitute_search.py
Output: data/substitute_search_candidates.csv, stdout log
"""

import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import pandas as pd

import phase1_build_corpus as p1
from phase1_pubmed_search import QUERIES

HITS = os.path.join("data", "phase1_search_hits.csv")
OUT = os.path.join("data", "substitute_search_candidates.csv")
UA = "dengue-surrogate-audit/1.0 (academic literature check)"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
EPMC_CAP = 300            # records read per query (hitCount is reported)

VAC = (p1.VACCINE_NAME + r"|LAV-TDV|TV005|Butantan|vaccine strain")
CMP = r"compar|differ|mismatch|identity|distance|match|diverg|substitution|" \
      r"conserv|similar"
SEQ = r"sequence|genom|strain|isolate|envelope|amino acid|nucleotide|" \
      r"epitope|serotype"


def http(url, headers=None, retries=0, timeout=30):
    """-> (status, headers, body_text). Never raises on HTTP errors."""
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               **(headers or {})})
    for attempt in range(retries + 1):
        time.sleep(0.4)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, dict(r.headers), r.read().decode(
                    "utf-8", "replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 429 and attempt < retries:
                time.sleep(5 * 2 ** attempt)
                continue
            return e.code, dict(e.headers), body
        except Exception as e:                           # noqa: BLE001
            return 0, {}, f"{type(e).__name__}: {e}"
    return 0, {}, "unreachable"


def scopus():
    print("=" * 72 + "\nSTEP 1 -- Scopus (no credentials available)\n" + "=" * 72)
    q = 'TITLE-ABS-KEY(dengue AND (TAK-003 OR Qdenga OR DENVax) AND vaccine)'
    urls = [("Elsevier Search API",
             "https://api.elsevier.com/content/search/scopus?"
             + urllib.parse.urlencode({"query": q, "count": 1})),
            ("Scopus web UI",
             "https://www.scopus.com/results/results.uri?"
             + urllib.parse.urlencode({"src": "s", "s": q}))]
    for name, u in urls:
        st, hd, body = http(u)
        print(f"\n[{name}] GET {u}\n  HTTP {st}")
        for k in ("X-ELS-Status", "Server", "CF-RAY"):
            if k in hd:
                print(f"  {k}: {hd[k]}")
        txt = re.sub(r"\s+", " ", body)
        if "<title>" in txt.lower():
            m = re.search(r"<title>(.*?)</title>", txt, re.I)
            print(f"  page title: {m.group(1) if m else ''}")
            m = re.search(r"cf-error-details|Attention Required|"
                          r"Access denied|Just a moment", txt, re.I)
            print(f"  block marker: {m.group(0) if m else 'none matched'}")
        else:
            print(f"  body: {txt[:300]}")


def known_sets():
    h = pd.read_csv(HITS, dtype=str).drop_duplicates("pmid")
    return (set(h.pmid),
            {d.lower() for d in h.doi if isinstance(d, str) and d != "ABSENT"})


def screen(title, abstract):
    t = f"{title or ''} {abstract or ''}"
    if not re.search(r"dengue|DENV", t, re.I):
        return False, "no dengue"
    if not re.search(VAC, t, re.I):
        return False, "no vaccine name"
    if not abstract:
        return True, "no abstract; title-only (a)+(b)"
    if re.search(CMP, abstract, re.I) and re.search(SEQ, abstract, re.I):
        return True, "abstract passes (a)(b)(c)"
    return False, "abstract lacks comparison+sequence cue"


def epmc_search():
    out = {}
    for qid, term in QUERIES.items():
        q = f"({term}) AND PUB_YEAR:[2020 TO 2026]"
        cursor, got, hit = "*", 0, None
        while got < EPMC_CAP:
            url = (f"{EPMC}/search?" + urllib.parse.urlencode(
                {"query": q, "format": "json", "resultType": "core",
                 "pageSize": 100, "cursorMark": cursor}))
            st, _, body = http(url)
            if st != 200:
                print(f"  [EPMC {qid}] HTTP {st}: {body[:150]}")
                break
            j = json.loads(body)
            hit = j["hitCount"]
            for r in j["resultList"]["result"]:
                out.setdefault(r.get("pmid") or r.get("id"), {
                    "source": "EuropePMC", "queries": set(),
                    "pmid": r.get("pmid", ""), "pmcid": r.get("pmcid", ""),
                    "doi": (r.get("doi") or "").lower(),
                    "title": r.get("title", ""),
                    "abstract": re.sub(r"<[^>]+>", "",
                                       r.get("abstractText", "") or ""),
                    "year": r.get("pubYear", ""),
                    "journal": r.get("journalTitle", "")})["queries"].add(qid)
                got += 1
            nxt = j.get("nextCursorMark")
            if not nxt or nxt == cursor or not j["resultList"]["result"]:
                break
            cursor = nxt
        print(f"  [EPMC {qid}] hitCount={hit}, read={got}  {term}")
    return out


def crossref_search():
    out = {}
    for qid, term in QUERIES.items():
        url = ("https://api.crossref.org/works?" + urllib.parse.urlencode(
            {"query": term, "rows": 100,
             "filter": "from-pub-date:2020-01-01,until-pub-date:2026-12-31",
             "select": "DOI,title,abstract,issued,container-title"}))
        st, _, body = http(url)
        if st != 200:
            print(f"  [Crossref {qid}] HTTP {st}: {body[:150]}")
            continue
        m = json.loads(body)["message"]
        for it in m["items"]:
            doi = it["DOI"].lower()
            out.setdefault(doi, {
                "source": "Crossref", "queries": set(), "pmid": "",
                "pmcid": "", "doi": doi,
                "title": " ".join(it.get("title", [])),
                "abstract": re.sub(r"<[^>]+>", "", it.get("abstract", "")),
                "year": str((it.get("issued", {}).get("date-parts")
                             or [[""]])[0][0]),
                "journal": " ".join(it.get("container-title", []))
            })["queries"].add(qid)
        print(f"  [Crossref {qid}] total-results={m['total-results']}, "
              f"read={len(m['items'])}  (free text, relevance-ranked)")
    return out


def s2_search():
    out = {}
    for qid, term in QUERIES.items():
        url = ("https://api.semanticscholar.org/graph/v1/paper/search?"
               + urllib.parse.urlencode(
                   {"query": term, "year": "2020-2026", "limit": 100,
                    "fields": "title,abstract,externalIds,year,venue"}))
        st, _, body = http(url, retries=2)
        if st != 200:
            print(f"  [S2 {qid}] HTTP {st}: {body[:150]}")
            if st == 429:
                print("  [S2] rate-limited after back-off (no API key); "
                      "remaining S2 queries NOT run")
                break
            continue
        j = json.loads(body)
        for it in j.get("data", []):
            ext = it.get("externalIds") or {}
            doi = (ext.get("DOI") or "").lower()
            key = doi or ext.get("PubMed") or it["paperId"]
            out.setdefault(key, {
                "source": "SemanticScholar", "queries": set(),
                "pmid": ext.get("PubMed", ""), "pmcid": "", "doi": doi,
                "title": it.get("title", ""),
                "abstract": it.get("abstract") or "",
                "year": str(it.get("year") or ""),
                "journal": it.get("venue", "")})["queries"].add(qid)
        print(f"  [S2 {qid}] total={j.get('total')}, "
              f"read={len(j.get('data', []))}  (keyword relevance)")
    return out


def fulltext_sentences(pmcid):
    st, _, body = http(f"{EPMC}/{pmcid}/fullTextXML")
    if st != 200:
        return None
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    hits = []
    for p in root.iter("p"):
        txt = re.sub(r"\s+", " ", "".join(p.itertext()))
        for s in re.split(r"(?<=[a-z0-9\)\]])\.\s+(?=[A-Z])", txt):
            if (re.search(VAC, s, re.I) and re.search(CMP, s, re.I)
                    and re.search(SEQ, s, re.I)):
                hits.append(s[:500])
    return hits


def main():
    scopus()
    kp, kd = known_sets()
    print(f"\nPhase 1 known records: {len(kp)} PMIDs, {len(kd)} DOIs")
    print("\n" + "=" * 72 + "\nSTEP 2 -- substitute searches (NOT Scopus)\n"
          + "=" * 72)
    pools = {}
    for name, fn in (("Europe PMC", epmc_search), ("Crossref", crossref_search),
                     ("Semantic Scholar", s2_search)):
        print(f"\n[{name}]")
        pools[name] = fn()

    rows, seen = [], set()
    print("\n" + "=" * 72 + "\nSTEP 3 -- records not among the Phase 1 hits\n"
          + "=" * 72)
    for name, pool in pools.items():
        recs = list(pool.values())
        new = [r for r in recs if r["pmid"] not in kp and r["doi"] not in kd
               and not (r["pmid"] and r["pmid"] in kp)]
        scr = []
        for r in new:
            ok, why = screen(r["title"], r["abstract"])
            r["screen"], r["screen_reason"] = ok, why
            if ok:
                scr.append(r)
        print(f"  {name}: {len(recs)} distinct records read, {len(new)} not "
              f"in Phase 1, {len(scr)} pass the pre-declared screen")
        for r in new:
            key = r["doi"] or r["pmid"] or r["title"]
            if key in seen:
                continue
            seen.add(key)
            r["pmcid_ft"] = r["pmcid"]
            rows.append(r)

    # full text for screened-in records that have a PMC id
    for r in rows:
        r["fulltext_sentences"] = ""
        if r["screen"] and r["pmcid"]:
            print(f"  full text {r['pmcid']} ...", flush=True)
            s = fulltext_sentences(r["pmcid"])
            r["fulltext_sentences"] = " || ".join(s[:4]) if s else \
                ("" if s is None else "no sentence met (b)+(c)")

    for r in rows:
        r["queries"] = ",".join(sorted(r["queries"]))
    fields = ["source", "queries", "pmid", "pmcid", "doi", "year", "journal",
              "title", "screen", "screen_reason", "fulltext_sentences",
              "abstract"]
    with open(OUT, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    flagged = [r for r in rows if r["screen"]]
    print(f"\nunique new records: {len(rows)}; passing the screen: "
          f"{len(flagged)}  -> {OUT}")
    for r in flagged:
        print(f"\n- [{r['source']}] PMID {r['pmid'] or '-'} DOI "
              f"{r['doi'] or '-'} ({r['year']}) {r['title'][:130]}")
        print(f"    screen: {r['screen_reason']}; queries {r['queries']}")
        if r["fulltext_sentences"]:
            for s in r["fulltext_sentences"].split(" || ")[:3]:
                print(f"    FT: {s[:300]}")
    print("\nNOTE: this is a substitute for, not an equivalent of, Scopus.")


if __name__ == "__main__":
    sys.exit(main())
