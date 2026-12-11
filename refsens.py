#!/usr/bin/env python3
"""
refsens.py -- reference-sensitivity check for dengue vaccine-match studies (M9).

Given circulating sequences and a set of candidate reference sequences, report
how the normalised Hamming distance to each reference differs, and apply the
project's fixed decision rule.

THE TOOL NEVER SELECTS A REFERENCE. It reports the spread between the
references you supply and each reference's role; which reference is correct
for your study is your decision, not the tool's.

Decision rule (fixed in the project brief, quoted verbatim, not reworded):

    reference choice matters if the between-reference spread is comparable to
    or larger than the between-genotype IQR

PRE-DECLARED THRESHOLD (declared here before any result was computed; it is
this tool's operationalisation of the rule's word "comparable", not something
the project brief specified):
    "comparable"  <=>  median between-reference spread / benchmark IQR >= 0.5
Changed only by the user, explicitly, with --comparable-ratio. The rule is
evaluated on the MEDIAN per-sequence spread (the statistic findings.md Phase 5
uses: ratios 0.06 and 0.17 for DENV-1/-2). The ratio for the MAX spread is
printed for information and does not drive the verdict.

Method (identical to phase4_distances.py steps 3-4, minus the alignment)
  1. Every circulating and reference sequence is cut to the requested region
     by phase4_extract.process(): longest ORF, protein projection onto the
     serotype's RefSeq anchor (NC_001477/NC_001474/NC_001475/NC_002640),
     anchor-derived prM/E boundaries. Nothing is re-implemented here.
  2. Filter: a circulating sequence is used iff process() reports e_pass
     (E of the anchor's length, starts with Met, no internal stop, and
     <=1% ambiguous bases in E) -- the filter that produced the committed
     data/extracted/*.fasta (which only contains e_pass records). For
     --region prME it must in addition satisfy prme_pass. Excluded sequences
     are counted and listed, never dropped silently.
  3. distance = mismatching positions / compared positions, positionwise,
     any differing character (including IUPAC codes) counted as a mismatch.
  4. Per reference: n, mean, median, min, max, Q1, Q3, IQR (numpy default
     linear-interpolation percentiles, as in phase4_distances.py).
  5. Per circulating sequence: spread = max - min of its distance over the
     supplied references; the median and max of the spread are reported.
     Needs >= 2 references; with one the rule is not testable.

ASSUMPTIONS AND LIMITATIONS
  * NO MAFFT, NO ALIGNMENT. Distances are positionwise on the extracted
    region. This equals the project's MAFFT-based distance only when the
    alignment of the region is gapless. That held for DENV-2 and DENV-3 E in
    the committed alignments; it did NOT hold for DENV-1 E (compared_columns
    1481-1485) or DENV-4 E (1484-1485), where a few sequences are gapped
    relative to the rest. This tool refuses any sequence whose extracted
    region is not the anchor's length (exit status 2, naming MAFFT as the
    prerequisite for such data) rather than approximate. --skip-nonconforming
    instead drops them and says so; it never pads or trims. An equal-length
    sequence that MAFFT would nonetheless have gapped is compared positionwise
    here, so DENV-1/-4 results can differ slightly from the committed ones.
  * References must extract to the anchor's region length too. A partial
    record (e.g. U18429, 1637 bp, cannot supply prM) is refused for prME.
  * The benchmark IQR defaults to data/distances/benchmark_summary.csv
    (between_cluster_iqr). That benchmark is a DATA-DERIVED CLUSTER PROXY for
    genotype (average-linkage cut at a histogram antimode), computed on E for
    the project's 2015-2024 SE-Asian genomes. It is NOT a label-based
    between-genotype IQR, and for --region prME the E value is used (the
    project did not compute a prME benchmark). Supply --benchmark-iqr for your
    own data.
  * The rule says nothing about whether a study's vaccine-effectiveness
    conclusion is right or wrong; it measures only how much a distance moves
    with the reference.
  * Needs data/genbank/<anchor>.gb (shipped in the repo) and, for accession
    references, network access to NCBI (rate-limited to 3 requests/s).
  * Output is deterministic: input order, fixed 6-decimal formatting.

Exit status: 0 ok; 1 usage/input/network error; 2 region not anchor length
(MAFFT prerequisite).

Example (parity with committed data/distances/reference_summary.csv):
  python refsens.py --circulating data/extracted/DENV2_E.fasta \\
      --header-contains circulating --reference data/extracted/DENV2_E.fasta \\
      --reference-ids U87412 --serotype DENV-2 --region E
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.parse
import urllib.request

import numpy as np
from Bio import SeqIO

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import phase4_extract as px  # noqa: E402

px.GB_DIR = os.path.join(ROOT, "data", "genbank")   # independent of cwd
BENCH_CSV = os.path.join(ROOT, "data", "distances", "benchmark_summary.csv")
COMPARABLE_RATIO = 0.5       # pre-declared, see docstring
RULE = ("reference choice matters if the between-reference spread is "
        "comparable to or larger than the between-genotype IQR")
MAFFT_MSG = ("MAFFT (or another multiple-sequence aligner) is a prerequisite "
             "for this input: {n} sequence(s) do not extract to the {anchor} "
             "{region} length of {want} nt (e.g. {ex}). refsens.py does no "
             "alignment and will not approximate; align these with MAFFT "
             "first, or pass --skip-nonconforming to drop them explicitly.")


class Fail(Exception):
    def __init__(self, msg, code=1):
        super().__init__(msg)
        self.code = code


def role_table():
    try:
        import phase4_distances as pd_
        return dict(pd_.REF_ROLE)
    except Exception:       # scipy etc. missing -> roles simply undeclared
        return {}


def read_fasta(path, contains=None, ids=None):
    if not os.path.exists(path):
        raise Fail(f"FASTA not found: {path}")
    out = []
    for rec in SeqIO.parse(path, "fasta"):
        if contains and contains not in rec.description:
            continue
        if ids and rec.id.split(".")[0] not in ids:
            continue
        out.append((rec.id, str(rec.seq).upper().replace("-", "")))
    return out


def fetch_accessions(accs):
    out = []
    for i, acc in enumerate(accs):
        if i:
            time.sleep(0.34)                       # <= 3 requests/s
        url = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?"
               + urllib.parse.urlencode({"db": "nuccore", "id": acc,
                                         "rettype": "fasta",
                                         "retmode": "text"}))
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                txt = r.read().decode()
        except Exception as e:
            raise Fail(f"NCBI fetch failed for {acc}: {e}")
        if not txt.startswith(">"):
            raise Fail(f"NCBI returned no FASTA for {acc}: {txt[:120]!r}")
        seq = "".join(l.strip() for l in txt.splitlines()[1:]).upper()
        out.append((acc, seq))
    return out


def load_benchmark(serotype):
    with open(BENCH_CSV, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["serotype"] == serotype:
                return float(r["between_cluster_iqr"])
    raise Fail(f"no benchmark for {serotype} in {BENCH_CSV}")


def extract(items, anchor, serotype, region, source):
    """-> (kept [(name, seq)], excluded [(name, reason)], nonconforming, want)."""
    want = (anchor["e_len_aa"] if region == "E"
            else anchor["prme_len_aa"]) * 3
    kept, excluded, nonconf = [], [], []
    for name, seq in items:
        row = px.process(name, seq, anchor, serotype, source)
        reg = row.get("E_nt" if region == "E" else "prME_nt", "")
        if len(reg) != want:
            nonconf.append((name, f"extracted {region} is {len(reg)} nt, "
                            f"anchor is {want} nt"
                            + (f" ({row['fail_reason']})"
                               if row.get("fail_reason") else "")))
            continue
        ok = row["e_pass"] and (region == "E" or row["prme_pass"])
        if not ok:
            excluded.append((name, row.get("fail_reason") or "prM-E length"))
            continue
        kept.append((name, reg.upper()))
    return kept, excluded, nonconf, want


def hamming(ref, mat):
    r = np.frombuffer(ref.encode(), dtype=np.uint8)
    return (mat != r).sum(1) / mat.shape[1]


def stats(d):
    q1, q3 = np.percentile(d, [25, 75])
    return {"n": int(d.size), "mean": float(d.mean()),
            "median": float(np.median(d)), "min": float(d.min()),
            "max": float(d.max()), "q1": float(q1), "q3": float(q3),
            "iqr": float(q3 - q1)}


def analyse(circ, refs):
    mat = np.frombuffer("".join(s for _, s in circ).encode(),
                        dtype=np.uint8).reshape(len(circ), -1)
    per = {n: hamming(s, mat) for n, s in refs}
    res = {n: stats(d) for n, d in per.items()}
    spread = None
    if len(refs) > 1:
        st = np.vstack([per[n] for n, _ in refs])
        sp = st.max(0) - st.min(0)
        spread = {"median": float(np.median(sp)), "max": float(sp.max())}
    return res, spread


def run(args):
    anchor = px.anchor_spec(px.ANCHORS[args.serotype])
    circ_in = read_fasta(args.circulating, args.header_contains)
    if not circ_in:
        raise Fail("no circulating sequences read")
    if os.path.exists(args.reference):
        ids = set(args.reference_ids.split(",")) if args.reference_ids else None
        ref_in = read_fasta(args.reference, args.reference_header_contains,
                            ids)
        ref_source = f"FASTA {args.reference}"
    else:
        accs = [a.strip() for a in args.reference.split(",") if a.strip()]
        ref_in = fetch_accessions(accs)
        ref_source = "NCBI nuccore efetch"
    if not ref_in:
        raise Fail("no reference sequences read")

    circ, c_ex, c_nc, want = extract(circ_in, anchor, args.serotype,
                                     args.region, "circulating")
    refs, r_ex, r_nc, _ = extract(ref_in, anchor, args.serotype,
                                  args.region, "reference")
    if r_nc or r_ex:
        msg = "reference(s) unusable: " + "; ".join(
            f"{n}: {w}" for n, w in r_nc + r_ex)
        if r_nc:
            msg += " -- " + MAFFT_MSG.format(
                n=len(r_nc), anchor=anchor["acc"], region=args.region,
                want=want, ex=r_nc[0][0])
        raise Fail(msg, 2 if r_nc else 1)
    if c_nc and not args.skip_nonconforming:
        raise Fail(MAFFT_MSG.format(n=len(c_nc), anchor=anchor["acc"],
                                    region=args.region, want=want,
                                    ex=c_nc[0][0]), 2)
    if not circ:
        raise Fail("no circulating sequence passed the extraction filter")

    res, spread = analyse(circ, refs)
    bench = args.benchmark_iqr
    bench_src = "--benchmark-iqr"
    if bench is None:
        bench = load_benchmark(args.serotype)
        bench_src = (f"{os.path.relpath(BENCH_CSV, ROOT)} "
                     f"(between_cluster_iqr, {args.serotype}, E-based, "
                     f"cluster proxy for genotype)")
    roles = role_table()
    if args.roles:
        roles.update(dict(kv.split("=", 1) for kv in args.roles.split(";")
                          if "=" in kv))
    r6 = lambda v: round(v, 6) if isinstance(v, float) else v  # noqa: E731
    out = {
        "tool": "refsens.py", "serotype": args.serotype,
        "region": args.region, "anchor": anchor["acc"],
        "region_length_nt": want,
        "reference_selected_by_tool": None,
        "note": "The tool never selects a reference; choosing is the user's "
                "job.",
        "circulating_input": len(circ_in), "circulating_used": len(circ),
        "excluded_by_filter": [{"name": n, "reason": w} for n, w in c_ex],
        "nonconforming_dropped": [{"name": n, "reason": w}
                                  for n, w in c_nc],
        "reference_source": ref_source,
        "references": [
            {"reference": n,
             "role": roles.get(n.split(".")[0],
                               "not declared (supplied by user)"),
             **{k: r6(v) for k, v in res[n].items()}} for n, _ in refs],
        "between_reference_spread":
            None if spread is None else {k: r6(v) for k, v in spread.items()},
        "benchmark_iqr": bench, "benchmark_source": bench_src,
        "comparable_ratio_threshold": args.comparable_ratio,
        "rule": RULE,
    }
    if spread is None:
        out["verdict"] = "NOT TESTABLE: fewer than 2 references supplied"
        out["ratio_median"] = out["ratio_max"] = out["rule_fires"] = None
    else:
        rm = spread["median"] / bench if bench > 0 else float("inf")
        rx = spread["max"] / bench if bench > 0 else float("inf")
        out["ratio_median"], out["ratio_max"] = round(rm, 6), round(rx, 6)
        fires = rm >= args.comparable_ratio
        out["rule_fires"] = bool(fires)
        out["verdict"] = (
            "RULE FIRES: reference choice matters for these sequences"
            if fires else
            "RULE DOES NOT FIRE: spread is below the comparability "
            "threshold relative to the benchmark IQR") + (
            f" (median spread / benchmark IQR = {rm:.4f}; threshold "
            f"{args.comparable_ratio})")
    return out


def render(o):
    L = ["refsens: reference-sensitivity report",
         "THE TOOL NEVER SELECTS A REFERENCE. It reports the spread between "
         "the references you supplied and each reference's role; choosing "
         "one is your job.",
         f"serotype {o['serotype']}  region {o['region']} "
         f"({o['region_length_nt']} nt, anchor {o['anchor']})  "
         f"no alignment performed (positionwise)",
         f"circulating: {o['circulating_input']} read, "
         f"{o['circulating_used']} used, "
         f"{len(o['excluded_by_filter'])} excluded by the project "
         f"filter, {len(o['nonconforming_dropped'])} dropped as "
         f"non-conforming length"]
    for e in o["excluded_by_filter"][:20]:
        L.append(f"  excluded {e['name']}: {e['reason']}")
    if len(o["excluded_by_filter"]) > 20:
        L.append(f"  ... {len(o['excluded_by_filter']) - 20} more")
    for e in o["nonconforming_dropped"]:
        L.append(f"  DROPPED (needs MAFFT) {e['name']}: {e['reason']}")
    L += [f"references from: {o['reference_source']}", "",
          "normalised Hamming distance, circulating -> reference",
          f"{'reference':<12}{'n':>6}{'mean':>10}{'median':>10}"
          f"{'min':>10}{'max':>10}{'Q1':>10}{'Q3':>10}{'IQR':>10}  role"]
    for r in o["references"]:
        L.append(f"{r['reference']:<12}{r['n']:>6}{r['mean']:>10.6f}"
                 f"{r['median']:>10.6f}{r['min']:>10.6f}{r['max']:>10.6f}"
                 f"{r['q1']:>10.6f}{r['q3']:>10.6f}{r['iqr']:>10.6f}  "
                 f"{r['role']}")
    L.append("")
    sp = o["between_reference_spread"]
    if sp is None:
        L.append("between-reference spread: not computable (1 reference)")
    else:
        L.append("between-reference spread per sequence (max - min over "
                 f"{len(o['references'])} references): "
                 f"median {sp['median']:.6f}  max {sp['max']:.6f}")
    L.append(f"benchmark IQR: {o['benchmark_iqr']:.6f}  "
             f"[{o['benchmark_source']}]")
    L.append(f"Rule: {o['rule']}")
    L.append(f"Verdict: {o['verdict']}")
    if o["ratio_max"] is not None:
        L.append(f"(information only: max spread / benchmark IQR = "
                 f"{o['ratio_max']:.4f})")
    return "\n".join(L)


def build_parser():
    p = argparse.ArgumentParser(
        prog="refsens.py", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--circulating", required=True,
                   help="FASTA of circulating sequences (full genomes, "
                        "prM-E or E; extracted by phase4_extract.process)")
    p.add_argument("--header-contains",
                   help="keep only circulating records whose FASTA header "
                        "contains this text (e.g. 'circulating')")
    p.add_argument("--reference", required=True,
                   help="a reference FASTA path, OR a comma-separated "
                        "accession list fetched from NCBI (3 req/s)")
    p.add_argument("--reference-ids",
                   help="comma-separated ids to keep from a reference FASTA")
    p.add_argument("--reference-header-contains",
                   help="keep only reference-FASTA records whose header "
                        "contains this text")
    p.add_argument("--serotype", required=True, choices=sorted(px.ANCHORS))
    p.add_argument("--region", required=True, choices=["E", "prME"])
    p.add_argument("--benchmark-iqr", type=float,
                   help="between-genotype IQR; default = serotype value in "
                        "data/distances/benchmark_summary.csv")
    p.add_argument("--comparable-ratio", type=float, default=COMPARABLE_RATIO,
                   help="pre-declared 'comparable' threshold on median "
                        "spread / benchmark IQR (default %(default)s)")
    p.add_argument("--roles", help="'ACC=role text;ACC2=role text' to "
                   "label supplied references")
    p.add_argument("--skip-nonconforming", action="store_true",
                   help="drop circulating sequences whose region is not the "
                        "anchor length instead of exiting (reported)")
    p.add_argument("--json", action="store_true", help="JSON output")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        out = run(args)
    except Fail as e:
        print(f"refsens: error: {e}", file=sys.stderr)
        return e.code
    print(json.dumps(out, indent=2, sort_keys=True) if args.json
          else render(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
