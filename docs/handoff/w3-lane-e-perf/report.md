# Load measurement — 2026-12-22T11:31:08+00:00

**A reference measurement on this host, not a production capacity claim.**

- Host: vm · Linux-6.18.44-fc-v4990-x86_64-with-glibc2.39 · 4 CPUs
- JVM: openjdk version "21.0.13.1" 2026-11-17 · flags `-Xms1g -Xmx1g`
- PostgreSQL: 16.16 (Ubuntu 16.16-0ubuntu0.24.04.1) (private cluster, fsync off — a test cluster, see _pg_harness.py)
- Gateway: the shipped Theme L limits, unchanged (rate capacity 5000, refill 1000/s per principal and route); virtual users rotate over distinct principals

**Result: PASS** (every gate below)

| Level | Class | Samples | Throughput /s | p50 ms | p90 ms | p95 ms | Max ms | Bound ms |
|---|---|---|---|---|---|---|---|---|
| nominal (4 VUs) | INTERACTIVE_READ | 920 | 15.33 | 34.0 | 203.9 | 235.6 | 414.0 | 2000 |
| nominal (4 VUs) | TRANSACTION_WRITE | 612 | 10.2 | 88.9 | 185.8 | 217.1 | 366.3 | 3000 |
| nominal (4 VUs) | HEAVY_COMPUTE | 920 | 15.33 | 105.8 | 176.0 | 202.1 | 365.4 | 5000 |
| peak (12 VUs) | INTERACTIVE_READ | 1954 | 32.57 | 50.9 | 282.1 | 310.4 | 476.0 | 2000 |
| peak (12 VUs) | TRANSACTION_WRITE | 1302 | 21.7 | 128.7 | 250.1 | 275.7 | 418.5 | 3000 |
| peak (12 VUs) | HEAVY_COMPUTE | 1953 | 32.55 | 159.3 | 237.6 | 262.4 | 407.4 | 5000 |

| Gate | Level | Result | Detail |
|---|---|---|---|
| LATENCY INTERACTIVE_READ p90 | nominal | PASS | p90 204 ms vs 2000 ms |
| LATENCY INTERACTIVE_READ p95 | nominal | PASS | p95 236 ms vs 2000 ms |
| LATENCY TRANSACTION_WRITE p90 | nominal | PASS | p90 186 ms vs 3000 ms |
| LATENCY TRANSACTION_WRITE p95 | nominal | PASS | p95 217 ms vs 3000 ms |
| LATENCY HEAVY_COMPUTE p90 | nominal | PASS | p90 176 ms vs 5000 ms |
| LATENCY HEAVY_COMPUTE p95 | nominal | PASS | p95 202 ms vs 5000 ms |
| NO_5XX | nominal | PASS | 0 5xx |
| NO_UNEXPECTED_STATUS | nominal | PASS | none |
| LATENCY INTERACTIVE_READ p90 | peak | PASS | p90 282 ms vs 2000 ms |
| LATENCY INTERACTIVE_READ p95 | peak | PASS | p95 310 ms vs 2000 ms |
| LATENCY TRANSACTION_WRITE p90 | peak | PASS | p90 250 ms vs 3000 ms |
| LATENCY TRANSACTION_WRITE p95 | peak | PASS | p95 276 ms vs 3000 ms |
| LATENCY HEAVY_COMPUTE p90 | peak | PASS | p90 238 ms vs 5000 ms |
| LATENCY HEAVY_COMPUTE p95 | peak | PASS | p95 262 ms vs 5000 ms |
| NO_5XX | peak | PASS | 0 5xx |
| NO_UNEXPECTED_STATUS | peak | PASS | none |
| CORRECTNESS_UNDER_LOAD | after | PASS | the compute fixtures' figures re-read equal the pre-run snapshot |

Peak over nominal (reported, not gated):

- INTERACTIVE_READ p90: 1.38×
- INTERACTIVE_READ p95: 1.32×
- TRANSACTION_WRITE p90: 1.35×
- TRANSACTION_WRITE p95: 1.27×
- HEAVY_COMPUTE p90: 1.35×
- HEAVY_COMPUTE p95: 1.3×
