# U2 lane b: deployment defaults (roadmap M7)

Branch `claude/ubi-u2-b-deployment-defaults`, cut from `0c88bf44` (`product/base`, code identical to `3633ce64`).
Each India literal in the scope of `docs/handoff/u2-brief-b.md` is now a `helix.deployment.*` property. Its unset
value is exactly the literal it replaced, and limit-service's FX base is fixed per store. The operator's reference is
`docs/DEPLOYMENT-DEFAULTS.md`.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| The holder | helix-common `deployment/DeploymentDefaults` | Five keys, each with its shipped value: `jurisdiction` `IN-RBI`, `base-currency` `INR`, `currency-by-jurisdiction` `IN=INR,AE=AED`, `currency-by-country` `IN=INR,AE=AED,US=USD,GB=GBP,UK=GBP,SG=SGD`, `capital-due-diligence-jurisdictions` `IN-RBI` (`NONE` = the empty list). The reads are `jurisdiction()`, `baseCurrency()`, `presentationCurrencyFor(j, country)` and `capitalDueDiligenceRequired(j)`. It is bound once per JVM. The `SHIPPED_*` constants are defined here only. |
| Boot validation | helix-common `DeploymentDefaultsEnvironmentPostProcessor` (`spring.factories`) | Adds the shipped values as the LAST property source, so every real source wins. Every effective value is validated: an invalid one refuses to boot `DEPLOYMENT_DEFAULT_INVALID: <key> <why> (<where set>)`. Any other `helix.deployment.*` name, in any source, refuses `DEPLOYMENT_DEFAULT_UNKNOWN`. A name counts as known only where Spring would bind it to a key (the review fix, §5). |
| Deployment-defaults read | helix-common `DeploymentDefaultsController` | `GET /<svc>/api/platform/deployment-defaults` on every service returns `{service, values:[{key, value, shipped, source: SHIPPED_DEFAULT\|SET}]}`. It is read-only, holds nothing personal and carries no origin text. |
| Converted sites (one line each, fully qualified, no import hunk) | portfolio `PortfolioController` (3 `defaultValue`s), decision `DecisionController.doaLadder`, `NotingService`, `CompanyIntelService:524`, copilot `CopilotService` (2), counterparty `CrmObligorPullService`, `CounterpartyService.defaultCurrencyFor` (body only), risk `RiskService` (2) and `RarocCaseService` (dd rule), portfolio `BookCurrencyPolicy:47` | A `defaultValue` reads `"${helix.deployment.jurisdiction}"`; every other site makes a static call. No constructor changed. springdoc still states `default: IN-RBI` for the four parameters. |
| FX base per store | limit `V2.410__u2b_fx_store_base.sql` (both lines), `FxStoreBase`, `FxStoreBaseRepository`, `FxStoreBaseGuard` | One record of the base a store was built in. The migration backfills `INR / PRE_EXISTING` when any of the nine base-figure tables holds a row. The guard runs after Flyway and before the server listens and the seed, in one transaction with `KeyedLock("fx-table","all")` first. It records `FIRST_BOOT` on an empty store, and refuses `FX_BASE_MISMATCH` (both bases, the record's source, where the property was set), `FX_BASE_UNRECORDED` and `FX_BASE_RECORD_AMBIGUOUS`. |
| FX base users | `FxService` (`BASE` deleted; `base()`), `LimitService`, `LimitCancellationService`, `UtilisationService`, `EodService`, `ExposureNormService` (its `BASE` uses only), `RarocSourceClient` javadoc | Under a non-shipped base, the seed is `{<base>: 1.0}` alone, and a currency with no rate in force is 409 `FX_RATE_NOT_IN_FORCE: <ccy>`, naming the maker-checker proposal as the remedy. Under `INR`, behaviour is byte-identical, the 1.0 fallback included (§6, §8). |
| FX base read | limit `EodController` `GET /api/limits/eod/fx/base` | Returns `{configuredBase, recordedBase, source, recordedAt}`. The guard is injected by setter, so the constructor is unchanged. |
| Suite | `scripts/e2e_deployment_defaults.py`, registered after `e2e_fx_persistence` | Sections: A static · G0 probe deal · B shared stack unset · C invalid / unknown values · D FX guard · E rows present · F private stack with every key set · G the private runs left the shared stack untouched. Two env knobs exist for the mutation proofs only: `HELIX_DD_SECTIONS` and `HELIX_DD_JAR_ROOT`. |
| Doc | `docs/DEPLOYMENT-DEFAULTS.md` | One row per key (env spelling, shipped value, sites, properties that win), validation, "same values on every service", the FX store base, and the sites not converted by decision. |

## 2. Commits

- `e253426` U2 lane b: helix.deployment.* defaults and the FX base fixed per store
- `1cc5fed` U2 lane b: e2e_deployment_defaults (static, shared stack, invalid keys, FX guard)
- `198bcb6` U2 lane b: the full suite (rows present, private stack), its regression entry, docs/DEPLOYMENT-DEFAULTS.md
- `c033e6b` U2 lane b: review fixes — the unknown-key check follows Spring's binding; section G states its scope
- the DEPLOYMENT-DEFAULTS.md binding note, then this handoff (the last commit)

No `product/base` fix commit was named by the integrator, and none was merged.

## 3. Migrations

- limit-service `V2.410__u2b_fx_store_base` on BOTH lines: `db/migration` (SQLite) and `db/migration-postgres` (the twin: `bigint` identity, `text`, `timestamptz`). Both are above the floor `V2.270`. `check_migration_parity.py` passes.
- Unused and therefore lost: limit `V2.411`–`V2.419`, and `410`–`419` on every other service. The seeder order 39 is unused: lane b seeds nothing.
- The migration creates a NEW table and inserts at most one row, reading nine existing tables without changing them. The rows-present proof is section E: a seeded store with `fx_store_base` and its history row dropped is backfilled `INR / PRE_EXISTING` with the six rates byte-identical.

## 4. Verification

- **The lane suite:** `e2e_deployment_defaults` **158 passed, 0 failed (146 s)** on the final code, on a fresh stack after a clean build. That is under `run_suite`'s 900 s budget.
- **Full regression** (fresh `HELIX_DATA_DIR`, after `mvn -DskipTests clean package`, `run-all.sh`, `run_regression.py` alone): **242 suites, 19,425 assertions passed, 0 failed** (4,413 s, 2026-12-24, source `df2f6f21deef`; report `regression-reports/20261224T003046.md`). Against the reference 241 / 19,267 this is exactly one more suite and 158 more assertions — `e2e_deployment_defaults`'s own 158; every reference suite passed unchanged, `e2e_channel_intake_safeguards` and `e2e_postgres_profile` included, no rerun needed.
- **Static guards**, all pass on the final code:
  - `check_migration_parity.py` OK
  - `check_http_client_timeouts.py` OK
  - `check_pinned_supply_chain.py` OK (14 files)
  - `airgap_check.py` 22 checks, 0 failed
  - `gen_http_client_inventory.py --check` up to date
- **Client-name check:** `git diff --name-only 0c88bf44 | xargs git grep -nwI -e <pattern>` and `git log --format=%B 0c88bf44..HEAD | grep -nw` find zero hits for each deny pattern.
- **Frontend:** no frontend file changed, so the frontend checks were not run.
- **Mutation proofs.** Each mutation was built in a separate worktree. The suite's matching section was then run against that worktree's jars, and the mutation was restored and rebuilt. Each one fails the suite:

| Guard | Line reverted | Suite result | Failing checks |
|---|---|---|---|
| FX base mismatch | `FxStoreBaseGuard`: `if (!configured.equals(r.getBaseCurrency())) {` → `if (false) {` | D: 49 passed, 2 failed | "restarted unset over the AED store: refuses to boot"; "the refusal is FX_BASE_MISMATCH naming both bases" |
| Value validation | post-processor: the `DEPLOYMENT_DEFAULT_INVALID` throw → `return;` | C: 42 passed, 14 failed | every invalid-value case on limit and copilot ("base 'inr' (env): refuses to boot", "base 'XX1' (-D) …", …) |
| Non-shipped seed | `FxService`: `seed = shippedBase() ? SEED : Map.of(base(), 1.0)` → `seed = SEED` | D: 48 passed, 3 failed | "base AED seeds {AED: 1.0} only, no invented cross rate"; "an INR root on the AED store is 409 FX_RATE_NOT_IN_FORCE"; "the refused root wrote no node" |
| Backfill | V2.410: `DELETE FROM fx_store_base;` appended after the backfill | E: 40 passed, 3 failed | "an unset boot over the pre-V2.410 store comes up"; "the migration backfilled INR / PRE_EXISTING with no time"; "an AED boot over the backfilled INR store refuses FX_BASE_MISMATCH" |
| Unknown key | post-processor: `refuseUnknown(environment);` deleted | C: 50 passed, 6 failed | the misspelt `HELIX_DEPLOYMENT_BASE_CURRANCY`, `-DHELIX_DEPLOYMENT_BASE_CURRENCY` and `helix.deployment.base.currency` cases |
| No invented rate | `FxService.rate`: `if (r.isPresent() \|\| shippedBase())` → `if (true)` | D: 49 passed, 2 failed | "an INR root on the AED store is 409 FX_RATE_NOT_IN_FORCE"; "the refused root wrote no node" |
| Portfolio default | `PortfolioController:131`: back to `defaultValue = "IN-RBI"` | F: 79 passed, 2 failed | "private concentration: the no-parameter read answers AE-CBUAE"; "… equals its explicit AE-CBUAE form" |
| Copilot default | `CopilotService:736`: back to `up.concentration("IN-RBI")` | F: 80 passed, 1 failed | "copilot's portfolio answer asked for concentration?jurisdiction=AE-CBUAE" |

  The first backfill mutation was too weak and survived (43 passed, 0 failed). It appended `AND 1 = 0` to the last `EXISTS`, which by operator precedence disables only the `department_limits` term. The stronger mutation above is caught.
  - The surviving run shows a real limit of section E: a store whose ONLY rows are in a non-FX base-figure table is not exercised. Every real store holds `fx_rates`, because the seed writes them on every boot, so this is recorded rather than added.
  - A first run of the validation mutation outlasted the 900 s budget, because every invalid boot came up healthy and was waited out. The suite now stops a boot that comes up healthy at once.

- **The "run unchanged" list** (`e2e_fx_persistence`, `e2e_currency`, `e2e_book_currency`, `e2e_doa_matrix_validation`, `e2e_concentration`, `e2e_copilot_broad`, `e2e_crm_obligor`, `e2e_notings`, `e2e_company_intelligence`, `e2e_capital_facilities`, `e2e_raroc_standalone`, `e2e_india_rbi`, `e2e_postgres_profile`) all ran inside the full regression, unedited. Their results are part of the regression line above.

## 5. Independent review

A two-lens review (backend and tests) ran, and each lens had an adversarial verifier.

| Finding | Verdict | What was done |
|---|---|---|
| **F1** — the unknown-key check matched a name with every separator removed, so it accepted spellings Spring never binds: `-DHELIX_DEPLOYMENT_BASE_CURRENCY=AED` as a system property, `helix.deployment.base.currency`, `helix.deployment-base-currency`. Each booted silently on the shipped value, and on a fresh store that recorded INR for good. | CONFIRMED | Fixed. `binds()` accepts a name only if it equals the key as a `ConfigurationPropertyName` (canonical or adapted), or is the `HELIX_DEPLOYMENT_<KEY>` spelling and appears in the system environment. Section C adds two of the spellings (both refuse UNKNOWN). A positive control checks that `-Dhelix.deployment.jurisdiction=AE-CBUAE` boots and reads SET. Checked by hand: `-Dhelix.deployment.baseCurrency=AED` binds and reads SET. |
| **G-cannot-fail** — section G compares the shared stack with itself around private runs that never touch it. The probe deal is never routed or booked, so it has no ECL, exposure or routing of record. | CONFIRMED | G is retitled and documented as a leak check: "the private runs left the shared stack untouched". The unset deployment's byte-identity with the cut is the full regression, as the brief says. Booking the probe deal needs full CAD; that is recorded in §6. |
| bookcurrency-no-runtime: only the static check guards `BookCurrencyPolicy:47` | REFUTED (hardening, not a defect) | Not changed. The site is reached only with the reporting currency set blank or malformed, and the brief asks for no runtime check of it. |
| usd-refresh-409-any: "refreshing USD is 409" checks the status only | REFUTED | The brief's check as written. The seed mutation it describes is caught by the `{AED: 1.0}` check, as the table in §4 shows. |
| log-substring-whole-log: the "names both bases" check searches the whole log | REFUTED | Each boot has its own log, and nothing else in a refused boot's log names those bases or keys. |
| strip-time-deep: read-time keys are stripped at every depth | REFUTED | No data-bearing nested `asOf` / `evaluatedAt` / `computedAt` exists in the snapshotted reads. |
| missing-validation-rules: some validator rules have no case | REFUTED (hardening) | Section C covers every case the brief lists. |
| not-in-force-read-path: FX_RATE_NOT_IN_FORCE is shown on the root write only | REFUTED | The refusal is in `FxService.rate()`, which every converting path calls, the Validation API included. |
| backfill-only-fx_rates: section E proves the backfill on `fx_rates` only | REFUTED (but see §4) | The SQL and the guard list all nine tables. §4's mutation record states the untested shape. |

## 6. Decisions taken

- **Conservative defaults.** Every shipped value is the literal it replaced, so an unset deployment is byte-identical. An explicit request value always wins: a `jurisdiction` parameter, a counterparty's `presentationCurrency`, a CRM record's jurisdiction, a noting payload's jurisdiction.
- **Existing service properties win and are not rerouted.** No `application.yml` was edited. The consequence: a deployment that sets the base to AED still reports the book in INR until it also sets `HELIX_PORTFOLIO_REPORTING_CURRENCY`. With an AED base and no INR rate in force, those INR book figures read `FX_UNAVAILABLE` (Not stated), never a guess. This is stated in `DEPLOYMENT-DEFAULTS.md`.
- **The INR 1.0 fallback is kept under the shipped base.** `FxService.rate` still answers 1.0 for an unlisted currency when the base is INR, to stay byte-identical. It is a pre-existing defect (§8). Under any other base it is refused.
- **A typo refuses to boot.** An unknown `helix.deployment.*` name refuses rather than warns, because the base recorded on a store's first boot is fixed for good. "Unknown" follows Spring's binding exactly (§5).
- **No boot-time check against config-service's jurisdiction profiles.** A boot makes no network call. An unknown but well-formed jurisdiction behaves like the same explicit request does today.
- **A non-shipped base seeds only itself.** There is no invented cross rate: every other first rate goes through the existing maker-checker proposal.
- **springdoc is byte-identical.** `/v3/api-docs` states `default: IN-RBI` for the four converted parameters (checked on the live stack). No output that is not byte-identical was found.
- **Section G's scope** is the leak check (§5). The probe deal has no ECL or booked exposure, because booking needs a full CAD. Its routing read is the exposure-norms preview.
- **The deployment-defaults read is unauthenticated, read-only and carries no origin text**, because an origin can name a file path. It sits beside `ApiUsageController`, as the brief places it.

## 7. What was cut, and what must follow

- **Nothing in lane b's list was cut.** The sites the brief leaves unconverted are listed in `DEPLOYMENT-DEFAULTS.md` "Sites not converted, by decision"; each is a follow-up for its owning lane.
- **The frontend follow-up.** `money(v, ccy = "INR")`, `DOA_DEFAULT_JURISDICTION_CCY` and the `en-IN` locale should read `GET /api/platform/deployment-defaults`. That is a frontend lane's work; this lane does not edit the frontend.
- **U1 interactions**, for the integrator after the U1 merge:
  - **U1 a's `e2e_base_posture` / `config/base-posture/`.** Lane b seeds no in-force record, so it adds no `config/base-posture/in-force.d` file. If the base-posture check reads the effective deployment defaults, it can read them from `GET /api/platform/deployment-defaults` (every key `SHIPPED_DEFAULT` on the shipped stack).
  - **U1 a's `check_client_content.py`.** This branch has zero hits under the deny patterns.
  - **U1 f's `homeBranchCode`** in `CounterpartyService.create`. Lane b edited only the body of `defaultCurrencyFor` (`:305-318`), so the two hunks are disjoint.
  - **U1 e's `CompanyIntelService.java`.** Only the literal at `:524` changed, fully qualified, with no import.
- **`requireGlobal`.** Not needed: lane b adds no master.
- **A possible hardening, not required.** Section C could cover the validator rules the brief does not list (a dd-list entry `IN_RBI`, a country key `IND`, a map value `inr`, `NONE` accepted). Section E could cover a store whose only rows are outside `fx_rates`.

## 8. Open questions for the owner

1. **The INR 1.0 fallback.** Should limit-service keep answering 1.0 for a currency with no rate in force under the shipped INR base? That is today's behaviour, kept here byte-identical. Or should it refuse `FX_RATE_NOT_IN_FORCE`, as it now does under every other base? Refusing would change outputs for any deal in an unlisted currency.
2. **The reporting currency.** Should `helix.portfolio.reporting-currency` default to `helix.deployment.base-currency` once an `application.yml` may be edited? Today an AED deployment must set both.
3. **Boot-time jurisdiction check.** Should a boot refuse a well-formed jurisdiction that config-service holds no profile for? That would make a boot depend on config-service being up.

## 9. Proposed text for the files the integrator edits

**CLAUDE.md**: one bullet, to go directly after the bullet that starts "**Book money is stated in ONE currency with a basis.**":

> - **A deployment default is a `helix.deployment.*` property whose unset value is the shipped literal; the FX base is
>   fixed per store** (U2 lane b, helix-common `deployment/`, limit V2.410, `docs/DEPLOYMENT-DEFAULTS.md`). Five keys:
>   `jurisdiction` (`IN-RBI`), `base-currency` (`INR`), `currency-by-jurisdiction`, `currency-by-country`,
>   `capital-due-diligence-jurisdictions`; read only through `DeploymentDefaults` (a `defaultValue` uses
>   `"${helix.deployment.jurisdiction}"`), never a new India literal in code. An invalid value refuses to boot
>   `DEPLOYMENT_DEFAULT_INVALID`, any other `helix.deployment.*` name (one Spring would not bind included)
>   `DEPLOYMENT_DEFAULT_UNKNOWN`; a NEW key is added to the holder first. Existing service properties win
>   (`helix.portfolio.reporting-currency` still INR under an AED base). Every service of a deployment carries the same
>   values (`GET /<svc>/api/platform/deployment-defaults`). limit-service records its store's base on the first boot
>   (`FxStoreBaseGuard`, `KeyedLock("fx-table","all")`; a pre-existing store is backfilled INR / PRE_EXISTING) and
>   refuses another (`FX_BASE_MISMATCH`, `_UNRECORDED`, `_RECORD_AMBIGUOUS`); a non-shipped base seeds only itself and
>   refuses an unrated currency 409 `FX_RATE_NOT_IN_FORCE` (under INR the 1.0 fallback is unchanged).
>   `GET /limits/api/limits/eod/fx/base`. `e2e_deployment_defaults`.

**`docs/DEPLOYMENT-HA-DR.md` §4**: one row in the lock table, directly after the row
`| FX proposal approve / reject | limit `FxService` | `fx-proposal`, then the table lock `fx-table` |`:

> | FX store base record / check at boot (U2 lane b; `fx_store_base`) | limit `FxStoreBaseGuard` | the table lock `fx-table` (`all`), first statement of the guard's transaction: two instances booting an empty store record one FIRST_BOOT base, the second checks its own against it; a second row refuses `FX_BASE_RECORD_AMBIGUOUS` |

**`requireGlobal`**: none (lane b adds no master).

## 10. Round 2 — integration review (U2)

The integration review of this lane (nine findings, one medium) was fixed in the `u2fx-b` worktree, uncommitted, under
the owner's decisions. Line numbers are in the round-2 tree.

### Per finding

- **b-gov-1 (medium): the due-diligence rule belongs to the regime's pack.** The deployment list stays the SHIPPED
  fallback, and the pack decides when it states the rule.
  - `helix-common/.../deployment/CapitalDueDiligenceRule.java` (new): `KEY` `due_diligence_required`, `problems`
    (:61), `resolve` (:76), `Source` PACK / DEPLOYMENT_DEFAULT, trace keys `dueDiligenceRuleSource` /
    `dueDiligenceRuleValue`.
  - `config-service/.../ConfigService.java:290` runs `problems` at draft (400) and `:742` at sign-off (409, in
    `signoffRefusals`, beside the Islamic capital schema).
  - `risk-service/.../CapitalEngine.java:41` `dueDiligenceRule(capPack, jurisdiction)` is the one reader. A pack in force
    stating a non-boolean is 409 `CAPITAL_DUE_DILIGENCE_RULE_UNREADABLE`, never guessed. `compute` / `computeAggregate`
    take the resolution, and `putDueDiligenceRule` (:319) ADDS the two keys to both traces (:107, :296). No existing
    key changes, and `dueDiligenceRequired` still states the effective rule.
  - Callers: `RiskService.java:1052` (single + aggregate), `:1174` (per-facility pricing) and
    `RarocCaseService.java:263`. A RAROC case's `capitalTrace` is the engine's trace, so it carries the keys too.
  - `DeploymentDefaults.java:111` now says the list is the fallback; `:119` adds `capitalDueDiligenceJurisdictionsText()`
    (the trace value under DEPLOYMENT_DEFAULT).
  - `helix-common/.../deployment/DeploymentDefaultsAudit.java` (new): a CommandLineRunner (lowest precedence, after
    `StartupSerialiser`). When any key is SET, it stamps ONE `audit.engine("DEPLOYMENT_DEFAULTS_BOUND", "Deployment",
    "defaults", …)` per boot of each service, whose detail names every SET key and value. With nothing set it writes
    nothing. A failed write fails the boot.
  - Documented in `docs/DEPLOYMENT-DEFAULTS.md`: the table row and the new section "The due-diligence rule: the regime's
    pack first, the deployment list as fallback" (the trail event is under "Every service of one deployment carries
    the same values").
  - Suite `scripts/e2e_deployment_defaults.py` (all of its round-2 additions are listed under "Suite" below).
- **b-ops-1: docs only.** `docs/DEPLOYMENT-DEFAULTS.md` "Pre-flight, before the first traffic":
  - compare `GET /<svc>/api/platform/deployment-defaults` across the nine services and every instance;
  - check `GET /limits/api/limits/eod/fx/base` (`recordedBase` = `configuredBase` = the intended base);
  - check the reporting currency separately (Q2).
  - No compose change. The HA-DR §8 row is proposed below.
- **b-conc-1: one row by a database guarantee.** V2.410 is amended on BOTH lines; it is not applied anywhere yet.
  - `limit-service/src/main/resources/db/migration/V2.410__u2b_fx_store_base.sql:11-12`: `singleton integer default
    1 not null` plus `CREATE UNIQUE INDEX uq_fx_store_base_singleton on fx_store_base (singleton)`, before the backfill.
  - `db/migration-postgres/V2.410__u2b_fx_store_base.sql:15,18`: the same column, with the index column `NULLS FIRST`.
  - The column is `integer` on both lines rather than the review's `bigint`, to match the mapped Java `int`, as
    `cbs_deliveries.attempts` already does.
  - `FxStoreBase.java:48` maps it (always 1). The guard and its `KeyedLock` are kept, and so is
    `FX_BASE_RECORD_AMBIGUOUS` for a store found with two rows.
  - Documented in the FX section of `DEPLOYMENT-DEFAULTS.md`.
- **b-corr-1: blank and padded currencies.** `limit-service/.../FxService.java:199-216`. Only under a non-shipped
  base, a blank currency is refused 409 `FX_CURRENCY_NOT_STATED` (one sentence, naming the base, nothing written), and a
  currency is trimmed before the lookup (`strip().toUpperCase(Locale.ROOT)`). The shipped INR branch is byte-identical.
  Documented in the FX section, with two section D cases.
- **b-ops-2: the Kubernetes service-link hazard, docs only.** `DEPLOYMENT-DEFAULTS.md` "Validation at boot": do not
  name a Service `helix-deployment-*`, or set `enableServiceLinks: false`. There is no code exclusion, for the
  verifier's reason that it would let a real misspelling with that suffix through.
- **b-test-1: section D asserts what was created**, as the verifier corrected it:
  - the root keeps the REQUEST currency INR, with sanctioned 1,000,000 and `baseAmount` 44,000;
  - `GET /api/limits/view?cif=DD-ROOT-<sfx>` states `baseCurrency` AED, `totalSanctionedBase` 44,000, and the node INR
    with base 44,000.
  - The build-from-deal root (`LimitService` `root.setCurrency(FxService.base())`) is NOT exercised under a non-shipped
    base. It is guarded only by section A's static check that `FxService.BASE` is gone (follow-up below).
- **b-test-2: skipped.** The verifier REFUTED it: every refusal is in the post-processor, and each "refuses" check is
  paired with a log check.
- **b-doc-1:** `DEPLOYMENT-DEFAULTS.md` "Every service of one deployment carries the same values" now says:
  - each service's `environment:` in `docker-compose.yml` (nine places; there is no shared block), each ECS task
    definition and every instance;
  - an unset value is passed through with no value, never `${…:-}` (which refuses as blank);
  - it points to the pre-flight.
  - If the integrator adds an `x-deployment-defaults` anchor, that paragraph should name it.
- **b-doc-2:** `portfolio-service/.../client/RarocSourceClient.java:354-356` now reads "The base is limit-service's
  `FxService.base()` (`helix.deployment.base-currency`, INR as shipped, fixed per store)".

### Suite (`scripts/e2e_deployment_defaults.py`)

- **A, static:**
  - the rule, engine, config gates, audit runner and both V2.410 lines (:293-314);
  - the reads-holder check also accepts `CapitalEngine.dueDiligenceRule(`.
- **B, shipped stack:**
  - the RAROC trace states DEPLOYMENT_DEFAULT / `IN-RBI` (:423);
  - each of the nine services has no `DEPLOYMENT_DEFAULTS_BOUND` (:438).
- **D, the AED limit store:**
  - the FIRST_BOOT row is the one row with singleton 1 (:510);
  - the root, base amount and tree view (:541-552);
  - a blank-currency UTILISE is 409 `FX_CURRENCY_NOT_STATED` naming AED, with no utilisation row (:560-563);
  - a validate with `' INR'` converts at 0.044 (:568);
  - one bound event naming only `base-currency=AED` after the first boot, and two after the AED restart (:572, :591).
- **E, the backfill and the guard:**
  - the backfilled row's columns include `singleton` = 1 (:615);
  - a second row is refused by the unique index (`sqlite3.IntegrityError`, :636);
  - the guard's `FX_BASE_RECORD_AMBIGUOUS` is reached through a row planted with singleton 2 (:644).
- **F, the private stack with every key set:**
  - every service states one bound event naming exactly the four SET keys (:725);
  - capital names DEPLOYMENT_DEFAULT / `AE-CBUAE` (:814);
  - `section_f_pack` (:846) covers the pack itself:
    - a draft stating `'yes'` is 400, and nothing is drafted;
    - a stored draft planted `'yes'` is 409 at sign-off, and nothing is activated;
    - dual-signed packs stating `true` on IN-RBI (off the private list) and `false` on AE-CBUAE (on it) decide both
      ways. The capital and RAROC traces read PACK, and the uplift is applied or 0.
- **G0, the shared probe deal:** its capital trace states DEPLOYMENT_DEFAULT / `IN-RBI`, required (:955).
- `scripts/run_regression.py:280`: the description mentions the round-2 coverage. The timeout is unchanged.

### Open questions: the defaults applied

All three use the review's recommended default, which is conservative and needs no new feature. No code changed for
any of them.

- **Q1:** the INR 1.0 fallback is kept, byte-identical. Follow-ups: a WARN line when the INR fallback is hit, and a
  separate change that refuses it under INR, with its own regression.
- **Q2:** the reporting currency stays independent. The pre-flight lists it as its own check.
- **Q3:** there is no boot-time jurisdiction check, so boots stay network-free. Follow-up: a read-only warning check.

### Proposed text for the integrator

**CLAUDE.md**: the §9 bullet, with two changes.

1. Replace the five-keys sentence's tail so that it reads:

   > … `capital-due-diligence-jurisdictions` (the FALLBACK only: a CAPITAL_SA pack in force stating the optional
   > boolean `due_diligence_required` decides, validated at draft 400 / sign-off 409, read by
   > `CapitalEngine.dueDiligenceRule`; the capital trace and a RAROC case's `capitalTrace` add
   > `dueDiligenceRuleSource` PACK / DEPLOYMENT_DEFAULT and `dueDiligenceRuleValue`; a non-boolean in force is 409
   > `CAPITAL_DUE_DILIGENCE_RULE_UNREADABLE`) …

2. After "Every service of a deployment carries the same values (`GET /<svc>/api/platform/deployment-defaults`)", add:

   > ; when any key is SET, each boot of each service stamps ONE `DEPLOYMENT_DEFAULTS_BOUND` (engine, subject
   > `Deployment/defaults`) naming every SET key and value — nothing is written when none is set. `fx_store_base` holds
   > one row by its `singleton` unique index too; under a non-shipped base a blank currency is 409
   > `FX_CURRENCY_NOT_STATED`, and a padded one is trimmed.

Keep the review's note that the planned `helix.deployment.profile` / `HELIX_DEPLOYMENT_PROFILE` (P0-2c) must be added
to `DeploymentDefaults` before any launcher exports it. Otherwise every service refuses `DEPLOYMENT_DEFAULT_UNKNOWN`.

**`docs/DEPLOYMENT-HA-DR.md`**:

- **§4:** the §9 row, with its last clause amended:

  > … the second checks its own against it; the `singleton` unique index refuses a second row at the insert, and a
  > store found with two rows refuses `FX_BASE_RECORD_AMBIGUOUS` |

- **§8:** one row (the owner decision; the verifier noted that §8 lists mutable state, so word it as boot state):

  > | `DeploymentDefaults` (helix-common `deployment/`) | per-JVM boot state, bound once by the environment post-processor and immutable after | no cache, no invalidation: every instance of every service must carry identical `HELIX_DEPLOYMENT_*` values; checked by the pre-flight read of `GET /<svc>/api/platform/deployment-defaults` on each instance (`docs/DEPLOYMENT-DEFAULTS.md`) |

### Compiled and checked here (no stack started, no suite run)

- `cd /home/user/CPS-LOS-u2fx-b && nice -n 10 timeout 1800 flock …/mvn.lock mvn -B -q -o -Dmaven.compiler.release=21
  -DskipTests -pl helix-common,config-service,risk-service,limit-service,portfolio-service -am clean package`: PASS
  (rc 0). The new `DeploymentDefaultsAudit` and `CapitalDueDiligenceRule` were confirmed by javap inside the embedded
  helix-common of the limit, risk, config and portfolio jars.
- `python3 scripts/check_migration_parity.py`: PASS (limit: sqlite tip V2.410, postgres baseline V2.85).
- `python3 scripts/check_http_client_timeouts.py`: PASS.
- `python3 scripts/gen_http_client_inventory.py --check`: PASS (up to date).
- `python3 -m py_compile scripts/e2e_deployment_defaults.py scripts/run_regression.py`: PASS.

### For the integrator

- `mvn -DskipTests clean package`: helix-common changed, with two new classes.
- **A fresh `HELIX_DATA_DIR`** for every stack that applied the round-1 V2.410. Its checksum changed, and
  `validate-on-migrate` refuses an old store.
- **Run:**
  - `e2e_deployment_defaults`;
  - `e2e_fx_persistence`, `e2e_postgres_profile` (the PostgreSQL twin of V2.410) and `e2e_limit_ledger_partition`;
  - the capital and RAROC suites (`e2e_raroc_standalone`, `e2e_capital_facilities`, `e2e_islamic_capital`): the traces
    gain two keys;
  - the full regression.
- **Follow-ups (not done):**
  - labels for `dueDiligenceRuleSource` / `dueDiligenceRuleValue` in `frontend/src/pages/engine-trace.tsx` KEYS. They
    render today through `humanizeKey` / `ValueView`;
  - a section F case building a limit tree from an AED deal;
  - the Q1 WARN line and later refusal;
  - the Q3 read-only check;
  - the `x-deployment-defaults` compose anchor (pass-through form);
  - (round 3) the Rule Packs screen's "Due diligence required" (`frontend/src/pages/RulePacks.tsx:249`) shows
    `JurisdictionProfile.dueDiligenceRequired` (`config-service/.../entity/JurisdictionProfile.java:50`): the profile's
    DECLARATION, not the rule in force, which is the CAPITAL_SA pack's `due_diligence_required` when the pack states it,
    else the deployment list (`CapitalEngine.dueDiligenceRule`). A later change should label the row as the profile's
    declaration, or show the effective rule with its source (PACK / DEPLOYMENT_DEFAULT) as the capital trace does.

## 11. Round 3 — residual items from the round-2 verifier

Fixed in the `u2fx-b` worktree, uncommitted, over the round-2 commit `cd482a52`. Line numbers are in the round-3 tree.

- **Item 1 (nit): the stored currency under a non-shipped base. Fixed.**
  - `limit-service/.../FxService.java:225` adds the package-visible `normaliseCurrency(String)` (`strip()` +
    `toUpperCase(Locale.ROOT)`; `null` stays `null`). `rate()` uses it (`:209`), so the lookup and the stored value are
    one rule.
  - The four write sites store `FxService.shippedBase() ? <as sent> : FxService.normaliseCurrency(<as sent>)`:
    `UtilisationService.java:279` (applyOne) and `:304` (reject), `LimitService.java:207` (createRoot) and `:284`
    (addChild). Under the shipped INR base the stored value is the request's spelling, byte-identical.
  - `LimitService.java:218`: the `LIMIT_ROOT_CREATED` audit text names the stored currency (`saved.getCurrency()`),
    which equals `req.currency()` under the shipped base.
  - Not touched: build-from-deal's sub-limit (`LimitService.java:646`, the facility currency from origination) and the
    root it builds (`FxService.base()`); neither was in the item.
  - Suite, section D (`scripts/e2e_deployment_defaults.py:570-586`): a UTILISE of 100 in `' INR'` on the AED store is
    confirmed, and the ledger read (`GET /api/limits/{cif}/ledger`) states its row's currency `INR`, status CONFIRMED,
    base 4.4 (100 × 0.044). The section D docstring says so.
  - `docs/DEPLOYMENT-DEFAULTS.md:133-137` says the normalised form is stored, and the shipped base stores as sent.
- **Item 2 (nit): the `CAPITAL_DUE_DILIGENCE_RULE_UNREADABLE` refusal is one sentence. Fixed.**
  `risk-service/.../CapitalEngine.java:44-53` now reads: "CAPITAL_DUE_DILIGENCE_RULE_UNREADABLE: the CAPITAL_SA pack
  `<code>` v`<version>` in force does not state due_diligence_required as true or false (it is `'<value>'`), so whether
  the due-diligence uplift applies cannot be read; nothing was saved". The code, the status (409) and when it is raised
  are unchanged. No suite asserts the old wording; section A's static check still finds the code.
- **Item 3 (nit): the Rule Packs flag. Recorded as a follow-up** in §10 "For the integrator" (it asks for no code
  change in this round): the screen shows the profile's declaration, not the rule in force.

### Compiled and checked here (no stack started, no suite run)

- `cd /home/user/CPS-LOS-u2fx-b && nice -n 19 timeout 1800 flock …/mvn.lock mvn -B -q -o -Dmaven.compiler.release=21
  -DskipTests -pl limit-service,risk-service -am compile`: PASS (rc 0).
- `PYTHONPYCACHEPREFIX=… python3 -m py_compile scripts/e2e_deployment_defaults.py`: PASS.
- `python3 scripts/check_migration_parity.py`: PASS. `python3 scripts/check_http_client_timeouts.py`: PASS.
  `python3 scripts/gen_http_client_inventory.py --check`: PASS (up to date).

### For the integrator

- helix-common did not change in this round; `limit-service` and `risk-service` did. No migration changed.
- Run `e2e_deployment_defaults` (section D gains two checks) and `e2e_fx_persistence`, then the full regression.
