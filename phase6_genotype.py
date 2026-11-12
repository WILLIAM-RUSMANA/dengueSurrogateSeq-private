#!/usr/bin/env python3
"""
PHASE 6 -- Label-based genotype assignment, replacing the cluster proxy.

Why this exists
---------------
Phase 4 step 5 needed a between-genotype distance distribution as the
benchmark against which the between-reference spread is judged. NCBI Virus
genotype labels were unusable for the Phase 3 set: its `Genotype_s` field
carries the SEROTYPE digit, and a genotype was parseable from free-text
`Note_s` for only 3%/0%/24%/3% of DENV-1/2/3/4 records in scope. Phase 4
therefore used clusters derived from the distance matrix itself, which is a
proxy whose correspondence to named genotypes was never established.

Searching GenBank globally rather than within the Phase 3 country/date window
changes the picture: once records whose "genotype" text merely restates the
serotype are discarded, a substantial number of full-length records carry a
genuine genotype designation in their own annotation. Those become a labelled
reference panel.

Method
------
1. Pull full-length records per serotype from NCBI Virus with their
   `Note_s`, `Isolate_s` and `Definition_s` text.
2. Parse a genotype designation, discarding any label that is merely the
   serotype digit, and normalise sub-genotypes (IIIB -> III) to parent level,
   which is the granularity a between-genotype benchmark needs.
3. Cap the panel at PANEL_CAP records per genotype so no single
   over-deposited genotype dominates; the cap is reported.
4. Fetch panel FASTA from Entrez, extract E with the SAME Phase 4 pipeline
   (anchor projection) so panel and circulating sequences are treated
   identically.
5. Align panel + circulating per serotype with MAFFT, assign each circulating
   sequence the genotype of its nearest panel member, and record the margin
   to the nearest member of any OTHER genotype as an assignment-confidence
   measure.
6. Recompute the between-genotype distance IQR from those labels, and compare
   it against both the Phase 4 cluster proxy and the between-reference spread.

Nothing is assigned from memory: every label originates in a GenBank record's
own annotation text, and the text that produced it is kept in the output.

Usage:  python3 phase6_genotype.py [--serotype DENV-2]
Output: data/genotype/panel_<sero>.csv, assignments_<sero>.csv
        data/genotype/genotype_benchmark.csv
        data/genotype/phase6_report.md
"""

import csv
import io
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd
from Bio import SeqIO

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from phase4_extract import ANCHORS, anchor_spec, process  # noqa: E402

VV = "https://www.ncbi.nlm.nih.gov/genomes/VirusVariation/vvsearch2/"
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
OUT_DIR = os.path.join("data", "genotype")
EX_DIR = os.path.join("data", "extracted")
DI_DIR = os.path.join("data", "distances")
GAP = ord("-")
BATCH = 150
PANEL_CAP = 120          # max panel records per genotype, per serotype
MIN_PER_GENOTYPE = 4     # a genotype needs at least this many to be a panel

TAXIDS = {"DENV-1": 11053, "DENV-2": 11060, "DENV-3": 11069, "DENV-4": 11070}

# Genotype designations as they are actually written in GenBank free text.
GENO_RE = re.compile(
    r"genotype[:\s_-]*"
    r"(?:(?:DENV?|D)[-\s]?[1-4][\s_-]*)?"            # optional serotype prefix
    r"((?:I{1,3}V?|IV|VI?|V)[A-D]?"                  # Roman numeral + subclade
    r"|Cosmopolitan|Sylvatic"
    r"|Asian[\s/]*(?:American|I{1,3})?"
    r"|American[\s/]*(?:Asian)?"
    r"|Indian[\s\w]*)",
    re.I)

ROMAN = {"I", "II", "III", "IV", "V", "VI"}


def norm_genotype(raw):
    """Normalise a parsed label to parent genotype, or None if unusable."""
    if not raw:
        return None
    g = re.sub(r"[\s_]+", " ", raw.strip()).upper().rstrip("-/ ")
    if not g or g.isdigit():
        return None                       # bare serotype digit: not a genotype
    if g.startswith("COSMOPOLITAN"):
        return "Cosmopolitan"
    if g.startswith("SYLVATIC"):
        return "Sylvatic"
    if "ASIAN" in g and "AMERICAN" in g:
        return "Asian/American"
    if g.startswith("ASIAN"):
        m = re.search(r"\b(I{1,3})\b", g)
        return f"Asian {m.group(1)}" if m else "Asian"
    if g.startswith("AMERICAN"):
        return "American"
    if g.startswith("INDIAN"):
        return "Cosmopolitan"             # Indian subcontinent lineage
    m = re.match(r"(I{1,3}V?|IV|VI|V)[A-D]?$", g)
    if m and m.group(1) in ROMAN:
        return m.group(1)                 # drop subclade letter
    return None


def get(url, timeout=300):
    for attempt in range(4):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "dengue-surrogate-audit/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as exc:  # noqa: BLE001
            if attempt == 3:
                print(f"    FAILED: {exc}", file=sys.stderr)
                return None
            time.sleep(2 ** (attempt + 1))
    return None


def harvest_labels(sero):
    """Full-length records for a serotype with a parseable genotype label."""
    cache = os.path.join(OUT_DIR, f"labels_{sero}.csv")
    if os.path.exists(cache) and os.path.getsize(cache) > 500:
        return pd.read_csv(cache, dtype=str)
    params = [
        ("q", "*:*"),
        ("fq", '{!tag=SeqType_s}SeqType_s:("Nucleotide")'),
        ("fq", f"VirusLineageId_ss:({TAXIDS[sero]})"),
        ("fq", "SLen_i:[10000 TO 11000]"),
        ("cmd", "download"), ("dlfmt", "csv"),
        ("fl", "id,AccVer_s,Note_s,Isolate_s,Definition_s,Country_s,"
               "CollectionYear_i,SLen_i"),
        ("rows", 20000), ("sort", "id asc"),
    ]
    raw = get(VV + "?" + urllib.parse.urlencode(params, doseq=True))
    if raw is None:
        return pd.DataFrame()
    rows = []
    for r in csv.DictReader(io.StringIO(raw.decode("utf8", "replace"))):
        blob = " ".join(str(r.get(k) or "")
                        for k in ("Note_s", "Isolate_s", "Definition_s"))
        m = GENO_RE.search(blob)
        g = norm_genotype(m.group(1)) if m else None
        if not g:
            continue
        rows.append({
            "accession": (r.get("AccVer_s") or r.get("id") or "").strip(),
            "genotype": g,
            "raw_label": m.group(0)[:80],
            "country": r.get("Country_s") or "",
            "year": r.get("CollectionYear_i") or "",
            "length": r.get("SLen_i") or "",
        })
    df = pd.DataFrame(rows)
    os.makedirs(OUT_DIR, exist_ok=True)
    df.to_csv(cache, index=False)
    return df


def fetch_fasta(accs, path):
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        return path
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        for i in range(0, len(accs), BATCH):
            q = urllib.parse.urlencode({
                "db": "nuccore", "id": ",".join(accs[i:i + BATCH]),
                "rettype": "fasta", "retmode": "text"})
            d = get(f"{EFETCH}?{q}")
            if d:
                fh.write(d)
            print(f"      batch {i//BATCH+1}/"
                  f"{(len(accs)+BATCH-1)//BATCH}", flush=True)
            time.sleep(1)
    os.replace(tmp, path)
    return path


def mafft(src, dst):
    if os.path.exists(dst) and os.path.getsize(dst) > 1000:
        return dst
    print(f"      MAFFT -> {os.path.basename(dst)}", flush=True)
    with open(dst, "w") as fh:
        p = subprocess.run(["mafft", "--auto", "--quiet", "--thread", "-1",
                            src], stdout=fh, stderr=subprocess.PIPE)
    if p.returncode != 0:
        sys.exit(f"MAFFT failed: {p.stderr.decode()[:300]}")
    return dst


def to_matrix(seqs):
    L = len(seqs[0])
    return np.frombuffer("".join(seqs).encode(), dtype=np.uint8).reshape(
        len(seqs), L)


def dist_block(a, b, chunk=48):
    """Normalised Hamming distance, rows of a vs rows of b."""
    out = np.zeros((a.shape[0], b.shape[0]), dtype=np.float32)
    for i in range(0, a.shape[0], chunk):
        blk = a[i:i + chunk][:, None, :]
        valid = (blk != GAP) & (b[None, :, :] != GAP)
        mism = (blk != b[None, :, :]) & valid
        cnt = valid.sum(2)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[i:i + chunk] = np.where(cnt > 0,
                                        mism.sum(2) / np.maximum(cnt, 1),
                                        np.nan)
    return out


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    only = None
    if "--serotype" in sys.argv:
        only = sys.argv[sys.argv.index("--serotype") + 1]
    anchors = {s: anchor_spec(a) for s, a in ANCHORS.items()}
    bench_rows, report = [], []

    phase4 = {}
    p4 = os.path.join(DI_DIR, "benchmark_summary.csv")
    if os.path.exists(p4):
        for _, r in pd.read_csv(p4).iterrows():
            phase4[r["serotype"]] = r

    for sero in TAXIDS:
        if only and sero != only:
            continue
        print(f"\n[{sero}]")
        lab = harvest_labels(sero)
        if lab.empty:
            print("  no labelled records harvested")
            continue
        counts = lab.genotype.value_counts()
        print(f"  harvested {len(lab)} labelled full-length records")
        print(f"  genotypes: {dict(counts)}")

        keep = counts[counts >= MIN_PER_GENOTYPE].index.tolist()
        panel = pd.concat(
            [d.head(PANEL_CAP) for _, d in
             lab[lab.genotype.isin(keep)].groupby("genotype")],
            ignore_index=True)
        print(f"  panel: {len(panel)} records over {len(keep)} genotypes "
              f"(cap {PANEL_CAP}/genotype, min {MIN_PER_GENOTYPE})")
        panel.to_csv(os.path.join(OUT_DIR, f"panel_{sero}.csv"), index=False)

        # panel sequences, extracted with the Phase 4 pipeline
        tag = sero.replace("-", "")
        pf = fetch_fasta(panel.accession.tolist(),
                         os.path.join(OUT_DIR, f"panel_{tag}.fasta"))
        gmap = dict(zip(panel.accession.str.replace(r"\.\d+$", "", regex=True),
                        panel.genotype))
        anchor = anchors[sero]
        pe = os.path.join(OUT_DIR, f"panel_{tag}_E.fasta")
        if not (os.path.exists(pe) and os.path.getsize(pe) > 1000):
            n_ok = 0
            with open(pe, "w") as fh:
                for rec in SeqIO.parse(pf, "fasta"):
                    acc = rec.id.split()[0]
                    base = re.sub(r"\.\d+$", "", acc)
                    g = gmap.get(base)
                    if not g:
                        continue
                    row = process(acc, str(rec.seq), anchor, sero, "panel")
                    if not row.get("e_pass"):
                        continue
                    fh.write(f">{base}|{g}\n{row['E_nt']}\n")
                    n_ok += 1
            print(f"  panel E extracted: {n_ok}")

        # combine with the circulating set already extracted in Phase 4
        circ_src = os.path.join(EX_DIR, f"{tag}_E.fasta")
        comb = os.path.join(OUT_DIR, f"combined_{tag}_E.fasta")
        if not (os.path.exists(comb) and os.path.getsize(comb) > 1000):
            with open(comb, "w") as fh:
                for rec in SeqIO.parse(pe, "fasta"):
                    fh.write(f">PANEL|{rec.id}\n{rec.seq}\n")
                for rec in SeqIO.parse(circ_src, "fasta"):
                    if "circulating" not in rec.description:
                        continue
                    fh.write(f">CIRC|{rec.id}\n{rec.seq}\n")
        aln = mafft(comb, os.path.join(OUT_DIR, f"combined_{tag}_E.aln.fasta"))

        names, seqs = [], []
        for rec in SeqIO.parse(aln, "fasta"):
            names.append(rec.id)
            seqs.append(str(rec.seq).upper())
        mat = to_matrix(seqs)
        pidx = [i for i, n in enumerate(names) if n.startswith("PANEL|")]
        cidx = [i for i, n in enumerate(names) if n.startswith("CIRC|")]
        pgeno = [names[i].split("|")[2] for i in pidx]
        print(f"  aligned {len(names)} sequences, {mat.shape[1]} columns "
              f"({len(pidx)} panel, {len(cidx)} circulating)")

        # ---- assignment: nearest panel member ----
        D = dist_block(mat[cidx], mat[pidx])
        garr = np.array(pgeno)
        assign, rows = [], []
        for k, ci in enumerate(cidx):
            d = D[k]
            if not np.isfinite(d).any():
                assign.append(None)
                continue
            j = int(np.nanargmin(d))
            g = garr[j]
            other = d[garr != g]
            margin = (float(np.nanmin(other)) - float(d[j])
                      if np.isfinite(other).any() else float("nan"))
            assign.append(g)
            rows.append({
                "serotype": sero,
                "circulating": names[ci].split("|", 1)[1],
                "assigned_genotype": g,
                "nearest_panel": names[pidx[j]].split("|")[1],
                "distance_to_nearest": f"{d[j]:.6f}",
                "margin_to_other_genotype": "" if np.isnan(margin)
                                            else f"{margin:.6f}",
            })
        adf = pd.DataFrame(rows)
        adf.to_csv(os.path.join(OUT_DIR, f"assignments_{sero}.csv"),
                   index=False)
        ac = adf.assigned_genotype.value_counts()
        print(f"  assigned: {dict(ac)}")
        amb = (adf.margin_to_other_genotype.replace("", np.nan)
               .astype(float) < 0.005).sum()
        print(f"  assignments with margin < 0.005 (ambiguous): {amb}"
              f"/{len(adf)}")

        # ---- between-genotype benchmark from real labels ----
        lab_arr = np.array(assign, dtype=object)
        ok = np.array([a is not None for a in lab_arr])
        sel = [cidx[i] for i in range(len(cidx)) if ok[i]]
        labs = lab_arr[ok]
        CC = dist_block(mat[sel], mat[sel])
        iu = np.triu_indices(len(sel), k=1)
        same = labs[:, None] == labs[None, :]
        between = CC[iu][~same[iu]]
        within = CC[iu][same[iu]]
        between = between[np.isfinite(between)]
        within = within[np.isfinite(within)]

        bq1 = bq3 = bmed = biqr = float("nan")
        if between.size:
            bq1, bq3 = np.percentile(between, [25, 75])
            bmed, biqr = float(np.median(between)), float(bq3 - bq1)
            print(f"  BETWEEN-GENOTYPE (real labels): median {bmed:.5f}, "
                  f"IQR {biqr:.5f} (Q1 {bq1:.5f}, Q3 {bq3:.5f}), "
                  f"n={between.size} pairs")
        if within.size:
            print(f"  within-genotype: median {np.median(within):.5f}, "
                  f"n={within.size} pairs")

        p4r = phase4.get(sero)
        proxy_iqr = (float(p4r["between_cluster_iqr"])
                     if p4r is not None
                     and pd.notna(p4r.get("between_cluster_iqr"))
                     else float("nan"))
        spread = (float(p4r["between_reference_spread_median_tak003"])
                  if p4r is not None
                  and pd.notna(p4r.get("between_reference_spread_median_tak003"))
                  else float("nan"))
        ratio = spread / biqr if (biqr and not np.isnan(biqr)
                                  and not np.isnan(spread)) else float("nan")
        verdict = ("not testable - one TAK-003 candidate reference only"
                   if np.isnan(spread)
                   else ("RULE FIRES" if ratio >= 1 else "rule does not fire"))
        print(f"  decision rule vs real labels: spread {spread:.5f} / "
              f"IQR {biqr:.5f} = {ratio:.3f} -> {verdict}")

        bench_rows.append({
            "serotype": sero,
            "panel_records": len(pidx),
            "panel_genotypes": len(set(pgeno)),
            "panel_cap_per_genotype": PANEL_CAP,
            "circulating_assigned": int(ok.sum()),
            "assigned_genotype_counts": "; ".join(
                f"{k}={v}" for k, v in ac.items()),
            "ambiguous_margin_lt_0.005": int(amb),
            "between_genotype_median": f"{bmed:.6f}",
            "between_genotype_q1": f"{bq1:.6f}",
            "between_genotype_q3": f"{bq3:.6f}",
            "between_genotype_iqr": f"{biqr:.6f}",
            "within_genotype_median": (f"{np.median(within):.6f}"
                                       if within.size else ""),
            "phase4_cluster_proxy_iqr": ("" if np.isnan(proxy_iqr)
                                         else f"{proxy_iqr:.6f}"),
            "between_reference_spread_tak003": ("" if np.isnan(spread)
                                                else f"{spread:.6f}"),
            "spread_over_iqr": "" if np.isnan(ratio) else f"{ratio:.4f}",
            "decision_rule": verdict,
        })
        report.append((sero, counts, ac, bmed, biqr, proxy_iqr, spread,
                       ratio, verdict, len(pidx), len(set(pgeno)), amb,
                       len(adf)))

    if bench_rows:
        path = os.path.join(OUT_DIR, "genotype_benchmark.csv")
        keys = sorted({k for r in bench_rows for k in r})
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(bench_rows)
        print(f"\nwrote {path}")

        md = ["# Phase 6 -- label-based genotype benchmark", "",
              "Replaces the Phase 4 cluster proxy. Every genotype label "
              "originates in a GenBank record's own annotation text; the "
              "parsed text is kept in `panel_<serotype>.csv`. Labels that "
              "merely restate the serotype are discarded, and sub-genotypes "
              "are normalised to parent level.", "",
              f"Panel cap: {PANEL_CAP} records per genotype per serotype; a "
              f"genotype needs at least {MIN_PER_GENOTYPE} records to form a "
              f"panel.", "",
              "| serotype | panel | genotypes | assigned | between-genotype "
              "IQR (real) | cluster proxy IQR (Phase 4) | between-ref spread "
              "| ratio | decision rule |",
              "|---|---|---|---|---|---|---|---|---|"]
        for (sero, counts, ac, bmed, biqr, proxy, spread, ratio, verdict,
             npan, ngen, amb, ntot) in report:
            md.append(
                f"| {sero} | {npan} | {ngen} | {ntot} | {biqr:.5f} | "
                f"{'-' if np.isnan(proxy) else f'{proxy:.5f}'} | "
                f"{'-' if np.isnan(spread) else f'{spread:.5f}'} | "
                f"{'-' if np.isnan(ratio) else f'{ratio:.3f}'} | "
                f"{verdict} |")
        md += ["", "## Assigned genotype composition", ""]
        for (sero, counts, ac, *_rest) in report:
            md.append(f"- **{sero}**: " + ", ".join(
                f"{k} = {v}" for k, v in ac.items()))
        with open(os.path.join(OUT_DIR, "phase6_report.md"), "w") as fh:
            fh.write("\n".join(md) + "\n")
        print(f"wrote {os.path.join(OUT_DIR, 'phase6_report.md')}")


if __name__ == "__main__":
    main()
