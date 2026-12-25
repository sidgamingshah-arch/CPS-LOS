# Fast build, week U5, lane e: brief

Read the U5 common brief (`docs/handoff/u5-brief-common.md`) first. Its rules bind this lane, and so do the rules it carries forward from `docs/handoff/u3-brief-common.md`. Where this brief and the common brief differ, the common brief wins; record the difference in your handoff §6.

**Lane e: the Dashboard designer.** A person lays out widgets over the governed report datasets (Theme M, portfolio `reports/`). Each widget is drawn from what the reader is allowed to see. The lane covers:
- **Personal dashboards.** A dashboard belongs to the person who made it. Only that person reads it, edits it or deletes it. It is stored in portfolio-service.
- **Shared dashboards.** A shared dashboard is a maker-checker `DASHBOARD_DEFINITION` master record.
  - One structural policy in helix-common checks it. `MasterController.gate()` runs that policy at submit, at bulk and at approve.
  - Portfolio runs the policy again on every read. It also runs a reference check, because only portfolio knows the dataset catalogue.
  - A record that fails either check at read is HELD as a whole: no widget of it is drawn.
- **Widgets.** A widget names a dataset and its fields by key, using the shape `ReportDefinition` already has: dimensions, measures, filters, sort and limit. Its kind is KPI, TABLE or BAR, plus LINE in Tier 2.
  - **One-currency rule.** A money measure must be bound to a single currency. The binding is checked when the definition is linted and again on every read.
  - **What the engine does with currencies.** The engine (`ReportEngine`) still states MIXED or NOT_STATED for a currency it cannot settle. In that case the cell is null and the screen shows "Not stated".
- **Viewing.** Every widget is re-run as the READER: through `ReportEngine.run(def, reader, ctx)`, inside the reader's own scope, as `ReportScopeResolver` resolves it. A widget is never re-run as the author.
  - So a shared dashboard never widens access: what an RM sees through it equals what `/reports/run` gives that RM.
  - A widget over an unscoped legacy dataset is answered only to a reader whose scope is bank-wide.
- **A new screen**, *Dashboard Designer*, under the UI contract. A chart shows the dataset's own values, and a null value reads "Not stated".

**Nothing of record moves.** The lane only reads and stores dashboard definitions.
- Ratings, pricing, capital, ECL, exposures, limits, routing, decisions, application statuses and every master other than `DASHBOARD_DEFINITION` stay byte-identical.
- `e2e_reporting_exports` and `e2e_org_rollups` must pass unchanged.

**Not dependent on U3 lane b.** The build plan lists U3b (unit-scoped reads) as this lane's dependency. Here that is a MERGE-ORDER dependency only, never a code dependency.
- The lane reads scope only through the existing mechanism: `ReportEngine.context(reader)`, then `ReadContext.scope()`, then each dataset's `DatasetSpec.scoped` rule, applied by `DatasetSpec.read(ctx)`.
- So U3b's `-own-unit` scope reaches dashboards unchanged once it merges.
- The lane edits no file in portfolio `reports/`.
- One suite section is written over a list of reader kinds. It is marked "extend when U3b lands" (item 7, §4).

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u5-e-dashboard-designer`, cut at `<cut>`. The lane session's prompt gives the cut, the reference green count and the commit trailer.
- **Services:** portfolio and frontend.
  - Two thin touches elsewhere: ONE new helix-common file (`report/DashboardDefinitionPolicy.java`) and ONE line in config `MasterController.gate()`.
  - Because helix-common is touched, every build is `mvn -DskipTests clean package`.
- **Migrations:** block portfolio `V1.620`–`629`. The lane uses `V1.620` only, plus its PostgreSQL twin. Config needs no migration.
- **Seeder:** none. Config `@Order(61)` is this lane's reservation and stays unused, because no `DASHBOARD_DEFINITION` is seeded (D1).
- **Suites:** `scripts/e2e_dashboard_designer.py` (API) and `frontend/e2e/dashboard_designer_ui.mjs` (browser: a stack-free part and a `--stack` part).
- **Handoff:** `docs/handoff/u5-lane-e.md`.
- **Depends on:** no lane's code. It merges after U3b and after every U3 / U4 lane that holds a portfolio migration below `V1.620` (see Risks).

**What this lane builds on.** The anchors were measured in `product/base` at `cd91fc72` (U2a integrated). Re-check each one verbatim at `<cut>`.
- **Floors.**
  - portfolio `db/migration` and `db/migration-postgres` both top out at `V1.281__q_ecl_staging_pin.sql`, so `V1.620` sits above both.
  - Portfolio blocks in flight below it: U3b `V1.470`–`479` (none expected) and U3c `V1.480` (conditional).
  - Config seeder orders 20–37, 40, 42, 43 and 60 are taken. U3 has 44–49 and U4 has 50–55; U5 has a 56, b 57, c 58, d 59, e 61 and f 62.
- **The engine** (`portfolio-service/.../reports/`). Use only its public API. Edit none of it.
  - `ReportEngine.java`:
    - `:39-42` `context(actor)`, a `ReadContext` whose scope comes from `scopes.resolve(actor)`.
    - `:44-46` `run(def, actor)` and `:48` `run(def, actor, ctx)`, which call `registry.require`, then `validate`, then `ds.read(ctx)`.
    - `:54-57` the row cap, 400 "Dataset has N rows but the row cap is …" (`helix.reports.max-rows`, default 5000, `:32`).
    - `:111-112` totals over the unlimited filtered set.
    - `:114-142` the per-measure `currencies`, which are a code, `PER_ROW`, `MIXED` or `NOT_STATED`, plus the warning.
    - `:143` the context's warnings, merged into the result.
    - `:149-160` the `REPORT_EXECUTED` audit, which names the actor and the scope.
    - `:144-147`: the result's `scope` is `ctx.resolvedScope()`, null when nothing resolved it, and the audit then reads `"UNSCOPED"`. `/reports/run` over an UNSCOPED dataset never resolves a scope, so its `scope` is null. A dashboard widget always resolves it first (item 3, step 2), so the same definition reads the reader's kind there. The two answers agree on `scope` only for a scoped dataset.
    - `:217-218`: the filter operators by field type. NUMBER / INT take EQ, NE, GT, GTE, LT, LTE, BETWEEN and IN. STRING / ENUM take EQ, NE, IN and NOT_IN. **NOT_IN is refused on a number.**
  - `ReadContext.java:16` has a public `ReadContext(String actor, Supplier<ReportScope> resolver)`; `:25` is the synchronized lazy `scope()`.
  - `DatasetSpec.java`: `:28` `of` (unscoped) and `:33` `scoped`; `:45-53` `read(ctx)` resolves the scope first and then filters with `scope.admits`.
  - `FieldSpec.java`:
    - `:14-22`, the record and `Type {STRING, NUMBER, INT, ENUM}`;
    - `:41-42`, `money(name, currencyField)`.
  - `ReportScope.java:11-18`: `record ReportScope(String kind, …)` with `BANKWIDE` / `OWN_BOOK` and `bankwide()`. Compare only `bankwide()`. Never switch on the kind, because U3b adds a kind.
  - `ReportScopeResolver.java:31-52`:
    - a blank actor is 400;
    - no directory, or roles that cannot be read, is 403 (fail closed);
    - a holder of `REPORT_DATASET_BANKWIDE` is BANKWIDE (with step-up);
    - an RM is OWN_BOOK, read live;
    - anyone else is 403.
  - `ReportScopeResolver.java:53-65`: the OWN_BOOK scope reads counterparty's and origination's lists through `ReportSourceClient`. With either owner down, an RM's scope cannot be resolved: 502 "Own-book scope is unavailable: …". A BANKWIDE scope reads no owner.
  - Every role holding `REPORT_RUN` also holds a scope action: RM holds OWN_BOOK, and the other seven hold BANKWIDE (`ProtectedAction.java:59-74`). So a `REPORT_RUN` holder is never 403 at the resolver.
  - `DatasetRegistry.java:58` `keys()`, `:60` `all()`, `:62` `require(key)` (400 "Unknown dataset"). Unscoped legacy datasets: EXPOSURE_BOOK, RAROC_TRACKING, RATING_BOOK and EWS_SIGNALS.
  - `ThemeMDatasets.java`:
    - `:61` PIPELINE, with money `requestedAmount` / `currency`;
    - `:74` TASKS_SLA, which is read from workflow;
    - `:137` COLLATERAL_VALIDITY;
    - `:219` DECISIONS, with money `amount` / `currency`.
  - `ReportSourceClient.java:76`, `:83-102`: an owner outage is `ApiException(BAD_GATEWAY, "<DATASET> is unavailable: <reason>")`, never zero rows.
- **The controller** (`api/ReportsController.java`):
  - `:65-93` `GET /datasets` states each field's type, dimension / measure role, `currencyField`, `scoped`, `sources`, aggregations and operators. The designer reads this.
  - `:95-101` `POST /run` (REPORT_RUN).
  - `:123-213` `POST /definitions/validate` (REPORT_DEFINE).
  - `:38-42` `AGGREGATIONS`, `STRING_OPS` (EQ, NE, IN, NOT_IN) and `NUMBER_OPS` (EQ, NE, GT, GTE, LT, LTE, BETWEEN, IN). `:168-176` picks the list by field type (`:172`).
  - `:222-272` `GET /datasets/{key}/rows`. At `:240-245` the scope is resolved first (`:240-241`); then an UNSCOPED dataset is 403 unless `scope.bankwide()`. The dashboard reader follows this rule (D3).
- **Master reads in portfolio.**
  - `client/PortfolioUpstreamClient.java:65-77` `getListOrThrow("config", "/api/masters/{t}", …)` is the existing strict read: it throws `UpstreamUnavailable` and never returns an empty list.
  - `cbs/CbsEndpointRegistry.java:42-58` is the pattern to copy: ACTIVE rows only, read per code, every line of a code noted, each payload checked by the helix-common policy at read.
  - Do NOT construct a client. `reports/ReportDefinitionClient.java` builds its own `portfolio.config` client, and a second construction would be a new inventory row (`docs/HTTP-CLIENT-INVENTORY.md:221-224`).
- **Config.**
  - `api/MasterController.java`:
    - `gate()` `:103`;
    - Theme M `REPORT_SCHEDULE` at `:163-164`;
    - `CbsEndpointPolicy.validate` `:173`, where U3d inserts after it;
    - org lines `:174-177`.
    - submit, bulk and approve all run `gate()`.
  - `service/MasterDataService.java`: maker ≠ checker at approve is 403. It is not edited (common brief), so the lane cannot make the type global in the engine (D8).
  - `entity/MasterRecord.java:55-57`: the payload column is 16000 characters, which sets the policy's size cap.
  - `service/ReportScheduleValidator.java` gives the plain-text title, key regex and shape-only-when-off pattern. `seed/ReportingSeeder.java:28` is `@Order(22)`.
- **RBAC** (`helix-common/.../rbac/ProtectedAction.java`):
  - `REPORT_RUN` `:59-61`;
  - `REPORT_DEFINE` `:63-64`;
  - `REPORT_DATASET_BANKWIDE` `:70-72`;
  - `REPORT_DATASET_OWN_BOOK` `:74`, RM only.
  - No new action is added (D14).
  - Gate patterns.
    - X-Actor and the directory: `api/ReportScheduleController.java:35-47`. It does not check the principal kind.
    - The person-only pattern to copy is portfolio's own `cbs/CbsDeliveryService.java:1289-1301` (`requirePerson`).
      - It refuses a non-HUMAN kind.
      - It also refuses a `null` kind: under fail-open, `principalKind` returns null on an outage (`ActorDirectory.java:200-231`), and null is never read as HUMAN.
    - Directory: `ActorDirectory.principalKind` `:210`; `require` `:238` calls `requireStepUp` `:302`.
    - `rolesFor` matches the ACTOR_ROLE record key EXACTLY (`ActorDirectory.java:141`). A spelling of an actor that differs only in letter case holds no roles unless it has its own record.
  - `helix-common/.../web/ReadOnlyPrincipalGuard.java:38`, `:58-64` refuses every non-GET / HEAD / OPTIONS call by `powerbi.reader` / `system.report-reader` with 403 `READ_ONLY_PRINCIPAL`. It runs before any controller, so it covers this lane's PUT, DELETE and both POSTs.
  - Owner identity: `actor/ActorIdentity.java:66` `canonicalise`, `:149` `same` (trimmed, case-insensitive).
  - Lock: `db/KeyedLock.java:116` `register`, `:152` `lock`; see the example at `reports/ReportScheduleSweep.java:57`.
- **Frontend.**
  - `screens.ts:304-306` `reportbuilder`. `:326-332` `portfoliodashboard` sits in `GROUP_CONFIG` and is granted as an ITEM (comment `:326-328`).
  - `screen-loaders.ts:78-79`.
  - `workbenches.ts:118`, the wb-portfolio tabs, with `portfoliodashboard` LAST.
  - `case-stages.ts:162-163`.
  - `role-scope.ts`: comment `:101-106`; RM `:121`, RM_HEAD `:122`, CREDIT_OPS `:126`, CREDIT_OFFICER `:133`, CREDIT_COMMITTEE `:134`. CREDIT_HEAD, PORTFOLIO_OPS and RISK_OFFICER have no FALLBACK row, so they see all.
  - `api.ts:2675-2694`: the `ReportResult` / `ReportDefinition` types and `export const reports`.
  - `pages/ReportBuilder.tsx`:
    - `:169` `masters.submit("REPORT_DEFINITION", …)`;
    - `:316-318` the "Not stated" cell rule;
    - `:327-328` the currency notes;
    - `:362-363` `PageHeader lanes={["human", "det"]}`;
    - `:367` the Master Data focus link;
    - `:687` `DeterministicBadge`.
  - `pages/BookShared.tsx`: `ccyAmount(v, ccy)`, and `BookAmount` at `:143`.
  - `ui.tsx`:
    - `Stat` `:95`;
    - `DataTable` `:866`;
    - `Tabs` `:1692`;
    - `RefusalNotice` `:2971`;
    - `Notice` `:3058`;
    - `Sparkline` `:3130`, where a null bucket is a gap;
    - `Progress` `:3570`. It turns null into 0 and clamps a negative to 0, so a widget never hands it a null or a negative value. It owns the bar width's inline style (`:3577-3578`, with its own `allow inline-style` reason), so a page that uses it writes no `style=` of its own.
    - `DataTable` `minimal` renders no toolbar (`:1136`). The CSV / Excel / Print buttons (`:1190-1192`) exist only on a full DataTable.
    - `GateButton` `:3970`:
      - `reason` is the BLOCKED reason, shown only when `allowed` is false.
      - `consequence` and `nextOwner` feed the confirm dialog. The lint `gate-consequence` warns when they are missing.
  - **The strict UI lint counts inline styles.**
    - `scripts/ui-contract-lint.mjs:1071-1077` counts every JSX `style={…}` attribute. `:1172-1178` fails a `.tsx` whose count is above its `scripts/inline-style-baseline.json` entry.
    - A NEW file's entry is 0, and the baseline is foundation-only ("never raise one").
    - CI runs `ui-contract-lint --strict` over the whole tree (`.github/workflows/ci.yml:113`).
    - So `DashboardDesigner.tsx` may carry NO `style=` at all.
    - The grid utilities that exist are `.grid` and `.cols-2` / `.cols-3` / `.cols-4` (`styles.css:276-285`). There is no 12-column placement class.
  - Pins:
    - `case-rules-selftest.mjs:113` (92 screens) and `:119-120` (modules 44);
    - `workbench-selftest.mjs:88` (wb-portfolio row), `:119` / `:121` / `:278` (89);
    - `workbench-selftest.mjs:195-221`, the `portfoliodashboard` action-drift block. It reads `ProtectedAction.java`, and its `:218-220` treasury pin is derived.
  - `Masters.tsx:188` `REPORT_DEFINITION`. `scripts/check_masters_catalogue.py:35-39` `AUTHORED_ONLY`.
- **Harness.**
  - `_knowledge_harness.py`:
    - `seed_actor` `:98`, `invalidate_rbac` `:106`;
    - `make_cp` `:128`, `make_deal` `:142`, `route_and_decide` `:182`;
    - `figures_of_record` `:199-219`;
    - `private_stack` `:269-280`, `main_with` `:283`.
  - `_ai_safety_harness.Stack`.
    - `:168-220`: `Stack(services, llm_env, label, per_service_env=None)` always boots a private config and pins every `*_SERVICE_URL`. Pass `{"HELIX_LLM_PROVIDER": "none"}` as `llm_env`.
    - It has NO per-service stop. The suite stops one service by terminating its process from `stack.procs`, a list of `(svc, Popen)` pairs, and restarts it with `stack._spawn(svc)` and `wait_health`. The harness is not edited.
  - The RBAC cache invalidate `POST /<svc>/api/governance/rbac/cache/invalidate` is ungated (`ActorRbacCacheController.java:36-41`). It drops the cache even while config is down, so the next read is the fail-closed 403.
  - **Gateway.**
    - Every `/portfolio/**` call not under EWS is the default `portfolio-service` route (`gateway-service/.../application.yml:138-143`, no metadata), bounded by `response-timeout` 120 s (`:19`).
    - Each portfolio read of config, counterparty, origination or workflow is bounded at 30 s: `PortfolioUpstreamClient` (`HTTP-CLIENT-INVENTORY.md:223`, `:225`, `:232`) and the report readers' `ReportSourceClient` (`:235-238`, `:240`). The RBAC directory reads at 3 s (`:165`).
  - Planting a master record: `e2e_cbs_writeback.py:476-485` (`plant_master`) and `:497` (approval re-runs the policy).
  - Fixtures to copy: `e2e_reporting_exports.py` §1 `:76-110` (INR and AED deals of two RMs), §4 `:271-284` and §5 `:286-300`. The browser hook is `:441-455`.

**Priority and cut lines.**
- **Tier 1 (must ship): items 1–9.** Items 1–4 are one unit. A gate that admits `DASHBOARD_DEFINITION` with no reader is harmless. A reader without the gate would trust a record nobody checked, so it never ships alone. If the screen (items 5, 6 and 8) runs long, the lane still ships it with KPI and TABLE only, and the policy refuses BAR (400 "BAR widgets are not built in this release").
- **Tier 2: item 10, LINE widgets.** It is cut whole. The policy's kind vocabulary is closed, so with item 10 cut a LINE widget is refused at the gate, at lint and at read. There is nothing to switch.
- **Tier 3: item 11, "Make a personal copy" of a shared dashboard.** UI only, on item 4's PUT. If cut, the button does not exist.

No tier turns anything ON. No dashboard ships. A shared dashboard is drawn only when a person authored it and a different person approved it, and only inside each reader's own scope.
- The master engine does NOT make sure of the person part for this type. A non-governed type needs only a named maker and a different named checker (`MasterDataService.java:67-79`, `:161-167`), so a declared SERVICE identity could submit or approve one.
- So portfolio checks it at read: item 2's `DASHBOARD_NOT_PERSON_APPROVED`.

### Items

1. **The structural policy, the gate and the catalogue.**
   - **New file:** `helix-common/src/main/java/com/helix/common/report/DashboardDefinitionPolicy.java`. It sits in the same package as `ReportSourceGate.java`; the class name is free at `cd91fc72`.
   - **Signatures:** `public static final String TYPE = "DASHBOARD_DEFINITION"`, `List<String> problems(String recordKey, Map<String, Object> payload)`, and `void validate(String masterType, String recordKey, Map<String, Object> payload)`. `validate` is a no-op for any other type, and otherwise throws 400 `DASHBOARD_DEFINITION_INVALID: <every problem, through HumanText.list>`.
   - **Payload, with closed keys at every level.** An unknown key is a problem that names its path.
     - `title`: plain text, 1–120 characters, no `<` or `>`.
     - `description`: optional, plain text, at most 500 characters.
     - `active`: optional boolean. `false` retires the record. A retired record is checked for shape only (as in `ReportScheduleValidator`), is listed nowhere and never runs.
     - `widgets`: 1–12 entries. Each has:
       - `id`: `[a-z0-9][a-z0-9-]{0,39}`, unique within the dashboard;
       - `kind`: `KPI` | `TABLE` | `BAR`, plus `LINE` only with item 10;
       - `title`: plain text, at most 120 characters;
       - `dataset`: `[A-Z][A-Z0-9_]{1,59}`;
       - `dimensions`, `measures` `[{field, agg, as}]`, `filters` `[{field, op, value}]`, `sort` `[{by, dir}]` and `limit`;
       - `position` `{row 0–23, col 0–11, width 1–12, height 1–6}`, with `col + width ≤ 12` and no two widgets overlapping.
   - **Vocabulary.**
     - `agg`: `SUM`, `COUNT`, `AVG`, `MIN`, `MAX`.
     - `op`: `EQ`, `NE`, `GT`, `GTE`, `LT`, `LTE`, `BETWEEN`, `IN`, `NOT_IN`.
       - This is the UNION of the engine's two lists, because the structural policy cannot see field types. The per-type rule is item 2's: NOT_IN only on a STRING / ENUM field, and GT … BETWEEN only on a number.
       - The lists are `ReportsController` `AGGREGATIONS` / `STRING_OPS` / `NUMBER_OPS` (`:38-42`) and `ReportEngine.java:217-218`. The handoff states that they must move together.
     - `as`: `[A-Za-z][A-Za-z0-9_]{0,39}`, unique within the widget and not a dimension's name.
     - `dir`: `ASC` / `DESC`. `by` must be a dimension or a measure alias.
     - Value shapes: `BETWEEN` takes exactly two scalars; `IN` / `NOT_IN` take 1–100 scalars; every other op takes one scalar. No value is a map.
   - **Kind shapes.**
     - KPI: no dimensions, exactly one measure, no sort and no limit.
     - TABLE: 0–4 dimensions, 1–6 measures, limit 1–200 (default 50).
     - BAR: exactly one dimension, exactly one measure, limit 1–30.
     - LINE (item 10): exactly one dimension, exactly one measure, `sort` exactly `[{by: <the dimension>, dir: ASC}]`, limit 1–60.
   - **Size:** the canonical JSON of the payload is at most 15000 characters, because the master column is 16000. **Record key:** `[a-z0-9][a-z0-9-]{0,59}`.
   - **Config hook.** One line goes in `MasterController.gate()` directly after the `REPORT_SCHEDULE` line (`:164`), together with its comment line: `com.helix.common.report.DashboardDefinitionPolicy.validate(masterType, recordKey, payload);`. It is not placed after `:173` (U3d's anchor).
   - **Catalogue.**
     - `Masters.tsx`: one entry directly after `:188` REPORT_DEFINITION: `{ key: "DASHBOARD_DEFINITION", label: "Shared dashboards", family: "AI & Reporting", note: … }`. The note names the payload, says that every widget runs as the reader, and says that a different person approves.
     - `check_masters_catalogue.py`: add `"DASHBOARD_DEFINITION"` to `AUTHORED_ONLY` with its reason (no seed, a bank authors every one), as the dict's FIRST entry: directly after `AUTHORED_ONLY = {` (`:35`), before `"AICAM_SECTION_MAP"` (`:36`). U4 lane b adds its entry after `:36` and U3 lane c before the closing `}` (`:39`), so the three hunks never share an anchor.
   - **Refusals:** 400 `DASHBOARD_DEFINITION_INVALID` (submit, bulk, approve). Maker = checker is 403, from the engine as it stands.

2. **The portfolio registry and the reference check.** New package `portfolio-service/src/main/java/com/helix/portfolio/dashboard/`.
   - **`DashboardRegistry`** reads `PortfolioUpstreamClient.getListOrThrow("config", "/api/masters/{t}", "DASHBOARD_DEFINITION")`, keeping only ACTIVE rows, in the shape `CbsEndpointRegistry.readStrict` reads.
     - An outage is 502 `DASHBOARD_REGISTRY_UNAVAILABLE: config-service <reason>` (through `UpstreamErrors.reason`), never an empty list.
     - Each key resolves to exactly one ACTIVE record that has no jurisdiction. If not, the record is HELD:
       - `DASHBOARD_RECORD_AMBIGUOUS`: two or more ACTIVE lines of one key, whatever their jurisdictions. This code wins.
       - `DASHBOARD_NOT_GLOBAL`: exactly one ACTIVE line, and it has a jurisdiction.
       - Both states can be reached through the ordinary API. The master engine accepts a jurisdiction on this type, because `requireGlobal` is not extended (D8). So both states are real, not only plants.
     - An `active: false` record is left out.
     - `DASHBOARD_NOT_PERSON_APPROVED`: the record's `maker` or `checker` (both on the master list's rows, `MasterRecord.java:66`, `:68`) is not a HUMAN principal kind (`ActorDirectory.principalKind`, a null kind included), or `ActorIdentity.same(maker, checker)`.
       - The engine's own comparison is `equalsIgnoreCase` on the raw names (`MasterDataService.java:166`). It neither looks at the kind nor canonicalises.
       - A record HELD this way is held whole, like any other.
     - The registry keeps no cache (D4).
   - **`DashboardReferences.problems(widget, DatasetRegistry)`** checks against the catalogue:
     - the dataset is known (`keys()`);
     - each dimension is a field with `dimension()`;
     - each measure field is a field with `measure()`, or `*` with COUNT. This is stricter than the engine, which accepts COUNT on any field. Stricter only refuses more, so every admitted widget still runs on `/reports/run`;
     - SUM / AVG / MIN / MAX only on NUMBER / INT;
     - each filter field exists, and its op is in the engine's list for the field's type:
       - NUMBER / INT: EQ, NE, GT, GTE, LT, LTE, BETWEEN, IN;
       - STRING / ENUM: EQ, NE, IN, NOT_IN.
       - So NOT_IN on a number is refused here. The engine refuses it on every run (`ReportEngine.java:217-218`), so a widget the dashboard admitted would otherwise answer 400 on every read;
     - the **one-currency binding**. For every money measure (`currencyField != null`) whose agg is not COUNT:
       - KPI, BAR and LINE need a filter `{field: <currencyField>, op: EQ, value: [A-Z]{3}}`. BAR and LINE refuse the currency field as their dimension, because bars of two currencies would share one scale.
       - TABLE is bound by that filter, or by the currency field among its dimensions (the engine's `PER_ROW`).
       - Anything else is `DASHBOARD_WIDGET_CURRENCY_UNBOUND`.
   - **Whole-dashboard check.** `check(record)` runs the helix-common `problems` and then every widget's references. Any problem HOLDS the whole dashboard: 409 `DASHBOARD_DEFINITION_INVALID`, naming every problem, and no widget is drawn (D7).

3. **The reader.** `dashboard/DashboardViewer` and `api/DashboardController` (`/api/dashboards`).
   - **Every endpoint:**
     - X-Actor is required (400 if absent, with no `defaultValue`).
     - The directory must be present (403 if not, as at `ReportScheduleController:40`).
     - `principalKind` must be HUMAN. Otherwise it is 403 `forbiddenAutonomy` naming the kind, reads included (D2).
       - A `null` kind (a fail-open outage) is refused too.
       - Copy `CbsDeliveryService.requirePerson` (`:1289-1301`); do not write a name rule.
       - This check runs BEFORE the action check. So a declared SERVICE principal, `powerbi.reader` included, is refused for its kind, whatever it holds.
     - Reads need `REPORT_RUN`; the lint door needs `REPORT_DEFINE`.
   - **`GET /api/dashboards`.** Returns `{scope, shared: {state: READ | NOT_STATED, reason?, items: [{key, title, version, state: ACTIVE | HELD, reason?}]}, personal: [...]}`.
     - It first resolves the reader's scope, failing closed. A 403 from the resolver is a 403. A 502 (an RM's own-book reads, `ReportScopeResolver.java:53-65`) is a 502 naming the owner. The list is never served without a scope.
     - A registry outage makes only the `shared` section NOT_STATED, with its reason.
   - **`GET /api/dashboards/shared/{key}`.** The record, strictly re-read and re-checked, with `readAs` (the reader) and `scope`. HELD is a 409 with its code; unknown is 404.
   - **`GET /api/dashboards/shared/{key}/widgets/{widgetId}?version=`** runs ONE widget. The UI runs each widget as its own request, so a slow owner delays only its own card and one failure is one card. Whether one widget's worst case fits the route's timeout is stated in D4. In this order:
     1. Re-read and re-check the record. If `version` is given and differs from the record's current version, answer 409 `DASHBOARD_DEFINITION_MOVED`.
     2. Build `ReadContext ctx = engine.context(reader)` and call `ctx.scope()` BEFORE any read, so a refused reader reads nothing.
        - A 403 from the resolver propagates.
        - A 502 from it (an owner the own-book scope reads is down) makes this widget `NOT_STATED`, with the resolver's message. No dataset row is read.
     3. If the dataset is unscoped (`registry.require(ds).scope() == null`) and `!scope.bankwide()`, the widget is `NOT_STATED`: "<DATASET> is read bank-wide only (report-dataset-bankwide); your scope is <kind>". No rows are read (D3).
     4. Otherwise run `engine.run(def, reader, ctx)`. `def` is the widget's `ReportDefinition`, titled `<dashboard title> · <widget title>`, so `REPORT_EXECUTED` names the dashboard and the READER.
        - Because step 2 resolved the scope, the result's `scope` and the audit's `scope` are the reader's kind even over an unscoped dataset (`ReportEngine.java:144-147`, `:159`).
        - `/reports/run` with the same definition states null and "UNSCOPED" there. The two answers are equal on `scope` for a scoped dataset only. The docs say so; the suite compares `scope` only for scoped datasets.
     5. A 502 (`ReportSourceClient`) or a 400 row cap from the engine makes the widget `NOT_STATED` with the engine's own message. It is never `rows: []` and never 0. Any other error propagates.
     - **Answer:** `{dashboardKey, dashboardVersion, widgetId, kind, state: STATED | NOT_STATED, reason?, result?: ReportResult, scope, readAs}`. `result` is the engine's `ReportResult`, verbatim.
   - **`POST /api/dashboards/widgets/preview {widget}`.** The designer's preview of one unsaved widget, under `REPORT_RUN`: the policy's widget rules and the references first (400 naming each), then steps 2–5 above.
   - **`POST /api/dashboards/definitions/validate {recordKey?, payload}`** (`REPORT_DEFINE`). Answers 200 `{valid: true, widgets: n}`, or 400 `DASHBOARD_DEFINITION_INVALID` naming every structural and reference problem. Nothing is stored.
   - **Never.** No endpoint runs a widget as the author or maker of a record. No endpoint takes an actor from the payload. No endpoint writes a master.

4. **Personal dashboards.**
   - **Entity** `dashboard/PersonalDashboard` with its repository. Columns:
     - `owner` (as given) and `owner_key`.
       - `owner_key` is `ActorIdentity.canonicalise(owner).toLowerCase(Locale.ROOT)`, used for the index and the lookup.
       - `same` (`:149`) compares with `equalsIgnoreCase`, which can differ from a ROOT lower-casing at a few Unicode letters. So every owner check ALSO requires `ActorIdentity.same(row.owner, reader)`. A row found by key whose owner `same` does not match is a 404;
     - `dashboard_key` (`[a-z0-9][a-z0-9-]{0,59}`);
     - `title`;
     - `definition` (`MapConverter`, length 16000, the same payload shape as item 1);
     - `definition_sha256`, `version`, `created_at` and `updated_at`.
   - **Migration** `portfolio-service/src/main/resources/db/migration/V1.620__u5e_personal_dashboards.sql`, a new table only, in the `V1.170` shape.
     - It has a unique index `uq_personal_dashboard_owner_key (owner_key, dashboard_key)` and an index on `owner_key`.
     - Its twin is `db/migration-postgres/V1.620__u5e_personal_dashboards.sql`, with the identical version and description: `bigint GENERATED BY DEFAULT AS IDENTITY`, `text`, `timestamp(6) with time zone`, index columns `NULLS FIRST`.
     - No existing table is touched, so no rows-present proof is required; the handoff says so.
   - **Endpoints.** All are person-only and need `REPORT_RUN`.
     - `GET /api/dashboards/personal`: the reader's own dashboards only.
     - `GET /api/dashboards/personal/{key}`: the owner only. Anyone else gets 404, never 403, so the key's existence does not leak. A stored definition that fails item 2's checks reads HELD with its problems; the owner fixes it by saving.
     - `GET /api/dashboards/personal/{key}/widgets/{widgetId}?version=`: as item 3, run as the owner (who is the reader).
     - `PUT /api/dashboards/personal/{key} {title, definition, baseVersion?}`:
       - validated as item 1 plus item 2 (400, nothing stored);
       - no `baseVersion` creates (409 `PERSONAL_DASHBOARD_EXISTS` if the key is held);
       - with one, the version must be current (409 `PERSONAL_DASHBOARD_MOVED`);
       - at most `helix.dashboards.personal.max-per-owner` per owner (`@Value` default 20; no `application.yml` edit; 409 `PERSONAL_DASHBOARD_LIMIT`).
     - `DELETE /api/dashboards/personal/{key}?version=`: owner only (404 otherwise); a stale version is 409.
   - **Lock.** `KeyedLock.register("personal-dashboard")`. `lock(NS, ownerKey)` is the FIRST statement of the save / delete transaction, then the read. This is the G1 rule; the per-owner cap is a check-then-act. The unique index answers a loser 409 on PostgreSQL. The handoff carries the `DEPLOYMENT-HA-DR.md` §4 row for the integrator.
   - **Audit:** `audit.human("PERSONAL_DASHBOARD_SAVED" | "PERSONAL_DASHBOARD_DELETED", "PersonalDashboard", <owner>/<key>, …)` with the version and `definition_sha256`, never the definition. Reads add no audit of their own; `REPORT_EXECUTED` is the engine's.

5. **The screen.** New `frontend/src/pages/DashboardDesigner.tsx`, key `dashboarddesigner`, label "Dashboard Designer". Its purpose (at most 140 characters): "Lay out widgets over the governed report datasets; each widget is read in your own scope."
   - **Header and tabs.**
     - One `PageHeader` with `lanes={["human", "det"]}`, as on Report Builder, and no context bar (a book screen).
     - `Tabs` for **Dashboards** and **Design**.
   - **Dashboards tab.**
     - A labelled `EntityPicker` "Dashboard", listing shared dashboards ("<title> · shared · v<n>") and the reader's personal ones.
     - A HELD dashboard renders ONE `RefusalNotice` with the server's reason and no widget. A NOT_STATED shared section renders one `Notice warn` with its reason.
     - **The grid, with NO inline style in the page.**
       - `--strict` fails a new `.tsx` with any `style=` (see "The strict UI lint counts inline styles"), and the lane cannot raise the baseline.
       - Widgets are grouped by `position.row`, rows in ascending order. Each row is one `.grid` (`.cols-2` / `.cols-3` / `.cols-4` for 2, 3 or 4 widgets; 5 or more wrap into rows of four), with its widgets in ascending `position.col`.
       - `width` and `height` are validated and stored, but Tier 1 does not draw them. A 12-column placement needs a foundation primitive in `ui.tsx` that owns the data-driven geometry, as `Progress` owns its bar width. The handoff records that as a foundation follow-up (D17).
       - `.grid` is logical, so right to left mirrors it.
     - Each widget is a `Card` with `right={<DeterministicBadge label="DETERMINISTIC" />}` (as `ReportBuilder.tsx:685-687`). It has a line "Read as <reader> · scope <kind>" and the result's `sources`.
   - **Widget rendering.** Every value is the `ReportResult`'s own. No browser sum, sort, rounding of an aggregate or currency guess (UI-CONTRACT 8.6).
     - **KPI:** `Stat` in `StatGrid`. A money value goes through `ccyAmount(v, currencies[alias])` (BookShared). A null value reads "Not stated", with its reason as the title (the engine's warning, or "no row in your scope states an amount").
     - **BAR:** one row per result row, in the result's order: label, the value printed, and `Progress value={v} max={max of the stated values}`.
       - A null value prints "Not stated" and draws NO bar.
       - A widget with any negative value renders as its TABLE, with `Notice` "A bar cannot draw a negative value; shown as a table".
       - The bound currency is stated once, in the card's head.
     - **TABLE:** a full `DataTable`, never `minimal`. A minimal table has no toolbar, so it has no CSV / Excel / Print (`ui.tsx:1136`, `:1190-1192`), and the CLAUDE.md rule is that every DataTable exports. It uses the `ReportBuilder.tsx:316-318` rule ("Not stated", never 0 or blank, on screen and in every export) and the `:327-328` currency notes, re-implemented in the page. `ReportBuilder.tsx` is not edited.
     - **NOT_STATED:** one `Notice warn` with the reason. Never an empty chart.
   - **Design tab.**
     - The datasets come from `reports.datasets()`: fields, roles, `currencyField` and `scoped`.
     - Each widget's kind, dataset, dimensions, measures (agg + alias), filters, sort, limit and position are `Field` / `Select` inputs. Labels go through `term()`, via `Field`.
     - When a money measure is chosen, the currency becomes a required input.
     - **Preview** runs `dashboards.preview`.
     - **Save to my dashboards** runs `PUT` through `useAction`. **Delete** uses `useConfirm`; never `window.confirm`.
     - **Propose as shared** runs the lint door, then `masters.submit("DASHBOARD_DEFINITION", {recordKey, payload}, actor)` (as `ReportBuilder.tsx:169`). It is a `GateButton`:
       - `consequence` reads "This submits the dashboard for approval; nothing is shared until it is approved".
       - `nextOwner` reads "A different person approves it on Master Data".
       - `allowed` is false, with a `reason`, only for a client-side precondition: no record key, or a lint answer not yet 200. Never a guess at the reader's roles; the server's 403 is rendered as a `RefusalNotice`.
       - It is followed by the Master Data focus link (`type:DASHBOARD_DEFINITION`).
   - **Contract rules.** No raw JSON (no `JSON.stringify` on screen; the definition is never shown as text). No `style=` in the page (the strict lint). No new CSS (a missing utility goes in the handoff as a foundation follow-up). No chart library (D13). New texts stay English, with no `ar:` namespace (D15).
   - **`api.ts`:** a new `dashboards` block directly after the `reports` block (`:2688-2694`). It holds the types `DashboardWidget`, `DashboardDefinition`, `DashboardList` and `WidgetRun`, and the calls `list`, `shared`, `sharedWidget`, `personal`, `personalOne`, `personalWidget`, `savePersonal`, `deletePersonal`, `preview` and `validate`.

6. **Navigation, scope and pins.**
   - **Registry.**
     - `screens.ts`: `S("dashboarddesigner", "Dashboard Designer", "Reports & Operations", GROUP_CONFIG, "book", …)` directly after `reportbuilder` (`:306`), with a comment in the `:326-328` shape. It sits in GROUP_CONFIG because a GROUP_PORTFOLIO role without `report-run` would meet only a 403.
     - `screen-loaders.ts`: `dashboarddesigner: () => import("./pages/DashboardDesigner"),` directly after `:78`.
     - `workbenches.ts:118`: `T("dashboarddesigner")` LAST, after `T("portfoliodashboard")`, so the first-tab alias does not move.
     - `case-stages.ts:162`: `dashboarddesigner: "modules",`.
   - **`role-scope.ts` FALLBACK.** `"dashboarddesigner"` becomes an ITEM of exactly the role-scoped entries whose role holds `REPORT_RUN` as shipped: RM `:121`, RM_HEAD `:122`, CREDIT_OPS `:126`, CREDIT_OFFICER `:133` and CREDIT_COMMITTEE `:134`. A one-sentence comment goes after `:106`. CREDIT_HEAD, PORTFOLIO_OPS and RISK_OFFICER are unmapped and see all; the CRO, BOARD_COMMITTEE and ADMIN see all. A see-all identity without `report-run` gets ONE `RefusalNotice` naming it, never an empty page.
   - **Pins.** Exactly these; the integrator recomputes them after the merge, because U4d adds a screen too.
     - `case-rules-selftest.mjs:113`: 92 becomes 93; `:119-120`: modules 44 becomes 45 (`"7,13,8,8,7,3,45,2"`).
     - `workbench-selftest.mjs:88`: the wb-portfolio row gains `"dashboarddesigner"` at its end.
     - `workbench-selftest.mjs:119` / `:121`: 89 becomes 90; the text at `:278` ("the 89 tabs") becomes 90.
     - `frontend/e2e/fixtures/nav-baseline.json` (read by `ui_contract_sweep.mjs` M1 and `case_nav.mjs`): the next numbered entry at the end of `deltas._about` (`:10`), stating that Dashboard Designer joins the roles that hold `REPORT_RUN` as shipped, and `"dashboarddesigner"` in the `add` list of every persona whose sidebar now shows it. Expected: rm.user, credit.officer, credit.committee, credit.ops, demo.user, cro, policy.officer; take the final list from a run of `ui_contract_sweep.mjs` (M1) against the branch's build, never from this list. Without it M1 fails for every identity that sees the screen.
     - A new block after `:221` (the close of the `:195-221` block), in its shape, reads `REPORT_RUN`'s roles from `ProtectedAction.java`. It fails when the FALLBACK grant and the server's set drift apart, and asserts that treasury ops and portfolio do NOT see `dashboarddesigner`.
     - The `:218-220` treasury pin then filters out both `portfoliodashboard` and `dashboarddesigner`.
   - **Selftests:** `npm run case:selftest`, `workbench:selftest`, `screens:selftest`, `i18n:selftest` (it only REPORTS an unpinned label; add no `ar:` text) and `nomenclature:selftest`.
   - **Sweep:** `frontend/e2e/ui_contract_sweep.mjs` against Vite on the branch's build; M1 passes for every persona with the `nav-baseline.json` deltas above.

7. **The API suite** `scripts/e2e_dashboard_designer.py`, on `_knowledge_harness` (`main_with`). Part A uses the shared stack through the gateway; Part B uses a private `_ai_safety_harness.Stack` with provider `none`. Each section prints `== N. … ==`.
   - **§0 Identities:**
     - `dash.author.<SUF>` (PORTFOLIO_OPS: report-define and bank-wide);
     - `dash.checker.<SUF>` (a named person);
     - `dash.rm2.<SUF>` (RM);
     - `dash.analyst.<SUF>` (ANALYST: no report-run, no scope);
     - `dash.svc.<SUF>` (an RM role, declared `principalKind: SERVICE`). `seed_actor` sends roles only, so the suite submits this ACTOR_ROLE itself, with `payload.principalKind: "SERVICE"`, and approves it as `seed_actor` does;
     - `dash.owner.<SUF>` (RM, the personal dashboards' owner) and `Dash.Owner.<SUF>` (RM, the same key in another letter case: §8);
     - and `powerbi.reader`. Then `invalidate_rbac`.
   - **§1 Fixtures.** As `e2e_reporting_exports` §1: an INR 40,000,000 deal of `rm.user`, rated and decided; an INR 25,000,000 deal of rm2; an AED 3,000,000 application on the first counterparty. `before = figures_of_record(ref)` for each, plus `GET /portfolio/api/portfolio/exposures` and each booked exposure's `/ecl/history`.
   - **§2 The gate.** Each of these is a 400 `DASHBOARD_DEFINITION_INVALID` naming its rule, never queued (`/api/masters/queue/pending` unchanged), at submit AND through bulk:
     - an unknown key at each level;
     - 13 widgets, and 0 widgets;
     - a duplicate widget id;
     - a KPI with a dimension; a BAR with two measures; a TABLE with 7 measures;
     - `agg: MEDIAN`, `op: LIKE`, BETWEEN with one value, IN with a map;
     - a title with `<`;
     - two overlapping positions, and `col + width = 13`;
     - a payload over 15000 characters;
     - a bad record key;
     - a LINE widget (while item 10 is not built).
     Then a good record: maker = checker is 403, and `dash.checker` approves it ACTIVE.
   - **§3 The lint door.** Each of these is a 400 naming it:
     - an unknown dataset or field;
     - a measure on a dimension-only field;
     - SUM on a STRING;
     - GT on a STRING field;
     - NOT_IN on a NUMBER field (`requestedAmount NOT_IN [1]`), which the engine refuses on every run;
     - sort by a non-column;
     - a KPI SUM of `requestedAmount` with no currency filter (`DASHBOARD_WIDGET_CURRENCY_UNBOUND`);
     - a BAR with `currency` as its dimension;
     - a TABLE over money with neither binding.
     The same definitions are 400 at preview and at personal save, and nothing is stored. A valid definition is 200. No X-Actor is 400; rm2 (no report-define) is 403; `dash.svc` is 403.
   - **§4 Read as the reader** ("extend when U3b lands").
     - The approved dashboard has:
       - KPI: PIPELINE SUM `requestedAmount`, `currency EQ INR`, `applicationReference IN [ref1, ref2, ref_aed]`;
       - BAR: PIPELINE COUNT by `status`, with the same `applicationReference IN` filter;
       - TABLE: PIPELINE SUM `requestedAmount` by `currency` (PER_ROW), with the same filter;
       - TABLE: DECISIONS COUNT by `outcome`, with the same filter.
       - Every widget filters to the suite's own refs. Otherwise a widget reads the whole shared book: the comparison would hold only while nothing else on the stack moved, and the figures below could not be stated.
     - Over `READERS = [dash.author (BANKWIDE), dash.rm2 (OWN_BOOK)]`, each widget's `result` equals, canonically, `POST /portfolio/api/reports/run` by THAT reader with the widget's definition: columns, rows, totals, currencies, warnings and scope. All four datasets are scoped, so `scope` is comparable (item 3, step 4).
     - rm2's rows hold ref2, and neither ref1 nor the AED ref. The author's hold all three.
     - The KPI is 65,000,000 INR for the author (ref1's 40,000,000 plus ref2's 25,000,000; the AED application is filtered out by `currency EQ INR`). It is 25,000,000 INR for rm2.
     - `readAs` is the reader. The portfolio audit's `REPORT_EXECUTED` events for these runs name the reader, never `dash.author`, for rm2's views.
     - When U3b merges, the integrator appends U3b's unit reader to `READERS`. The section's checks are real for both kinds now.
   - **§5 Never widens.**
     - A widget over EXPOSURE_BOOK (unscoped) is STATED for the author. Its `result` equals `/reports/run` on every key but `scope`: BANKWIDE here, null there (item 3, step 4). For rm2 it is NOT_STATED, with the reason naming report-dataset-bankwide, and carries no `result`. No `REPORT_EXECUTED` over EXPOSURE_BOOK names rm2: nothing was run.
     - The analyst is 403 on every dashboard read, and no `REPORT_EXECUTED` names the analyst.
     - No X-Actor is 400.
     - `dash.svc` is 403 naming its SERVICE kind. It holds RM, so `REPORT_RUN` would admit it; only the kind check refuses it.
     - `powerbi.reader` (declared SERVICE) is 403 for its kind on a GET read. It is 403 `READ_ONLY_PRINCIPAL` on a PUT, a DELETE, the preview and the lint POST (`ReadOnlyPrincipalGuard`, before the controller).
   - **§6 One currency.**
     - The PER_ROW table states, for the author, INR 65,000,000 and AED 3,000,000 in separate cells, with `currencies` `PER_ROW`. For rm2 it states INR 25,000,000 alone.
     - No path lets an unbound money aggregate reach a dashboard: §3 refuses it at lint, preview and save, and §10 HOLDS it at read.
   - **§7 Version pin.**
     - A new version of the shared record is approved.
     - A widget run with `?version=<old>` is 409 `DASHBOARD_DEFINITION_MOVED`; the current version is 200.
     - The list and GET state the new version.
   - **§8 Personal dashboards.**
     - Create (v1); read by the owner; read by rm2 is 404; the list shows only the owner's.
     - **A case variant of the owner.** `rolesFor` matches the record key exactly, so an unseeded case variant is a 403 at `REPORT_RUN`, not an ownership test.
       - §0 seeds an RM identity whose key differs from the owner's only in letter case (`Dash.Owner.<SUF>` beside `dash.owner.<SUF>`, the owner being an RM).
       - It reads the owner's list: one person under `ActorIdentity.same`, the platform's identity rule (D10).
       - Its create of the owner's key is 409 EXISTS.
     - A stale `baseVersion` is 409 MOVED. No `baseVersion` on an existing key is 409 EXISTS.
     - The 21st create is 409 LIMIT, and the suite deletes its probe dashboards afterwards.
     - Two concurrent creates of one key (threads): exactly one 200, one 409, never a 500, one row.
     - Delete by another person is 404. Delete by the owner is 200, with the `PERSONAL_DASHBOARD_DELETED` audit (HUMAN).
     - A personal widget run equals `/reports/run` as the owner. `dash.svc` PUT is 403.
   - **§9 Nothing of record moves.**
     - `figures_of_record` for every fixture deal, the exposures list and each ECL history: byte-identical with `before`.
     - The `DASHBOARD_DEFINITION` versions are unchanged across every read, preview and widget run.
     - No application status moved.
   - **Part B, on a private stack**: `Stack(["counterparty", "origination", "decision", "workflow", "portfolio", "gateway"], {"HELIX_LLM_PROVIDER": "none"}, "dash")`, which brings its own config. Then `H.set_gateway(stack.url("gateway"))`, and §0's identities are seeded again there.
     - **§10 Held at read.**
       - **Planted by SQL** in the private `config.db` only (`e2e_cbs_writeback.py:476-485`). The gate would refuse these, so they can exist only through a store that bypassed it:
         - an ACTIVE record with a structural fault;
         - one with a renamed field (a reference fault).
       - **Made through the ordinary submit + approve,** because the engine admits them (D8):
         - a key approved only under jurisdiction `IN-RBI` (`DASHBOARD_NOT_GLOBAL`);
         - a key approved globally AND under `IN-RBI` (`DASHBOARD_RECORD_AMBIGUOUS`);
         - a record submitted by `dash.svc` (declared SERVICE) and approved by `dash.checker` (`DASHBOARD_NOT_PERSON_APPROVED`).
       - Each is a 409 with its code on GET and on every widget run, and HELD with its reason in the list, with no `REPORT_EXECUTED` written.
       - A PENDING_APPROVAL record whose payload is broken after submit is refused 400 at approve, and stays PENDING_APPROVAL.
     - **§11 Outages.**
       - **Stopping one service.** `Stack` has no per-service stop. Terminate the service's process from `stack.procs` and wait for it. Afterwards restart it with `stack._spawn(svc)` and `wait_health`, and assert it is healthy before the next case.
       - With private origination stopped:
         - For the BANKWIDE author, the PIPELINE widget is NOT_STATED with the upstream's reason (never `rows: []`, never 0), and a TASKS_SLA widget on the same dashboard is still STATED.
         - For rm2, every widget is NOT_STATED naming the own-book scope's origination read (item 3, step 2), and the list is 502. Nothing is ever served without a scope.
       - With private config stopped, the list's `shared` section is NOT_STATED and GET shared is 502 `DASHBOARD_REGISTRY_UNAVAILABLE`.
       - After `invalidate_rbac` with config down, every dashboard read is refused (fail closed), never served unscoped.
   - **Registration and the browser hook.**
     - In `run_regression.py`, directly after `("e2e_reporting_exports", …)` (`:300`), before `("e2e_arabic_rtl", …)`, with a one-line description.
     - With `HELIX_DASHBOARD_UI=1` the suite also runs item 8's two parts, in the `e2e_reporting_exports.py:441-455` shape.
     - `e2e_lifecycle_rekyc` stays LAST.

8. **The browser suite** `frontend/e2e/dashboard_designer_ui.mjs`.
   - **Stack-free part,** on its own fixtures; `stackfree_common.mjs` is not edited. The fixtures are: one dashboard with a KPI, a BAR holding a null bar, a TABLE and a NOT_STATED widget; a HELD dashboard; a scope of OWN_BOOK. It asserts:
     - one `.page-header`, and `document.title` "Dashboard Designer · Helix";
     - no raw JSON on screen;
     - the null cell reads "Not stated", with no `.progress` drawn for it and never a "0";
     - each bar's inline width equals value / max of the stated values (to one decimal);
     - the currency code is stated beside every money figure;
     - the NOT_STATED card shows its reason;
     - the HELD dashboard shows exactly one refusal notice and no widget card;
     - "scope OWN_BOOK" is stated;
     - the TABLE widget's DataTable offers its CSV / Excel / Print exports (it is never `minimal`);
     - widgets of one `position.row` share one `.grid` row, in `col` order, and `DashboardDesigner.tsx` has no `style=` (the suite reads the source with `inlineStyleCount` from `ui-contract-lint.mjs`).
   - **`--stack` part:**
     - build a KPI and a BAR on PIPELINE, preview them, save to my dashboards, and reload the page: the dashboard is still there;
     - Propose as shared lands a PENDING record on Master Data;
     - as rm2, open the suite's shared dashboard: the scope reads OWN_BOOK, and the deal of `rm.user` is absent from every widget.
   - Run `node scripts/ui-contract-lint.mjs --strict` on the new page, plus `npm run rtl:selftest` and `npm run i18n:selftest`.

9. **Docs.**
   - **New `docs/DASHBOARD-DESIGNER.md`:** the payload, the one-currency binding, "runs as the reader", the endpoints, every refusal code, and what is not built (LINE if cut, schedules, audiences).
   - **`docs/FEATURE-COVERAGE.md`:** one row directly after the MIS row (`:185`).
   - **`docs/UI-CONTRACT.md`:** a new rule 8.7 "Charts" after 8.6 (before the `---` at `:306`):
     - a chart's values are the API's, in its order;
     - a null value is "Not stated" and draws no mark;
     - a chart never draws a negative value with a bar it cannot draw;
     - one unit per scale, stated;
     - only `Progress` / `Sparkline`, no chart library.
   - **The handoff.** It states the `HTTP-CLIENT-INVENTORY.md` result ("no new client").

10. **(Tier 2) LINE widgets.**
    - The policy admits `LINE` with its shape (item 1).
    - The reference check requires the sort to be the dimension ASC.
    - The screen draws `Sparkline values={the measure column in result order}`. A null value is a gap, and the label carries the first and last dimension values.
    - Suite: §2 drops "LINE is refused" and adds the LINE shape refusals; §4 adds a LINE widget compared with `/reports/run`; the browser suite asserts that a null bucket breaks the line.

11. **(Tier 3) Make a personal copy.** A button on a shared dashboard opens Design prefilled with the record's payload (the server's, read through GET shared) and saves through item 4's PUT under a new key. Its suite case checks that the copy's widgets run as the owner and that the shared record is unchanged.

**Suites.** `scripts/e2e_dashboard_designer.py` and `frontend/e2e/dashboard_designer_ui.mjs`. `browser_smoke.mjs` and `ui_contract_sweep.mjs` cover the new screen through the registry, and are not edited.

**Shared files: lane e's anchors** (verbatim at `<cut>`; see "Coordination" in the common brief).
- `config-service/.../api/MasterController.java`: one line plus its comment, directly after `:164` (`if (reportSchedules != null) reportSchedules.validate(…)`). Never after `:173`, which is U3d's.
- `frontend/src/pages/Masters.tsx`: one entry directly after `:188` REPORT_DEFINITION. U3c holds `:93` / `:109`; U3d holds `:171-172`.
- `scripts/check_masters_catalogue.py`: one dict entry directly after `AUTHORED_ONLY = {` (`:35`), before `"AICAM_SECTION_MAP"` (`:36`). U4b is after `:36`; U3c is before the closing `}` (`:39`).
- `frontend/src/api.ts`: a new block after `export const reports` (`:2688-2694`).
- `frontend/src/screens.ts`: after `:306`. `frontend/src/screen-loaders.ts`: after `:78`. `frontend/src/workbenches.ts:118`: the last tab. `frontend/src/case-stages.ts:162`.
- `frontend/src/role-scope.ts`: `:106` (comment), `:121`, `:122`, `:126`, `:133`, `:134` (one item each).
- `frontend/scripts/case-rules-selftest.mjs`: `:113`, `:119-120`.
- `frontend/scripts/workbench-selftest.mjs`: `:88`, `:119`, `:121`, `:218-220`, `:278`, and a new block after `:221`.
- `scripts/run_regression.py`: after `:300`.
- `docs/FEATURE-COVERAGE.md`: after `:185`. `docs/UI-CONTRACT.md`: after 8.6, before `:306`.

**New files:** listed in the coedits file (`u5-brief-e.coedits.json`).

**Do NOT edit:**
- Every file in `portfolio-service/.../reports/`. That is U3b's ground: the readers, `ReportScopeResolver.java`, `ScopeRule.java`, `ReportScope.java`, `DatasetSpec.java`, `ReportEngine.java`, `ReportSourceClient.java`, `ReportDefinitionClient.java`.
- `api/ReportsController.java`.
- `client/PortfolioUpstreamClient.java`. Call `getListOrThrow` only; U3c adds a method after `:449-458`.
- `MasterDataService.java`, `MasterSeeder.java`, `ReportingSeeder.java`.
- Every `application.yml`.
- `ProtectedAction.java` (no new action).
- `pages/ReportBuilder.tsx`, `pages/BookShared.tsx` (import only), `ui.tsx`, `studio.css`, `styles.css`.
- `stackfree_common.mjs`, `browser_smoke.mjs`, `e2e_smoke.py`, `_knowledge_harness.py`, `_ai_safety_harness.py`.
- `ui-translation-ar.json`, `i18n-pinned-labels.json`.
- `DEPLOYMENT-HA-DR.md`, `HTTP-CLIENT-INVENTORY.md`, CLAUDE.md and `.github/workflows`.
- The content-guard files.
- U2 lane d's ground (`config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md`, the PAN_VERIFY / CKYC domains), and every U3 / U4 lane's claims.

**Mutation proofs.** Each is run on a throwaway stack and reverted; the handoff states the case that failed.
- M1: run the widget with `engine.context(<record maker>)`. §4 fails: rm2 sees ref1.
- M2: drop the unscoped-dataset rule. §5 fails.
- M3: skip the read-time re-check. §10 fails.
- M4: drop the currency binding in `DashboardReferences`. §3 and §10 fail.
- M5: drop the owner check on the personal GET. §8 fails (404 expected).
- M6: remove the `gate()` line. §2 fails.
- M7: run the engine before the unscoped-dataset rule, or resolve the scope only inside the read. §5 fails: rm2's EXPOSURE_BOOK widget writes a `REPORT_EXECUTED`, or answers STATED. (The analyst is refused at `REPORT_RUN` before any scope step, so the analyst case cannot catch this.)
- M8: drop the KeyedLock and the unique index. §8's concurrency case fails (two rows or a 500).
- M9: render a null BAR value through `Progress`. The browser suite's null check fails.
- M10: admit NOT_IN on a NUMBER field in `DashboardReferences`. §3's NOT_IN case fails, a 200 where a 400 is expected.
- M11: drop the `DASHBOARD_NOT_PERSON_APPROVED` read check. §10's SERVICE-authored record is drawn.
- M12: render the TABLE widget as `DataTable minimal`. The browser suite's export check fails.

**Decisions taken (conservative defaults).**
- D1 **No seed.** No `DASHBOARD_DEFINITION` ships, so `@Order(61)` stays unused. Nothing is shown until a person authors a dashboard and another approves it.
- D2 **Person-only, reads included.** Every dashboard endpoint refuses a non-HUMAN principal kind (403). A service reads datasets through `/datasets/{key}/rows`, never through a dashboard. Viewing needs `REPORT_RUN` and a resolved scope, exactly as `/reports/run` and the resolver require.
- D3 **Unscoped datasets are bank-wide only on a dashboard.** This follows the `/rows` rule (`ReportsController.java:240-245`) and is stricter than today's `/reports/run`, which lets any REPORT_RUN holder aggregate an unscoped legacy dataset (Q3). For any other reader the widget is NOT_STATED, and nothing is read.
- D4 **One request per widget, no server cache, no auto-refresh.** One owner outage is one card, and there is no per-instance cache for the F4 bus to keep in step. At most 12 widgets.
  - **The timeout chain is stated, not assumed.** A widget run goes through the gateway's `portfolio-service` route (`gateway-service/.../application.yml:138-143`), which carries no `metadata` and so has the 120 s default (`:19`). The portfolio clients on this path read with a 30 s timeout (`HTTP-CLIENT-INVENTORY.md:223`, `:235-240`), the RBAC directory with 3 s (`:165`). An own-book reader's worst case is: the registry read (30 s), the RBAC read (3 s), the scope's counterparty and origination reads (2 × 30 s) and the dataset's own owner read (30 s), about 123 s. That is above 120 s, so the gateway could time out before portfolio answers NOT_STATED.
  - The lane edits no `application.yml`. The handoff states the measured chain and, if the worst case stays above the route's bound, proposes that the widget-run path go on a `-long` route. That proposal is the integrator's call (`e2e_http_timeouts` is then re-run).
- D5 **Inline widget queries only.** No widget references a `REPORT_DEFINITION`: no cross-master read and no second resolution path.
- D6 **The structural check runs at the gate; the reference check runs in portfolio** (lint, preview, save and every read). The no-new-client rule means config cannot read the dataset catalogue at approve (Q2).
- D7 **Held as a whole.** A read-time problem holds the whole dashboard. It is never partly drawn, and a drawn subset could mislead.
- D8 **One global record.** A jurisdiction or a second ACTIVE line HOLDS it at read. `MasterDataService.requireGlobal` is not edited (common brief); the integrator may add it (Q1).
- D9 **The binding rule** is the one in item 2. BAR, LINE and KPI are single-currency; a TABLE may be PER_ROW.
- D10 **Personal dashboards** live in portfolio. The key is `owner_key = ActorIdentity.canonicalise(owner).toLowerCase(Locale.ROOT)`, and every owner check is `ActorIdentity.same(row.owner, reader)`. So a case or spacing variant of the owner (a seeded `Dash.Owner`) is the same owner.
  - They are read only by their owner (404 otherwise).
  - They are capped at 20.
  - Delete is a hard delete, audited with the definition's sha256.
- D11 **No `PersonalDataCatalog` declaration.** The table holds staff identity and definitions, not borrower data, as config holds `REPORT_DEFINITION`. The handoff says so (Q6).
- D12 **Kinds** KPI, TABLE and BAR in Tier 1; LINE only with item 10.
- D13 **No chart library and no new CSS.** `Progress` and `Sparkline` are the existing primitives.
- D14 **No new ProtectedAction.** `REPORT_RUN` reads and saves personal dashboards; `REPORT_DEFINE` lints. Approval is the master engine's maker ≠ checker.
- D15 **English only.** No `ar:` namespace (U2f precedent).
- D16 **The version pin.** `?version=` on a widget run, 409 when moved, so a page never mixes two versions of one dashboard.
- D17 **No inline style; width and height are validated, not drawn.** The strict UI lint counts every JSX `style={…}`, and a new file's baseline is 0 (`ui-contract-lint.mjs:1071-1077`, `:1172-1178`; CI `ci.yml:113`). So the grid is the existing `.grid` / `.cols-2/3/4` classes (`styles.css:276-285`), one per `position.row`, ordered by `col`. The only inline style drawn is inside `Progress` itself (`ui.tsx:3577-3578`). A `DashboardGrid` primitive that honours width and height is a foundation follow-up, outside this lane.
- D18 **A shared dashboard is drawn only when people made it.** The master engine does not check principal kind for a non-governed type, and its maker ≠ checker test is `equalsIgnoreCase` (`MasterDataService.java:67-79`, `:161-167`). So portfolio checks at read that both the maker and the checker are HUMAN (a null kind is refused too) and that `ActorIdentity.same(maker, checker)` is false. Otherwise the record is HELD as `DASHBOARD_NOT_PERSON_APPROVED`. `MasterDataService` is not edited (Q1).

**Open questions** (for the owner; the defaults above apply until answered).
- Q1 Should `DASHBOARD_DEFINITION` makers and checkers be limited to `REPORT_DEFINE` holders, and the type made global in the engine? Both need a `MasterDataService` edit. Default: any named maker, a different named checker; global enforced at read. Authoring confers no access, so this is a governance choice, not a leak. Today the engine also admits a SERVICE maker or checker for this type and compares the two with `equalsIgnoreCase`. Until Q1 is answered, D18's read-time check holds such a record.
- Q2 May config check references at approval, through a config-to-portfolio read (a new named client)? Default: no; a reference fault is HELD at read and caught at lint.
- Q3 Should `/reports/run` itself refuse an unscoped legacy dataset to a reader who is not bank-wide? This is existing behaviour and out of this lane's scope. Default: unchanged.
- Q4 Should a shared dashboard name an audience (roles) for listing? Default: listed to every reader with `REPORT_RUN` and a scope.
- Q5 Should dashboards be a `REPORT_SCHEDULE` target? Default: no; a follow-up with its own suite.
- Q6 Should a departed person's personal dashboards be retained or swept? Default: kept; no sweep.

**Cut lines.** These are the tier list above.
- Items 1–4 are one unit. If the screen runs long, item 5 ships KPI and TABLE only, and the policy refuses BAR.
- Item 10 cut → LINE is refused everywhere. Item 11 cut → there is no copy button.

**Risks.**
- **Migration order.** `out-of-order` is false. `V1.620` must not be applied anywhere before U3b's `V1.470`–`479` (expected unused) and U3c's conditional `V1.480`. So this lane merges after them, and the integrator confirms both portfolio lines' highest version at the merge.
- **Nav pins.** U4d (user administration) changes the SAME count lines (`case-rules-selftest.mjs:113`, `:119-120`; `workbench-selftest.mjs:119`, `:121`, `:278`) from the cut's value to the cut's value plus one, the same `nav-baseline.json` `deltas._about` line and the same persona `add` lists. Git merges two identical changes silently, so a clean merge is one short. The integrator recomputes every count from the merged registry, concatenates the numbered `_about` entries (U4d's, then this lane's as the next number), unions the `add` lists, then runs the selftests and M1. No other U5 lane adds a screen.
- **Line edits in shared lists.** `check_masters_catalogue.py` `AUTHORED_ONLY` (this lane after `:35`, U4b after `:36`, U3c before `:39`) and `MasterController.gate()` (this lane after `:164`; U3d after `:173`; U4a and U4c after `:135`, U4b after `:137`). Each of this lane's edits is one line at a distinct anchor.
- **U3b changes the engine's public API.** If U3b changes a signature this lane calls (`context`, `run(def, actor, ctx)`, `ReadContext(...)`, `ReportScope.bankwide()`), the integrator adapts `portfolio/dashboard/`, never U3b's code.
- **Load.** Each widget re-reads its dataset from its owners. A 12-widget dashboard over PIPELINE makes 12 fan-out reads. The handoff states the timing measured on the suite's dashboard.
- **The vocabulary is copied.** The agg / op lists in the policy duplicate `ReportsController`'s (`:39-42`), and the per-type op rule duplicates the engine's (`ReportEngine.java:217-218`). A new engine operator needs both; the handoff names the pair.
- **The gateway timeout chain** (D4). An own-book reader's worst case is about 123 s against the route's 120 s. Until the integrator moves the path to a `-long` route, a slow owner can show a gateway timeout where NOT_STATED was meant.
- **U3b's scope note reaches widgets.** U3b adds `sc.note()` warnings after `resolvedScope` (`ReportEngine.java:143-160`). Because a widget calls `ctx.scope()` before the run, the note reaches every widget's warnings, scoped and unscoped datasets alike. §4's comparison with `/reports/run` compares warnings only for scoped datasets.
- **Scope differs from `/reports/run` for unscoped datasets.** `/reports/run` reports `scope` null and audits `UNSCOPED` when nothing resolved the scope (`ReportEngine.java:144-147`). A widget resolves it first, so it reports the reader's kind. The suite compares `scope` only on scoped datasets, and the handoff states the difference.
- **Filter values may name a counterparty.** A personal dashboard's filter can hold a counterparty reference or name. D11 declares nothing in `PersonalDataCatalog`, since the table holds staff definitions. If the owner wants such filters treated as personal data, that is Q6's follow-up.

**Proposed CLAUDE.md text.** One new bullet after U3 lane b's new bullet ("A unit scope reads the deals booked…"), which itself follows "Report datasets read owners, within the reader's scope, in one currency". If U3b's bullet is not in at the merge, it goes directly after the Report-datasets bullet:
> - **A dashboard runs every widget as its reader** (U5e, portfolio `dashboard/`, V1.620). A shared dashboard is a maker-checker `DASHBOARD_DEFINITION` (helix-common `report/DashboardDefinitionPolicy` in `gate()`, plus portfolio's reference check at lint, save and every read; a failing record is HELD whole, 409 `DASHBOARD_DEFINITION_INVALID`; it is drawn only when a person made it and a different person approved it, `DASHBOARD_NOT_PERSON_APPROVED` otherwise). A personal one is the owner's alone (404 otherwise). Each widget is ONE request: the reader's scope is resolved before any read, the engine runs as the reader, an unscoped dataset answers only a bank-wide reader, and an owner outage is that widget's NOT_STATED, never zero rows. A money measure is bound to one currency (`DASHBOARD_WIDGET_CURRENCY_UNBOUND`); a null draws no mark. The page draws no inline style (the `.grid` classes; strict lint). Never run a widget as its author. `e2e_dashboard_designer`, `dashboard_designer_ui`.

**Verification notes.**
- `mvn -DskipTests clean package`, because helix-common is touched. Check the deployed jar with the CLAUDE.md recipe for `com/helix/common/report/DashboardDefinitionPolicy.class`.
- `python3 scripts/check_migration_parity.py`, `python3 scripts/check_masters_catalogue.py`, `python3 scripts/check_http_client_timeouts.py` (no new construction) and `python3 scripts/check_client_content.py`.
- `npm run build`, the selftests in item 6, `ui-contract-lint --strict` on the new page, `rtl:selftest`, and `ui_contract_sweep.mjs` (M1 with the `nav-baseline.json` deltas).
- `python3 scripts/e2e_dashboard_designer.py`, with `HELIX_DASHBOARD_UI=1` and Vite on :5173 for the browser part. Also `e2e_reporting_exports` and `e2e_org_rollups` (unchanged), then the full regression against the reference green count the session prompt gives.

**Verification notes (adversarial pass, against `/home/user/CPS-LOS-base` at cd91fc72).**
- **Anchors re-opened and confirmed:**
  - `MasterController.gate()` `:103`, with its REPORT_SCHEDULE line `:163-164` and calls from submit `:226`, bulk `:240` and approve `:263` (the approve call runs only for a PENDING_APPROVAL record whose checker is not its maker, `:259`);
  - `MasterDataService` `:67-79` and `:158-167`;
  - `ReportEngine` `:39-48`, `:54-57`, `:114-160` and `:217-218`;
  - `ReadContext` `:16`, `:25`, `:40`; `ReportScopeResolver` `:31-65`; `ReportsController` `:38-42`, `:65-101`, `:123-213`, `:222-272`;
  - `ProtectedAction` `:59-74`; `ActorDirectory` `:122-141`, `:210`, `:238`, `:302`; `ActorIdentity` `:66`, `:149-152`; `ReadOnlyPrincipalGuard` `:38`, `:58-64`; `CbsDeliveryService.requirePerson` `:1289-1301`;
  - the gateway `application.yml` `:19` and `:138-143`, and `HTTP-CLIENT-INVENTORY.md` `:165`, `:223-240`;
  - `ui.tsx` `Progress` `:3570-3578`, `DataTable` `:1136` and `:1190-1192`, `GateButton` `:3970`, `Sparkline` `:3130`; `ui-contract-lint.mjs` `:1071-1077` and `:1172-1178`; `ci.yml:113`; `styles.css:276-285`;
  - every frontend registry and pin line in "Shared files", `api.ts:2675-2694`, `check_masters_catalogue.py:35-39`, `Masters.tsx:188`, `run_regression.py:300`, `e2e_reporting_exports.py` §1 / §4 / §5 / `:441-455`, `e2e_cbs_writeback.py:476-485`;
  - the `_ai_safety_harness.Stack` signature `:168-220`, the `_knowledge_harness` helpers and `ActorRbacCacheController.java:36-41`;
  - no `/api/dashboards` route exists in portfolio (the dashboard there is `/api/portfolio/dashboard`).
- **Fixed in this pass:**
  - NOT_IN on a number would have passed the policy and then failed every run. Ops are now per type (item 2), with a §3 case and M10.
  - §4's KPI expectation was wrong, and the widgets read the whole shared book. Every widget now filters to the three fixture deals: 65,000,000 INR for the author, 25,000,000 INR for rm2.
  - The scope and audit difference from `/reports/run` for unscoped datasets was unstated. It is now in item 3 step 4, in §4 / §5 and in Risks.
  - Inline grid styles would fail the strict lint and CI. The page now uses `.grid` / `.cols-N` (D17).
  - A `minimal` DataTable has no exports, which contradicted the browser check. TABLE is now never minimal (M12).
  - The case-variant owner test was impossible, because `rolesFor` matches exactly. It now uses a seeded `Dash.Owner`, `owner_key` lower-cased and `ActorIdentity.same` (D10).
  - A null principal kind was admitted, and powerbi.reader's refusal reason was misstated. Both are fixed (item 3, §5).
  - The engine does not person-check this type, and its maker ≠ checker test is `equalsIgnoreCase`. A read-time `DASHBOARD_NOT_PERSON_APPROVED` hold is added (D18, §10, M11).
  - The status name is PENDING_APPROVAL. The not-global and ambiguous cases are made through the API, not planted.
  - `Stack` has no per-service stop; §11 now says how one service is stopped and restarted.
  - An own-book reader under an origination outage gets every widget NOT_STATED, and the list is 502.
  - The GateButton props were used the wrong way round.
  - The gateway timeout claim was false (about 123 s against 120 s). D4 now states the chain, and the handoff proposes a `-long` route.
  - M7 now names the case that catches it, rm2's unscoped widget. The analyst is refused before any scope step.
  - Inventory and controller line references are corrected.
- **Residual risks:**
  - the gateway chain until the integrator decides on a `-long` route;
  - U3b's scope note in widget warnings;
  - SERVICE-authored records are admitted by the engine and held only at read (Q1);
  - the nav-pin double count with U4d at the merge;
  - widths and heights are validated but not drawn until a foundation grid primitive exists.
