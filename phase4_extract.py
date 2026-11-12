#!/usr/bin/env python3
"""
PHASE 4, steps 1-2 -- prM-E extraction and the validation gate.

Extraction method
-----------------
The downloaded circulating genomes carry no usable prM/E annotation (and
several of the reference records carry none either: U87411, U87412, KU725663,
KU725664 and KU725665 have zero mat_peptide features). Rather than patching
coordinates per record, ONE uniform annotation-free method is applied to every
sequence, reference and circulating alike:

  1. find the polyprotein ORF (longest ORF over the three forward frames;
     the reverse complement is tried only if no forward ORF qualifies);
  2. align the first ~850 residues of that polyprotein to the same region of
     the serotype's RefSeq anchor polyprotein (protein-level, global);
  3. project the anchor's own prM and E boundaries through that alignment to
     get the query's prM and E coordinates;
  4. cut prM and E out of the nucleotide sequence at those coordinates.

Step 2 is what makes this robust to indels in the capsid/prM region: nothing
relies on a fixed offset.

Anchors, read from each RefSeq's own mat_peptide features (never from memory):

  serotype  anchor      CDS          prM            E              E length
  DENV-1    NC_001477   94-10273     436-934        934-2419       495 aa
  DENV-2    NC_001474   96-10272     438-936        936-2421       495 aa
  DENV-3    NC_001475   94-10267     436-934        934-2413       493 aa
  DENV-4    NC_002640   101-10265    440-938        938-2423       495 aa

NOTE ON THE GATE: the brief specifies "every extracted E must translate to
495 aa". That holds for DENV-1, -2 and -4, but the DENV-3 envelope is
493 aa / 1479 nt in the DENV-3 RefSeq's own annotation. The gate is therefore
applied per serotype against the anchor's length, and the DENV-3 value is
reported as a correction rather than silently forced to 495.

Usage:  python3 phase4_extract.py
Output: data/extracted/DENV{n}_E.fasta, DENV{n}_prME.fasta
        data/extracted/extraction_report.csv
"""

import csv
import os
import re
import sys
import time
import urllib.request

from Bio import Align, SeqIO
from Bio.Align import substitution_matrices
from Bio.Seq import Seq

GB_DIR = os.path.join("data", "genbank")
NV_DIR = os.path.join("data", "ncbi_virus")
OUT_DIR = os.path.join("data", "extracted")
REPORT = os.path.join(OUT_DIR, "extraction_report.csv")

ANCHORS = {"DENV-1": "NC_001477", "DENV-2": "NC_001474",
           "DENV-3": "NC_001475", "DENV-4": "NC_002640"}
FASTA_OF = {"DENV-1": "DENV1.fasta", "DENV-2": "DENV2.fasta",
            "DENV-3": "DENV3.fasta", "DENV-4": "DENV4.fasta"}

# Candidate reference sequences per serotype, carried through the same
# pipeline as the circulating genomes so distances are measured identically.
REFERENCES = {
    "DENV-1": ["AF180818", "AF180817", "KX239894", "AY145123", "NC_001477"],
    "DENV-2": ["U87412", "U87411", "KU725663", "KU725664", "NC_001474",
               "KX239895", "AY744149"],
    "DENV-3": ["KU725665", "KX239896", "AY656170", "AF349753", "NC_001475"],
    "DENV-4": ["U18429", "KX239897", "AF326827", "NC_002640"],
}

ALIGN_LEN = 850          # residues of polyprotein used for projection
MIN_ORF_AA = 3000        # a dengue polyprotein is ~3390 aa

# Identity scoring rather than BLOSUM62: translated genomes containing
# ambiguous bases yield 'X' residues, which are not in Biopython's BLOSUM62
# alphabet and make the aligner raise. The sequences being aligned here are
# same-serotype homologs at high identity and the alignment is only used to
# project boundary coordinates, so a match/mismatch scheme is sufficient and
# accepts any letter.
_aligner = Align.PairwiseAligner()
_aligner.match_score = 1.0
_aligner.mismatch_score = -1.0
_aligner.open_gap_score = -8.0
_aligner.extend_gap_score = -0.5
_aligner.mode = "global"


EFETCH = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
          "?db=nuccore&id={acc}&rettype=gb&retmode=text")


def ensure_genbank(acc):
    """Fetch a GenBank flatfile into GB_DIR if it is not already there.

    Phase 4 needs the four RefSeq anchors and every candidate reference. Those
    must be downloadable by this script so the pipeline runs end to end on a
    fresh clone, rather than depending on a file some earlier step happened to
    leave behind.
    """
    os.makedirs(GB_DIR, exist_ok=True)
    path = os.path.join(GB_DIR, f"{acc}.gb")
    if os.path.exists(path) and os.path.getsize(path) > 500:
        return path
    print(f"  [fetch] {acc}", file=sys.stderr, flush=True)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(EFETCH.format(acc=acc),
                                        timeout=120) as r:
                data = r.read()
            if len(data) < 200 or b"LOCUS" not in data[:2000]:
                raise ValueError("response is not a GenBank flatfile")
            with open(path, "wb") as fh:
                fh.write(data)
            time.sleep(1)
            return path
        except Exception as exc:  # noqa: BLE001
            if attempt == 3:
                print(f"  [fetch] FAILED {acc}: {exc}", file=sys.stderr)
                return None
            time.sleep(2 ** (attempt + 1))
    return None


def anchor_spec(acc):
    """prM/E/CDS coordinates from the anchor record's own annotation."""
    if ensure_genbank(acc) is None:
        sys.exit(f"anchor {acc} could not be fetched; cannot continue")
    rec = SeqIO.read(os.path.join(GB_DIR, f"{acc}.gb"), "genbank")
    cds = next(f for f in rec.features if f.type == "CDS")
    cs, ce = int(cds.location.start), int(cds.location.end)
    prm = e = None
    for f in rec.features:
        if f.type != "mat_peptide":
            continue
        prod = " ".join(f.qualifiers.get("product", [""])).lower()
        s, en = int(f.location.start), int(f.location.end)
        if "precursor prm" in prod or prod.strip().endswith("prm"):
            prm = (s, en)
        elif "envelope protein e" in prod or prod.strip() == "e":
            e = (s, en)
    if prm is None or e is None:
        sys.exit(f"anchor {acc}: prM or E mat_peptide not found")
    prot = str(rec.seq[cs:ce].translate())
    return {
        "acc": acc, "cds": (cs, ce),
        "prm_nt": prm, "e_nt": e,
        "prm_aa": ((prm[0] - cs) // 3, (prm[1] - cs) // 3),
        "e_aa": ((e[0] - cs) // 3, (e[1] - cs) // 3),
        "prot": prot,
        "e_len_aa": (e[1] - e[0]) // 3,
        "prme_len_aa": (e[1] - prm[0]) // 3,
        "e_start_res": prot[(e[0] - cs) // 3],
    }


def longest_orf(seq):
    """(frame_offset, protein, n_aa) for the longest M..stop ORF, forward."""
    best = (None, "", 0)
    s = str(seq).upper()
    for frame in range(3):
        prot = str(Seq(s[frame:len(s) - ((len(s) - frame) % 3)]).translate())
        for m in re.finditer(r"M[^*]*", prot):
            if len(m.group(0)) > best[2]:
                best = (frame + m.start() * 3, m.group(0), len(m.group(0)))
    return best


def project(query_prot, anchor, targets):
    """Map anchor protein positions to query positions via alignment.

    Returns {name: query_index} or None where the column is a gap in query.
    """
    a = anchor["prot"][:ALIGN_LEN]
    q = query_prot[:ALIGN_LEN]
    aln = _aligner.align(a, q)[0]
    # aln.aligned gives paired blocks [[(a0,a1),...],[(q0,q1),...]]
    ablocks, qblocks = aln.aligned
    out = {}
    for name, apos in targets.items():
        val = None
        for (a0, a1), (q0, q1) in zip(ablocks, qblocks):
            if a0 <= apos < a1:
                val = q0 + (apos - a0)
                break
            if apos < a0:           # falls in a gap before this block
                val = q0
                break
        out[name] = val
    return out, aln.score


def process(name, seq, anchor, sero, source):
    """Extract prM and E for one sequence; return a report row."""
    row = {
        "serotype": sero, "name": name, "source": source,
        "seq_len": len(seq), "orf_aa": 0, "method": "",
        "prm_nt_start": "", "prm_nt_end": "", "e_nt_start": "", "e_nt_end": "",
        "e_aa_len": "", "e_start_res": "", "internal_stop": "",
        "e_pass": False, "e_pass_brief": False, "prme_pass": False,
        "fail_reason": "", "fail_reason_brief": "",
        "E_nt": "", "prME_nt": "",
    }
    frame, prot, naa = longest_orf(seq)
    used = seq
    if naa < MIN_ORF_AA:
        rc = str(Seq(str(seq)).reverse_complement())
        f2, p2, n2 = longest_orf(rc)
        if n2 > naa:
            frame, prot, naa, used = f2, p2, n2, rc
            row["method"] = "ORF on reverse complement; "
    row["orf_aa"] = naa

    def route_a():
        """Candidate from the full-polyprotein route."""
        if naa < 500:
            return None
        targets = {"prm0": anchor["prm_aa"][0], "e0": anchor["e_aa"][0],
                   "e1": anchor["e_aa"][1] - 1}
        pos, score = project(prot, anchor, targets)
        if any(pos[k] is None for k in ("prm0", "e0", "e1")):
            return None
        return (frame + pos["prm0"] * 3, frame + pos["e0"] * 3,
                frame + (pos["e1"] + 1) * 3, used,
                f"route A: longest-ORF polyprotein ({naa} aa) + protein "
                f"projection onto {anchor['acc']} (score {score:.0f})",
                score)

    def route_b():
        # ---- route B: partial record (prM-E-only deposits, cDNA clones) ----
        # Several reference records are not whole genomes: the four CYD-TDV
        # deposits are ~1983 bp (exactly prM+E, 661 codons), U18429 is 1637 bp
        # (M through E), AF349753 is 2150 bp. Rejecting them on ORF length
        # would drop U18429, which is the TAK-003 DENV-4 reference actually
        # used in the literature. For these, each of the six reading frames is
        # translated in full (stops not truncating) and aligned to the
        # anchor's prM..E protein slice; the best-scoring frame is used and the
        # E boundaries are projected from that slice.
        """Candidate from the partial-record route."""
        slice_prot = anchor["prot"][anchor["prm_aa"][0]:anchor["e_aa"][1]]
        e0_in_slice = anchor["e_aa"][0] - anchor["prm_aa"][0]
        e1_in_slice = anchor["e_aa"][1] - anchor["prm_aa"][0] - 1
        fwd = str(seq)
        rev = str(Seq(fwd).reverse_complement())
        best = None
        for strand, s in (("+", fwd), ("-", rev)):
            for fr in range(3):
                trimmed = s[fr:len(s) - ((len(s) - fr) % 3)]
                if len(trimmed) < 300:
                    continue
                p = str(Seq(trimmed).translate())
                aln = _aligner.align(slice_prot, p)[0]
                if best is None or aln.score > best[0]:
                    best = (aln.score, strand, fr, p, s, aln)
        if best is None:
            return None
        score, strand, fr, p, s, aln = best
        ablocks, qblocks = aln.aligned
        mapped = {}
        for nm, apos in (("prm0", 0), ("e0", e0_in_slice), ("e1", e1_in_slice)):
            mapped[nm] = None
            for (a0, a1), (q0, q1) in zip(ablocks, qblocks):
                if a0 <= apos < a1:
                    mapped[nm] = q0 + (apos - a0)
                    break
                if apos < a0:
                    mapped[nm] = q0
                    break
        if any(mapped[k] is None for k in ("e0", "e1")):
            return None
        pm = mapped["prm0"] if mapped["prm0"] is not None else mapped["e0"]
        return (fr + pm * 3, fr + mapped["e0"] * 3,
                fr + (mapped["e1"] + 1) * 3, s,
                f"route B: partial record, best of 6 frames (strand "
                f"{strand}, frame {fr}) aligned to {anchor['acc']} prM-E "
                f"slice (score {score:.0f})", score)

    # Both routes are tried for every sequence and the candidate whose E has
    # the anchor's length is preferred, falling back to the higher-scoring
    # one. This removes any reliance on an ORF-length cutoff to decide the
    # method: a 15 kb cDNA-clone deposit (AY656170) has a truncated
    # polyprotein ORF yet still needs the full-polyprotein projection, while
    # the ~1983 bp prM-E-only deposits need the partial route.
    # Route B is only evaluated when route A does not already yield an E of
    # the anchor's length: it aligns 6 reading frames against the prM-E slice,
    # which is cheap for a ~2 kb deposit but costly for a 10.7 kb genome.
    def ok(c):
        return c is not None and (c[2] - c[1]) == anchor["e_len_aa"] * 3

    ca = route_a()
    cands = [ca] if ok(ca) else [c for c in (ca, route_b()) if c is not None]
    if not cands:
        row["fail_reason"] = (f"neither extraction route produced a prM/E "
                              f"boundary (longest ORF {naa} aa); UNCERTAIN")
        return row

    def good(c):
        a, b = c[1], c[2]
        return (b - a) == anchor["e_len_aa"] * 3

    cands.sort(key=lambda c: (good(c), c[5]), reverse=True)
    prm_s, e_s, e_e, used, meth, _ = cands[0]
    row["method"] += meth
    if len(cands) > 1:
        row["method"] += f" [chosen over {cands[1][4].split(':')[0]}]"
    row.update(prm_nt_start=prm_s, prm_nt_end=e_s,
               e_nt_start=e_s, e_nt_end=e_e)

    e_nt = used[e_s:e_e]
    prme_nt = used[prm_s:e_e]
    if len(e_nt) % 3:
        e_nt = e_nt[:len(e_nt) - len(e_nt) % 3]
    e_aa = str(Seq(str(e_nt)).translate())
    body = e_aa[:-1] if e_aa.endswith("*") else e_aa
    internal_stop = "*" in body

    row["e_aa_len"] = len(e_aa)
    row["e_start_res"] = e_aa[:1]
    row["internal_stop"] = internal_stop
    row["E_nt"] = str(e_nt)
    row["prME_nt"] = str(prme_nt)

    # The brief's gate: expected length, expected start residue, no internal
    # stop. Kept separate from the ambiguity filter below, which is an
    # addition of this pipeline's, not part of the brief.
    brief_reasons = []
    if len(e_aa) != anchor["e_len_aa"]:
        brief_reasons.append(f"E length {len(e_aa)} aa != anchor "
                             f"{anchor['e_len_aa']} aa")
    if internal_stop:
        brief_reasons.append("internal stop codon in E")
    if not e_aa.startswith("M"):
        brief_reasons.append(
            f"E does not start with Met (starts '{e_aa[:1]}')")

    # Added filter: ambiguous bases make a per-site mismatch proportion
    # unreliable, so such sequences are excluded from the distance work even
    # though they satisfy the brief's gate.
    amb_reasons = []
    nN = sum(str(e_nt).upper().count(c) for c in "NRYKMSWBDHV")
    if nN > len(e_nt) * 0.01:
        amb_reasons.append(f"{nN} ambiguous bases in E (>1%)")

    row["e_pass_brief"] = not brief_reasons
    row["e_pass"] = not (brief_reasons or amb_reasons)
    row["fail_reason"] = "; ".join(brief_reasons + amb_reasons)
    row["fail_reason_brief"] = "; ".join(brief_reasons)
    row["prme_pass"] = bool(row["e_pass"]
                            and len(prme_nt) == anchor["prme_len_aa"] * 3)
    return row


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    anchors = {s: anchor_spec(a) for s, a in ANCHORS.items()}

    print("Anchor coordinates, from each RefSeq's own mat_peptide features:")
    print(f"  {'serotype':<9}{'anchor':<11}{'prM (nt)':<16}{'E (nt)':<16}"
          f"{'E aa':>6}{'E start':>9}")
    for s, a in anchors.items():
        print(f"  {s:<9}{a['acc']:<11}"
              f"{str(a['prm_nt']):<16}{str(a['e_nt']):<16}"
              f"{a['e_len_aa']:>6}{a['e_start_res']:>9}")
    if anchors["DENV-3"]["e_len_aa"] != 495:
        print(f"\n  CORRECTION TO THE BRIEF: DENV-3 E is "
              f"{anchors['DENV-3']['e_len_aa']} aa "
              f"({anchors['DENV-3']['e_len_aa']*3} nt) in NC_001475's own "
              f"annotation, not 495 aa. The gate is applied per serotype.")

    rows = []
    for sero in ANCHORS:
        anchor = anchors[sero]
        print(f"\n[{sero}] extracting ...")

        # references, from their GenBank records
        for acc in REFERENCES[sero]:
            p = ensure_genbank(acc) or os.path.join(GB_DIR, f"{acc}.gb")
            if not os.path.exists(p):
                rows.append({"serotype": sero, "name": acc,
                             "source": "reference", "fail_reason":
                             "GenBank record not present locally",
                             "e_pass": False, "prme_pass": False})
                continue
            rec = SeqIO.read(p, "genbank")
            rows.append(process(acc, str(rec.seq), anchor, sero, "reference"))

        # circulating genomes, from the Phase 3 FASTA
        fa = os.path.join(NV_DIR, FASTA_OF[sero])
        n = 0
        if os.path.exists(fa):
            for rec in SeqIO.parse(fa, "fasta"):
                acc = rec.id.split()[0]
                rows.append(process(acc, str(rec.seq), anchor, sero,
                                    "circulating"))
                n += 1
        print(f"  references: {len(REFERENCES[sero])}  circulating: {n}")

    # ---- gate report ----
    print("\n" + "=" * 74)
    print("VALIDATION GATE -- E must translate to the anchor's length, start "
          "with Met,\nand contain no internal stop")
    print("=" * 74)
    print("\n  (a) THE BRIEF'S GATE: expected length, Met start, "
          "no internal stop")
    print(f"  {'serotype':<9}{'n':>6}{'pass':>7}{'fail':>6}{'pass rate':>11}")
    bp = bn = 0
    for sero in ANCHORS:
        sub = [r for r in rows if r["serotype"] == sero
               and r["source"] == "circulating"]
        p = sum(1 for r in sub if r.get("e_pass_brief"))
        bp += p; bn += len(sub)
        rate = 100 * p / len(sub) if sub else 0
        print(f"  {sero:<9}{len(sub):>6}{p:>7}{len(sub)-p:>6}{rate:>10.1f}%")
    brate = 100 * bp / bn if bn else 0
    print(f"  {'TOTAL':<9}{bn:>6}{bp:>7}{bn-bp:>6}{brate:>10.1f}%")
    print(f"  -> threshold 98%: "
          f"{'PASS' if brate >= 98 else 'BELOW THRESHOLD'}")

    print("\n  (b) PLUS THIS PIPELINE'S AMBIGUITY FILTER (<=1% ambiguous "
          "bases in E).\n      Sequences used for the distance work.")
    print(f"  {'serotype':<9}{'n':>6}{'pass':>7}{'fail':>6}{'pass rate':>11}")
    overall_pass = overall_n = 0
    for sero in ANCHORS:
        sub = [r for r in rows if r["serotype"] == sero
               and r["source"] == "circulating"]
        p = sum(1 for r in sub if r.get("e_pass"))
        overall_pass += p; overall_n += len(sub)
        rate = 100 * p / len(sub) if sub else 0
        print(f"  {sero:<9}{len(sub):>6}{p:>7}{len(sub)-p:>6}{rate:>10.1f}%")
    rate = 100 * overall_pass / overall_n if overall_n else 0
    print(f"  {'TOTAL':<9}{overall_n:>6}{overall_pass:>7}"
          f"{overall_n-overall_pass:>6}{rate:>10.1f}%")
    print(f"  -> threshold 98%: "
          f"{'PASS' if rate >= 98 else 'BELOW THRESHOLD'}")
    print("\n  Note: extraction here is ALREADY alignment-based for every\n"
          "  sequence (protein projection onto the serotype anchor), applied\n"
          "  uniformly, with no per-record coordinate patching. The brief's\n"
          "  remedy for a sub-98% rate is therefore already in force; a\n"
          "  shortfall under (b) reflects ambiguous bases in the deposited\n"
          "  sequences, which no change of extraction method can repair.")

    fails = {}
    for r in rows:
        if r["source"] == "circulating" and not r.get("e_pass"):
            key = re.sub(r"\d+", "N", str(r.get("fail_reason", "")))[:70]
            fails[key] = fails.get(key, 0) + 1
    if fails:
        print("\n  failure reasons (digits collapsed):")
        for k, v in sorted(fails.items(), key=lambda x: -x[1]):
            print(f"    {v:>5}  {k}")

    print("\n  reference sequences:")
    for r in rows:
        if r["source"] == "reference":
            print(f"    {r['serotype']} {r['name']:<11}"
                  f"E={str(r.get('e_aa_len','-')):>4} aa  "
                  f"start={r.get('e_start_res','-')}  "
                  f"{'PASS' if r.get('e_pass') else 'FAIL: ' + str(r.get('fail_reason',''))[:60]}")

    # ---- write FASTA + report ----
    for sero in ANCHORS:
        for region, col in (("E", "E_nt"), ("prME", "prME_nt")):
            path = os.path.join(OUT_DIR,
                                f"{sero.replace('-','')}_{region}.fasta")
            with open(path, "w") as fh:
                for r in rows:
                    if r["serotype"] != sero or not r.get("e_pass"):
                        continue
                    if region == "prME" and not r.get("prme_pass"):
                        continue
                    if not r.get(col):
                        continue
                    fh.write(f">{r['name']} {r['source']}\n{r[col]}\n")

    fields = [k for k in rows[0] if k not in ("E_nt", "prME_nt")]
    with open(REPORT, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(f"\n  per-sequence report -> {REPORT}")
    for f in sorted(os.listdir(OUT_DIR)):
        if f.endswith(".fasta"):
            p = os.path.join(OUT_DIR, f)
            n = sum(1 for line in open(p) if line.startswith(">"))
            print(f"    {f:<22}{n:>6} sequences")


if __name__ == "__main__":
    main()
