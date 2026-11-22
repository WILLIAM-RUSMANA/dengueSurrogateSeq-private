"""Pure scientific functions. No I/O, no clocks, no randomness.

Everything here must give the same answer on every worker and on every run:
the distributed system is only correct if it does not change these outputs.
"""

from __future__ import annotations

import io
import re
from operator import ne

from Bio import SeqIO
from Bio.Data import CodonTable

from .config import (DONORS, ENGINEERED_E, PASSAGE_RE, PROPAGATION_RE,
                     epitope_positions)

_FWD = dict(CodonTable.standard_dna_table.forward_table)
_CODON = {c: a for c, a in _FWD.items()}
for _stop in CodonTable.standard_dna_table.stop_codons:
    _CODON[_stop] = "*"


# ------------------------------------------------------------------ records
def split_version(cited: str):
    """'AF180818.1' -> ('AF180818', '1'); 'AF180818' -> ('AF180818', None)."""
    m = re.fullmatch(r"(.+?)(?:\.(\d+))?", cited.strip())
    return m.group(1), m.group(2)


def _qual(feat, key):
    if feat is None:
        return "ABSENT"
    v = feat.qualifiers.get(key)
    return "; ".join(v) if v else "ABSENT"


def serotype_of(rec) -> str:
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


def normalise_record(gb_text: str) -> dict:
    """Parse a GenBank flatfile into the qualifiers the audit uses.

    A missing qualifier is the string 'ABSENT'; nothing is inferred.
    """
    rec = SeqIO.read(io.StringIO(gb_text), "genbank")
    src = next((f for f in rec.features if f.type == "source"), None)
    notes = [n for f in rec.features for n in f.qualifiers.get("note", [])]
    return {
        "accession": rec.annotations.get("accessions", [rec.id])[0],
        "accession_version": rec.id,
        "serotype_per_record": serotype_of(rec),
        "definition": rec.description,
        "organism": rec.annotations.get("organism", "ABSENT"),
        "strain": _qual(src, "strain"),
        "isolate": _qual(src, "isolate"),
        "note": "; ".join(notes) if notes else "ABSENT",
        "length_bp": len(rec.seq),
    }


def verdict_for(sero, strain, isolate, definition, note):
    """Provenance verdict from the record's own text (same rules as phase 2)."""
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


def provenance_verdict(meta: dict, used_for: str, control_note: str | None):
    """Verdict + basis for one record, given how the corpus used it."""
    if used_for == "TAK-003":
        return verdict_for(meta["serotype_per_record"], meta["strain"],
                           meta["isolate"], meta["definition"], meta["note"])
    if control_note:
        v, basis = verdict_for(meta["serotype_per_record"], meta["strain"],
                               meta["isolate"], meta["definition"],
                               meta["note"])
        return v, f"{control_note}; verdict computed for comparison: {basis}"
    return ("NOT ASSESSED",
            f"used as a reference for {used_for}, not TAK-003; the brief "
            f"documents donors for TAK-003 only")


# ---------------------------------------------------------------- sequences
def translate(nt: str) -> str:
    """Translate in frame; a codon with any non-ACGT base becomes 'X'."""
    nt = nt.upper()
    return "".join(_CODON.get(nt[i:i + 3], "X")
                   for i in range(0, len(nt) - len(nt) % 3, 3))


def engineered_profile(serotype: str, aa: str) -> list[dict]:
    """Residue each engineered E position holds in this reference."""
    out = []
    for e in ENGINEERED_E:
        if e["serotype"] != serotype:
            continue
        observed = aa[e["pos"] - 1] if e["pos"] <= len(aa) else "?"
        out.append({
            "construct": e["construct"], "position": e["pos"],
            "wild_type": e["wt"], "engineered": e["engineered"],
            "observed": observed,
            "carries_engineered": observed == e["engineered"],
            "matches_wild_type": observed == e["wt"],
        })
    return out


def compare_to_reference(serotype: str, q_nt: str, q_aa: str, ref: dict) -> dict:
    """One circulating E region against one prepared reference bundle.

    nt distance follows the sequential pipeline: mismatches over columns that
    are non-gap in both (an ambiguity code counts as a mismatch). Amino-acid
    comparison skips positions where either side is 'X'.
    """
    r_nt, r_aa = ref["nt"], ref["aa"]
    if len(q_nt) != len(r_nt):
        return {"status": "LENGTH_MISMATCH", "query_len": len(q_nt),
                "ref_len": len(r_nt)}
    if "-" in q_nt or "-" in r_nt:
        cols = [(a, b) for a, b in zip(q_nt, r_nt) if a != "-" and b != "-"]
        nt_cols = len(cols)
        nt_mm = sum(a != b for a, b in cols)
    else:
        nt_cols = len(q_nt)
        nt_mm = sum(map(ne, q_nt, r_nt))
    aa_cols = aa_mm = 0
    for a, b in zip(q_aa, r_aa):
        if a == "X" or b == "X":
            continue
        aa_cols += 1
        if a != b:
            aa_mm += 1
    epi = []
    for p in epitope_positions(serotype):
        if p <= len(q_aa) and p <= len(r_aa):
            a, b = q_aa[p - 1], r_aa[p - 1]
            if a != "X" and b != "X" and a != b:
                epi.append(p)
    return {"status": "OK", "nt_mismatch": nt_mm, "nt_columns": nt_cols,
            "aa_mismatch": aa_mm, "aa_columns": aa_cols,
            "epitope_mismatch_positions": epi}
