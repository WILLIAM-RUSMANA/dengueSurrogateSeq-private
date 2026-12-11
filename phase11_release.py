#!/usr/bin/env python3
"""
phase11_release.py -- assemble the reproducibility release.

Everything a reader needs to rebuild or contest this work, written to
release/ as plain text and CSV:

  release/ACCESSIONS_circulating.csv  every circulating genome accession, with
        serotype, whether it passed the extraction gate and the stricter
        ambiguity filter, and its named genotype
  release/ACCESSIONS_references.csv   every reference accession, its role, its
        provenance tier and verdict
  release/ACCESSIONS_all.txt          one accession per line, for bulk refetch
  release/CORPUS_papers.csv           the audited papers with PMID and DOI
  release/MANIFEST.csv                every result file with its size and
        SHA-256, so a rerun can be checked file by file
  release/RELEASE.md                  what is here, how to rebuild it, and
        which claim each file supports

Usage:  python phase11_release.py
"""
from __future__ import annotations

import csv
import hashlib
import os
import sys

OUT = "release"
DATA = "data"

# Result files the report cites.  Missing ones are reported, not skipped
# silently, because a manifest that omits what failed is worse than none.
MANIFEST_FILES = [
    "provenance.csv",
    "corpus.csv",
    os.path.join(DATA, "phase0_denv1_differences.csv"),
    os.path.join(DATA, "phase1_search_hits.csv"),
    os.path.join(DATA, "phase1_accession_hits.csv"),
    os.path.join(DATA, "phase1_paper_screen.csv"),
    os.path.join(DATA, "corpus_unclear_review.csv"),
    os.path.join(DATA, "huang2013_report.md"),
    os.path.join(DATA, "extracted", "extraction_report.csv"),
    os.path.join(DATA, "distances", "reference_summary.csv"),
    os.path.join(DATA, "distances", "benchmark_summary.csv"),
    os.path.join(DATA, "distances", "engineered_and_epitopes.csv"),
    os.path.join(DATA, "genotypes", "assignments.csv"),
    os.path.join(DATA, "genotypes", "benchmark_named.csv"),
    os.path.join(DATA, "genotypes", "decision_rule.csv"),
    os.path.join(DATA, "genotypes", "concordance_summary.csv"),
    os.path.join(DATA, "phase5_validation.md"),
    os.path.join(DATA, "denv1_passage_artifact.csv"),
    os.path.join(DATA, "epitopes_iedb_overlay.csv"),
    # stages new to report_content_2
    os.path.join(DATA, "benchmark2", "effect_sizes.csv"),
    os.path.join(DATA, "benchmark2", "benchmarks.csv"),
    os.path.join(DATA, "benchmark2", "decision_rule2.csv"),
    os.path.join(DATA, "benchmark2", "groupcount_sweep.csv"),
    os.path.join(DATA, "benchmark2", "variance_decomp.csv"),
    os.path.join(DATA, "benchmark2", "params.json"),
    os.path.join(DATA, "construct_gap.csv"),
    os.path.join(DATA, "provenance_tiers.csv"),
    os.path.join(DATA, "coverage", "harmonised_hits.csv"),
    os.path.join(DATA, "coverage", "source_overlap.csv"),
    os.path.join(DATA, "coverage", "capture_recapture.csv"),
    os.path.join(DATA, "coverage", "class_counts.csv"),
    os.path.join(DATA, "passage", "extra_records.csv"),
    os.path.join(DATA, "passage", "strain_identity_gate.csv"),
    os.path.join(DATA, "passage", "independent_deposit.csv"),
    os.path.join(DATA, "passage", "passage_convergence.csv"),
    os.path.join(DATA, "passage", "position_constraint.csv"),
]

CLAIM_OF = {
    "provenance.csv": "Table I: the provenance verdict for every TAK-003 "
                      "reference accession",
    "construct_gap.csv": "that every deposit carries the donor residue, not "
                         "the construct residue, at each documented position",
    "provenance_tiers.csv": "the three-tier model and what each verdict does "
                            "not establish",
    "decision_rule2.csv": "RQ4: the ratio and equivalence verdict on every "
                          "benchmark rung",
    "groupcount_sweep.csv": "that the Stage-2 denominator was group-count "
                            "dependent",
    "variance_decomp.csv": "the share of distance variance attributable to "
                           "reference choice",
    "capture_recapture.csv": "how much of the qualifying literature the "
                             "search reached",
    "harmonised_hits.csv": "every record the harmonised search retrieved, "
                           "with its class and the sources that found it",
    "independent_deposit.csv": "that the substitutions are specific to the "
                               "PDK-13 derivative, not a submission artefact",
    "passage_convergence.csv": "that an independent dog-kidney series changes "
                               "E at different positions",
    "position_constraint.csv": "natural variability and side-chain change at "
                               "each substituted position",
    "strain_identity_gate.csv": "that one candidate control was an identifier "
                                "collision and was excluded",
}


def sha256(path, blocks=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(blocks)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def circulating_accessions():
    """Accession, serotype, gate status and genotype for every genome."""
    gate = {}
    for r in read_csv(os.path.join(DATA, "extracted",
                                   "extraction_report.csv")):
        name = r.get("name") or r.get("circulating") or ""
        if not name or r.get("source") == "reference":
            continue
        gate[name] = r

    strict = {}
    for d in (1, 2, 3, 4):
        for r in read_csv(os.path.join(DATA, "distances",
                                       f"DENV{d}_E_to_references.csv")):
            strict[r["circulating"]] = f"DENV-{d}"

    geno = {}
    for r in read_csv(os.path.join(DATA, "genotypes", "assignments.csv")):
        geno[r["circulating"]] = r.get("genotype", "")

    rows = []
    for name in sorted(set(gate) | set(strict)):
        g = gate.get(name, {})
        rows.append({
            "accession": name,
            "serotype": strict.get(name) or g.get("serotype", ""),
            # extraction_report.csv names these e_pass / prme_pass; an
            # invented column name silently marks every sequence as failing
            "passed_E_gate": ("" if not g else
                              ("yes" if g.get("e_pass") == "True" else "no")),
            "passed_prME_gate": ("" if not g else
                                 ("yes" if g.get("prme_pass") == "True"
                                  else "no")),
            "e_aa_len": g.get("e_aa_len", ""),
            "used_in_distances": "yes" if name in strict else "no",
            "named_genotype": geno.get(name, ""),
        })
    return rows


def reference_accessions():
    tiers = {r["accession"]: r
             for r in read_csv(os.path.join(DATA, "provenance_tiers.csv"))}
    rows = []
    for r in read_csv("provenance.csv"):
        acc = r["accession"]
        t = tiers.get(acc, {})
        rows.append({
            "accession": acc,
            "serotype": r.get("serotype_per_record", ""),
            "used_as_reference_for": r.get("used_as_reference_for", ""),
            "cited_by_pmids": r.get("cited_by_pmids", ""),
            "record_strain": r.get("strain", ""),
            "documented_donor": r.get("expected_donor", ""),
            "verdict": r.get("verdict", ""),
            "provenance_tier": "Tier 2 (deposited stand-in)",
            "what_is_NOT_verified": t.get("what_is_NOT_verified", ""),
        })
    # the extra records brought in for the passage tests
    for r in read_csv(os.path.join(DATA, "passage", "extra_records.csv")):
        rows.append({
            "accession": r["accession"], "serotype": "DENV-1",
            "used_as_reference_for": "not a vaccine reference; control for "
                                     "the passage tests",
            "cited_by_pmids": "", "record_strain": r.get(
                "strain_or_isolate", ""),
            "documented_donor": "", "verdict": r.get("role", ""),
            "provenance_tier": "control record",
            "what_is_NOT_verified": "",
        })
    return rows


def corpus_papers():
    seen, rows = set(), []
    for r in read_csv("corpus.csv"):
        pmid = r.get("pmid", "")
        if not pmid or pmid in seen:
            continue
        seen.add(pmid)
        rows.append({"pmid": pmid, "doi": r.get("doi", ""),
                     "year": r.get("year", ""),
                     "journal": r.get("journal", ""),
                     "title": r.get("title", "")})
    return rows


def write_csv(rows, name, cols=None):
    path = os.path.join(OUT, name)
    if not rows:
        print(f"  WARNING: no rows for {name}; writing header only")
    cols = cols or (list(rows[0].keys()) if rows else ["note"])
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print(f"  wrote {path} ({len(rows)} rows)")


def main():
    os.makedirs(OUT, exist_ok=True)

    circ = circulating_accessions()
    refs = reference_accessions()
    papers = corpus_papers()
    write_csv(circ, "ACCESSIONS_circulating.csv")
    write_csv(refs, "ACCESSIONS_references.csv")
    write_csv(papers, "CORPUS_papers.csv")

    allacc = sorted({r["accession"] for r in circ}
                    | {r["accession"] for r in refs})
    with open(os.path.join(OUT, "ACCESSIONS_all.txt"), "w",
              encoding="utf-8") as fh:
        fh.write("\n".join(allacc) + "\n")
    print(f"  wrote {OUT}/ACCESSIONS_all.txt ({len(allacc)} accessions)")

    man, missing = [], []
    for f in MANIFEST_FILES:
        if not os.path.exists(f):
            missing.append(f)
            man.append({"file": f.replace("\\", "/"), "bytes": "",
                        "sha256": "", "status": "MISSING",
                        "supports_claim": CLAIM_OF.get(os.path.basename(f),
                                                       "")})
            continue
        man.append({"file": f.replace("\\", "/"),
                    "bytes": os.path.getsize(f),
                    "sha256": sha256(f), "status": "present",
                    "supports_claim": CLAIM_OF.get(os.path.basename(f), "")})
    write_csv(man, "MANIFEST.csv")
    if missing:
        print(f"  {len(missing)} manifest file(s) MISSING:")
        for f in missing:
            print(f"    - {f}")

    n_strict = sum(1 for r in circ if r["used_in_distances"] == "yes")
    L = [
        "# Reproducibility release\n",
        "Everything needed to rebuild or contest the results, with no "
        "network access except where a stage says otherwise.\n",
        "## What is here\n",
        "| file | contents |", "|---|---|",
        f"| `ACCESSIONS_circulating.csv` | {len(circ)} circulating genome "
        f"accessions, of which {n_strict} pass the stricter ambiguity filter "
        f"and enter the distance results |",
        f"| `ACCESSIONS_references.csv` | {len(refs)} reference and control "
        f"accessions with tier, verdict and what each verdict does not "
        f"establish |",
        "| `ACCESSIONS_all.txt` | one accession per line, for bulk refetch |",
        f"| `CORPUS_papers.csv` | {len(papers)} audited papers with PMID and "
        f"DOI |",
        f"| `MANIFEST.csv` | {len(man)} result files with size and SHA-256 |",
        "\n## Rebuilding\n",
        "```",
        "pip install -r requirements.txt",
        "python run_all.py --list        # the stages, in order",
        "python run_all.py --dry-run     # what would run, nothing executed",
        "python run_all.py               # offline stages, reusing committed "
        "results",
        "python report/make_figures.py   # figures of the Stage-2 results",
        "python report/make_figures2.py  # figures new to report_content_2",
        "python phase11_release.py       # regenerate this release",
        "```\n",
        "Three stages need the network and refuse to run without "
        "`--allow-network`: `phase9_corpus_coverage.py` (PubMed, Europe PMC, "
        "Crossref), `phase10_passage_biology.py` (five GenBank records) and "
        "the original download stages. Each caches its responses, so a second "
        "run is offline and byte-identical.\n",
        "`phase7_benchmark.py` is deterministic given its seed: "
        "`--boot 2000 --seed 20260101` reproduces the published confidence "
        "intervals exactly.\n",
        "## Which file supports which claim\n",
        "| file | claim |", "|---|---|",
    ]
    for r in man:
        if r["supports_claim"]:
            L.append(f"| `{r['file']}` | {r['supports_claim']} |")
    L += [
        "\n## Not redistributed\n",
        "Third-party article PDFs are not included: redistributing published "
        "PDFs is a licensing matter independent of file size. Every one is "
        "identified by DOI in `CORPUS_papers.csv`. Raw genome FASTA and the "
        "genotype panel cache are regenerable from the accession lists here "
        "and are left out for size.\n",
    ]
    if missing:
        L += ["## Missing at build time\n",
              "These files are listed in the manifest with status MISSING; "
              "the stage that writes each one had not been run when this "
              "release was assembled.\n"]
        L += [f"- `{f}`" for f in missing] + [""]

    with open(os.path.join(OUT, "RELEASE.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    print(f"  wrote {OUT}/RELEASE.md")
    print("\nphase11_release: done")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
