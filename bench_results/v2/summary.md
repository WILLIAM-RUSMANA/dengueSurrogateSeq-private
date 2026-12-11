# dsaudit v2 Benchmark Summary (`single-host-3node-tcp`)

- **Deployment label**: `single-host-3node-tcp` (all control nodes and workers run over real loopback TCP sockets on a single host)
- **Mode**: `quick` (`reps=1`)
- **All invariants (I1–I7) passed**: `True`
- **Total benchmark runtime**: `182.12s`

## 1. Scaling & Configuration Comparison

Sequential baseline (Config A, `max_seqs=16`, `b=8`): **2.8226s**

| Config | p=1 wall (s) | p=2 wall (s) | p=4 wall (s) |
|---|---:|---:|---:|
| B | 7.1503 | 6.4763 | 6.6029 |
| B-rr | 6.6973 | 6.0508 | 4.5784 |
| C | 6.6139 | 5.5332 | 5.8591 |
| D | 5.7030 | 4.3148 | 3.9027 |
| F | 4.6842 | 3.7369 | 3.3945 |

- **Amdahl fit (Config C relative speedup)**: `f = 0.7983`, `S_inf = 1.25`, `R^2 = 0.5256`
- **Gustafson scaled speedup** for `p=[1, 2, 4]`: `[1.0, 1.2017, 1.6051]`

## 2. Granularity Sweep (Config C, Raft x3, `p=4`)

Estimated `t = 0.00144s`, `c = 0.106945s`, `N = 160` → Model `b* = 54.5` (measured optimum `b = 100`).

| Batch size `b` | Tasks | Measured wall (s) | §6.2 Model T(b) (s) |
|---:|---:|---:|---:|
| 1 | 160 | 4.7977 | 4.3369 |
| 5 | 32 | 1.1416 | 0.9204 |
| 25 | 8 | 0.5608 | 0.2647 |
| 100 | 4 | 0.5199 | 0.2444 |
| 500 | 4 | 0.5369 | 0.7863 |

## 3. Consensus Overhead (Config F vs Raft n=3)

Config F (`n=1`, `RTT=0ms`): **5169.7 cmds/s**

| RTT (ms) | Group-commit B | Measured (cmds/s) | §6.6 Model B/(RTT+t) (cmds/s) |
|---:|---:|---:|---:|
| 0 | 1 | 162.2 | 162.2 |
| 0 | 8 | 1667.9 | 1297.6 |
| 0 | 64 | 2733.2 | 10381.1 |
| 10 | 1 | 59.3 | 61.9 |
| 10 | 8 | 1283.1 | 494.9 |
| 10 | 64 | 1902.6 | 3959.2 |
| 50 | 1 | 25.4 | 17.8 |
| 50 | 8 | 1094.4 | 142.4 |
| 50 | 64 | 1084.5 | 1139.5 |

## 4. Cache, Single-Flight (*SIMULATED retrieval latency (snapshot source)*, `sim_latency_ms=15.0`) & Consistent Hashing

| Cache Mode | Upstream Requests | Hit Ratio | Coalesced (SF) | Wall (s) |
|---|---:|---:|---:|---:|
| off | 75 | 0.000 | 0 | 1.3614 |
| sharded_sf_off | 25 | 0.648 | 0 | 1.1868 |
| sharded_sf_on | 24 | 0.659 | 1 | 1.2597 |

Consistent-hash ring (`m=3`, `keys=2000`):

| Vnodes V | Imbalance (max/mean) | Remap (measured) | Theory 1/m | Modulo (measured) | Theory (m-1)/m |
|---:|---:|---:|---:|---:|---:|
| 1 | 1.4145 | 0.4290 | 0.3333 | 0.6555 | 0.6667 |
| 16 | 1.2195 | 0.2570 | 0.3333 | 0.6555 | 0.6667 |
| 128 | 1.0245 | 0.3415 | 0.3333 | 0.6555 | 0.6667 |
| 256 | 1.0230 | 0.3215 | 0.3333 | 0.6555 | 0.6667 |

## 5. Fault-Injection Matrix (I1–I7 Verified)

| Scenario | Median Recovery (s) | Max Recovery (s) | Late ACKs | Conflicts | I1–I7 Pass |
|---|---:|---:|---:|---:|:---:|
| `kill_one_worker` | 0.0429 | 0.0429 | 0 | 0 | PASS |
| `pause_worker_2L` | 1.4421 | 1.4421 | 1 | 0 | PASS |
| `kill_follower` | 0.0029 | 0.0029 | 1 | 0 | PASS |
| `kill_leader_during_ack_burst` | 0.1920 | 0.1920 | 3 | 0 | PASS |
| `partition_leader_from_majority` | 0.5281 | 0.5281 | 0 | 0 | PASS |
| `kill_two_of_three_ctl` | 0.6071 | 0.6071 | 4 | 0 | PASS |
| `kill_cache_shard` | 0.0000 | 0.0000 | 0 | 0 | PASS |
| `leader_clock_skew_500ms` | 0.1565 | 0.1565 | 1 | 0 | PASS |
| `netem_5pct_loss_50ms_delay` | 0.0000 | 0.0000 | 0 | 0 | PASS |
| `corrupt_wal_record_on_disk` | 0.8090 | 0.8090 | 0 | 0 | PASS |
