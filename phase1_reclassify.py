#!/usr/bin/env python3
"""
PHASE 1e (M2) -- second-pass review of the 77 UNCLEAR rows of corpus.csv.

corpus.csv is NOT rewritten. This script reads it, re-examines only the rows
whose use_type is UNCLEAR, and writes data/corpus_unclear_review.csv with, for
every one of them, a verdict, the rule that produced it, and the VERBATIM
window (and, where a rule needed it, the verbatim paragraph) that justifies it.

Reused from phase1_build_corpus.py, imported not copied: WINDOW (=100),
_window(), classify(), VACCINE_NAME and the use-type vocabulary
(VACCINE REFERENCE / MAPPING REFERENCE / PHYLOGENY TAXON / UNCLEAR).
Step 0 re-runs classify() on the stored sentence and requires it to still say
UNCLEAR; a disagreement aborts, so this pass cannot silently diverge from the
committed Phase 1.

FULL-TEXT ROUTE (stated, as the brief required): the 33 PMC XML files are
absent locally, and corpus.csv already stores the verbatim sentence of every
row, so classification works from corpus.csv alone. The ONE exception is rule
V3 below, which needs the surrounding paragraph; for that, the single paper's
PMC XML is fetched with the same efetch call phase1_fetch_fulltext.py uses
(db=pmc, retmode=xml; cached to data/fulltext/, which is gitignored).

NEW RULES, declared here before any row was reviewed. Rows are tried in this
order and the first rule that fires wins; every rule needs wording present in
the paper's own text. No numeric thresholds are used anywhere.

  M1  MAPPING REFERENCE  sentence matches  reads? against( to)? the reference
      (genome|sequence)   OR   reference[- ](based|guided) assembly
  V2  VACCINE REFERENCE  the text after the accession (up to 140 chars, no
      sentence stop) says the strain "is incorporated/included/used in" a
      sentence-local vaccine name (VACCINE_NAME)  -- a relative clause that
      classify()'s 60-char right-hand label window is too short to see.
  V3  VACCINE REFERENCE  (paragraph context) the sentence names the accession
      as "accession number[:] <ACC>" and the PMC paragraph containing it names
      exactly ONE vaccine family out of {TAK-003 / PDK-53, LAV-TDV,
      Dengvaxia / CYD}. The vaccine is taken from that paragraph, never
      inferred from outside it.
  P1  PHYLOGENY TAXON  sentence says the sequences were "used as outgroups to
      root" the trees.
  P2  PHYLOGENY TAXON  sentence contains one of: clade, monophyletic,
      sub-lineage, lineage, branched, clustered, phylogeograph*  AND contains
      no VACCINE_NAME.
  P3  PHYLOGENY TAXON  the section heading contains "phylogen" AND the sentence
      contains one of: similar*, related, shared, closest, closely, ancestral,
      "sequences from the NCBI virus database" AND no VACCINE_NAME.
  X   BLOCK on P2/P3: they do not fire when the sentence contains "with
      respect to", "recombination" or "parental". ADDED AFTER THE FIRST RUN,
      and said so: the first run moved rows 121-124 (a coordinate-numbering
      sentence that happens to contain "lineage-II") and row 114 (a
      recombination sentence with "an uncharacterized parental lineage") to
      PHYLOGENY TAXON, which the sentences do not support. Their six sibling
      rows (112/113/116/117, 122/123 as tokens) were already left UNCLEAR.
      The block removes a false positive; it adds no new movement.

Everything else stays UNCLEAR with a stated reason chosen from textual cues
(ordered detectors in REASONS). A reason is a statement about what the text
shows, not a guess about intent.

TAK-003 FLAG: a newly VACCINE REFERENCE row is a "new TAK-003 reference" iff
its vaccine is TAK-003 AND its base accession (version stripped) is not in the
set findings.md lists: AF180818, U87412, U87411, KU725664, KU725665, U18429.
Any new VACCINE REFERENCE accession of ANY vaccine is also printed.

Usage:  python3 phase1_reclassify.py
Output: data/corpus_unclear_review.csv  (+ tally on stdout)
"""

import csv
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import pandas as pd

import phase1_build_corpus as p1

CORPUS = "corpus.csv"
FULLTEXT_INDEX = os.path.join("data", "phase1_fulltext_index.csv")
FT_DIR = os.path.join("data", "fulltext")
OUT = os.path.join("data", "corpus_unclear_review.csv")
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

TAK003_SET = {"AF180818", "U87412", "U87411", "KU725664", "KU725665",
              "U18429"}

SENT_PHYLO = (r"\b(?:clade|monophyletic|sub-?lineage|lineage|branched|"
              r"clustered)\b|phylogeograph\w*")
SECT_RELATED = (r"similar\w*|\brelated\b|\bshared\b|\bclosest\b|\bclosely\b|"
                r"\bancestral\b|sequences from the NCBI virus database")
VACCINE_FAMILY = [
    ("TAK-003", r"TAK[-\s]?003|Qdenga|DENVax|PDK[-\s]?53"),
    ("TV003/LAV-TDV", r"LAV-TDV|TV003|Butantan"),
    ("CYD-TDV/Dengvaxia", r"Dengvaxia|DENGVAXIA|CYD"),
]


def base(acc):
    return str(acc).split(".")[0]


def family(text):
    """Vaccine families named in `text`, in a fixed order."""
    return [name for name, pat in VACCINE_FAMILY if re.search(pat, text)]


def norm(s):
    return re.sub(r"\s+", " ", str(s)).strip()


# ---------------------------------------------------------------- full text
_pmc_cache = {}


def pmc_paragraphs(pmid):
    """Paragraph texts of the paper's PMC XML (fetched once, cached)."""
    if pmid in _pmc_cache:
        return _pmc_cache[pmid]
    idx = pd.read_csv(FULLTEXT_INDEX, dtype=str).set_index("pmid")
    pmcid = idx.loc[pmid, "pmcid"]
    path = os.path.join(FT_DIR, f"{pmcid}.xml")
    os.makedirs(FT_DIR, exist_ok=True)
    if not (os.path.exists(path) and os.path.getsize(path) > 500):
        q = urllib.parse.urlencode({"db": "pmc", "id": pmcid,
                                    "retmode": "xml"})
        time.sleep(0.4)                                   # <= 3 req/s
        with urllib.request.urlopen(f"{EUTILS}/efetch.fcgi?{q}",
                                    timeout=90) as r:
            data = r.read()
        with open(path, "wb") as fh:
            fh.write(data)
    root = ET.parse(path).getroot()
    paras = [norm("".join(p.itertext())) for p in root.iter("p")]
    _pmc_cache[pmid] = paras
    return paras


def find_paragraph(pmid, acc, sentence):
    key = norm(sentence)[:50]
    cands = [p for p in pmc_paragraphs(pmid) if acc in p]
    exact = [p for p in cands if key and key in p]
    return (exact or cands or [None])[0]


# -------------------------------------------------------------------- rules
def new_rule(row, para_fn):
    """-> (use_type, rule_id, justification, vaccine, paragraph) or None."""
    acc, sent = row["accession"], norm(row["verbatim_sentence"])
    section = str(row["section"])
    i = sent.find(acc)
    after = sent[i + len(acc):i + len(acc) + 140] if i >= 0 else ""
    has_vac = bool(re.search(p1.VACCINE_NAME, sent))

    m = (re.search(r"reads? against(?: to)? the reference (?:genome|sequence)",
                   sent, re.I)
         or re.search(r"reference[- ](?:based|guided) assembly", sent, re.I))
    if m:
        return ("MAPPING REFERENCE", "M1",
                f"sentence says '{m.group(0)}'", "", "")

    m = re.search(r"^[^.;]{0,100}?\b(?:incorporated|included|used) in\b"
                  r"[^.;]{0,100}?(" + p1.VACCINE_NAME + ")", after)
    if m:
        return ("VACCINE REFERENCE", "V2",
                f"after the accession: '{m.group(0)[:150]}'",
                (family(m.group(1)) or [""])[0], "")

    m = re.search(r"accession number:?\s*" + re.escape(acc), sent, re.I)
    if m:
        para = para_fn(row)
        if para:
            fam = family(para)
            if len(fam) == 1:
                return ("VACCINE REFERENCE", "V3",
                        f"sentence: '{m.group(0)}'; the paragraph containing "
                        f"it names only the vaccine family {fam[0]}",
                        fam[0], para)

    if re.search(r"outgroups? to root", sent, re.I):
        return ("PHYLOGENY TAXON", "P1",
                "sentence says the sequences 'were used as outgroups to "
                "root the respective trees'", "", "")

    blocked = re.search(r"with respect to|recombination|parental", sent, re.I)
    m = re.search(SENT_PHYLO, sent, re.I)
    if m and not has_vac and not blocked:
        return ("PHYLOGENY TAXON", "P2",
                f"sentence contains '{m.group(0)}' and no vaccine name",
                "", "")

    m = re.search(SECT_RELATED, sent, re.I)
    if "phylogen" in section.lower() and m and not has_vac and not blocked:
        return ("PHYLOGENY TAXON", "P3",
                f"section heading '{section[:90]}' contains 'phylogen'; "
                f"sentence says '{m.group(0)}'", "", "")
    return None


def stay_reason(row):
    acc, sent = row["accession"], norm(row["verbatim_sentence"])
    sec = str(row["section"])
    i = sent.find(acc)
    before = sent[max(0, i - 30):i] if i >= 0 else ""
    if re.fullmatch(r"ID\d+", acc):
        return ("token is an 'ID<digits>' epitope identifier in a figure "
                "legend, not a sequence accession")
    if "manufacturer" in sent:
        return ("token follows a reagent protocol ('according to the "
                "manufacturer's protocol'); a catalogue number, not a "
                "sequence accession")
    if "with respect to" in sent:
        if re.search(r"(?:with respect to|reference sequence)\s*$", before):
            return ("the accession is the numbering reference for nucleotide "
                    "coordinates ('with respect to'); not a vaccine, mapping "
                    "or tree role")
        return ("token is a nucleotide-position label ('with respect to' a "
                "reference), not an accession")
    if i is not None and 0 <= i <= 12:
        return ("stored sentence is a fragment starting at the accession "
                "(split at an internal full stop), so its role cannot be "
                "read from it")
    if re.search(r"data availability", sec, re.I):
        return ("data-availability statement of the paper's own deposits; "
                "vocabulary has no own-submission type")
    if re.search(r"this study|isolate ID\d+|ID\d{4}", sent):
        return ("the paper's own isolate, referred to in a statement about "
                "that isolate; vocabulary has no study-sequence type"
                + ("; the sentence compares it TO a vaccine, so it is the "
                   "comparand, not the reference"
                   if re.search(p1.VACCINE_NAME, sent) else ""))
    if re.search(r"reference strain|standard strain", sent):
        return ("a non-vaccine reference strain ('reference/standard "
                "strain') for substitution counting; no vaccine label and "
                "no tree or mapping role stated")
    if re.search(r"recombination|parental", sent):
        return ("parental strain in a recombination analysis; neither a "
                "vaccine, mapping reference nor stated tree taxon")
    return ("no vaccine label adjacent, and no mapping or tree wording in "
            "the stored sentence; role not stated there")


def main():
    corpus = pd.read_csv(CORPUS, dtype=str, keep_default_na=False)
    unclear = corpus[corpus.use_type == "UNCLEAR"]
    existing_vr = {base(a) for a in corpus[corpus.use_type ==
                                           "VACCINE REFERENCE"].accession}

    out = []
    for idx, row in unclear.iterrows():
        # step 0: the committed classifier must still say UNCLEAR
        ut, _ = p1.classify(row["accession"], row["verbatim_sentence"])
        if ut != "UNCLEAR" and row["accession"] != "NONE FOUND IN FULL TEXT":
            sys.exit(f"row {idx}: classify() now says {ut}, not UNCLEAR")
        win, _full = p1._window(row["accession"], row["verbatim_sentence"])

        def para_fn(r):
            try:
                return find_paragraph(r["pmid"], r["accession"],
                                      r["verbatim_sentence"])
            except Exception as e:                      # noqa: BLE001
                para_fn.err = str(e)
                return None
        para_fn.err = ""

        res = new_rule(row, para_fn)
        if res:
            new_ut, rule, just, vac, para = res
            reason = ""
        else:
            new_ut, rule, just, vac, para = "UNCLEAR", "", "", "", ""
            reason = stay_reason(row)
            if para_fn.err:
                reason += f" [paragraph fetch failed: {para_fn.err}]"
        out.append({
            "corpus_row": idx, "pmid": row["pmid"],
            "paper_tag": row["paper_tag"], "accession": row["accession"],
            "section": row["section"],
            "original_use_type": "UNCLEAR",
            "new_use_type": new_ut, "rule": rule,
            "rule_justification": just,
            "vaccine_identified": vac,
            "stays_unclear_reason": reason,
            "verbatim_window": win,
            "verbatim_sentence": row["verbatim_sentence"],
            "verbatim_paragraph": para,
            "window_source": "corpus.csv verbatim_sentence via "
                             "phase1_build_corpus._window (WINDOW=100)",
        })

    df = pd.DataFrame(out)
    # new VACCINE REFERENCE accessions
    vr_new = df[df.new_use_type == "VACCINE REFERENCE"].copy()
    vr_new["base"] = vr_new.accession.map(base)
    df["is_new_vr_accession"] = df.index.map(
        lambda i: bool(df.loc[i, "new_use_type"] == "VACCINE REFERENCE"
                       and base(df.loc[i, "accession"]) not in existing_vr))
    df["is_new_tak003_accession"] = df.index.map(
        lambda i: bool(df.loc[i, "new_use_type"] == "VACCINE REFERENCE"
                       and df.loc[i, "vaccine_identified"] == "TAK-003"
                       and base(df.loc[i, "accession"]) not in TAK003_SET))
    df.to_csv(OUT, index=False, quoting=csv.QUOTE_MINIMAL)

    n_moved = int((df.new_use_type != "UNCLEAR").sum())
    n_stay = int((df.new_use_type == "UNCLEAR").sum())
    print(f"rows reviewed: {len(df)}   reclassified: {n_moved}   "
          f"still UNCLEAR: {n_stay}   "
          f"(sum {n_moved + n_stay}; arithmetic "
          f"{'CLOSES' if n_moved + n_stay == len(df) == 77 else 'DOES NOT CLOSE'})")
    print("\nnew use-type of the reviewed rows:")
    print(df.new_use_type.value_counts().to_string())
    print("\nby rule:")
    print(df[df.rule != ""].groupby(["rule", "new_use_type"]).size()
          .to_string())
    print("\nstays-UNCLEAR reasons (first 60 chars):")
    print(df[df.new_use_type == "UNCLEAR"].stays_unclear_reason
          .str[:60].value_counts().to_string())

    print("\n" + "=" * 70)
    print("NEW VACCINE REFERENCE ROWS")
    print("=" * 70)
    for _, r in df[df.new_use_type == "VACCINE REFERENCE"].iterrows():
        print(f"  row {r.corpus_row} PMID {r.pmid} {r.accession} "
              f"vaccine={r.vaccine_identified} rule={r.rule} "
              f"new_accession={r.is_new_vr_accession} "
              f"new_TAK003={r.is_new_tak003_accession}")
    new_acc = sorted(set(df[df.is_new_vr_accession].accession.map(base)))
    new_tak = sorted(set(df[df.is_new_tak003_accession].accession.map(base)))
    print(f"\nNEW VACCINE-REFERENCE ACCESSIONS (any vaccine): "
          f"{new_acc or 'none'}")
    if new_tak:
        print("!" * 70)
        print(f"!! NEW TAK-003 VACCINE-REFERENCE ACCESSION(S): {new_tak}")
        print("!! Phase 2 and Phase 4 are affected. Do NOT fold in quietly.")
        print("!" * 70)
    else:
        print("NEW TAK-003 VACCINE-REFERENCE ACCESSIONS: none "
              f"(TAK-003 set unchanged: {sorted(TAK003_SET)})")
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
