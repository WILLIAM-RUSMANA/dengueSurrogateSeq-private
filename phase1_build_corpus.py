#!/usr/bin/env python3
"""
PHASE 1d -- Corpus assembly and accession use-type classification.

Builds corpus.csv: one row per (paper, accession, context) with the section it
appears in, the verbatim sentence, and a use-type of exactly one of

  VACCINE REFERENCE  - used as the vaccine comparison sequence
  MAPPING REFERENCE  - used to assign serotype or map/assemble reads
  PHYLOGENY TAXON    - a tip in a tree / a member of an alignment dataset
  UNCLEAR

Classification is rule-based on the quoted sentence, and the matched words are
written into the `justification` column so every call can be checked against
the paper's own wording. The same accession can legitimately take different
use-types in different sentences; each occurrence is classified on its own.
Only VACCINE REFERENCE rows are errors if the sequence is the wrong strain,
which is why that distinction is kept explicit.

CORPUS INCLUSION RULE (fixed before any distance was computed):
  include a paper iff its full text states that it compared sequences it
  studied against at least one named dengue VACCINE (by product name or
  vaccine-component name), whether or not it names an accession for it.
  A paper that only remarks that vaccine match is unknown, without computing
  any comparison, is excluded -- and recorded here as excluded, with the
  sentence that excludes it.

Usage:  python3 phase1_build_corpus.py
Output: corpus.csv, data/phase1_corpus_notes.md
"""

import csv
import os
import re

import pandas as pd

HITS = os.path.join("data", "phase1_accession_hits.csv")
SCREEN = os.path.join("data", "phase1_paper_screen.csv")
OUT_CSV = "corpus.csv"
OUT_NOTES = os.path.join("data", "phase1_corpus_notes.md")

# ---------------------------------------------------------------------------
# Selected corpus. Each entry: short tag, and the vaccines the paper compares
# against as stated in its own text.
# ---------------------------------------------------------------------------
CORPUS = {
    "39700304": ("Velasco 2024 Philippines (PLoS NTD)",
                 "TAK-003/QDENGA + Dengvaxia"),
    "42135747": ("Sittikul 2026 Thailand (Virol J)",
                 "TAK-003 + CYD-TDV + Butantan-DV"),
    "40266131": ("Ferdinand 2025 French Territories (Vaccines)",
                 "Qdenga + Dengvaxia CYD-2"),
    "40862147": ("Lin 2025 SE coastal China (Front Microbiol)",
                 "TAK-003 + CYD-TDV"),
    "37011104": ("Pandit 2023 India (PLoS Pathog)",
                 "TAK-003 + CYD-TDV + TV003"),
    "35608626": ("Letizia 2022 Burkina Faso (EID)",
                 "Dengvaxia + TV003 (TAK-003 explicitly not obtainable)"),
    "37933502": ("Nemg Simo 2023 Cameroon (Emerg Microbes Infect)",
                 "Dengvaxia + TV003"),
    "37896941": ("Dieng 2023 Senegal (Vaccines)",
                 "CYD-3 + TV003"),
    "36962260": ("Konongoi 2022 Kenya (PLOS Glob Public Health)",
                 "Dengvaxia DENV-3"),
    "41762122": ("Ningxia 2026 China (Genome Biol Evol)",
                 "Dengvaxia"),
    "34489965": ("Hsieh 2021 epitope comparison (Front Immunol)",
                 "DENVax/PDK-53 + CYD-TDV + TV003"),
    "40913469": ("Pettersson 2025 Qdenga breakthrough (J Travel Med)",
                 "Qdenga DENV-2 vs patient isolate"),
}

# Papers that met the search but are recorded as EXCLUDED, with the reason.
EXCLUDED = {
    "42450282": ("Saudi Arabia (Int J Mol Sci)",
                 "States the antigenic match to vaccine strains "
                 "'remains unknown'; computes no circulating-vs-vaccine "
                 "distance."),
}

VACCINE_NAME = (r"TAK[-\s]?003|TAK003|Qdenga|QDENGA|DENVax|CYD[-\s]?TDV|"
                r"CYD-?[1-4]\b|Dengvaxia|Butantan[-\s]?DV|TV003|"
                r"TetraVax[-\s]?DV|PDK[-\s]?53")

# Rule order matters: the first rule whose pattern matches the sentence wins.
RULES = [
    ("MAPPING REFERENCE", [
        r"(?:as|used as)\s+(?:a|the)\s+reference\s+(?:for|to)\s+"
        r"(?:annotat|map|assembl|align)",
        r"reference (?:genome|sequence)s? for (?:read )?(?:mapping|assembly|alignment)",
        r"mapp\w+ (?:to|against) .{0,40}reference",
        r"reference for annotation",
        r"used to (?:assign|determine) (?:the )?serotype",
        r"serotype (?:was |were )?(?:assigned|determined) (?:using|with|by)",
        r"consensus (?:was |sequences were )?(?:generated|called) .{0,40}reference",
    ]),
    ("VACCINE REFERENCE", [
        r"(?:" + VACCINE_NAME + r")[^.]{0,80}?\(\s*(?:GenBank|Accession|"
        r"accession number)?\s*:?\s*[A-Z]{1,2}_?\d{5,6}",
        r"vaccine strains?\s*\(\s*(?:Accession|GenBank)",
        r"(?:compared|comparison|alignment|distance|identity)[^.]{0,120}"
        r"(?:" + VACCINE_NAME + r")",
        r"(?:" + VACCINE_NAME + r")[^.]{0,120}"
        r"(?:compared|comparison|alignment|distance|identity|substitution)",
        r"vaccine (?:strain|sequence|reference)[^.]{0,60}"
        r"[A-Z]{1,2}_?\d{5,6}",
        r"[A-Z]{1,2}_?\d{5,6}[^.]{0,60}vaccine (?:strain|sequence|reference)",
    ]),
    ("PHYLOGENY TAXON", [
        r"phylogen|tree|clade|lineage|bootstrap|maximum likelihood|"
        r"neighbor[-\s]joining|BEAST|IQ-?TREE|RAxML|MrBayes",
        r"dataset|alignment|were (?:downloaded|retrieved|obtained) from "
        r"(?:NCBI|GenBank)",
        r"reference sequences from",
        r"deposited (?:in|into) GenBank|accession numbers? [A-Z]{1,2}\d+ "
        r"(?:to|-|through) [A-Z]{1,2}\d+",
    ]),
]


# Classification is decided on a LOCAL WINDOW around the accession, not on the
# whole sentence. A sentence such as "X, Y and Z were compared with the Qdenga
# vaccine strain (U87411)" contains a vaccine name, but only U87411 is the
# vaccine reference; X, Y and Z are the study/reference sequences being
# compared against it. Requiring adjacency is what keeps those apart.
WINDOW = 100

MAPPING_PATS = [
    r"reference (?:for|to) (?:annotat|map|assembl|align)",
    r"reference (?:genome|sequence)s? for (?:read )?(?:mapping|assembly|alignment)",
    r"mapp\w+ (?:to|against)", r"reference for annotation",
    r"used to (?:assign|determine) (?:the )?serotype",
    r"serotype\w* (?:was|were)? ?(?:assigned|determined)",
    r"consensus .{0,30}reference", r"as a reference for annotation",
]
PHYLO_PATS = [
    r"phylogen|tree|clade|bootstrap|maximum likelihood|neighbor[-\s]joining",
    r"BEAST|IQ-?TREE|RAxML|MrBayes|Nextclade",
    r"dataset|alignment|were (?:downloaded|retrieved|obtained)",
    r"reference sequences from", r"deposited (?:in|into) GenBank",
    r"\bto\b\s*[A-Z]{1,2}\d{6}",            # part of an accession range
    r"[A-Z]{1,2}\d{6}\s*(?:to|–|-)\s*[A-Z]{1,2}\d{6}",
]


def _window(acc, sentence):
    s = re.sub(r"\s+", " ", str(sentence))
    i = s.find(acc)
    if i < 0:
        return s[:2 * WINDOW], s
    return s[max(0, i - WINDOW):i + len(acc) + WINDOW], s


# A vaccine name counts as LABELLING an accession only if it sits close by,
# and closer on the left than on the right, because that is how these papers
# write it: "TAK-003, AF180818.1", "Qdenga vaccine strain (U87411)",
# "DENV-1, QDENGA/DENVax (AF180818)". A study's own isolate mentioned in the
# same sentence as a vaccine ("...identity with the ID0244 isolate
# (PV663128.1)") is NOT labelled by it and must not be classified as one.
LEFT_LABEL = 45
RIGHT_LABEL = 60

# An accession written as part of a range or a run-on list of deposits is a
# taxon list, whatever else the sentence goes on to mention.
RANGE_PATS = [
    r"[A-Z]{1,2}\d{6}(?:\.\d+)?\s*(?:to|through|–|—|-)\s*[A-Z]{1,2}\d{6}",
    # Plural only. "Accession number: U87411" labels ONE sequence (and is
    # exactly how these papers name a vaccine reference), whereas "accession
    # numbers AB123456 ..." introduces a deposit list.
    r"accession numbers\s*:?\s*[A-Z]{1,2}\d{6}",
]


def classify(acc, sentence):
    """Assign exactly one use-type, judged on the window around `acc`."""
    win, full = _window(acc, sentence)
    i = full.find(acc)
    left = full[max(0, i - LEFT_LABEL):i] if i >= 0 else ""
    right = full[i + len(acc):i + len(acc) + RIGHT_LABEL] if i >= 0 else ""

    for p in MAPPING_PATS:
        if re.search(p, win, re.I):
            return "MAPPING REFERENCE", f"[window] ...{win[:190]}..."

    # range / deposit-list check comes before the vaccine check
    for p in RANGE_PATS:
        if re.search(p, win, re.I):
            return "PHYLOGENY TAXON", (
                f"[accession written as part of a range or deposit list] "
                f"...{win[:170]}...")

    # A vaccine name to the RIGHT only labels the accession if the words in
    # between do not introduce a different subject. "(AF349753) that is used
    # in the approved Dengvaxia vaccine" labels it; "(PV663128.1) was obtained
    # had recently received the TAK-003 vaccine" is about the patient, not the
    # sequence, and must not count.
    SUBJECT_SHIFT = r"\b(?:received|receiv\w+|vaccinat\w+|patient|" \
                    r"was obtained|had |recipient)"

    # Pick the NEAREST vaccine name, not the first one in the window. These
    # papers list several vaccines per sentence -- "(CYD-TDV, KX239894.1;
    # TAK-003, AF180818.1; and Butantan-DV, AY145123.1)" -- so each accession
    # must take the name it sits next to.
    lefts = list(re.finditer(VACCINE_NAME, left))
    m_left = lefts[-1] if lefts else None          # last = closest on the left
    dist_left = (len(left) - m_left.end()) if m_left else None

    m_right, dist_right = None, None
    for m in re.finditer(VACCINE_NAME, right):
        if re.search(SUBJECT_SHIFT, right[:m.start()], re.I):
            continue
        m_right, dist_right = m, m.start()         # first usable on the right
        break

    chosen, side = None, ""
    if m_left is not None and m_right is not None:
        if dist_left <= dist_right:
            chosen, side = m_left, "left"
        else:
            chosen, side = m_right, "right"
    elif m_left is not None:
        chosen, side = m_left, "left"
    elif m_right is not None:
        chosen, side = m_right, "right"

    if chosen is not None:
        d = dist_left if side == "left" else dist_right
        return "VACCINE REFERENCE", (
            f"[nearest vaccine name '{chosen.group(0)}' labels this "
            f"accession, {d} chars to the {side}] "
            f"...{left}[{acc}]{right}...")

    for p in PHYLO_PATS:
        if re.search(p, win, re.I):
            return "PHYLOGENY TAXON", f"[window] ...{win[:190]}..."

    return "UNCLEAR", f"no vaccine name adjacent to the accession and no " \
                      f"other rule matched; recorded as UNCLEAR rather " \
                      f"than guessed"


def serotype_from_sentence(acc, sentence):
    """What serotype does the PAPER attach to this accession, if any.

    Uses the nearest serotype mention to the LEFT of the accession, which is
    how the corpus's table rows are written ("DENV-1, QDENGA/DENVax (AF180818)").
    """
    s = re.sub(r"\s+", " ", str(sentence))
    i = s.find(acc)
    if i < 0:
        return "NOT STATED IN SENTENCE"
    left = s[max(0, i - WINDOW):i]
    pat = (r"(?:DENV[-\s]?([1-4])\b"
           r"|dengue (?:virus )?(?:serotype|type) ([1-4])\b"
           r"|\bCYD-([1-4])\b"
           r"|\bD([1-4])/)")
    ms = list(re.finditer(pat, left, re.I))
    if ms:
        g = [x for x in ms[-1].groups() if x]
        if g:
            return f"DENV-{g[0]}"
    right = s[i:i + WINDOW]
    ms = list(re.finditer(pat, right, re.I))
    if ms:
        g = [x for x in ms[0].groups() if x]
        if g:
            return f"DENV-{g[0]} (stated after accession)"
    return "NOT STATED IN SENTENCE"


def main():
    hits = pd.read_csv(HITS, dtype=str)
    screen = pd.read_csv(SCREEN, dtype=str).set_index("pmid")
    rows = []

    for pmid, (tag, vaccines) in CORPUS.items():
        sub = hits[hits.pmid == pmid]
        for _, h in sub.iterrows():
            use_type, just = classify(h["accession"], h["sentence"])
            rows.append({
                "paper_tag": tag,
                "pmid": pmid,
                "doi": h["doi"],
                "year": h["year"],
                "journal": h["journal"],
                "vaccines_compared_in_paper": vaccines,
                "serotype_per_paper": serotype_from_sentence(
                    h["accession"], h["sentence"]),
                "accession": h["accession"],
                "section": h["section"],
                "verbatim_sentence": re.sub(r"\s+", " ",
                                            str(h["sentence"]))[:900],
                "use_type": use_type,
                "justification_quote": just,
            })
        if sub.empty:
            rows.append({
                "paper_tag": tag, "pmid": pmid,
                "doi": screen.loc[pmid, "doi"] if pmid in screen.index else "",
                "year": screen.loc[pmid, "year"] if pmid in screen.index else "",
                "journal": screen.loc[pmid, "journal"] if pmid in screen.index else "",
                "vaccines_compared_in_paper": vaccines,
                "serotype_per_paper": "N/A",
                "accession": "NONE FOUND IN FULL TEXT",
                "section": "N/A",
                "verbatim_sentence":
                    "No GenBank accession matching the accession pattern "
                    "appears anywhere in the retrieved full text.",
                "use_type": "UNCLEAR",
                "justification_quote":
                    "Paper states a vaccine comparison but names no accession "
                    "for the vaccine sequence in the retrievable text.",
            })

    fields = list(rows[0].keys())
    with open(OUT_CSV, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    df = pd.DataFrame(rows)
    print(f"corpus.csv: {len(df)} rows, {df.pmid.nunique()} papers, "
          f"{df.accession.nunique()} distinct accessions")
    print("\nuse-type counts:")
    print(df.use_type.value_counts().to_string())

    print("\n" + "=" * 78)
    print("VACCINE REFERENCE rows (the only ones that are errors if wrong)")
    print("=" * 78)
    vr = df[df.use_type == "VACCINE REFERENCE"]
    for (pmid, acc), g in vr.groupby(["pmid", "accession"]):
        r = g.iloc[0]
        print(f"\n  {acc:<12} {r['serotype_per_paper']:<28} PMID {pmid}")
        print(f"     {r['paper_tag']}")
        print(f"     section: {str(r['section'])[:70]}")
        print(f"     quote  : \"{str(r['verbatim_sentence'])[:230]}\"")

    # per-paper notes
    with open(OUT_NOTES, "w") as fh:
        fh.write("# Phase 1 -- per-paper notes\n\n")
        fh.write("Corpus inclusion rule, fixed before any distance was "
                 "computed: include a paper iff its full text states it "
                 "compared sequences it studied against at least one named "
                 "dengue vaccine, whether or not it names an accession.\n\n")
        for pmid, (tag, vaccines) in CORPUS.items():
            s = screen.loc[pmid] if pmid in screen.index else None
            sub = df[df.pmid == pmid]
            fh.write(f"## {tag}\n\n")
            fh.write(f"- PMID {pmid}")
            if s is not None:
                fh.write(f" | DOI {s['doi']} | {s['year']} | {s['journal']}")
            fh.write("\n")
            fh.write(f"- Vaccines compared, per the paper: {vaccines}\n")
            fh.write(f"- Accession rows recorded: {len(sub)}; distinct "
                     f"accessions: {sub.accession.nunique()}\n")
            if s is not None:
                fh.write(f"- Required-term grep hits: "
                         f"`{s['grep_terms_found'] or 'none'}`\n")
            vrp = sub[sub.use_type == "VACCINE REFERENCE"]
            if len(vrp):
                fh.write(f"- VACCINE REFERENCE accessions: "
                         f"{', '.join(sorted(set(vrp.accession)))}\n")
            else:
                fh.write("- VACCINE REFERENCE accessions: NONE IDENTIFIED\n")
            fh.write("\n")
        fh.write("## Excluded after screening\n\n")
        for pmid, (tag, why) in EXCLUDED.items():
            fh.write(f"- **{tag}** (PMID {pmid}): {why}\n")
    print(f"\nper-paper notes -> {OUT_NOTES}")


if __name__ == "__main__":
    main()
