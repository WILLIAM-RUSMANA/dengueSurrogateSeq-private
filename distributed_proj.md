# dsaudit v2: a fault-tolerant, multi-host provenance-audit system

COMP6705001 Distributed Systems final project, revised design.
Builds on: `Proposal/Distributed Systems Project Proposal - Nixon & William.pdf` (12 Nov 2026) and the v1 prototype in `dsaudit/`.
Status: **design document, revised 23 Nov 2026.** This is what will be built, not what has been built. v1 results are quoted only where they motivate a change.

---

## 0. Why this revision exists

v1 shows that the audit can be split into deterministic tasks and run on a worker pool without changing a single scientific result: 240 of 240 complete runs were byte-identical to the sequential run. Against the course marking guide, though, v1 has six weaknesses. Each one becomes a design requirement in v2:

| # | v1 weakness | Marking criterion it hurts | v2 response | Section |
|---|---|---|---|---|
| W1 | Single host. Every number is from processes on one 4-core machine. | Scalability; "demonstrates it scales well" | Real multi-host deployment (≥3 physical machines or VMs) using Docker. All communication goes over the network. Network latency, loss and partitions are injected deliberately. | §3, §7 |
| W2 | Stand-ins. SQLite replaces RabbitMQ and PostgreSQL; there is no networked service and no submission API. | System design; implementation | Build our own networked control plane: an HTTP API with a status dashboard. Add an off-the-shelf Celery + RabbitMQ baseline, so that "our design vs the existing approach" is measured rather than asserted. | §4, §8 |
| W3 | No consensus. The coordinator and queue are a single point of failure. Raft and Paxos were declared out of scope. | Principles, algorithms, mathematics (25) | The control plane becomes a **Raft-replicated state machine** (leader election, log replication, snapshots). Tasks carry **fencing tokens** and **renewable leases**. Time comes from the leader. | §4.1–4.3 |
| W4 | Thin mathematics. Only S(p), E(p) and the imbalance ratio. | Principles, algorithms, mathematics | Analytic models are stated *before* each experiment and then tested: an Amdahl fit, an optimal-granularity model, a recovery-time bound, quorum availability, consistent-hashing remap, and Raft commit cost. | §6 |
| W5 | Small workload. 2,062 sequences take ~1.4 s sequentially, so the overhead is comparable to the work. MAFFT alignment and region extraction are not distributed, which causes 22 distance mismatches against Phase 4. | Efficiency, scalability; scientific parity | Bring **MAFFT alignment and E-region extraction into the task graph**. Expand to a **larger real dataset** pulled from NCBI. Synthetic replication stays, labelled, only for stress tests. | §5 |
| W6 | Weak cache result. The gain disappears on real data, and there is no single-flight, so concurrent misses each fetch the same record (24–36 upstream fetches for 21 accessions). | Efficiency; "advantages over existing approaches" | A **sharded cache with consistent hashing** across hosts. **Memcache-style lease tokens** give single-flight. Alignment products, the expensive part, are cached. Negative results are still reported. | §4.5 |

Two further criteria are not code but carry 35 marks between them: teamwork (20) and presentation and reporting (15). They are planned explicitly in §9 and §10.

---

## 1. Problem statement (unchanged in substance)

**Scientific problem.** Published TAK-003 vaccine-match studies use public GenBank accessions as surrogates for vaccine inserts that are not public. The audit checks whether each surrogate traces back to the documented donor strain, and how the choice of surrogate changes sequence-comparison results. This work is already done sequentially (Phases 0–5, `findings.md`).

**Distributed-systems problem.** Run this audit as a service that:
1. scales across machines as the corpus and circulating-sequence set grow;
2. survives the crash of any single component, the coordinator included, without losing work or duplicating a logical result;
3. keeps an unbroken evidence trail: every result is linked to accession.version, retrieval time, content hash, and the pipeline, parser and reference-standard versions; and
4. produces **exactly the same scientific output** as the sequential reference implementation, under any schedule and any injected failure.

Requirement 4 is the hard constraint. A speedup that changes a verdict or a mismatch count is a failure, not a result.

**Why this is a distributed-systems problem and not just "use a cluster".** The workload mixes I/O-bound work (NCBI retrieval, rate-limited at 3 req/s) with CPU-bound work (MAFFT, translation, comparison). Records are reused across publications. Results must be reproducible to the byte. Generic job runners give at-least-once execution but say nothing about logical duplicates, stale cache reuse, or provenance. Generic bioinformatics workflow managers cache by task hash but are not built to recover from losing their own coordinator. Combining those guarantees in one system is the contribution.

---

## 2. Contributions (what we will claim, and how each is tested)

1. **A Raft-replicated task-queue state machine.** Task leases are granted with leader-stamped time and fenced by `(term, lease_seq)`, so a stale worker or a deposed leader cannot corrupt the queue state. Tested by the fault matrix in §7.4 and the invariant checker in §7.5.
2. **Atomic result commit through the replicated log.** The ack, the result upsert, the source snapshot and the attempt log are one log entry. This gives *at-least-once execution with exactly-one logical result*, and every duplicate is counted rather than hidden. Tested by forced duplicate delivery and leader-kill-during-ack experiments.
3. **Provenance-aware distributed caching** with version-embedded keys, consistent-hash sharding and lease-based single-flight. Tested as cache on/off, single-flight on/off, and cache-node failure.
4. **An empirical, model-driven evaluation** on real multi-host hardware: scaling, granularity, consensus overhead, recovery time and network sensitivity, plus a head-to-head against Celery + RabbitMQ.

We **do not** claim that queues, leases, Raft or consistent hashing are new. The novelty is the combination, the domain adaptation, and the correctness-under-failure evaluation. This matches the course's "extending or adapting existing distributed algorithms to a new application domain" and "combining distributed computing models in a unique way".

---

## 3. System architecture

```
                         ┌──────────────────────────── control plane (3 or 5 nodes) ─────────────────────────────┐
  user / CLI / dashboard │   ctl-1 (leader)            ctl-2 (follower)            ctl-3 (follower)             │
  ── HTTP ──────────────►│  ┌──────────────┐  AppendEntries  ┌──────────────┐          ┌──────────────┐        │
   submit run, status,   │  │ Raft module   │ ─────────────► │ Raft module   │ ───────► │ Raft module   │        │
   download report       │  │ state machine │ ◄───────────── │ state machine │ ◄─────── │ state machine │        │
                         │  │ scheduler loop│   votes/acks   │ (replica)     │          │ (replica)     │        │
                         │  │ HTTP API      │                │ HTTP: redirect│          │ HTTP: redirect│        │
                         │  └──────┬───────┘                └──────────────┘          └──────────────┘        │
                         └─────────┼─────────────────────────────────────────────────────────────────────────────┘
                     claim / renew │ / ack / nack  (HTTP, leader only; followers answer 307 + leader hint)
              ┌────────────────────┼──────────────────────────────┐
              ▼                    ▼                              ▼
   host A: workers ×k     host B: workers ×k            host C: workers ×k        (Docker containers)
       │   cache-A            │   cache-B                    │   cache-C          (Redis shard per host)
       └─────────── consistent-hash ring (client side), lease-based single-flight ──────────┘
                                   │ miss
                                   ▼
                       upstream: committed snapshots  |  live NCBI Entrez (rate-limited, separate experiments)
```

### 3.1 Components

| Component | Implementation | Replaces in v1 | Notes |
|---|---|---|---|
| Consensus module | Our own Raft in Python `asyncio` (`dsaudit/raft/`) | none (single coordinator) | Election, log replication, persistence, snapshot/compaction. Fallback: PySyncObj behind the same interface (§11). |
| Control-plane state machine | `dsaudit/control/statemachine.py`, a deterministic port of `store.py` | `store.py` (SQLite queue) | Pure `apply(entry) → result`. No wall clock, no randomness, no I/O. |
| Scheduler loop | Runs only on the leader | `coordinator.py` | Expands manifests, proposes lease expiry and retry release, triggers aggregation. Dies with the leader; the new leader resumes from the committed state. |
| API and dashboard | `aiohttp` HTTP/JSON on every control node | `cli.py` only | Endpoints for submit, status, claim, renew, ack, nack and report. Followers redirect writes to the leader. The dashboard shows leader, term, commit index, queue depth, workers and the cache ring. |
| Workers | `dsaudit/worker.py`, network client, Docker image | `multiprocessing` fork | Stateless. Heartbeat by lease renewal. Run on any host. |
| Cache | One Redis per host, sharded by a client-side consistent-hash ring, with single-flight leases | one private Redis | Optimization only, never the evidence (unchanged principle). |
| Evidence store | The replicated state itself (snapshots, results, attempt log), materialized to SQLite on each node at snapshot time for queries and reports | SQLite file | Survives a minority of node losses. |
| Baseline | `baselines/celery_app.py`: Celery + RabbitMQ quorum queues + Redis result backend, same `science.py` / `tasks.py` | none | Config **E** (§8). |
| Chaos harness | `dsaudit/chaos/`: kill, pause, partition, delay, skew | `coordinator.py` failure injection | Scripted and seeded, so every fault schedule can be replayed. |

### 3.2 Deployment

* **Hosts.** At least 3 independent machines: the two team laptops plus a lab PC or a cloud VM. Five if available. One control node per host, so control-node failures are independent. A 5-node control plane on 3 hosts is allowed for overhead experiments only, and is labelled "co-located".
* **Packaging.** One Docker image, three roles (`ctl`, `worker`, `cache`). A per-host `docker compose` file plus a host inventory (`deploy/hosts.yaml`). Worker count per host is set by `--scale`.
* **Clocks.** `chrony`/NTP on every host, with the measured offset logged per run. Correctness must **not** depend on synchronized clocks (§4.3), but recovery-time numbers do, so the skew is recorded.
* **Network faults.** `tc netem` for delay and loss. `iptables` or `docker network disconnect` for partitions. Both are driven by the chaos harness.
* **Honesty rule (kept from v1).** Every reported number is labelled *multi-host*, *co-located*, or *single-host*. Simulated latency is labelled *simulated*.

---

## 4. Protocols and algorithms

### 4.1 Raft (crash-fault model)

Implemented per Ongaro & Ousterhout (2014), simplified as follows:

* **Roles and terms.** Follower, candidate or leader, with randomized election timeout `T_e ~ U[150, 300] ms` (tunable) and heartbeat interval `T_h = 50 ms`.
* **Persistent state** (`currentTerm`, `votedFor`, log) is fsynced before replying. The log is an append-only file of length-prefixed msgpack records with CRC32 per record, and is truncated on conflict.
* **Replication.** `AppendEntries` with `prevLogIndex`/`prevLogTerm` consistency check; `nextIndex` back-off by term (the fast-backtrack optimization).
* **Commit rule.** The leader advances `commitIndex` only for an entry of its *current term* stored on a majority. This is the Raft §5.4.2 restriction, and we will write a test that fails without it.
* **Group commit.** Client commands that arrive within `δ` (default 2 ms) or up to `B` commands (default 64) are batched into one replication round. `B` and `δ` are swept in §7.3.
* **Snapshots.** When the log exceeds `S` entries (default 10,000), the state machine is serialized and the prefix is discarded. Lagging followers receive `InstallSnapshot`.
* **Reads.** Status reads use **ReadIndex**: the leader confirms leadership with a heartbeat round before answering, so a deposed leader never serves stale status.
* **Out of scope, explicitly.** Membership changes (the cluster is fixed per run), pre-vote, and Byzantine faults. All nodes are operated by the team, so crash-stop/crash-recovery is the right fault model and BFT would add cost without matching a real threat. The report states this trade-off.

The consensus module exposes one interface: `await propose(command) -> apply_result`. The state machine never sees Raft internals. This boundary is what makes the PySyncObj fallback possible.

### 4.2 Replicated task-queue state machine

v1's `store.py` semantics (submit, claim, ack, nack, lease expiry, retry with backoff, dead-letter) are ported to a deterministic state machine. Every mutation is a log entry:

| Command | Proposed by | Effect (applied identically on every replica) |
|---|---|---|
| `SUBMIT(run_id, tasks[], versions, now)` | leader on API call | Insert tasks; idempotent on `task_id`. |
| `CLAIM(worker, n, partition?, now, lease_ms)` | leader on worker request | Pick the first `n` eligible tasks in deterministic `(priority, seq)` order. Set `lease = (term, lease_seq++)`, `expires = now + lease_ms`, `attempts += 1`. Return the tasks plus their fencing tokens. |
| `RENEW(worker, [(task_id, token)], now)` | leader | Extend `expires` only where the token matches the current lease. |
| `ACK(task_id, token, results[], snapshots[], log)` | leader | Upsert results on logical key (`write_count`, `conflicts` as in v1), store snapshots, append to the attempt log, set `done`. Accepted even with a stale token, because tasks are deterministic, but counted as `late_ack`. |
| `NACK(task_id, token, error, now)` | leader | **Rejected unless the token matches the current lease.** Otherwise retry with backoff or dead-letter. |
| `EXPIRE(now)` | leader scheduler, every `T_x` | Return expired leases to pending, or dead-letter them after `max_attempts`. |

Two deliberate fixes over v1, both found by reading `store.py`:

1. **v1 trusts the caller.** `nack()` (`dsaudit/store.py:212`) does not check that the caller still holds the lease. A worker whose lease expired, and whose task was re-claimed by another worker, can push that task back to `pending` while the second worker is still running it. v2 fences `NACK` and `RENEW` by token.
2. **v1 reads the wall clock inside the transaction** (`time.time()` in `claim`/`nack`). A replicated state machine must be deterministic, so in v2 `now` is stamped **once by the leader into the log entry** and every replica applies the same value.

### 4.3 Leases, fencing and clocks

* **Failure detection is decoupled from task length.** Workers renew their leases every `L/3`, so the lease `L` can be short (e.g. 3 s) even for long MAFFT tasks. A worker counts as failed after one full `L` without renewal. This fixes the v1 limitation that "a task that legitimately outlives its lease is executed twice".
* **Fencing tokens** `(term, lease_seq)` increase strictly across leaders, because `term` increases. A worker partitioned from a deposed leader may keep computing, but its token is stale: its `NACK`/`RENEW` are rejected and its `ACK` is counted as late. This is the standard lease-plus-fencing argument (Gray & Cheriton 1989; Kleppmann 2017).
* **Clock assumptions, stated precisely.**
  * *Safety* (no lost task, no conflicting result, no double lease effect) depends on **no clock at all**. It rests on log order and tokens.
  * *Liveness and efficiency* (how quickly a dead worker's task is redelivered) assume bounded drift `ρ` between the leader's clock and real time. After a leader change, the new leader **adds a grace period of `L`** before expiring any lease granted under an older term. Without it, a skewed new clock could expire live leases early. An early expiry would still be safe, but it would waste work. The grace period is one of the measured parameters.
* **Experiment.** Inject a skew of ±500 ms on one control node with `libfaketime` in its container, then check that safety invariants still hold and measure extra redeliveries.

### 4.4 Scheduling

* **Static (B).** Tasks are partitioned up front (`partition` field). A worker may only claim its own partition. Baseline behaviour from v1 is kept so v1 and v2 numbers stay comparable. We add **round-robin static** partitioning as a fairer static baseline, which v1 notes it did not try.
* **Dynamic (C/D).** Competing consumers with bounded prefetch `k`.
* **Locality-aware dynamic (new, optional, Tier 2).** `CLAIM` prefers tasks whose reference bundle hashes to the claiming host's cache shard. Measure the change in cache-network traffic against any change in imbalance.
* **Straggler mitigation (Tier 2).** When the queue is empty and a task's runtime exceeds `μ + 3σ` of its kind, the leader issues one **backup lease** (MapReduce backup tasks; Dean & Ghemawat 2004). Whichever ack lands first wins. The other is counted as a late duplicate, which logical idempotence makes harmless. Tested with a `SIGSTOP`-paused worker, a "slow node" rather than a dead one.
* **Rate limiting for live NCBI** becomes a **cluster-wide token bucket held by the leader**. Workers request retrieval permits through the API. v1's cross-process limiter only worked on one host.

### 4.5 Distributed cache

* **Sharding.** A client-side consistent-hash ring over the per-host Redis shards, with `V` virtual nodes per shard (default 128; swept 1–256). Keys are the v1 version-aware keys, unchanged: `accession.version`, region, and the pipeline, parser and reference-standard versions.
* **Single-flight with lease tokens** (the Memcache leases of Nishtala et al. 2013). On a miss, `SET key:lease <token> NX PX t` decides who fetches. Losers wait with bounded backoff and re-read. If the lease holder dies, the lease times out and another worker takes it. *Prediction:* upstream fetches drop from 24–36 to exactly the number of distinct keys (21 accessions in the current corpus).
* **Shard failure.** A dead shard's keys fall to the next ring node, so correctness is unaffected (cache miss leads to fetch, fetch is verified by hash). The expected remap fraction is measured against the model (§6.5).
* **What is cached** (the v1 lesson that the gain depends on cost):
  1. GenBank records: cheap locally, expensive live;
  2. reference bundles (prepared E region and protein);
  3. **new: per-reference MAFFT alignment context and per-sequence aligned E regions**, keyed by sequence SHA-256, reference accession.version and MAFFT version and options. This is the expensive compute and is reused across reference-sensitivity runs and re-runs after a pipeline-version change to *unrelated* stages.
* **Evidence rule (unchanged).** A cache hit is verified against stored versions and hash. The replicated snapshot is the evidence, and Redis is never the system of record.

---

## 5. Workload and task graph

### 5.1 Task kinds

| Kind | Granularity | Cost profile | New in v2 |
|---|---|---|---|
| `provenance` | one accession-use (53 + 2 controls) | I/O-bound | – |
| `reference_profile` | one candidate reference (20) | light CPU | – |
| `extract_align` | a batch of `b` circulating genomes of one serotype: locate E region, then MAFFT `--addfragments --keeplength` against the serotype reference alignment | **heavy CPU** | **yes** |
| `compare` | the same batch: translate, compare to each candidate reference, epitope and engineered-residue checks | light CPU | – |
| `aggregate` | one per run, after all `compare` are done | light | moved into the queue |

**Dependencies.** A two-stage DAG. `compare(batch)` becomes eligible when `extract_align(batch)` is acked, and `aggregate` when every `compare` is acked. Dependency release is a state-machine effect of `ACK`, so it is replicated and survives failover. This adds a real *pipeline-parallel* dimension to v1's bag of independent tasks.

**Determinism requirement for MAFFT.** Results must not depend on batch composition or worker. Before any benchmark, a test aligns sequences one at a time and in shuffled batches of 1, 10 and 100, and requires byte-identical aligned output. If `--addfragments` turns out to be batch-sensitive, the task is redefined as per-sequence alignment, and batching applies only to dispatch.

**Parity target.** v2 must reproduce Phase 4 exactly, **including the 22 distances** that v1 could not reproduce because it skipped alignment. If it does not, the difference is investigated and reported, never tuned away.

### 5.2 Data scale

* **Real, original scope.** Indonesia, Thailand, Vietnam and the Philippines, 2015–2024: the current 2,062 sequences. The biological conclusions stay on this set.
* **Real, expanded systems workload.** All complete or E-covering DENV sequences in NCBI Virus for a wider region and date range, filtered by length and ambiguity. The count is recorded at download time and not assumed. It is used to measure scaling on real heterogeneous data (lengths, ambiguity codes and serotype mix all vary), and optionally as a broader biological sensitivity check, reported separately.
* **Synthetic ×k replication** is kept only for stress tests and labelled *synthetic*, as in v1.
* All inputs are snapshotted with SHA-256 in the run manifest.

---

## 6. Analytical models (stated before measuring, then tested)

Every experiment in §7 starts from a prediction. The report shows predicted and measured values side by side and explains any gap.

### 6.1 Amdahl / Gustafson fit
For v1's compute workload under config C: `S(2)=1.89` and `S(4)=3.14`. Solving `S = 1/(f + (1−f)/p)` gives a serial fraction `f ≈ 0.06–0.09`, which predicts `S(∞) ≲ 11–17`. In v2, fit `f` per workload by least squares across p ∈ {1, 2, 4, 8, 16, 32}, and report Gustafson's scaled speedup for the expanded dataset, where problem size grows with p.

### 6.2 Optimal task granularity
With `N` items of per-item cost `t`, per-task overhead `c` (claim, ack and commit round-trips) and `p` workers, the makespan is approximately

`T(b) ≈ N·t/p + N·c/(b·p) + b·t`   (work, plus overhead, plus last-task tail)

which is minimized at **`b* = √(N·c / (p·t))`**.

*Calibration from v1.* Going from batch 1 (2,137 tasks, 3.55 s) to batch 100 (97 tasks, 0.50 s) at p=4 implies `c ≈ 6 ms` of worker time per task. With `t ≈ 0.6 ms` per compare item and `N = 2062`, this gives `b* ≈ 70`, consistent with v1's measured best between 25 and 500. In v2, `c` rises, because every claim and ack is now a Raft commit, and `t` rises sharply with MAFFT. So the model predicts that **`b*` shifts**, and the granularity sweep tests that prediction.

### 6.3 Recovery time
For a worker crash: `T_rec ≈ T_detect + T_requeue + T_redo`, with `T_detect ≤ L` and `T_requeue ≤ T_x` (expiry scan period).
For a leader crash: `T_rec ≈ T_e + T_elect + G`, where `T_e ∈ [150, 300] ms`, `T_elect` is about 1 RTT if there is no split vote, and `G` is the lease grace period. The **split-vote probability** for `n` candidates timing out within one RTT window is estimated from the randomized timeout distribution and compared with the observed count of elections with more than one round.

### 6.4 Quorum availability
With `n` control nodes, each independently down with probability `q`, the cluster is available while at most `f = ⌊(n−1)/2⌋` are down:

`A(n) = Σ_{k=0}^{f} C(n,k) · q^k · (1−q)^{n−k}`

Compare `A(1)`, `A(3)` and `A(5)` analytically. Then empirically, run long-duration chaos with random node kills at a set rate and measure the fraction of time the API accepts writes.

### 6.5 Consistent hashing
When one of `m` shards leaves, the expected fraction of keys remapped is `1/m`, against about `(m−1)/m` for modulo hashing. Load imbalance, measured as max over mean keys per shard, falls as virtual nodes `V` grow (Karger et al. 1997). Measure both for `V` ∈ {1, 16, 128, 256}.

### 6.6 Cost of replication
Commit latency ≈ the RTT to the median follower plus fsync time. With group commit of batch `B`, throughput ≈ `B / (RTT + t_fsync)` commands per second until CPU-bound. We predict how throughput scales with `B` and with injected RTT (0, 10 and 50 ms via netem), then measure. Config **F** (a single control node, no replication) isolates exactly what consensus costs.

### 6.7 Duplicates
With lease `L`, renewal `L/3` and a task-duration distribution, the probability of a spurious redelivery, where a live worker misses renewals because of GC or network jitter, should be near zero once renewal is in place. Report observed `late_ack` counts per experiment. Under backup tasks, duplicates are expected and bounded by the number of backup leases issued.

---

## 7. Evaluation plan

### 7.1 Configurations

| Config | Scheduling | Cache | Control plane | Purpose |
|---|---|---|---|---|
| A | sequential, one process | off | none | reference output and T(1) |
| B / B-rr | static (blocks / round-robin) | off | Raft ×3 | naive and fair static baselines |
| C | dynamic, prefetch k | off | Raft ×3 | scheduling effect |
| D | dynamic | sharded + single-flight | Raft ×3 | cache effect |
| E | Celery + RabbitMQ (quorum queues), `acks_late=True` | Redis | RabbitMQ cluster ×3 | **existing-approach baseline** |
| F | dynamic | sharded | **single node, no replication** | isolates the cost of consensus |

### 7.2 Metrics
These are kept from v1: wall time, throughput, S(p), E(p), imbalance (max/mean busy), utilization, hit ratio and upstream requests.

New metrics:
* claim, ack and commit latency (p50/p99);
* election count and duration;
* time without a leader;
* `late_ack` and `conflict` counts;
* dead-letter count;
* recovery time per fault type;
* bytes on the wire per task;
* cache remap fraction;
* API availability under chaos.

### 7.3 Performance experiments (multi-host, 3 repeats minimum, medians with min–max)
1. **Strong scaling.** Workers 1, 2, 4, 8 and 16, up to 32 if hardware allows, spread evenly across hosts. Configs A–F. Real original data and expanded real data.
2. **Weak scaling.** Data grows with p, using nested subsets of the expanded set.
3. **Granularity.** b ∈ {1, 5, 25, 100, 500}, with the measured optimum compared against `b*` from §6.2.
4. **Consensus overhead.** F vs C/D; Raft n=3 vs n=5; group-commit B ∈ {1, 8, 64, 256}; injected RTT ∈ {0, 10, 50} ms.
5. **Cache.** Off, on, on with single-flight; shards 1–3; virtual nodes V ∈ {1, 16, 128, 256}; warm vs cold; live NCBI as a separate, clearly labelled experiment.
6. **Locality-aware scheduling** (Tier 2). Locality on vs off.

### 7.4 Fault-injection matrix (each scenario repeated at least 5 times with seeded timing)

| Fault | Injected during | Expected behaviour (pass criterion) |
|---|---|---|
| SIGKILL one worker | `extract_align` and `compare` | all tasks complete; output = A; redelivery after ≤ L |
| SIGKILL half the workers on one host | mid-run | same |
| SIGSTOP a worker for 2·L, then SIGCONT | mid-task | task re-leased; the late ack is counted, not conflicting; output = A |
| SIGKILL a follower | mid-run | no client-visible effect beyond latency |
| **SIGKILL the leader** | during a burst of ACKs | new leader within the bound in §6.3; no committed ack lost; uncommitted acks retried; output = A |
| **Partition the leader from the majority** | mid-run | old leader steps down and cannot commit; workers redirect; tokens from the old term are rejected for NACK/RENEW; output = A |
| Partition one worker host | mid-run | its tasks redelivered elsewhere; on heal, its acks are late or deduplicated |
| Kill 2 of 3 control nodes | mid-run | **writes stop** (correct CP behaviour); resume on restart; no state lost |
| Kill a cache shard | mid-run | hit ratio dips; keys remap ≈ 1/m; output = A |
| Clock skew ±500 ms on the leader | mid-run, then failover | safety invariants hold; extra redeliveries measured |
| 5% packet loss, 50 ms delay | whole run | completes; slowdown measured against §6.6 |
| Corrupt one log record on disk | node restart | CRC detects it; the node refuses to start, or truncates and catches up from the leader |

### 7.5 Correctness checking (runs after every experiment)
An automated checker reads the final state from **every** control node and the client-side event logs:

* **I1 — Completeness.** Every task is `done` or `dead-lettered`, the latter with a recorded permanent reason.
* **I2 — Logical uniqueness.** Exactly one result per logical key, and `conflicts = 0`.
* **I3 — Scientific parity.** SHA-256 over all logical results equals config A, and equals Phase 4/5 outputs where comparable.
* **I4 — Log matching.** All nodes' committed log prefixes are identical, and state-machine hashes agree at equal indices.
* **I5 — Election safety.** At most one leader per term, taken from the node event logs.
* **I6 — Fencing.** No NACK or RENEW with a stale token was ever applied.
* **I7 — No acknowledged loss.** Every ACK that a worker received `200 OK` for appears in the committed log.

A run that breaks any invariant is a **bug report**, not a data point. It is fixed, and the full matrix is re-run.

### 7.6 Validation controls kept from the proposal
Determinism across repeated runs; DENV-2 no-substitution negative control; reproduction of at least one published mismatch count; and the stale-cache test, where a changed accession or pipeline version must cause a miss and never silent reuse.

---

## 8. Comparison with existing approaches

| Property | Celery + RabbitMQ (E) | Workflow managers with task-hash caching (e.g. Nextflow `-resume`, Snakemake) | dsaudit v2 |
|---|---|---|---|
| Survives a worker crash | yes (`acks_late` redelivery) | yes (task retry) | yes |
| Survives coordinator/broker loss | broker: yes with quorum queues; **the submitting process is not replicated** | the driver process is a single point; recovery means re-launch and resume | **yes: the scheduler is the Raft leader's role** |
| Duplicate execution is detected and counted | no (application must handle it) | not a focus | **yes (`write_count`, `late_ack`, `conflicts`)** |
| Stale-lease writers fenced | no general mechanism | not applicable | **yes (tokens)** |
| Provenance per result (accession.version, hash, tool versions) | no | partial (task hash, work directory) | **yes, replicated with the result** |
| Raw throughput | likely higher (mature, C-backed broker) | n/a | **measured; reported honestly even if lower** |

Config E is run on the same hosts, the same tasks and the same fault schedule, so the comparison is measured, not asserted. The report states any claim about the workflow managers as "as documented", with a citation, because we will not benchmark them.

---

## 9. Team organisation (teamwork: 20 marks)

**Proposed split.** Adjust as needed; the point is that each person owns components end to end and reviews the other's.

| Area | Owner | Reviewer |
|---|---|---|
| Raft module, log persistence, snapshots, Raft unit and property tests | Nixon | William |
| Control-plane state machine (port of `store.py`), fencing, DAG release, invariant checker | William | Nixon |
| Worker client, lease renewal, MAFFT `extract_align` task, determinism tests | William | Nixon |
| Sharded cache, single-flight, consistent-hash ring | Nixon | William |
| Docker/compose deployment, chaos harness, netem/partition scripts | Nixon | William |
| Celery baseline (E), benchmark driver, plots | William | Nixon |
| Report, manuscript, slides | both (sections assigned in §10) | other member |

**Process evidence (this is what the marker sees in the repo):**
* Feature branches and pull requests into `main`. Every PR is reviewed by the other member before merge; no direct pushes to `main` after this document is accepted.
* GitHub Issues or a project board, one issue per component and per experiment, linked from PRs.
* Short weekly meeting notes in `docs/meetings/YYYY-MM-DD.md`, covering decisions, blockers and next actions.
* CI (GitHub Actions) runs unit tests and a 3-node Raft smoke test in containers on every PR.
* A contribution table in the report, cross-checkable against `git shortlog`.

---

## 10. Deliverables and reporting (presentation and reporting: 15 marks)

| Deliverable | Format | Content plan |
|---|---|---|
| Git repository | GitHub | code, `deploy/`, `docs/`, raw benchmark CSVs, a reproduction script (`make bench-all`), and this document |
| Project report | LaTeX, no page limit | full design; every protocol with pseudocode; proofs or arguments for I1–I7; all models (§6) with measured comparisons; full results; limitations; reproduction appendix |
| Manuscript | IEEE two-column LaTeX, 6–7 pages | Abstract · Introduction · Background (Raft, leases, consistent hashing, the domain) · Design · Correctness argument · Evaluation (scaling, granularity, consensus cost, faults, comparison with E) · Related work · Limitations · Conclusion |
| Presentation | slides plus a **live demo** | Run the audit on 3 hosts with the dashboard open. **Kill the leader mid-run** on stage, watch the election, and watch the run finish. Show that the checksum equals the sequential run. Partition a worker host and show its late acks being counted. Keep a recorded backup video in case the venue network fails. |

**Figures planned.**
* architecture diagram;
* Raft timeline of a leader-kill run (term vs time, commit index);
* strong and weak scaling with the Amdahl fit;
* granularity curve with the `b*` prediction;
* consensus-cost curve against RTT and group-commit batch;
* recovery-time CDFs per fault type;
* cache upstream requests with and without single-flight;
* a table comparing configs A–F.

---

## 11. Plan, priorities and risks

Today is 23 Nov 2026. **The final deadline must be confirmed with the course; the weeks below are relative and should be compressed to fit it.**

### 11.1 Tiers
* **Tier 1 (must ship).** Raft (election, replication, persistence) · replicated queue state machine with fencing and leader-stamped time · network workers with lease renewal · multi-host Docker deployment · MAFFT `extract_align` with Phase 4 parity · fault matrix rows for worker kill, leader kill, leader partition and minority loss · invariant checker · configs A, B, C, D, F · scaling and granularity experiments · report, manuscript and demo.
* **Tier 2 (should).** Sharded cache with single-flight (D at full strength) · Celery baseline E · snapshots and compaction · clock-skew and netem experiments · expanded real dataset · round-robin static.
* **Tier 3 (could).** Backup tasks for stragglers · locality-aware claiming · 5-node control plane on 5 hosts · long-duration availability experiment for §6.4.

### 11.2 Schedule (relative weeks)

| Week | Work | Exit criterion |
|---|---|---|
| 1 | Raft core: election and replication, in-process transport; state-machine port with deterministic `now`; MAFFT determinism test | Raft unit tests pass, including the "commit only current-term entries" test; state machine reproduces v1 output in-process |
| 2 | Real network transport; persistence and crash-recovery; worker HTTP client and lease renewal; Docker images; 3-host bring-up | an end-to-end run on 3 hosts with output = A |
| 3 | Chaos harness and invariant checker; fault matrix, Tier 1 rows; `extract_align` task and DAG release | all Tier 1 fault rows pass I1–I7; 22-distance parity resolved or explained |
| 4 | Sharded cache and single-flight; Celery baseline; snapshots; netem and skew | Tier 2 components merged with tests |
| 5 | Full benchmark campaign (§7.3) plus remaining fault rows; models fitted | raw CSVs committed; all figures generated by script |
| 6 | Report, manuscript, slides, demo rehearsal (with the backup video recorded) | submission |

### 11.3 Risks and contingencies

| Risk | Contingency |
|---|---|
| Hand-written Raft is not stable by the end of week 2 | Switch the consensus module to PySyncObj behind the same `propose()` interface. The state machine, fencing, workers, chaos tests and evaluation are unchanged. Report this honestly. Our own leader-election and log-replication code, with its tests, stays in the repo as a studied component. |
| Fewer than 3 independent machines | Use cloud VMs (free or student tiers) for the third host. As a last resort, use VMs on the two laptops, labelled *co-located*, with the independence caveat stated. |
| Venue network unreliable for the demo | Run the demo on a single host with network namespaces/containers, plus the recorded multi-host video. |
| MAFFT batch-sensitive | Per-sequence alignment tasks (§5.1). Granularity then only affects dispatch. |
| Expanded dataset download or filtering takes too long | Benchmarks fall back to the original 2,062 sequences with MAFFT added (much heavier per item), plus labelled synthetic ×k. |
| v2 slower than Celery on raw throughput | Expected and acceptable. The claim is correctness under failure plus provenance, at a measured cost. Report the numbers as they are. |
| Consensus overhead dominates small tasks | That is the §6.2 prediction (`b*` moves up). Report it, and pick `b` from the model. |

---

## 12. Scope boundaries (revised)

* **In scope (new):** Raft consensus for the control plane, fencing, multi-host deployment, a sharded cache, a distributed alignment stage, and an existing-system baseline.
* **Still out of scope:** Byzantine fault tolerance (justified by the trust model in §4.1), dynamic Raft membership changes, multi-region replication, Kubernetes (Docker Compose is enough at 3–5 hosts), and a general-purpose distributed database.
* **Scientific scope (unchanged):** the project verifies surrogate provenance and reports comparison sensitivity. It does not reconstruct TAK-003 insert sequences, and it does not evaluate vaccine efficacy, safety or policy.

---

## 13. Target repository layout

```
dsaudit/
  raft/          node.py (roles, timers), log.py (persistent log + CRC + snapshot), rpc.py (aiohttp transport)
  control/       statemachine.py (port of store.py), scheduler.py (leader loop), api.py, dashboard/
  worker.py      network client, lease renewal, task execution
  cache.py       version-aware cache (kept) + ring.py (consistent hashing) + singleflight.py
  tasks.py       manifest, DAG, provenance / reference_profile / extract_align / compare / aggregate
  science.py     unchanged pure functions (+ MAFFT wrapper)
  chaos/         faults.py (kill/stop/partition/netem/skew), schedules/*.yaml, checker.py (I1–I7)
  bench.py       experiment driver → bench_results/
baselines/       celery_app.py, compose file for RabbitMQ ×3
deploy/          Dockerfile, compose.ctl.yml, compose.worker.yml, compose.cache.yml, hosts.yaml
docs/            meetings/, report/ (LaTeX), manuscript/ (IEEE LaTeX), slides/
tests/           raft/, statemachine/, integration/ (3-node containers), science/
```

---

## 14. References

* Dean, J., & Ghemawat, S. (2004). MapReduce: Simplified data processing on large clusters. *OSDI '04*.
* Gray, C. G., & Cheriton, D. R. (1989). Leases: An efficient fault-tolerant mechanism for distributed file cache consistency. *SOSP '89*.
* Karger, D., Lehman, E., Leighton, T., Panigrahy, R., Levine, M., & Lewin, D. (1997). Consistent hashing and random trees. *STOC '97*.
* Katoh, K., & Standley, D. M. (2013). MAFFT multiple sequence alignment software version 7. *Molecular Biology and Evolution*, 30(4), 772–780.
* Kleppmann, M. (2017). *Designing Data-Intensive Applications*. O'Reilly (ch. 8–9: fencing tokens, leases, consensus).
* Moritz, P., et al. (2018). Ray: A distributed framework for emerging AI applications. *OSDI '18*.
* Nishtala, R., et al. (2013). Scaling Memcache at Facebook. *NSDI '13* (leases for thundering herds and stale sets).
* Ongaro, D., & Ousterhout, J. (2014). In search of an understandable consensus algorithm. *USENIX ATC '14*.
* World Wide Web Consortium. (2013). PROV-DM: The PROV data model.
* Domain references (Huang et al. 2000, 2003, 2013; Kinney et al. 1997; Osorio et al. 2011; Sittikul et al. 2026; Velasco 2024; Zhang et al. 2025) are as listed in the mid-project proposal.
