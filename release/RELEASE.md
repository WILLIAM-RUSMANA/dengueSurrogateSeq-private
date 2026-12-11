# Reproducibility release

Everything needed to rebuild or contest the results, with no network access except where a stage says otherwise.

## What is here

| file | contents |
|---|---|
| `ACCESSIONS_circulating.csv` | 2168 circulating genome accessions, of which 2062 pass the stricter ambiguity filter and enter the distance results |
| `ACCESSIONS_references.csv` | 22 reference and control accessions with tier, verdict and what each verdict does not establish |
| `ACCESSIONS_all.txt` | one accession per line, for bulk refetch |
| `CORPUS_papers.csv` | 12 audited papers with PMID and DOI |
| `MANIFEST.csv` | 36 result files with size and SHA-256 |

## Rebuilding

```
pip install -r requirements.txt
python run_all.py --list        # the stages, in order
python run_all.py --dry-run     # what would run, nothing executed
python run_all.py               # offline stages, reusing committed results
python report/make_figures.py   # figures of the Stage-2 results
python report/make_figures2.py  # figures new to report_content_2
python phase11_release.py       # regenerate this release
```

Three stages need the network and refuse to run without `--allow-network`: `phase9_corpus_coverage.py` (PubMed, Europe PMC, Crossref), `phase10_passage_biology.py` (five GenBank records) and the original download stages. Each caches its responses, so a second run is offline and byte-identical.

`phase7_benchmark.py` is deterministic given its seed: `--boot 2000 --seed 20260101` reproduces the published confidence intervals exactly.

## Which file supports which claim

| file | claim |
|---|---|
| `provenance.csv` | Table I: the provenance verdict for every TAK-003 reference accession |
| `data/benchmark2/decision_rule2.csv` | RQ4: the ratio and equivalence verdict on every benchmark rung |
| `data/benchmark2/groupcount_sweep.csv` | that the Stage-2 denominator was group-count dependent |
| `data/benchmark2/variance_decomp.csv` | the share of distance variance attributable to reference choice |
| `data/construct_gap.csv` | that every deposit carries the donor residue, not the construct residue, at each documented position |
| `data/provenance_tiers.csv` | the three-tier model and what each verdict does not establish |
| `data/coverage/harmonised_hits.csv` | every record the harmonised search retrieved, with its class and the sources that found it |
| `data/coverage/capture_recapture.csv` | how much of the qualifying literature the search reached |
| `data/passage/strain_identity_gate.csv` | that one candidate control was an identifier collision and was excluded |
| `data/passage/independent_deposit.csv` | that the substitutions are specific to the PDK-13 derivative, not a submission artefact |
| `data/passage/passage_convergence.csv` | that an independent dog-kidney series changes E at different positions |
| `data/passage/position_constraint.csv` | natural variability and side-chain change at each substituted position |

## Not redistributed

Third-party article PDFs are not included: redistributing published PDFs is a licensing matter independent of file size. Every one is identified by DOI in `CORPUS_papers.csv`. Raw genome FASTA and the genotype panel cache are regenerable from the accession lists here and are left out for size.

