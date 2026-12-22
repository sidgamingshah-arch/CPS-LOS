# Week 2 · lane c — Theme M reporting and exports + H.8 AUTO_DECISIONS reporting

Branch `claude/bdb-w2-c-reporting`, cut from `e38f9ee`. Migration block 170–179 (one used: portfolio `V1.170`).

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| Governed report datasets (8) | portfolio `reports/ThemeMDatasets.java` | `PIPELINE`, `TASKS_SLA`, `USERS_SLA`, `COLLATERAL_VALIDITY`, `MER`, `DECISIONS`, `COMPLIANCE_RULE_EVENTS`, `AUTO_DECISIONS` (H.8). Each has a declared field list and quotes its owner's API (named in `sources`), never another service's tables. An owner outage is a 502 naming the owner, never zero rows. |
| Owner source reads | decision / workflow / origination `api/ReportSourceController.java` | Read-only `/api/report-sources/{decisions,mer,auto-decisions,tasks,collaterals}`, gated by helix-common `ReportSourceGate` (`report-dataset-bankwide`). `auto-decisions` states overrides and appeals as `NOT_STATED` with a reason. |
| Reader scope | portfolio `ReportScopeResolver`, `ScopeRule`, `ReadContext` | `report-dataset-bankwide` reads every row. `report-dataset-own-book` (RM) reads only counterparties whose `rmId` is the reader, read live from counterparty-service, plus those counterparties' applications. Neither role is 403; a missing X-Actor is 400. |
| One-currency rule in the engine | portfolio `ReportEngine` (`MoneyAcc`), `FieldSpec.money(name, currencyField)` | A money SUM / AVG / MIN / MAX over two currencies, an unstated currency, or no stated amount is null ("Not stated"). The result says `MIXED` / `NOT_STATED` / `PER_ROW` / the code in `currencies`, plus a warning. Applies to the new datasets; the legacy ones carry no currency field and are unchanged. |
| Rows read for BI | portfolio `GET /api/reports/datasets/{key}/rows` | JSON rows with scope, sources, fields, warnings and `provenance: DETERMINISTIC`; capped (`helix.reports.max-rows`); audited `REPORT_DATASET_READ`. |
| Power BI read-only principal | config `ReportingSeeder`; helix-common `web/ReadOnlyPrincipalGuard` | `powerbi.reader` and `system.report-reader`: ACTOR_ROLE `REPORT_READER_SERVICE`, declared `principalKind: SERVICE`, no login. Every service refuses their writes with 403 `READ_ONLY_PRINCIPAL`. Documented in `docs/INTEGRATIONS.md`. |
| Scheduled sends | config `ReportScheduleValidator` (+ `MasterController.gate`); portfolio `ReportScheduleSweep`, `ReportScheduleRun`, `ReportScheduleController` | `REPORT_SCHEDULE` master (maker-checker): an ACTIVE `REPORT_DEFINITION`, cadence DAILY / WEEKLY / MONTHLY, 1–20 recipient roles. The sweep runs through `ScheduledSweepRunner` (cron `0 41 * * * *`; run-now is a person's act) and makes one run row plus ONE lifecycle notice per period, locked by KeyedLock `report-schedule` plus a unique index. The notice carries no rows or figures. Seeded: email template + route `REPORT_SCHEDULED_SEND`; no schedule. |
| Audit read by type | helix-common `AuditController` `GET /api/audit/by-type` | One type's own latest events (≤ 1000) with its total, so the compliance dataset can say when it saw only part of them. Additive. |
| Portfolio dashboard API | portfolio `PortfolioDashboardService`, `GET /api/portfolio/dashboard` | DPD buckets from the governed PROVISIONING pack's IRAC / SMA classes; related-party exposure (READ / NOT_STATED); EAD-weighted average yield as priced; top-N ECL; top defaulters plus the whole stage-3 count. All money is stated through `BookMoney` (one currency with its basis). Bank-wide only. |
| Excel + Print / PDF on every DataTable | frontend `table-export.ts`, `ui.tsx` DataTable | A hand-written `.xlsx` (stored ZIP; inline strings, never a formula or macro; a notes sheet) and a print page (every value escaped, nonce CSP as the first head element). Both use exactly the CSV's values: visible columns, `term()` headers, PII masked as on screen, the on-screen filter and sort. New optional props `exportTitle` / `exportNotes`. |
| Asset Quality Dashboard screen (`portfoliodashboard`) | frontend `pages/PortfolioDashboard.tsx` (+ screens / loaders / workbench `wb-portfolio` / case-stages / role-scope) | PageHeader, BookBasisLine, `BookAmount` ("Not stated"), Top-N select, page-level Export Excel (one sheet per section plus notes) and Print / PDF, every export label through `term()`. Named apart from the Overview's existing Portfolio Dashboard (`dashboard`), which shares the `wb-portfolio` workbench. Opens only for the roles holding `report-dataset-bankwide` (a role-scope FALLBACK item; see §6 decision 5). |
| Ad-hoc Reports notes | frontend `pages/ReportBuilder.tsx` | Shows scope, each money measure's currency basis and the warnings; a null measure or total reads "Not stated"; these notes go into the exports. |
| Print helper fix | frontend `api.ts` `printing.openHtmlWindow` | Pre-existing defect: opening with `noopener` made `window.open` return null, which was read as "pop-ups blocked", so every print toasted "Enable pop-ups" and revoked the URL at once. The blob still opens with `noopener,noreferrer` (a tab opened WITH an opener starts with a copy of the opener's sessionStorage, which holds the bearer — SEC-05), the null return is no longer read as a refusal, and the URL is revoked after 60 s. Only an open that throws is reported. |
| Tests | `scripts/e2e_reporting_exports.py` (registered in `run_regression.py`), `frontend/e2e/reporting_exports.mjs`, `frontend/scripts/table-export-selftest.mjs` (`npm run export:selftest`) | See §4. |

## 2. Commits

| Commit | Subject |
|---|---|
| `54fa2f9` | Theme M backend: scoped report datasets, Power BI read-only principal, scheduled sends, portfolio dashboard |
| `edf9e1c` | Theme M: e2e_reporting_exports suite, dataset row ids, PORTFOLIO role on report scopes |
| `2dbb48c` | Theme M frontend: Excel / print exports on DataTable, Portfolio Dashboard screen (since renamed Asset Quality Dashboard), report notes |
| `8ce8282` | Theme M docs: Power BI read-only principal, report schedule locks, HTTP client inventory |
| `292df53` | Theme M review fixes (audit window per type, all-null money sum, dashboard transactions, scoped run counts, stage-3 total) |
| `329cc59` + this commit | handoff |

## 3. Migrations (both lines)

| Service | SQLite | PostgreSQL twin | Content |
|---|---|---|---|
| portfolio-service | `db/migration/V1.170__m_report_schedule_runs.sql` | `db/migration-postgres/V1.170__m_report_schedule_runs.sql` | New table `report_schedule_runs`, unique `uq_report_schedule_period (schedule_key, period)`, index `idx_report_schedule_runs_key`. No existing table touched. |

`check_migration_parity.py`: OK. Versions 1.171–1.179 are unused.

## 4. Verification

All checks ran on `292df53`, which includes every review fix. The handoff commits change only this file.

| Step | Command | Result |
|---|---|---|
| Build | `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | EXIT 0 (helix-common changed, so `clean` was used) |
| Stack | fresh `HELIX_DATA_DIR`, `bash scripts/run-all.sh` | all services, the three modules and the gateway UP |
| Full regression | `python3 scripts/run_regression.py` | **195 suites, 14,841 assertions passed, 0 failed**, Overall PASS, 42.9 min (`regression-reports/20261222T031254.md`) |
| New API suite | `e2e_reporting_exports` (inside the regression) | 76 passed, 0 failed |
| Frontend type-check / build | `npm ci` (run earlier in this session; `node_modules` unchanged since), `npx tsc --noEmit -p .`, `npx vite build` | clean; built (the usual chunk-size warning only) |
| UI contract lint | `node scripts/ui-contract-lint.mjs --strict` | 0 violations in 190 files |
| Selftests | `npm run {case,work,nomenclature,workbench,lint,screens,session,export}:selftest` | 268 / 110 / 14 / 130 / 194 / 18 / 36 / 27 passed, 0 failed (`export` is new; the case and workbench counts were updated for the new screen) |
| Browser smoke | `node e2e/browser_smoke.mjs` (Vite dev on :5173) | 84 passed, 0 failed; 0 page errors, 0 console errors |
| UI contract sweep | `node e2e/ui_contract_sweep.mjs` | 2,790 assertions, 0 failed (includes M1 sidebar-baseline with the new `portfoliodashboard` delta) |
| New browser suite | `node e2e/reporting_exports.mjs` (stack-free) and `--stack` (live) | 14 / 14 and 9 / 9 passed |
| Static guards | `check_migration_parity.py`, `check_http_client_timeouts.py`, `gen_http_client_inventory.py --check`, `check_pinned_supply_chain.py`, `airgap_check.py` | all OK (airgap 18 checks, 0 failed) |

**Not run, and why.**
- `build_sbom.py --online`: no prompt and no dependency changed (the xlsx writer is hand-written, with no new package).
- `e2e_postgres_profile.py`: it is part of the regression list and passed there. No separate PostgreSQL drill was run beyond it.
- `ui_chains.mjs`: not in the brief's list and not run.

**Flake observed.** A first full run was lost to a container restart after 166 suites. In that run `e2e_coedit` was 15 passed / 1 failed, on the pre-review-fix build. In the complete re-run it passed 16 / 16 on a fresh stack. It touches nothing this lane changed. It was not re-run on `e38f9ee`, because the complete run had no failure to compare.

## 5. Independent review

A Workflow ran two lenses over `e38f9ee..HEAD`: backend (Java, migrations, the API suite) and frontend. Each was followed by an adversarial verifier that tried to refute every finding. All six findings were CONFIRMED and all six are fixed in `292df53`.

| # | Lens | Finding | Verdict | Fix |
|---|---|---|---|---|
| 1 | backend | `COMPLIANCE_RULE_EVENTS` read `/api/audit?eventType=`, which filters only within the latest 1000 events of every type, so older compliance events were dropped with no warning. | CONFIRMED | New `GET /api/audit/by-type` returns that type's own latest events plus its total; the dataset warns when it holds more than it read. |
| 2 | backend | A money measure whose rows all had a null amount summed to 0.0 under a currency label. | CONFIRMED | `MoneyAcc` returns null when no row stated an amount. |
| 3 | backend | `eclPreview` was inserted under the existing `@Transactional(readOnly)` of `latestEcl`. That moved the annotation onto `eclPreview` (an HTTP call per exposure inside a transaction on the single SQLite connection) and left `latestEcl` without one. | CONFIRMED | Annotation restored to `latestEcl`; the dashboard fetches each PROVISIONING pack once per jurisdiction, outside any transaction. |
| 4 | backend | `schedule-runs` exposed the bank-wide run's `rowCount` to an own-book RM. | CONFIRMED | `rowCount` is returned only to a bank-wide reader; no role directory gives 403. |
| 5 | frontend | The "Defaulters (ECL stage 3)" tile showed the top-N list's length. | CONFIRMED | The API returns `defaulters` (the whole stage-3 count) and the tile shows it. |
| 6 | frontend | While a Top-N change reloaded, the exports could label the old rows with the new N. | CONFIRMED | Exports are disabled while loading and the body is marked `aria-busy`. |

## 6. Decisions taken (most conservative option; each also listed in §7)

1. **Owner source endpoints.** Where an owner had no book-wide read, a read-only `/api/report-sources/**` endpoint was added to that owner (decision, workflow, origination) rather than reading its tables. It is gated by `report-dataset-bankwide`.
2. **Currency guard scope.** The guard covers only the new datasets. The legacy `EXPOSURE_BOOK` / sibling datasets still sum across currencies, as before this lane.
3. **Notice content.** Scheduled-send notices carry no rows and no counts. A recipient opens the report under their own scope.
4. **No schedule seeded.** Only the template and route are seeded; a bank authors its own `REPORT_SCHEDULE`.
5. **Dashboard scope.** The dashboard is bank-wide only (`report-dataset-bankwide`); an RM gets a 403, not an own-book dashboard. In the navigation the screen is an ITEM of exactly the role-scope FALLBACK roles holding that action (RM_HEAD, CREDIT_OPS, CREDIT_OFFICER, CREDIT_COMMITTEE, COMPLIANCE, PORTFOLIO), and its scope group is one no role-scoped entry holds, so CAD / loan / treasury ops, the LIE and collections no longer meet a tab that can only answer 403 (`npm run workbench:selftest` reads the roles from `ProtectedAction.java`). A see-all identity still sees it, by role-scope's default-permissive rule: the demo user and the CRO hold the action, the policy officer (POLICY_APPROVER only, an unmapped role) does not.
6. **Compliance events in code.** The compliance event list is declared in code as the dataset's definition (no new master).
7. **DPD buckets.** Buckets use the governed PROVISIONING pack's IRAC / SMA classes rather than fixed day bands.
8. **Defaulters.** A defaulter means ECL `STAGE_3`.
9. **Yield.** Average yield is the EAD-weighted `projectedRecommendedRate` at origination, as priced, in unit `AS_PRICED`, with no annualisation or percent conversion.
10. **Overrides and appeals.** For `AUTO_DECISIONS` these are `NOT_STATED`: no source records them yet.
11. **Service principals.** The Power BI and report-reader principals have no login (no UserSeeder entry).
12. **`PORTFOLIO` role.** `PORTFOLIO` was added to `report-dataset-bankwide` and `report-dataset-export`, because the seeded `portfolio.manager` holds `PORTFOLIO`, not `PORTFOLIO_OPS`.
13. **Minimal tables.** `minimal` DataTables (≤ 12-row breakdowns, contract §8.1, no toolbar) get no export buttons. Their screen's page-level export covers them where one exists (the dashboard).
14. **Collateral currency.** Collateral rows with no currency of their own are left as currency NOT_STATED. They are not given the deal's currency.

## 7. Open questions

1. **Power BI under ENFORCED auth.** Under ENFORCED auth Power BI needs a bearer for `powerbi.reader`. Is that issued by lane e's client-credentials grant, or by another route? Until then the principal works only under PERMISSIVE.
2. **Legacy datasets and currencies.** Should the currency guard be extended to `EXPOSURE_BOOK` and its siblings? That would change their existing SUM output for mixed-currency books.
3. **Own-book dashboard for RMs.** Should RMs get an own-book dashboard, or stay at 403?
4. **Yield as a percentage.** Should yield be shown as a percentage? The pricing service's rate unit is not declared at the source.
5. **Override and appeal register.** Where will the auto-decision overrides and appeals register live? Once it exists, `AUTO_DECISIONS` should read it instead of `NOT_STATED`.
6. **Who keeps the Asset Quality Dashboard tab.** The tab follows `report-dataset-bankwide` as shipped (§6 decision 5), so besides portfolio and compliance the credit officer, credit committee, credit ops and RM head identities gain it. Keep it for all of them, or limit it to portfolio and compliance (which would also mean narrowing the action on the server, so the tab and the read stay in step)?
7. **Role-scope entries for the unmapped governance roles.** POLICY_APPROVER, MODEL_RISK and CREDIT_ADMIN have no role-scope FALLBACK entry, so an identity holding only those roles is "all roles unmapped" and sees every screen. POLICY_APPROVER and MODEL_RISK do not hold `report-dataset-bankwide`, so the policy officer and the model-risk officer still meet an Asset Quality Dashboard tab that answers 403 (CREDIT_ADMIN holds the action and is unaffected). Should those roles get FALLBACK entries? That would close the 403 tab but narrow their whole navigation, so it was not done in this lane.

## 8. Proposed CLAUDE.md text (not applied — CLAUDE.md is not edited by a lane)

> - **Report datasets read owners, within the reader's scope, in one currency** (Theme M, portfolio `reports/`). A
>   governed dataset is a `DatasetSpec.scoped(key, label, sources, ScopeRule, fields, reader)` whose reader quotes an
>   owner's API through `ReportSourceClient` (as `system.report-reader`; an outage is 502, never zero rows) — never
>   another service's tables. `report-dataset-bankwide` reads every row, `report-dataset-own-book` (RM) the
>   counterparties whose `rmId` is the reader (read live) and their deals; neither is 403. A money field is
>   `FieldSpec.money(name, currencyField)`: a money aggregate over two currencies, an unstated one, or no stated amount is
>   null with `currencies` MIXED / NOT_STATED and a warning. `GET /portfolio/api/reports/datasets/{key}/rows` is the BI
>   read; `powerbi.reader` / `system.report-reader` (declared SERVICE, `REPORT_READER_SERVICE`) are refused every write by
>   helix-common `ReadOnlyPrincipalGuard` (403 `READ_ONLY_PRINCIPAL`). A `REPORT_SCHEDULE` (maker-checker) is sent once
>   per period by `report-schedule-sweep` as ONE notice with no rows or figures. `e2e_reporting_exports`.
> - **Every DataTable exports Excel and Print / PDF from the CSV's values** (`frontend/src/table-export.ts`): the
>   visible exportable columns, `term()` headers, PII masked as shown, the on-screen sort and filter. The `.xlsx` is a
>   hand-written stored ZIP of inline strings (never a formula or macro); the print page escapes every value and its
>   first head element is the nonce CSP. Pass `exportNotes` for a basis or scope line. Never add a spreadsheet library.
