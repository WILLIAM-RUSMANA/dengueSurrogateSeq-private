#!/usr/bin/env python3
"""
PHASE 1c -- Accession extraction and paper screening.

For every retrieved full text, this script:
  1. walks the article's own <sec> structure so each hit can be attributed to
     the section it appears in (Methods, Results, figure caption, etc.);
  2. finds every string that matches a GenBank/RefSeq accession pattern;
  3. records the verbatim sentence containing it;
  4. greps the brief's required terms: 16007, PDK-13, PDK53/PDK-53, 16562,
     1036, VV45R, surrogate, substitut, unavailable, could not obtain;
  5. scores how strongly the paper looks like one that compares circulating
     strains against a dengue vaccine sequence, for corpus selection.

Use-type is NOT assigned here. This script only gathers the evidence; the
classification into VACCINE REFERENCE / MAPPING REFERENCE / PHYLOGENY TAXON /
UNCLEAR is made in phase1_build_corpus.py against the quoted sentence.

Usage:  python3 phase1_screen_accessions.py
Output: data/phase1_accession_hits.csv
        data/phase1_paper_screen.csv
"""

import csv
import os
import re
import xml.etree.ElementTree as ET

import pandas as pd

FT_INDEX = os.path.join("data", "phase1_fulltext_index.csv")
OUT_HITS = os.path.join("data", "phase1_accession_hits.csv")
OUT_SCREEN = os.path.join("data", "phase1_paper_screen.csv")

# GenBank / RefSeq nucleotide accession shapes. Deliberately strict, to keep
# gene names, p-values and figure labels out. Anything matched here is
# re-verified against NCBI in Phase 2 before being treated as real.
ACC_RE = re.compile(
    r"\b(?:NC_\d{6}|[A-Z]{2}\d{6}|[A-Z]\d{5})(?:\.\d+)?\b")

# Strings that look like accessions but are not; excluded with a reason.
ACC_BLOCKLIST = {
    "ED50", "IC50", "TCID50",
}

REQUIRED_GREP = {
    "16007": r"\b16007\b",
    "PDK-13": r"PDK[-\s]?13\b",
    "PDK-53": r"PDK[-\s]?53\b",
    "16562": r"\b16562\b",
    "1036": r"\b1036\b",
    "VV45R": r"VV45R",
    "16681": r"\b16681\b",
    "surrogate": r"surrogat",
    "substitut": r"substitut",
    "unavailable": r"unavailab",
    "could not obtain": r"(?:could not|unable to|failed to|were not able to)\s+(?:be\s+)?obtain",
    "not available": r"(?:not|un)availab\w*\s+(?:to us|for|from)",
    "not publicly available": r"not publicly availab",
    "proprietary": r"proprietar",
}

# Terms suggesting the paper computes a circulating-vs-vaccine comparison.
VACCINE_TERMS = [
    r"vaccine strain", r"vaccine strains", r"vaccine sequence",
    r"vaccine reference", r"TAK[-\s]?003", r"Qdenga", r"DENVax",
    r"CYD[-\s]?TDV", r"Dengvaxia", r"TV003", r"TAK003",
]
DISTANCE_TERMS = [
    r"amino acid (?:difference|substitution|change|identit|divergen)",
    r"genetic distance", r"sequence identit", r"nucleotide identit",
    r"p-distance", r"pairwise distance", r"percent identit",
    r"compared (?:with|to) (?:the )?vaccine", r"divergence",
    r"mismatch",
]


def sections_from_xml(path):
    """Yield (section_label, text) for an article body, preserving structure."""
    root = ET.parse(path).getroot()
    out = []

    front = root.find(".//front")
    if front is not None:
        ab = front.find(".//abstract")
        if ab is not None:
            out.append(("Abstract", "".join(ab.itertext())))

    body = root.find(".//body")
    if body is not None:
        def walk(el, trail):
            title = el.findtext("title")
            label = " > ".join(trail + ([title.strip()] if title else []))
            own = []
            for child in el:
                if child.tag == "sec":
                    continue
                if child.tag == "title":
                    continue
                own.append("".join(child.itertext()))
            if own:
                out.append((label or "Body", " ".join(own)))
            for child in el.findall("sec"):
                walk(child, trail + ([title.strip()] if title else []))

        top_secs = body.findall("sec")
        if top_secs:
            for s in top_secs:
                walk(s, [])
        else:
            out.append(("Body", "".join(body.itertext())))

        # captions and tables carry accession lists very often
        for tag, lab in (("fig", "Figure caption"), ("table-wrap", "Table")):
            for el in body.findall(f".//{tag}"):
                out.append((lab, "".join(el.itertext())))

    # data-availability / supplementary statements
    for el in root.findall(".//notes") + root.findall(".//sec[@sec-type]"):
        st = el.get("sec-type") or ""
        if "data-availability" in st or "availability" in st:
            out.append(("Data availability", "".join(el.itertext())))

    return out


def split_sentences(text):
    text = re.sub(r"\s+", " ", text).strip()
    # split on sentence end followed by a capital/digit; keeps accession lists whole
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])", text)
    return [p.strip() for p in parts if p.strip()]


def main():
    idx = pd.read_csv(FT_INDEX)
    hit_rows, screen_rows = [], []

    for _, r in idx.iterrows():
        path = str(r.get("pmc_xml") or "")
        pmid = str(r["pmid"])
        if not path or not os.path.exists(path):
            screen_rows.append({
                "pmid": pmid, "doi": r["doi"], "year": r["year"],
                "journal": r["journal"], "title": r["title"],
                "n_accessions": 0, "vaccine_term_hits": 0,
                "distance_term_hits": 0, "screen_score": 0,
                "grep_terms_found": "", "fulltext": "NOT RETRIEVED",
            })
            continue

        secs = sections_from_xml(path)
        whole = " ".join(t for _, t in secs)
        whole_norm = re.sub(r"\s+", " ", whole)

        seen = set()
        for label, text in secs:
            for sent in split_sentences(text):
                for m in ACC_RE.finditer(sent):
                    acc = m.group(0)
                    if acc in ACC_BLOCKLIST:
                        continue
                    key = (acc, label, sent[:80])
                    if key in seen:
                        continue
                    seen.add(key)
                    hit_rows.append({
                        "pmid": pmid, "doi": r["doi"], "year": r["year"],
                        "journal": r["journal"], "title": r["title"],
                        "accession": acc, "section": label or "Body",
                        "sentence": sent[:1200],
                    })

        vt = sum(1 for p in VACCINE_TERMS
                 if re.search(p, whole_norm, re.I))
        dt = sum(1 for p in DISTANCE_TERMS
                 if re.search(p, whole_norm, re.I))
        greps = [k for k, pat in REQUIRED_GREP.items()
                 if re.search(pat, whole_norm, re.I)]

        screen_rows.append({
            "pmid": pmid, "doi": r["doi"], "year": r["year"],
            "journal": r["journal"], "title": r["title"],
            "n_accessions": len({h["accession"] for h in hit_rows
                                 if h["pmid"] == pmid}),
            "vaccine_term_hits": vt, "distance_term_hits": dt,
            "screen_score": vt * dt,
            "grep_terms_found": "|".join(greps),
            "fulltext": "OK",
        })

    with open(OUT_HITS, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(hit_rows[0].keys()))
        w.writeheader()
        w.writerows(hit_rows)
    with open(OUT_SCREEN, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(screen_rows[0].keys()))
        w.writeheader()
        w.writerows(screen_rows)

    sc = pd.DataFrame(screen_rows).sort_values(
        ["screen_score", "n_accessions"], ascending=False)
    print(f"{'PMID':<10}{'vac':>4}{'dist':>5}{'score':>6}{'accs':>6}  "
          f"{'grep terms':<42} title")
    print("-" * 150)
    for _, s in sc.iterrows():
        print(f"{s['pmid']:<10}{s['vaccine_term_hits']:>4}"
              f"{s['distance_term_hits']:>5}{s['screen_score']:>6}"
              f"{s['n_accessions']:>6}  {s['grep_terms_found'][:40]:<42} "
              f"{str(s['title'])[:70]}")
    print(f"\naccession hit rows: {len(hit_rows)} -> {OUT_HITS}")
    print(f"paper screen rows : {len(screen_rows)} -> {OUT_SCREEN}")


if __name__ == "__main__":
    main()
