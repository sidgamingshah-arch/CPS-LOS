# U2 lane a — integration check on product/base

**Result: green. Nothing failed, so nothing was fixed. Nothing is left unresolved.**

## Commit tested

- `cd91fc72efaa4bcd035f8f640c4aa35a813d97f5` on `product/base` ("Week U2 lane a: org placement in routing and org
  rollups"). It merges U2 lane a into the previous tip `669c599a`.
- Branch `claude/ubi-u2-a-int-check`, cut from that commit.
- Regression run 2 reports SHA `0705da3b`. That is `cd91fc72` plus one commit that adds only run 1's report files
  under `regression-reports/`. No code or script differs.
- The build was `mvn -DskipTests -Dmaven.compiler.release=21 clean package` on JDK 21. The release flag was passed on
  the command line only; no pom was changed. Then `npm ci && npm run build` in `frontend/`. Both exited 0.

## Full regression (`scripts/run_regression.py`, alone on a fresh `HELIX_DATA_DIR`)

| Run | Report | Suites | Passed | Failed | Duration |
|---|---|---:|---:|---:|---:|
| 1 | `regression-reports/20261224T132146.md/.json` | 258 | 20,793 | 0 | 4,591.6 s |
| 2 | `regression-reports/20261224T183248.md/.json` | 258 | 20,793 | 0 | 4,866.2 s |

- Before each run, I waited until the config seeders had settled: `GET /config/api/masters/ACTOR_ROLE` was non-empty
  and stable, at 43 records.
- **Why there are two runs.** The container restarted after run 1, which lost that stack and its book. The browser
  suites need the book the regression builds, so I ran the full regression again on a fresh stack. The browser suites
  then ran against that same stack.
- **Compared with the previous tip.** `669c599a` had 256 suites and 20,639 assertions passed. This merge adds 2
  suites and 154 assertions, from lane a's `e2e_org_routing` (109) and `e2e_org_rollups` (52), with 0 failed.
- **Lane a's own suites, and the suite sensitive to concurrent runs:**

| Suite | Run 1 (passed / failed, duration) | Run 2 (passed / failed, duration) |
|---|---|---|
| `e2e_org_routing` | 109 / 0, 14.9 s | 109 / 0, 19.7 s |
| `e2e_org_rollups` | 52 / 0, 10.8 s | 52 / 0, 14.6 s |
| `e2e_org_hierarchy` | 149 / 0, 77.1 s | 149 / 0, 86.9 s |
| `e2e_channel_intake_safeguards` | 83 / 0, 10.9 s | 83 / 0, 10.6 s |

`e2e_channel_intake_safeguards` passed in both runs, so it did not need to be re-run alone.

## Browser suites (Vite on :5173, against the run-2 stack and book)

`contract_fixtures.mjs` ran first, then every other `frontend/e2e/*.mjs` in turn.

| Suite | Result |
|---|---|
| `browser_smoke` | 86 passed, 0 failed, 0 page-unit warnings |
| `ui_contract_sweep` | 90 routes, 2,945 assertions, 0 failed |
| `ui_chains` | 133 chains, 0 failed, first run (no re-run needed) |
| `case_nav` | 887 passed, 0 failed, 4 skipped; core shapes 12 / 14; case view live |
| `case_header` | 194 / 0 |
| `access_report_ui` | 16 / 0 |
| `arabic_docs_ui` | 35 / 0 |
| `arabic_rtl_ui` | 27 / 0 |
| `auto_decision_monitoring` | 23 / 0 |
| `auto_decision_quote` | 13 / 0 |
| `auto_decision_ui` | 21 / 0 |
| `branding_ui` | 18 / 0 |
| `channel_intake_ui` | 58 / 0 |
| `committee_meeting_ui` | 24 / 0 |
| `individuals_lifecycle_ui` | 27 / 0 |
| `individuals_ui` | 26 / 0 |
| `nomenclature_ui` | 11 / 0 |
| `org_branch_ui` | 39 / 0 |
| `origination_truth` | 24 / 0 |
| `ownership_ui` | 12 / 0 |
| `projection_validation_ui` | 17 / 0 |
| `reason_code_ui` | 33 / 0 |
| `reporting_exports` | 15 / 0 |
| `servicing_ui` | 57 / 0 |
| `simulated_cells` | 26 / 0 |
| `truth_screens` | 38 / 0 |
| `ui_truth_followups` | 54 passed, 0 failed, 2 skipped |
| `stackfree_chunks` | 6 / 0 |
| `stackfree_dialogs` | 55 / 0 |
| `stackfree_individuals` | 31 / 0 |
| `stackfree_islamic_depth` | 66 / 0 |
| `stackfree_islamic_finance` | 50 / 0 |
| `stackfree_query` | 28 / 0 |
| `stackfree_step_up` | 43 / 0 |
| `rtl_ltr_parity` | exit 2, NOT RUN, by design: its fixture deal is not on this stack. It is a proof against the database it was captured on. |

`case_oracle.mjs`, `case_view_fixture.mjs`, `e2e_common.mjs` and `stackfree_common.mjs` are helper modules that
`case_nav` and the other suites import. They are not suites.

**An earlier attempt on an empty book.** Before run 2, I ran the browser suites once on a freshly seeded stack with
no deals. On that stack:
- `ui_contract_sweep`, `ui_chains`, `case_header`, `case_nav` and `auto_decision_quote` failed, each because no
  sanctioned sample deal or deal shape existed.
- That empty-book result is not this merge's. Every one of those suites passed on the run-2 book above.

## PostgreSQL profile (`scripts/e2e_postgres_profile.py`)

| Where | Result |
|---|---|
| Standalone, with the stack stopped | 142 passed, 0 failed, 177 s |
| Inside regression run 1 | 142 / 0 |
| Inside regression run 2 | 142 / 0 |

## Base posture (`scripts/e2e_base_posture.py`)

The regression includes this suite, so it ran on each fresh stack and was not run a third time:

| Run | Result |
|---|---|
| 1 | 31 passed, 0 failed |
| 2 | 31 passed, 0 failed |

## Failures, diagnosis and fixes

None:
- No suite failed in either regression run.
- No browser suite failed on the populated book.
- I made no fix commits, so no comparison against `669c599a` was needed.
- `python3 scripts/check_client_content.py` passes (base mode, 0 hits).
