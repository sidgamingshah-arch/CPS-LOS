# Deployment defaults (`helix.deployment.*`)

The deployment-wide defaults a bank states once for every service, where the code used to carry an India literal
(roadmap M7, built in week U2 lane b). helix-common `com.helix.common.deployment.DeploymentDefaults` holds them;
`DeploymentDefaultsEnvironmentPostProcessor` adds the shipped values, validates every effective value at boot and
binds the holder.

**An unset deployment is byte-identical.** Each key's unset value is exactly the literal it replaced. A deployment
that sets nothing answers every read, figure, routing and status as before. A deployment that sets a key changes only
the sites listed for it, and an explicit request value (a `jurisdiction` parameter, a counterparty's
`presentationCurrency`, a CRM record's jurisdiction, a noting's payload jurisdiction) always wins.

## The keys

| Key | Environment spelling | Shipped value | Sites that read it | Properties that win over it |
|---|---|---|---|---|
| `helix.deployment.jurisdiction` | `HELIX_DEPLOYMENT_JURISDICTION` | `IN-RBI` | portfolio `GET /api/portfolio/concentration`, `/concentration/multi`, `POST /concentration/stress` (the `jurisdiction` parameter's default); decision `GET /api/decisions/doa/ladder` (same); decision company intelligence `GET /api/company-intel/industry/{sector}` with no jurisdiction; copilot's two concentration reads (the PORTFOLIO and CONCENTRATION answers); decision a DOA-routed noting whose payload names no jurisdiction; counterparty a CRM pull whose record names no jurisdiction | none |
| `helix.deployment.base-currency` | `HELIX_DEPLOYMENT_BASE_CURRENCY` | `INR` | limit-service's FX base (`FxService.base()`: the table, the seed, every base figure, the limit root currency, the tree / validation / cancellation readouts, the exposure-norm FX view); portfolio `BookCurrencyPolicy`'s fallback when the reporting currency is set blank or malformed | `helix.portfolio.reporting-currency` (`HELIX_PORTFOLIO_REPORTING_CURRENCY`, default `INR` in portfolio's `application.yml`) |
| `helix.deployment.currency-by-jurisdiction` | `HELIX_DEPLOYMENT_CURRENCY_BY_JURISDICTION` | `IN=INR,AE=AED` | counterparty's default presentation currency (prefix match on the upper-cased jurisdiction, in the listed order) | the request's `presentationCurrency` |
| `helix.deployment.currency-by-country` | `HELIX_DEPLOYMENT_CURRENCY_BY_COUNTRY` | `IN=INR,AE=AED,US=USD,GB=GBP,UK=GBP,SG=SGD` | counterparty's default presentation currency when no jurisdiction prefix matched (exact match on the upper-cased country); no match leaves it unset, as before | the request's `presentationCurrency` |
| `helix.deployment.capital-due-diligence-jurisdictions` | `HELIX_DEPLOYMENT_CAPITAL_DUE_DILIGENCE_JURISDICTIONS` | `IN-RBI` | risk's capital engine: whether the CAPITAL_SA pack's `due_diligence_uplift` rule applies to a deal (`RiskService` single and aggregate paths) and to a RAROC case (`RarocCaseService`), only when the CAPITAL_SA pack in force does not state the rule itself. A comma list, exact match; `NONE` is the explicit empty list. The uplift AMOUNT stays in the CAPITAL_SA pack | the CAPITAL_SA pack in force stating `due_diligence_required` (see below) |

Other existing properties keep their precedence and are not rerouted through this holder:
`helix.decision.doa.jurisdiction-currency` (`DoaExposure`), `helix.limit.norms.jurisdiction-currency` and
`helix.limit.norms.home-country` (`ExposureNormService`), every `helix.portfolio.*` key, and `helix.market-data.unit`.

**A consequence to plan for.** Setting the base to AED does not move the book's reporting currency: portfolio still
reports in `INR` (its own property) until `HELIX_PORTFOLIO_REPORTING_CURRENCY` is set too. With an AED base and no INR
rate in force, an INR-reported book figure reads `FX_UNAVAILABLE` (Not stated), never a converted guess.

## The due-diligence rule: the regime's pack first, the deployment list as fallback

Whether the capital engine applies the due-diligence uplift is a regime rule, so the dual-signed CAPITAL_SA pack may
state it. `helix.deployment.capital-due-diligence-jurisdictions` is only the shipped fallback (helix-common
`CapitalDueDiligenceRule`):

- A CAPITAL_SA payload may carry the OPTIONAL boolean `due_diligence_required`. Anything but `true` / `false` is refused
  at draft (400 `CAPITAL_SA draft refused — due_diligence_required must be true or false, or left out for the deployment
  default (it was …)`) and again at sign-off (409, the same words).
- When the pack in force states it, risk reads that value for every deal and RAROC case the pack prices, whatever the
  deployment list says.
- When the pack does not state it (every shipped pack), the deployment list decides exactly as before, so an unset
  deployment is byte-identical.
- A pack in force whose value is not a boolean (one the two gates never let in) is refused 409
  `CAPITAL_DUE_DILIGENCE_RULE_UNREADABLE` naming the pack and version, and nothing is saved. The rule is never guessed.
- The capital trace, and so a RAROC case's `capitalTrace`, gains two keys; no existing key changes.
  `dueDiligenceRuleSource` is `PACK` or `DEPLOYMENT_DEFAULT`. `dueDiligenceRuleValue` is the source's own value: the
  pack's boolean, or the deployment list as set (`IN-RBI` shipped, `NONE` for the empty list).
  `dueDiligenceRequired` still states the effective rule for the deal.

## Validation at boot

- **Invalid values refuse to boot** `DEPLOYMENT_DEFAULT_INVALID: <key> … (<where it was set>)`: a blank value; a
  jurisdiction (the key, or an entry of the due-diligence list) not of the form `[A-Z]{2}-[A-Z0-9]+`; a currency that
  is not three upper-case letters (it is never upper-cased for you); a map entry with no `=`; a jurisdiction-map key
  not `[A-Z]{2}[A-Z0-9-]*`; a country-map key not `[A-Z]{2}`; a key or list entry given twice.
- **Unknown keys refuse to boot** `DEPLOYMENT_DEFAULT_UNKNOWN: <name> (<where>)`: any other `helix.deployment.*`
  name, in any property source (a misspelling such as `HELIX_DEPLOYMENT_BASE_CURRANCY`). A typo must never boot on the
  shipped value, because the FX base recorded on a store's first boot is fixed for good. A later key in this
  namespace is added to the holder's list first. A name counts as known only where Spring would bind it to a key:
  its property spelling (relaxed forms such as `helix.deployment.baseCurrency` included), or the environment spelling
  `HELIX_DEPLOYMENT_<KEY>` in the process environment only. `-DHELIX_DEPLOYMENT_BASE_CURRENCY=…` or a moved separator
  (`helix.deployment.base.currency`) would never bind, so it refuses rather than boot on the shipped value.
- **On Kubernetes, keep service links out of the namespace.** The unknown-key check reads every environment variable
  whose name starts `HELIX_DEPLOYMENT_`, including the ones Kubernetes injects for each Service in the namespace
  (`<SERVICE>_SERVICE_HOST`, `<SERVICE>_SERVICE_PORT`, `<SERVICE>_PORT_…`). A Service named `helix-deployment-<x>`
  would put `HELIX_DEPLOYMENT_<X>_SERVICE_HOST` into every pod, and every service would refuse to boot with
  `DEPLOYMENT_DEFAULT_UNKNOWN`. Do not name a Service `helix-deployment-*`, or set `enableServiceLinks: false` on the
  pods. The Helm chart under `deploy/k8s/` sets it on every pod (KS9). There is no code exclusion for those shapes,
  because one would also let a real misspelling with the same suffix boot on the shipped value.
- **No jurisdiction is checked against config-service's profiles at boot** (a boot makes no network call). An unknown
  jurisdiction behaves as the same explicit request does today.

## Every service of one deployment carries the same values

Each service, and each instance of it, validates and reads its own copy at boot; the holder is per JVM and never
changes after it is bound. Nothing carries one value to every service. Give every service the same `HELIX_DEPLOYMENT_*`
values: each service's `environment:` in `docker-compose.yml` (nine places; the compose file has no shared deployment
block today), each ECS task definition, and every instance of a service behind a load balancer. Pass an unset value
through (a key with no value, `HELIX_DEPLOYMENT_BASE_CURRENCY:`), never as an empty string (`${…:-}`), which refuses
to boot as blank.

`GET /<svc>/api/platform/deployment-defaults` on every service states the effective values:
`{service, values: [{key, value, shipped, source}]}`, `source` `SHIPPED_DEFAULT` or `SET`. It holds nothing personal and
no origin text (an origin can name a file path).

**Every SET key is on the trail.** When any `helix.deployment.*` key is SET, each boot of each service stamps ONE
`DEPLOYMENT_DEFAULTS_BOUND` audit event (actor type SYSTEM, subject `Deployment/defaults`) whose detail names every SET
key with its value and whose summary says every other key is its shipped value (helix-common
`DeploymentDefaultsAudit`, after the startup lock is taken). With nothing set no event is written, so the shipped
stack's trail is unchanged. `GET /<svc>/api/audit/by-type?eventType=DEPLOYMENT_DEFAULTS_BOUND` reads them. A failed
write refuses the boot, so a set default never runs unrecorded.

### Pre-flight, before the first traffic

limit-service fixes its FX base on its store's first boot (below), so check the values before anything is written:

1. Read `GET /<svc>/api/platform/deployment-defaults` on all nine services (`config`, `counterparty`, `origination`,
   `risk`, `decision`, `portfolio`, `copilot`, `limits`, `workflow`) and, where a service runs more than one instance,
   on each instance. Every answer must state the same `value` and `source` for every key.
2. Read `GET /limits/api/limits/eod/fx/base`. `recordedBase` must be the intended base and `configuredBase` the same.
   A store that recorded the wrong base on its first boot cannot be moved by a restart (`FX_BASE_MISMATCH`); rebuild
   it from an empty store before any figure is written.
3. Check portfolio's reporting currency (`HELIX_PORTFOLIO_REPORTING_CURRENCY`) separately: it is its own property and
   does not follow the base (see "A consequence to plan for" above).

## The FX base is fixed per store

limit-service records the base its store was built in (`fx_store_base`, limit `V2.410` on both migration lines):

- the migration backfills `('INR', 'PRE_EXISTING', NULL)` on a store that already holds a rate or a base figure
  (`fx_rates`, `limit_nodes`, `utilisations`, `fi_transactions`, `limit_revaluations`, `limit_eod_runs`,
  `limit_cancellations`, `country_limits`, `department_limits`): until this change the base was the constant `INR`;
- on a fresh store `FxStoreBaseGuard` records the configured base on the first boot (`FIRST_BOOT`), under
  `KeyedLock("fx-table", "all")`, before the server listens and before the seed;
- a boot under another base refuses `FX_BASE_MISMATCH`, naming both bases, the record's source and where the property
  was set, and writes nothing; a store with rows and no record refuses `FX_BASE_UNRECORDED`; two records refuse
  `FX_BASE_RECORD_AMBIGUOUS`;
- the table holds one row by a database guarantee too: a `singleton` column (DDL default 1, not null) with the unique
  index `uq_fx_store_base_singleton` on both migration lines, so a second record is refused at the insert even when
  the guard's lock is bypassed (a manual insert, a restore script). A store still found with two records refuses
  `FX_BASE_RECORD_AMBIGUOUS`.

`GET /limits/api/limits/eod/fx/base` states the record (`recordedBase`, `source`, `recordedAt`) and the
`configuredBase`.

**A non-shipped base seeds only itself.** Under `INR` the shipped six-currency seed is written as before. Under any other
base the first boot seeds `{<base>: 1.0}` alone, with no invented cross rate; every other currency's first rate is the
existing maker-checker proposal (`POST /api/limits/eod/fx/proposals`, approved by a second authorised person).

**No invented rate under a non-shipped base.** A currency with no rate in force is refused 409
`FX_RATE_NOT_IN_FORCE: <ccy>` (the write rolls back; a converting read such as the Validation API is refused the same
way), never converted at 1.0. Under a non-shipped base a currency is also trimmed and upper-cased before the lookup
(`" INR"` reads `INR`) and is stored in that form on a root or sub-limit created through the limit API (create root,
add child) or a utilisation row it was given for (a tree built from a deal keeps origination's facility currency); a blank one is refused 409 `FX_CURRENCY_NOT_STATED`, naming the base, with nothing written. Under the shipped `INR`
base the old behaviour is kept byte-identical: an unlisted, blank or padded currency converts at 1.0 and is stored as
sent. That is a pre-existing behaviour, listed as an open question in `docs/handoff/u2-lane-b.md`.

## Sites not converted, by decision

These name a regime, format a currency, or belong to a seed or another lane's file; each is a follow-up, not a
deployment default today:

- `PortfolioService.java` `if (!"IN-RBI".equals(jur)) {`: it only decides whether the provisioning outage fallback
  logs a warning, naming the regime the fallback is for (like risk `DefaultRulePacks.java` `case "IN-RBI" -> {`);
- currency-keyed formatting: copilot `"INR".equals(mix.single())` and its `rupees` / `money` helpers, portfolio
  `BookMoney.java` `if ("INR".equals(ccy)) {` (lakh / crore wording for an amount that IS in INR);
- seeds and simulated fixtures: counterparty `CrmFetchSource` simulated borrowers (they always name a jurisdiction),
  the rule-pack and master seeds;
- the facility-currency `"INR"` fallbacks in decision and origination, and the document-variable ones
  (decision `ClauseTexts.java` `vars.getOrDefault("currency", "INR")`, `DocGenService.java` the same);
- the `IND_AS` GAAP default, and origination's FX_RATE master `rateToInr` (`FxRatesClient.java`
  `if ("INR".equals(currency)) return 1.0;`: the dated master, not limit's table);
- the third-party report parser's `₹` / `RS` reading (`ReportTextParser.java`);
- the frontend: `money(v, ccy = "INR")` (`api.ts`), `DOA_DEFAULT_JURISDICTION_CCY` (`config-readouts.tsx`) and the
  `en-IN` locale; their source will be `GET /api/platform/deployment-defaults`.

No site of this lane's list was cut.
