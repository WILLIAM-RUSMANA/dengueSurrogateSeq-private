# Silent Surrogates: a reference-sequence audit of TAK-003 dengue vaccine-match studies

Published studies that measure how far circulating dengue viruses have drifted from the
TAK-003 (Qdenga) vaccine compare them against GenBank records, because the manufacturer
never deposited the vaccine's prM/E sequences. This project audits those stand-in
("surrogate") records and measures whether the choice matters.

What it found (current report: `report/report_4.tex`; phase-by-phase working: `findings.md`,
which records the earlier run and so carries some superseded numbers):

- A harmonised PubMed / Europe PMC / Crossref search (2020–2026) returned 1,288 unique
  papers; of the 816 full texts retrieved, **five name a GenBank accession for TAK-003, four
  of them without declaring that the record is a stand-in**. The earlier PubMed-only pass in
  `findings.md` reports 12 vaccine-match papers and 108 accessions.
- The DENV-1 reference in use (AF180818) is a PDK-13 passage derivative, not the donor;
  the DENV-2 record U87411 is the unattenuated parent (strain 16681). They differ from the
  documented donors by 5 E amino acids (DENV-1) and 1 E nucleotide (DENV-2).
- **No public record is the vaccine.** The construct is documented to differ from its donor
  strains at four prM/E sites, and every deposit carries the donor residue at all four.
- **Six mislabelled GenBank genomes were hiding most of the effect.** A serotype-identity gate
  quarantined seven records (six cross-serotype mislabels from one submission batch, plus one
  sylvatic DENV-2). After removal, the share of distance variance attributable to reference
  choice rose from 1.4% to 24.6% at the nucleotide level and 3.2% to 38.1% at the protein level.
- **The answer depends on the scale.** The DENV-1 reference error is 3.6% of between-genotype
  nucleotide divergence but 100% of within-genotype protein divergence, and it changes an
  exact published identity count (Sittikul et al. 2026) outright. The project's original
  decision rule is reported with every verdict it gives — it does not fire on the earlier
  uncleaned data (ratio 0.06 for DENV-1), fires on the cleaned data with an IQR denominator
  (0.556), and does not fire with a median denominator (0.0362). That instability is itself a
  finding: the denominator moved by a factor of 18.6 as the cluster count varied, which is why
  `report_4.tex` bases the inference on a benchmark ladder instead.
- Null, uncertain and contrary-to-background results are reported, not hidden (see the
  last section of `findings.md`).

## Quick start (no network, no MAFFT needed)

The repository already contains every result file, so the pipeline can be demonstrated
without downloading anything.

```bash
pip install -r requirements.txt     # tested on Python 3.14.6 (Windows 11) and 3.13 (Linux)
python run_all.py --list            # the stages, in order, and what each produces
python run_all.py --dry-run         # what a run WOULD do, runs nothing
python run_all.py                   # runs only what is not already up to date
python -m pytest tests/test_refsens.py -q     # offline tests of refsens.py (~30 s)
python report/make_figures3.py      # redraws the current report's figures into report/figures_v3/
```

`run_all.py` calls each script by subprocess with the same interpreter, skips a stage whose
outputs already exist, never touches the network unless you pass `--allow-network`, and
exits non-zero on failure (1 = a stage failed, 2 = a needed stage was blocked). Options:
`--from STAGE`, `--to STAGE`, `--only A,B`, `--force` (needs a window; overwrites committed
results), `--allow-network`, `--keep-going`.

## Run order

Run order is the one at the top of `findings.md`, plus two earlier week-1 scripts and two
later additions. Stage ids are the names `run_all.py` uses.

| stage | script | produces | needs network? |
|---|---|---|---|
| audit | `audit.py` | `audit_report.md` (week-1 audit of the 8 surrogate records in `surrogates.gb`) | no |
| phase0a | `phase0_af180818.py` | stdout only (legacy week-1 script; its text still says AF180817 is absent, which is out of date; runs only with `--only phase0a`) | no |
| phase0 | `compare_denv1_refs.py` | `data/phase0_denv1_differences.csv` (AF180817 vs AF180818, by region) | only if `data/genbank/AF18081{7,8}.gb` missing |
| phase1a | `phase1_pubmed_search.py` | `data/phase1_search_hits.csv` (live PubMed query, 2020 onward) | **yes** |
| phase1b | `phase1_fetch_fulltext.py` | `data/phase1_fulltext_index.csv`, `data/fulltext/*.xml` (gitignored) | **yes** |
| phase1c | `phase1_screen_accessions.py` | `data/phase1_accession_hits.csv`, `data/phase1_paper_screen.csv` | no (needs `data/fulltext/`) |
| phase1d | `phase1_build_corpus.py` | `corpus.csv`, `data/phase1_corpus_notes.md` | no (needs `data/fulltext/`) |
| phase2 | `phase2_provenance.py` | `provenance.csv` (verdict per reference accession), `data/genbank/*.gb` | only if a `.gb` is missing |
| phase2b | `phase2_huang2013.py` | `data/huang2013_report.md` (what the construction paper states) | only if the cached XML is missing |
| phase3 | `phase3_download.py` | `data/ncbi_virus/DENV{1-4}.fasta` + metadata + `QUERY.txt` (2,168 genomes) | **yes** (~23 MB) |
| phase4a | `phase4_extract.py` | `data/extracted/*.fasta`, `extraction_report.csv` (prM/E extraction + validation gate) | no (needs phase3 FASTA) |
| phase4b | `phase4_distances.py` | `data/distances/*` (distances, benchmark, epitope overlay), `data/aligned/*` | no; **MAFFT only if `data/aligned/` is missing** |
| phase5 | `phase5_validation.py` | `data/phase5_validation.md` (negative control, published-number reproduction) | only if a cached `.gb` is missing |
| phase6 | `phase6_genotypes.py` | `data/genotypes/*` (label-based genotype benchmark; milestone M8) | **yes** |
| phase7 | `phase7_benchmark.py` | `data/benchmark2/*` (corrected RQ4 statistic: benchmark ladder, bootstrap CIs, equivalence test, group-count diagnostic) | no |
| phase8 | `phase8_construct_gap.py` | `data/construct_gap.csv`, `data/provenance_tiers.csv`, `data/CONSTRUCT_GAP.md` (documented construct-vs-donor differences, checked in every deposit) | no |
| phase9 | `phase9_corpus_coverage.py` | `data/coverage/*` (harmonised PubMed/Europe PMC/Crossref search, full-text screen, capture-recapture coverage) | **yes**, then cached |
| phase10 | `phase10_passage_biology.py` | `data/passage/*` (independent-deposit control, independent PDK passage series, per-position constraint) | **yes**, then cached |
| phase11 | `phase11_release.py` | `release/*` (accession lists, corpus paper list, SHA-256 manifest) | no |
| figures2 | `report/make_figures2.py` | the four figures new to `report_2.tex` | no |
| refsens | `refsens.py` | stdout (reference-sensitivity tool; `run_all.py` runs a DENV-2 parity demo; milestone M9) | only for accession references |
| tests | `pytest` | `tests/test_refsens.py` | no |

Stages 7–11 produce the results that distinguish `report_2.tex` from `report.tex`. Each
caches whatever it downloads, so only the first run of phase9 and phase10 needs the network;
afterwards both run offline and reproduce byte-identical outputs. `phase7_benchmark.py` is
deterministic given its seed — `--boot 2000 --seed 20260101` is what the report cites.

`phase6_genotypes.py` and `refsens.py` come from later milestones. If a script is absent from
a checkout, `run_all.py` reports that stage as ABSENT and carries on.

### Supplementary analyses (run directly, not stages of `run_all.py`)

These four scripts close the milestones M2 and M7 partial items. They are one-shot
analyses that read committed outputs and write new evidence files; none of them changes
`corpus.csv`, `provenance.csv` or anything under `data/distances/`. Their combined
write-up is `data/M2_M7_REPORT.md`.

| script | what it makes | network |
|---|---|---|
| `phase1_reclassify.py` | `data/corpus_unclear_review.csv` — review of the 77 `UNCLEAR` corpus rows (M2) | only to re-fetch one PMC full text |
| `phase1_substitute_search.py` | `data/substitute_search_candidates.csv` — Europe PMC / Crossref searches run as a *substitute for* Scopus, which is not accessible (M2) | **yes** |
| `m7_iedb_overlay.py` | `data/epitopes_iedb.csv`, `data/epitopes_iedb_overlay.csv` — IEDB dengue E epitopes and their overlay on the distance tables (M7) | **yes** |
| `m7_passage_artifact.py` | `data/denv1_passage_artifact.csv` — AF180818 vs AF180817 vs circulating residues at the five differing E positions | no |

```bash
python phase1_reclassify.py
python m7_passage_artifact.py        # offline, seconds
python m7_iedb_overlay.py            # downloads the IEDB export
python phase1_substitute_search.py   # literature APIs; Semantic Scholar may rate-limit
```

Stages whose outputs are present are skipped. `phase3` is reported "NOT NEEDED" while the
downstream `data/extracted/` outputs exist, because it only rebuilds the gitignored raw data.

Warning on `--force`: it rewrites committed result files. In particular, `phase4_extract.py`
silently produces reference-only output if `data/ncbi_virus/*.fasta` is absent, so
`run_all.py` refuses to run it until phase3 has been run.

## Environment

- Python 3.13 or later (last run on 3.14.6, Windows 11; the original Linux run
  used 3.13).
- `pip install -r requirements.txt` installs the pinned versions: biopython 1.88,
  numpy 2.5.3, pandas 3.1.1, scipy 1.18.1, matplotlib 3.11.2, pytest 9.2.0.
  `requirements-dsaudit.txt` belongs to a different project (see the last section) and is
  not needed.
- **MAFFT (optional, not a pip package).** Needed *only* to regenerate `data/aligned/` from
  scratch (`phase4_distances.py` step 3; the audit used v7.526). The committed alignments in
  `data/aligned/` let you skip it: the script reuses any existing alignment and only calls
  `mafft` for a missing one. To install it:
  - Linux / WSL: `sudo apt install mafft`; macOS: `brew install mafft`; conda (any OS):
    `conda install -c bioconda mafft`.
  - Windows: download the package from <https://mafft.cbrc.jp/alignment/software/> and put
    `mafft` on `PATH`. Note: `phase4_distances.py` launches `["mafft", ...]` without a shell,
    and a Windows install that only provides `mafft.bat` may not be found that way. This was
    not tested here; WSL or conda is the safer route, and skipping MAFFT is the demo path.

## Data: what is committed, what is gitignored, what re-downloads it

Everything needed to reproduce the results from the extraction step onward is committed
(`data/extracted/`, `data/aligned/`, `data/distances/`, `data/genbank/`, the CSVs).
Two paths are gitignored (`.gitignore`) and absent from a fresh clone:

| path | what | size | re-created by |
|---|---|---|---|
| `data/ncbi_virus/DENV{1,2,3,4}.fasta` | circulating genomes from NCBI Virus / Entrez efetch | 8.5 / 7.3 / 3.1 / 4.3 MB for 793 / 682 / 290 / 403 genomes (2,168 total, about 23 MB) | `python run_all.py --only phase3 --allow-network` |
| `data/fulltext/*.xml` | PubMed Central open-access full texts of the screened papers | about 4.7 MB (34 files) | `python run_all.py --only phase1b --allow-network` |

(The metadata CSVs `data/ncbi_virus/DENV*_metadata.csv` and the exact query in
`QUERY.txt` are committed.) Re-running phase1a or phase3 queries live services, so results can
drift from the committed ones (PubMed is updated daily); the committed files are the record of
the run reported in `findings.md`.

**Course rule:** datasets over 100 MB must be pre-downloaded before the presentation. The
research datasets here are far below that (about 23 MB of raw genomes), but the optional
`phase6_genotypes.py` cache under `data/genotypes/cache/` was about 96 MB when last seen
locally, so run that stage, or confirm its cache is present, before presenting.

## Tests

```bash
python -m pytest tests/test_refsens.py -q
```

`tests/test_dsaudit.py` belongs to the other project and is not part of this submission.

## Report

**`report/report_4.tex` is the report to submit.** It supersedes the three earlier drafts,
which are kept only as a record of how the analysis changed. All of them are IEEE two-column
and compile with `pdflatex`, `bibtex`, `pdflatex` twice on Overleaf or any TeX Live install
with IEEEtran.

| | source | bibliography | figures | content PDF |
|---|---|---|---|---|
| **current** | `report/report_4.tex` | `report/refs4.bib` (29 entries, all 29 cited) | `report/figures_v4/` (5 PNGs, see below) | `report/report_content_4.pdf` |
| superseded | `report/report_3.tex` | `report/refs3.bib` (52) | `report/figures_v3/` | `report/report_content_3.pdf` |
| superseded | `report/report_2.tex` | `report/refs2.bib` (65) | `report/figures/` | `report/report_content_2.pdf` |
| superseded | `report/report.tex` | `report/refs.bib` (54) | `report/figures/` | `report/report_content.pdf` |

`report_4.tex` carries 5 figures and 6 tables against a hard 6-page limit, so **the Overleaf
compile is a real check, not a formality** — read the true page count there before submitting.

### How the report evolved

`report.tex` (first) used a PubMed-only corpus and an RQ4 statistic whose denominator was an
IQR over clusters cut from the project's own distance tree.

`report_2.tex` replaced that denominator with a group-count-invariant benchmark ladder
carrying bootstrap intervals and an equivalence test, separated the vaccine construct from the
documented donor strains and from the deposited stand-ins, harmonised the literature search
across three databases with a capture-recapture coverage estimate, and tested rather than
preferred the passage explanation for the DENV-1 substitutions.

`report_3.tex` fixed the input data: a serotype-identity gate screens every genome against all
four RefSeq anchors and quarantines records whose nearest anchor contradicts their label.
Seven records failed — six cross-serotype mislabels from one submission batch plus one
sylvatic DENV-2 — and removing them raised the share of distance variance attributable to
reference choice from 1.4% to 24.6% at the nucleotide level and 3.2% to 38.1% at the protein
level.

`report_4.tex` keeps those results and rewrites the paper in plain language around three
regimes (nucleotide phylogeny, protein comparison, exact identity count), closing with a
five-point reporting checklist.

### Regenerating the figures

**`report/figures_v4/` has no generator script of its own.** Its five PNGs are byte-identical
copies of the ones in `report/figures_v3/`, which `report/make_figures3.py` produces from the
committed `data/audit_v3/` CSVs. To rebuild them:

```
python report/make_figures3.py                 # writes report/figures_v3/*.pdf and *.png
cp report/figures_v3/*.png report/figures_v4/  # Windows: copy report\figures_v3\*.png report\figures_v4\
```

`report_4.tex` includes the `.png` files; `figures_v3/` also holds vector `.pdf` versions,
which give a better result in a real LaTeX compile if you switch the include paths.
`make_figures.py` and `make_figures2.py` belong to the first and second reports and write to
`report/figures/`; they do not affect `report_4.tex`.

### Building the preview

`report/build_pdf_v4.py` renders `report_4.tex` with `refs4.bib` and `figures_v4/`. It checks
that every `\cite` key resolves, that no bib entry is left uncited, and that no unsupported
LaTeX macro is used, then numbers references by order of first appearance exactly as IEEEtran
will:

```
python report/build_pdf_v4.py            # writes report/report_content_4.pdf
```

It needs `reportlab`, which is **not** in `requirements.txt` (`pip install reportlab`). The
builder is a preview tool only — the submitted PDF should come from a real LaTeX compile.

Earlier drafts use their own builders: `report/build_pdf.py` for `report.tex` and
`report_2.tex`, `report/build_pdf_v3.py` for `report_3.tex`.

Note for anyone editing an older draft: `report_2.tex` pins its reference order with a
`\nocite{...}` block immediately after `\maketitle`, which must not be moved above `\title` or
reordered. `report_4.tex` does not use `\nocite` and has no such constraint.

## Layout

```
run_all.py, phase*.py, compare_denv1_refs.py, audit.py, refsens.py   pipeline
corpus.csv, provenance.csv, findings.md, research_proposal.html      main results and write-up
data/        inputs, intermediate and result files (see above)
report/      final report, bibliography, figure script
tests/       test_refsens.py (this project); test_dsaudit.py (other project)
dsaudit/, bench_results/, requirements-dsaudit.txt   other project, see below
```

## `dsaudit/` is a different course project

`dsaudit/` (with `bench_results/`, `requirements-dsaudit.txt`, `distributed_proj.md`,
`tests/test_dsaudit.py`) is a distributed-systems course project that reuses this audit as its
workload. It is **out of scope for this submission** and is not part of the pipeline above.

### Running `dsaudit` in Docker

`deploy/compose.local-3node.yml` runs the distributed prototype on one machine: three Raft
control nodes (`ctl-1..3`, dashboard and API on host ports 8001-8003), three Redis cache
shards and three long-lived workers, all from one image (`deploy/Dockerfile`, which includes
MAFFT). From the repository root:

```
docker compose -f deploy/compose.local-3node.yml up -d --build
docker compose -f deploy/compose.local-3node.yml run --rm client submit --max-seqs 20
docker compose -f deploy/compose.local-3node.yml down -v
```

`submit` builds the task DAG, sends it to the leader, waits for it to finish, then reruns the
same tasks sequentially and checks that the results checksum matches (`--max-seqs 0` uses the
full dataset; `--no-parity` skips the check). Tasks are content-addressed: tasks the cluster
already finished in an earlier run are reused, not run again, and the check covers the
results the new run produced. `make docker-up-local`, `make docker-submit`,
`make docker-test` and `make docker-down-local` wrap the same commands. For three separate
machines, use `deploy/compose.ctl.yml`, `compose.cache.yml` and `compose.worker.yml` on each
host, with `PEERS` listing every control node as `id=http://<host>:8000`.
