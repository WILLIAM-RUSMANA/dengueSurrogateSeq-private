# Silent Surrogates — Auditing Reference Provenance in TAK-003 Vaccine-Match Studies

Studies that measure how far circulating dengue viruses have drifted from the TAK-003 (Qdenga)
vaccine must compare them against public GenBank records, because the manufacturer never deposited
the vaccine's master virus seed (prM/E) sequences. This repository audits those stand-in
("surrogate") records: whether each one traces back to the documented donor strain, and how much
the choice of reference changes the published result.

It contains two runnable systems over the same data:

| | What it is | Entry point |
|---|---|---|
| **Audit pipeline** | Sequential computational-biology pipeline: literature provenance, surrogate verification, input-genome gating, reference-sensitivity and benchmark-stability analysis. | `python main.py` |
| **`dsaudit` cluster** | The same audit executed as a fault-tolerant distributed DAG: 3-node Raft control plane, 3-shard Redis cache, 3 workers, live browser dashboard. | `docker compose up -d` |

---

## Quick start

### 1. Distributed cluster + dashboard (Docker)

Requires Docker Desktop / Docker Engine with the Compose plugin. Nothing else to install — the
image bundles Python, MAFFT and every dependency.

```powershell
docker compose up -d
```

The first run builds the image (a few minutes), then starts 9 containers: `ctl-1..3` (Raft control
plane), `cache-1..3` (Redis shards) and `worker-1..3`. Open the dashboard at:

- **http://localhost:8001/** — also served on `http://localhost:8002/` and `http://localhost:8003/`
  (one per control node; followers redirect writes to the current leader).

![TAK-003 reference-sequence audit dashboard](docs/dashboard.png)

From the dashboard you can:

- pick **Sequences / Serotype** and **Sequences / Task**, toggle **Align with MAFFT**, and click
  **Run audit** to execute the full distributed DAG across the three workers;
- watch live task progress, worker activity and throughput;
- read the provenance and comparison findings as they are produced;
- click **Verify vs single machine** to re-run the same audit sequentially and compare output
  checksums and speed-up;
- inject container faults (`kill`, `pause`, `unpause`, `start`) to see Raft failover and worker
  lease recovery.

Stop it with:

```powershell
docker compose down
```

Other useful commands:

```powershell
docker compose up -d --build
```

```powershell
docker compose run --rm client submit --max-seqs 20
```

```powershell
docker compose logs -f --tail 50
```

```powershell
docker compose down -v
```

`down` keeps each control node's Raft log in its named volume; `down -v` deletes the volumes so the
next start is a fresh cluster. `compose.yaml` in the repository root includes
[`deploy/compose.local-3node.yml`](deploy/compose.local-3node.yml), which documents every service
and how the containers find each other.

> **Multi-host deployment.** To run across three machines use `deploy/compose.ctl.yml`,
> `deploy/compose.cache.yml` and `deploy/compose.worker.yml` on each host, with `PEERS` listing
> every control node as `id=http://<host>:8000`.
>
> **Note on the Docker socket.** The control nodes mount `/var/run/docker.sock` so the dashboard's
> fault-injection panel can kill and restart the cluster's own containers. That grants full control
> of Docker on the host: keep it to a local demo and remove those `volumes:` lines anywhere else.

### 2. Audit pipeline (offline, no network, no MAFFT)

Every input and cached intermediate needed from sequence extraction onward is committed, so the
pipeline runs end to end without downloading anything.

```powershell
pip install -r requirements.txt
```

```powershell
python main.py
```

`main.py` runs the 12 core offline stages (~8 minutes; `phase7` accounts for about 6.5 of them) and
prints where each result landed. `python main.py --dry-run` lists the stages without running them.

For finer control use the staged runner:

```powershell
python run_all.py --list
```

```powershell
python run_all.py --dry-run
```

```powershell
python run_all.py --only phase7,phase8
```

`run_all.py` runs each stage as a subprocess with the same interpreter, skips stages whose outputs
are already up to date, never touches the network unless you pass `--allow-network`, and exits
non-zero on failure (`1` = stage failed, `2` = a prerequisite blocked it). Other options:
`--from STAGE`, `--to STAGE`, `--force`, `--keep-going`.

---

## Pipeline stages

Stage IDs are the names `run_all.py` accepts.

| Stage | Script | Produces | Network |
|---|---|---|---|
| `audit` | `audit.py` | `audit_report.md` — audit of the 8 surrogate records in `surrogates.gb` | no |
| `phase0a` | `phase0_af180818.py` | stdout only (early `AF180818` check; `--only phase0a`) | no |
| `phase0` | `compare_denv1_refs.py` | `data/phase0_denv1_differences.csv` — `AF180817` vs `AF180818` by region | no |
| `phase1a` | `phase1_pubmed_search.py` | `data/phase1_search_hits.csv` — PubMed query, 2020 onward | **yes** |
| `phase1b` | `phase1_fetch_fulltext.py` | `data/phase1_fulltext_index.csv`, `data/fulltext/*.xml` | **yes** |
| `phase1c` | `phase1_screen_accessions.py` | `data/phase1_accession_hits.csv`, `data/phase1_paper_screen.csv` | no |
| `phase1d` | `phase1_build_corpus.py` | `corpus.csv`, `data/phase1_corpus_notes.md` | no |
| `phase2` | `phase2_provenance.py` | `provenance.csv` — a verdict per reference accession | only if a `.gb` is missing |
| `phase2b` | `phase2_huang2013.py` | `data/huang2013_report.md` — what Huang et al. 2013 states | only if cached XML missing |
| `phase3` | `phase3_download.py` | `data/ncbi_virus/DENV{1-4}.fasta` + metadata (2,168 genomes, ~23 MB) | **yes** |
| `phase4a` | `phase4_extract.py` | `data/extracted/*.fasta` — prM/E extraction and structural gate | no |
| `phase4b` | `phase4_distances.py` | `data/distances/*`, `data/aligned/*` | MAFFT only if `data/aligned/` is missing |
| `phase5` | `phase5_validation.py` | `data/phase5_validation.md` — negative control, Sittikul reproduction | only if cached `.gb` missing |
| `phase6` | `phase6_genotypes.py` | `data/genotypes/*` — independent genotype panel and assignments | **yes** |
| `phase7` | `phase7_benchmark.py` | `data/benchmark2/*` — benchmark ladder, bootstrap CIs, group-count sweep | no |
| `phase8` | `phase8_construct_gap.py` | `data/construct_gap.csv`, `data/provenance_tiers.csv`, `data/CONSTRUCT_GAP.md` | no |
| `phase9` | `phase9_corpus_coverage.py` | `data/coverage/*` — harmonised PubMed/Europe PMC/Crossref search | **yes**, then cached |
| `phase10` | `phase10_passage_biology.py` | `data/passage/*` — independent-deposit control, PDK passage series | **yes**, then cached |
| `phase11` | `phase11_release.py` | `release/*` — accession lists, corpus list, SHA-256 manifest | no |
| `figures2` | `report/make_figures2.py` | figures under `report/figures/` | no |
| `refsens` | `refsens.py` | stdout — reference-sensitivity CLI, DENV-2 E parity demo | only for live lookups |
| `tests` | `pytest` | `tests/test_refsens.py` | no |

Three analyses run on their own, outside the staged runner:

```powershell
python phase12_audit_reanalysis.py
```

Fully offline (seed `20260101`, `B = 2000` bootstraps). Applies the serotype-identity gate
(quarantining the 7 mislabelled/sylvatic records, leaving N = 2,055), then computes dual-level
(nucleotide, amino acid, prM-E) distances, non-synonymous enrichment, the five-rung benchmark
ladder, haplotype-collapsed Shannon entropy and the open-set accession audit — all into
`data/audit_v3/`.

```powershell
python m7_iedb_overlay.py
```

```powershell
python m7_passage_artifact.py
```

IEDB E-epitope overlay (needs network) and the `AF180818` vs `AF180817` vs circulating-residue
comparison (offline). `phase1_reclassify.py` and `phase1_substitute_search.py` review the `UNCLEAR`
corpus rows and sweep Europe PMC / Crossref for further substitutions.

---

## Key findings

- **Silent surrogates in the literature.** A harmonised PubMed (256), Europe PMC (791) and Crossref
  (400) search over 2020–2026 returned **1,288** unique records. Of the **816** open full texts
  retrieved, **five studies name a GenBank accession for TAK-003 and four present it without
  declaring that it is a stand-in** (only Pinheiro et al. 2021 notes a partial DENV-4 splice).
  Chao's lower bound puts wider literature coverage at ≤ 28.7%.
- **Two records in active use are the wrong strain.** In DENV-1, `AF180818` is a PDK-13
  cell-culture passage derivative, not the wild-type donor `16007` (`AF180817`) — **7 nucleotides
  and 5 amino acids** apart in E (`E-130`, `E-203`, `E-204`, `E-225`, `E-477`). In DENV-2, `U87411`
  is the unattenuated parent (`16681`), not `PDK-53` (`U87412` / `KU725664`) — 1 synonymous
  nucleotide in E, plus `prM-29 Asp→Val` across prM-E.
- **No public record is the vaccine.** The construction literature documents **four prM/E amino-acid
  differences** between the vaccine constructs (Tier 0) and their donor strains (Tier 1):
  `DENV-2 prM-52 K→E`, `DENV-3 E-223 T→S`, `DENV-3 E-345 H→L`, `DENV-4 E-447 M→L`. Across all eight
  record-by-position checks, **every public deposit carries the donor residue.**
- **Seven mislabelled input genomes hid most of the effect.** Of 2,168 downloaded Southeast Asian
  genomes (2015–2024), 2,062 passed the structural gate. An independent serotype-identity gate
  quarantined **7 records** (6 cross-serotype mislabels from a single submission batch, 1 sylvatic
  DENV-2), leaving **2,055 verified genomes**. Removing those 7 raised the share of distance
  variance attributable to reference choice (η²_ref) from **1.44% to 24.6%** at the nucleotide level
  and from **3.16% to 38.1%** at the protein level.
- **Three regimes — scale and level decide whether it matters.**
  - *Coarse nucleotide phylogeny:* DENV-1 reference choice is **3.6%** of between-genotype
    nucleotide divergence — negligible.
  - *Within-genotype / protein surveillance:* DENV-1 reference error reaches **26.3%** of
    within-genotype nucleotide divergence and **100%** of median within-genotype protein divergence,
    because **71.4%** (5/7) of the passage substitutions are non-synonymous against a ~29% natural
    background (one-sided Fisher's exact *p* = 0.0271).
  - *Exact identity counts:* swapping `U87412` for `U87411` flips Sittikul et al. (2026)'s headline
    identity for `PV628776` from **100.00%** (0/1,485) to **99.93%** (1/1,485).
- **Benchmark stability.** Cutting clusters from an input tree (*k* = 2…30) moved an IQR-based
  decision ratio by a factor of **18.6×** in DENV-1 (96.2× in DENV-2) without changing a single
  sequence. The analysis replaces it with a five-rung, group-count-invariant benchmark ladder
  (*B*_geno, *B*_within, *B*_hap, *B*_all, *B*_sd) with 2,000-resample bootstrap CIs (seed
  `20260101`) and TOST equivalence testing (*m* = 0.10).

---

## Tests

```powershell
python -m pytest tests/test_refsens.py -q
```

```powershell
python -m pytest tests/ -q
```

The first is the offline audit-pipeline parity test (~30 s). The second adds the `dsaudit` suites:
Raft, replicated state machine, sharded cache, HTTP layer and a 3-node integration smoke test.
Inside the cluster:

```powershell
docker compose run --rm --no-deps client python -m pytest tests/ -q
```

`make test`, `make test-v2`, `make bench-v2` and the `docker-*` targets in the
[`Makefile`](Makefile) wrap the same commands.

---

## Environment

- **Python 3.13+** (developed on 3.14.6 / Windows 11, also run on 3.13 / Linux).
- **Audit pipeline:** `pip install -r requirements.txt` — pinned `biopython 1.88`, `numpy 2.5.3`,
  `pandas 3.1.1`, `scipy 1.18.1`, `matplotlib 3.11.2`, `pytest 9.2.0`.
- **`dsaudit` outside Docker:** `pip install -r requirements-dsaudit.txt`.
- **MAFFT** (v7.526) is needed *only* to regenerate `data/aligned/` from scratch. Those alignments
  are committed, so offline runs skip MAFFT; the Docker image installs it regardless.

---

## What is in the repository

```text
main.py                     one-command offline pipeline runner (12 core stages)
run_all.py                  ordered 22-stage pipeline runner
audit.py, refsens.py,       audit pipeline: provenance, extraction, distances,
phase*.py, m7_*.py,         benchmark ladder, reference-sensitivity CLI
compare_denv1_refs.py
report/make_figure*.py      figure generation for the analysis

corpus.csv                  screened literature corpus (one row per paper/accession claim)
provenance.csv              per-accession provenance verdicts
surrogates.gb / .fasta      the 8 records the literature claims as TAK-003 references
data/genbank/               reference GenBank flatfiles (inputs)
data/extracted/             extracted prM/E regions
data/aligned/               committed MAFFT alignments (lets runs skip MAFFT)
data/distances/             distance tables, benchmark summary, epitope overlay
data/ncbi_virus/            NCBI Virus query and metadata for the 2,168 genomes

compose.yaml                `docker compose up -d` entry point
deploy/                     Dockerfile, entrypoint, 3-node and per-host compose files
dsaudit/                    distributed system: Raft, control API, dashboard, workers,
                            sharded cache, single-flight, chaos harness, benchmarks
baselines/                  Celery + Redis comparison baseline
tests/                      pipeline parity tests + Raft/cache/HTTP/integration suites
Makefile                    shortcuts for tests, benchmarks and Docker
```

The per-stage CSVs under `data/` are tracked, so the offline run works from a clean clone. Four
things are deliberately left out of version control:

| Not tracked | Size | Recreate with |
|---|---|---|
| `audit_report.md`, `release/`, `report/figures*/`, `bench_results/`, `data/*/REPORT.md`-style write-ups | — | `python main.py` |
| `data/ncbi_virus/DENV{1-4}.fasta` — 2,168 circulating genomes | ~23 MB | `python run_all.py --only phase3 --allow-network` |
| `data/fulltext/*.xml` — PMC open-access full texts | ~4.7 MB | `python run_all.py --only phase1b --allow-network` |
| `data/coverage/cache/`, `data/genotypes/cache/` — raw PubMed / Europe PMC / Crossref / NCBI responses | ~255 MB | `python run_all.py --only phase6,phase9 --allow-network` |
