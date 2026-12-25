# Load measurement — 2026-12-25T16:33:23+00:00

**A reference measurement on this host, not a production capacity claim.**

- Source tree: commit `3b32162f955857e6737aaeea21c1f54ef49a6342` (clean)
- Host: vm · Linux-6.18.44-fc-v5705-x86_64-with-glibc2.39 · 4 CPUs
- JVM: openjdk version "21.0.13.1" 2026-11-17 · flags `-Xms1g -Xmx1g`
- PostgreSQL: 16.16 (Ubuntu 16.16-0ubuntu0.24.04.1) (private cluster; durability for the measurement: fsync = on, synchronous_commit = on, full_page_writes = on)
- Gateway: the shipped Theme L limits, unchanged (rate capacity 5000, refill 1000/s per principal and route); virtual users rotate over distinct principals

**Result: PASS** (every gate below)

| Level | Class | Samples | Throughput /s | p50 ms | p90 ms | p95 ms | Max ms | Bound ms |
|---|---|---|---|---|---|---|---|---|
| nominal (4 VUs) | INTERACTIVE_READ | 1437 | 23.95 | 18.7 | 140.6 | 161.3 | 263.3 | 2000 |
| nominal (4 VUs) | TRANSACTION_WRITE | 959 | 15.98 | 53.0 | 129.8 | 152.8 | 220.7 | 3000 |
| nominal (4 VUs) | HEAVY_COMPUTE | 1440 | 24.0 | 68.4 | 115.2 | 132.5 | 281.1 | 5000 |
| peak (12 VUs) | INTERACTIVE_READ | 3108 | 51.8 | 31.2 | 177.3 | 201.0 | 302.0 | 2000 |
| peak (12 VUs) | TRANSACTION_WRITE | 2069 | 34.48 | 74.5 | 156.9 | 176.2 | 373.0 | 3000 |
| peak (12 VUs) | HEAVY_COMPUTE | 3109 | 51.82 | 101.7 | 156.9 | 175.7 | 286.0 | 5000 |

| Gate | Level | Result | Detail |
|---|---|---|---|
| LATENCY INTERACTIVE_READ p90 | nominal | PASS | p90 141 ms vs 2000 ms |
| LATENCY INTERACTIVE_READ p95 | nominal | PASS | p95 161 ms vs 2000 ms |
| LATENCY TRANSACTION_WRITE p90 | nominal | PASS | p90 130 ms vs 3000 ms |
| LATENCY TRANSACTION_WRITE p95 | nominal | PASS | p95 153 ms vs 3000 ms |
| LATENCY HEAVY_COMPUTE p90 | nominal | PASS | p90 115 ms vs 5000 ms |
| LATENCY HEAVY_COMPUTE p95 | nominal | PASS | p95 132 ms vs 5000 ms |
| NO_5XX | nominal | PASS | 0 5xx |
| NO_UNEXPECTED_STATUS | nominal | PASS | none |
| LATENCY INTERACTIVE_READ p90 | peak | PASS | p90 177 ms vs 2000 ms |
| LATENCY INTERACTIVE_READ p95 | peak | PASS | p95 201 ms vs 2000 ms |
| LATENCY TRANSACTION_WRITE p90 | peak | PASS | p90 157 ms vs 3000 ms |
| LATENCY TRANSACTION_WRITE p95 | peak | PASS | p95 176 ms vs 3000 ms |
| LATENCY HEAVY_COMPUTE p90 | peak | PASS | p90 157 ms vs 5000 ms |
| LATENCY HEAVY_COMPUTE p95 | peak | PASS | p95 176 ms vs 5000 ms |
| NO_5XX | peak | PASS | 0 5xx |
| NO_UNEXPECTED_STATUS | peak | PASS | none |
| CORRECTNESS_UNDER_LOAD | after | PASS | the compute fixtures' figures re-read equal the pre-run snapshot |
| DEGRADATION INTERACTIVE_READ p95 | peak/nominal | PASS | p95 201 ms / max(161, 50) ms = 1.25 vs 2.0 |
| DEGRADATION TRANSACTION_WRITE p95 | peak/nominal | PASS | p95 176 ms / max(153, 50) ms = 1.15 vs 2.0 |
| DEGRADATION HEAVY_COMPUTE p95 | peak/nominal | PASS | p95 176 ms / max(132, 50) ms = 1.33 vs 2.0 |
| AI_LATENCY AI_DRAFT p90 | nominal | PASS | overhead p90 140 ms vs 3000 ms |
| AI_LATENCY AI_DRAFT p95 | nominal | PASS | overhead p95 250 ms vs 3000 ms |
| AI_LATENCY AI_COPILOT p90 | nominal | PASS | overhead p90 194 ms vs 5000 ms |
| AI_LATENCY AI_COPILOT p95 | nominal | PASS | overhead p95 216 ms vs 5000 ms |
| AI_MODEL_DRAFTED | nominal | PASS | every answer model-drafted; every endpoint sampled |
| AI_NO_5XX | nominal | PASS | 0 5xx |
| AI_NO_UNEXPECTED_STATUS | nominal | PASS | none |
| AI_LATENCY AI_DRAFT p90 | peak | PASS | overhead p90 209 ms vs 3000 ms |
| AI_LATENCY AI_DRAFT p95 | peak | PASS | overhead p95 224 ms vs 3000 ms |
| AI_LATENCY AI_COPILOT p90 | peak | PASS | overhead p90 375 ms vs 5000 ms |
| AI_LATENCY AI_COPILOT p95 | peak | PASS | overhead p95 398 ms vs 5000 ms |
| AI_MODEL_DRAFTED | peak | PASS | every answer model-drafted; every endpoint sampled |
| AI_NO_5XX | peak | PASS | 0 5xx |
| AI_NO_UNEXPECTED_STATUS | peak | PASS | none |
| AI_LEDGER commentary | after | PASS | 46 answered model calls in the window vs 39 samples |
| AI_LEDGER copilot | after | PASS | 42 answered model calls in the window vs 37 samples |
| AI_LEDGER rag-narrative | after | PASS | 40 answered model calls in the window vs 36 samples |
| AI_LEDGER translation | after | PASS | 42 answered model calls in the window vs 37 samples |
| AI_RESPONDER_HONEST | after | PASS | the responder served every sample at its modelled time |
| AI_FIGURES_UNCHANGED | after | PASS | the AI deals' figures of record are byte-identical |

Per endpoint (reported, not gated):

| Level | Endpoint | Samples | p50 ms | p90 ms | p95 ms |
|---|---|---|---|---|---|
| nominal | case-view | 481 | 121.1 | 173.9 | 182.4 |
| nominal | risk-summary | 479 | 15.8 | 29.9 | 37.9 |
| nominal | application | 477 | 9.9 | 20.8 | 28.1 |
| nominal | create-application | 480 | 87.3 | 152.3 | 171.6 |
| nominal | add-facility | 479 | 29.6 | 57.0 | 66.9 |
| nominal | rate | 480 | 87.3 | 130.6 | 143.6 |
| nominal | capital | 480 | 43.6 | 80.2 | 92.3 |
| nominal | pricing | 480 | 71.1 | 117.6 | 133.1 |
| peak | case-view | 1037 | 153.2 | 218.1 | 236.9 |
| peak | risk-summary | 1037 | 26.4 | 49.8 | 56.5 |
| peak | application | 1034 | 16.6 | 33.7 | 40.8 |
| peak | create-application | 1034 | 119.7 | 176.2 | 197.2 |
| peak | add-facility | 1035 | 43.4 | 72.5 | 83.2 |
| peak | rate | 1036 | 120.1 | 172.5 | 190.0 |
| peak | capital | 1037 | 71.8 | 111.4 | 128.9 |
| peak | pricing | 1036 | 112.6 | 160.4 | 177.1 |

- Connection errors or timeouts (status 0) at nominal: 0
- Connection errors or timeouts (status 0) at peak: 0

Peak over nominal (reported, not gated):

- INTERACTIVE_READ p90: 1.26×
- INTERACTIVE_READ p95: 1.25×
- TRANSACTION_WRITE p90: 1.21×
- TRANSACTION_WRITE p95: 1.15×
- HEAVY_COMPUTE p90: 1.36×
- HEAVY_COMPUTE p95: 1.33×

## AI lane

- Responder: a synthetic profile: ttft 300 ms, 40 tokens/s per sequence, completion tokens {'default': 120, 'commentary': 200, 'translation': 40}, 8 slots, label `perf-responder` — not a model, not a measurement of any hardware.
- Tokens: estimates from the responder (prompt characters / 4, completion words).
- Figures of record: the AI deals' figures of record are byte-identical; the AI deals are rated but never routed, booked or provisioned, so routing, exposure and ECL do not exist for them.

| Level | Class | Samples | Fallbacks | p50 ms | p90 ms | p95 ms | Overhead p50 ms | Overhead p90 ms | Overhead p95 ms | Overhead bound ms |
|---|---|---|---|---|---|---|---|---|---|---|
| nominal (2 AI VUs) | AI_DRAFT | 26 | 0 | 3369.4 | 5439.5 | 5549.7 | 80.1 | 139.5 | 249.7 | 3000 |
| nominal (2 AI VUs) | AI_COPILOT | 10 | 0 | 3455.3 | 3493.6 | 3516.0 | 155.3 | 193.6 | 216.0 | 5000 |
| peak (6 AI VUs) | AI_DRAFT | 86 | 0 | 3391.4 | 5509.0 | 5524.2 | 93.5 | 209.0 | 224.2 | 3000 |
| peak (6 AI VUs) | AI_COPILOT | 27 | 0 | 3554.6 | 3675.5 | 3698.3 | 254.6 | 375.5 | 398.3 | 5000 |

Per AI endpoint (reported, not gated):

| Level | Endpoint | Capability | Samples | Fallbacks | p50 ms | p90 ms | p95 ms | Modelled ms | Overhead p50 ms | Overhead p90 ms | Overhead p95 ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| nominal | rag | rag-narrative | 8 | 0 | 3365.4 | 3393.6 | 3393.6 | 3300.0 | 65.4 | 93.6 | 93.6 |
| nominal | commentary | commentary | 10 | 0 | 5419.0 | 5549.7 | 5556.6 | 5300.0 | 119.0 | 249.7 | 256.6 |
| nominal | translate | translation | 8 | 0 | 1347.1 | 1410.9 | 1410.9 | 1300.0 | 47.1 | 110.9 | 110.9 |
| nominal | copilot | copilot | 10 | 0 | 3455.3 | 3493.6 | 3516.0 | 3300.0 | 155.3 | 193.6 | 216.0 |
| peak | rag | rag-narrative | 28 | 0 | 3391.4 | 3435.2 | 3440.7 | 3300.0 | 91.4 | 135.2 | 140.7 |
| peak | commentary | commentary | 29 | 0 | 5495.2 | 5537.5 | 5549.9 | 5300.0 | 195.2 | 237.5 | 249.9 |
| peak | translate | translation | 29 | 0 | 1361.9 | 1401.7 | 1405.0 | 1300.0 | 61.9 | 101.7 | 105.0 |
| peak | copilot | copilot | 27 | 0 | 3554.6 | 3675.5 | 3698.3 | 3300.0 | 254.6 | 375.5 | 398.3 |

The ledger per capability (the call as the boundary saw it; reported):

| Capability | Rows | Answered model calls | Outcomes | latency p50 / p90 / p95 ms | prompt tokens p50 / p95 | completion tokens p50 / p95 |
|---|---|---|---|---|---|---|
| rag-narrative | 40 | 40 | ANSWERED 40 | 3321 / 3336 / 3343 | 638 / 638 | 132 / 132 |
| commentary | 46 | 46 | ANSWERED 46 | 5326 / 5344 / 5348 | 681 / 681 | 212 / 212 |
| translation | 42 | 42 | ANSWERED 42 | 1323 / 1340 / 1348 | 455 / 455 | 52 / 52 |
| copilot | 42 | 42 | ANSWERED 42 | 3331 / 3361 / 3371 | 497 / 497 | 132 / 132 |

The responder's held time (queue + service; reported):

| Capability | Calls | held p50 / p90 / p95 ms |
|---|---|---|
| commentary | 46 | 5302.4 / 5309.5 / 5316.1 |
| copilot | 42 | 3304.2 / 3309.7 / 3312.2 |
| rag-narrative | 40 | 3303.6 / 3307.2 / 3311.1 |
| translation | 42 | 1302.9 / 1309.3 / 1311.3 |

AI peak over nominal on latency (reported, not gated):

- AI_DRAFT p95: 1.0×
- AI_COPILOT p95: 1.05×
