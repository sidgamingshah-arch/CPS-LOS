# Load measurement — 2026-12-23T04:09:51+00:00

**A reference measurement on this host, not a production capacity claim.**

- Source tree: commit `eebc5778` (stated after the run; this report predates the suite's own source-tree line). Changed after it, so not in the measured JVMs: `cbf64d2e` added the cache bus's resync after the first LISTEN, its periodic `SELECT 1` probe and the S3 task-role refresh back-off; the week-4 review fixes then made the resync expire each cache instead of dropping it and reset the reconnect back-off only after a probe answers, put the S3 credentials client on a no-proxy transport with a 2 s failure window and a margin re-poll, and made the module guard exit at once on a lock error that is not contention. On this run's path (PostgreSQL, the bus on, the filesystem DMS) only the bus changes apply: one resync per LISTEN and one `SELECT 1` per instance every 15 s. The figures below were not re-measured.
- Host: vm · Linux-6.18.44-fc-v5705-x86_64-with-glibc2.39 · 4 CPUs
- JVM: openjdk version "21.0.13.1" 2026-11-17 · flags `-Xms1g -Xmx1g`
- PostgreSQL: 16.16 (Ubuntu 16.16-0ubuntu0.24.04.1) (private cluster; durability for the measurement: fsync = on, synchronous_commit = on, full_page_writes = on)
- Gateway: the shipped Theme L limits, unchanged (rate capacity 5000, refill 1000/s per principal and route); virtual users rotate over distinct principals

**Result: PASS** (every gate below)

| Level | Class | Samples | Throughput /s | p50 ms | p90 ms | p95 ms | Max ms | Bound ms |
|---|---|---|---|---|---|---|---|---|
| nominal (4 VUs) | INTERACTIVE_READ | 1906 | 31.77 | 16.7 | 109.9 | 132.3 | 222.9 | 2000 |
| nominal (4 VUs) | TRANSACTION_WRITE | 1270 | 21.17 | 40.3 | 95.0 | 111.8 | 191.0 | 3000 |
| nominal (4 VUs) | HEAVY_COMPUTE | 1909 | 31.82 | 47.8 | 92.0 | 107.5 | 237.5 | 5000 |
| peak (12 VUs) | INTERACTIVE_READ | 4746 | 79.1 | 19.6 | 113.9 | 128.7 | 252.8 | 2000 |
| peak (12 VUs) | TRANSACTION_WRITE | 3160 | 52.67 | 50.8 | 101.4 | 116.5 | 185.2 | 3000 |
| peak (12 VUs) | HEAVY_COMPUTE | 4744 | 79.07 | 67.5 | 101.2 | 111.7 | 187.0 | 5000 |

| Gate | Level | Result | Detail |
|---|---|---|---|
| LATENCY INTERACTIVE_READ p90 | nominal | PASS | p90 110 ms vs 2000 ms |
| LATENCY INTERACTIVE_READ p95 | nominal | PASS | p95 132 ms vs 2000 ms |
| LATENCY TRANSACTION_WRITE p90 | nominal | PASS | p90 95 ms vs 3000 ms |
| LATENCY TRANSACTION_WRITE p95 | nominal | PASS | p95 112 ms vs 3000 ms |
| LATENCY HEAVY_COMPUTE p90 | nominal | PASS | p90 92 ms vs 5000 ms |
| LATENCY HEAVY_COMPUTE p95 | nominal | PASS | p95 108 ms vs 5000 ms |
| NO_5XX | nominal | PASS | 0 5xx |
| NO_UNEXPECTED_STATUS | nominal | PASS | none |
| LATENCY INTERACTIVE_READ p90 | peak | PASS | p90 114 ms vs 2000 ms |
| LATENCY INTERACTIVE_READ p95 | peak | PASS | p95 129 ms vs 2000 ms |
| LATENCY TRANSACTION_WRITE p90 | peak | PASS | p90 101 ms vs 3000 ms |
| LATENCY TRANSACTION_WRITE p95 | peak | PASS | p95 116 ms vs 3000 ms |
| LATENCY HEAVY_COMPUTE p90 | peak | PASS | p90 101 ms vs 5000 ms |
| LATENCY HEAVY_COMPUTE p95 | peak | PASS | p95 112 ms vs 5000 ms |
| NO_5XX | peak | PASS | 0 5xx |
| NO_UNEXPECTED_STATUS | peak | PASS | none |
| CORRECTNESS_UNDER_LOAD | after | PASS | the compute fixtures' figures re-read equal the pre-run snapshot |
| DEGRADATION INTERACTIVE_READ p95 | peak/nominal | PASS | p95 129 ms / max(132, 50) ms = 0.97 vs 2.0 |
| DEGRADATION TRANSACTION_WRITE p95 | peak/nominal | PASS | p95 116 ms / max(112, 50) ms = 1.04 vs 2.0 |
| DEGRADATION HEAVY_COMPUTE p95 | peak/nominal | PASS | p95 112 ms / max(108, 50) ms = 1.04 vs 2.0 |

Per endpoint (reported, not gated):

| Level | Endpoint | Samples | p50 ms | p90 ms | p95 ms |
|---|---|---|---|---|---|
| nominal | case-view | 636 | 86.6 | 142.5 | 157.2 |
| nominal | risk-summary | 636 | 13.2 | 28.2 | 33.0 |
| nominal | application | 634 | 7.9 | 18.3 | 23.2 |
| nominal | create-application | 634 | 65.0 | 111.5 | 122.9 |
| nominal | add-facility | 636 | 23.4 | 46.1 | 54.6 |
| nominal | rate | 637 | 59.7 | 103.4 | 124.5 |
| nominal | capital | 636 | 33.8 | 71.2 | 84.1 |
| nominal | pricing | 636 | 49.9 | 94.8 | 107.1 |
| peak | case-view | 1582 | 100.1 | 134.7 | 145.4 |
| peak | risk-summary | 1580 | 16.4 | 29.8 | 34.0 |
| peak | application | 1584 | 10.4 | 21.4 | 26.4 |
| peak | create-application | 1582 | 80.2 | 116.5 | 128.5 |
| peak | add-facility | 1578 | 28.5 | 47.2 | 53.8 |
| peak | rate | 1581 | 78.1 | 110.4 | 119.8 |
| peak | capital | 1579 | 47.9 | 69.0 | 77.2 |
| peak | pricing | 1584 | 74.5 | 104.1 | 113.1 |

- Connection errors or timeouts (status 0) at nominal: 0
- Connection errors or timeouts (status 0) at peak: 0

Peak over nominal (reported, not gated):

- INTERACTIVE_READ p90: 1.04×
- INTERACTIVE_READ p95: 0.97×
- TRANSACTION_WRITE p90: 1.07×
- TRANSACTION_WRITE p95: 1.04×
- HEAVY_COMPUTE p90: 1.1×
- HEAVY_COMPUTE p95: 1.04×
