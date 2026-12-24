# Fast build, week U2, lane d: brief

Read `docs/handoff/u2-brief-common.md` first; its rules bind this lane. Where it speaks of "your cut" for the early lanes (b, c, e, f, cut at `3633ce64`), read the differences under "The cut" below.

**Lane d: the IN-RBI pack review, Indian agencies, PAN verification and CKYC.** It covers:
- **A pack review as content.** `config/jurisdiction-packs/IN-RBI/pack-review.json` states every regulatory value of the seeded IN-RBI packs. Each value has its source: a verbatim quote from an RBI publication on `rbi.org.in`, with the figure inside the quote. Where no source was retrieved, the value reads `NOT_STATED`. A figure about the bank itself (its capital, its book, its authority names) reads `BANK_SUPPLIED`. No regulatory figure is ever written from memory.
- **New pack versions go through the overlay tool, never into the seeded v1** (the plan's Q6). Each sourced change is a `pack-patch` step in `config/jurisdiction-packs/IN-RBI/pack-revisions/manifest.json`. Applied, the step drafts an UNSIGNED, INACTIVE version for the bank's two signers. No step signs anything.
- **PAN_VERIFY and CKYC as configuration.** They are two `EXTERNAL_DATA_DOMAIN` records scoped to IN-RBI. Each has ONE contract-stub provider that is not approved and not connected, plus a routing record. They ship as an overlay (`config/jurisdiction-packs/IN-RBI/identity-domains/manifest.json`), not as seeds. The facts are minimal: no name, date of birth, address or photo, and nothing about Aadhaar (Q7).
- **Indian agencies, reviewed.** The review records the Indian agency vocabulary the product already holds and adds no agency:
  - the eight D3 domains and their unapproved stubs;
  - `CHARGE_AGENCY/MCA_ROC`;
  - the two domestic rating agencies that `EXTERNAL_RATING_POLICY` names but no record defines.
- **Two suites,** `e2e_in_rbi_pack` and `e2e_pan_ckyc_domains`, and one doc, `docs/JURISDICTION-PACK-IN-RBI.md`.

**Nothing comes into force, and an unapplied base is byte-identical.** Lane d writes no Java, no migration and no seed. On base, every seeded IN-RBI pack keeps its v1 head, and no figure of record moves. No new domain is listed on any counterparty's External data panel. Applied, the overlays only add inactive, unsigned drafts and domain records whose providers can never be called. The suites assert both states.

**Branch, block, handoff.**
- **Branch** `claude/ubi-u2-d-in-rbi-pack`.
- **Block** `430`–`439`. Lane d takes **no migration on any service**, so all ten numbers are lost. The plan's counterparty `V109.430`–`439` reservation stays unused, because nothing here is data in a table.
  - Floors at `9f9ed35a`: counterparty `V109.390__counterparty_home_branch.sql` and config `V2.290__o_language_default_switches.sql`, on BOTH lines (`db/migration/` and `db/migration-postgres/`).
  - `ls` both lines again at `<cut>`, and state them in handoff §3.
- **Seeder:** config seeder order 41 is reserved for this lane and stays unused (see Decision D1).
- **Handoff:** `docs/handoff/u2-lane-d.md`, with the common brief's sections §1–§9.

**The cut.** Lane d is cut from `product/base` after U1 merges: the U2-late cut, `<cut>`. Every anchor below was verified at the U1 integration tree (`u1-trial` at `9f9ed35a`), which becomes that cut. Re-check each at `<cut>`; if one moved, use the same text, not the same number. Unlike the early lanes:
- **U1 code IS on your cut.** That includes `scripts/apply_overlay.py`, `docs/OVERLAYS.md`, `config/base-posture/`, `scripts/e2e_base_posture.py`, `scripts/check_client_content.py` (hard), `run_regression.py --list` and its client hook. Use them.
- **Lanes b, c, e and f are NOT on your cut.** They sit on a local integration branch. They touch none of lane d's files: their diffs against `3633ce64` list no file under `config/jurisdiction-packs/`, `docs/OVERLAYS.md`, `RulePackSeeder.java`, `MasterSeeder.java`, `extdata/`, `individual/`, `external_data_stub.py` or the D3 suites. Each edits `run_regression.py` at its own anchor. Two of their changes sit next to what lane d reads:
  - Lanes c, e and f each add a NEW seeder (`DocumentAiDepthSeeder`, `ChargesSeeder`, `CommitteeMeetingSeeder`, orders 40, 42 and 43). None writes a rule pack or an `EXTERNAL_DATA_*` record.
  - Lane b edits `ConfigService.java`, which lane d only reads. It adds an optional CAPITAL_SA key, `due_diligence_required`, checked at draft (400) and at sign-off (409). The seeded v1 does not carry the key, so it adds no leaf to the review. It matters only to a CAPITAL_SA revision (Tier 3(a)) once merged.
  - Lane c owns `docs/INTEGRATIONS.md` this week, so lane d proposes text for it in handoff §9 and does not edit it.
- **The line numbers in the common brief are at `3633ce64`; the ones here are at `9f9ed35a`.**

**What this lane builds on** (verified verbatim at `9f9ed35a`):
- **The seeded IN-RBI packs** (`RulePackSeeder.java` `seedRbi()` `:98-130`). Lane d reads them and never edits the file ("Files no lane edits").
  - `:101` `pack("rbi_sa_directions_2026", "CAPITAL_SA", "IN-RBI", capitalSa(0.0, 1.0));`
  - `:102` `pack("rbi_ecra_2026", "ECRA_MAPPING", "IN-RBI", ecraMapping());`
  - `:106` `pack("ind_as_109_sicr_v2", "PROVISIONING", "IN-RBI", provisioningIn());`
  - `:107` `unsignedPack("rbi_npa_staging_v1", "NPA_STAGING", "IN-RBI", npaStagingIn());`
  - `:112` `pack("rbi_kyc_md_tiers", "CDD_TIERS", "IN-RBI", cddTiers());`
  - `:113` `pack("rbi_large_exposure_framework", "EXPOSURE_LIMITS", "IN-RBI", exposureLimits(0.15, 0.25, "IN"));`
  - `:114` `pack("rbi_concentration_limits", "CONCENTRATION_LIMITS", "IN-RBI", concentrationLimits(0.15, 0.25, 0.15));`. Its SINGLE_NAME / GROUP dimensions take the same two arguments as `:113`.
  - The other IN-RBI lines:
    - `rbi_rating_pd_v3`, `rbi_scorecard_v1`, `rbi_lgd_foundation`;
    - `rbi_doa_matrix`, plus the unsigned `draftPack("rbi_doa_matrix_v2", …)` (`:109-110`);
    - `rbi_group_grade`, `rbi_pricing_v1`;
    - `workflow_mid_corp_rbi_v1`, `workflow_sme_rbi_v1`;
    - `rbi_assessment_methods_illustrative`, `rbi_auto_decision_sme_illustrative`.
  - **The builders:**
    - `capitalSa` `:359`;
    - `ecraMapping` `:415`;
    - `provisioningIn` `:496`, including `"crilc_exposure_threshold", 50_000_000d,` at `:518`;
    - `cddTiers` `:699`: `"ubo_threshold_pct", 10.0,` at `:704` and `"rekyc_months", map("ENHANCED", 12, "STANDARD", 24, "SIMPLIFIED", 36)` at `:705`;
    - `exposureLimits` `:719`: `"single_name_pct_capital", singleName,` at `:721` and `"capital_base", 50_000_000_000d,` at `:725`;
    - `concentrationLimits` `:745`.
  - **`pack()` is absent-only by code** (`:906` `if (line.stream().anyMatch(existing -> code.equals(existing.getCode()))) {`). A bootstrap line is v1, `p.setActive(bootstrap);` (`:921`), `p.setCreatedBy("seed");` (`:923`) and signed `seed.policy.officer` / `seed.model.risk` (`:930`). So a new version can only be a draft. The seeder never writes one over a live line.
  - **The bootstrap flag is remembered per line**, not per code. So on a fresh database the two WORKFLOW_DEFINITION codes are BOTH v1 and ACTIVE on one line.
  - `draftPack` (`:966`) writes `rbi_doa_matrix_v2` as DOA_MATRIX **v2**, unsigned and inactive. `unsignedPack` (`:1007`) writes `rbi_npa_staging_v1` as v1, unsigned and inactive.
  - So `seedRbi()` seeds **18 codes over 16 types**.
- **The pack in force is resolved by line.** `ConfigService.java:93-98` `activePackOrNull` takes `findByJurisdictionAndTypeAndActiveTrueOrderByVersionDesc(jurisdiction, type)`, the first in effect. An inactive v2 therefore moves nothing.
  - The reads: `ConfigController.java:55` `GET /rulepacks?jurisdiction=&type=` (active), `:60` `/rulepacks/history`, `:69` `/rulepacks/lookup?code=&version=`.
  - Reads by code + version do exist: risk `RulePackReadClient.java:87`, portfolio `PortfolioUpstreamClient.java:240`, and decision's `AutoDecision*Service`s. Each reads a version already pinned on a row, or one a preview names. None reads "the newest of a code", so a new inactive version reaches none of them.
- **Draft-time validation.** `ConfigService.createDraft` validates only:
  - PD maps (`:199`), DOA (`:215`), ASSESSMENT_METHOD (`:225`), AUTO_DECISION_POLICY (`:238`), NPA_STAGING (`:251`) and WORKFLOW_DEFINITION;
  - the optional `islamic` block of PRICING and of CAPITAL_SA (`:274`, `:282`), plus lane b's optional CAPITAL_SA key once merged.
  - **EXPOSURE_LIMITS, CONCENTRATION_LIMITS, CDD_TIERS and ECRA_MAPPING have no shape check, and neither does CAPITAL_SA's core payload.** So the suite checks a proposed value's type and range itself (Decision D6).
  - PROVISIONING carries the staging-overlap guard at `:261-265`: `// Theme Q (Q5) overlap guard: while an NPA_STAGING is in force, its cuts are not also moved by PROVISIONING.`
  - The staging keys are `NpaStagingSchema.java:255-258` `FLAT_PROVISIONING_KEYS` (`sicr_dpd_stage2` … `restructure_classification_floor`).
- **The overlay tool** (`scripts/apply_overlay.py`, contract `helix.overlay/1`).
  - **Kinds and roles.** `KIND_ROLES` `:35-46` (`"pack-patch": ["maker"]`, `"master-approve": ["master-checker"]`). `PACK_OPS = {"insert-stage", "add-block", "set-key"}` (`:71`).
  - **Manifest shape.** The manifest's top level is exactly `contract, name, description, illustrative, steps` (`validate_manifest` `:303`). `$file` resolves only under the manifest's own directory (`_resolve_file` `:235-254`: `"is outside the manifest's directory"`).
  - **The patch base.** `patch_base` (`:637`) takes the line's LATEST version unless the step names `base {code, version}`. `execute_patch` keeps the base code (`code = st.get("code") or base["code"]`), re-reads the line before the POST (STALE) and reads `basedOnVersion` back.
  - **What `--check` counts as in force.** `in_force` (`:720`): a `pack-patch` is in force only when the line's ACTIVE head holds the patch, and a master only when its ACTIVE payload equals the step's. `check()` (`:830`) returns 3 on drift. `docs/OVERLAYS.md:169-172`: "PENDING, UNSIGNED, INACTIVE and different all fail it."
  - **Production refusals.** `production_refusals` (`:760`) refuses a master payload marked `illustrative:true`, and a pack-patch whose base is `seeded_illustrative` (`:599-600`: `createdBy "seed"` and a code containing `illustrative`). No in-scope IN-RBI code contains `illustrative`.
  - **Identity.** `identity` (`:1098-1120`) accepts `--actor` only on a PERMISSIVE gateway with security mode `none`. Both are the defaults of a private harness stack: gateway `AuthGlobalFilter.java:116` `@Value("${helix.auth.mode:PERMISSIVE}")`, and services `helix.security.mode:none`. A role run is `--role <role> --actor <name>`; the tool then refuses a non-HUMAN principal before any write.
  - **`master-approve`** with nothing pending is SKIPPED (`execute` `:946`; the approve branch `:961-979`, `"nothing pending"` at `:970`), so alternating maker and checker runs walk an `after` chain.
  - **Modes.** `--validate` is offline (`:1282-1285`). `--receipt FILE` is optional; with none, nothing is written to disk and a re-run rediscovers its draft from the line. The suites always pass `--receipt` under their temp directory, never beside a shipped manifest.
  - **Homes.** OVERLAYS.md gives two homes (`:9-14`); lane d's manifests are a third (handoff §9).
- **The external data hub** (counterparty `extdata/`).
  - **Domain payload.** `ExternalDataDomains.java:20-38` is the payload doc. `BUILT_IN_SUBJECT_KEYS` (`:54-55`) includes `"pan"`. A declared identifier type may not reuse a built-in key, its `pattern` must be anchored, and a FACTS domain needs at least one required fact. `SourceSystem.java:92` `IDENTITY_REGISTRY`.
  - **Refusals before any byte leaves.** The scope check (`ExternalDataHub.java:1247-1253`, `"EXTERNAL_DATA_DOMAIN_OUT_OF_SCOPE: "`) runs at `:168`, before any provider is resolved. `:395-396`: `refuse(a, "NOT_APPROVED", "provider " + code + " is not approved in the governed registry"); lastRefusalCode = "EXTERNAL_DATA_PROVIDER_NOT_APPROVED";`. The final 409 (`:462-465`) ends `+ "; nothing was sent");`.
  - **The subject sent.** `subject()` (`:1118-1155`) builds ONE subject for every domain. It holds:
    - every non-null built-in key of the counterparty: `cpsReference`, `legalName`, `registrationNo`, `cin`, `pan`, `gstin`, `consentHandle` and `country`;
    - each declared identifier type that has a value.
  - **What the domain's `identifiers` decide.** They decide only whether there is enough to ask: with none present, `run()` refuses 409 `EXTERNAL_DATA_SUBJECT_INCOMPLETE` (`:344-354`). They do not narrow what is sent. So a PAN_VERIFY or CKYC request would also carry the legal name, the registration number, the CIN, the GSTIN and the country. Narrowing that is hub code, not configuration (D3).
  - **Identifier refusals.** An entered key the domain does not declare as REQUEST is 400 `EXTERNAL_DATA_IDENTIFIER_UNKNOWN` (`:1134`). A mis-shaped REQUEST value is `"EXTERNAL_DATA_IDENTIFIER_INVALID: the " + t.label() + " entered does not have the governed shape …"` (`:1145`), which does not echo the value.
  - **The served-from-record shortcut** (`:176`) answers a repeat fetch from the stored record unless the request enters an identifier, names a provider, or sends `force: true`.
  - **Masking.** `mask` (`:1187-1191`) keeps the last 3 characters of a value of 7 or more characters (a PAN reads `*******` plus its last 3).
  - **Door.** `ExternalDataController.java:30` `@RequestMapping("/api/external-data")`, `:44` `@PostMapping("/counterparties/{id}/{domain}/fetch")`.
- **The registry gate** (`ExternalDataMasterValidator.java`).
  - A provider's `domain` must be an ACTIVE domain record (`:81-84`), so providers wait for their domains' approval.
  - `approved` must be stated (`:87-88`). An approved provider needs a baseUrl, `licenceReference` and `coverage` (`:151-156`).
  - A routing order names ACTIVE providers only (`:183-194`).
- **The BH-CBB precedent.**
  - `MasterSeeder.java:1079` `seedThemeUDomains()` seeds `BH_EKYC` ACTIVE and global, scoped by `List.of("BH-CBB")`. Its `cprId` is `"source", "REQUEST"`. Its facts are `matchResult` / `cprStatus` / `cardExpiresOn`, built through `fact(key, path, type, required, label)` (`:1166-1168`).
  - Its stubs loop (`:1112-1139`) writes `"Contract stub — " + e.getKey() + " (not a licensed provider)"`, with baseUrl / host `""`, `approved` false, `illustrative` true and a routing record naming the stub.
  - `config/base-posture/in-force.d/u1-a.json:417` declares `BH_EKYC` IN_FORCE: "the D3 / Theme U domain vocabulary; no provider is approved, so nothing is called".
  - `docs/JURISDICTION-PACK-BH-CBB.md` is the doc model. Its content files are "**not loaded**", and `config/jurisdiction-packs/` holds only `BH-CBB/{islamic-finance.json, data-protection.json}`.
- **PAN, already governed:**
  - `IndividualIdentityPolicySchema.java:424` `ids.add(idType("PAN", "Permanent Account Number (India)", "^[A-Z]{5}[0-9]{4}[A-Z]$", 4, "IN"));`. The plan row says `:423`; a U1 change moved it one line. The ID type is not re-added.
  - The only online check is `CPR` → `BH_EKYC` (`:433-434`), and `:439` notes "AADHAAR is not listed".
  - `PiiMaskingPolicy.java:36-37` masks the fields `pan`, `panNumber`, `pan_no`, `panNo`, pattern `^[A-Z]{5}[0-9]{4}[A-Z]$`, keepLast 4.
  - `IndividualIdentityPolicyValidator.java:84-110` requires an online check's domain to be an ACTIVE FACTS domain declaring the identifier as `source REQUEST`.
  - `docs/INDIVIDUALS.md` §10 says "a new ID type's online check is configuration (week 4)", and `e2e_individuals_ekyc_config.py` proves it.
- **The agencies.**
  - `MasterSeeder.java:431` `seedShipped("CHARGE_AGENCY", "MCA_ROC", "IN-RBI", map("name", "MCA / Registrar of Companies", "country", "IN"));`.
  - `:445` `seedShipped("EXTERNAL_RATING_AGENCY", "SP", null, …)` (with FITCH and MOODYS).
  - `:450-452`: `// NOTE (unfixed, deliberately): the EXTERNAL_RATING_POLICY agencyPriority names CRISIL and` … `would mean inventing two agencies' rating scales, so they are left absent and named here.`
  - `ExternalRatingEquivalenceSeeder.java:76` `policy.put("agencyPriority", List.of("SP", "MOODYS", "FITCH", "CRISIL", "ICRA"));`.
  - The eight D3 stubs, `STUB_<D3>`, are seeded with `approved` false and baseUrl `""` (`MasterSeeder.java:1041-1063`).
- **Suite templates:**
  - **`e2e_data_sources_config.py`:**
    - `main` (`:437-449`): `per = {"counterparty": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}`, then `H.Stack(["counterparty", "origination"], {}, "data-sources-" + uuid.uuid4().hex[:4], per_service_env=per)`;
    - the unapproved check (`:168-172`);
    - masked REQUEST identifiers (`:219-225`, `subjectMasked`);
    - OUT_OF_SCOPE (`:291-293`);
    - the panel listing (`:275-277`).
  - **`e2e_connector_hub.py` helpers,** imported without running it: `submit_master` `:94`, `approve` `:98`, `govern` `:102`, `seed_actor` `:112`, `Hub` `:119` (`provider` `:127`, `fetch` `:144`, `panel` `:150`, `calls` `:156`, `providers` `:160`), `make_cp` `:164`, `master_snapshot` `:180`.
  - **`external_data_stub.py`:** `EXTRA = {}` (`:61`; "A suite registering its own domain code may add it here at run time"), `class Stub` (`:209`) with `def __init__(self, host="127.0.0.1", port=0):` (`:212`), `set` `:316`, `hits` `:334`.
  - **`e2e_overlay_applier.py`:** `tool()` `:91`, `line()` `:126`, `lookup()` `:131`, `canon_snapshot()` `:149`, assertion 12 (`:410-412`, "IN-RBI / AE-CBUAE pack heads byte-identical"), `main` `:459-485`. Read it as a pattern; do not reuse its canon:
    - its `PACK_TYPES` (`:42-44`) leaves out SCORECARD, LGD_MAP, GROUP_GRADE and CDD_TIERS, and names three types no seeder writes (RATING_LGD, KYC_CDD, REPORTING);
    - its `tool()` / `call()` run on an ENFORCED stack with bearer tokens.
    - Lane d builds its own canon (see L2).
  - **`_ai_safety_harness.Stack`** (`:168-222`) always boots config first, then the named services, with every `*_SERVICE_URL` pinned. `SERVICE_JARS` includes `"gateway"` (`:45`).

### Items

1. **Identity data domains (content).** `config/jurisdiction-packs/IN-RBI/identity-domains/manifest.json` holds `contract` `helix.overlay/1`, `name` `in-rbi-identity-domains`, `illustrative` `true`, a `description`, and its payloads inline. The steps, in order:
   - `pan-domain`, `ckyc-domain`: `master` `EXTERNAL_DATA_DOMAIN` / `PAN_VERIFY` and `/ CKYC`, with no `jurisdiction` (global records, as BH_EKYC is);
   - `approve-domains`: `master-approve` with `steps [pan-domain, ckyc-domain]`;
   - `pan-provider`, `ckyc-provider`: `master` `EXTERNAL_DATA_PROVIDER` / `STUB_PAN_VERIFY` and `/ STUB_CKYC`, `after [approve-domains]`;
   - `approve-providers`;
   - `pan-routing`, `ckyc-routing`: `master` `EXTERNAL_DATA_ROUTING` / `PAN_VERIFY` and `/ CKYC`, `after [approve-providers]`;
   - `approve-routing`.
   - **Domain payloads.** Each has the BH_EKYC shape:
     - `sourceSystem` `IDENTITY_REGISTRY`, `owner` `COUNTERPARTY`, `landingConnector` `FACTS`;
     - `identifiers ["pan", "panNumber"]`, where `pan` is the counterparty's own (built-in);
     - `identifierTypes [{key: "panNumber", label: "Permanent Account Number (PAN)", pattern: "^[A-Z]{5}[0-9]{4}[A-Z]$", source: "REQUEST"}]`. The pattern is the identity policy's, character for character. The key is one `PII_MASKING_POLICY` already masks;
     - `evidence {store: DMS, retain: EXACT_BYTES, scan: true}`, `freshness {servedFromRecord: true}`;
     - `jurisdictions ["IN-RBI"]`, `illustrative` true, and a `note` saying the identifier shapes and fact paths are illustrative and the bank supplies them.
   - **Labels and facts:**
     - `PAN_VERIFY`: label "PAN verification (India)"; facts `matchResult` (`verification.result`, TEXT, required) and `panStatus` (`verification.panStatus`, TEXT, optional).
     - `CKYC`: label "Central KYC Records Registry search (India)"; facts `recordStatus` (`record.status`, TEXT, required) and `lastUpdatedOn` (`record.lastUpdatedOn`, DATE, optional).
     - No other fact. In particular there is no name, date of birth, address, photo, contact detail, relative's name, CKYC identifier or Aadhaar field (D3, D4).
   - **Provider payloads** follow the stub loop field for field:
     - `providerName` "Contract stub — PAN_VERIFY (not a licensed provider)", and the same for CKYC;
     - baseUrl / host `""`, path `/v1/pan_verify` and `/v1/ckyc`, `licenceReference` / `coverage` `""`;
     - quota `{calls: 100, period: MONTH}`, `unitCost` 0.0, currency `INR`, `refreshDays` 30, `approved` false, `timeoutMs` 5000, `contractVersion` "1", `illustrative` true;
     - a `note`.
     - No real provider, vendor or host is named anywhere.
   - **Routing payloads:** `{order: ["STUB_PAN_VERIFY"], illustrative: true}`, and the same for CKYC.
2. **`e2e_pan_ckyc_domains`.** See Suites.
3. **The pack review file** `config/jurisdiction-packs/IN-RBI/pack-review.json`. Its top level is `contract` `helix.jurisdiction-pack.pack-review/1`, `jurisdiction` `IN-RBI`, `illustrative` true, `loaded` false, `reviewedOn`, `note`, `packs[]` and `agencies[]`.
   - **`packs[]`: one entry per CODE that `seedRbi()` seeds** (18 codes over 16 types). Each states `type`, `seededCode`, `seededVersion` and `scope`.
     - `seededVersion` is the version the seeder gives that code on a fresh database: 1 for every code except `rbi_doa_matrix_v2`, which is 2.
     - WORKFLOW_DEFINITION has two entries (`workflow_mid_corp_rbi_v1`, `workflow_sme_rbi_v1`, both v1). DOA_MATRIX has two (`rbi_doa_matrix` v1, `rbi_doa_matrix_v2` v2).
     - **`LEAVES`** for the regulatory packs: EXPOSURE_LIMITS, CONCENTRATION_LIMITS, PROVISIONING, CDD_TIERS, CAPITAL_SA and ECRA_MAPPING (one code each, v1). Each then lists `entries[]`, one per leaf of the seeded v1 payload. A leaf is a scalar, or a list of scalars taken as one value, at its JSON pointer; objects are walked.
     - **`PACK`** for every other code, with one `status` and `reason`:
       - `BANK_SUPPLIED` for RATING_PD_MAP, SCORECARD, LGD_MAP, GROUP_GRADE, DOA_MATRIX (both codes; DoA values belong to the bank, plan §7), PRICING, WORKFLOW_DEFINITION (both codes), ASSESSMENT_METHOD and AUTO_DECISION_POLICY;
       - `NOT_STATED` for NPA_STAGING, with the reason that its cuts mirror the PROVISIONING keys in `FLAT_PROVISIONING_KEYS` and are reviewed there.
   - **An entry** has `id` (e.g. `EL-01`), `path`, `unit`, `seeded`, `status`, `proposed`, `source` and `reason`.
     - `heldFor: "NPA_STAGING"` is on EVERY PROVISIONING entry whose top-level key is in `FLAT_PROVISIONING_KEYS`, whatever its status. So `/sma_enabled` carries it although it is BANK_SUPPLIED.
     - `unit` is one of RATIO, PERCENT, DAYS, MONTHS, COUNT, AMOUNT_INR, TEXT, CODE or LIST.
     - `seeded` is the v1 value verbatim.
   - **The status vocabulary is closed:**
     - **`NOT_STATED`**: no source retrieved, or the source states the value under conditions the pack cannot express (for example by sector, where the pack holds one value). Then `proposed` and `source` are null and `reason` names the gap. The default for every regulatory leaf.
     - **`BANK_SUPPLIED`**: a figure about the bank or its own vocabulary, which no circular can state. Only:
       - EXPOSURE_LIMITS `/capital_base`, `/portfolio_base`, `/home_country` and `/breach_escalation/*`;
       - CONCENTRATION_LIMITS every leaf except `/dimensions/SINGLE_NAME/limitPct` and `/dimensions/GROUP/limitPct`;
       - CAPITAL_SA `/ccf_by_facility_type/*`;
       - ECRA_MAPPING `/internal_grade_to_bucket/*`;
       - PROVISIONING `/reported_provision_policy`, `/ecl_macro_overlay`, `/sma_enabled` and `/drawing_power_enabled`;
       - CDD_TIERS `/default_tier`.
       - Anything else BANK_SUPPLIED is a decision for handoff §6 with its reason.
     - **`SOURCED_CONFIRMED`**: the source states the seeded value. `proposed` equals `seeded`.
     - **`SOURCED_CHANGE`**: the source states another value. `proposed` differs and has the same JSON type.
     - **Ranges for a proposed value:**
       - every RATIO is at least 0 (a risk weight may exceed 1: CAPITAL_SA seeds 2.50, 1.50 and 1.15, and a 0.00);
       - an EXPOSURE_LIMITS / CONCENTRATION_LIMITS limit lies in (0, 1];
       - DAYS, MONTHS and COUNT are whole numbers above 0.
   - **A `source`** (SOURCED_* only) has these fields:
     - `kind` `RBI_PUBLICATION`;
     - `reference` (the circular or Master Direction number as printed), `date`, `title`, `paragraph`;
     - `url` (https, host `rbi.org.in` or `www.rbi.org.in`);
     - `retrievedOn`, and `sha256` (of the bytes retrieved);
     - `quote`: an exact substring of the page's text, at most 600 characters, where the text is the HTML through the stdlib parser, entities unescaped and whitespace runs collapsed to one space;
     - `quoteFigure`: the figure as printed, a substring of `quote`. It may be in digits ("15 per cent", "₹50 crore") or one number word from the closed table one … twenty (for example, a period printed as "two years"). Nothing else is read as a number.
     - `quoteScale`: 1; 1e5 / 1e7 for lakh / crore; or 12 for a period printed in years and held in MONTHS.
   - **Source documents.** Only an HTML page counts. A source available only as a PDF stays NOT_STATED, with that reason.
   - **Retrieval rule.** Only raw `curl` from `rbi.org.in`. Never use a search result, a summary, a mirror, any page from the plan's client material, or memory. A fetch tool that summarises is not a source, because its text is not verbatim. Retrieved pages are scratch files, never committed.
   - **`agencies[]`** rows have `{id, kind, code, state, change: "NONE", status, reason}`:
     - each of the eight D3 domains (MCA, CIBIL, CRILC, GSTN, AA, LITIGATION, RATING, NEWS), naming `STUB_<code>` as shipped, unapproved;
     - `CHARGE_AGENCY/MCA_ROC` as shipped;
     - `EXTERNAL_RATING_AGENCY` CRISIL and ICRA as `NAMED_IN_POLICY_ONLY`, status `NOT_STATED`, reason "no source states the scale; a record is not added" (D5).
     - No row proposes a record.
4. **The pack revisions overlay** `config/jurisdiction-packs/IN-RBI/pack-revisions/manifest.json` exists **only if at least one entry is `SOURCED_CHANGE` without `heldFor`.** Its top level is exactly `contract` `helix.overlay/1`, `name` `in-rbi-pack-revisions`, `description`, `illustrative` true and `steps` (`validate_manifest`).
   - There is ONE `pack-patch` step per type with such an entry: `jurisdiction` `IN-RBI`, `type`, no `base`, no `code`, no `stages`.
   - The step's ops are exactly one `set-key` per such entry, `path` = the entry's path and `value` = its `proposed`. The value is written inline in the step, never as a `$file` pointer, so the manifest never points into a reordered list.
   - Its `rationale` names `pack-review.json` and the entry ids.
   - There are no `signoff` or `preview-ack` steps.
   - A staging-key change (`heldFor`) is never in it (D7).
   - **The CONCENTRATION_LIMITS twins.** A sourced change to EXPOSURE_LIMITS `/single_name_pct_capital` or `/connected_group_pct_capital` carries the same value to CONCENTRATION_LIMITS `/dimensions/SINGLE_NAME/limitPct` or `/dimensions/GROUP/limitPct`, as its own entry with the same source. The seeder keeps the two views equal (`:113-114`), and the suite asserts they stay equal.
5. **`e2e_in_rbi_pack`.** See Suites.
6. **`docs/JURISDICTION-PACK-IN-RBI.md`,** in the BH-CBB doc's shape:
   - "What ships": a table of the review file, the identity-domains overlay, the pack-revisions overlay (only once a change is sourced) and the agencies, each "a content file, **not loaded**";
   - the review file's contract and status vocabulary;
   - "How a bank brings a revision into force": `--plan`; maker; the policy signer and a DIFFERENT model-risk signer sign the draft in the screens or a client overlay; the bank's own `capital_base` / `portfolio_base` in its version;
   - "How a bank connects PAN_VERIFY / CKYC": an approved provider with licence, coverage and exact host, the host on the DATA egress channel, routing, and optionally its identity-policy mapping (`docs/INDIVIDUALS.md` §10) in its client overlay;
   - what was sourced, what is NOT_STATED, and Proof.

### Priority and cut lines

- **Tier 1 (must; no network needed):** items 1–3, 5 and 6, with both suites' Tier 1 cases.
  - The review file lists every leaf, all NOT_STATED or BANK_SUPPLIED, so the pack-revisions manifest does not exist yet.
  - The six LEAVES packs hold roughly 120–170 leaves. Generate the skeleton (`path`, `seeded`) by a throwaway script from the live v1 `lookup`, and do not commit the script. Then set `unit`, `status` and `reason` by hand. A script may write only NOT_STATED, or BANK_SUPPLIED for a path on item 3's list; never a SOURCED_* status.
  - `e2e_in_rbi_pack` proves the mechanism on a PROBE manifest it writes to a temp directory.
- **Tier 2 (must, in this order):**
  - **(a) The positive landing case** of `e2e_pan_ckyc_domains`. It needs no network.
  - **(b) Sourcing:** first EXPOSURE_LIMITS `/single_name_pct_capital` and `/connected_group_pct_capital` with their CONCENTRATION twins (the plan's Q6); then CDD_TIERS `/ubo_threshold_pct` and `/rekyc_months/*`; then PROVISIONING's IRAC leaves (rates, DPD cuts, SMA cuts, `/crilc_exposure_threshold`).
  - Each sourced change goes into item 4's manifest, and the suite's live part then applies the shipped manifest too.
  - **Staging keys are not drafted.** Every DPD and SMA cut, and the restructure hold and floor, is in `FLAT_PROVISIONING_KEYS`: `irac_dpd_*`, `irac_doubtful_d*_max_dpd`, `sma_*`, `sicr_*` and `restructure_*`. Sourced, such an entry carries `heldFor` and stays out of the manifest (D7). Only the rates and `/crilc_exposure_threshold` can reach a PROVISIONING draft.
- **Tier 3:**
  - **(a)** Source CAPITAL_SA and ECRA_MAPPING.
  - **(b)** The PAN mapping proof: configuration only, on the private stack.
  - **(c)** `e2e_in_rbi_pack --verify-sources`: re-fetches each source and checks the quote. It needs the network, so it is never in the regression.
- **Cuts.**
  - **What to cut first.** Cut Tier 3 first. Inside Tier 2(b), stop at an entry boundary: each entry stands alone, and an unsourced one stays NOT_STATED.
  - **When `rbi.org.in` is unreachable.** If the session's network refuses `rbi.org.in`, Tier 2(b) and Tier 3(a) are cut, every value stays NOT_STATED, and handoff §7 names the refusal. Do not substitute another source.
  - **What is never cut.** Never cut the completeness check or a refusal case to save time.

### Suites

Both suites boot their own `_ai_safety_harness.Stack` (OS-assigned ports, a temp data dir, every URL pinned), never the shared stack. Other suites re-sign IN-RBI packs and edit the external data registry there, and a draft or a domain left on a shared line would change what they read.

**Timeout.** Both must finish inside `run_suite`'s default of 900 s (`run_regression.py:410-411`). Only `e2e_llm` / `e2e_postgres_profile` (2400 s) and `e2e_auto_decision_approve` / `e2e_cam_guardrails` (1800 s) get more. Lane d asks for no exception.

**The pack canon** (both suites). For IN-RBI and AE-CBUAE, and for each of the 16 types `seedRbi()` seeds (AE-CBUAE seeds the same 16), take `GET /config/api/rulepacks/history?jurisdiction=&type=`. Keep each version's `id`, `code`, `version`, `active`, `payload` and both signatures, through `H.canon`. History is used, not the active read, so that a new draft or a second active WORKFLOW_DEFINITION code is seen too. Do not reuse `e2e_overlay_applier`'s `canon_snapshot` (see above).

- **`scripts/e2e_pan_ckyc_domains.py`.**
  - **Stack and stub.** It boots config, counterparty, origination (as `e2e_data_sources_config` does) and gateway, with `per_service_env` `{"counterparty": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}`. `XS.Stub()` runs on an OS-assigned port, and the suite's samples go in `XS.EXTRA["pan_verify"]` / `XS.EXTRA["ckyc"]`; `external_data_stub.py` is not edited.
  - **The overlay** is applied ONLY through `apply_overlay.py`, with `--gateway` = the private gateway, `--receipt` in the suite's temp directory, and `--role maker --actor config.admin` / `--role master-checker --actor config.checker`, in alternating runs until `--check` exits 0.
  - **Tier 1 cases:**
    - **Static (no stack).**
      - `--validate` exits 0.
      - Every provider is `approved` false with baseUrl and host `""`.
      - Both domains state `jurisdictions ["IN-RBI"]` and `illustrative` true.
      - Fact keys are the closed sets of item 1.
      - No key, path or label of a fact or of an identifier type contains any of these (case-insensitive): `name`, `birth`, `dob`, `aadhaar`, `uid`, `address`, `photo`, `father`, `mobile`, `email` or `gender`.
    - **Live, before the apply.**
      - The `panNumber` pattern equals the live `INDIVIDUAL_IDENTITY_POLICY/DEFAULT` PAN pattern.
      - `panNumber` is a field of the live `PII_MASKING_POLICY/DEFAULT` PAN identifier.
      - `--check` exits 3.
      - A fetch of `PAN_VERIFY` is 400 `EXTERNAL_DATA_DOMAIN_UNKNOWN`, and the stub received nothing.
      - `--plan` leaves the pending queue unchanged.
    - **The apply.**
      - A checker run as the maker (`--role master-checker --actor config.admin`) is refused, exit 1, before any approval.
      - An actor the suite seeds with `AI_AGENT` (`D3.seed_actor`) is refused before any write.
      - The alternation ends with `--check` 0, and every record ACTIVE with exactly the manifest's payload.
      - A further maker run submits nothing (SKIPPED).
    - **Refusals, nothing sent** (`stub.hits()` empty throughout Tier 1). On an IN-RBI counterparty (`D3.make_cp`, with a PAN):
      - PAN_VERIFY and CKYC are each 409 `EXTERNAL_DATA_PROVIDER_NOT_APPROVED`. Each writes a `NOT_APPROVED` call-log row and an `EXTERNAL_DATA_PROVIDER_REFUSED` audit event (`refuse()` `:886`).
      - `identifiers.panNumber` mis-shaped is 400 `EXTERNAL_DATA_IDENTIFIER_INVALID`, and the value is not in the body.
      - An undeclared identifier is 400 `EXTERNAL_DATA_IDENTIFIER_UNKNOWN`.
      - An AI agent is 403. X-Actor missing is 400.
    - **Refusals for another jurisdiction.** The AE-CBUAE counterparty is created through the API with `make_cp`'s body, but with `jurisdiction` AE-CBUAE (`make_cp` hard-codes IN-RBI). It keeps a PAN, so that only the scope check can refuse. JURISDICTION_AVAILABILITY gates only the screens. Both domains are 409 `EXTERNAL_DATA_DOMAIN_OUT_OF_SCOPE`.
    - **The panel.** The IN-RBI party's panel lists both domains NOT_STATED, never empty-clean; the AE-CBUAE party's lists neither.
    - **Unchanged throughout Tier 1 and Tier 2(a):**
      - the counterparty master (`D3.master_snapshot`) of both parties;
      - the eight `STUB_<D3>` providers, unapproved and unconnected;
      - the BH domains' payloads;
      - `INDIVIDUAL_IDENTITY_POLICY/DEFAULT` byte for byte (its `onlineChecks` still only CPR);
      - the pack canon (above): no version added or changed.
  - **Tier 2(a): the positive landing case.**
    - **Setup.** A suite-only provider `SUITE_PAN_A`, approved, on the stub's loopback prefix, with the routing re-pointed to it, each by maker-checker through the master API. The positive case's provider is suite-only and never shipped.
    - **Landing.** A fetch on the counterparty's PAN lands. `matchResult` is typed TEXT, and an optional fact the stub omits is absent (never 0, never "").
    - **A missing required fact.** A stub mode without `matchResult` reads NOT_STATED. The fetch sends `force: true`; otherwise the hub would serve the record already landed (`:176`).
    - **A request-entered PAN.** The value differs from the counterparty's own PAN. With `identifiers.panNumber`, the record and the call-log row read `subjectSource` REQUEST and `subjectMasked` = seven `*` plus the last 3 characters. The clear entered value appears in no record, call, panel or audit-subject read.
    - **Cleanup (`finally`), after Tier 3(b).** `SUITE_PAN_A` is set unapproved and the routing restored to `STUB_PAN_VERIFY` by maker-checker.
  - **Tier 3(b): the PAN mapping proof.**
    - **When it runs.** It changes the identity policy, so it runs AFTER every Tier 1 / Tier 2(a) "unchanged" comparison has been taken. It runs BEFORE the Tier 2(a) cleanup, because it needs `SUITE_PAN_A` approved.
    - **The change.** A `master-patch` (a temp manifest through the tool) adds `{idType: PAN, domain: PAN_VERIFY, identifierKey: panNumber, matchFact: matchResult, matchValues: [MATCH]}` to the identity policy's `onlineChecks`, and is approved.
    - **The proof.** An IN-RBI person registered with a PAN then goes through the online ID&V, as in `e2e_individuals_ekyc_config.py` steps 1–7: PENDING_REVIEW naming the suite provider, the requester's verify 403, and a second person verifies.
    - **Restore.** Its own `finally` restores the policy's payload by maker-checker and checks that it equals the payload taken at the start.
    - No Java change. If one is needed, stop and write it in handoff §7.
- **`scripts/e2e_in_rbi_pack.py`.**
  - **Static (no stack):**
    - the review file's contract;
    - **the seeded set.** The `packs[]` set of (`seededCode`, `type`) pairs equals the `pack(` / `unsignedPack(` / `draftPack(` calls of `RulePackSeeder.java`. They are parsed between `private void seedRbi()` and the next `// ----`. A new seeded code fails it. `seededVersion` follows the per-line rule above: `draftPack` gives max + 1, the others 1;
    - the status rules and ranges of item 3;
    - **the quote rule.** Every SOURCED_* `quoteFigure` is a substring of its `quote`. Then `number(quoteFigure) × quoteScale` equals `proposed` within 1e-9, divided by 100 when the unit is RATIO and the figure is printed as a per cent. `number` reads digits (with Indian or Western grouping) or one word of the closed table, and nothing else;
    - `url` hosts are limited to the two RBI hosts;
    - the manifest exists exactly when item 4 says it does, and when it exists, `--validate` exits 0 and the manifest has exactly item 4's ops (no `base`, no `stages`, no `signoff` / `preview-ack`, no `heldFor` key);
    - the CONCENTRATION twins are equal;
    - no `agencies[]` row proposes a change.
  - **Live: private config + gateway, `--role maker --actor config.admin` on the PERMISSIVE gateway, `--receipt` in a temp directory:**
    - **L1, completeness.**
      - For every LEAVES pack, the entries' path set equals the leaf set of `GET /config/api/rulepacks/lookup?code=<seededCode>&version=1`, each path exactly once, and every `seeded` equals the live value.
      - For every PACK entry, `lookup?code=<seededCode>&version=<seededVersion>` answers 200 with that `type` and jurisdiction IN-RBI.
      - Each type's history lists exactly the codes `packs[]` names for it.
    - **L2.** The pack canon (above) and every consumer read `GET /config/api/rulepacks?jurisdiction=&type=` (IN-RBI and AE-CBUAE, 16 types) are taken before anything runs.
    - **L3, the shipped manifest** (if it exists). It runs FIRST, so each step patches a line no probe has touched.
      - `--plan` leaves every line unchanged.
      - The maker run drafts, per step, the line's next version, with the base's code.
      - Each draft is `active` false with both signatures null, `basedOnVersion` 1 and `createdBy` `config.admin`. It differs from its v1 only at the review's SOURCED_CHANGE paths. No staging key moves.
      - `--check` exits 3 naming each step DRIFT, and a second maker run drafts nothing.
    - **L4, the PROBE.** The suite writes a temp manifest with one `pack-patch` on IN-RBI EXPOSURE_LIMITS: `set-key /single_name_pct_capital` = the base's value − 0.01, rationale `PROBE`. The base is the line's latest version: v1, or L3's draft when the shipped manifest patched this line.
      - `--plan` leaves the line unchanged.
      - The maker run drafts the next version: the base's code, `active` false, both signatures null, `basedOnVersion` 1, `createdBy` `config.admin`, and a payload equal to the base except at that path.
      - `--check` exits 3 naming the step DRIFT.
      - A second maker run drafts nothing.
      - Actors named `system` and an `AI_AGENT` holder are refused, with nothing drafted.
    - **L5, nothing moved.**
      - Every version in the canon before is byte-identical after.
      - The only new versions are the drafts L3 and L4 made, each inactive and unsigned.
      - Every consumer read of L2 is byte-identical. Every v1 is byte-identical by `lookup`.
      - No version on any IN-RBI line carries a signature the seed did not give it.
- **Registration** (`run_regression.py`), both after `e2e_overlay_applier` (`:310`): first `e2e_in_rbi_pack`, then `e2e_pan_ckyc_domains`. Suggested descriptions:
  - `e2e_in_rbi_pack`: "IN-RBI pack review (U2d; its own private config + gateway): every regulatory leaf of the seeded IN-RBI packs stated once with its RBI source or NOT_STATED / BANK_SUPPLIED, seeded values equal to the live v1; a sourced change only as an unsigned, inactive pack-patch draft through the overlay tool (shipped and probe), --check drift; every existing IN-RBI / AE-CBUAE pack version and every consumer read byte-identical".
  - `e2e_pan_ckyc_domains`: "PAN_VERIFY / CKYC as configuration (U2d; its own private stack + the contract stub): the identity-domains overlay applied by maker ≠ checker through the overlay tool; unapproved stubs 409 with nothing sent, out of jurisdiction 409, a mis-shaped PAN 400 never echoed; the request PAN masked; minimal facts, no Aadhaar; the counterparty master, the D3 stubs and the identity policy byte-identical".
  - `e2e_lifecycle_rekyc` (`:330`) stays LAST.
- **Run unchanged:**
  - `e2e_overlay_applier`;
  - `e2e_base_posture` (and `--live` on an untouched stack);
  - `e2e_data_sources_config`, `e2e_connector_hub`, `e2e_individuals_ekyc_config`, `e2e_bahrain_pack`, `e2e_india_rbi`, `e2e_exposure_norm_escalation`;
  - `python3 scripts/apply_overlay.py --selftest`, `check_client_content.py`;
  - and the full regression, per the common brief.

### Shared files: lane d's anchors

See "Coordination" in the common brief.
- **`scripts/run_regression.py`:** two entries after `e2e_overlay_applier` (`:310`), before `e2e_individuals` (`:311`).
  - The other U2 lanes' anchors, at `9f9ed35a`:
    - lane a after `e2e_org_hierarchy` (`:146`);
    - lane f after `e2e_committee_ladder` (`:196`);
    - lane c after `e2e_cross_lingual` (`:282`);
    - lane b after `e2e_fx_persistence` (`:285`);
    - lane e after `e2e_bilingual_documents` (`:295`).
  - None is within ten lines of `:310`, so lane d's hunk merges cleanly with all of them.
- **`config/base-posture/in-force.d/`:** lane d adds NO file, because it seeds nothing (D1). If the owner takes the seeder alternative, `u2-d.json` declares `EXTERNAL_DATA_DOMAIN` and `EXTERNAL_DATA_ROUTING` `PAN_VERIFY` / `CKYC` with u1-a's reason. Those records carry no off key, so `e2e_base_posture.master_class` classes them IN_FORCE. The STUB providers say `approved` false and `illustrative` true, so they class ILLUSTRATIVE and are not declared. u1-a declares no `STUB_*` provider either.
  - On base (the overlay route) nothing is declared. `e2e_base_posture` classifies only master keys that hold a `seed.maker` version (`load_masters`), so an applied overlay's records are never classified.
- **`docs/HTTP-CLIENT-INVENTORY.md`:** unchanged. Lane d adds no client.
- **`CLAUDE.md`, `docs/OVERLAYS.md` (U1 a's) and `docs/INTEGRATIONS.md` (lane c's this week):** not edited. Propose their text in handoff §9 (below).
- **Lane d's alone in U2:** everything under `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md` and the two suites.

**Do NOT edit:**
- `RulePackSeeder.java`, `MasterSeeder.java`, `ExternalRatingEquivalenceSeeder.java` or any seeder;
- any Java or SQL file, and any `application.yml`;
- `apply_overlay.py`, `external_data_stub.py`, `e2e_connector_hub.py`, `e2e_data_sources_config.py`, `_ai_safety_harness.py`, `e2e_overlay_applier.py`, `e2e_base_posture.py`, `check_client_content.py`;
- `config/base-posture/` (no file, D1), `config/jurisdiction-packs/BH-CBB/`;
- `docs/OVERLAYS.md`, `docs/INTEGRATIONS.md`, `docs/INDIVIDUALS.md`, `CLAUDE.md`;
- the frontend.

**Mutation proofs:** plant each, see the suite fail naming the case, then revert.
- **Against `e2e_in_rbi_pack`:**
  - Delete one entry from `pack-review.json`: L1 fails naming its path. Change one `seeded`: L1 fails.
  - Mark an entry SOURCED_CHANGE with a quote that lacks its figure: the quote rule fails.
  - Add a `signoff` step, or a `base {code, version: 1}` pin, to the pack-revisions manifest (or to a copy, if none ships): the manifest rule fails. A pinned base would patch v1's payload over any later version of a bank's line, so it is refused.
  - Make the CONCENTRATION twin differ: the twin rule fails.
- **Against `e2e_pan_ckyc_domains`:**
  - Set `approved: true` on `STUB_PAN_VERIFY`: the static case fails, and the maker's submit is 400 (an approved provider needs a baseUrl, `ExternalDataMasterValidator.java:151-156`).
  - Drop `jurisdictions`: the AE-CBUAE case no longer reads OUT_OF_SCOPE (it reads NOT_APPROVED, the party holding a PAN), and the case fails.
  - Add a `dateOfBirth` fact: the closed-set case fails.
  - Change the `panNumber` pattern: the equality case fails.
  - Point the mis-shaped case at a valid PAN: it is no longer 400, and the case fails.

**Proposed text (handoff §9).**
- **CLAUDE.md,** one bullet after "**The hub's domains are a governed master, not code**":
  > **The IN-RBI pack review is content; nothing in it is in force** (U2d, `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md`). `pack-review.json` states every regulatory leaf of the seeded IN-RBI packs once: with its RBI source (a verbatim quote from rbi.org.in, its figure in the quote), or NOT_STATED, or BANK_SUPPLIED. It never holds a figure from memory. A sourced change is a `pack-patch` in the `pack-revisions` overlay. Applied, it drafts an UNSIGNED, INACTIVE version over the seeded v1, which stays in force until a policy signer and a different model-risk signer sign the draft. No overlay step signs. PAN_VERIFY and CKYC are the `identity-domains` overlay, not seeds: IN-RBI only, the identity policy's PAN pattern, unapproved and unconnected stubs, minimal facts, no Aadhaar. An unapplied base is byte-identical. `e2e_in_rbi_pack`, `e2e_pan_ckyc_domains`.
- **`docs/OVERLAYS.md`,** a third row after `:14`: "`config/jurisdiction-packs/<jurisdiction>/<name>/manifest.json` on base | a jurisdiction pack's overlay, for example `config/jurisdiction-packs/IN-RBI/identity-domains/`; content, never applied by a seeder". The intro line becomes "three homes".
- **`docs/INTEGRATIONS.md:359-360`,** after "`BH_EKYC` (BH-CBB).": "PAN_VERIFY and CKYC (IN-RBI) are an overlay content file, not applied on base ([JURISDICTION-PACK-IN-RBI.md](JURISDICTION-PACK-IN-RBI.md))."
- No `requireGlobal` line and no HA-DR row: no new master type, lock or in-JVM state.

### Decisions taken

Each is the most conservative option. Each is also an owner question in handoff §8.
- **D1. The domains ship as an overlay, not as seeds** (seeder order 41 unused).
  - An ACTIVE IN-RBI-scoped domain would appear, NOT_STATED, on the External data panel of every IN-RBI counterparty (the default jurisdiction). The BH domains never do (`e2e_data_sources_config.py:275-277`).
  - It would also need base-posture declarations, and a seeder is code where the plan says "config (content)".
  - *Question:* seed them at order 41, as BH_EKYC is seeded?
- **D2. Sources are RBI publications on `rbi.org.in` only,** quoted verbatim. Anything else is NOT_STATED, and so is a value the source states only under conditions the pack cannot express. *Question:* may the bank's own legal or compliance reading stand as a source (a `BANK_READING` kind)?
- **D3. PAN_VERIFY's facts are a match result and a PAN status; CKYC's are a record status and a last-updated date.** There is no name or date-of-birth match, no Aadhaar seeding or link status (Q7), and no CKYC identifier.
  - *Question:* which facts the bank's licensed provider and its counsel allow.
  - **What is sent is wider than what lands.** The hub sends the same subject for every domain (`subject()`, see "The subject sent"). So a PAN_VERIFY or CKYC call would carry the counterparty's legal name, registration number, CIN, GSTIN and country beside the PAN. Lane d cannot narrow that without hub code. *Question (hub level):* should a domain declare the subject keys it may send (a code change, U3 or later)? Until then no provider is approved, so nothing is sent.
- **D4. The REQUEST identifier is `panNumber`, under the identity policy's PAN pattern,** so the existing masking applies and no policy changes. The identity-policy mapping is not on base (the plan §7 puts it in the client overlay). *Question:* ship the mapping on base, inactive?
- **D5. No CRISIL / ICRA agency or equivalence record.** No source states their scales here, and inventing one is refused (`MasterSeeder.java:450-452`). *Question:* may an agency's own published scale be a source (it is not an RBI publication)?
- **D6. There is no server-side shape check for EXPOSURE_LIMITS / CONCENTRATION_LIMITS / CDD_TIERS / ECRA_MAPPING drafts, nor for CAPITAL_SA's core payload** (only its optional `islamic` block, and lane b's optional key once merged). The suite checks the review's values, but a draft keyed in by hand is not checked. *Question:* add draft-time validators (a code change, U3 or later)?
- **D7. A sourced change to a staging key** (`FLAT_PROVISIONING_KEYS`) stays in the review with `heldFor: NPA_STAGING` and is not drafted. Moving a cut needs the NPA_STAGING pack and its Staging Impact Preview, a model-risk act, and the PROVISIONING draft would be refused while a staging pack is in force (`ConfigService.java:261-265`). *Question:* draft it into NPA_STAGING instead?
- **D8. The pack-revisions manifest is `illustrative` true, with no `base` pin and no stage limit.** A pinned base would patch v1's payload over any later version of a bank's line, and a `uat`-only step would make `--check --stage production` read "in force" with nothing done. *Question:* mark it false once the bank's policy function confirms the review?
- **D9. Every pack outside the six LEAVES types is reviewed at pack level.** This covers DoA, PD, scorecard, LGD, pricing, workflow, assessment and auto-decision, as BANK_SUPPLIED; their values are the bank's. *Question:* review any of them leaf by leaf?

### The handoff must contain

The common brief's §1–§9, and also:
- **§1:** what each file holds and the counts per status (LEAVES packs × NOT_STATED / BANK_SUPPLIED / SOURCED_CONFIRMED / SOURCED_CHANGE / held).
- **§3:** "none", with both floors at `<cut>` and 430–439 lost.
- **§4:** both suites' counts, the shipped manifest's apply (if any), and the mutation proofs. If retrieval was refused, the network refusal, verbatim.
- **§6:** every SOURCED_CHANGE with its reference and quote, and every BANK_SUPPLIED leaf beyond item 3's list with its reason.
- **§7:**
  - what Tier 2(b) / Tier 3 left NOT_STATED;
  - the suites that hard-code a seeded IN-RBI figure, which an activated revision would move (for example `ExposureNormDefaults.java:6`, "EQUAL to what config-service's RulePackSeeder" ships, which `e2e_exposure_norm_escalation` asserts);
  - the follow-ups D1–D9 name.
- **§8:** D1–D9.
- **§9:** the text above.
- **The merge place.** Lane d merges after the four early lanes, in either order with lane a. After it, run `e2e_in_rbi_pack`, `e2e_pan_ckyc_domains`, `e2e_overlay_applier`, `e2e_base_posture --live` (untouched stack) and `check_client_content.py`.
