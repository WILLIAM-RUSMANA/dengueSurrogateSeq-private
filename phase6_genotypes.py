#!/usr/bin/env python3
"""
PHASE 6 (M8) -- label-based genotype benchmark, and the decision rule re-run.

Replaces the data-derived "genotype" clusters of phase4_distances.py step 5
with genotype labels that GenBank records carry in their own annotation.
The cluster-based figure is kept and cross-tabulated against the named
genotypes as a sensitivity analysis.

THE DECISION RULE (verbatim, fixed before any distance was computed; NOT
reworded here):
    reference choice matters if the between-reference spread is comparable
    to or larger than the between-genotype IQR

=========================================================================
PRE-DECLARED RULES. Written before any distance in this phase was computed.
Nothing below was adjusted after a result was seen.
=========================================================================

A. CANDIDATE POOL
   NCBI Virus (vvsearch2, same endpoint as phase3_download.py), per serotype
   taxid (11053/11060/11069/11070), nucleotide, SLen_i in [10000, 11000]
   (the project's own full-genome length band), NO country or year filter.
   Only pool records that show a possible label in the NCBI Virus metadata
   strings are fetched as full GenBank records (efetch, <=3 requests/s);
   every label is then re-derived from the GenBank record itself.

B. WHERE A LABEL MAY COME FROM (GenBank record fields, read directly)
   /genotype qualifier, /note, /strain, /isolate, DEFINITION line.
   The brief names /note, /strain, DEFINITION and "record title"; GenBank has
   no title distinct from DEFINITION (REFERENCE titles describe a study, not
   the record, and are NOT used). /genotype and /isolate are two additions;
   the field of every label is reported so they can be filtered out.

C. WHAT COUNTS AS AN EXPLICIT LABEL (grammar; no inference)
   A segment of a field (/note is split on ';') yields a label only if:
   (i)   the word genotype / genetype / subtype / "type:" is IMMEDIATELY
         followed (after separators, an optional DENV-prefixed serotype digit
         and an optional 'G') by a Roman numeral I..V ending at a
         non-alphanumeric boundary (so 'Genotype IV', 'genotype: 3-II',
         'Genotype:3II_A.5' qualify; 'IIa', 'IIb' do NOT); or
   (ii)  a stand-alone G+Roman token (GI, GIII) ; or 'DENV<s>-<Roman>'; or
   (iii) the value of a /genotype qualifier begins with a Roman numeral or a
         name (rule (i) applied with the keyword implied); or
   (iv)  DENV-2 only: a named genotype -- Cosmopolitan (and its misspellings
         matched by 'cosmop*'), Asian/American (Asian-American, American-
         Asian, AmericanAsian, AsianAmerican, ...), 'Asian I', 'Asian II'
         ('Asian-1', 'Asian-I'), American, Sylvatic -- when the segment has
         the genotype keyword, or is nothing but the name.
   REJECTED (reported, never used): a bare Arabic digit ('genotype: 1',
   'Genotype-1': ambiguous between serotype and genotype); lineage-only
   strings ('lineage 1I_E.1', 'Lineage: E'); suffixed sub-labels ('IIa');
   'Southeast Asian'; 'Asian genotype 1'; any segment or record whose labels
   map to MORE THAN ONE canonical genotype (conflict -> discarded).

D. NORMALISATION OF SPELLINGS TO CANONICAL NAMES
   Canonical name = the Roman numeral (DENV-1/3/4) or, for DENV-2, the named
   genotype. Spelling variants are collapsed (case, 'G' prefix, serotype
   prefix, hyphen/slash/space). The verbatim string is always kept beside the
   canonical one. Cross-nomenclature synonyms are merged ONLY IF the data
   itself states them: DENV-2 'II' = 'Cosmopolitan' and DENV-2 'III' =
   'Asian/American' are merged if >= 3 candidate segments contain both
   names verbatim (the script counts them); otherwise they stay separate.
   No other synonym is assumed.

E. PANEL INCLUSION
   - record carries exactly one canonical label (rule C/D), from any field;
   - record is NOT in the circulating set (data/aligned/*_E.aln.fasta,
     'circulating'): the panel is held out from the sequences it labels;
   - E extracted with phase4_extract.process() and the serotype anchor, and
     must pass the pipeline's own gate (E length == anchor length, Met start,
     no internal stop, ambiguous bases in E <= 1%), i.e. the same gate the
     circulating sequences passed. Anything else is dropped and counted by
     reason (panel_excluded.csv);
   - a genotype is kept in a panel only if it has >= 10 members after all
     of the above; smaller genotypes are dropped from the panel and counted;
   - if fewer than 2 genotypes survive, that serotype is reported as
     'not testable from GenBank labels'.
   Position-wise comparability: panel E has exactly the anchor's length, as
   does every circulating E once alignment gaps are removed (verified in the
   script, gap placement irregularities are reported).

F. ASSIGNMENT OF CIRCULATING SEQUENCES
   Distance = normalised Hamming (mismatches / E length) from the gap-
   stripped circulating E to every panel member. d1 = best hit; d2 = best
   hit belonging to a DIFFERENT genotype; margin = d2 - d1.
     UNASSIGNED if margin < 0.010   (about 15 nt of 1485)
     UNASSIGNED if d1 > 0.050       (no panel member close enough)
   otherwise the genotype of the best hit. The ceiling is a guard against a
   sequence whose true genotype is absent from the panel.

G. BENCHMARK (mirrors phase4_distances.py step 5)
   D = phase4_distances.pairwise() on the circulating rows of the committed
   E alignment. Between-genotype pairs = upper-triangle pairs whose two
   sequences are both assigned, to different genotypes; median and IQR via
   np.percentile(.,[25,75]), exactly as in phase4. UNASSIGNED are excluded.
   Sensitivity (reported separately, never used for the verdict): the same
   with the margin and ceiling switched off (every sequence takes its best
   hit's genotype).

H. DECISION RULE TABULATION
   ratio = between-reference spread (TAK-003 candidates, median, from
   data/distances/benchmark_summary.csv) / between-genotype IQR. The rule
   has no numeric definition of 'comparable'; for tabulation only, it is
   marked as firing when ratio >= 0.5. The ratio itself is reported, and the
   verdict is stated against the proxy ratios 0.06 (DENV-1) and 0.17
   (DENV-2), so the reader can apply any other threshold. A serotype with a
   single TAK-003 candidate reference has no spread and is 'not testable'
   (this closes M6 for DENV-3 and DENV-4; it is not filled in).

I. CONCORDANCE
   Data-derived clusters are recomputed with phase4_distances' own functions
   (antimode cut, average linkage on the normalised-Hamming matrix, fcluster
   criterion=distance) and must reproduce the committed cluster counts
   13/6/3/4 and IQRs 0.059933/0.004040/0.006085/0.004040; if they do not,
   the discrepancy is reported. Contingency table per serotype and adjusted
   Rand index (own numpy implementation) over sequences assigned to a named
   genotype.

Usage (from the project root; needs network the first time, then uses
data/genotypes/cache/):
    python phase6_genotypes.py
Output: data/genotypes/{panel,panel_excluded,assignments,benchmark_named,
        concordance,concordance_summary,decision_rule}.csv and REPORT.md
"""

import csv
import io
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from Bio import SeqIO
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from phase4_extract import ANCHORS, anchor_spec, process  # noqa: E402
import phase4_distances as p4  # noqa: E402

OUT = os.path.join("data", "genotypes")
CACHE = os.path.join(OUT, "cache")
VV = "https://www.ncbi.nlm.nih.gov/genomes/VirusVariation/vvsearch2/"
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
TAXIDS = {"DENV-1": 11053, "DENV-2": 11060, "DENV-3": 11069, "DENV-4": 11070}
LEN_MIN, LEN_MAX = 10000, 11000

MIN_PER_GENOTYPE = 10
MARGIN = 0.010
CEILING = 0.050
SYN_MIN_COOCCUR = 3
COMPARABLE_RATIO = 0.5
PROXY_RATIO = {"DENV-1": 0.06, "DENV-2": 0.17}
COMMITTED_CLUSTERS = {"DENV-1": (13, 0.059933), "DENV-2": (6, 0.004040),
                      "DENV-3": (3, 0.006085), "DENV-4": (4, 0.004040)}
PROPOSAL_ESTIMATE = {"DENV-1": 1530, "DENV-2": 1580, "DENV-3": 294,
                     "DENV-4": 182}

FAILURES = []          # (url, status, reason) of every network failure


# --------------------------------------------------------------- network
def http_get(url, what, timeout=300):
    for attempt in range(4):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "dengue-surrogate-audit/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as exc:
            status, reason = exc.code, str(exc.reason)
        except Exception as exc:  # noqa: BLE001
            status, reason = "n/a", f"{type(exc).__name__}: {exc}"
        if attempt == 3:
            FAILURES.append((url[:200], status, f"{what}: {reason}"))
            return None
        time.sleep(3 * (attempt + 1))
    return None


def pool_metadata(sero):
    path = os.path.join(CACHE, f"pool_{sero.replace('-', '')}.csv")
    if not (os.path.exists(path) and os.path.getsize(path) > 500):
        q = [("q", "*:*"),
             ("fq", '{!tag=SeqType_s}SeqType_s:("Nucleotide")'),
             ("fq", f"VirusLineageId_ss:({TAXIDS[sero]})"),
             ("fq", f"SLen_i:[{LEN_MIN} TO {LEN_MAX}]"),
             ("cmd", "download"), ("dlfmt", "csv"),
             ("fl", "id,AccVer_s,Definition_s,Genotype_s,Note_s,Isolate_s,"
                    "SLen_i,Country_s,CollectionYear_i"),
             ("rows", 30000), ("sort", "id asc")]
        data = http_get(VV + "?" + urllib.parse.urlencode(q),
                        f"{sero} pool metadata", 600)
        if not data:
            return None
        with open(path, "wb") as fh:
            fh.write(data)
        time.sleep(1)
    return pd.read_csv(path, dtype=str).fillna("")


def fetch_gb(sero, accs):
    """GenBank records for accs, cached per serotype in one flat file."""
    path = os.path.join(CACHE, f"gb_{sero.replace('-', '')}.gb")
    have = {}
    if os.path.exists(path):
        for r in SeqIO.parse(path, "genbank"):
            have[r.id] = r
    need = [a for a in accs if a not in have]
    new_text = []
    for i in range(0, len(need), 100):
        batch = need[i:i + 100]
        q = urllib.parse.urlencode({"db": "nuccore", "id": ",".join(batch),
                                    "rettype": "gb", "retmode": "text"})
        data = http_get(f"{EFETCH}?{q}", f"{sero} efetch batch {i // 100}")
        time.sleep(0.4)
        if not data:
            continue
        txt = data.decode("utf-8", errors="replace")
        new_text.append(txt)
        for r in SeqIO.parse(io.StringIO(txt), "genbank"):
            have[r.id] = r
        print(f"    {sero}: efetch {min(i + 100, len(need))}/{len(need)}",
              flush=True)
    if new_text:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(new_text))
    return have


# -------------------------------------------------------- label grammar
ROM = r"(IV|V|I{1,3})"
KW = re.compile(r"(?<![A-Za-z])(?:(?:geno|gene)type|sub-?type|type(?=\s*:))",
                re.I)
ASIAN_AMERICAN = re.compile(
    r"asian[\s/\-]*american|american[\s/\-]*asian", re.I)
ASIAN_NUM = re.compile(r"asian[\s\-]*(I{1,2}|[12])(?![A-Za-z0-9])", re.I)
AMERICAN = re.compile(r"(?<![A-Za-z])american(?![A-Za-z])", re.I)
COSMO = re.compile(r"cosmop\w*", re.I)
SYLVATIC = re.compile(r"sylvatic", re.I)


def seg_tokens(seg, sero, implicit_kw=False):
    """Raw label tokens (before synonym merging) found in one segment."""
    s = sero[-1]
    toks = []
    starts = [(m.end(), m) for m in KW.finditer(seg)]
    if implicit_kw:
        starts.append((0, None))
    for end, _ in starts:
        m = re.match(rf"\W*(?:DENV[-\s]?)?{s}?\W?G?{ROM}(?![A-Za-z0-9])",
                     seg[end:])
        if m:
            toks.append(m.group(1))
    for m in re.finditer(rf"(?<![A-Za-z0-9])G{ROM}(?![A-Za-z0-9])", seg):
        toks.append(m.group(1))
    for m in re.finditer(rf"DENV[-\s]?{s}[-\s]{ROM}(?![A-Za-z0-9])", seg):
        toks.append(m.group(1))
    if sero == "DENV-2":
        has_kw = bool(starts)
        rest = seg
        names = []
        for m in ASIAN_AMERICAN.finditer(rest):
            names.append("Asian/American")
        rest = ASIAN_AMERICAN.sub(" ", rest)
        for m in ASIAN_NUM.finditer(rest):
            names.append("Asian " + ("I" if m.group(1).upper() in ("I", "1")
                                     else "II"))
        rest = ASIAN_NUM.sub(" ", rest)
        if COSMO.search(rest):
            names.append("Cosmopolitan")
        rest = COSMO.sub(" ", rest)
        if SYLVATIC.search(rest):
            names.append("Sylvatic")
        rest = SYLVATIC.sub(" ", rest)
        if AMERICAN.search(rest):
            names.append("American")
        rest = AMERICAN.sub(" ", rest)
        if names and not has_kw:
            resid = re.sub(r"DENV[-\s]?\d|genotype|lineage|subtype|type|"
                           r"other|virus|[\W_]+", "", rest, flags=re.I)
            if len(resid) > 3:
                names = []
        toks += names
    return toks


def record_segments(rec):
    """[(field, segment_text, implicit_kw)] for every searched field."""
    out = []
    src = next((f for f in rec.features if f.type == "source"), None)
    q = src.qualifiers if src else {}
    for v in q.get("genotype", []):
        out.append(("/genotype", v, True))
    for v in q.get("note", []):
        for seg in v.split(";"):
            out.append(("/note", seg.strip(), False))
    for v in q.get("strain", []):
        out.append(("/strain", v, False))
    for v in q.get("isolate", []):
        out.append(("/isolate", v, False))
    out.append(("DEFINITION", rec.description, False))
    return out


def pool_segments(row):
    """Same, from the NCBI Virus metadata strings (prefilter only)."""
    out = []
    if row.get("Genotype_s"):
        out.append(("/genotype", row["Genotype_s"], True))
    for seg in row.get("Note_s", "").split(";"):
        out.append(("/note", seg.strip(), False))
    out.append(("/isolate", row.get("Isolate_s", ""), False))
    out.append(("DEFINITION", row.get("Definition_s", ""), False))
    return out


def label_record(segs, sero, syn):
    """-> (status, canonical, verbatim, field, all_fields, rejected_note)."""
    found = []
    for field, seg, imp in segs:
        if not seg:
            continue
        toks = seg_tokens(seg, sero, imp)
        if toks:
            canon = {syn.get(t, t) for t in toks}
            found.append((field, seg, canon))
    if not found:
        return "none", "", "", "", "", ""
    allc = set().union(*[c for _, _, c in found])
    if len(allc) > 1:
        return ("conflict", "|".join(sorted(allc)),
                " || ".join(s for _, s, _ in found),
                "|".join(sorted({f for f, _, _ in found})), "", "")
    field, seg, _ = found[0]
    return ("label", next(iter(allc)), seg, field,
            "|".join(sorted({f for f, _, _ in found})), "")


def rejected_kinds(segs, sero):
    """Why a record with a genotype-ish string was NOT labelled (counts)."""
    kinds = set()
    for field, seg, imp in segs:
        if not seg:
            continue
        if seg_tokens(seg, sero, imp):
            continue
        if re.fullmatch(r"(?i)\s*(?:DENV[-\s]?\d[,:]?\s*)?(?:geno|gene)type"
                        r"\s*[:\-]?\s*\d(?:[-\s]?\d)?\s*", seg):
            kinds.add("arabic digit only (serotype/genotype ambiguous)")
        elif re.search(r"(?i)lineage", seg):
            kinds.add("lineage string only")
        elif KW.search(seg) and re.search(r"(?i)genotype", seg):
            kinds.add("keyword without a parseable label")
    return kinds


# ----------------------------------------------------- extraction worker
_ANCH = {}


def _init():
    for s, a in ANCHORS.items():
        _ANCH[s] = anchor_spec(a)


def _extract(args):
    acc, sero, seq = args
    row = process(acc, seq, _ANCH[sero], sero, "panel")
    return (acc, str(row.get("E_nt", "")), bool(row.get("e_pass")),
            str(row.get("fail_reason", "")), int(row.get("e_aa_len") or 0))


# -------------------------------------------------------------- maths
def hamming_to_panel(qmat, pmat, chunk=32):
    """qmat (n,L) vs pmat (P,L) uint8 -> (n,P) mismatch proportion."""
    n, L = qmat.shape
    out = np.zeros((n, pmat.shape[0]), dtype=np.float32)
    for i in range(0, n, chunk):
        out[i:i + chunk] = (qmat[i:i + chunk, None, :] != pmat[None]
                            ).sum(2) / L
    return out


def to_u8(seqs):
    return np.frombuffer("".join(seqs).encode(), dtype=np.uint8).reshape(
        len(seqs), -1)


def ari(a, b):
    """Adjusted Rand index from two label vectors (numpy only)."""
    a = np.asarray(a); b = np.asarray(b)
    _, ai = np.unique(a, return_inverse=True)
    _, bi = np.unique(b, return_inverse=True)
    ct = np.zeros((ai.max() + 1, bi.max() + 1), dtype=np.int64)
    np.add.at(ct, (ai, bi), 1)
    c2 = lambda x: x * (x - 1) / 2.0  # noqa: E731
    sij = c2(ct).sum()
    sa = c2(ct.sum(1)).sum()
    sb = c2(ct.sum(0)).sum()
    n2 = c2(float(len(a)))
    exp = sa * sb / n2
    mx = (sa + sb) / 2.0
    return float((sij - exp) / (mx - exp)) if mx != exp else float("nan")


def iqr_stats(vals):
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        return float("nan"), float("nan"), float("nan"), float("nan"), 0
    q1, q3 = np.percentile(vals, [25, 75])
    return float(np.median(vals)), float(q3 - q1), float(q1), float(q3), \
        int(vals.size)


def f6(x):
    return "" if x is None or (isinstance(x, float) and np.isnan(x)) \
        else f"{x:.6f}"


# ------------------------------------------------------------------ main
def main():
    os.makedirs(CACHE, exist_ok=True)
    gi = os.path.join(CACHE, ".gitignore")
    if not os.path.exists(gi):
        with open(gi, "w") as fh:
            fh.write("*\n!.gitignore\n")

    R = []                       # report lines
    ctx = {}                     # per-serotype results
    t0 = time.time()

    # ---- circulating set + alignment structure (inputs, read-only) ----
    circ = {}
    for sero in TAXIDS:
        tag = sero.replace("-", "")
        names, seqs, srcs = p4.read_fasta(
            os.path.join("data", "aligned", f"{tag}_E.aln.fasta"))
        idx = [i for i, s in enumerate(srcs) if s == "circulating"]
        cn = [names[i] for i in idx]
        cs = [seqs[i] for i in idx]
        cmat = p4.to_matrix(cs)
        stripped = [s.replace("-", "") for s in cs]
        gapsets = [tuple(np.where(cmat[i] == p4.GAP)[0])
                   for i in range(len(cs))]
        modal = Counter(gapsets).most_common(1)[0][0]
        irregular = [g != modal for g in gapsets]
        circ[sero] = dict(names=cn, aligned=cs, cmat=cmat, stripped=stripped,
                          irregular=irregular, width=cmat.shape[1],
                          gapcols=int((cmat == p4.GAP).any(0).sum()),
                          slen=sorted(set(len(s) for s in stripped)))

    anchors = {s: anchor_spec(a) for s, a in ANCHORS.items()}
    circ_base = {s: {n.split(".")[0] for n in circ[s]["names"]}
                 for s in TAXIDS}

    # ---- A. pool and candidates ----
    gb_all = {}
    pool_stats = {}
    labelled_pool = {}
    syn_by_sero = {}
    for sero in TAXIDS:
        print(f"[{sero}] pool metadata ...", flush=True)
        pool = pool_metadata(sero)
        if pool is None:
            pool_stats[sero] = None
            continue
        pre_label = []
        pre_rej = Counter()
        for _, row in pool.iterrows():
            segs = pool_segments(row)
            st = label_record(segs, sero, {})
            if st[0] in ("label", "conflict"):
                pre_label.append(row["AccVer_s"])
            else:
                for k in rejected_kinds(segs, sero):
                    pre_rej[k] += 1
        pool_stats[sero] = dict(pool=len(pool), candidates=len(pre_label),
                                prefilter_rejected=dict(pre_rej))
        print(f"    pool {len(pool)}; {len(pre_label)} with a candidate "
              f"label in NCBI Virus strings", flush=True)
        gb = fetch_gb(sero, pre_label)
        gb_all[sero] = gb
        labelled_pool[sero] = pre_label

    # ---- B-D. labels from the GenBank records themselves ----
    recs_info = {}               # sero -> list of dict
    for sero in TAXIDS:
        if pool_stats.get(sero) is None:
            continue
        gb = gb_all[sero]
        # synonym evidence (D): segments containing both names verbatim
        co = Counter()
        if sero == "DENV-2":
            for acc in labelled_pool[sero]:
                if acc not in gb:
                    continue
                for field, seg, imp in record_segments(gb[acc]):
                    t = set(seg_tokens(seg, sero, imp))
                    if {"II", "Cosmopolitan"} <= t:
                        co["II~Cosmopolitan"] += 1
                    if {"III", "Asian/American"} <= t:
                        co["III~Asian/American"] += 1
        syn = {}
        if co["II~Cosmopolitan"] >= SYN_MIN_COOCCUR:
            syn["II"] = "Cosmopolitan"
        if co["III~Asian/American"] >= SYN_MIN_COOCCUR:
            syn["III"] = "Asian/American"
        syn_by_sero[sero] = (syn, dict(co))
        infos = []
        miss = 0
        for acc in labelled_pool[sero]:
            rec = gb.get(acc)
            if rec is None:
                miss += 1
                infos.append(dict(acc=acc, status="record_not_fetched"))
                continue
            segs = record_segments(rec)
            st, canon, verb, field, allf, _ = label_record(segs, sero, syn)
            infos.append(dict(acc=acc, status=st, canon=canon, verbatim=verb,
                              field=field, all_fields=allf, rec=rec))
        recs_info[sero] = infos
        ctx.setdefault(sero, {})["not_fetched"] = miss

    # ---- extraction of E for labelled, non-circulating records ----
    todo = []
    for sero, infos in recs_info.items():
        for d in infos:
            if d["status"] == "label" and \
                    d["acc"].split(".")[0] not in circ_base[sero]:
                todo.append((d["acc"], sero, str(d["rec"].seq)))
    cache_e = os.path.join(CACHE, "E_cache.tsv")
    ecache = {}
    if os.path.exists(cache_e):
        with open(cache_e, encoding="utf-8") as fh:
            for line in fh:
                p = line.rstrip("\n").split("\t")
                if len(p) == 5:
                    ecache[p[0]] = (p[1], p[2] == "1", p[3], int(p[4]))
    todo_run = [t for t in todo if t[0] not in ecache]
    print(f"extracting E for {len(todo_run)} new panel candidates "
          f"({len(todo) - len(todo_run)} cached) ...", flush=True)
    if todo_run:
        with ProcessPoolExecutor(initializer=_init) as ex:
            for k, (acc, e, ok, why, ea) in enumerate(
                    ex.map(_extract, todo_run, chunksize=20)):
                ecache[acc] = (e, ok, why, ea)
                if k % 500 == 0:
                    print(f"    {k}/{len(todo_run)}", flush=True)
        with open(cache_e, "a", encoding="utf-8") as fh:
            for t in todo_run:
                e, ok, why, ea = ecache[t[0]]
                fh.write(f"{t[0]}\t{e}\t{int(ok)}\t"
                         f"{why.replace(chr(9), ' ')}\t{ea}\n")

    # ---- E. panel construction ----
    panel_rows, excl_rows = [], []
    panels = {}
    for sero, infos in recs_info.items():
        alen = anchors[sero]["e_len_aa"] * 3
        c = ctx.setdefault(sero, {})
        c["alen"] = alen
        c["counts"] = Counter(d["status"] for d in infos)
        keep = []
        for d in infos:
            base = dict(accession_version=d["acc"], serotype=sero,
                        genotype=d.get("canon", ""),
                        label_verbatim=d.get("verbatim", ""),
                        label_field=d.get("field", ""),
                        label_fields_all=d.get("all_fields", ""))
            if d["status"] != "label":
                excl_rows.append({**base, "reason": d["status"]})
                continue
            if d["acc"].split(".")[0] in circ_base[sero]:
                excl_rows.append({**base, "reason": "in circulating set "
                                  "(held out of panel)"})
                continue
            e, ok, why, ea = ecache[d["acc"]]
            if not e or len(e) != alen:
                excl_rows.append({**base, "reason": "E not anchor length: "
                                  + (why or f"E {len(e)} nt != {alen}")[:90]})
                continue
            if not ok:
                excl_rows.append({**base, "reason": "failed E gate: "
                                  + why[:90]})
                continue
            namb = sum(1 for ch in e.upper() if ch not in "ACGT")
            keep.append(dict(base, E=e.upper(), seq_len=len(d["rec"].seq),
                             e_len_nt=len(e), e_ambiguous_bases=namb))
        cnt = Counter(k["genotype"] for k in keep)
        small = {g for g, n in cnt.items() if n < MIN_PER_GENOTYPE}
        c["genotypes_before_min"] = dict(cnt)
        c["dropped_small"] = {g: cnt[g] for g in small}
        final = []
        for k in keep:
            if k["genotype"] in small:
                excl_rows.append({kk: k[kk] for kk in
                                  ("accession_version", "serotype",
                                   "genotype", "label_verbatim",
                                   "label_field", "label_fields_all")}
                                 | {"reason": f"genotype has <"
                                    f"{MIN_PER_GENOTYPE} members"})
            else:
                final.append(k)
        panels[sero] = final
        for k in final:
            panel_rows.append({kk: k[kk] for kk in
                               ("accession_version", "serotype", "genotype",
                                "label_verbatim", "label_field",
                                "label_fields_all", "seq_len", "e_len_nt",
                                "e_ambiguous_bases")})
    pd.DataFrame(panel_rows).to_csv(os.path.join(OUT, "panel.csv"),
                                    index=False, encoding="utf-8")
    pd.DataFrame(excl_rows).to_csv(
        os.path.join(OUT, "panel_excluded.csv"), index=False,
        encoding="utf-8")

    # ---- panel self-consistency (leave-one-out nearest neighbour) ----
    loo = {}
    for sero, pan in panels.items():
        gts = sorted({k["genotype"] for k in pan})
        if len(gts) < 2:
            loo[sero] = None
            continue
        pm = to_u8([k["E"] for k in pan])
        glab = np.array([k["genotype"] for k in pan])
        D = hamming_to_panel(pm, pm)
        np.fill_diagonal(D, np.inf)
        nn = D.argmin(1)
        loo[sero] = dict(n=len(pan), agree=int((glab[nn] == glab).sum()),
                         cross=int((glab[nn] != glab).sum()))

    # ---- F. assignment ----
    assign_rows = []
    assign = {}
    for sero in TAXIDS:
        c = ctx.setdefault(sero, {})
        pan = panels.get(sero, [])
        gts = sorted({k["genotype"] for k in pan})
        c["panel_genotypes"] = gts
        cd = circ[sero]
        n = len(cd["names"])
        if len(gts) < 2:
            assign[sero] = None
            continue
        qm = to_u8(cd["stripped"])
        pm = to_u8([k["E"] for k in pan])
        glab = np.array([k["genotype"] for k in pan])
        pacc = np.array([k["accession_version"] for k in pan])
        Dq = hamming_to_panel(qm, pm)
        lab, reason = [], []
        recs = []
        for i in range(n):
            gmin = {}
            for g in gts:
                m = glab == g
                j = np.where(m)[0][np.argmin(Dq[i, m])]
                gmin[g] = (float(Dq[i, j]), pacc[j])
            order = sorted(gmin.items(), key=lambda kv: kv[1][0])
            (g1, (d1, a1)), (g2, (d2, a2)) = order[0], order[1]
            margin = d2 - d1
            if d1 > CEILING:
                st, why = "UNASSIGNED", f"best hit {d1:.4f} > {CEILING}"
            elif margin < MARGIN:
                st, why = "UNASSIGNED", f"margin {margin:.4f} < {MARGIN}"
            else:
                st, why = g1, ""
            lab.append(st); reason.append(why)
            recs.append((g1, d1, a1, g2, d2, a2, margin))
        assign[sero] = dict(lab=np.array(lab), recs=recs, reason=reason,
                            gts=gts)

    # ---- clusters (reproduction of phase4_distances step 5) ----
    clus = {}
    Dmat = {}
    for sero in TAXIDS:
        cmat = circ[sero]["cmat"]
        D = p4.pairwise(cmat)
        Dmat[sero] = D
        iu = np.triu_indices_from(D, k=1)
        tri = D[iu]
        cut, how = p4.antimode(tri)
        Dc = np.nan_to_num(D, nan=float(np.nanmax(D)))
        Z = linkage(squareform(Dc, checks=False), method="average")
        cl = fcluster(Z, t=cut, criterion="distance")
        same = cl[:, None] == cl[None, :]
        med, iqr, q1, q3, npair = iqr_stats(D[iu][~same[iu]])
        clus[sero] = dict(cl=cl, n=len(set(cl)), med=med, iqr=iqr, cut=cut,
                          how=how)

    # ---- G. named benchmark ----
    bench_rows, bench = [], {}
    bvals = {}
    for sero in TAXIDS:
        a = assign[sero]
        if a is None:
            bench[sero] = None
            continue
        D = Dmat[sero]
        iu = np.triu_indices_from(D, k=1)
        out = {}
        for variant, labs in (
                ("declared (margin+ceiling)", a["lab"]),
                ("sensitivity: no margin/ceiling",
                 np.array([r[0] for r in a["recs"]]))):
            ok = labs != "UNASSIGNED"
            both = ok[:, None] & ok[None, :]
            diff = labs[:, None] != labs[None, :]
            sel = (both & diff)[iu]
            med, iqr, q1, q3, npair = iqr_stats(D[iu][sel])
            bv = D[iu][sel]
            bvals[(sero, variant)] = bv[np.isfinite(bv)]
            out[variant] = (med, iqr, q1, q3, npair, int(ok.sum()))
            bench_rows.append(dict(
                serotype=sero, variant=variant,
                n_circulating=len(labs), n_assigned=int(ok.sum()),
                n_unassigned=int((~ok).sum()),
                n_genotypes=len(set(labs[ok])),
                between_pairs=npair, between_genotype_median=f6(med),
                between_genotype_iqr=f6(iqr), q1=f6(q1), q3=f6(q3),
                proxy_cluster_median=f6(clus[sero]["med"]),
                proxy_cluster_iqr=f6(clus[sero]["iqr"]),
                proxy_n_clusters=clus[sero]["n"]))
        bench[sero] = out
    pd.DataFrame(bench_rows).to_csv(
        os.path.join(OUT, "benchmark_named.csv"), index=False,
        encoding="utf-8")

    # ---- assignments.csv (with own labels for held-out validation) ----
    own = {}
    for sero, infos in recs_info.items():
        for d in infos:
            if d["status"] == "label" and \
                    d["acc"].split(".")[0] in circ_base[sero]:
                own[d["acc"]] = (d["canon"], d["verbatim"], d["field"])
    for sero in TAXIDS:
        a = assign[sero]
        cd = circ[sero]
        for i, nm in enumerate(cd["names"]):
            o = own.get(nm, ("", "", ""))
            row = dict(serotype=sero, circulating=nm,
                       cluster=int(clus[sero]["cl"][i]),
                       gap_irregular=cd["irregular"][i],
                       own_label=o[0], own_label_verbatim=o[1],
                       own_label_field=o[2])
            if a is None:
                row.update(genotype="NOT_TESTABLE", reason="panel has <2 "
                           "genotypes")
            else:
                g1, d1, a1, g2, d2, a2, mg = a["recs"][i]
                row.update(genotype=a["lab"][i], reason=a["reason"][i],
                           best_hit=a1, best_hit_genotype=g1,
                           best_distance=f6(d1), other_genotype=g2,
                           other_hit=a2, other_distance=f6(d2),
                           margin=f6(mg))
            assign_rows.append(row)
    adf = pd.DataFrame(assign_rows)
    adf.to_csv(os.path.join(OUT, "assignments.csv"), index=False,
               encoding="utf-8")

    # ---- I. concordance ----
    conc_rows, conc_sum = [], []
    for sero in TAXIDS:
        a = assign[sero]
        if a is None:
            conc_sum.append(dict(serotype=sero, n_used=0, ari="",
                                 note="not testable from GenBank labels"))
            continue
        cl = clus[sero]["cl"]
        ok = a["lab"] != "UNASSIGNED"
        ct = pd.crosstab(pd.Series(cl[ok], name="cluster"),
                         pd.Series(a["lab"][ok], name="genotype"))
        for cid in ct.index:
            for g in ct.columns:
                if ct.loc[cid, g]:
                    conc_rows.append(dict(serotype=sero, cluster=int(cid),
                                          genotype=g,
                                          n=int(ct.loc[cid, g])))
        unas = Counter(cl[~ok])
        for cid, nn in unas.items():
            conc_rows.append(dict(serotype=sero, cluster=int(cid),
                                  genotype="UNASSIGNED", n=int(nn)))
        conc_sum.append(dict(
            serotype=sero, n_used=int(ok.sum()),
            n_clusters=clus[sero]["n"],
            n_genotypes=len(set(a["lab"][ok])),
            ari=f6(ari(cl[ok], a["lab"][ok])),
            note=""))
        ctx[sero]["ct"] = ct
    pd.DataFrame(conc_rows).to_csv(os.path.join(OUT, "concordance.csv"),
                                   index=False, encoding="utf-8")
    pd.DataFrame(conc_sum).to_csv(
        os.path.join(OUT, "concordance_summary.csv"), index=False,
        encoding="utf-8")

    # ---- H. decision rule ----
    bsum = pd.read_csv(os.path.join("data", "distances",
                                    "benchmark_summary.csv"))
    dr_rows = []
    for sero in TAXIDS:
        r = bsum[bsum.serotype == sero].iloc[0]
        spread = r["between_reference_spread_median_tak003"]
        spread = None if pd.isna(spread) else float(spread)
        b = bench[sero]
        iqr = None if b is None else b["declared (margin+ceiling)"][1]
        if spread is None:
            ratio, fires = None, ("not testable: one TAK-003 candidate "
                                  "reference only (M6)")
        elif iqr is None or np.isnan(iqr):
            ratio, fires = None, "not testable from GenBank labels"
        else:
            ratio = spread / iqr
            fires = "yes" if ratio >= COMPARABLE_RATIO else "no"
        med_named = None if b is None else \
            b["declared (margin+ceiling)"][0]
        proxy_med = float(r["between_cluster_median"])
        dr_rows.append(dict(
            serotype=sero, spread_tak003=f6(spread) if spread is not None
            else "", iqr_named=f6(iqr) if iqr is not None else "",
            ratio=f"{ratio:.3f}" if ratio is not None else "",
            proxy_iqr=f6(float(r["between_cluster_iqr"])),
            proxy_ratio=(f"{spread / float(r['between_cluster_iqr']):.3f}"
                         if spread is not None else ""),
            median_named=f6(med_named) if med_named is not None else "",
            ratio_vs_median=(f"{spread / med_named:.4f}"
                             if spread is not None and med_named is not None
                             else ""),
            proxy_median=f6(proxy_med),
            proxy_ratio_vs_median=(f"{spread / proxy_med:.4f}"
                                   if spread is not None else ""),
            rule_fires=fires))
    pd.DataFrame(dr_rows).to_csv(os.path.join(OUT, "decision_rule.csv"),
                                 index=False, encoding="utf-8")

    # =================================================== REPORT.md =====
    L = R.append
    L("# Phase 6 (M8) -- label-based genotype benchmark")
    L("")
    L("Generated by `phase6_genotypes.py`. Every number below is printed by "
      "that script. All thresholds are pre-declared in its docstring "
      "(sections A-I) and were not changed after any result was seen.")
    L("")
    L("Decision rule, verbatim and unchanged:")
    L("")
    L("> reference choice matters if the between-reference spread is "
      "comparable to or larger than the between-genotype IQR")
    L("")

    L("## 1. Where the labels are, and how many")
    L("")
    L("Pool = NCBI Virus nucleotide records, SLen_i 10000-11000, no country "
      "or year filter. `candidates` = records whose NCBI Virus strings show "
      "a possible label (fetched as GenBank records). `labelled` = records "
      "whose own GenBank fields yield exactly one canonical label under "
      "grammar C/D.")
    L("")
    L("| serotype | pool | candidates | labelled | label conflict | "
      "no label on re-read | proposal estimate | labelled / estimate |")
    L("|---|---|---|---|---|---|---|---|")
    for sero in TAXIDS:
        ps = pool_stats.get(sero)
        if ps is None:
            L(f"| {sero} | FAILED | | | | | {PROPOSAL_ESTIMATE[sero]} | |")
            continue
        cc = ctx[sero]["counts"]
        L(f"| {sero} | {ps['pool']} | {ps['candidates']} | {cc['label']} | "
          f"{cc['conflict']} | {cc['none']} | {PROPOSAL_ESTIMATE[sero]} | "
          f"{cc['label'] / PROPOSAL_ESTIMATE[sero]:.2f} |")
    L("")
    L("Proposal estimate (`research_proposal.html` 8.1: ~1,530 / 1,580 / "
      "294 / 182, no method recorded) compared with the labelled counts "
      "above (last column = labelled / estimate). Labelled counts here are "
      "counted under the pre-declared grammar, which discards Arabic-digit "
      "labels, lineage-only strings and suffixed sub-labels; agreement or "
      "disagreement with the estimate is stated by the ratio only.")
    L("")
    L("Strings seen in the pool but rejected by the grammar (counted on "
      "NCBI Virus strings, per record, a record may appear under several "
      "kinds):")
    L("")
    for sero in TAXIDS:
        ps = pool_stats.get(sero)
        if ps:
            L(f"- {sero}: " + "; ".join(
                f"{k}: {v}" for k, v in
                sorted(ps["prefilter_rejected"].items())))
    L("")
    L("Synonym evidence (rule D; merge needs >= "
      f"{SYN_MIN_COOCCUR} verbatim co-occurrences):")
    L("")
    for sero, (syn, co) in syn_by_sero.items():
        if sero == "DENV-2":
            L(f"- DENV-2: co-occurrence counts {co}; merges applied: "
              f"{syn if syn else 'none'}")
    L("")
    L("Field the chosen label came from (labelled records):")
    L("")
    for sero in TAXIDS:
        fc = Counter(d["field"] for d in recs_info.get(sero, [])
                     if d["status"] == "label")
        L(f"- {sero}: {dict(fc)}")
    L("")

    L("## 2. Panels")
    L("")
    L(f"Held out of the panel: labelled records that are themselves "
      f"circulating sequences. Gate = pipeline's own E gate. Genotypes with "
      f"< {MIN_PER_GENOTYPE} members dropped.")
    L("")
    L("| serotype | labelled | in circulating set (held out) | "
      "E not anchor length | failed E gate | genotype < min | "
      "panel size | genotypes in panel (members) |")
    L("|---|---|---|---|---|---|---|---|")
    for sero in TAXIDS:
        ex = [r for r in excl_rows if r["serotype"] == sero]
        rc = Counter(
            "held" if r["reason"].startswith("in circulating") else
            "len" if r["reason"].startswith("E not anchor") else
            "gate" if r["reason"].startswith("failed E gate") else
            "small" if r["reason"].startswith("genotype has") else "other"
            for r in ex)
        pan = panels.get(sero, [])
        gc = Counter(k["genotype"] for k in pan)
        L(f"| {sero} | {ctx[sero]['counts']['label']} | {rc['held']} | "
          f"{rc['len']} | {rc['gate']} | {rc['small']} | {len(pan)} | "
          + ", ".join(f"{g} ({n})" for g, n in sorted(gc.items())) + " |")
    L("")
    for sero in TAXIDS:
        c = ctx[sero]
        L(f"- {sero}: genotypes before the minimum-size rule "
          f"{c['genotypes_before_min']}; dropped for size "
          f"{c['dropped_small'] if c['dropped_small'] else 'none'}.")
    L("")
    L("Drop reasons for records not anchor-length / failing the gate "
      "(top, digits collapsed):")
    L("")
    for sero in TAXIDS:
        rs = Counter(re.sub(r"\d+", "N", r["reason"])[:100]
                     for r in excl_rows if r["serotype"] == sero and
                     r["reason"].startswith(("E not", "failed")))
        L(f"- {sero}: " + ("; ".join(f"{v} x {k}" for k, v in
                                      rs.most_common(4)) or "none"))
    L("")
    L("Panel self-consistency (leave-one-out nearest panel neighbour; "
      "reported, panel not edited):")
    L("")
    for sero in TAXIDS:
        lo = loo.get(sero)
        L(f"- {sero}: " + ("n/a (<2 genotypes)" if lo is None else
          f"{lo['agree']}/{lo['n']} members' nearest other member carries "
          f"the same genotype label; {lo['cross']} do not"))
    L("")

    L("## 3. Assignment of circulating sequences")
    L("")
    L(f"Margin rule: UNASSIGNED if (best other-genotype hit - best hit) < "
      f"{MARGIN}, or best hit > {CEILING}.")
    L("")
    L("| serotype | circulating | " + "assigned counts per genotype | "
      "UNASSIGNED (margin) | UNASSIGNED (ceiling) | UNASSIGNED fraction |")
    L("|---|---|---|---|---|---|")
    for sero in TAXIDS:
        a = assign[sero]
        n = len(circ[sero]["names"])
        if a is None:
            L(f"| {sero} | {n} | not testable from GenBank labels | | | |")
            continue
        cnt = Counter(a["lab"])
        un = cnt.pop("UNASSIGNED", 0)
        um = sum(1 for r in a["reason"] if r.startswith("margin"))
        uc = sum(1 for r in a["reason"] if r.startswith("best hit"))
        L(f"| {sero} | {n} | " + ", ".join(
            f"{g}: {v}" for g, v in sorted(cnt.items())) +
          f" | {um} | {uc} | {un}/{n} = {un / n:.3f} |")
    L("")
    L("Margin distribution (d2 - d1, over all circulating sequences) and "
      "best-hit distance d1:")
    L("")
    L("| serotype | stat | min | 5% | 25% | median | 75% | 95% | max |")
    L("|---|---|---|---|---|---|---|---|---|")
    for sero in TAXIDS:
        a = assign[sero]
        if a is None:
            continue
        mg = np.array([r[6] for r in a["recs"]])
        d1 = np.array([r[1] for r in a["recs"]])
        for nm, v in (("margin", mg), ("best hit d1", d1)):
            qs = np.percentile(v, [0, 5, 25, 50, 75, 95, 100])
            L(f"| {sero} | {nm} | " + " | ".join(f"{x:.4f}" for x in qs)
              + " |")
    L("")
    L("Gap-irregular rows (circulating rows whose alignment gap pattern "
      "differs from the modal pattern; E is gapless only up to these):")
    L("")
    for sero in TAXIDS:
        cd = circ[sero]
        irr = [n for n, f in zip(cd["names"], cd["irregular"]) if f]
        res = ""
        if assign[sero] is not None and irr:
            ix = [i for i, f in enumerate(cd["irregular"]) if f]
            res = "; assignments: " + ", ".join(
                f"{cd['names'][i]}={assign[sero]['lab'][i]}" for i in ix)
        L(f"- {sero}: alignment width {cd['width']}, columns with any gap "
          f"in circulating rows {cd['gapcols']}, gap-stripped lengths "
          f"{cd['slen']} (anchor E = {ctx[sero]['alen']} nt); "
          f"{len(irr)} irregular row(s){res}")
    L("")
    # held-out label validation
    L("Held-out validation: circulating records that carry their own "
      "explicit GenBank label, compared with the nearest-panel-member "
      "assignment (these records were not in the panel):")
    L("")
    L("| serotype | own-label records | label is a panel genotype | "
      "assigned = own label | assigned other | UNASSIGNED |")
    L("|---|---|---|---|---|---|")
    for sero in TAXIDS:
        sub = adf[(adf.serotype == sero) & (adf.own_label != "")]
        if assign[sero] is None:
            L(f"| {sero} | {len(sub)} | n/a | | | |")
            continue
        inp = sub[sub.own_label.isin(assign[sero]["gts"])]
        agree = int((inp.genotype == inp.own_label).sum())
        un = int((inp.genotype == "UNASSIGNED").sum())
        L(f"| {sero} | {len(sub)} | {len(inp)} | {agree} | "
          f"{len(inp) - agree - un} | {un} |")
    L("")

    L("## 4. Named between-genotype benchmark vs the proxy")
    L("")
    L("Same method as `phase4_distances.py` step 5 (between-group pairwise "
      "distance on the committed E alignment, median and "
      "np.percentile IQR).")
    L("")
    L("| serotype | named: genotypes | named: seqs used | named: pairs | "
      "named median | named IQR | proxy: clusters | proxy median | "
      "proxy IQR |")
    L("|---|---|---|---|---|---|---|---|---|")
    for sero in TAXIDS:
        b = bench[sero]
        cl = clus[sero]
        if b is None:
            L(f"| {sero} | not testable from GenBank labels | | | | | "
              f"{cl['n']} | {cl['med']:.6f} | {cl['iqr']:.6f} |")
            continue
        med, iqr, q1, q3, npair, nuse = b["declared (margin+ceiling)"]
        L(f"| {sero} | {len(assign[sero]['gts'])} | {nuse} | {npair} | "
          f"{med:.6f} | {iqr:.6f} | {cl['n']} | {cl['med']:.6f} | "
          f"{cl['iqr']:.6f} |")
    L("")
    L("Sensitivity (margin and ceiling switched off; not used for the "
      "verdict):")
    L("")
    L("| serotype | seqs | pairs | median | IQR |")
    L("|---|---|---|---|---|")
    for sero in TAXIDS:
        b = bench[sero]
        if b is None:
            continue
        med, iqr, q1, q3, npair, nuse = b["sensitivity: no margin/ceiling"]
        L(f"| {sero} | {nuse} | {npair} | {med:.6f} | {iqr:.6f} |")
    L("")

    L("## 5. Decision rule, re-run")
    L("")
    L(f"Between-reference spread = `between_reference_spread_median_tak003` "
      f"from `data/distances/benchmark_summary.csv`. The rule gives no "
      f"number for 'comparable'; for tabulation only it is marked as firing "
      f"at ratio >= {COMPARABLE_RATIO}.")
    L("")
    L("| serotype | between-ref spread (TAK-003 candidates) | "
      "between-genotype IQR (named) | ratio | proxy ratio | rule fires? |")
    L("|---|---|---|---|---|---|")
    for r in dr_rows:
        L(f"| {r['serotype']} | {r['spread_tak003'] or '-'} | "
          f"{r['iqr_named'] or '-'} | {r['ratio'] or 'n/a'} | "
          f"{r['proxy_ratio'] or 'n/a'} | {r['rule_fires']} |")
    L("")
    changed = []
    for r in dr_rows:
        if r["serotype"] in PROXY_RATIO and r["ratio"]:
            old = PROXY_RATIO[r["serotype"]]
            new = float(r["ratio"])
            old_f = old >= COMPARABLE_RATIO
            new_f = new >= COMPARABLE_RATIO
            changed.append((r["serotype"], old, new, old_f, new_f))
    if changed:
        any_change = any(o != n for _, _, _, o, n in changed)
        L("Verdict against the proxy ratios (0.06 DENV-1, 0.17 DENV-2): "
          + "; ".join(f"{s}: {o:.2f} -> {n:.3f}" +
                      (" (rule now FIRES)" if nf and not of else
                       " (rule no longer fires)" if of and not nf else
                       " (rule still fires)" if nf else " (still does not fire)")
                      for s, o, n, of, nf in changed) + ".")
        L("")
        L("**The verdict " + ("CHANGES" if any_change else "does NOT change")
          + f"** at the tabulation threshold {COMPARABLE_RATIO}. "
          "Ratios are given so any other reading of 'comparable' can be "
          "applied directly.")
    L("")
    for sero in TAXIDS:
        if assign[sero] is not None and bench[sero] is not None:
            used = sorted(set(assign[sero]["lab"]) - {"UNASSIGNED"})
            L(f"- {sero}: the named between-genotype distribution rests on "
              f"{len(used)} genotype(s) actually present among assigned "
              f"circulating sequences ({', '.join(used)}); panel genotypes "
              f"with no circulating member contribute no pairs.")
    L("")
    L("### 5a. Reading of the denominator: IQR versus median")
    L("")
    L("Added after review; nothing above was recomputed or changed. The "
      "rule as fixed says IQR, and by the letter of the rule the DENV-1 "
      "row above fires. This subsection describes a property of the "
      "rule's operationalisation; it is not offered as a reason to prefer "
      "either answer.")
    L("")
    d1r = {x["serotype"]: x for x in dr_rows}["DENV-1"]
    L("**The 0.5 threshold is mine.** The original brief said only "
      "'comparable to or larger than', with no number. 0.5 was declared "
      "in this script's docstring (section H) before any distance was "
      "computed, for tabulation only. The DENV-1 ratio clears it by "
      f"{float(d1r['ratio']) - COMPARABLE_RATIO:.3f}, so the word 'fires' "
      "for DENV-1 rests on a number the brief never set.")
    L("")
    L("Ratio of the TAK-003 between-reference spread to the between-group "
      "distance, with the IQR as denominator (the rule's wording) and the "
      "median as denominator:")
    L("")
    L("| serotype | spread | named IQR | ratio vs IQR (named) | "
      "ratio vs IQR (proxy) | named median | ratio vs median (named) | "
      "proxy median | ratio vs median (proxy) |")
    L("|---|---|---|---|---|---|---|---|---|")
    for r in dr_rows:
        if r["ratio"]:
            L(f"| {r['serotype']} | {r['spread_tak003']} | {r['iqr_named']}"
              f" | {r['ratio']} | {r['proxy_ratio']} | {r['median_named']} "
              f"| {r['ratio_vs_median']} | {r['proxy_median']} | "
              f"{r['proxy_ratio_vs_median']} |")
    L("")
    L("(a) The IQR of a between-group distance distribution depends on how "
      "many groups the partition has. With 13 groups the between-group "
      "pairs are a mixture over many cluster pairs at different "
      "distances, so the IQR is wide; with 2 groups every between pair is "
      "the same group pair and the distribution is one tight mode, so the "
      "IQR is small. The rule's denominator is therefore partly a function "
      "of partition granularity, not only of genotype divergence.")
    L("")
    b1 = bench["DENV-1"]["declared (margin+ceiling)"]
    L(f"(b) For DENV-1 the named between-genotype MEDIAN ROSE "
      f"({clus['DENV-1']['med']:.6f} proxy -> {b1[0]:.6f} named) while "
      f"the IQR fell ({clus['DENV-1']['iqr']:.6f} -> {b1[1]:.6f}). "
      "Genotype-level divergence did not shrink; the dispersion of the "
      "distribution collapsed because the partition went from "
      f"{clus['DENV-1']['n']} groups to "
      f"{len(set(assign['DENV-1']['lab']) - {'UNASSIGNED'})}. The "
      "IQR-based verdict flips on that, not on a change in divergence.")
    L("")
    L("(c) Under the median reading the ratios are "
      + "; ".join(f"{r['serotype']} {r['ratio_vs_median']} (named) vs "
                  f"{r['proxy_ratio_vs_median']} (proxy)"
                  for r in dr_rows if r["ratio"])
      + f". Both are far below {COMPARABLE_RATIO} on either benchmark, so "
        "under the median reading the verdict does not change for either "
        "serotype.")
    L("")
    d2 = {r["serotype"]: r for r in dr_rows}["DENV-2"]
    sens2 = bench["DENV-2"]["sensitivity: no margin/ceiling"][1]
    L("**DENV-2 fragility.** The declared-variant IQR and the no-margin "
      "variant IQR differ: "
      f"{bench['DENV-2']['declared (margin+ceiling)'][1]:.6f} vs "
      f"{sens2:.6f}, a difference caused by "
      f"{int((assign['DENV-2']['lab'] == 'UNASSIGNED').sum())} UNASSIGNED "
      f"sequences out of {len(assign['DENV-2']['lab'])}. The ratio moves "
      f"from {float(d2['ratio']):.3f} (declared) to "
      f"{float(d2['spread_tak003']) / sens2:.3f} (no margin/ceiling). A "
      "benchmark should not move that much on the strength of two "
      "sequences; readers should treat the DENV-2 IQR as fragile.")
    L("")
    L("**Shape of the between-genotype distributions** (declared variant): "
      "SD alongside median and IQR; histogram bin width 0.005.")
    L("")
    L("| serotype | pairs | median | IQR | SD | min | max | modes "
      "(bins >= 10% of max that are local maxima) |")
    L("|---|---|---|---|---|---|---|---|")
    hist_cache = {}
    for sero in TAXIDS:
        v = bvals.get((sero, "declared (margin+ceiling)"))
        if v is None or v.size == 0:
            continue
        edges = np.arange(0, v.max() + 0.005, 0.005)
        h, _ = np.histogram(v, bins=edges)
        hist_cache[sero] = (h, edges)
        pk = [i for i in range(len(h)) if h[i] >= 0.1 * h.max() and
              (i == 0 or h[i] > h[i - 1]) and
              (i == len(h) - 1 or h[i] >= h[i + 1])]
        L(f"| {sero} | {v.size} | {np.median(v):.6f} | "
          f"{np.subtract(*np.percentile(v, [75, 25])):.6f} | "
          f"{v.std(ddof=0):.6f} | {v.min():.6f} | {v.max():.6f} | "
          f"{len(pk)} at " + ", ".join(f"{edges[i]:.3f}-{edges[i+1]:.3f}"
                                       for i in pk) + " |")
    L("")
    if "DENV-1" in hist_cache:
        h, edges = hist_cache["DENV-1"]
        L("DENV-1 histogram (bin lower edge: pairs), non-empty bins: "
          + ", ".join(f"{edges[i]:.3f}: {int(h[i])}"
                      for i in range(len(h)) if h[i]))
        L("")
        v = bvals[("DENV-1", "declared (margin+ceiling)")]
        lo, hi = np.percentile(v, [2.5, 97.5])
        L(f"DENV-1: 95% of between-genotype pairs lie in "
          f"[{lo:.4f}, {hi:.4f}] (width {hi - lo:.4f}); the full range is "
          f"[{v.min():.4f}, {v.max():.4f}].")
        L("")
    L("### M6 closure")
    L("")
    L("DENV-3 and DENV-4: the IQR side now exists (named benchmark above, "
      "when the panel supports it), but the spread side still has exactly "
      "ONE TAK-003 candidate reference each (`KU725665`, `U18429`). A "
      "between-reference spread needs at least two candidates, so the rule "
      "remains **not testable** for DENV-3 and DENV-4. No value is filled "
      "in. M6 is closed as: not testable, and why.")
    L("")

    L("## 6. Concordance with the data-derived clusters")
    L("")
    L("Cluster reproduction (phase4_distances.py functions, recomputed from "
      "the committed alignments) against committed values:")
    L("")
    L("| serotype | clusters (recomputed) | clusters (committed) | "
      "IQR (recomputed) | IQR (committed) | reproduced? |")
    L("|---|---|---|---|---|---|")
    for sero in TAXIDS:
        cc, ci = COMMITTED_CLUSTERS[sero]
        cl = clus[sero]
        okk = cl["n"] == cc and abs(cl["iqr"] - ci) < 5e-7
        L(f"| {sero} | {cl['n']} | {cc} | {cl['iqr']:.6f} | {ci:.6f} | "
          f"{'yes' if okk else 'NO'} |")
    L("")
    L("Adjusted Rand index between cluster and named genotype (over "
      "sequences with a named assignment):")
    L("")
    L("| serotype | sequences | clusters | genotypes | ARI |")
    L("|---|---|---|---|---|")
    for r in conc_sum:
        L(f"| {r['serotype']} | {r['n_used']} | {r.get('n_clusters', '')} | "
          f"{r.get('n_genotypes', '')} | {r['ari'] or r['note']} |")
    L("")
    for sero in TAXIDS:
        ct = ctx[sero].get("ct")
        if ct is None:
            continue
        L(f"Contingency, {sero} (rows = data-derived cluster, columns = "
          f"named genotype; UNASSIGNED excluded):")
        L("")
        cols = list(ct.columns)
        L("| cluster | " + " | ".join(cols) + " |")
        L("|---|" + "---|" * len(cols))
        for cid in ct.index:
            L(f"| {cid} | " + " | ".join(str(int(ct.loc[cid, g]))
                                          for g in cols) + " |")
        L("")

    L("## 7. Failures and limits")
    L("")
    if FAILURES:
        for u, s, why in FAILURES:
            L(f"- FAILED: {u} -> HTTP {s}: {why}")
    else:
        L("- No network failure occurred in this run.")
    nf = sum(ctx[s]["not_fetched"] for s in ctx if "not_fetched" in ctx[s])
    L(f"- Candidate records requested but not returned by efetch: {nf}.")
    L("- Labels are only searched in records whose NCBI Virus strings "
      "(Note_s, Genotype_s, Isolate_s, Definition_s) already suggested a "
      "label; a label present only in a /strain value that differs from "
      "/isolate would be missed.")
    L("- The pool is restricted to the project's 10,000-11,000 nt band; "
      "labelled partial genomes and E-gene-only records are out of scope.")
    L("- A circulating sequence from a genotype absent from the panel is "
      "caught only by the margin and the "
      f"{CEILING} ceiling; both are reported separately above.")
    with open(os.path.join(OUT, "REPORT.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(R) + "\n")
    print("\n".join(R))


if __name__ == "__main__":
    main()
