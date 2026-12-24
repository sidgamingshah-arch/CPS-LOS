# The CBB / Bahrain jurisdiction pack (BH-CBB) — illustrative

Theme U. Helix ships a third regime beside IN-RBI and AE-CBUAE: **BH-CBB** (Bahrain, the Central Bank of Bahrain,
currency **BHD**). Like every regime it is **overlay data, never a code branch**: a jurisdiction profile, one rule
pack per pack type, three external data domains and a data-protection content file.

**Nothing in it is in force on delivery.** Every number is ILLUSTRATIVE — copied from the CBUAE pack and restated in
BHD — until the bank's own reading of the CBB Rulebook replaces it. Every pack lands as an **unsigned, inactive v1**;
it starts to apply only when a policy signer and a *different* model-risk signer sign it (the PD map after its
Calibration Impact Preview). Until then a BH-CBB read gets the consumer's conservative fallback, exactly as for any
jurisdiction with no pack. No existing jurisdiction's pack or figure moves (`e2e_bahrain_pack` asserts it).

## What ships

| Piece | Where | State on delivery | What the bank must supply |
|---|---|---|---|
| Jurisdiction profile `BH-CBB` | config-service `RulePackSeeder` | present (SA, IFRS 9, SA-CVA, in-region data) | the reporting pack, the capital approach it is licensed for |
| `CAPITAL_SA` `cbb_sa_basel3_illustrative` | same | v1, inactive, unsigned | CBB CA module risk weights, CCFs, CRM haircuts |
| `ECRA_MAPPING` `cbb_ecra_illustrative` | same | v1, inactive, unsigned | the recognised ECAIs and their mapping |
| `RATING_PD_MAP` `cbb_rating_pd_illustrative` | same | v1, inactive, unsigned | the bank's calibrated PD per grade (preview before sign-off) |
| `SCORECARD` `cbb_scorecard_illustrative` | same | v1, inactive, unsigned | the bank's scorecard; it has **no bureau factor** as shipped |
| `LGD_MAP` `cbb_lgd_illustrative` | same | v1, inactive, unsigned | LGD per seniority / collateral class |
| `PROVISIONING` `cbb_ifrs_9_sicr_illustrative` | same | v1, inactive, unsigned | IFRS 9 SICR rules and the CBB's provisioning expectations |
| `DOA_MATRIX` `cbb_doa_matrix_illustrative` | same | v1, inactive, unsigned | the board-approved authority ladder (BHD 2m / 10m / 50m tiers shown) |
| `GROUP_GRADE`, `CDD_TIERS` | same | v1, inactive, unsigned | the group-rating method; CBB FC module CDD tiers |
| `EXPOSURE_LIMITS` `cbb_large_exposure_illustrative` | same | v1, inactive, unsigned | CBB large-exposure limits, capital base and portfolio base (BHD), home country BH |
| `CONCENTRATION_LIMITS`, `PRICING` | same | v1, inactive, unsigned | the bank's concentration appetite, hurdle RAROC, cost of funds |
| `WORKFLOW_DEFINITION` `workflow_mid_corp_cbb_illustrative` | same | v1, inactive, unsigned | the bank's stages and SLAs |
| Islamic finance (Theme T): the `SHARIA_REVIEW` stage (T1) and the PRICING `islamic` profit-rate block (T2) | `config/jurisdiction-packs/BH-CBB/islamic-finance.json` | a content file, **not loaded**; the shipped packs are unchanged and the seed gives no one `SHARIA_BOARD` | the Sharia supervisory board's quorum, the payment / rental frequencies and residual value share; each change submitted as a NEW pack draft for the two signers, and each board member added through ACTOR_ROLE maker-checker |
| Islamic capital (Theme T5): the CAPITAL_SA `islamic` block — MURABAHA `COUNTERPARTY`, IJARA `COUNTERPARTY_WITH_RESIDUAL` (residual share 0.10 at 1.0, no collateral on the residual), MUSHARAKA `EQUITY` at 4.0 (no collateral mitigation) | `config/jurisdiction-packs/BH-CBB/islamic-finance.json` (`packs[]` type CAPITAL_SA, change ADD_BLOCK) | a content file, **not loaded**, illustrative and unsigned; with no block every deal's capital is unchanged, and with it a conventional deal's and a Murabaha's figures are unchanged | the CBB / IFSB treatment and weights per contract, submitted as a NEW CAPITAL_SA draft for the two signers |
| Islamic facility types in the picker (Theme T1c): `CODE_VALUE` `FACILITY_TYPE` — the shipped values unchanged and unscoped, then MURABAHA, IJARA and MUSHARAKA with `jurisdictions: ["BH-CBB"]` | `config/jurisdiction-packs/BH-CBB/islamic-finance.json` (`masters[]` masterType CODE_VALUE, recordKey FACILITY_TYPE) | a content file, **not loaded**, illustrative; the shipped list offers no Islamic type anywhere, and an Islamic value (or an alias of one) without jurisdictions is refused 400 `ISLAMIC_TYPE_UNSCOPED` | the facility types the bank books in Bahrain, submitted through the master's maker-checker on the list as it then stands |
| Sharia re-review policy (Theme T3): `SHARIA_REVIEW_POLICY` `BH-CBB` — `rereviewScholarsMustDiffer: false` (the built-in default) | `config/jurisdiction-packs/BH-CBB/islamic-finance.json` (`masters[]` masterType SHARIA_REVIEW_POLICY) | a content file, **not loaded**, illustrative; with no record the built-in default applies and is labelled so | whether an amendment's round or a re-review must be given by scholars other than those of the standing round — the Sharia board's decision, through maker-checker |
| Limit release before utilisation (Theme T2): EXPOSURE_LIMITS `release_required_for_utilisation: true` | `config/jurisdiction-packs/BH-CBB/islamic-finance.json` (`recommendations[]` packType EXPOSURE_LIMITS) | a recommendation, **not loaded**; the shipped limit packs are unchanged | whether a product processor's direct UTILISE must wait for the CAD limit release (so Helix's Sharia and Murabaha money gates cover it); the owner's decision, as a NEW EXPOSURE_LIMITS draft for the two signers |
| `ASSESSMENT_METHOD` `cbb_assessment_methods_illustrative` | same | v1, inactive, unsigned | the bank's working-capital and term-lending methods (BHD bands) |
| `AUTO_DECISION_POLICY` `cbb_auto_decision_sme_illustrative` | same | v1, inactive, unsigned, mode **OFF** | whether any automated lane applies at all |
| External data domains `BH_CR_REGISTRY`, `BH_CREDIT_BUREAU`, `BH_EKYC` | `EXTERNAL_DATA_DOMAIN` master | ACTIVE records, each with ONE stub provider **not approved, not connected** | the licensed provider, its host on the DATA egress list, the real identifier shapes and fact paths |
| PDPL retention and purposes | `config/jurisdiction-packs/BH-CBB/data-protection.json` | a content file, **not loaded** | legal / compliance review, then a maker-checker submission of each record |

### Identifier types (CPR and CR)

The Bahrain domains declare their identifiers in their domain record:

- **CR number** (`crNumber`) — read from the counterparty master's registration number, illustrative shape
  `^[0-9]{1,6}(-[0-9]{1,3})?$` (for example `54321-1`).
- **CPR** (`cpr`) — the personal number of an individual (a promoter, a guarantor), entered with the request,
  illustrative shape nine digits. It is not stored on the counterparty master. A value without the shape is
  refused before anything is sent, and the value is not repeated in the refusal.

### Data protection (PDPL)

Bahrain's Personal Data Protection Law (Law No. 30 of 2018) and the CBB Rulebook's record-keeping rules give the
retention obligations. Retention rules and processing purposes in Helix are **bank-wide** records keyed by data
category, so the Bahrain values are shipped as a content file rather than seeded: loading them would replace the
shipped rules for every jurisdiction. The file states, per data category, how long to keep, when the clock starts,
the action, and the obligation it rests on (for example, customer identification records kept at least five years
after the relationship ends). Each basis is an **illustrative reading** the bank's legal function confirms.

## How a bank brings it into force

1. Replace the illustrative values: draft a new version of each pack (`POST /config/api/rulepacks`) with the bank's
   numbers, or sign the v1 if it already matches.
2. Put **BHD** on limit-service's governed FX table — a proposal by one person, approved by another
   (`/limits/api/limits/eod/fx/proposals`). The DoA matrix cannot be signed until BHD is quotable (409).
3. Sign each pack: the policy control, then the model-risk control, by two different named people. The PD map
   needs the model-risk signer to record the Calibration Impact Preview first. An AI agent or service cannot sign.
4. For each Bahrain data source: enter the licensed provider (`EXTERNAL_DATA_PROVIDER`, approved by a second person),
   its exact host on the DATA egress channel, and the routing order.
5. Review `data-protection.json`; submit each record through Master Data; a second person approves.
6. Optional — bureau scores in the scorecard: add a `SCORECARD_BUREAU_INPUT` mapping (factor key → `BH_CREDIT_BUREAU`
   fact `score`) and a scorecard version with a `{source: BUREAU}` factor. A deal with no landed bureau score then
   refuses to rate (409 `INPUTS_MISSING`) rather than scoring it as zero; a later bureau answer never changes a
   rating already made — only a new rating reads it.
7. Offer BH-CBB at onboarding, once the packs are in force: a maker submits `JURISDICTION_AVAILABILITY/BH-CBB`
   `{onboarding: true}` (one global record, no jurisdiction) and a second person approves it. Until then BH-CBB is not
   offered on the onboarding screens (shipped `{onboarding: false}`); nothing else at the API is blocked by it.

## Proof

`scripts/e2e_bahrain_pack.py` (shared stack) walks the pack from delivery to a routed BHD deal and the bureau inputs;
`scripts/e2e_data_sources_config.py` (private stack) proves a source added purely as configuration end to end.
