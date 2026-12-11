"""Pure scientific functions. No I/O, no clocks, no randomness.

Everything here must give the same answer on every worker and on every run:
the distributed system is only correct if it does not change these outputs.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
from operator import ne

from Bio import Align, SeqIO
from Bio.Data import CodonTable
from Bio.Seq import Seq

from .config import (ANCHORS, DONORS, ENGINEERED_E, PASSAGE_RE, PROPAGATION_RE,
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


# --------------------------------------------------------- v2 align & extract
_TLS = threading.local()
_EXTRACT_ALIGN_LEN = 850
_MIN_ORF_AA = 3000


def _nt_aligner() -> Align.PairwiseAligner:
    al = getattr(_TLS, "nt_aligner", None)
    if al is None:
        al = Align.PairwiseAligner()
        al.mode = "global"
        al.match_score = 1.0
        al.mismatch_score = -1.0
        al.open_gap_score = -6.0
        al.extend_gap_score = -0.5
        _TLS.nt_aligner = al
    return al


def _prot_aligner() -> Align.PairwiseAligner:
    al = getattr(_TLS, "prot_aligner", None)
    if al is None:
        al = Align.PairwiseAligner()
        al.mode = "global"
        al.match_score = 1.0
        al.mismatch_score = -1.0
        al.open_gap_score = -8.0
        al.extend_gap_score = -0.5
        _TLS.prot_aligner = al
    return al


def detect_aligner(preferred: str = "auto") -> tuple[str, str]:
    """Detect the available alignment backend -> (kind, version_tag)."""
    if preferred in ("auto", "mafft"):
        exe = shutil.which("mafft")
        if exe:
            try:
                proc = subprocess.run(
                    [exe, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                raw = (proc.stdout or "") + " " + (proc.stderr or "")
                m = re.search(r"v?(\d+(?:\.\d+)+)", raw)
                ver = m.group(1) if m else (raw.strip().split()[0] if raw.strip() else "unknown")
                return ("mafft", f"mafft-{ver}")
            except (OSError, subprocess.SubprocessError):
                pass
    return ("biopython_pairwise", "biopython-pairwise-1")


def _parse_fasta_str(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    name: str | None = None
    buf: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(">"):
            if name is not None:
                out[name] = "".join(buf).upper()
            name = line[1:].split(None, 1)[0]
            buf = []
        else:
            buf.append(line)
    if name is not None:
        out[name] = "".join(buf).upper()
    return out


def _write_fasta(path: str, seqs: dict[str, str], keys: list[str] | None = None) -> None:
    order = keys if keys is not None else list(seqs.keys())
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for k in order:
            fh.write(f">{k}\n{seqs[k].upper()}\n")


def _project_query_to_anchor(anchor_seq: str, query_seq: str,
                             aligner: Align.PairwiseAligner) -> str:
    """Global pairwise alignment projected onto non-gap columns of anchor."""
    anchor_upper = anchor_seq.upper()
    query_clean = query_seq.upper().replace("-", "")
    if "-" in anchor_upper:
        non_gap_idx = [i for i, c in enumerate(anchor_upper) if c != "-"]
        anchor_ungapped = "".join(anchor_upper[i] for i in non_gap_idx)
    else:
        non_gap_idx = None
        anchor_ungapped = anchor_upper

    if query_clean == anchor_ungapped:
        return anchor_upper

    aln = aligner.align(anchor_ungapped, query_clean)[0]
    ablocks, qblocks = aln.aligned
    out = ["-"] * len(anchor_upper)
    if non_gap_idx is None:
        for (a0, a1), (q0, q1) in zip(ablocks, qblocks):
            span = a1 - a0
            out[a0:a1] = list(query_clean[q0:q0 + span])
    else:
        for (a0, a1), (q0, q1) in zip(ablocks, qblocks):
            for off in range(a1 - a0):
                out[non_gap_idx[a0 + off]] = query_clean[q0 + off]
    return "".join(out)


def align_batch_keeplength(
    serotype: str,
    ref_seqs: dict[str, str],
    query_seqs: dict[str, str],
    aligner: str = "auto",
    per_sequence: bool = False,
) -> dict[str, str]:
    """Align query sequences onto the serotype reference frame with --keeplength semantics.

    Uses ANCHORS[serotype] as the serotype anchor (falling back to sorted(ref_seqs)[0]
    if absent). Under `biopython_pairwise`, each query aligns independently to the fixed
    anchor so output is strictly deterministic and batch-invariant.
    """
    if not query_seqs:
        return {}
    if not ref_seqs:
        raise ValueError(f"ref_seqs must be non-empty for serotype {serotype!r}")

    anchor_id = ANCHORS.get(serotype)
    if anchor_id not in ref_seqs:
        anchor_id = sorted(ref_seqs)[0]

    aligner_kind, _ = detect_aligner(aligner)

    if aligner_kind == "mafft":
        exe = shutil.which("mafft")
        if not exe:
            raise RuntimeError("mafft requested but not found on PATH")
        ref_keys = sorted(ref_seqs)
        with tempfile.TemporaryDirectory() as tmpdir:
            ref_path = os.path.join(tmpdir, "refs.fasta")
            _write_fasta(ref_path, ref_seqs, keys=ref_keys)
            aligned: dict[str, str] = {}
            if per_sequence:
                q_path = os.path.join(tmpdir, "query.fasta")
                for qid, qseq in query_seqs.items():
                    _write_fasta(q_path, {qid: qseq.upper().replace("-", "")})
                    proc = subprocess.run(
                        [exe, "--addfragments", q_path, "--keeplength",
                         "--thread", "1", "--quiet", ref_path],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if proc.returncode != 0:
                        raise RuntimeError(
                            f"mafft failed ({proc.returncode}): {proc.stderr[:400]}")
                    parsed = _parse_fasta_str(proc.stdout)
                    aligned[qid] = parsed[qid]
            else:
                q_path = os.path.join(tmpdir, "queries.fasta")
                clean_q = {k: v.upper().replace("-", "") for k, v in query_seqs.items()}
                _write_fasta(q_path, clean_q)
                proc = subprocess.run(
                    [exe, "--addfragments", q_path, "--keeplength",
                     "--thread", "1", "--quiet", ref_path],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"mafft failed ({proc.returncode}): {proc.stderr[:400]}")
                parsed = _parse_fasta_str(proc.stdout)
                for qid in query_seqs:
                    aligned[qid] = parsed[qid]
            return aligned

    # biopython_pairwise: independent global alignment of each query onto fixed anchor
    anchor_seq = ref_seqs[anchor_id]
    pw = _nt_aligner()
    return {
        qid: _project_query_to_anchor(anchor_seq, qseq, pw)
        for qid, qseq in query_seqs.items()
    }


def _longest_orf(seq: str) -> tuple[int | None, str, int]:
    """(frame_offset, protein, n_aa) for the longest M..stop ORF, forward."""
    best: tuple[int | None, str, int] = (None, "", 0)
    s = seq.upper()
    for frame in range(3):
        trimmed = s[frame:len(s) - ((len(s) - frame) % 3)]
        if not trimmed:
            continue
        prot = str(Seq(trimmed).translate())
        for m in re.finditer(r"M[^*]*", prot):
            n = len(m.group(0))
            if n > best[2]:
                best = (frame + m.start() * 3, m.group(0), n)
    return best


def _project_aa_coords(
    anchor_slice: str,
    query_prot: str,
    targets: dict[str, int],
    aligner: Align.PairwiseAligner,
) -> tuple[dict[str, int | None], float]:
    aln = aligner.align(anchor_slice, query_prot)[0]
    ablocks, qblocks = aln.aligned
    out: dict[str, int | None] = {}
    for name, apos in targets.items():
        val: int | None = None
        for (a0, a1), (q0, q1) in zip(ablocks, qblocks):
            if a0 <= apos < a1:
                val = q0 + (apos - a0)
                break
            if apos < a0:
                val = q0
                break
        out[name] = val
    return out, float(aln.score)


def extract_e_from_genome(
    seq_nt: str,
    anchor_prot: str,
    prm_aa: tuple[int, int],
    e_aa: tuple[int, int],
) -> dict:
    """Pure annotation-free prM/E extraction ported from phase4_extract.py.

    1. Finds longest forward polyprotein ORF (or reverse complement if <3000 aa).
    2. Projects anchor prM/E protein coordinates through global protein alignment.
    3. Falls back to 6-frame partial-record projection if Route A does not match
       the anchor's E length.
    4. Applies the Phase 4 validation gate (expected E length, Met start, no
       internal stop, <=1% ambiguous bases).
    """
    seq = str(seq_nt).upper().replace("-", "")
    e_len_aa = e_aa[1] - e_aa[0]
    prme_len_aa = e_aa[1] - prm_aa[0]
    aligner = _prot_aligner()

    result: dict = {
        "status": "FAIL",
        "seq_len": len(seq),
        "orf_aa": 0,
        "method": "",
        "prm_nt_start": None,
        "prm_nt_end": None,
        "e_nt_start": None,
        "e_nt_end": None,
        "e_aa_len": 0,
        "e_start_res": "",
        "internal_stop": False,
        "e_pass_brief": False,
        "e_pass": False,
        "prme_pass": False,
        "fail_reason": "",
        "fail_reason_brief": "",
        "e_nt": "",
        "prme_nt": "",
        "e_aa": "",
    }

    frame, prot, naa = _longest_orf(seq)
    used = seq
    if naa < _MIN_ORF_AA:
        rc = str(Seq(seq).reverse_complement())
        f2, p2, n2 = _longest_orf(rc)
        if n2 > naa:
            frame, prot, naa, used = f2, p2, n2, rc
            result["method"] = "ORF on reverse complement; "
    result["orf_aa"] = naa

    def route_a():
        if frame is None or naa < 500:
            return None
        targets = {"prm0": prm_aa[0], "e0": e_aa[0], "e1": e_aa[1] - 1}
        pos, score = _project_aa_coords(
            anchor_prot[:_EXTRACT_ALIGN_LEN],
            prot[:_EXTRACT_ALIGN_LEN],
            targets,
            aligner,
        )
        if any(pos[k] is None for k in ("prm0", "e0", "e1")):
            return None
        return (
            frame + pos["prm0"] * 3,
            frame + pos["e0"] * 3,
            frame + (pos["e1"] + 1) * 3,
            used,
            f"route A: longest-ORF polyprotein ({naa} aa) + protein projection (score {score:.0f})",
            score,
        )

    def route_b():
        slice_prot = anchor_prot[prm_aa[0]:e_aa[1]]
        e0_in_slice = e_aa[0] - prm_aa[0]
        e1_in_slice = e_aa[1] - prm_aa[0] - 1
        fwd = seq
        rev = str(Seq(fwd).reverse_complement())
        best = None
        for strand, s in (("+", fwd), ("-", rev)):
            for fr in range(3):
                trimmed = s[fr:len(s) - ((len(s) - fr) % 3)]
                if len(trimmed) < 300:
                    continue
                p = str(Seq(trimmed).translate())
                aln = aligner.align(slice_prot, p)[0]
                if best is None or aln.score > best[0]:
                    best = (float(aln.score), strand, fr, p, s, aln)
        if best is None:
            return None
        score, strand, fr, _p, s, aln = best
        ablocks, qblocks = aln.aligned
        mapped: dict[str, int | None] = {}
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
        return (
            fr + pm * 3,
            fr + mapped["e0"] * 3,
            fr + (mapped["e1"] + 1) * 3,
            s,
            f"route B: partial record, best of 6 frames (strand {strand}, frame {fr}, score {score:.0f})",
            score,
        )

    def good(cand) -> bool:
        return cand is not None and (cand[2] - cand[1]) == e_len_aa * 3

    ca = route_a()
    cands = [ca] if good(ca) else [c for c in (ca, route_b()) if c is not None]
    if not cands:
        result["fail_reason"] = (
            f"neither extraction route produced a prM/E boundary (longest ORF {naa} aa); UNCERTAIN"
        )
        return result

    cands.sort(key=lambda c: (good(c), c[5]), reverse=True)
    prm_s, e_s, e_e, chosen_seq, meth, _ = cands[0]
    result["method"] += meth
    if len(cands) > 1:
        result["method"] += f" [chosen over {cands[1][4].split(':')[0]}]"
    result["prm_nt_start"] = prm_s
    result["prm_nt_end"] = e_s
    result["e_nt_start"] = e_s
    result["e_nt_end"] = e_e

    e_nt = chosen_seq[e_s:e_e]
    prme_nt = chosen_seq[prm_s:e_e]
    if len(e_nt) % 3:
        e_nt = e_nt[:len(e_nt) - len(e_nt) % 3]
    e_aa_seq = str(Seq(e_nt).translate())
    body = e_aa_seq[:-1] if e_aa_seq.endswith("*") else e_aa_seq
    internal_stop = "*" in body

    result["e_aa_len"] = len(e_aa_seq)
    result["e_start_res"] = e_aa_seq[:1]
    result["internal_stop"] = internal_stop
    result["e_nt"] = e_nt
    result["prme_nt"] = prme_nt
    result["e_aa"] = e_aa_seq

    brief_reasons = []
    if len(e_aa_seq) != e_len_aa:
        brief_reasons.append(f"E length {len(e_aa_seq)} aa != anchor {e_len_aa} aa")
    if internal_stop:
        brief_reasons.append("internal stop codon in E")
    if not e_aa_seq.startswith("M"):
        brief_reasons.append(f"E does not start with Met (starts '{e_aa_seq[:1]}')")

    amb_reasons = []
    n_amb = sum(e_nt.count(c) for c in "NRYKMSWBDHV")
    if e_nt and n_amb > len(e_nt) * 0.01:
        amb_reasons.append(f"{n_amb} ambiguous bases in E (>1%)")

    result["e_pass_brief"] = not brief_reasons
    result["e_pass"] = not (brief_reasons or amb_reasons)
    result["fail_reason"] = "; ".join(brief_reasons + amb_reasons)
    result["fail_reason_brief"] = "; ".join(brief_reasons)
    result["prme_pass"] = bool(result["e_pass"] and len(prme_nt) == prme_len_aa * 3)
    result["status"] = "OK" if result["e_pass"] else "FAIL"
    return result
