# Week 2, lane d hand-off: external data sources as configuration and the CBB / Bahrain pack (Theme U)

Branch `claude/bdb-w2-d-data-sources`, cut from `e38f9ee`. No pull request was opened, and nothing was merged.

## 1. What was built

| Piece | Where | In plain terms |
|---|---|---|
| `EXTERNAL_DATA_DOMAIN` master | helix-common `ingest/ExternalDataDomains`, config `ExternalDataMasterValidator` + `MasterSeeder`, counterparty `extdata/ExternalDataRegistry` | The list of data sources the hub can call is now a governed table (maker-checker) instead of a fixed list in code. The eight D3 sources are rows in it with the same behaviour as before. |
| FACTS / SCREENING landing connectors | counterparty `extdata/GovernedConnectors` | A new source (a country registry, eKYC, a bureau) declares which facts it reads and their types. A required fact that is missing makes the answer unusable. An optional one is left absent, never 0. |
| Identifier types | `identifierTypes` on the domain record, checked in `ExternalDataHub.subject` | Example: a Bahrain CPR (nine digits) entered with the request, or a CR number read from the counterparty master. A value of the wrong shape is refused before anything is sent. |
| Jurisdiction scope | `jurisdictions` on the domain record | The Bahrain sources are refused (409) for an Indian or UAE counterparty. |
| Real-time screening | `POST /counterparty/api/external-data/counterparties/{id}/screening/realtime` | The answer lands through the existing screening connector: hits open for a named person, and a replay is recognised. A failure is "not performed", never "clear". |
| Facts of record read | `GET /counterparty/api/external-data/facts?counterpartyRef=&domain=` | The current landed record, or Not stated. |
| BUREAU scorecard inputs | risk `BureauScorecardInputs`, `RatingEngine` (`source: BUREAU`), `RiskService.rate`; config `SCORECARD_BUREAU_INPUT` master | A scorecard factor can be a bureau fact of record. No fact means the rating is refused with `INPUTS_MISSING`, never scored as 0. The rating pins what it read, and a later bureau answer never changes an existing rating. |
| BH-CBB pack | config `RulePackSeeder.seedCbb` | A Bahrain profile plus 15 illustrative packs in BHD, all delivered unsigned and inactive. |
| Bahrain data sources | `MasterSeeder.seedThemeUDomains` | `SCREENING_RT` (global), `BH_CR_REGISTRY`, `BH_CREDIT_BUREAU`, `BH_EKYC`. Each comes with one stub provider that is not approved and not connected. |
| PDPL content | `config/jurisdiction-packs/BH-CBB/data-protection.json` | Retention and purpose records for a bank to review and submit. They are not loaded automatically. |
| Docs | `docs/JURISDICTION-PACK-BH-CBB.md`, `docs/INTEGRATIONS.md` §2d-U, `docs/HTTP-CLIENT-INVENTORY.md` (regenerated) | |
| Suites | `scripts/e2e_data_sources_config.py` (private stack, 61 assertions), `scripts/e2e_bahrain_pack.py` (shared stack, 37 assertions); `external_data_stub.py` extended (additive) | |

Existing suites were edited additively in two places:
- `e2e_connector_hub` now counts only the eight D3 domains in its three count checks.
- `e2e_smoke` now accepts BH-CBB beside the two go-live jurisdictions.

## 2. Commits

| Commit | What |
|---|---|
| `77bd96e` | Domain master, bureau inputs, real-time screening, BH-CBB seed |
| `8576a5a` | `e2e_data_sources_config`, stub domains, D3 counts scoped |
| `ab78840` | `e2e_bahrain_pack`, PDPL content file, suites registered |
| `892d14e` | Docs and the HTTP client inventory |
| `5bc56fa` | Review fixes (see §5) |
| `4a9d949` | Screening answer keyed on its parsed result |
| (this file) | Hand-off and regression report |

## 3. Migrations

One, added by the week-2 review fixes (finding F4): counterparty `V109.180__u_external_data_subject.sql` and its
PostgreSQL twin of the same version and description. It adds two nullable columns, `subject_identifier_type` and
`subject_masked`, to both `external_data_calls` and `external_data_records`. They record the subject a provider was
asked on when the identifier was ENTERED WITH THE REQUEST (a REQUEST-sourced `identifierTypes` entry, such as a Bahrain
CPR): the type, and the value masked to its last characters. The clear value is never stored. Every existing row, and
every call on the counterparty master's own identifiers, keeps both columns NULL, so no row changes.

Everything else the lane built needs no new table or column:
- Domains, mappings and providers are master records.
- Packs are rule-pack rows.
- The bureau pin is in the rating's existing `scoreBreakdown` JSON.

`check_migration_parity.py` passes.

## 4. Verification

| Step | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | Passed (rebuilt after the last fix; the counterparty jar was rebuilt again with `-am` after `4a9d949`) |
| Full regression: fresh `HELIX_DATA_DIR`, `run-all.sh`, `run_regression.py` | **196 of 196 suites passed, 14,863 assertions, 0 failed** (`regression-reports/20261222T030413.md`). The new suites passed: `e2e_data_sources_config` 61, `e2e_bahrain_pack` 37. `e2e_connector_hub` 98 and `e2e_smoke` 549 also passed. |
| Frontend: `npm ci`, `tsc --noEmit`, `vite build`, `ui-contract-lint --strict`, every `*:selftest` | All passed |
| `check_migration_parity`, `check_http_client_timeouts`, `gen_http_client_inventory --check`, `check_pinned_supply_chain`, `airgap_check` | All passed |

What did not run, and why:
- **Browser suites** (`browser_smoke`, `ui_contract_sweep`): not run, because the UI was not touched.
- **`build_sbom.py --online`**: not run, because no prompt or dependency changed.
- **Interrupted first regression**: a first full run was cut off by a container restart after 166 suites. All 166 were green, on the pre-fix jars. The run above is the complete one on the final code.

## 5. Independent review

One workflow ran two backend reviewers, each followed by an adversarial verifier. The frontend was not touched, so there was no frontend reviewer. Five findings were confirmed and one was refuted:

| Finding | Severity | Outcome |
|---|---|---|
| A real-time screening answer that reused the provider's case reference was read as a replay, so a new match would be dropped and reported clear | Important | **Fixed.** The screening key now carries a hash of the parsed result (the screened name and its matches), so an identical re-ask is still a replay. The suite now asserts that a new match under the same reference lands. |
| The domain label lookup made a config-service call inside the landing write transaction | Important | **Fixed.** The label already in hand is passed in. |
| A jurisdiction override of a domain record could silently replace the one definition every jurisdiction uses | Nit | **Fixed.** Such records are not served, and a warning is logged. The suite asserts it. |
| The rating's `quantitativeSource` said every factor came from the spread, even with a BUREAU factor | Low | **Fixed.** It now names the bureau factors; nothing changes when a scorecard has none. The suite asserts it. |
| The bureau read happens inside `rate()`'s transaction | Nit | **Not changed.** `rate()` already reads origination and config inside the same transaction, and no shipped scorecard has a bureau factor. Listed under open questions. |
| The registry-down check could pass on a 403 | Refuted | The stub-hit count catches a fail-open. |

The affected suites (`e2e_data_sources_config`, `e2e_connector_hub`) were re-run after the fixes and are green. The full regression above ran on the fixed code.

## 6. Decisions taken (the most conservative option each time)

1. **The BH-CBB packs are seeded unsigned and inactive, even on an empty line.** The existing seeder would make a first pack on a line active and pre-signed. Bahrain is not in force until two named people sign each pack.
2. **The pack payloads carry no "illustrative" marker key.** The PD and LGD maps are closed shapes, and an extra key breaks the PD validator. The marker is in every pack code, on the seeding audit event, and in the docs.
3. **PDPL retention is a content file, not seeded.** Retention and purpose records are bank-wide per data category, so seeding them would change every jurisdiction. The suite submits each record and rejects it.
4. **BHD is not added to the FX seed.** It enters through the maker-checker proposal. The DoA matrix cannot be signed until it does.
5. **Real-time screening needs `FOUND` with an explicit `matches` list.** A `NO_RECORD` answer counts as no screening result, not as clear.
6. **A STALE bureau record counts as missing**, so the rating is refused rather than scored on stale data.
7. **A built-in connector can be used only by its own domain**, so a configured domain cannot borrow the MCA parser.
8. **The shipped BH scorecard has no bureau factor.** Adding one is the bank's dual-signed choice.
9. **`SCORECARD_BUREAU_INPUT` is an ordinary maker-checker master**, like the provider registry, with no extra governance role.
10. **The `e2e_bahrain_pack` suite leaves the shared stack's BH packs signed and BHD on the FX table**, because both are needed for a routed BHD deal. It restores the scorecard and un-approves its bureau provider.

## 7. Open questions

1. Should the rating's cross-service reads (origination, config, and now the bureau facts) move before `rate()`'s write transaction? This is pre-existing, and it matters only once a scorecard has a bureau factor.
2. Should a bank's jurisdiction be able to hold its own retention periods (per-jurisdiction `RETENTION_RULE`)? Today they are bank-wide, which is why the PDPL values ship as a file.
3. What are the real CPR and CR number formats and the bureau's fact paths? The shipped patterns are illustrative.
4. Should a STALE bureau fact be allowed with an override, rather than always refused?
5. Should BH-CBB be added to the property defaults `helix.*.jurisdiction-currency=…,BH-CBB=BHD`? Today the packs declare `currency: BHD` instead, so the defaults are unchanged.

## 8. Proposed CLAUDE.md text

Add to "Conventions and footguns", after the D3 bullet:

> - **The hub's domains are a governed master, not code** (Theme U, helix-common `ingest/ExternalDataDomains`). Every
>   domain is an `EXTERNAL_DATA_DOMAIN` record (maker-checker; one gate at submit, approval and on every read; the eight
>   D3 domains seeded byte-identical). A new source is a domain + provider + routing record: `landingConnector` FACTS
>   (declared, typed facts — a required one missing is NOT_STATED, an optional one absent never 0) or SCREENING (lands
>   through the existing screening connector, keyed by its parsed result; a failure is NOT_PERFORMED, never clear).
>   Identifier shapes are on the record (`identifierTypes`; refused before sending, the value never echoed); scope by
>   `payload.jurisdictions` (409 OUT_OF_SCOPE), never a jurisdiction override (not served). Unknown domain 400, registry
>   down 502. A scorecard factor `source: BUREAU` reads a bureau fact of record through `SCORECARD_BUREAU_INPUT`
>   (INPUTS_MISSING 409 when not STATED / NO_RECORD / STALE; pinned in `scoreBreakdown.bureauInputs`; only a NEW rate
>   reads). `e2e_data_sources_config`, `e2e_bahrain_pack`.
> - **BH-CBB (Bahrain, BHD) ships illustrative, unsigned and inactive** (`docs/JURISDICTION-PACK-BH-CBB.md`). Its packs
>   come into force only through the dual sign-off, with BHD on the governed FX table first; the PDPL retention values
>   are a content file (`config/jurisdiction-packs/BH-CBB/`), never seeded.

In the services table, counterparty-service's hub description could add: "domains from the governed
`EXTERNAL_DATA_DOMAIN` master; real-time screening `/counterparties/{id}/screening/realtime`; facts of record `/facts`".
