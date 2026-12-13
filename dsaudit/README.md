# `dsaudit` — the TAK-003 audit as a distributed system

`dsaudit` runs the surrogate-reference audit (the sequential `phase2_provenance.py` /
`phase4_*.py` pipeline) as a fault-tolerant distributed DAG: a Raft-replicated control plane owns
the task queue, stateless workers lease and execute tasks, and a sharded Redis cache removes
repeated GenBank retrievals. Every scientific rule is imported from `config.py`, which copies the
constants out of the sequential pipeline, so `dsaudit verify` can prove the two produce identical
output.

Start the cluster with `docker compose up -d` from the repository root — see the top-level
[README](../README.md). This file documents the internals.

## Running it directly

```bash
pip install -r ../requirements-dsaudit.txt
python -m pytest ../tests -q
python -m dsaudit run --config D --workers 4       # one local configuration
python -m dsaudit verify --config D                # parity: sequential vs distributed vs pipeline
python -m dsaudit bench --repeats 3 --out ../bench_results/v2
python -m dsaudit ctl --id ctl-1 --peers ...       # a control-plane node (what the containers run)
python -m dsaudit worker --control-urls ...        # a worker
python -m dsaudit submit --max-seqs 20             # submit a run and wait for it
```

Configurations: **A** sequential, **B** static partitioning, **C** dynamic queue, **D** dynamic +
cache.

## Task model

Three independent, deterministic task kinds:

- **provenance** — one per accession-*use* occurrence in `corpus.csv` (53), plus 2 control
  accessions. An accession cited by several papers yields several tasks, so caching cannot collapse
  distinct claims even though the GenBank record is fetched once.
- **reference_profile** — one per candidate reference (20): prepared E region, protein, and the
  residue at each engineered position.
- **compare** — a batch (`--batch-size`) of circulating E regions of one serotype, each compared
  against every candidate reference for that serotype.

Defaults give 159 tasks and 10,947 logical results from 2,062 circulating sequences.

## Control plane (Raft)

Three `ctl` nodes replicate one state machine: the task queue, leases and results. Each serves the
HTTP API and the Raft RPC on the same port; a follower answers a write with `307` pointing at the
current leader, so a worker may call any node. With 3 members the cluster tolerates 1 failure; with
2 down it stops accepting writes until a quorum returns.

- `raft/node.py` — leader election, log replication, snapshots
- `raft/log.py` — the write-ahead log, term and vote persistence
- `raft/rpc.py` — `AppendEntries` / `RequestVote` over HTTP
- `control/statemachine.py` — the replicated queue: claim, renew, ack, nack, lease expiry
- `control/api.py`, `control/server.py` — HTTP API, dashboard host
- `control/scheduler.py` — DAG expansion and task ordering
- `control/dashboard/index.html` — the live dashboard (plain HTML/JS, no build step)
- `control/demo.py` — the dashboard's fault-injection endpoints; it will only `kill`, `pause`,
  `unpause` or `start` containers named `dsaudit-ctl-N`, `dsaudit-worker-N`, `dsaudit-cache-N`

Tasks carry **fencing tokens** and renewable **leases**: a worker that stalls past its lease loses
the task to another worker, and its late write is rejected by the token.

## Correctness and traceability

- Task ids and logical result keys hash the task inputs **plus** the pipeline, parser and
  reference-standard version strings, so a version change can never be mistaken for a repeat.
- Delivery is **at-least-once**, not exactly-once. `ack` writes results, source snapshots, the
  attempt log and the task state in one transaction, and results are upserted on the logical key. A
  repeated write is counted (`write_count`); a repeated write with *different* content is counted as
  a `conflict`.
- Cache keys embed `accession.version`, the region, and the three version strings. Each entry stores
  retrieved-at, source id, SHA-256 and versions, and a hit is rejected when the stored versions
  disagree with the caller's. Unversioned citations resolve through a 1-hour `latest:` alias;
  versioned entries are immutable. The raw GenBank text of every record is kept in the `snapshots`
  table — Redis is an optimisation, never the evidence.
- A failing task is retried with exponential backoff up to `--max-attempts`, then dead-lettered with
  its error. A permanent error (missing record or version, stale dataset hash) is dead-lettered at
  once.

## Cache

`ring.py` places each key on a consistent-hash ring over the shards, so losing one shard remaps only
its own keys. `singleflight.py` adds Memcache-style lease tokens: concurrent misses on the same key
produce one upstream fetch instead of one per worker. The cache is disposable — the shards run with
persistence off.

## Verification

`python -m dsaudit verify --config D --workers 4` checks three things:

- **Sequential vs distributed** — 10,947 / 10,947 records identical, identical SHA-256 (also for
  configurations B and C, under injected transient faults, and with a worker killed mid-run).
- **Distributed vs the saved phase-2 output** (`provenance.csv`) — all 17 accessions agree on
  verdict, `/strain`, `/isolate`, DEFINITION and length.
- **Distributed vs the saved phase-4 distances** (`data/distances/*_E_to_references.csv`) —
  10,850 of 10,872 per-(sequence, reference) nucleotide distances match. **22 differ, from 5
  sequences** (OQ426572.2, OQ426675.2 in DENV-1; OQ427011.2, OQ427056.2, OQ427059.2 in DENV-4):
  phase 4's MAFFT alignment gave those gap columns, and a worker that compares extracted regions
  position by position without re-aligning cannot reproduce them. The same cause moves two epitope
  counts (DENV-1 E-155: 655 vs 657; DENV-2 E-83: 280 vs 283). This is a documented difference, not
  a match.
- **Engineered residues** — 12 / 12 observed residues equal phase 4's.

## Limits — read before quoting any number

- **Latency workload is simulated.** `--sim-latency-ms` sleeps a deterministically jittered (±25%)
  interval per retrieval. It stands in for NCBI round trips and is a parameter, not a measurement.
  Live NCBI (`--source live`) is rate-limited to 3 req/s and kept separate.
- **Scale-up is synthetic.** `--scale k` replicates sequences k times to emulate a larger corpus.
  Replicas are excluded from every statistic and only exercise the system.
- **The real dataset is small.** 2,062 sequences take ~1.3 s sequentially, so queueing and process
  startup are comparable to the work itself. Read the speed-up numbers with that in mind.
- **A lease is the failure detector.** A killed worker is detected only when its lease expires, so
  recovery time is bounded below by `--lease-s`. A task that legitimately outlives its lease runs
  twice — harmless because of the idempotent upsert, but counted.
- **Alignment coverage.** MAFFT alignment and region extraction are task kinds in v2, but the
  default `compare` path still consumes phase 4's extracted E FASTA; that is the cause of the 22
  differing distances above.
- **Scope.** Engineered substitution C-100 (D2/4) lies in capsid, outside E, so it is not covered.
  Epitope positions are the corpus-derived list from phase 4, not IEDB.

## Layout

```
config.py                versions, curated donor table, epitope / engineered lists
science.py               pure scientific functions (no I/O)
source.py                snapshot and live NCBI sources, cross-process rate limiter
cache.py                 version-aware cache (Redis, in-memory for tests, null)
ring.py                  consistent-hash ring over cache shards
singleflight.py          lease-token single-flight for concurrent misses
store.py                 persistent store and durable queue (claim/ack/nack/lease)
tasks.py                 manifest, task execution, dataset loading
worker.py, worker_v2.py  local worker loop; networked lease-based worker
coordinator.py           run configuration, failure injection, metrics
raft/                    leader election, log replication, snapshots, RPC
control/                 replicated state machine, HTTP API, scheduler, dashboard
net/http.py              retrying HTTP client with leader redirect following
chaos/                   fault schedules and invariant checker (I1–I7)
report.py                aggregation, parity checks, cross-check vs the pipeline
bench.py, bench_v2.py    evaluation experiments and summary tables
cli.py, __main__.py      `python -m dsaudit ...`
```
