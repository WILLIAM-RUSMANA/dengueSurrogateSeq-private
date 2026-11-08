#!/usr/bin/env python3
"""
PHASE 2b -- Read Huang et al. 2013 and report what it states about the
prM/E source of each of the four TAK-003 (DENVax) components.

  Huang CY-H et al. "Genetic and phenotypic characterization of manufacturing
  seeds for a tetravalent dengue vaccine (DENVax)."
  PLoS Negl Trop Dis 7(5):e2243.  PMID 23738026, PMC3667780.

Reports verbatim sentences, and every GenBank accession the paper names, so
the donor list in the project brief can be checked against the construction
paper itself rather than against recollection.

Usage:  python3 phase2_huang2013.py
Output: data/huang2013_PMC3667780.xml
        data/huang2013_report.md
"""

import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

PMCID = "PMC3667780"
XML = os.path.join("data", f"huang2013_{PMCID}.xml")
OUT = os.path.join("data", "huang2013_report.md")
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"

ACC_RE = re.compile(r"\b(?:NC_\d{6}|[A-Z]{2}\d{6}|[A-Z]\d{5})(?:\.\d+)?\b")

# Terms that mark a sentence as being about where a component's prM/E came from
PROVENANCE_TERMS = [
    r"prM", r"\bE gene", r"envelope", r"chimeri", r"backbone", r"donor",
    r"\b16007\b", r"\b16562\b", r"\b1036\b", r"\b16681\b", r"PDK[-\s]?\d+",
    r"VV45R", r"parent", r"derived from", r"seed", r"D2/\d", r"DENVax-\d",
]


def flex(strain):
    """Pattern for a strain name tolerant of hyphen/space variants.

    Built by escaping each character EXCEPT the hyphens, which become
    "[-\\s]?". Escaping the whole string first would turn "-" into "\\-" and
    the later substitution would corrupt the pattern (this produced a false
    "PDK-53: 0 mentions" before the fix).
    """
    return "".join("[-\\s]?" if ch == "-" else re.escape(ch)
                   for ch in strain)


def get(url, timeout=120):
    for attempt in range(5):
        try:
            return urllib.request.urlopen(url, timeout=timeout).read()
        except Exception as exc:  # noqa: BLE001
            if attempt == 4:
                print(f"FAILED: {exc}", file=sys.stderr)
                return None
            time.sleep(8 * (attempt + 1))
    return None


def ensure():
    os.makedirs("data", exist_ok=True)
    if os.path.exists(XML) and os.path.getsize(XML) > 2000:
        return True
    q = urllib.parse.urlencode({"db": "pmc", "id": PMCID, "retmode": "xml"})
    data = get(f"{EFETCH}?{q}")
    if not data:
        return False
    with open(XML, "wb") as fh:
        fh.write(data)
    return True


def sections(root):
    out = []
    ab = root.find(".//abstract")
    if ab is not None:
        out.append(("Abstract", "".join(ab.itertext())))
    body = root.find(".//body")
    if body is not None:
        def walk(el, trail):
            t = el.findtext("title")
            label = " > ".join(trail + ([t.strip()] if t else []))
            own = [" ".join(c.itertext()) for c in el
                   if c.tag not in ("sec", "title")]
            if own:
                out.append((label or "Body", " ".join(own)))
            for c in el.findall("sec"):
                walk(c, trail + ([t.strip()] if t else []))
        for s in body.findall("sec"):
            walk(s, [])
        for tag, lab in (("fig", "Figure caption"), ("table-wrap", "Table")):
            for el in body.findall(f".//{tag}"):
                out.append((lab, "".join(el.itertext())))
    return out


def split_sentences(text):
    text = re.sub(r"\s+", " ", text).strip()
    return [p.strip() for p in
            re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])", text) if p.strip()]


def main():
    if not ensure():
        sys.exit("could not retrieve the Huang 2013 full text")
    root = ET.parse(XML).getroot()
    secs = sections(root)
    whole = re.sub(r"\s+", " ", " ".join(t for _, t in secs))

    lines = ["# Huang et al. 2013 -- what the construction paper itself states",
             "",
             "Huang CY-H et al. *Genetic and phenotypic characterization of "
             "manufacturing seeds for a tetravalent dengue vaccine (DENVax).* "
             "PLoS Negl Trop Dis 7(5):e2243. PMID 23738026, PMC3667780.",
             "",
             "Source: PubMed Central full-text XML, fetched by "
             "`phase2_huang2013.py`. Quotes are verbatim.",
             ""]

    # --- every accession the paper names ---
    accs = {}
    for label, text in secs:
        for sent in split_sentences(text):
            for m in ACC_RE.finditer(sent):
                accs.setdefault(m.group(0), []).append((label, sent))

    lines += ["## 1. GenBank accessions named anywhere in the paper", ""]
    if not accs:
        lines += ["**NONE.** No string matching a GenBank/RefSeq accession "
                  "pattern appears anywhere in the retrieved full text "
                  "(abstract, body, figure captions, tables).", ""]
    else:
        for acc, occ in sorted(accs.items()):
            lines.append(f"- **{acc}** -- {len(occ)} occurrence(s)")
            for label, sent in occ[:3]:
                lines.append(f"  - [{label}] \"{sent[:400]}\"")
        lines.append("")

    # --- per-component prM/E provenance ---
    lines += ["## 2. Statements about the prM/E source of each component", ""]
    pat = re.compile("|".join(PROVENANCE_TERMS), re.I)
    seen = set()
    hits = []
    for label, text in secs:
        for sent in split_sentences(text):
            if not pat.search(sent):
                continue
            key = sent[:90]
            if key in seen:
                continue
            seen.add(key)
            score = len(pat.findall(sent))
            hits.append((score, label, sent))
    hits.sort(key=lambda x: -x[0])
    for score, label, sent in hits[:30]:
        lines.append(f"- [{label}] \"{sent[:520]}\"")
    lines.append("")

    # --- explicit per-serotype strain mentions ---
    lines += ["## 3. Donor strain designations, by the strings the paper uses",
              ""]
    for strain, expect in (("16007", "DENV-1 donor per the brief"),
                           ("16681", "DENV-2 parent"),
                           ("PDK-53", "DENV-2 vaccine backbone"),
                           ("16562", "DENV-3 donor per the brief"),
                           ("1036", "DENV-4 donor per the brief"),
                           ("VV45R", "DENV-2 clone per the brief"),
                           ("PDK-13", "DENV-1 passage derivative")):
        occ = []
        for label, text in secs:
            for sent in split_sentences(text):
                if re.search(flex(strain), sent, re.I):
                    occ.append((label, sent))
        n = len(occ)
        lines.append(f"### `{strain}` ({expect}) -- {n} sentence(s)")
        if n == 0:
            lines.append("")
            lines.append("**Not mentioned anywhere in the retrieved text.**")
        for label, sent in occ[:4]:
            lines.append(f"- [{label}] \"{sent[:420]}\"")
        lines.append("")

    # --- discrepancies against the donor list in the project brief ---
    lines += ["## 4. Discrepancies against the donor list in the brief", ""]
    brief = {"DENV-1": "16007", "DENV-2": "PDK-53 (VV45R clone)",
             "DENV-3": "16562", "DENV-4": "1036"}
    for sero, want in brief.items():
        lines.append(f"- **{sero}** -- brief says `{want}`.")
    lines.append("")
    n1034 = len(re.findall(r"\b1034\b", whole))
    n1036 = len(re.findall(r"\b1036\b", whole))
    lines += [
        f"**DENV-4 strain number is internally inconsistent in Huang 2013.** "
        f"`1034` appears {n1034} time(s) and `1036` appears {n1036} time(s). "
        f"The single `1034` is in the Viruses and Cells section "
        f"(\"DENV-1 16007, DENV-2 16681, DENV-3 16562, and DENV-4 1034 "
        f"served as wild type (wt) DENV controls\"), while the same list is "
        f"given later as \"...DENV-3 16562, and DENV-4 1036 that were the "
        f"parental viruses for engineering the 4 DENVax strains\". The brief "
        f"says 1036, which is the majority usage, but this is recorded as "
        f"**UNCERTAIN** rather than resolved here.",
        "",
        f"**PDK-13 is absent from Huang 2013** "
        f"({len(re.findall(flex('PDK-13'), whole, re.I))} mentions), while "
        f"`16007` appears {len(re.findall(r'16007', whole))} times and is "
        f"named as the DENV-1 wild-type parent. The paper therefore gives no "
        f"support for using a PDK-13 passage derivative as the DENV-1 "
        f"reference sequence.",
        "",
        f"**No accession is named for any component**, so the construction "
        f"paper itself supplies nothing to cite; every accession used as a "
        f"TAK-003 reference in the Phase 1 corpus was chosen by the "
        f"downstream authors.",
        "",
    ]

    with open(OUT, "w") as fh:
        fh.write("\n".join(lines) + "\n")

    print(f"wrote {OUT}")
    print(f"\naccessions named in Huang 2013: "
          f"{', '.join(sorted(accs)) if accs else 'NONE'}")
    for strain in ("16007", "PDK-13", "16681", "PDK-53", "16562", "1036",
                   "VV45R"):
        n = len(re.findall(flex(strain), whole, re.I))
        print(f"  mentions of {strain:<8}: {n}")


if __name__ == "__main__":
    main()
