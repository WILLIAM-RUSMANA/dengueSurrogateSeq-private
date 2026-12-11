#!/usr/bin/env python3
"""
M7 -- IEDB dengue E-protein epitopes, and the epitope overlay redone with them.

Source: the IEDB public query API (https://query-api.iedb.org, PostgREST,
table epitope_search). No credentials. All epitopes whose source organism is
NCBITaxon:12637 (Dengue virus; the API's own organism index includes the four
serotype taxa) are downloaded. Nothing is recalled from memory; every output
row carries IEDB's own epitope id, assay/reference ids, PubMed ids, the antigen
accession and start/end exactly as IEDB gives them, and the epitope text
(structure_descriptions) verbatim.

WHY THE E FILTER IS NOT THE PARENT-ANTIGEN FIELD: IEDB's
parent_source_antigen_names maps 13,816 of 13,934 dengue epitopes to "RNA-
directed RNA polymerase (UniProt:O09234)" whatever protein they are in, so it
cannot identify E. The filter below uses the curated source antigen instead.

E FILTER (pre-declared): keep an epitope iff ANY of its curated source
antigens (a) is named /envelope|e protein/i, or (b) is a polyprotein (name
contains "polyprotein") whose IEDB start..end lies inside polyprotein
residues 280..775 -- the widest E span over the four RefSeq anchors
(DENV-1/-2/-3 281..775/773, DENV-4 280..774; anchors from phase4_extract).
Epitopes straddling a boundary are not E-only and are dropped.

PRE-DECLARED RULES (fixed before any overlay was computed)
 1. Positions are E-protein 1-based positions, the numbering Phase 4 used
    (E-52 etc., first residue of the RefSeq-anchored E = 1). IEDB's own
    start/end are polyprotein or antigen-specific numbering and are recorded
    verbatim but NOT used to place the epitope.
 2. A linear peptide is PLACED by locating its text in the translated E of the
    TAK-003 reference of each serotype named in its source-organism list
    (all four if only the genus-level taxon 12637 is given):
      exact   : the peptide occurs exactly once (or at one position) in that E
      approx  : no exact match; the unique best ungapped placement with
                <= 2 mismatches (ties -> not placed)
      none    : otherwise -- recorded, not placed, not guessed
    The reference used is the TAK-003 reference of Phase 4
    (AF180818, U87412, KU725665, U18429; read from data/extracted/*_E.fasta).
 3. Non-linear epitopes (discontinuous residues etc.) are written to the
    table with their IEDB text and are PLACED ONLY if every residue token has
    the form <letter><number> and the letter matches the TAK-003 reference E
    at that number for a serotype in the epitope's organism list; otherwise
    'numbering unverified' and they are excluded from the overlay.
 4. A position "differs" iff >= 1 circulating sequence (the Phase 4
    circulating set, data/extracted) carries a residue other than the TAK-003
    reference residue there. The fraction is reported next to it. No
    frequency cut-off is applied, so none can be adjusted.
 5. The 10 corpus-derived positions in
    data/distances/engineered_and_epitopes.csv are classed CONFIRMED (>= 1
    placed IEDB epitope of that serotype covers the position) or NOT IN IEDB
    (none does). Positions covered by IEDB that are not among the 10 are
    "new"; each new position is reported with whether it differs (rule 4).
 6. The AF180818/AF180817 constraint: E-130, 203, 204, 225, 477 are the five
    E amino-acid differences between the TAK-003 DENV-1 reference actually
    used and the wild-type donor record. The script reports, for each, which
    placed DENV-1 IEDB epitopes cover it. An empty set means the overlap with
    epitope positions remains empty; a non-empty set is reported as such.
    Either way this does NOT show that epitope-level mismatch estimates are
    compromised: coverage by an IEDB epitope says a residue lies inside a
    peptide that was assayed, not that the estimate is wrong.

Usage:  python3 m7_iedb_overlay.py
Output: data/epitopes_iedb.csv            one row per epitope (all placed or not)
        data/epitopes_iedb_overlay.csv    per serotype x position overlay
"""

import csv
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

import requests
from Bio import SeqIO
from Bio.Seq import Seq

API = "https://query-api.iedb.org/epitope_search"
EX = os.path.join("data", "extracted")
DIST = os.path.join("data", "distances")
OUT_EPI = os.path.join("data", "epitopes_iedb.csv")
OUT_OVL = os.path.join("data", "epitopes_iedb_overlay.csv")
CACHE = os.environ.get("IEDB_CACHE", "")      # optional local JSON cache

TAK003 = {"DENV-1": "AF180818", "DENV-2": "U87412", "DENV-3": "KU725665",
          "DENV-4": "U18429"}
TAXON = {"NCBITaxon:11053": "DENV-1", "NCBITaxon:11060": "DENV-2",
         "NCBITaxon:11069": "DENV-3", "NCBITaxon:11070": "DENV-4"}
DONOR_DIFF_DENV1 = [130, 203, 204, 225, 477]
SELECT = ("structure_id,structure_iri,structure_type,structure_descriptions,"
          "linear_sequence,curated_source_antigens,parent_source_antigen_names,"
          "source_organism_iris,source_organism_names,assay_names,tcell_ids,"
          "bcell_ids,mhc_allele_names,pubmed_ids,reference_titles,"
          "reference_ids,iedb_assay_ids,epitope_structures_defined")
MAX_MISMATCH = 2


def fetch_all():
    if CACHE and os.path.exists(CACHE):
        return json.load(open(CACHE))
    rows, off = [], 0
    while True:
        time.sleep(0.4)
        r = requests.get(API, params={
            "source_organism_iri_search": "cs.{NCBITaxon:12637}",
            "select": SELECT, "order": "structure_id", "limit": 1000,
            "offset": off}, timeout=180)
        r.raise_for_status()
        j = r.json()
        rows += j
        if len(j) < 1000:
            break
        off += 1000
    return rows


def prot(nt):
    s = nt.replace("-", "").upper()
    return str(Seq(s[:len(s) - len(s) % 3]).translate())


def load_e():
    refs, circ = {}, {}
    for sero, acc in TAK003.items():
        path = os.path.join(EX, sero.replace("-", "") + "_E.fasta")
        c = []
        for rec in SeqIO.parse(path, "fasta"):
            if rec.id == acc and "reference" in rec.description:
                refs[sero] = prot(str(rec.seq))
            elif "circulating" in rec.description:
                c.append(prot(str(rec.seq)))
        circ[sero] = c
    return refs, circ


def place_linear(pep, ref):
    pep = pep.upper()
    L = len(pep)
    hits = [m.start() for m in re.finditer(f"(?={re.escape(pep)})", ref)]
    if hits:
        return "exact", hits[0] + 1, hits[0] + L, 0, len(hits)
    best, tie = None, False
    for i in range(0, len(ref) - L + 1):
        mm = sum(a != b for a, b in zip(pep, ref[i:i + L]))
        if mm <= MAX_MISMATCH:
            if best is None or mm < best[0]:
                best, tie = (mm, i), False
            elif mm == best[0]:
                tie = True
    if best and not tie:
        return "approx", best[1] + 1, best[1] + L, best[0], 1
    return "none", "", "", "", 0


def main():
    rows = fetch_all()
    print(f"IEDB dengue-organism epitopes downloaded: {len(rows)}")
    def is_e(r):
        for a in r.get("curated_source_antigens") or []:
            nm = (a.get("name") or "")
            if re.search(r"envelope|e protein", nm, re.I):
                return True
            st, en = a.get("starting_position"), a.get("ending_position")
            if ("polyprotein" in nm.lower() and st and en
                    and 280 <= st and en <= 775):
                return True
        return False

    e_rows = [r for r in rows if is_e(r)]
    print(f"classified as E by the pre-declared filter: {len(e_rows)}")
    print("structure types:", dict(Counter(r["structure_type"]
                                           for r in e_rows)))
    refs, circ = load_e()
    for s, p in refs.items():
        print(f"  {s} reference {TAK003[s]}: E = {len(p)} aa, "
              f"{len(circ[s])} circulating")

    out, cover = [], defaultdict(lambda: defaultdict(set))
    for r in e_rows:
        sero = [TAXON[i] for i in (r.get("source_organism_iris") or [])
                if i in TAXON] or sorted(TAK003)
        desc = "; ".join(r.get("structure_descriptions") or [])
        ants = " | ".join(
            f"{a.get('accession')} {a.get('name')} "
            f"{a.get('starting_position')}-{a.get('ending_position')}"
            for a in (r.get("curated_source_antigens") or []))
        base = {
            "iedb_epitope_id": r["structure_id"],
            "structure_type": r["structure_type"],
            "epitope_text_verbatim": desc,
            "iedb_antigen_and_position_verbatim": ants,
            "source_organisms": "; ".join(r.get("source_organism_names")
                                          or []),
            "assays": "; ".join(sorted(set(r.get("assay_names") or []))),
            "t_cell_assays": len(r.get("tcell_ids") or []),
            "b_cell_assays": len(r.get("bcell_ids") or []),
            "mhc_alleles": "; ".join(r.get("mhc_allele_names") or []),
            "iedb_reference_ids": ";".join(map(str, r.get("reference_ids")
                                               or [])),
            "source_pubmed_ids": ";".join(r.get("pubmed_ids") or []),
            "source_reference_titles": " || ".join(
                r.get("reference_titles") or []),
            "iedb_assay_ids": ";".join(map(str, r.get("iedb_assay_ids")
                                           or [])),
        }
        placed_any = False
        if r["structure_type"] == "Linear peptide" and r.get("linear_sequence"):
            for s in sero:
                mt, a, b, mm, n = place_linear(r["linear_sequence"], refs[s])
                out.append({**base, "placed_in_serotype": s,
                            "match_type": mt, "e_start": a, "e_end": b,
                            "mismatches_vs_tak003_ref": mm,
                            "placements_found": n})
                if mt != "none":
                    placed_any = True
                    for pos in range(a, b + 1):
                        cover[s][pos].add(r["structure_id"])
        else:
            toks = re.findall(r"([A-Z])(\d+)", desc)
            ok_s = None
            if toks and len(toks) == len(re.split(r"[,;\s]+", desc.strip())):
                for s in sero:
                    if all(int(n) <= len(refs[s]) and refs[s][int(n) - 1] == l
                           for l, n in toks):
                        ok_s = s
                        break
            if ok_s:
                for l, n in toks:
                    cover[ok_s][int(n)].add(r["structure_id"])
                out.append({**base, "placed_in_serotype": ok_s,
                            "match_type": "residue-list verified",
                            "e_start": min(int(n) for _, n in toks),
                            "e_end": max(int(n) for _, n in toks),
                            "mismatches_vs_tak003_ref": 0,
                            "placements_found": 1})
            else:
                out.append({**base, "placed_in_serotype": "",
                            "match_type": "numbering unverified",
                            "e_start": "", "e_end": "",
                            "mismatches_vs_tak003_ref": "",
                            "placements_found": 0})
    fields = list(out[0].keys())
    with open(OUT_EPI, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(out)
    mt = Counter(o["match_type"] for o in out)
    print(f"\nepitope x serotype rows: {len(out)}  match types: {dict(mt)}")
    print(f"distinct epitope ids: {len({o['iedb_epitope_id'] for o in out})}; "
          f"placed in >=1 serotype: "
          f"{len({o['iedb_epitope_id'] for o in out if o['match_type'] in ('exact','approx','residue-list verified')})}")

    # ---- overlay -------------------------------------------------------
    corpus = []
    for r in csv.DictReader(open(os.path.join(DIST,
                            "engineered_and_epitopes.csv"), newline="")):
        if r["construct"].startswith("epitope"):
            corpus.append((r["serotype"], int(r["position"].split("-")[1]),
                           r["construct"], r["circulating_differing"],
                           r["circulating_compared"]))
    ovl = []
    for s in sorted(TAK003):
        ref, cs = refs[s], circ[s]
        for pos in range(1, len(ref) + 1):
            d = sum(1 for c in cs if len(c) >= pos and c[pos - 1] != ref[pos - 1])
            tot = sum(1 for c in cs if len(c) >= pos)
            ids = sorted(cover[s].get(pos, ()))
            ovl.append({"serotype": s, "e_position": pos,
                        "reference": TAK003[s], "reference_residue":
                        ref[pos - 1], "circulating_compared": tot,
                        "circulating_differing": d,
                        "fraction_differing": f"{d / tot:.4f}" if tot else "",
                        "differs": d > 0, "n_iedb_epitopes": len(ids),
                        "iedb_epitope_ids": ";".join(map(str, ids[:50]))})
    with open(OUT_OVL, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(ovl[0].keys()))
        w.writeheader()
        w.writerows(ovl)
    byk = {(o["serotype"], o["e_position"]): o for o in ovl}

    print("\n=== the 10 corpus-derived positions ===")
    conf = 0
    corpus_keys = set()
    for s, pos, con, dd, tt in corpus:
        o = byk[(s, pos)]
        corpus_keys.add((s, pos))
        status = "CONFIRMED" if o["n_iedb_epitopes"] else "NOT IN IEDB"
        conf += status == "CONFIRMED"
        parity = (f"{o['circulating_differing']}/{o['circulating_compared']}"
                  f" vs committed {dd}/{tt}")
        print(f"  {s} E-{pos} ref {o['reference_residue']}  {status:<12} "
              f"({o['n_iedb_epitopes']} IEDB epitopes)  differ {parity}  "
              f"[{con}]")
    print(f"  confirmed {conf} / {len(corpus)}")

    print("\n=== IEDB-covered positions not among the 10 ===")
    for s in sorted(TAK003):
        cov = [o for o in ovl if o["serotype"] == s and o["n_iedb_epitopes"]]
        new = [o for o in cov if (s, o["e_position"]) not in corpus_keys]
        newdiff = [o for o in new if o["differs"]]
        n_all_diff = sum(1 for o in ovl if o["serotype"] == s and o["differs"])
        print(f"  {s}: {len(ovl) and len([o for o in ovl if o['serotype']==s])} "
              f"E positions; covered by IEDB: {len(cov)}; new (not corpus): "
              f"{len(new)}; new AND differing from {TAK003[s]}: "
              f"{len(newdiff)} (differing positions overall: {n_all_diff})")

    print("\n=== constraint: AF180818 vs AF180817 differing E positions ===")
    for pos in DONOR_DIFF_DENV1:
        o = byk[("DENV-1", pos)]
        print(f"  DENV-1 E-{pos}: AF180818 residue {o['reference_residue']}; "
              f"IEDB DENV-1 epitopes covering: {o['n_iedb_epitopes']} "
              f"{o['iedb_epitope_ids'][:120]}")
    n_cov = sum(byk[("DENV-1", p)]["n_iedb_epitopes"] > 0
                for p in DONOR_DIFF_DENV1)
    print(f"  -> overlap with IEDB DENV-1 epitope coverage: "
          f"{n_cov} of 5 positions "
          f"({'EMPTY' if n_cov == 0 else 'NOT EMPTY'})")
    print(f"\nwrote {OUT_EPI}, {OUT_OVL}")


if __name__ == "__main__":
    sys.exit(main())
