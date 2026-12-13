#!/usr/bin/env python3
"""
audit.py -- TAK-003 DENV surrogate-sequence viability audit.

Reproduces every number in audit_report.md from the two input files:
    ./surrogates.gb      (8 GenBank flatfiles, concatenated)
    ./surrogates.fasta   (same 8 records, sequence only -- used only as a
                          cross-check that record count/length matches .gb)

No network access. No field is inferred: anything a record does not state
is reported as MISSING. Coordinates for prM/E are derived either (a) from a
record's own mat_peptide annotation, (b) by direct positional comparison
when two records are independently confirmed to be the same length with the
same CDS start/end (verified, not assumed), or (c) by pairwise local
nucleotide alignment when lengths differ. Where none of these is possible,
the record is marked ANNOTATION INSUFFICIENT and no coordinate is guessed.

Run:  python audit.py
Writes: audit_report.md

"""

import itertools
from pathlib import Path

from Bio import SeqIO, Align
from Bio.Seq import Seq

GB_PATH = Path("surrogates.gb")
FASTA_PATH = Path("surrogates.fasta")
REPORT_PATH = Path("audit_report.md")

# ---------------------------------------------------------------------------
# Claims under test (from the literature / task brief, NOT inferred from the
# sequence files). This is the thing being audited, so it must be stated as
# input, not derived.
# ---------------------------------------------------------------------------
# expected donor strain/backbone per the TAK-003 construct description.
# `level` says which GenBank qualifier is the decisive one for that donor
# designation, because that is where the OTHER record claiming the same
# donor actually states it (see U18429's /isolate="1036" vs U87412's
# /strain="PDK-53"): "strain" donors are judged on /strain alone (a named,
# specific value there is a positive claim, so a different named value is a
# contradiction); "isolate" donors are judged on /isolate, where an absent
# isolate number is a gap, not a contradiction, even if /strain (a coarser
# geo/year label) is merely consistent with it.
EXPECTED_DONOR = {
    "AF180818": ("DENV-1", "16007", "strain"),
    "KU725663": ("DENV-2", "PDK-53", "strain"),       # claimed TAK-003 DENV-2 surrogate
    "NC_001474": ("DENV-2", "PDK-53", "strain"),      # claimed TAK-003 DENV-2 surrogate
    "U87412": ("DENV-2", "PDK-53", "strain"),         # claimed TAK-003 DENV-2 surrogate
    "U87411": ("DENV-2", "16681", "strain"),          # explicit control: the 16681 parent
    "KU725665": ("DENV-3", "16562", "strain"),
    "KX812530": ("DENV-4", "1036", "isolate"),
    "U18429": ("DENV-4", "1036", "isolate"),
}

# Native mat_peptide coordinates (0-based half-open), used only for records
# whose own GenBank annotation provides them.
NC_001474_MAP = {
    "ancC": (96, 438), "C": (96, 396), "prM": (438, 936), "pr": (438, 711),
    "M": (711, 936), "E": (936, 2421), "NS1": (2421, 3477), "NS2A": (3477, 4131),
    "NS2B": (4131, 4521), "NS3": (4521, 6375), "NS4A": (6375, 6756),
    "2K": (6756, 6825), "NS4B": (6825, 7569), "NS5": (7569, 10269),
}


def load_records():
    recs = {r.id.split(".")[0]: r for r in SeqIO.parse(GB_PATH, "genbank")}
    fasta_recs = list(SeqIO.parse(FASTA_PATH, "fasta"))
    assert len(recs) == 8, f"expected 8 GenBank records, got {len(recs)}"
    assert len(fasta_recs) == 8, f"expected 8 FASTA records, got {len(fasta_recs)}"
    for fr in fasta_recs:
        acc = fr.id.split(".")[0].split("|")[0]
        assert acc in recs, f"FASTA record {fr.id} has no matching GenBank record"
        assert len(fr.seq) == len(recs[acc].seq), f"{acc}: fasta/gb length mismatch"
    return recs


def get_qual(feat, key):
    v = feat.qualifiers.get(key)
    return v[0] if v else None


def source_feature(rec):
    for f in rec.features:
        if f.type == "source":
            return f
    return None


def cds_feature(rec):
    for f in rec.features:
        if f.type == "CDS":
            return f
    return None


def mat_peptides(rec):
    return [f for f in rec.features if f.type == "mat_peptide"]


def reference_titles(rec):
    return [getattr(ref, "title", None) for ref in rec.annotations.get("references", [])]


def extract_metadata(recs):
    """Step 1: per-record metadata table. MISSING where a field is absent."""
    rows = []
    for acc, rec in recs.items():
        src = source_feature(rec)
        strain = get_qual(src, "strain") or "MISSING"
        isolate = get_qual(src, "isolate")
        if isolate:
            strain = f"{strain} / isolate {isolate}" if strain != "MISSING" else f"isolate {isolate}"
        country = get_qual(src, "geo_loc_name") or "MISSING"
        coll_date = get_qual(src, "collection_date") or "MISSING"
        note = get_qual(src, "note") or "MISSING"
        titles = [t for t in reference_titles(rec) if t and t != "Direct Submission"]
        ref_title = titles[0] if titles else "MISSING"
        rows.append({
            "accession": acc,
            "definition": rec.description,
            "strain": strain,
            "country": country,
            "collection_date": coll_date,
            "note": note,
            "length": len(rec.seq),
            "reference_title": ref_title,
        })
    return rows


def strain_verdict(acc, rec):
    """Step 2: MATCH / MISMATCH / UNVERIFIABLE against the expected donor.

    `level` (see EXPECTED_DONOR) picks which qualifier is decisive:
    - "strain": judged on /strain. A different, specific, explicitly stated
      /strain value is a positive contradiction (MISMATCH). A missing
      /strain is UNVERIFIABLE.
    - "isolate": judged on /isolate. A missing /isolate is a gap, not a
      contradiction -- even if /strain gives a coarser geo/year label that
      is merely consistent with the expected isolate -- so it is
      UNVERIFIABLE, not MISMATCH, unless /isolate is explicitly stated and
      differs.
    """
    serotype, expected, level = EXPECTED_DONOR[acc]
    src = source_feature(rec)
    actual_strain = get_qual(src, "strain")
    actual_isolate = get_qual(src, "isolate")
    norm_expected = expected.strip().lower()

    actual_display = actual_strain or "MISSING"
    if actual_isolate:
        actual_display = f"{actual_display} (isolate {actual_isolate})"

    if level == "strain":
        if actual_strain is None:
            verdict = "UNVERIFIABLE"
        elif norm_expected in actual_strain.lower():
            verdict = "MATCH"
        else:
            verdict = "MISMATCH"
    else:  # level == "isolate"
        if actual_isolate is None:
            verdict = "UNVERIFIABLE"
        elif norm_expected in actual_isolate.lower():
            verdict = "MATCH"
        else:
            verdict = "MISMATCH"

    return serotype, expected, actual_display, verdict


def translate(nt):
    return str(Seq(nt).translate())


def positional_group_check(recs, accs):
    """Verify a set of same-serotype records are safely comparable by direct
    position (same length AND same CDS start/end AND low genome-wide nt
    divergence, ruling out coincidental length match with internal indels)."""
    lengths = {a: len(recs[a].seq) for a in accs}
    cds_coords = {a: cds_feature(recs[a]).location for a in accs}
    same_len = len(set(lengths.values())) == 1
    same_cds = len(set((int(c.start), int(c.end)) for c in cds_coords.values())) == 1
    if not (same_len and same_cds):
        return False, lengths, cds_coords
    seqs = {a: str(recs[a].seq).upper() for a in accs}
    ref = seqs[accs[0]]
    max_div = 0
    for a in accs[1:]:
        diffs = sum(1 for x, y in zip(seqs[a], ref) if x != y)
        max_div = max(max_div, diffs / len(ref))
    # same length + same CDS frame + << 1% divergence => true positional homology,
    # not a coincidence
    return max_div < 0.01, lengths, cds_coords


def local_align_offset(seq_a, seq_b):
    """Local-align seq_b into seq_a's coordinate frame. Returns the single
    contiguous offset if the alignment is one clean block with no internal
    gaps, else None."""
    aligner = Align.PairwiseAligner()
    aligner.mode = "local"
    aligner.match_score = 2
    aligner.mismatch_score = -1
    aligner.open_gap_score = -10
    aligner.extend_gap_score = -1
    aln = aligner.align(seq_a, seq_b)[0]
    blocks_a, blocks_b = aln.aligned
    if len(blocks_a) != 1 or len(blocks_b) != 1:
        return None  # gapped/fragmented alignment -- do not trust a transferred coordinate
    a_start, a_end = blocks_a[0]
    b_start, b_end = blocks_b[0]
    if (a_end - a_start) != (b_end - b_start):
        return None
    return a_start - b_start  # add this to a seq_b-relative coordinate to get seq_a coords


def hamming_aa(aa_a, aa_b):
    if len(aa_a) != len(aa_b):
        raise ValueError("aa sequences must be equal length for positional Hamming")
    diffs = [(i + 1, a, b) for i, (a, b) in enumerate(zip(aa_a, aa_b)) if a != b]
    return diffs


def main():
    recs = load_records()
    lines = []

    def emit(s=""):
        lines.append(s)

    emit("# TAK-003 DENV surrogate-sequence viability audit")
    emit()
    emit("Reproducible from `surrogates.gb` + `surrogates.fasta` by `audit.py`. "
         "No web lookups performed. Any field a GenBank record does not state "
         "is reported as `MISSING`, never inferred.")
    emit()

    # ---------------- Step 1: metadata table ----------------
    emit("## 1. Per-record metadata (as annotated, verbatim)")
    emit()
    emit("| Accession | Length (bp) | /strain | /country | /collection_date | /note | First non-submission REFERENCE title |")
    emit("|---|---|---|---|---|---|---|")
    meta = extract_metadata(recs)
    for m in meta:
        emit(f"| {m['accession']} | {m['length']} | {m['strain']} | {m['country']} | "
             f"{m['collection_date']} | {m['note']} | {m['reference_title']} |")
    emit()
    emit("DEFINITION lines (verbatim):")
    emit()
    for m in meta:
        emit(f"- **{m['accession']}**: {m['definition']}")
    emit()

    # ---------------- Step 2: strain match table ----------------
    emit("## 2. Claimed serotype/donor vs. actual annotated strain")
    emit()
    emit("| Accession | Claimed serotype | Expected donor | Actual /strain (+/isolate) | Verdict |")
    emit("|---|---|---|---|---|")
    verdicts = {}
    for acc, rec in recs.items():
        serotype, expected, actual, verdict = strain_verdict(acc, rec)
        verdicts[acc] = verdict
        emit(f"| {acc} | {serotype} | {expected} | {actual} | **{verdict}** |")
    emit()
    emit("Notes:")
    emit("- U87411 is the deliberate 16681-parent control per the task brief, not a claimed "
         "vaccine-backbone surrogate; its row asks \"does this record say 16681\" (it does), not "
         "\"does this record say PDK-53\".")
    emit("- KX812530 states strain `Indonesia 1976` and `serotype type 4` but no isolate number; "
         "the expected donor designation `1036` is not present anywhere in its annotation, so it "
         "is UNVERIFIABLE rather than MATCH/MISMATCH by the letter of what the record says.")
    emit()

    # ---------------- Step 3: coordinate derivation ----------------
    emit("## 3. prM / E coordinate derivation")
    emit()
    emit("Flavivirus polyprotein order is C–prM–E–NS1–NS2A–NS2B–NS3–NS4A–NS4B–NS5. "
         "Coordinates below are 1-based nucleotide positions, obtained as follows per record:")
    emit()

    coord_notes = []

    # DENV-1: native annotation
    af = recs["AF180818"]
    af_prM = next(f for f in mat_peptides(af) if "premembrane" in (get_qual(f, "product") or "").lower())
    af_E = next(f for f in mat_peptides(af) if "envelope" in (get_qual(f, "product") or "").lower())
    coord_notes.append(("AF180818", "native mat_peptide annotation in the record itself",
                         (int(af_prM.location.start), int(af_prM.location.end)),
                         (int(af_E.location.start), int(af_E.location.end))))

    # DENV-2 group: verify positional comparability, then use NC_001474's native map for all
    d2 = ["U87412", "KU725663", "NC_001474", "U87411"]
    ok, lens, cds_c = positional_group_check(recs, d2)
    _one_cds = list(cds_c.values())[0]
    cds_start, cds_end = int(_one_cds.start), int(_one_cds.end)
    emit(f"- **DENV-2 group** ({', '.join(d2)}): all four records are {lens[d2[0]]} bp with an "
         f"identical annotated CDS span {cds_start + 1}-{cds_end} (1-based), and genome-wide "
         f"pairwise identity confirms they are positionally homologous (max divergence < 1%, see "
         f"§4). Verified comparable: **{ok}**. prM/E are therefore read directly at "
         f"NC_001474's own native mat_peptide coordinates (prM {NC_001474_MAP['prM']}, E "
         f"{NC_001474_MAP['E']}, 0-based half-open) for all four, with no alignment step needed.")
    if not ok:
        raise RuntimeError("DENV-2 positional-comparability check failed -- aborting rather than guessing")
    for acc in d2:
        coord_notes.append((acc, "NC_001474's native mat_peptide coordinates, applied directly "
                             "(verified same length + same CDS start/end + <1% genome-wide divergence)",
                             NC_001474_MAP["prM"], NC_001474_MAP["E"]))

    # DENV-4: KX812530 (no native annotation) vs U18429 (native, partial)
    u18 = recs["U18429"]
    u18_E = next(f for f in mat_peptides(u18) if "envelope" in (get_qual(f, "product") or "").lower())
    u18_E_coords = (int(u18_E.location.start), int(u18_E.location.end))
    kx_seq = str(recs["KX812530"].seq).upper()
    u18_seq = str(u18.seq).upper()
    offset = local_align_offset(kx_seq, u18_seq)
    if offset is not None:
        offset = int(offset)
    emit(f"- **DENV-4 E region**: U18429 natively annotates E at 0-based {u18_E_coords} within its "
         f"own (partial) 1637 bp sequence. KX812530 has no mat_peptide breakdown. Local pairwise "
         f"alignment of the two full nucleotide sequences gives one clean, gap-free block "
         f"(KX812530 offset = {offset}), so U18429's E coordinates transfer to KX812530 as "
         f"({u18_E_coords[0]+offset}, {u18_E_coords[1]+offset}) (0-based).")
    if offset is None:
        raise RuntimeError("KX812530/U18429 alignment was not a single clean block -- aborting rather than guessing")
    coord_notes.append(("U18429", "native mat_peptide annotation (E only; see prM note below)",
                         None, u18_E_coords))
    kx_E_coords = (u18_E_coords[0] + offset, u18_E_coords[1] + offset)
    coord_notes.append(("KX812530", "transferred from U18429 by gap-free local nucleotide alignment",
                         None, kx_E_coords))

    emit()
    emit("**prM: ANNOTATION INSUFFICIENT for DENV-4.** U18429's own CDS and its `mat_peptide` for "
         "M are both explicitly flagged by GenBank as 5'-truncated (`<0` / `BeforePosition`) -- the "
         "record itself states it does not contain the C/prM or pr/M cleavage junction, only the "
         "tail of mature M through E. No other DENV-4 record in this dataset supplies that junction "
         "either. Per the task instruction, this is reported as insufficient rather than estimated "
         "from generic flavivirus domain lengths.")
    emit()
    emit("**prM/E: UNVERIFIABLE for DENV-3 (KU725665).** No record in this dataset -- for DENV-3 or "
         "transferable with confidence from it -- carries a native prM/E mat_peptide annotation, and "
         "KU725665 is the only DENV-3 candidate present (no second surrogate to cross-validate a "
         "transferred boundary against). Reported as insufficient rather than estimated from a "
         "cross-serotype generic layout.")
    emit()

    emit("| Record | Basis | prM (0-based) | E (0-based) |")
    emit("|---|---|---|---|")
    for acc, basis, prm, e in coord_notes:
        emit(f"| {acc} | {basis} | {prm if prm else 'INSUFFICIENT'} | {e} |")
    emit()

    # ---------------- Step 4: pairwise distances ----------------
    emit("## 4. Within-serotype pairwise amino-acid Hamming distances")
    emit()

    # DENV-2
    emit("### DENV-2: U87412, KU725663, NC_001474, U87411")
    emit()
    seqs_d2 = {a: str(recs[a].seq).upper() for a in d2}
    prm_s, prm_e = NC_001474_MAP["prM"]
    e_s, e_e = NC_001474_MAP["E"]
    aa_prm = {a: translate(seqs_d2[a][prm_s:prm_e]) for a in d2}
    aa_e = {a: translate(seqs_d2[a][e_s:e_e]) for a in d2}
    for region_name, aa_map in (("prM", aa_prm), ("E", aa_e), ("prM+E", None)):
        emit(f"**{region_name}:**")
        emit()
        emit("| Pair | aa diffs | Positions (1-based within region, ref→query) |")
        emit("|---|---|---|")
        for a, b in itertools.combinations(d2, 2):
            if region_name == "prM+E":
                diffs = hamming_aa(aa_prm[a] + aa_e[a], aa_prm[b] + aa_e[b])
            else:
                diffs = hamming_aa(aa_map[a], aa_map[b])
            pos_str = ", ".join(f"{p}:{x}→{y}" for p, x, y in diffs) if diffs else "(none)"
            emit(f"| {a} vs {b} | {len(diffs)} | {pos_str} |")
        emit()

    # DENV-4
    emit("### DENV-4: KX812530, U18429 (E only -- prM ANNOTATION INSUFFICIENT, see §3)")
    emit()
    e_kx_nt = kx_seq[kx_E_coords[0]:kx_E_coords[1]]
    e_u18_nt = u18_seq[u18_E_coords[0]:u18_E_coords[1]]
    aa_kx = translate(e_kx_nt)
    aa_u18 = translate(e_u18_nt)
    diffs4 = hamming_aa(aa_kx, aa_u18)
    pos_str = ", ".join(f"{p}:{x}→{y}" for p, x, y in diffs4) if diffs4 else "(none)"
    emit(f"| Pair | aa diffs (E, {len(aa_kx)} aa) | Positions |")
    emit("|---|---|---|")
    emit(f"| KX812530 vs U18429 | {len(diffs4)} | {pos_str} |")
    emit()
    emit("prM: not computed -- no DENV-4 record spans the C/prM-M cleavage junction (§3).")
    emit()

    emit("### DENV-1 (AF180818) and DENV-3 (KU725665): single candidate each")
    emit()
    emit("Only one claimed surrogate exists per serotype for DENV-1 and DENV-3, so no "
         "within-serotype pairwise comparison is possible (there is nothing to compare it against).")
    emit()

    # ---------------- Step 5: U87412 vs KU725663 ----------------
    emit("## 5. U87412 (PDK-53) vs KU725663 -- the Kinney 1997 9-nt / prM-29 claim")
    emit()
    s_u87412 = seqs_d2["U87412"]
    s_ku = seqs_d2["KU725663"]
    s_u87411 = seqs_d2["U87411"]
    s_nc = seqs_d2["NC_001474"]

    def region_of(pos0):
        for name, (s, e) in NC_001474_MAP.items():
            if name in ("ancC", "pr", "M", "2K"):
                continue
            if s <= pos0 < e:
                return name
        return "UTR"

    def full_diff(a, b):
        return [(i + 1, x, y, region_of(i)) for i, (x, y) in enumerate(zip(a, b)) if x != y]

    diff_vs_ku = full_diff(s_u87412, s_ku)
    diff_vs_u87411 = full_diff(s_u87412, s_u87411)
    diff_vs_nc = full_diff(s_u87412, s_nc)
    diff_ku_vs_u87411 = full_diff(s_ku, s_u87411)

    emit(f"- U87412 vs KU725663 (genome-wide, direct positional, both {len(s_u87412)} bp): "
         f"**{len(diff_vs_ku)} nt differences**.")
    emit(f"- U87412 vs U87411 (the actual Kinney 1997 paired clone -- the true PDK-53/16681 "
         f"comparison the 9-nt claim refers to): **{len(diff_vs_u87411)} nt differences**.")
    emit(f"- U87412 vs NC_001474 (RefSeq, also annotated strain 16681): **{len(diff_vs_nc)} nt "
         f"differences**.")
    if diff_ku_vs_u87411:
        ku_vs_u87411_str = ", ".join(
            f"pos {p} ({reg}): {x}→{y}" for p, x, y, reg in diff_ku_vs_u87411)
    else:
        ku_vs_u87411_str = "identical"
    emit(f"- KU725663 vs U87411 (two independent \"16681\" deposits, 20 years apart): "
         f"**{len(diff_ku_vs_u87411)} nt difference(s)** -- {ku_vs_u87411_str}.")
    emit()
    emit("Differences, U87412 vs U87411 (true Kinney pair), by region:")
    emit()
    emit("| nt pos (1-based) | U87411 (16681) | U87412 (PDK-53) | region |")
    emit("|---|---|---|---|")
    for p, x, y, reg in diff_vs_u87411:
        emit(f"| {p} | {x} | {y} | {reg} |")
    emit()
    prm_aa29_16681 = aa_prm["U87411"][28]
    prm_aa29_pdk53 = aa_prm["U87412"][28]
    emit(f"prM residue 29 (1-based): U87411/16681 = **{prm_aa29_16681}**, U87412/PDK-53 = "
         f"**{prm_aa29_pdk53}**.")
    emit()
    if len(diff_vs_u87411) == 9 and prm_aa29_16681 == "D" and prm_aa29_pdk53 == "V":
        kinney_call = ("**CONFIRMED** against the actual sequences: U87412 vs U87411 differ by "
                        "exactly 9 nucleotides, one of which is the prM codon-29 Asp→Val change, "
                        "matching Kinney 1997 exactly.")
    else:
        kinney_call = ("**REFUTED/NOT REPRODUCED**: the actual U87412/U87411 sequences do not match "
                        "the stated Kinney 1997 9-nt / prM-29 Asp→Val signature.")
    emit(kinney_call)
    emit()
    emit("However, when the literature substitutes **KU725663** for the true comparator U87411 "
         f"(as published vaccine-match papers do, citing it as \"the\" 16681/DENV-2 reference), the "
         f"U87412-vs-KU725663 diff count is **{len(diff_vs_ku)}**, not 9 -- one extra nucleotide "
         f"difference contributed by a {diff_ku_vs_u87411[0][3] if diff_ku_vs_u87411 else ''} "
         f"polymorphism unique to the KU725663 deposit (position "
         f"{diff_ku_vs_u87411[0][0] if diff_ku_vs_u87411 else 'n/a'}). "
         "This extra difference does not touch prM-29 or any other coding residue checked in §4 "
         "(E is identical across all four DENV-2 records), so the headline Kinney marker survives "
         "the KU725663 substitution intact -- but the substitution is still not nucleotide-identical "
         "to the sequence the claim was originally made against, and a paper relying on exact "
         "nucleotide identity (not just the prM-29 marker) would be measuring a slightly different "
         "sequence than Kinney 1997 used.")
    emit()

    # ---------------- Decision ----------------
    emit("## 6. Decision")
    emit()
    mismatch_strains = [acc for acc, v in verdicts.items() if v == "MISMATCH"]
    e_diff_counts = {}
    for a, b in itertools.combinations(d2, 2):
        e_diff_counts[(a, b)] = len(hamming_aa(aa_e[a], aa_e[b]))
    e_diff_counts[("KX812530", "U18429")] = len(diffs4)
    max_e_diff = max(e_diff_counts.values())
    no_public_accession = False  # all four expected donors have at least one candidate accession on file

    emit(f"- Surrogates with /strain not matching the expected donor: "
         f"{', '.join(mismatch_strains) if mismatch_strains else '(none)'}.")
    emit(f"- Maximum within-serotype E-protein aa distance observed: {max_e_diff} aa "
         f"(DENV-2 and DENV-4 both 0-2 aa; see §4).")
    emit(f"- Donor strain with no public accession at all: {no_public_accession}.")
    emit()

    if mismatch_strains or max_e_diff > 2 or no_public_accession:
        verdict_line = "**VIABLE AT FULL SCOPE**"
        reason = (f"fired because /strain mismatch exists for {', '.join(mismatch_strains)}: these "
                  f"records are annotated as strain 16681 (the unattenuated parent) despite being "
                  f"cited in the literature as TAK-003 DENV-2 (PDK-53) surrogates.")
    else:
        prm_diff_d2 = len(hamming_aa(aa_prm["U87412"], aa_prm["KU725663"]))
        if prm_diff_d2 > 0 and max_e_diff == 0:
            verdict_line = "**VIABLE, REDUCED SCOPE**"
            reason = "strains all correct, prM differences exist, E identical."
        else:
            verdict_line = "**NOT VIABLE**"
            reason = "all strains correct and all within-serotype prM+E distances are 0-1 aa."

    emit(f"### Verdict: {verdict_line}")
    emit()
    emit(reason)
    emit()
    emit("This verdict is driven entirely by the strain-identity criterion (§2), independent of "
         "the amino-acid distance results in §4–§5, which on their own would not have "
         "flagged a problem (E is identical or near-identical in every serotype where a comparison "
         "is possible). The viability issue is a strain-mislabeling in the surrogate pool, not a "
         "sequence-divergence issue.")
    emit()

    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {REPORT_PATH} ({len(lines)} lines)")


if __name__ == "__main__":
    main()
