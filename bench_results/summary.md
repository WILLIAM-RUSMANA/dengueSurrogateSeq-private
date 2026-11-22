# dsaudit benchmark summary

Host: Linux-6.18.44-fc-v726-x86_64-with-glibc2.39, 4 CPU cores, Python 3.13.18. **Single-host parallelism: every number below comes from processes on one machine, not from multi-host scale-out.** Medians over 3 repeats (range in brackets). `latency` workload = SIMULATED 30 ms per upstream retrieval.

## Scientific parity

242 runs compared with the sequential reference (SHA-256 over every logical result); **240 identical**, 0 complete runs differing, 2 incomplete (see failure table).

## Scaling — `compute` workload

Sequential A: **1.435 s** (tasks: 159).

| config | p | wall s [min–max] | S(p)=T(1)/T(p) | E(p) | vs A | imbalance | utilis. | hit ratio | upstream |
|---|---|---|---|---|---|---|---|---|---|
| B | 1 | 1.650 [1.633–1.827] | 1.00 | 1.00 | 0.87× | 1.00 | 0.85 | – | 517 |
| B | 2 | 1.536 [1.518–1.641] | 1.07 | 0.54 | 0.93× | 1.82 | 0.47 | – | 517 |
| B | 4 | 0.909 [0.861–1.052] | 1.82 | 0.45 | 1.58× | 1.98 | 0.42 | – | 517 |
| B | 8 | 0.647 [0.622–0.742] | 2.55 | 0.32 | 2.22× | 2.08 | 0.39 | – | 517 |
| C | 1 | 1.713 [1.602–1.845] | 1.00 | 1.00 | 0.84× | 1.00 | 0.85 | – | 517 |
| C | 2 | 0.907 [0.870–0.963] | 1.89 | 0.94 | 1.58× | 1.02 | 0.82 | – | 517 |
| C | 4 | 0.545 [0.517–0.551] | 3.14 | 0.79 | 2.63× | 1.04 | 0.75 | – | 517 |
| C | 8 | 0.537 [0.520–0.587] | 3.19 | 0.40 | 2.67× | 1.13 | 0.62 | – | 517 |
| D | 1 | 1.624 [1.534–1.889] | 1.00 | 1.00 | 0.88× | 1.00 | 0.84 | 0.970 | 24 |
| D | 2 | 0.798 [0.779–0.874] | 2.03 | 1.02 | 1.80× | 1.00 | 0.81 | 0.970 | 24 |
| D | 4 | 0.516 [0.492–0.610] | 3.15 | 0.79 | 2.78× | 1.03 | 0.74 | 0.969 | 25 |
| D | 8 | 0.550 [0.510–0.599] | 2.95 | 0.37 | 2.61× | 1.14 | 0.65 | 0.968 | 27 |

## Scaling — `latency` workload

Sequential A: **17.716 s** (tasks: 159).

| config | p | wall s [min–max] | S(p)=T(1)/T(p) | E(p) | vs A | imbalance | utilis. | hit ratio | upstream |
|---|---|---|---|---|---|---|---|---|---|
| B | 1 | 18.087 [17.965–18.098] | 1.00 | 1.00 | 0.98× | 1.00 | 0.98 | – | 517 |
| B | 2 | 14.627 [14.529–14.803] | 1.24 | 0.62 | 1.21× | 1.63 | 0.60 | – | 517 |
| B | 4 | 8.188 [8.177–8.278] | 2.21 | 0.55 | 2.16× | 1.83 | 0.54 | – | 517 |
| B | 8 | 4.637 [4.615–4.702] | 3.90 | 0.49 | 3.82× | 2.06 | 0.48 | – | 517 |
| C | 1 | 17.979 [17.918–17.995] | 1.00 | 1.00 | 0.99× | 1.00 | 0.98 | – | 517 |
| C | 2 | 9.055 [9.042–9.079] | 1.99 | 0.99 | 1.96× | 1.00 | 0.98 | – | 517 |
| C | 4 | 4.587 [4.575–4.671] | 3.92 | 0.98 | 3.86× | 1.01 | 0.97 | – | 517 |
| C | 8 | 2.370 [2.322–2.386] | 7.59 | 0.95 | 7.48× | 1.02 | 0.96 | – | 517 |
| D | 1 | 2.421 [2.226–2.478] | 1.00 | 1.00 | 7.32× | 1.00 | 0.89 | 0.970 | 24 |
| D | 2 | 1.348 [1.285–1.434] | 1.80 | 0.90 | 13.14× | 1.01 | 0.87 | 0.968 | 26 |
| D | 4 | 0.759 [0.747–0.821] | 3.19 | 0.80 | 23.35× | 1.03 | 0.83 | 0.966 | 30 |
| D | 8 | 0.669 [0.650–0.733] | 3.62 | 0.45 | 26.49× | 1.09 | 0.76 | 0.961 | 36 |

## Task granularity — config C, 4 workers

| workload | batch size | tasks | wall s [min–max] | throughput tasks/s | imbalance | utilis. |
|---|---|---|---|---|---|---|
| compute | 1 | 2137 | 3.549 [3.218–3.607] | 602.1 | 1.01 | 0.74 |
| compute | 5 | 489 | 0.945 [0.914–0.948] | 517.6 | 1.03 | 0.77 |
| compute | 25 | 159 | 0.582 [0.574–0.613] | 273.1 | 1.04 | 0.74 |
| compute | 100 | 97 | 0.496 [0.474–0.535] | 195.6 | 1.11 | 0.70 |
| compute | 500 | 81 | 0.536 [0.535–0.555] | 151.2 | 1.26 | 0.71 |
| latency | 5 | 489 | 18.502 [18.502–18.502] | 26.4 | 1.00 | 0.99 |
| latency | 25 | 159 | 4.548 [4.548–4.548] | 35.0 | 1.01 | 0.97 |
| latency | 100 | 97 | 1.965 [1.965–1.965] | 49.4 | 1.02 | 0.94 |
| latency | 500 | 81 | 1.314 [1.314–1.314] | 61.7 | 1.04 | 0.91 |

## Data size and break-even — compute workload, 4 workers

`n` = first n circulating sequences per serotype (nested subsets of the real data).

| n per serotype | tasks | A s | C s | D s | C vs A | D vs A |
|---|---|---|---|---|---|---|
| 25 | 79 | 0.104 | 0.108 | 0.105 | 0.96× | 0.99× |
| 50 | 83 | 0.180 | 0.130 | 0.138 | 1.39× | 1.31× |
| 100 | 91 | 0.294 | 0.191 | 0.172 | 1.54× | 1.71× |
| 200 | 107 | 0.621 | 0.274 | 0.282 | 2.27× | 2.20× |
| 400 | 135 | 1.003 | 0.386 | 0.365 | 2.60× | 2.75× |
| all | 159 | 1.369 | 0.537 | 0.548 | 2.55× | 2.50× |

## Synthetic scale-up — compute workload

Sequences replicated ×k (**synthetic**, to emulate a larger corpus; not new biological data).

| ×k | tasks | A s | C p=1 s | C p=2 s | C p=4 s | speed-up p=4 vs A |
|---|---|---|---|---|---|---|
| 1 | 159 | 1.495 | 1.707 | 0.924 | 0.612 | 2.44× |
| 3 | 325 | 4.255 | 5.232 | 2.690 | 1.520 | 2.80× |
| 5 | 489 | 7.047 | 8.695 | 5.049 | 2.731 | 2.58× |

## Fault tolerance — SIGKILL one of 4 workers mid-run

| workload | scenario | status | tasks done/total | wall s | redelivered | extra writes | conflicts | output = no-failure run |
|---|---|---|---|---|---|---|---|---|
| compute | C: no failure | complete | 159/159 | 0.53 | 0 | 0 | 0 | True |
| compute | C: dynamic, SIGKILL one worker, no respawn | complete | 159/159 | 2.05 | 1 | 0 | 0 | True |
| compute | D: dynamic+cache, SIGKILL one worker, no respawn | complete | 159/159 | 2.06 | 1 | 0 | 0 | True |
| compute | C: no failure | complete | 159/159 | 0.52 | 0 | 0 | 0 | True |
| compute | C: dynamic, SIGKILL one worker, no respawn | complete | 159/159 | 2.04 | 1 | 0 | 0 | True |
| compute | D: dynamic+cache, SIGKILL one worker, no respawn | complete | 159/159 | 2.04 | 1 | 0 | 0 | True |
| compute | C: no failure | complete | 159/159 | 0.51 | 0 | 0 | 0 | True |
| compute | C: dynamic, SIGKILL one worker, no respawn | complete | 159/159 | 2.04 | 1 | 0 | 0 | True |
| compute | D: dynamic+cache, SIGKILL one worker, no respawn | complete | 159/159 | 2.07 | 1 | 0 | 0 | True |
| compute | B: static, SIGKILL one worker, no respawn | stranded | 129/159 | 0.82 | 0 | 0 | 0 | False |
| compute | B: static, SIGKILL one worker, WITH respawn | complete | 159/159 | 2.07 | 1 | 0 | 0 | True |
| latency | C: no failure | complete | 159/159 | 4.56 | 0 | 0 | 0 | True |
| latency | C: dynamic, SIGKILL one worker, no respawn | complete | 159/159 | 5.90 | 1 | 0 | 0 | True |
| latency | D: dynamic+cache, SIGKILL one worker, no respawn | complete | 159/159 | 2.18 | 1 | 0 | 0 | True |
| latency | C: no failure | complete | 159/159 | 4.53 | 0 | 0 | 0 | True |
| latency | C: dynamic, SIGKILL one worker, no respawn | complete | 159/159 | 5.92 | 1 | 0 | 0 | True |
| latency | D: dynamic+cache, SIGKILL one worker, no respawn | complete | 159/159 | 2.16 | 1 | 0 | 0 | True |
| latency | C: no failure | complete | 159/159 | 4.52 | 0 | 0 | 0 | True |
| latency | C: dynamic, SIGKILL one worker, no respawn | complete | 159/159 | 5.91 | 1 | 0 | 0 | True |
| latency | D: dynamic+cache, SIGKILL one worker, no respawn | complete | 159/159 | 2.16 | 1 | 0 | 0 | True |
| latency | B: static, SIGKILL one worker, no respawn | stranded | 140/159 | 8.21 | 0 | 0 | 0 | False |
| latency | B: static, SIGKILL one worker, WITH respawn | complete | 159/159 | 8.25 | 1 | 0 | 0 | True |

## Caching — 4 workers

| workload | setting | wall s [min–max] | hit ratio | upstream requests |
|---|---|---|---|---|
| compute | cache off | 0.577 [0.519–0.582] | – | 517 |
| compute | cold cache | 0.530 [0.463–0.620] | 0.969 | 25 |
| compute | cold cache, shared | 0.500 [0.488–0.502] | 0.970 | 24 |
| compute | warm cache (second run, same Redis) | 0.512 [0.480–0.515] | 1.000 | 0 |
| latency | cache off | 4.605 [4.581–4.662] | – | 517 |
| latency | cold cache | 0.826 [0.805–0.839] | 0.966 | 30 |
| latency | cold cache, shared | 0.798 [0.755–0.800] | 0.966 | 30 |
| latency | warm cache (second run, same Redis) | 0.526 [0.519–0.574] | 1.000 | 0 |
