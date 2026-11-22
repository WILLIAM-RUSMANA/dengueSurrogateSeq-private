# dsaudit — scale-out provenance-auditing prototype

Prototype for the *Distributed Systems* project proposal
(`Proposal/Distributed Systems Project Proposal - Nixon & William.pdf`).
It takes the TAK-003 surrogate-reference audit that already exists as a
sequential pipeline (`phase2_provenance.py`, `phase4_*.py`) and runs it as a
coordinator + worker pool with a durable task queue, a version-aware cache and
a persistent, idempotent result store.

```bash
pip install -r requirements-dsaudit.txt          # biopython, redis (+ redis-server on PATH for cache)
python3 -m pytest tests -q                       # 28 tests
python3 -m dsaudit run --config D --workers 4    # one configuration
python3 -m dsaudit verify --config D             # parity: sequential vs distributed vs legacy
python3 -m dsaudit bench --reps 3                # the full evaluation -> bench_results/
```

## What was built, against the proposal

| Proposal component (§4.4) | In this prototype | Status |
|---|---|---|
| Coordinator and scheduler | `coordinator.py`: builds the manifest, enqueues, spawns workers, monitors, injects failures, aggregates | built |
| Message broker (RabbitMQ) | `store.py`: SQLite (WAL) task table with **claim / ack / nack / lease-expiry redelivery / dead-letter**, bounded prefetch | **stand-in**: same protocol, one host only |
| Worker pool (Celery, Docker) | `worker.py`: competing-consumer processes (`multiprocessing`, fork) | **stand-in**: no Celery, no containers, no second machine |
| Shared cache (Redis) | `cache.py`: real Redis (private `redis-server` per run), version-aware keys | built |
| Persistent store (PostgreSQL) | `store.py`: SQLite; source snapshots, task log, idempotent results | **stand-in** |
| Submission API (FastAPI) | `cli.py` command line | **not built** |
| Scientific processing | `science.py`, `tasks.py`: GenBank parsing, provenance verdicts, E translation, per-position comparison, epitope and engineered-residue checks | built; **MAFFT/extraction not distributed** (see limits) |
| NCBI Entrez retrieval | `source.py`: `LiveNcbiSource` with a cross-process rate limiter, or committed snapshots | built; live path exercised only lightly |

### Task model

Three independent, deterministic task kinds:

* **provenance** — one per accession-*use* occurrence in `corpus.csv` (53) plus
  2 control accessions. An accession cited by several papers produces several
  tasks, so caching cannot collapse distinct claims, while the GenBank record is
  fetched once.
* **reference_profile** — one per candidate reference (20): prepared E region,
  protein, residue at each engineered position.
* **compare** — a batch (`--batch-size`) of circulating E regions of one
  serotype, each compared to every candidate reference of that serotype.

Defaults give 159 tasks and 10,947 logical results from 2,062 circulating
sequences.

### Scheduling modes

* `static` — tasks split into contiguous blocks up front, one per worker; a
  worker may only take its own block. This is the naive baseline: block order is
  serotype order, so blocks are unequal in cost.
* `dynamic` — one shared queue; each worker leases `--prefetch` tasks (default
  1) at a time, so nobody hoards a backlog.

Configurations from §4.9: **A** sequential, **B** static, **C** dynamic,
**D** dynamic + cache (`--config A|B|C|D`).

### Correctness and traceability mechanisms

* Task ids and logical result keys hash the task inputs **plus** the
  pipeline / parser / reference-standard versions. A version change cannot be
  mistaken for a repeat.
* Delivery is **at-least-once**. `ack` writes results, source snapshots, the
  attempt log and the task state in one transaction; results are upserted on the
  logical key. A repeated write is counted (`write_count`); a repeated write with
  *different* content is counted as a `conflict`. This is not exactly-once.
* Cache keys embed `accession.version`, region, and the three version strings.
  Every entry stores retrieved-at, source id, SHA-256, and versions, and a hit is
  rejected if the stored versions disagree with the caller's. Unversioned
  citations resolve through a 1-hour `latest:` alias; versioned entries are
  immutable. The raw GenBank text of every retrieved record is kept in the
  `snapshots` table — Redis is an optimisation, not the evidence.
* A failing task is retried with exponential backoff up to `--max-attempts`,
  then dead-lettered with its error. A permanent error (record/version missing,
  stale dataset hash) is dead-lettered at once.

## Verification already run

`python3 -m dsaudit verify --config D --workers 4`:

* **Sequential vs distributed**: 10,947 / 10,947 records identical, identical
  SHA-256 (also for B, C and under injected transient faults and a killed
  worker — see tests and `bench_results/`).
* **Distributed vs the saved Phase 2 output** (`provenance.csv`): all 17
  accessions agree on verdict, `/strain`, `/isolate`, DEFINITION and length.
* **vs the saved Phase 4 distances** (`data/distances/*_E_to_references.csv`):
  10,850 of 10,872 per-(sequence, reference) nucleotide distances are equal;
  **22 differ, all from 5 sequences** (OQ426572.2, OQ426675.2 in DENV-1;
  OQ427011.2, OQ427056.2, OQ427059.2 in DENV-4). These are the sequences the
  Phase 4 MAFFT alignment gave gap columns; the prototype compares extracted
  regions position by position without re-aligning, so it cannot reproduce them.
  The same cause moves two epitope counts (DENV-1 E-155: 655 vs 657; DENV-2
  E-83: 280 vs 283). It is a documented difference, not a match.
* **Engineered residues**: 12 / 12 observed residues equal Phase 4's.

## Benchmark results (4-core single host, 3 repeats, medians)

Full tables: `bench_results/summary.md`; every run: `bench_results/bench_runs.csv`.

* **Parity.** 242 runs compared with the sequential reference: 240 byte-identical
  (SHA-256 over all 10,947 logical results); the other 2 are the static-partition
  runs that were left incomplete by a killed worker (below). No complete run
  differed.
* **Scheduling.** Dynamic (C) beat static (B) at every worker count on both
  workloads. At p=4 on the compute workload: C 0.545 s vs B 0.909 s; worker
  imbalance (max/mean busy) 1.04 vs 1.98. Static blocks follow serotype order, so
  they are unequal in cost — this is the naive baseline, not the best possible
  static scheme (round-robin was not tried).
* **Scalability.** Compute workload, C: S(2)=1.89, S(4)=3.14 (E=0.79); p=8 gives
  no gain because the host has 4 cores. Sequential A takes 1.4 s, so the absolute
  saving is about 0.9 s.
* **Break-even.** With the compute workload the distributed run is no faster than
  sequential at 25 sequences per serotype (0.96×) and faster from 50 upwards
  (1.4×), reaching about 2.5× on all 2,062 sequences. Process start-up and queue
  overhead decide the small end.
* **Caching.** Effect depends entirely on retrieval cost. On the compute
  workload (local file reads) it is **not distinguishable from noise**: D 0.516 s
  vs C 0.545 s at p=4, ranges overlapping. Upstream requests fall from 517 to
  24–36 (hit ratio ≈0.97) and to 0 on a warm cache. On the *simulated-latency*
  workload C 4.59 s → D 0.76 s at p=4, but that size of gain is set by the
  30 ms parameter I chose, so it shows the mechanism works, not how NCBI behaves.
  Upstream requests rise with worker count (24 at p=1, 36 at p=8, for 21 distinct
  accessions) because two workers can miss the same key at once.
* **Granularity.** Compute workload: batch 1 is slowest (3.55 s, 2,137 tasks),
  batch 100 fastest (0.50 s); at batch 500 imbalance rises to 1.26. The latency
  rows (one repeat only) improve with larger batches, but that is confounded:
  without a cache every compare task re-fetches its references, so bigger batches
  mean fewer retrievals, not just less queue overhead.
* **Failure.** Killing one of 4 workers mid-run with dynamic scheduling: all 159
  tasks completed, 1 task redelivered, output identical to the no-failure run, 0
  conflicting writes, in every one of the 12 repeats. The wall-time cost is
  dominated by the lease (set to 2 s): 0.52 s → 2.05 s on the compute workload.
  With static partitioning and no respawn the dead worker's block is never run
  (129/159 and 140/159 tasks finished, status `stranded`); with a respawned
  replacement it completes. "Extra writes" were 0 throughout because a killed
  worker never acks; the duplicate-delivery path is covered by a unit test
  (`test_duplicate_delivery_gives_one_logical_result`), not by this experiment.

Run-to-run note: a 5 s `pytest` run briefly overlapped the first repeat of the
compute scaling experiment; the 3-repeat medians are not materially affected but
the ranges include it.

## Limits — read before quoting any number

* **Single host.** Every measurement uses processes on one machine
  (`bench_results/meta.json` has the core count). Nothing here is evidence of
  multi-host scale-out, and the broker/store are SQLite files on a local disk,
  not a networked service.
* **Not RabbitMQ / Celery / PostgreSQL / Docker / FastAPI.** Only the
  *semantics* (lease, ack, redelivery, idempotent upsert) are reproduced.
* **MAFFT and region extraction are not tasks.** The input is the Phase 4
  extracted E FASTA (`data/extracted/`), whose sequences are position-homologous
  by construction. Per the proposal §4.3 step 3 an align-or-validate step belongs
  here; it is the cause of the 22 differing distances above.
* **Latency workload is simulated.** `--sim-latency-ms` sleeps a fixed
  (deterministically jittered ±25%) time per retrieval. It stands in for NCBI
  round trips and is a parameter, not a measurement. Treat the `latency`
  results as "what happens if retrieval costs X", not as NCBI behaviour. Live
  NCBI (`--source live`) is rate-limited to 3 req/s and is kept separate.
* **Scale-up is synthetic.** `--scale k` replicates sequences k times to emulate
  a bigger corpus. Replicas are excluded from every statistic and only exercise
  the system.
* **Real dataset is small.** 2,062 sequences, ~1.3 s sequentially, so queueing
  and process-startup overhead are comparable to the work. The proposal planned
  ~6,000 genomes; that was not available.
* **No cache single-flight.** Two workers missing the same key concurrently both
  fetch it (visible as upstream requests slightly above the number of distinct
  accessions).
* **Lease = failure detector.** A killed worker is detected only when its lease
  expires, so recovery time is bounded below by `--lease-s`. A task that
  legitimately outlives its lease is executed twice (harmless because of the
  idempotent upsert, but counted).
* Engineered substitution C-100 (D2/4) lies in capsid, outside the E region, so
  it is not covered.
* Epitope positions are the corpus-derived list from Phase 4, not IEDB.

## Layout

```
dsaudit/config.py       versions, curated donor table, epitope / engineered lists
dsaudit/science.py      pure functions (no I/O)
dsaudit/source.py       snapshot / live NCBI sources, cross-process rate limiter
dsaudit/cache.py        version-aware cache (Redis, in-memory for tests, null)
dsaudit/store.py        persistent store + durable queue (claim/ack/nack/lease)
dsaudit/tasks.py        manifest, task execution, dataset loading
dsaudit/worker.py       worker loop
dsaudit/coordinator.py  run configuration, failure injection, metrics
dsaudit/report.py       aggregation, parity, legacy cross-check
dsaudit/bench.py        evaluation experiments + summary tables
tests/test_dsaudit.py   28 tests
```
