# U5 lane e — Dashboard Designer: handoff

Branch `claude/ubi-u5-e-dashboard-designer`, cut `80885914c1bf5ffd876694b0dc70fb57743a67e4`. No other lane merged, no
fix commit named by the integrator, no pull request opened.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1 Policy | helix-common `report/DashboardDefinitionPolicy.java` | The structural rules of a `DASHBOARD_DEFINITION` payload (closed top-level and widget keys; title; optional description; 1–12 widgets with unique ids; kinds KPI / TABLE / BAR, LINE refused; the engine's aggregation and operator vocabulary per field type; the grid: row, col, width 1–12, height, no overlap; limit and sort shape). One rule set run at submit, bulk and approval (config) and at every read, lint, preview and save (portfolio). |
| 1 Gate line | config `api/MasterController.java` `gate()` | One line after the REPORT_SCHEDULE line (anchor below). |
| 2 Reference check | portfolio `dashboard/DashboardReferences.java` | Each widget against the dataset catalogue: dataset, fields, measure / dimension roles, per-type operators (NOT_IN on a NUMBER refused), sort columns, and the one-currency binding (`DASHBOARD_WIDGET_CURRENCY_UNBOUND`). After review: a filter on a NUMBER field must compare numbers. |
| 3 Registry and viewer | portfolio `dashboard/DashboardRegistry.java`, `DashboardViewer.java`, `api/DashboardController.java` | Reads the ACTIVE record strictly (502 on an outage), HOLDS it whole (409) when it is ambiguous, carries a jurisdiction, was not made and approved by two different persons, or fails either check. Every widget is ONE request: X-Actor, person, REPORT_RUN, scope resolved first, unscoped dataset only bank-wide, the engine as the reader, the version pin. |
| 4 Personal dashboards | portfolio `dashboard/PersonalDashboard*.java`, `V1.620` both lines | The owner's alone (404 otherwise), keyed by `ownerKey`, `KeyedLock("personal-dashboard", ownerKey)` first, unique index on (owner_key, dashboard_key), cap 20, EXISTS / MOVED / LIMIT, hard delete audited HUMAN with the definition's sha256. |
| 5, 6, 8 Screen | frontend `pages/DashboardDesigner.tsx`; registry `screens.ts`, `screen-loaders.ts`, `workbenches.ts` (wb-portfolio tab), `case-stages.ts`, `role-scope.ts`; pins; `api.ts` `dashboards` | Dashboards tab (picker, "Read as … · scope …", one card per widget, KPI tiles, BAR through `Progress`, a full DataTable, NOT_STATED card, HELD = one refusal) and Design tab (widget editor, preview, save, delete, check for sharing, propose as shared). |
| 7 Suite | `scripts/e2e_dashboard_designer.py`, registered after `e2e_reporting_exports` | §0–§9 on the shared stack (§8b the personal copy), §10–§11 on a private stack. |
| 9 Browser suite | `frontend/e2e/dashboard_designer_ui.mjs`, `frontend/e2e/stackfree/harness-dashboard.{html,tsx}` | Stack-free (19 checks) and `--stack` (10 checks). |
| Catalogue | `Masters.tsx` entry; `check_masters_catalogue.py` `AUTHORED_ONLY` entry | The type is authored only. |
| Docs | `docs/DASHBOARD-DESIGNER.md`, `docs/FEATURE-COVERAGE.md` row, `docs/UI-CONTRACT.md` 8.7 Charts | |
| 10 LINE (Tier 2) | — | Cut whole: refused at the gate, at lint and at read. |
| 11 Personal copy (Tier 3) | `DashboardDesigner.tsx` "Make a personal copy" | Built; suite §8b. |

## 2. Commits

```
2a54db9 DASHBOARD_DEFINITION policy, gate line, reference check, registry, personal dashboard table
e6b1461 dashboard viewer, personal dashboards, controller; registry, pins, api calls, catalogue
036f0e5 e2e_dashboard_designer (gate, lint, read-as-reader, never widens, personal dashboards, held records, outages); registered
0d0d917 Dashboard Designer screen (dashboards tab, read-as-reader widget cards, design tab with preview, save, delete, propose as shared)
1cd6433 dashboard_designer_ui browser suite (stack-free + live); the picker outside a label, a held dashboard never shows the previous one's widgets
762ec22 docs (DASHBOARD-DESIGNER, feature coverage row, UI contract 8.7 Charts); the personal-copy case
dc56ab3 review fixes (a number filter compares numbers; held personal dashboard is one refusal; save keeps the version and reloads; description field; the designer never sends a blank or non-number value; the per-currency dimension follows the binding; honest audit, queue and held checks)
d9fd5cb handoff draft (verification pending the full regression)
9095d62 case-nav needles follow the role-scope items (the Dashboard Designer for RM, CREDIT_OFFICER, CREDIT_COMMITTEE)
132d6e0 handoff (verification, regression, mutation proofs, review, decisions, open questions, integrator text)
```
plus this handoff (the last commit). Every commit message begins "U5 lane e:".

## 3. Migrations

- portfolio `V1.620__u5e_personal_dashboards.sql` on BOTH lines (`db/migration` and `db/migration-postgres`): a new
  table `personal_dashboards`, its unique index `uq_personal_dashboard_owner_key` on (owner_key, dashboard_key) and `idx_personal_dashboards_owner`.
  No existing table is touched, so no rows-present proof is required.
- Unused and lost: portfolio `V1.621`–`V1.629`, and the lane's block on every other service (620–629).
- Config seeder `@Order(61)`: unused (D1, nothing is seeded). The seeder writes no type.
- Merge order (brief, Risks): `V1.620` must merge after U3b's portfolio `V1.470`–`479` and U3c's conditional `V1.480`;
  the integrator confirms both portfolio lines' highest version at the merge.

## 4. Verification

All on a fresh `HELIX_DATA_DIR`, JDK 21 (`-Dmaven.compiler.release=21` on the command line only), after
`mvn -DskipTests clean package`.

| Check | Result |
|---|---|
| `mvn -DskipTests clean package` | exit 0 |
| `check_migration_parity.py` | OK |
| `check_masters_catalogue.py` | OK (95 seeded types; DASHBOARD_DEFINITION authored only) |
| `check_http_client_timeouts.py` / `gen_http_client_inventory.py --check` | OK / up to date: **no new HTTP client** |
| `airgap_check.py` | 23 passed, 0 failed (no new outbound path) |
| `check_pinned_supply_chain.py` | OK |
| `check_client_content.py` (and the commit messages against the deny patterns) | 0 hits / 0 hits |
| `npm run build`, `tsc --noEmit`, `ui-contract-lint --strict DashboardDesigner.tsx` | OK, OK, 0 violations |
| selftests: case, workbench, screens, i18n, nomenclature, rtl, lint | all pass |
| `e2e_dashboard_designer.py` (Part A + Part B) | **202 passed, 0 failed** |
| `dashboard_designer_ui.mjs` stack-free / `--stack` | **19 / 0** and **10 / 0** |
| `ui_contract_sweep.mjs`, `browser_smoke.mjs` | exit 0 (M1 passes with the `nav-baseline.json` additions) |
| `e2e_base_posture.py --live` (fresh stack, seeders settled) | **31 passed, 0 failed** |
| full `run_regression.py` (report `regression-reports/20261225T040622.md`, as run, before the reruns) | see below: **259 suites, 20,825 passed, 0 failed** after reruns |
| `ui_contract_sweep.mjs`, `browser_smoke.mjs`, `ui_chains.mjs` after the regression | exit 0, exit 0 (0 non-benign console errors), exit 0 |

**Mutation proofs** (each applied, built, run, reverted; Java ones on the shared stack with the mutated service
restarted on its new jar, Part B on its private stack; UI ones on the stack-free suite):

| Mutation | Result | First failing check |
|---|---|---|
| M1 run with `engine.context(<record maker>)` | caught, 153 / 9 | §4 "rm2 pipeline-inr: the widget equals /reports/run by the same reader" |
| M2 drop the unscoped-dataset rule | caught, 160 / 2 | §5 "for the second RM it is NOT_STATED naming report-dataset-bankwide, with no result" |
| M3 skip the read-time re-check | caught, 189 / 13 | §10 "struct-fault: GET is 409 DASHBOARD_DEFINITION_INVALID" (200) |
| M4 drop the currency binding | caught, 152 / 10 (Round 2: 213 / 16) | §3 "lint refuses a KPI SUM of money with no currency filter" (200); since Round 2 also §10 "unbound-money: GET is 409 DASHBOARD_DEFINITION_INVALID" (200) |
| M5 drop the owner check on the personal GET | caught, 158 / 4 | §8 "anyone else reads 404, never 403" (200) |
| M6 remove the `gate()` line | caught, 119 / 43 | §2 "submit refuses an unknown top-level key" (200) |
| M7 run the engine before the unscoped rule | caught, 160 / 2 | §5 "nothing was run for the second RM over EXPOSURE_BOOK (no widget REPORT_EXECUTED names them)" |
| M8 drop the KeyedLock | **not caught**, 162 / 0 | see below |
| M9 draw `Progress` for a null bar | caught, 18 / 1 | "the null bar reads Not stated, draws no bar, and is never a 0" |
| M10 admit NOT_IN on a NUMBER field | caught, 158 / 4 | §3 "lint refuses NOT_IN on a NUMBER field" (200) |
| M11 drop the person-approved read check | caught, 197 / 5 | §10 "svc-made: GET is 409 DASHBOARD_NOT_PERSON_APPROVED" (200) |
| M12 render the TABLE as `DataTable minimal` | caught, 18 / 1 | "the TABLE widget offers CSV, Excel and Print / PDF (never minimal)" |

M8 is honest about what SQLite can prove. On SQLite with a one-connection pool two concurrent creates are serialised
by the single writer whether or not the KeyedLock is taken, so §8's concurrency case ("two concurrent creates of one
key give one row") holds without it. Since Round 2 the suite labels it a **SQLite smoke check**, not a proof of the lock. The brief's M8 also drops the unique index; that half cannot run against a
database that has applied `V1.620` (Flyway's `validate-on-migrate` refuses the changed checksum at boot), and on a
fresh database the lock alone again serialises on SQLite. The lock and the index are the PostgreSQL guarantee; the
proof belongs in `e2e_postgres_profile` (a follow-up, §7).

**Timing (D4 and Load).** On the fresh stack, a 12-widget PIPELINE personal dashboard (KPI SUM bound to INR): one
widget run 0.05–0.15 s as an own-book RM (rm.user), 0.03–0.04 s bank-wide (credit.head); all 12 requested at once
0.28 s wall as the RM, 0.17 s bank-wide. Inside the regression `e2e_dashboard_designer` took 59 s (Part A + Part B), well under the 900 s default. The
measured path is far from the bound; the **worst case is the timeout chain, not load**: an own-book reader's widget
can wait on the registry read (30 s), the RBAC read (3 s), the scope's counterparty and origination reads (2 × 30 s)
and the dataset's owner read (30 s), about 123 s against the gateway route's 120 s. Not measured as a live stall
(it needs a hung owner); stated from the client timeouts. Proposed in §9.

**The full regression** ran on the same fresh stack, 85 min 40 s (5,140 s), 259 suites: 243 green as run, 16 red.
- **One was this lane's**: `e2e_frontend_labels` (796 / 3) pins literal `role-scope.ts` lines in
  `scripts/case_nav_needles/foundation.json` and `nav_redesign.json`, and this lane appends `dashboarddesigner` to
  the RM, CREDIT_OFFICER and CREDIT_COMMITTEE items. The three needles now quote the new lines (`9095d62`); rerun 799 / 0. **The integrator must recompute these needles too** where U4d also edits those lines.
- **Fifteen were this run's environment**: the regression was started from a shell without `HELIX_DATA_DIR`, and
  those suites read a service's SQLite file directly (`no such table: master_records` / `rule_packs` against the
  default `./data`). Rerun each with `HELIX_DATA_DIR` set, all green: `e2e_org_hierarchy` 149 / 0, `e2e_org_routing`
  109 / 0, `e2e_docgen_versioning` 165 / 0, `e2e_rationale_precedent` 128 / 0, `e2e_pd_calibration` 204 / 0,
  `e2e_memo_studio` 115 / 0, `e2e_renewal_pack` 75 / 0, `e2e_covenant_mer_dates` 33 / 0, `e2e_doa_matrix_validation`
  90 / 0, `e2e_limit_sanctioned` 81 / 0, `e2e_human_readable_text` 224 / 0, `e2e_arabic_rtl` 83 / 0, `e2e_base_posture`
  31 / 0, `e2e_individuals_lifecycle` 172 / 0, `e2e_auto_decision_quote` 47 / 0.
- Adjusted total: 20,150 passed as run, less the 1,830 the red suites reported, plus their 2,505 on rerun = **20,825
  passed, 0 failed over 259 suites**, against the reference 256 suites / 20,639 at `a2b8c7a4` (this branch adds
  `e2e_dashboard_designer`, 202 assertions; the other suite-count difference is the cut's own registry).
- `e2e_channel_intake_safeguards` was green in the run; `e2e_dashboard_designer` 202 / 0, `e2e_reporting_exports`
  88 / 0 and `e2e_org_rollups` 52 / 0 in the run, unchanged.
- `e2e_base_posture --live` AFTER the regression reports 29 / 2: the BH-CBB packs that `e2e_bahrain_pack` and its
  neighbours activate on the shared stack. On the fresh stack before the regression it is 31 / 0 (the reference).
- `ui_chains` exited 1 earlier in the session on a stack populated by this lane's suite (Customer-360, Cockpit, CAD and
  EWS links on that suite's deal); rerun on the regression's stack it exits 0. Not this lane.

Not run: `rtl_ltr_parity` (exit 2, not run, expected). `e2e_postgres_profile` ran live inside the regression,
142 / 0 (the reference); it boots the stack with this lane's `V1.620` twin, so the PostgreSQL line applies cleanly,
but it does not exercise `personal-dashboard` concurrency (§7). Nothing else skipped.

## 5. Independent review

Three independent lenses (backend, frontend, tests) read the diff without my conclusions; each finding was verified.

**Backend**
- B0 (real, fixed in `dc56ab3`): a filter on a NUMBER field with a text value passed the reference check and then
  failed inside the engine (a 500). `DashboardReferences` now requires every value (each list element) to be a finite
  JSON number: "the filter on the NUMBER field '<f>' must compare numbers". §3 adds GT and BETWEEN with text values,
  §10 plants a stored "text-number" record (HELD `DASHBOARD_DEFINITION_INVALID`).
- B1 (real, pre-existing, NOT fixed here): EXPOSURE_BOOK's `ead`, `rwa` and `capitalRequired` declare no
  `currencyField`, so the binding rule cannot see them as money; an unbound SUM over them adds currencies. The fix is
  in portfolio `reports/` (out of this lane's files). Q7.

**Frontend** (all real, all fixed in `dc56ab3`)
- F0 a HELD personal dashboard drew its widgets: now one RefusalNotice with the server's reason, no widget run.
- F1 a save did not refresh the list or the open dashboard: now the list and the view reload (or the saved one is picked).
- F2 the edited version stuck to a different key, so a save under a new key was sent as an update of the old one:
  the version is now kept with its key and sent only for that key.
- F3 the description could not be entered or kept through a load: a Description field.
- F4 a blank or non-number value was sent as 0 / null: `draftProblems` names each fault; Preview is disabled for the
  current widget, Save and Check for sharing while any problem exists.
- F5 the per-currency dimension was not kept in step with the binding: `toWidget` / unticking removes it.

**Tests**
- T0 (real, fixed): §4's audit check was vacuous; it now checks the scope → actor sets (OWN_BOOK = {rm2},
  BANKWIDE = {author}, each at least four events), and §5 counts the widget's own events by title.
- T1 (real, stated): M8 cannot fail on SQLite (§4 above).
- T2 (real, fixed): §7 / §9 only saw ACTIVE rows; they now compare the pending queue and check "ACTIVE at v2 and none pending".
- T3 (refuted in Round 1, **wrongly**; corrected in Round 2): §10 had no unbound-money record that went through the ordinary submit and approve, so M4 was caught only by §3's lint and never by the read-time hold. §10 now publishes one (u5e-suites-ui-docs-1, Round 2).
- T4 (real, fixed): dead waits in the browser suite replaced by strict waits.

**Co-edited hunks** (anchor text quoted; each is one insertion):
- `MasterController.gate()`, after `        if (reportSchedules != null) reportSchedules.validate(masterType, recordKey, payload);`:
  a comment line and `        com.helix.common.report.DashboardDefinitionPolicy.validate(masterType, recordKey, payload);`
  (before `// U1a: JURISDICTION_AVAILABILITY …`).
- `check_masters_catalogue.py`, after `AUTHORED_ONLY = {`: the `"DASHBOARD_DEFINITION": …` entry (before `"AICAM_SECTION_MAP"`).
- `run_regression.py`, after the `("e2e_reporting_exports", …)` entry: `("e2e_dashboard_designer", …)` (before `e2e_arabic_rtl`).
- `Masters.tsx`, after `{ key: "REPORT_DEFINITION", label: "Saved report definitions", family: "AI & Reporting" },`.
- `screens.ts`, after the reportbuilder entry's description line (`"Self-service reporting over whitelisted datasets …"`), before `S("ratingtransitions", …`.
- `screen-loaders.ts`, after `  reportbuilder: () => import("./pages/ReportBuilder"),`.
- `workbenches.ts` wb-portfolio `tabs`: `T("dashboarddesigner")` appended after `T("portfoliodashboard")`.
- `case-stages.ts` JOURNEY, after `  rarocrollup: "modules", exports: "modules", tatreports: "modules", portfoliodashboard: "modules",`: `  dashboarddesigner: "modules",`.
- `role-scope.ts` FALLBACK: `dashboarddesigner` as an ITEM for the UI roles holding REPORT_RUN (the portfoliodashboard pattern).
- `case-rules-selftest.mjs`: "92 screens" → 93; "modules 44" → 45. `workbench-selftest.mjs`: the tab count (90) and the
  wb-portfolio tab list. `nav-baseline.json`: `deltas._about` entry 13 and the persona `add` lists. **These are the
  same lines U4d changes** (brief, Risks): recompute every count from the merged registry, concatenate the `_about`
  entries, union the `add` lists.
- `api.ts`: the `dashboards` block (new, after `reports`).
- `FEATURE-COVERAGE.md`, after the `| MIS reports (composition, …) | ✅ |` row; `UI-CONTRACT.md` 8.7 after the 8.6 bullet ending "never wear `Unchanged` or OF RECORD."

## 6. Decisions taken

D1–D18 as in the brief stand unchanged. In addition:

- **Scope reported for unscoped datasets.** A widget resolves the scope before the run, so it reports the reader's
  kind where `/reports/run` reports `scope` null and audits `UNSCOPED`. §4 compares `scope` and warnings only on scoped datasets.
- **Additive answer fields.** A widget run carries `definition` (the widget's report definition as run, so a person
  can see exactly what was read), and GET of the dashboard list carries `scopeReason` when the scope could not be
  resolved. Both are new fields on new endpoints; nothing existing changes.
- **`DASHBOARD_DEFINITION_MOVED` also on personal widgets**, so a page never mixes two versions of one personal dashboard either. Since Round 2 the pin is the version AND the definition's sha256 (`?sha=` on the widget run and the delete, `baseSha256` on the save): a personal dashboard deleted and saved again restarts at v1, so the version alone could not tell two definitions apart (u5e-backend-1).
- **The live browser check reads as rm.user**, with another seeded RM's deal absent (in place of "rm2 reads, rm.user's
  deal absent"): the browser session's identity is the seeded rm.user; the assertion is the same (another RM's deal
  is never shown).
- **The designer checks values before sending** (F4): it never coerces a blank or text value into a number. The
  server rule (B0) is the authority; the browser check only keeps Preview and Save honest.
- Tier 2 (LINE) cut; Tier 3 (personal copy) built.
- Every new text is English (D15). No changed output elsewhere is not byte-identical: the gate line is a no-op for
  every other type, and the registry, pins and catalogue edits are additions.

## 7. What was cut, and what must follow

- **LINE widgets (Tier 2)**: cut whole. To add: `DashboardDefinitionPolicy` KINDS + its shape rules, `DashboardReferences`
  (one-currency, like BAR), the page's `LineView` through `Sparkline`, suite §2 (drop "LINE is refused", add the shape
  refusals), §4 (a LINE widget equals `/reports/run`), and a browser check that a null bucket breaks the line.
- **The PostgreSQL proof of `personal-dashboard`** (M8, u5e-backend-4): in `e2e_postgres_profile`, on two portfolio instances: (a) one owner at 19 dashboards, N parallel PUTs of distinct keys leave exactly 20 rows and every loser is 409 naming the limit; (b) parallel PUTs of one new key leave one row and the loser is 409. Mutation: delete `keyedLock.lock(LOCK, ok)` in `PersonalDashboardService.save`; (a) then leaves 21 rows.
- **A `DashboardGrid` primitive** honouring width and height (D17), in `ui.tsx` (foundation).
- **EXPOSURE_BOOK and RATING_BOOK money fields' `currencyField`** (B1, Q7, u5e-backend-2), in portfolio `reports/` (out of this lane's files): `FieldSpec.money("ead", "currency")`, and the same for EXPOSURE_BOOK `rwa` / `capitalRequired` and RATING_BOOK `ead`; re-run `e2e_reporting_exports`; add a §3 case (a KPI SUM of EXPOSURE_BOOK `ead` with no currency filter is refused `DASHBOARD_WIDGET_CURRENCY_UNBOUND`). Mutation: revert one field to `FieldSpec.metric` and the §3 case fails. Until then a dashboard can add two currencies of those four fields, as `/reports/run` can.
- **The vocabulary pair.** The aggregation / operator lists in `DashboardDefinitionPolicy` duplicate `ReportsController`'s
  (`AGGREGATIONS` / `STRING_OPS` / `NUMBER_OPS`) and the per-type rule duplicates `ReportEngine`'s; a new engine
  operator must be added to both.
- The seeder writes no type.

## 8. Open questions for the owner

- Q1 Should `DASHBOARD_DEFINITION` makers and checkers be limited to `REPORT_DEFINE` holders, and the type made global
  in the engine (`requireGlobal`)? Default: any named maker, a different named checker; global and person-made
  enforced at read (D8, D18). The `requireGlobal` lines are proposed in §9.
  *Integrator (batch 3):* the `requireGlobal` half is taken, as enforcement timing only — `DashboardDefinitionPolicy.requireGlobal`
  is called in `MasterDataService.submit` (so in bulk) and `approve`, 400 for a jurisdiction, like every other one-global-record
  master; the read-time `DASHBOARD_NOT_GLOBAL` hold stays for a row written beneath the API. The default (a dashboard is one
  global record) is unchanged. The maker / checker restriction half stays with the owner.
  *Integrator (batch 5), a correction:* the message of commit `bca2dc71` says a scoped approval "had retired the global
  line". It had not: `MasterDataService.approve` supersedes only the prior ACTIVE line of the same (type, key,
  jurisdiction), so a jurisdiction-scoped approval left the global line ACTIVE and added a second ACTIVE line of the key,
  which `DashboardRegistry` holds `DASHBOARD_RECORD_AMBIGUOUS` at read (section 10 of `e2e_dashboard_designer` plants
  that pair). A scoped line with no global line beside it is held `DASHBOARD_NOT_GLOBAL`. The commit is not rewritten.
- Q2 May config check references at approval through a new config → portfolio client? Default: no.
- Q3 Should `/reports/run` itself refuse an unscoped legacy dataset to a reader who is not bank-wide? Default: unchanged.
- Q4 Should a shared dashboard name an audience? Default: listed to every reader with `REPORT_RUN` and a scope.
- Q5 Should dashboards be a `REPORT_SCHEDULE` target? Default: no.
- Q6 Should a departed person's personal dashboards be retained or swept (and are counterparty names in filters
  personal data)? Default: kept, no sweep, no `PersonalDataCatalog` declaration (D11).
- Q7 Should EXPOSURE_BOOK's `ead`, `rwa` and `capitalRequired` declare their currency field (`currency`), so that a
  dashboard (and `/reports/run`) can no longer add two currencies there? Default: unchanged (out of this lane's files).
- Q8 Should the widget-run path move to a `-long` gateway route (§9)? Default: unchanged until the integrator decides.
  *Integrator (batch 3):* yes. A `portfolio-service-long` route already existed (EWS, 600 s), so the three widget
  paths were added to its `Path` rather than a second route of that id at 150 s. Counting the connect timeouts and
  the role-directory reads, the own-book chain above is about 160 s and an own-unit reader of a four-read org
  roll-up about 335 s, both past 150 s; 600 s covers every dataset except `COMPLIANCE_RULE_EVENTS` (31 audit reads
  in sequence), whose run budget is a follow-up. `e2e_http_timeouts` section 2 now routes `/portfolio` to its slow
  stub and checks the three widget doors outlast the global bound while the dashboard's other doors do not.
  *Integrator (batch 5):* the three reads that resolve the reader's scope strictly (the list, GET shared / personal
  `{key}`) joined the route too: an own-unit reader's scope alone is four strict reads (140 s), so the list and GET
  shared reach 175 s. One `-long` route per service is kept (the inventory's convention), so the PUT / DELETE on the
  personal path ride it with them, which is harmless: their chain is the role directory and a local write. The
  personal list and the lint door stay on the default route, and `e2e_http_timeouts` checks both sides.

## 9. Proposed text for the integrator

**CLAUDE.md** — a new bullet after U3 lane b's bullet ("A unit scope reads the deals booked…"), itself after "Report
datasets read owners, within the reader's scope, in one currency"; if U3b's bullet is not in at the merge, directly
after the Report-datasets bullet:

> - **A dashboard runs every widget as its reader** (U5e, portfolio `dashboard/`, V1.620). A shared dashboard is a maker-checker `DASHBOARD_DEFINITION` (helix-common `report/DashboardDefinitionPolicy` in `gate()`, plus portfolio's reference check at lint, save and every read; a failing record is HELD whole, 409 `DASHBOARD_DEFINITION_INVALID`; it is drawn only when a person made it and a different person approved it, `DASHBOARD_NOT_PERSON_APPROVED` otherwise). A personal one is the owner's alone (404 otherwise). Each widget is ONE request: the reader's scope is resolved before any read, the engine runs as the reader, an unscoped dataset answers only a bank-wide reader, and an owner outage is that widget's NOT_STATED, never zero rows. A money measure over a field that declares its `currencyField` is bound to one currency (`DASHBOARD_WIDGET_CURRENCY_UNBOUND`) — EXPOSURE_BOOK `ead` / `rwa` / `capitalRequired` and RATING_BOOK `ead` declare none yet and are not bound; the screen takes a currency only from that declaration, never from a key name; a null draws no mark. A personal widget run, save and delete name the version AND the definition's sha256 (a deleted-and-resaved key restarts at v1), 409 when either moved. The page draws no inline style (the `.grid` classes; strict lint). Never run a widget as its author. `e2e_dashboard_designer`, `dashboard_designer_ui`.

**`docs/DEPLOYMENT-HA-DR.md` §4**, a row in the invariant table (after "a value-chain lead is proposed once per
(source, relation, name)"):

> | one personal dashboard per (owner, key); at most `helix.dashboards.personal.max-per-owner` (20) per owner; a save / delete applies only at the version and definition sha256 it names (U5 e) | portfolio `PersonalDashboardService.save` / `delete` | `KeyedLock` `personal-dashboard` `<ownerKey>` (the canonical owner, lower-cased) first in the transaction, then the reads; unique `uq_personal_dashboard_owner_key` (owner_key, dashboard_key) on both lines | — |

**`requireGlobal` (Q1, only if the owner says yes)**, in `MasterDataService.submit` (`:101-112`) and `approve`
(`:177-183`), beside the existing `requireGlobal` calls:

> `com.helix.common.report.DashboardDefinitionPolicy.requireGlobal(masterType, recordKey, jurisdiction);`

(the method does not exist yet: it would refuse `DASHBOARD_DEFINITION` with a jurisdiction, 400 "a dashboard is one
global record", the `OcrLanguages.requireGlobal` shape). The read-time `DASHBOARD_NOT_GLOBAL` hold stays either way,
for a record stored before the guard.

**Gateway (D4, Q8)**, only if the integrator agrees: add a `portfolio-service-long` route (none exists yet; the
`decision-service-long` pattern: listed before `portfolio-service`, `StripPrefix=1`, `metadata: response-timeout: 150000`)
with `Path=/portfolio/api/dashboards/shared/*/widgets/**,/portfolio/api/dashboards/personal/*/widgets/**,/portfolio/api/dashboards/widgets/preview`,
then re-run `e2e_http_timeouts`.

No `e2e_base_posture.py` line (nothing ships in force). No suite for the 1800 s set (the suite runs well under 900 s).
`HTTP-CLIENT-INVENTORY.md`: no new client.

## Round 2 — integration review

The integrator's review of `ee81f6f5` named twelve suite / UI / docs findings and six backend findings. Every
CONFIRMED finding is fixed on the branch, one commit per finding or tight group, each with a case that would have
caught it, proved by a mutation. Then `origin/product/base` at `3c0195e4` was merged (`4747e94`; clean, no conflict,
the `run_regression.py` hunk after `e2e_overlay_applier` taken as is). product/base moved on to `d94c71d7` (U3 lane d,
`e2e_aa_consent`) after that merge and after the final regression had started; as instructed, the branch was NOT
merged again for it, so this regression carries one suite fewer than product/base's latest report.

### Findings and changes

| Finding | Change | Commit | Proof |
|---|---|---|---|
| u5e-backend-1 a personal dashboard deleted and saved again restarts at v1, so a stale page could run, save over or delete the new one | the pin is the version AND the definition's sha256: `?sha=` on the personal widget run and the delete, `baseSha256` on the save (409 `DASHBOARD_DEFINITION_MOVED` / `PERSONAL_DASHBOARD_MOVED`); the page sends the sha it read. No migration (the sha256 column already exists), so no parity change; the alternative (a never-reused version sequence) needed a migration | `20568bf` | §8 `mine-x` replace case; R2, R3 |
| u5e-suites-ui-docs-6 the page took a currency from a key name (`/currency/i`) | the currency comes only from the field's declared `currencyField` (`moneyOf`): PER_ROW reads the dimension column the measure's field declares, the head currency an EQ filter on that field | `0fe9232` | stack-free A1b; U1, U2 |
| u5e-suites-ui-docs-5 the NOT_STATED check allowed digits | the check allows no digit at all; a `kpinull` fixture (a STATED KPI with a null measure) | `781fbb4` | U3 |
| u5e-suites-ui-docs-4 `--stack` left its dashboards behind | try / finally: delete the personal dashboard (200), retire the shared record (maker-checker), then check that neither list shows the key | `781fbb4` | run twice on one stack, 12 / 0 both times; U4 |
| u5e-suites-ui-docs-1 no §10 unbound-money record went through the ordinary submit and approve | §10 publishes `unbound-money` through the ordinary path (both 200 asserted); GET, both widget runs and the list's reason name `DASHBOARD_WIDGET_CURRENCY_UNBOUND`; no REPORT_EXECUTED | `3d79191` | R1, M4 |
| u5e-backend-3 §8 / §8b compared two empty books | the owner holds a 5,000,000 deal (bank-wide KPI 70,000,000; §6 INR 70,000,000); the owner's personal run is STATED, the direct `/reports/run` is 200, rows exactly `[[5000000]]` | `3d79191` | R4 |
| u5e-suites-ui-docs-9 no SERVICE-checker case | §10 `svc-checked` (person maker, SERVICE checker) and the `case-same` plant (checker = the maker upper-cased) | `3d79191` | R5 |
| u5e-suites-ui-docs-3 another person's run / PUT of a personal key untested | RM2's widget run and PUT are 404 and the owner's dashboard stands at v1 with the same sha; the SERVICE PUT's refusal says "SERVICE" | `3d79191` | R6 |
| u5e-suites-ui-docs-2 no accepted numeric filter | GT 30,000,000 (author 40,000,000; RM2 `rows == []`) and BETWEEN [20,000,000, 30,000,000] (both readers 25,000,000), each equal to `/reports/run` | `3d79191` | R7 |
| u5e-suites-ui-docs-8 `HELIX_DASHBOARD_SKIP_PRIVATE=1` passed silently | the skip prints `== B. SKIPPED …` and records a failing check ("part B ran") | `3d79191` | the skip run exits 1, 174 / 1 |
| u5e-backend-4 the race check claimed to prove the lock | relabelled a SQLite smoke check (it cannot fail without the lock on SQLite); the PostgreSQL proof is a follow-up (below) | `3d79191` | stated |
| u5e-backend-2 docs claimed one currency everywhere; EXPOSURE_BOOK `ead` / `rwa` / `capitalRequired` and RATING_BOOK `ead` declare no `currencyField` | docs only (`DASHBOARD-DESIGNER.md` intro and binding section, `FEATURE-COVERAGE.md`, this handoff §7 / §9); the `reports/` change is a follow-up outside this lane's files | `c569f49` | — |

**Refuted, no action:** u5e-backend-5 (the "Dataset has " text; refuted in the review's own verification), and
u5e-suites-ui-docs-7, -10 and -12 (duplicates of findings above, as the review records).
**Integrator's choices, no action on the branch:** u5e-backend-6 (the `AUTHORED_ONLY` entry stays) and
u5e-suites-ui-docs-11 (the pinned counts / nav-baseline are recomputed at the integration merge).

**Corrections to Round 1 text** (made in place above): T3 was wrongly refuted (§5); the M4 row now names §10 as
well as §3 (§4); the §8 concurrency case is a SQLite smoke check (§4); §6's "a page never mixes two versions" now
also covers two definitions (the sha pin); the §7 follow-ups and the §9 CLAUDE.md bullet name the EXPOSURE_BOOK /
RATING_BOOK exception, the declared-currency rule for the screen and the sha pin; the §9 HA-DR row names the sha256.

### Mutations

Java ones built with `-pl portfolio-service -am`, the service restarted on its new jar, Part A alone unless the
finding needs Part B (Part A alone adds the expected "part B ran" failure to the count); reverted by `git checkout`,
then a clean rebuild. UI ones on the stack-free suite, U4 on `--stack`.

| Mutation | Result | First failing check |
|---|---|---|
| R1 `problems.removeIf(… CURRENCY_UNBOUND)` after `DashboardRegistry` :129 (A+B) | caught, 223 / 6 | §10 "unbound-money: GET is 409 DASHBOARD_DEFINITION_INVALID" (200) |
| R2 drop the sha compare in the personal widget run | caught, 173 / 2 | §8 "replaced: a stale page's widget run (v1, A's sha256) is 409 DASHBOARD_DEFINITION_MOVED" (200) |
| R3 drop the sha compare in the personal save | caught, 157 / 2 | §8 "replaced: a stale page's save (v1, A's sha256) is 409 PERSONAL_DASHBOARD_MOVED" (200, overwrote to v2) |
| R4 run the personal widget as another RM holding none of the filtered deals, `readAs` put back | caught, 171 / 4 | §8 "a personal widget run is STATED and equals /reports/run as the owner: 5,000,000 INR". The RM chosen (from an earlier run) was refused the dataset (403), so the check failed on STATED / 200 rather than on the figure; a reader holding other deals would fail on the figure instead (not run) |
| R5 `personProblem` iterates the maker only (A+B) | caught, 224 / 5 | §10 "svc-checked: GET is 409 DASHBOARD_NOT_PERSON_APPROVED" (200) |
| R6 look the personal row up by key, ignoring the owner | caught, 173 / 2 | §8 "anyone else's widget run of it is 404" (200) |
| R7 refuse every numeric filter value | caught, 170 / 5 | §4 "a KPI filtered GT 30,000,000 is STATED, equal to /reports/run, rows [[40000000]]" (400) |
| M4 (re-run) drop the currency binding, `if (!bound)` → `if (false)` (A+B) | caught, 213 / 16 | §3 "lint refuses a KPI SUM of money with no currency filter" (200), and §10 "unbound-money: GET is 409 …" (200) |
| U1 restore the `/currency/i` regex for the PER_ROW cell | caught, 21 / 1 | "a PER_ROW table bound to a field named ccy …" |
| U2 restore the regex for the head currency | caught, 21 / 1 | "a COUNT widget filtered currency EQ INR states no currency …" (showed "PIPELINE · INR") |
| U3 KpiView null branch → `cellText(v ?? 0, …)` | caught, 21 / 1 | "a STATED KPI with a null measure reads Not stated and holds no digit" |
| U4 remove the cleanup's delete and retire, keep the list check | caught, 10 / 1 | "cleanup: neither the personal nor the shared list shows the suite's dashboard any more" |

### Verification after the merge

Clean build (`mvn -DskipTests -Dmaven.compiler.release=21 clean package`, exit 0), fresh `HELIX_DATA_DIR`, seeders
settled. The first regression attempt died mid-run when the container was recycled during the usage-limit pause
(the stack and Vite went with it); it was discarded, and everything below was run again on a new fresh stack.

| Check | Result |
|---|---|
| `e2e_base_posture.py --live` | 31 / 0 |
| `e2e_dashboard_designer.py` (A + B) | **229 / 0** |
| the same with `HELIX_DASHBOARD_SKIP_PRIVATE=1` (before the merge) | exit 1, 174 / 1 ("part B ran") as required |
| `dashboard_designer_ui.mjs` stack-free / `--stack` twice on one stack | **22 / 0**; **12 / 0** and **12 / 0** |
| `npm run build`, `tsc --noEmit`, `ui-contract-lint --strict DashboardDesigner.tsx` | OK, OK, 0 violations |
| `ui_contract_sweep.mjs`, `browser_smoke.mjs` | exit 0, exit 0 (0 non-benign console errors) |
| `check_masters_catalogue.py`, `check_migration_parity.py`, `check_client_content.py` | OK, OK, 0 hits |
| full `run_regression.py` (report `regression-reports/20261225T145157.md`, at `8e0e66d`, from a shell with `HELIX_DATA_DIR` set) | **261 suites, 21,206 passed, 0 failed**, every suite green as run, 93.8 min; against product/base `3c0195e4`'s 260 / 20,973 / 0 (report 20261225T031019 at `3bced540`): +1 suite (`e2e_dashboard_designer`, 229), the other +4 are `e2e_auto_decision_approve` 253 → 255 and `e2e_auto_decision_monitoring` 126 → 128 (both 0 failed; files this lane does not touch, so a count that varies with the stack's state); `e2e_in_rbi_pack` 112 / 0, `e2e_pan_ckyc_domains` 68 / 0, `e2e_postgres_profile` 142 / 0 |

### Follow-ups

- **u5e-backend-2, in portfolio `reports/`** (not this lane's files): `FieldSpec.money("ead", "currency")` for
  EXPOSURE_BOOK `ead`, `rwa`, `capitalRequired` and RATING_BOOK `ead`; re-run `e2e_reporting_exports`; add a §3 case
  to `e2e_dashboard_designer` (a KPI SUM of EXPOSURE_BOOK `ead` with no currency filter is 400
  `DASHBOARD_WIDGET_CURRENCY_UNBOUND`). Mutation: revert one of them to `FieldSpec.metric`; the §3 case fails.
- **u5e-backend-4, in `e2e_postgres_profile`**: on two portfolio instances, (a) one owner at 19 dashboards, N
  parallel PUTs of distinct keys leave exactly 20 rows and every loser is 409 naming the limit; (b) parallel PUTs of
  one new key leave one row and the loser is 409. Mutation: delete `keyedLock.lock(LOCK, ok)` in
  `PersonalDashboardService.save`; (a) then leaves 21 rows.

**Known blemish:** the merge commit `4747e94` carries no `Co-Authored-By` trailer (git's default merge message).
Adding it would rewrite a pushed commit, which needs a force-push; it was left as it is.
