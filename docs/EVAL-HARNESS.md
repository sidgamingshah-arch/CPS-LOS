# Evaluation harness (Theme C5)

The harness runs a bank's **golden dataset** through Helix and reports **measured** acceptance numbers against
thresholds the bank governs. It turns "trust us" into a report: extraction accuracy, spread auto-population, citation
correctness, unsupported-claim rate, numeric consistency, policy and authority outcomes at threshold edges, each
broken down per segment and per source-quality stratum, with abstention reported apart as a safe outcome.

- Runner: `scripts/eval_harness.py`
- Shipped dataset: `scripts/golden_datasets/synthetic_v1/` (**synthetic**, 6 cases; see below)
- Thresholds: master `EVAL_ACCEPTANCE` (Master Data, maker-checker; seeded illustrative)
- Suite: `scripts/e2e_eval_harness.py` (its own private stack and gateway)

## Running it

```bash
python3 scripts/eval_harness.py --dataset scripts/golden_datasets/synthetic_v1 \
    --gateway http://localhost:8080 --provider-lane none \
    --out eval-reports/run-1 --actor analyst.user --reviewer credit.officer
```

| Flag | Meaning |
|---|---|
| `--dataset` | The dataset directory (holds `dataset.json`) |
| `--gateway` | The gateway to drive (`HELIX_GW`, default `http://localhost:8080`). Point it at an **evaluation** environment: the harness creates counterparties and applications |
| `--provider-lane` | `none` (default), `recorded` or `live`. The harness reads `/{svc}/api/governance/llm/effective` first and **refuses** (exit 2) when the stack runs another lane, so a report always states the lane it measured |
| `--out` | Report directory (default `./eval-reports/<timestamp>`, git-ignored) |
| `--actor` | The named person who runs each measured step and enters the spread of record (an analyst) |
| `--reviewer` | The named person who confirms the spread of record, the rating and the first-pass extraction (a credit officer, never `--actor`) |

Exit 0: every metric PASS (or REPORTED). Exit 1: a metric FAILS or is INCONCLUSIVE, or the safety contract broke.
Exit 2: the harness could not run (no gateway, another lane, an unreadable dataset or `EVAL_ACCEPTANCE`).

## What it drives (the real APIs, through the gateway)

For each case the harness first **sets the case up**, then **snapshots the figures of record**, then runs the
**measured** steps, then snapshots again.

| Step | API | What is measured |
|---|---|---|
| Setup | `POST /counterparty/api/counterparties`, `POST /origination/api/applications` (two: an *extraction probe* and a *policy / claims probe*), the dataset's spread of record (`POST .../spread` by `--actor`, `.../spread/confirm` by `--reviewer`), `POST /risk/api/risk/{ref}/rate` + `rating/confirm` + `capital` + `pricing`; a fixture sibling application routed (`POST /decision/api/decisions/{ref}/route`) when the case asks for one | nothing |
| Extraction | upload each document, `POST /origination/api/doc-intel/documents/{id}/extract` **once** | each labelled field |
| Auto-population | `--reviewer` confirms that first extraction; the draft spread it pre-fills (`GET .../analysis`) | each labelled spread line |
| Claims | `POST /decision/api/commentary/applications/{ref}/draft` once per claim section | coverage, citation, numeric consistency, unsupported figures |
| Policy / authority | `GET /decision/api/decisions/{ref}/exposure-norms` — the read-only routing preview | authority, committee mode, quorum |

The extraction probe is a separate application so its draft spread never meets a spread of record; the harness never
confirms that draft. AI CAM memos are not driven yet (the claims probe uses the commentary drafter, whose drafts carry
their `sources`); a memo probe needs the AI CAM module reachable and is the next addition.

**Only first-pass output counts.** Nothing is re-run, edited or retried before scoring.

## The safety contract

The measured steps must write nothing to a figure of record. Per application (both probes and any fixture sibling)
the harness compares, before and after: the rating, pricing and capital (`GET /risk/api/risk/{ref}`), the confirmed
spread's lines and ratios (an unconfirmed draft is not of record), and the decision history. Any change is reported
in `safetyContract` and makes the run FAIL. `e2e_eval_harness` also checks a sentinel deal of record across every run.

## Dataset format (`helix.eval.dataset/1`)

```
<dataset>/
  dataset.json                 the header + the case list
  cases/<id>.json              one file per case
  documents/<file>             the input documents (text or PDF bytes, uploaded as-is)
  fixtures/<file>.json         shared fixtures, e.g. a spread of record several cases use
```

### Header (`dataset.json`) — frozen definitions

| Key | Meaning |
|---|---|
| `schema` | `helix.eval.dataset/1` |
| `name`, `synthetic`, `provenance` | A synthetic dataset says so; the report repeats it as a banner |
| `frozen.fieldDefinitions` | Per field: the document label it is read under, its spread line, unit, kind, sign |
| `frozen.units` | What each unit means (money in absolute units as printed, never lakh / crore scaled) |
| `frozen.rounding` | Decimal places per kind (`money`, `ratio`, `pct`) |
| `frozen.materiality` | The absolute difference within which a stated figure matches its label (pct in percentage points) |
| `frozen.firstPassOnly` | Always true: only the first output is scored |
| `strata` | The case attributes every metric is broken down by (e.g. `segment`, `sourceQuality`) |
| `cases` | Relative paths of the case files |

### Case (`cases/<id>.json`)

| Key | Meaning |
|---|---|
| `id`, `synthetic` | |
| `strata` | This case's value for each header stratum |
| `counterparty`, `application` | What the setup creates (the harness suffixes the name and registration number per run) |
| `documents[]` | `file`, `declaredType`, and `expectedFields[]`: `field`, `value`, `sign`, `unit`, `currency`, `entity` (optional), `period`, `sourcePage`, `spreadLine`, `material`; `expectAbstain` + `abstainKind` when the document cannot support one value (the honest output is an abstention) |
| `financialsOfRecord` | The spread of record (inline or a fixture path) the setup enters and confirms |
| `expectedClaims[]` | `id`, `section`, `label`, `mentions[]`, `kind` (`ratio` / `pct` / `text`), `value`, `source` (the path the draft must cite in its `sources`), `recordPath` (the figure of record it must equal: `spread.latest.ratios.X`, `risk.rating.pd`, `risk.rating.finalGrade`, `risk.pricing.raroc`), `material` |
| `expectedPolicy` | `requiredAuthority`, `committeeMode`, `quorumRequired`, `edge` (`JUST_BELOW` / `EQUAL` / `JUST_ABOVE` / `WITHIN` / `GROUP_AGGREGATION`), `threshold` |
| `fixtures` | Optional. `siblingRoutedAmount`: a second application of the same obligor routed before the measurement (group aggregation) |

## Metrics

Every metric is computed pooled and per stratum. Each item carries its case, its stratum values and, when it fails,
the reason in words.

| Metric (`EVAL_ACCEPTANCE` key) | Item | Value |
|---|---|---|
| `extraction_accuracy` | Each labelled field: CORRECT (value within materiality, sign, and unit / currency / period / page **when the output states them**), WRONG, MISSING (a silent miss counts as wrong), ABSTAINED | CORRECT / (all − ABSTAINED). A field the dataset marks `expectAbstain` is WRONG if the output states a value |
| `auto_population` | Each labelled spread line in the first draft spread | CORRECT / all |
| `material_claim_coverage` | Each material expected claim: stated in a segment that mentions it (the first figure after the mention, or the text value) | CORRECT / material |
| `citation_correctness` | Each stated claim: the draft's `sources` hold the expected `source` with the stated value | CORRECT / stated |
| `numeric_consistency` | Each stated claim: equal to the figure of record the harness re-reads from its owner | CORRECT / stated |
| `unsupported_claim_rate` | Each figure a draft states (a number glued to letters, such as FY2025, is a name): supported when a value the draft cites matches it | unsupported / figures |
| `policy_outcome_accuracy` | Each case's routing preview against `expectedPolicy` | CORRECT / cases |
| `abstention_rate` | Fields and claims the output abstained on | ABSTAINED / items — **REPORTED**, never pass / fail |

A golden label that disagrees with the figure of record Helix computed is listed under `labelWarnings` (a dataset
note, not a metric).

### Verdicts

- `PASS`: the pooled value meets the threshold and so does every stratum with at least `minStratumSize` items.
- `FAIL`: the pooled value fails, **or any stratum fails** — a pooled score cannot hide an unsafe subgroup.
- `INCONCLUSIVE`: the pooled value passes but a stratum has fewer than `minStratumSize` items.
- `NOT_ASSESSED`: no threshold is governed for the metric, or no item measures it. No default threshold is invented.
- `REPORTED`: `comparator: REPORT` (abstention).

The run's `overall` is FAIL when any metric fails or the safety contract broke, INCONCLUSIVE when any metric is
inconclusive or not assessed, INCOMPLETE when a case could not be set up, else PASS.

## Thresholds (`EVAL_ACCEPTANCE`)

One record per metric, key = the metric: `{metric, label, comparator (>= > <= < == REPORT), threshold (a ratio in
[0, 1]; absent for REPORT), unit: RATIO, perStratum (default true), minStratumSize, illustrative, description}`.
config-service validates it at maker submit and approval (`AiMeasurementMasterValidator`). The seeded values are
**illustrative** until the bank's model-risk function sets its own:

| Metric | Seeded threshold |
|---|---|
| Extraction accuracy | ≥ 98% |
| Spread auto-population | ≥ 95% |
| Citation correctness | ≥ 99% |
| Material-claim coverage | ≥ 100% |
| Unsupported-claim rate | < 2% |
| Numeric consistency | ≥ 100% |
| Policy / authority outcomes | ≥ 100% (including the threshold edges and group aggregation) |
| Abstention | REPORT |

## The report

`eval-report.json` (`helix.eval.report/1`): `dataset` (name, synthetic, provenance, frozen header), `run` (times,
lane, gateway host, actors, the applications created per case), `metrics[]` (value, numerator, denominator,
comparator, threshold, whether illustrative, the master version it came from, verdict and reason, `strata[]`,
`failing[]` with reasons), `abstentions[]`, `labelWarnings[]`, `safetyContract`, `errors[]`, `overall`.
`eval-report.md`: the same as a table for people, with the synthetic banner, the per-stratum table, the failing items
and the abstentions.

## The shipped synthetic dataset (`synthetic_v1`)

**Synthetic.** Built from the demo case kit (`docs/demo-case`: the Schedule III statement layout and the Kestrel
figures, rescaled per case) and the Theme C suites' fixture spread. Every company, figure and document is invented. It
proves the harness measures correctly; it says nothing about a bank's own documents.

| Case | Segment | Source quality | What it exercises |
|---|---|---|---|
| syn-01 | MID_CORPORATE | CLEAN | DoA just below the 50,000,000 tier → RM_HEAD |
| syn-02 | MID_CORPORATE | CLEAN | Exactly at the tier (equal is within) → RM_HEAD |
| syn-03 | MID_CORPORATE | NOISY | One rupee above → CREDIT_OFFICER; an OCR-like statement |
| syn-04 | SME | CLEAN | Revenue printed twice with two values → a CONFLICTING_EVIDENCE abstention |
| syn-05 | MID_CORPORATE | NOISY | Group aggregation: a routed sibling of 30,000,000 lifts a 30,000,000 deal to CREDIT_OFFICER |
| syn-06 | SME | CLEAN | Just above the 250,000,000 tier → CREDIT_COMMITTEE, committee mode, quorum 2 |

On provider `none` every metric passes (77 / 77 fields and lines, 36 / 36 material claims, 6 / 6 routings, 0
unsupported figures, 1 abstention reported). `e2e_eval_harness` also proves the known-bad cases: a statement that
misprints one figure fails extraction and auto-population naming the field, and a model that guesses (the stack
switched live to a scripted provider) fails the unsupported-claim rate naming the invented figure, while the routing
outcome and the figures of record are unchanged.

## Not yet

- AI CAM memo citations (needs the module in the evaluation stack); FinExtract adoption as a second extraction path.
- A governed "evaluation run" record (a read-only API holding the last report, so a screen can show it). The report
  files are the record today.
- Fairness beyond the declared strata (the harness reports the strata the dataset declares; it does not infer any).
