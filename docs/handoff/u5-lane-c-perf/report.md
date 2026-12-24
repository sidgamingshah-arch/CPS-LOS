# Load measurement — 2026-12-24T19:21:37+00:00

**A reference measurement on this host, not a production capacity claim.**

- Source tree: commit `f1456ead5e5bca967fe02e273118479a59707501` (clean)
- Host: vm · Linux-6.18.44-fc-v5705-x86_64-with-glibc2.39 · 4 CPUs
- JVM: openjdk version "21.0.13.1" 2026-11-17 · flags `-Xms1g -Xmx1g`
- PostgreSQL: 16.16 (Ubuntu 16.16-0ubuntu0.24.04.1) (private cluster; durability for the measurement: fsync = on, synchronous_commit = on, full_page_writes = on)
- Gateway: the shipped Theme L limits, unchanged (rate capacity 5000, refill 1000/s per principal and route); virtual users rotate over distinct principals

**Result: PASS** (every gate below)

| Level | Class | Samples | Throughput /s | p50 ms | p90 ms | p95 ms | Max ms | Bound ms |
|---|---|---|---|---|---|---|---|---|
| nominal (4 VUs) | INTERACTIVE_READ | 1076 | 17.93 | 28.9 | 192.4 | 231.3 | 358.4 | 2000 |
| nominal (4 VUs) | TRANSACTION_WRITE | 718 | 11.97 | 73.9 | 164.9 | 193.4 | 334.6 | 3000 |
| nominal (4 VUs) | HEAVY_COMPUTE | 1075 | 17.92 | 84.0 | 159.3 | 187.8 | 359.4 | 5000 |
| peak (12 VUs) | INTERACTIVE_READ | 2663 | 44.38 | 36.1 | 205.4 | 232.6 | 375.7 | 2000 |
| peak (12 VUs) | TRANSACTION_WRITE | 1769 | 29.48 | 92.4 | 187.8 | 214.9 | 318.3 | 3000 |
| peak (12 VUs) | HEAVY_COMPUTE | 2658 | 44.3 | 117.9 | 179.0 | 199.2 | 375.7 | 5000 |

| Gate | Level | Result | Detail |
|---|---|---|---|
| LATENCY INTERACTIVE_READ p90 | nominal | PASS | p90 192 ms vs 2000 ms |
| LATENCY INTERACTIVE_READ p95 | nominal | PASS | p95 231 ms vs 2000 ms |
| LATENCY TRANSACTION_WRITE p90 | nominal | PASS | p90 165 ms vs 3000 ms |
| LATENCY TRANSACTION_WRITE p95 | nominal | PASS | p95 193 ms vs 3000 ms |
| LATENCY HEAVY_COMPUTE p90 | nominal | PASS | p90 159 ms vs 5000 ms |
| LATENCY HEAVY_COMPUTE p95 | nominal | PASS | p95 188 ms vs 5000 ms |
| NO_5XX | nominal | PASS | 0 5xx |
| NO_UNEXPECTED_STATUS | nominal | PASS | none |
| LATENCY INTERACTIVE_READ p90 | peak | PASS | p90 205 ms vs 2000 ms |
| LATENCY INTERACTIVE_READ p95 | peak | PASS | p95 233 ms vs 2000 ms |
| LATENCY TRANSACTION_WRITE p90 | peak | PASS | p90 188 ms vs 3000 ms |
| LATENCY TRANSACTION_WRITE p95 | peak | PASS | p95 215 ms vs 3000 ms |
| LATENCY HEAVY_COMPUTE p90 | peak | PASS | p90 179 ms vs 5000 ms |
| LATENCY HEAVY_COMPUTE p95 | peak | PASS | p95 199 ms vs 5000 ms |
| NO_5XX | peak | PASS | 0 5xx |
| NO_UNEXPECTED_STATUS | peak | PASS | none |
| CORRECTNESS_UNDER_LOAD | after | PASS | the compute fixtures' figures re-read equal the pre-run snapshot |
| DEGRADATION INTERACTIVE_READ p95 | peak/nominal | PASS | p95 233 ms / max(231, 50) ms = 1.01 vs 2.0 |
| DEGRADATION TRANSACTION_WRITE p95 | peak/nominal | PASS | p95 215 ms / max(193, 50) ms = 1.11 vs 2.0 |
| DEGRADATION HEAVY_COMPUTE p95 | peak/nominal | PASS | p95 199 ms / max(188, 50) ms = 1.06 vs 2.0 |
| AI_LATENCY AI_DRAFT p90 | nominal | PASS | overhead p90 238 ms vs 3000 ms |
| AI_LATENCY AI_DRAFT p95 | nominal | PASS | overhead p95 305 ms vs 3000 ms |
| AI_LATENCY AI_COPILOT p90 | nominal | PASS | overhead p90 293 ms vs 5000 ms |
| AI_LATENCY AI_COPILOT p95 | nominal | PASS | overhead p95 293 ms vs 5000 ms |
| AI_MODEL_DRAFTED | nominal | PASS | every answer model-drafted; every endpoint sampled |
| AI_NO_5XX | nominal | PASS | 0 5xx |
| AI_NO_UNEXPECTED_STATUS | nominal | PASS | none |
| AI_LATENCY AI_DRAFT p90 | peak | PASS | overhead p90 232 ms vs 3000 ms |
| AI_LATENCY AI_DRAFT p95 | peak | PASS | overhead p95 268 ms vs 3000 ms |
| AI_LATENCY AI_COPILOT p90 | peak | PASS | overhead p90 385 ms vs 5000 ms |
| AI_LATENCY AI_COPILOT p95 | peak | PASS | overhead p95 390 ms vs 5000 ms |
| AI_MODEL_DRAFTED | peak | PASS | every answer model-drafted; every endpoint sampled |
| AI_NO_5XX | peak | PASS | 0 5xx |
| AI_NO_UNEXPECTED_STATUS | peak | PASS | none |
| AI_LEDGER commentary | after | PASS | 46 answered model calls in the window vs 39 samples |
| AI_LEDGER copilot | after | PASS | 40 answered model calls in the window vs 35 samples |
| AI_LEDGER rag-narrative | after | PASS | 40 answered model calls in the window vs 36 samples |
| AI_LEDGER translation | after | PASS | 42 answered model calls in the window vs 37 samples |
| AI_RESPONDER_HONEST | after | PASS | the responder served every sample at its modelled time |
| AI_FIGURES_UNCHANGED | after | PASS | the AI deals' figures of record are byte-identical |

Per endpoint (reported, not gated):

| Level | Endpoint | Samples | p50 ms | p90 ms | p95 ms |
|---|---|---|---|---|---|
| nominal | case-view | 360 | 152.0 | 243.6 | 271.1 |
| nominal | risk-summary | 358 | 24.2 | 48.1 | 58.7 |
| nominal | application | 358 | 14.7 | 34.8 | 43.3 |
| nominal | create-application | 360 | 121.8 | 192.2 | 222.7 |
| nominal | add-facility | 358 | 42.0 | 77.3 | 96.1 |
| nominal | rate | 358 | 101.8 | 171.1 | 196.1 |
| nominal | capital | 358 | 63.8 | 109.5 | 133.3 |
| nominal | pricing | 359 | 92.2 | 169.7 | 197.9 |
| peak | case-view | 889 | 180.8 | 250.8 | 278.2 |
| peak | risk-summary | 887 | 30.9 | 53.5 | 62.0 |
| peak | application | 887 | 18.7 | 40.2 | 51.3 |
| peak | create-application | 884 | 147.4 | 214.9 | 237.8 |
| peak | add-facility | 885 | 52.0 | 83.0 | 96.7 |
| peak | rate | 887 | 136.5 | 196.1 | 215.9 |
| peak | capital | 886 | 80.4 | 123.7 | 141.7 |
| peak | pricing | 885 | 130.0 | 186.9 | 205.8 |

- Connection errors or timeouts (status 0) at nominal: 0
- Connection errors or timeouts (status 0) at peak: 0

Peak over nominal (reported, not gated):

- INTERACTIVE_READ p90: 1.07×
- INTERACTIVE_READ p95: 1.01×
- TRANSACTION_WRITE p90: 1.14×
- TRANSACTION_WRITE p95: 1.11×
- HEAVY_COMPUTE p90: 1.12×
- HEAVY_COMPUTE p95: 1.06×

## AI lane

- Responder: a synthetic profile: ttft 300 ms, 40 tokens/s per sequence, completion tokens {'default': 120, 'commentary': 200, 'translation': 40}, 8 slots, label `perf-responder` — not a model, not a measurement of any hardware.
- Tokens: estimates from the responder (prompt characters / 4, completion words).
- Figures of record: the AI deals' figures of record are byte-identical; the AI deals are rated but never routed, booked or provisioned, so routing, exposure and ECL do not exist for them.

| Level | Class | Samples | Fallbacks | p50 ms | p90 ms | p95 ms | Overhead p50 ms | Overhead p90 ms | Overhead p95 ms | Overhead bound ms |
|---|---|---|---|---|---|---|---|---|---|---|
| nominal (2 AI VUs) | AI_DRAFT | 26 | 0 | 3397.8 | 5538.4 | 5604.5 | 105.9 | 238.4 | 304.5 | 3000 |
| nominal (2 AI VUs) | AI_COPILOT | 8 | 0 | 3531.1 | 3592.8 | 3592.8 | 231.1 | 292.8 | 292.8 | 5000 |
| peak (6 AI VUs) | AI_DRAFT | 86 | 0 | 3400.3 | 5531.7 | 5568.2 | 101.8 | 231.7 | 268.2 | 3000 |
| peak (6 AI VUs) | AI_COPILOT | 27 | 0 | 3558.9 | 3684.7 | 3689.7 | 258.9 | 384.7 | 389.7 | 5000 |

Per AI endpoint (reported, not gated):

| Level | Endpoint | Capability | Samples | Fallbacks | p50 ms | p90 ms | p95 ms | Modelled ms | Overhead p50 ms | Overhead p90 ms | Overhead p95 ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| nominal | rag | rag-narrative | 8 | 0 | 3380.4 | 3434.1 | 3434.1 | 3300.0 | 80.4 | 134.1 | 134.1 |
| nominal | commentary | commentary | 10 | 0 | 5493.2 | 5604.5 | 5611.5 | 5300.0 | 193.2 | 304.5 | 311.5 |
| nominal | translate | translation | 8 | 0 | 1381.0 | 1429.6 | 1429.6 | 1300.0 | 81.0 | 129.6 | 129.6 |
| nominal | copilot | copilot | 8 | 0 | 3531.1 | 3592.8 | 3592.8 | 3300.0 | 231.1 | 292.8 | 292.8 |
| peak | rag | rag-narrative | 28 | 0 | 3400.3 | 3441.2 | 3442.8 | 3300.0 | 100.3 | 141.2 | 142.8 |
| peak | commentary | commentary | 29 | 0 | 5501.5 | 5581.9 | 5611.2 | 5300.0 | 201.5 | 281.9 | 311.2 |
| peak | translate | translation | 29 | 0 | 1370.5 | 1417.9 | 1418.9 | 1300.0 | 70.5 | 117.9 | 118.9 |
| peak | copilot | copilot | 27 | 0 | 3558.9 | 3684.7 | 3689.7 | 3300.0 | 258.9 | 384.7 | 389.7 |

The ledger per capability (the call as the boundary saw it; reported):

| Capability | Rows | Answered model calls | Outcomes | latency p50 / p90 / p95 ms | prompt tokens p50 / p95 | completion tokens p50 / p95 |
|---|---|---|---|---|---|---|
| rag-narrative | 40 | 40 | ANSWERED 40 | 3324 / 3339 / 3354 | 638 / 638 | 132 / 132 |
| commentary | 46 | 46 | ANSWERED 46 | 5328 / 5348 / 5353 | 681 / 681 | 212 / 212 |
| translation | 42 | 42 | ANSWERED 42 | 1325 / 1349 / 1381 | 455 / 455 | 52 / 52 |
| copilot | 40 | 40 | ANSWERED 40 | 3341 / 3368 / 3377 | 497 / 497 | 132 / 132 |

The responder's held time (queue + service; reported):

| Capability | Calls | held p50 / p90 / p95 ms |
|---|---|---|
| commentary | 46 | 5302.8 / 5308.9 / 5311.5 |
| copilot | 40 | 3302.6 / 3315.0 / 3317.8 |
| rag-narrative | 40 | 3303.1 / 3311.6 / 3314.0 |
| translation | 42 | 1302.4 / 1307.5 / 1308.9 |

AI peak over nominal on latency (reported, not gated):

- AI_DRAFT p95: 0.99×
- AI_COPILOT p95: 1.03×
