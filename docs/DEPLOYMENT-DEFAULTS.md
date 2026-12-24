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
| `helix.deployment.capital-due-diligence-jurisdictions` | `HELIX_DEPLOYMENT_CAPITAL_DUE_DILIGENCE_JURISDICTIONS` | `IN-RBI` | risk's capital engine: whether the CAPITAL_SA pack's `due_diligence_uplift` rule applies to a deal (`RiskService` single and aggregate paths) and to a RAROC case (`RarocCaseService`). A comma list, exact match; `NONE` is the explicit empty list. The uplift AMOUNT stays in the CAPITAL_SA pack | none |

Other existing properties keep their precedence and are not rerouted through this holder:
`helix.decision.doa.jurisdiction-currency` (`DoaExposure`), `helix.limit.norms.jurisdiction-currency` and
`helix.limit.norms.home-country` (`ExposureNormService`), every `helix.portfolio.*` key, and `helix.market-data.unit`.

**A consequence to plan for.** Setting the base to AED does not move the book's reporting currency: portfolio still
reports in `INR` (its own property) until `HELIX_PORTFOLIO_REPORTING_CURRENCY` is set too. With an AED base and no INR
rate in force, an INR-reported book figure reads `FX_UNAVAILABLE` (Not stated), never a converted guess.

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
- **No jurisdiction is checked against config-service's profiles at boot** (a boot makes no network call). An unknown
  jurisdiction behaves as the same explicit request does today.

## Every service of one deployment carries the same values

Each service validates and reads its own copy. Give every service the same `HELIX_DEPLOYMENT_*` values (the compose
file's shared environment block, or one ConfigMap). `GET /<svc>/api/platform/deployment-defaults` on every service
states the effective values: `{service, values: [{key, value, shipped, source}]}`, `source` `SHIPPED_DEFAULT` or `SET`.
It holds nothing personal and no origin text (an origin can name a file path).

## The FX base is fixed per store

limit-service records the base its store was built in (`fx_store_base`, limit `V2.410` on both migration lines):

- the migration backfills `('INR', 'PRE_EXISTING', NULL)` on a store that already holds a rate or a base figure
  (`fx_rates`, `limit_nodes`, `utilisations`, `fi_transactions`, `limit_revaluations`, `limit_eod_runs`,
  `limit_cancellations`, `country_limits`, `department_limits`): until this change the base was the constant `INR`;
- on a fresh store `FxStoreBaseGuard` records the configured base on the first boot (`FIRST_BOOT`), under
  `KeyedLock("fx-table", "all")`, before the server listens and before the seed;
- a boot under another base refuses `FX_BASE_MISMATCH`, naming both bases, the record's source and where the property
  was set, and writes nothing; a store with rows and no record refuses `FX_BASE_UNRECORDED`; two records refuse
  `FX_BASE_RECORD_AMBIGUOUS`.

`GET /limits/api/limits/eod/fx/base` states the record (`recordedBase`, `source`, `recordedAt`) and the
`configuredBase`.

**A non-shipped base seeds only itself.** Under `INR` the shipped six-currency seed is written as before. Under any other
base the first boot seeds `{<base>: 1.0}` alone, with no invented cross rate; every other currency's first rate is the
existing maker-checker proposal (`POST /api/limits/eod/fx/proposals`, approved by a second authorised person).

**No invented rate under a non-shipped base.** A currency with no rate in force is refused 409
`FX_RATE_NOT_IN_FORCE: <ccy>` (the write rolls back; a converting read such as the Validation API is refused the same
way), never converted at 1.0. Under the shipped `INR` base the old 1.0 fallback for an unlisted currency is kept
byte-identical; it is a pre-existing behaviour, listed as an open question in `docs/handoff/u2-lane-b.md`.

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
