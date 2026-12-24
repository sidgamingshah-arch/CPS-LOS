# Fast build, week U3, lane d: brief

Read `docs/handoff/u3-brief-common.md` first; its rules bind this lane, and where this brief and it differ, it wins. It carries forward the U2 common brief's rules (`docs/handoff/u2-brief-common.md`, with its Revision 2): branch from `<cut>`, clean build when `helix-common/` changes, every migration with its PostgreSQL twin above the floor, no client named anywhere, the shared hot files edited only at the anchors below, `e2e_lifecycle_rekyc` LAST in `run_regression.py`.

**Lane d: the Account Aggregator (AA) consent lifecycle.** It covers:
- **A consent register.** One row per AA consent: purpose, FI types, data range, fetch type and frequency, validity, the customer's AA handle (encrypted, shown masked), the AA provider that issued it, and the G3 `CONSENT_RECORD` it rests on. States ACTIVE / PAUSED / REVOKED / EXPIRED, every transition an append-only event saying who and why. The terms never change: new terms are a new consent.
- **One governed policy.** `AA_CONSENT_POLICY/DEFAULT` (maker-checker, one validator in helix-common): the purposes and the G3 processing purpose each maps to, the FI types and which of them the shipped connector can land, the fetch types, the frequency units and caps. Shipped `active: false` and `illustrative: true`.
- **The fetch gate.** An AA fetch through the D3 hub happens ONLY inside a live consent of THIS counterparty that covers the FI types, the data range and the frequency, whose `CONSENT_RECORD` is still GIVEN. The consent handle the provider receives is the registered one, never a typed value. It goes only to the AA that issued it, with the subject minimised. The answer is handed to origination only if it is within the consent. Every refusal happens before any byte leaves.
- **Personal data.** The consent register and the landed AA statements are declared in their services' `PersonalDataCatalog`, with retention rules and the two purposes they serve.

**No figure moves.** No rating, price, capital, ECL, limit, exposure, routing, status, spread or counterparty master field is written. The lane calls no model. GSTN and every counterparty-owned domain behave byte-identically, unless a consent handle is typed for one of them, which is now refused. With the policy OFF (as shipped) no consent can be registered and no AA fetch happens. No AA provider is approved on base, so base behaviour is unchanged.

**Branch, block, handoff.** Branch `claude/ubi-u3-d-aa-consent`. Block `490`–`499`:
- counterparty `V109.490` (new tables) and `V109.491` (one nullable column on `external_data_calls`), each with its twin;
- origination `V106.490` (one nullable column on `external_data_records`) and its twin.

Config needs no migration. Config seeder `@Order(47)`. Suite `e2e_aa_consent` (on the contract stub). Handoff `docs/handoff/u3-lane-d.md`. Depends on no other U3 lane.

**What this lane builds on.** Anchors were read in the integration tree (product/base `b87fa35f` plus U2 lanes b, c, e, f). Re-check each one verbatim at `<cut>`. U2 lanes a and d are NOT on the cut (they run beside this week), so they do not move these anchors on your branch; the integrator reconciles them at the merge (common brief, "The cut").

- **Floors** (both lines, Flyway order).
  - counterparty `db/migration` and `db/migration-postgres` both top out at `V109.390__counterparty_home_branch.sql`.
  - origination both lines top out at `V106.390__loan_application_branch_code.sql`.
  - `ls` both lines again at `<cut>`. U3 lane e also writes a counterparty migration (`V109.500`), above this block; lane c writes none on counterparty. Lane d's versions sort below lane e's, which is safe only because the week reaches `main` as one pull request and its merged regression runs on a fresh data directory (common brief, "Migration blocks").
- **Seeder orders.**
  - Taken: 20–37, 40 (`DocumentAiDepthSeeder`), 42 (`ChargesSeeder`), 43 (`CommitteeMeetingSeeder`) and 60 (`FacilityTypeRegistry.java:92`). 38 and 41 are reserved and unused.
  - U3 claims 44–49 in lane order; lane d's is 47.
  - The pattern to copy: `CommitteeMeetingSeeder.java:25` `@Order(43)`, which runs the payload through the policy's `problems(RECORD_KEY, payload)` before `seedIfAbsent` (`:39`, `:46`), because `seedIfAbsent` does not validate. The policy's signature is `CommitteeMeetingPolicy.problems(String recordKey, Map<String, Object> payload)` (`CommitteeMeetingPolicy.java:64`).
- **The hub, the gate point** (counterparty `extdata/ExternalDataHub.java`).
  - Request records: `FetchRequest(providerCode, force, applicationRef, consentHandle, gstin, identifiers)` (`:139-141`) and `RetrieveRequest(counterpartyRef, domain, providerCode, applicationRef, consentHandle, gstin)` (`:144-146`).
  - `retrieve` (`:184-201`): person, `EXTERNAL_DATA_FETCH`, owner ORIGINATION else 400 `EXTERNAL_DATA_OWNED_ELSEWHERE`, `findByReference`, `inScope`, then `subject(cp, req.consentHandle(), req.gstin(), domain, null)` and `run(..., land=false)`. The counterparty `fetch` builds the same subject from the request's `consentHandle` for EVERY domain (`:174`).
  - `run` (`:339`).
    - Its `EXTERNAL_DATA_SUBJECT_INCOMPLETE` refusal names "(the customer's Account Aggregator consent handle)" for AA (`:348-354`).
    - An explicit `providerCode` makes the order `List.of(providerCode.trim())` (`:360-362`); otherwise the order is the routing.
    - `run` has exactly two callers, `fetch` (`:180`) and `retrieve` (`:199`).
    - Each provider gets an `Attempt` (`:380`), and the refusals before any byte leaves follow (`:381-431`).
    - The `Attempt` inner class (`:856-884`): the field `final ExternalDataCall row = new ExternalDataCall();` (`:857`), then the constructor (`:859-879`), which sets `startedAt` (`:877`). The same `Attempt` object reaches `reserve(a, …)` (`:444`), `callReserved(a, …)` (call `:451`, signature `:529-531`), `releaseIfUnfinished(a)` (`:453`) and `landOrHandOver(a, …)` (call `:597-598`, signature `:627-628`).
    - The request bytes are built at `:443` `byte[] body = requestBody(requestId, domain, p, subject);`.
    - The reservation is `:444` `String quotaRefusal = tx.execute(s -> reserve(a, p, code, period, body));`, and any refusal there is thrown as `EXTERNAL_DATA_QUOTA_EXHAUSTED` (`:445-448`).
  - `reserve` (`:483-506`).
    - Its first statement is `keyedLock.lock("external-data-quota", code + "|" + period);` (`:484`). Nothing registers `external-data-quota` statically: `lock` registers a namespace lazily (`KeyedLock.java:152-155`), while `lockAll` REFUSES an unregistered one with an `IllegalArgumentException`, on SQLite too (`:171-180`).
    - On a refusal it writes the refused row through `refuse(a, ...)`.
    - Otherwise it sets `requestSha256` (`:501`), `providerHost` and outcome `IN_FLIGHT` and saves the row (`:502-504`). A refused row therefore has `request_sha256` NULL.
  - `releaseIfUnfinished` (javadoc `:508-511`, method `:512-523`) DELETES an `IN_FLIGHT` row after an unexpected exception.
  - The call row's `outcome` is `@Column(nullable = false, length = 30)` (`ExternalDataCall.java:63-64`; `outcome varchar(30)` in `V109.97`).
  - The tail of `callReserved` (`:560-602`).
    - Evidence goes to the DMS before parsing (`:564`, `notStated(... "EVIDENCE_QUARANTINED" ...)` `:566`).
    - For a domain origination lands, the shared connector maps the answer only to decide fallback (`:578-582` `FinancialDataConnectors.forDomain(domain.builtIn()).map(...)`; the Landing is discarded). A `NO_RECORD` answer maps to a Landing with empty data (`FinancialDataConnectors.java:70-73`).
    - `landOrHandOver` follows (`:597-598`).
  - `subject()` (`:1118`) puts `consentHandle` for every domain (`:1127`).
  - `mask` (`:1187`) is public static and keeps the last 3 of ≥ 7 characters.
  - `requestBody` (`:1256-1272`) writes `contract`, `requestId`, `domain`, `providerCode`, `licenceReference`, `requestedAt`, and `subject` with null values dropped (`:1265`).
- **Call log.**
  - `ExternalDataCall.java`: table `external_data_calls` with indexes `providerCode,periodKey` / `counterpartyRef` / `chainUid` (`:22-25`); `requestSha256` `:88`, `startedAt` `:128`.
  - Quota count: `ExternalDataCallRepository.java:22-24`, `metered = true or outcome = 'IN_FLIGHT'`.
- **Controller.** `ExternalDataController.java` `@RequestMapping("/api/external-data")` (`:30`); `POST /retrieve` passes `X-Actor` and `X-Caller-Service` (`:70-75`).
- **Origination lands AA** (`origination/extdata/FinancialDataService.java`).
  - `FetchRequest(providerCode, force, applicationRef, consentHandle, gstin)` (`:71-73`).
  - `fetch` (`:75-127`).
    - The served-from-record shortcut (`:85-97`) answers `SERVED_FROM_RECORD` with NO hub call and NO consent check when the current record is FRESH.
    - The hub body carries `consentHandle` (`:103`); `hub.retrieve(body, who)` (`:105`); a non-RETRIEVED answer is passed on (`:106-108`).
    - The answer is mapped with `FinancialDataConnectors.forDomain(domain).map(...)` (`:117-119`), then landed (`:125-126`).
  - `land` takes `KeyedLock("financial-data-current", counterpartyRef + "|" + domain.name())`.
  - `FinancialDataRecord.java` maps table `external_data_records` (`:31-33`), with no consent column; `data` is a 60000 map (`:95-97`). The table came in at `V106.97` (both lines).
  - `ExternalDataHubClient` posts a map, so new body keys need no client change.
- **The shared shapes.**
  - helix-common `ingest/ExternalData.java:63-64` `AA("Account Aggregator bank statement", SourceSystem.ACCOUNT_AGGREGATOR, Owner.ORIGINATION, List.of("consentHandle"))`; `periodKey` `:175-178` (DAY or month only).
  - `FinancialDataConnectors.java` `forDomain` `:30-36`; the `Aa` connector (`:154-203`) requires `consentHandle`, `fipName`, `accountRef`, `currency`, `periodFrom` ≤ `periodTo`, `summary` and `monthly`. It reads `accountType` only as an optional field and has no FI type.
  - `ExternalDataDomains.java:54-55` `BUILT_IN_SUBJECT_KEYS` includes `consentHandle`.
- **G3** (helix-common `privacy/`).
  - `DataProtection.java`.
    - Constants `PURPOSE` / `CONSENT` (`:40-44`), `EVIDENCE_KINDS` (`:48-49`) and `NEVER_IN_SCOPE` (`:53-54`, the append-only trails).
    - The consent rule (`:93-118`): an ACTIVE purpose, evidence `{kind, reference}`, `givenAt`, `withdrawnAt` ≥ `givenAt`, optional `dataCategories`.
    - `consentStatus` (`:222-225`): WITHDRAWN once `withdrawnAt` has passed, else GIVEN.
  - `ConfigMasters` is the strict `listActive(type)` reader (named client `common.privacy-config-masters`, 2 s / 8 s, never throws, `Read(ok, records, reason)`).
  - `DataProtectionHubService.consents` (counterparty) matches a consent to `subjectRef` or `counterpartyRef`, and is 502 on an outage.
  - The validator: `DataProtectionMasterValidator.java:38-57`, which uses the ACTIVE purposes for a consent.
  - `DataProtectionSeeds.java`: category constants (`:14-28`) and `purposes()` (`:33-51`).
    - `CREDIT_APPRAISAL` lists `COUNTERPARTY_IDENTIFIERS, BENEFICIAL_OWNERS, DEAL_DOCUMENTS, DOCUMENT_TRANSLATIONS` and then the five individual categories.
    - `LOAN_MONITORING` lists `COUNTERPARTY_IDENTIFIERS, DEAL_DOCUMENTS`.
    - `retentionRules()` and `rule(...)` follow (`:53-115`).
  - The seeds are written by the absent-only loops of `MasterSeeder` (unchanged file).
  - An export shows an encrypted column decrypted (`DataProtectionService.java:576-582`, `plain()`), so an encrypted column on an export list leaves in the clear.
- **Catalogs.**
  - `CounterpartyPersonalData.java:19-60`: the `ENDED` rule and the `COUNTERPARTY_REF` match pattern. The UBO category's relationship clock and eligibility read through `counterparties` (`:47-56`). The list is returned at `:181`.
  - `OriginationPersonalData.java:20-51`: `return List.of(docs, tr);` (`:49`). It does NOT declare `external_data_records`, so landed AA statements are undeclared today.
- **The running-bank procedure precedent.** `e2e_individuals_lifecycle.py:868-935`.
  - `PROCEDURE_CATEGORIES`.
  - `purpose_add` APPENDS the individual categories at the end of a purpose's list.
  - `integrator` simulates a pre-feature install, then checks that a maker ≠ checker step lands EXACTLY on the fresh payload (order-sensitive).
- **Locks.** `KeyedLock.java:78` `NAMESPACES`, `register` `:116-126`; the pattern is `IndividualService.java:67` `public static final String IDENTITY = KeyedLock.register("individual-identity");`.
- **Personal identifiers.** `BlindIndex.forPurpose` / `index` (`BlindIndex.java:26-33`); `EncryptedStringConverter` on `Individual.java:36`.
- **A sweep.** `IndividualIdExpirySweep.java:53` `implements ScheduledSweep`.
- **Authorities.**
  - `ProtectedAction.java:300-301` `EXTERNAL_DATA_FETCH("external-data-fetch", Set.of("RM", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "COMPLIANCE", "PORTFOLIO")),`, then `:306` `EXTERNAL_DATA_QUOTA_OVERRIDE(...)`. The enum ends at `:478` `ORG_BRANCH_REASSIGN(...)`.
  - `MasterSeeder.java:949-953` seeds an `ACTION_ROLE` per constant (absent-only), so a new constant needs no seeder edit. Its record is IN_FORCE in the base posture, and the declarations are one line per key with no wildcard: `u1-a.json:21-109` lists the keys that existed then, and later lanes add their own (`u1-f.json`, `u2-e.json`). So `aa-consent-manage` needs its own line in `u3-d.json` (item 7).
  - `LoginPolicy.java:101-110` lists the actions step-up does not enforce. A gate that calls `directory.require` gets step-up for free.
- **Master gate.** `MasterController.java:103` `private void gate(...)`; the static-validator lines are `:172` `ChannelIntakePolicy.validate(...)` and `:173` `CbsEndpointPolicy.validate(...)`. It is called at submit (`:226`), bulk (`:240`) and approval (`:263`).
- **UI.**
  - `Masters.tsx:169-172` (`EXTERNAL_DATA_PROVIDER`, `EXTERNAL_DATA_ROUTING`).
  - `api.ts:807` `export const externalData = {`; `fetchFinancial` (`:833-835`), whose body type is `{ force?, consentHandle?, applicationRef? }`.
  - `ExternalDataPanel.tsx`: `FETCH_ROLES` `:25`; the AA dialog's single free-typed field `{ name: "consentHandle", label: "Customer consent handle", required: true }` (`:71`), sent at `:56`. `Counterparties.tsx:2345` mounts the panel on the `external-data` tab.
  - `DataProtection.tsx:136-180` captures and withdraws `CONSENT_RECORD`s (its fields carry no `dataCategories`).
- **The stub** (`scripts/external_data_stub.py`, NOT edited).
  - `DOMAINS` includes `"aa"` (`:56`); `EXTRA = {}` (`:61`).
  - The AA sample (`:152-161`) echoes `subject.consentHandle`, `accountType: "CURRENT"`, `currency: "INR"`, `periodFrom` = the first of the month twelve months back, and `periodTo` = the 28th of the previous month (`_months_back` `:96-102`).
  - The `"aa"` branch returns BEFORE `EXTRA` is consulted (`:204-205`), so an AA variant cannot go in `EXTRA`.
  - The handler calls the module-global `sample(...)` at request time (`:297`), so a suite varies AA answers by wrapping `XS.sample` at run time.
- **Suites this lane must keep green.**
  - `e2e_connector_hub.py` §9 (`:479-523`).
    - `:509-511` expects a 409 naming "consent" with no hit for AA without a handle.
    - `:512-516` lands AA on the FREE-TYPED handle `"AA-CONSENT-0001"` and asserts the stub saw it.
  - `e2e_report_intelligence.py:430-441` lands AA with `{"applicationRef": ref, "consentHandle": "AA-CONSENT-E2"}` as `analyst.user`.
  - Both break under the gate; item 6 updates them.
  - `e2e_data_sources_config.py:50` pins the AA domain record (unchanged by this lane).
- **Registration.** `run_regression.py:280` (`e2e_connector_hub`, whose description says "AA consent 409") and `:281` `e2e_report_intelligence`. `e2e_lifecycle_rekyc` is last (`:336`, guarded at `:382`).
- **Docs.** `INTEGRATIONS.md` §2d: the AA row `:254`, "Why GSTN and AA land in origination" `:256-262`, and the request shape `:284-292`, whose MCA example lists `consentHandle` in the subject.
- **Migration proof precedent.** `u1-lane-f.md:50`: a store is built at the floor, populated, then booted at the head. Every row is byte-identical, the new column is NULL, and the API JSON carries no key.
- **No name collision.** `AA_CONSENT_POLICY`, `aa_consents`, `aa-consent`, `AaConsent`, `AA_STATEMENTS` and `AA_CONSENTS` appear nowhere in the code. The build plan names `AA_CONSENT_POLICY` (`BUILD-PLAN-U1-U5.md:265`).

## Priority and cut lines

- **Tier 1 (must ship):** items 1–7. The policy, the register and its transitions, the hub gate (consent lookup, liveness, cover, frequency, the request block, the answer check, the subject narrowing), the origination side, the catalog declarations WITH their two retention rules (`AA_CONSENTS`, `AA_STATEMENTS`), the existing suites updated, the base-posture declaration, the suite's Tier-1 sections and the docs. The gate ships ON: there is no switch that lets an AA fetch run without a consent.
- **Tier 2:** item 8 (the two purposes and the running-bank procedure), item 9 (the expiry / withdrawal sweep) and item 10 (the consent panel and the fetch picker).
- **Tier 3 (cut first):** item 11 (the domain validator refusing `consentHandle` on a configured domain) and item 12 (the browser suite).
- **Cutting.** Cut Tier 3, then item 10, then item 9, then item 8.
  - Without item 9 the gate still DERIVES expiry and withdrawal on every fetch and records the transition then.
  - Without item 10 the shipped AA dialog still works when a person types a REGISTERED handle; a free-typed unregistered one is refused.
  - Never cut items 1–7.
  - Never cut the `ACTION_ROLE` base-posture line: `e2e_base_posture` fails without it.
  - Never cut the catalog declarations: CLAUDE.md requires a new borrower-side personal-data table to be declared.
  - Never cut the two retention rules: without them an erasure assessment of either category reads ERASABLE ("No retention obligation is recorded", `DataProtectionService.java:314-338`), so a consent — the evidence of the lawful basis — could be erased while its statements are kept.

## Items

### Tier 1

**Item 1 — `AA_CONSENT_POLICY`, its validator, seed and catalogue entry.**
- **New `helix-common/src/main/java/com/helix/common/ingest/AaConsentPolicy.java`.** It has a record `(purposes, fiTypes, accountTypes, fetchTypes, frequencyUnits, maxFrequencyValue, maxValidityMonths, maxRangeMonths, customerHandlePattern, active, illustrative, version)`, plus `TYPE = "AA_CONSENT_POLICY"` and `RECORD_KEY = "DEFAULT"`, `static List<String> problems(String recordKey, Map<String,Object> payload)` (the `CommitteeMeetingPolicy` shape, so the key rule below is checked by the seeder and the reader too), `static void validate(String masterType, String recordKey, Map<String,Object> payload)` (400 listing every problem) and `static AaConsentPolicy of(Map<String,Object>, int version)`. The payload is CLOSED, so an unknown top-level key is 400. The rules:
  - the key is `DEFAULT`;
  - `active` is a boolean and required;
  - `purposes` is a non-empty list of `{code, label, processingPurpose}`, codes unique and matching `^[A-Z][A-Z0-9_]{1,39}$`;
  - `fiTypes` is a non-empty list of `{code, label, landable}`, codes unique. `landable: true` is allowed ONLY for codes in `LANDABLE = Set.of("DEPOSIT")`, because the shipped `Aa` connector lands a deposit-account statement and nothing else. At least one FI type is landable;
  - every value of `accountTypes` (map `accountType → FI type`) names a listed FI type;
  - `fetchTypes` is a non-empty subset of `ONETIME` / `PERIODIC`, and `frequencyUnits` a non-empty subset of `DAY` / `MONTH` / `YEAR`;
  - `maxFrequencyValue` is 1–31, `maxValidityMonths` 1–60 and `maxRangeMonths` 1–120;
  - `customerHandlePattern` is anchored (`^…$`), compiles and is ≤ 200 characters.

  Whether each `processingPurpose` is an ACTIVE `PROCESSING_PURPOSE` is checked where it is used (item 2), not here: the validator is static, like `ChannelIntakePolicy`.
- **The gate hook.** Add to `MasterController.gate()` directly after `:173` (`CbsEndpointPolicy.validate`): `com.helix.common.ingest.AaConsentPolicy.validate(masterType, recordKey, payload);` with a one-line comment.
- **New `config-service/.../seed/AaConsentSeeder.java`, `@Order(47)`.** It seeds `AA_CONSENT_POLICY/DEFAULT`, global, `active: false`, `illustrative: true`, after `problems(RECORD_KEY, payload)` is empty (else it refuses to seed and logs). The payload:
  - purposes `{AA_CREDIT_APPRAISAL → CREDIT_APPRAISAL}` and `{AA_LOAN_MONITORING → LOAN_MONITORING}`, labelled illustrative. The bank replaces the codes with the ones its AA uses; the brief asserts no specification's code list;
  - fiTypes `[{DEPOSIT, "Deposit account statement (savings or current)", landable: true}]`;
  - accountTypes `{CURRENT: DEPOSIT, SAVINGS: DEPOSIT}`;
  - fetchTypes both; frequencyUnits `DAY`, `MONTH`, `YEAR`;
  - `maxFrequencyValue` 4, `maxValidityMonths` 12, `maxRangeMonths` 24;
  - customerHandlePattern `^[A-Za-z0-9._-]{1,64}@[A-Za-z0-9.-]{1,40}$`.

  Absent-only, like every seed.
- **The policy reader** (counterparty, `aaconsent/AaConsentPolicyReader`).
  - It reads ONLY the global `DEFAULT` STRICTLY (`ConfigMasters.listActive`): an outage is 502 `AA_CONSENT_UNREADABLE`, nothing stored or sent. A jurisdiction-scoped record is never read as the policy: an ACTIVE `AA_CONSENT_POLICY` record that carries a jurisdiction makes the read refuse, 409 `AA_CONSENT_POLICY_NOT_GLOBAL`, nothing stored or sent (the U2 pattern for a global-only master).
  - `AaConsentPolicy.requireGlobal(masterType, recordKey, jurisdiction)` (400 for a jurisdiction) is written in the helix-common class and called by nothing on this branch. Its two `MasterDataService` lines (after the `CommitteeMeetingPolicy.requireGlobal` calls, `:112` in `submit` and `:183` in `approve`) are proposed in handoff §9; the integrator adds them (common brief, "Global-only masters").
  - It re-runs `problems(RECORD_KEY, payload)` on what it reads: an invalid record is 409 `AA_CONSENT_POLICY_INVALID`, and `active: false` is 409 `AA_CONSENT_POLICY_OFF`.
  - It reuses helix-common `ConfigMasters` (the existing named client `common.privacy-config-masters`, as `DataProtectionHubService.java:92` builds it), so the lane adds no HTTP client and no `HTTP-CLIENT-INVENTORY` row.
  - It pins the record's version on what it decides.
- **Catalogue.** In `Masters.tsx` after the `EXTERNAL_DATA_ROUTING` entry (`:171-172`): `{ key: "AA_CONSENT_POLICY", label: "Account Aggregator consent policy", family: "Initiation, KYC & Screening", note: "The purposes, FI types, fetch frequency and validity an Account Aggregator consent may state; off as shipped." }`. U1e's catalogue check fails a seeded type the catalogue misses, so this is never cut.
- **Base posture.** The record classes ILLUSTRATIVE (`e2e_base_posture.py:131-135` `master_class`: one of the `OFF_KEYS` (`:65`) false and `illustrative` true), so no in-force declaration is needed for it.

**Item 2 — the consent register (counterparty).**
- **The migration.** `V109.490__u3d_aa_consents.sql` and its twin `db/migration-postgres/V109.490__u3d_aa_consents.sql` (`text`, `bigint`, `timestamptz`, `date`, index columns `NULLS FIRST`). Two NEW tables, so no rows-present proof is needed; say so in the handoff.
  - **`aa_consents`.** Columns:
    - `id`, `reference` (`AAC-<id>`) and `counterparty_ref`;
    - `aa_provider_code`: an `EXTERNAL_DATA_PROVIDER` of domain AA;
    - `consent_handle`: the AA's handle, in clear, ≤ 120. It is not personal data, it is what the provider receives, and it already sits in the landed `data`;
    - `customer_handle`: `EncryptedStringConverter`, the person's AA handle, sized for the ciphertext (length 2000, as `Individual.full_name`, `Individual.java:36-37`);
    - `customer_handle_index`: a `BlindIndex.forPurpose("aa-consent.customer-handle")` of the trimmed, lower-cased handle, nullable so that anonymisation can clear it;
    - `customer_handle_masked`: `ExternalDataHub.mask`;
    - `purpose_code`, and `processing_purpose` (the G3 code it mapped to);
    - `fi_types`: a JSON list (`StringListConverter`);
    - `data_from`, `data_to`, `consent_start` and `consent_expiry` (dates, UTC, expiry inclusive);
    - `fetch_type`, `frequency_unit` and `frequency_value`;
    - `consent_record_key`, `consent_record_version`, and the `evidence_kind` / `evidence_reference` quoted from that CONSENT_RECORD;
    - `policy_version`;
    - `status`, `status_changed_at`, `registered_by`, `registered_at` and `created_at`.

    The unique index `ux_aa_consent_handle (aa_provider_code, consent_handle)` is on BOTH lines, both columns NOT NULL. There are also indexes on `counterparty_ref` and `customer_handle_index`.
  - **`aa_consent_events`** (append-only). Columns: `id`, `consent_id`, `consent_ref`, `seq`, `from_status` (null on registration), `to_status`, `actor`, `actor_type` (HUMAN / SYSTEM), `source` (`REGISTERED`, `MANUAL`, `CONSENT_RECORD_WITHDRAWN`, `EXPIRY`), `reason` and `occurred_at`. The unique index `ux_aa_consent_event_seq (consent_id, seq)` is on both lines. Nothing ever updates or deletes a row.
- **New package `com.helix.counterparty.aaconsent`.** It holds the `AaConsent` / `AaConsentEvent` entities (Lombok), the repositories, `AaConsentService` and `AaConsentController` (`@RequestMapping("/api/aa-consents")`, reached through the gateway's existing `/counterparty` route).
- **The lock namespace.** `public static final String LOCK = KeyedLock.register("aa-consent");`. Its keys are `handle/<provider>|<handle>` (registration) and `ref/<AAC-n>` (every transition and every fetch reservation). The clear customer handle is never a key, never logged or audited, and never returned.
- **The reference.** It is built with `String.format("AAC-%d", id)`. No AA consent reference reaches a prompt: the lane calls no model. Handoff §9 names `AAC` so the integrator may add it to `PromptNormaliser.PREFIXES` if they prefer a literal; the lane does not edit that file. Because `e2e_llm_cassette`'s grep (`:90`, the literal `"<PFX>-" +`) cannot see a formatted generator, handoff §9 also says: a later change that puts an AA consent reference into any prompt adds `AAC` to `PREFIXES` first. Nothing in this lane may (no model call; copilot reads no external data).
- **New `ProtectedAction.AA_CONSENT_MANAGE("aa-consent-manage", Set.of("RM", "CREDIT_OPS", "COMPLIANCE"))`.** Insert it directly AFTER `EXTERNAL_DATA_QUOTA_OVERRIDE` (`:306`), with javadoc, NOT at the enum's end, where other U3 lanes append. It is a HARD gate and person-only.
- **`POST /api/aa-consents` (register).** X-Actor is required (400), a non-person is 403 `forbiddenAutonomy`, and `directory.require(who, AA_CONSENT_MANAGE)` applies. Body: `{counterpartyRef, aaProviderCode, consentHandle, customerHandle, purposeCode, fiTypes, dataFrom, dataTo, consentStart, consentExpiry, fetchType, frequency {unit, value}, consentRecordKey}`. Every remote read runs OUTSIDE the write transaction and before it:
  - **The policy.** Item 1's reader: off 409, invalid 409, outage 502.
  - **The counterparty.** Unknown 404. A CLOSED / DROPPED / DISCARDED counterparty is 409 `AA_COUNTERPARTY_NOT_LIVE`.
  - **The provider.** It is read from the registry strictly: absent, or not of domain AA, is 409 `AA_CONSENT_PROVIDER_NOT_AA`. Approval is NOT required to register; approval is checked at fetch, by the hub, as today.
  - **The terms**, against the policy.
    - The purpose and every FI type must be listed (400 `AA_CONSENT_TERMS`, naming each problem).
    - Data range: `dataFrom` ≤ `dataTo` ≤ `consentExpiry`, a span ≤ `maxRangeMonths`.
    - Validity: `consentStart` ≤ `consentExpiry`, ≤ `maxValidityMonths` long, `consentExpiry` not in the past.
    - The fetch type is listed. `ONETIME` takes no frequency, or exactly `{value: 1}`. `PERIODIC` needs a unit from `frequencyUnits` and a value in 1..`maxFrequencyValue`.
    - The customer handle matches the pattern: 400 naming the field, never echoing the value.
  - **The G3 link** (strict, `ConfigMasters.listActive("CONSENT_RECORD")`, with `PROCESSING_PURPOSE` read the same way). Each failure is a 409, and the order is fixed:
    - no ACTIVE record with that key: `AA_CONSENT_RECORD_NOT_FOUND`;
    - two lines of the key: `AA_CONSENT_RECORD_AMBIGUOUS`;
    - `DataProtection.consentStatus` is WITHDRAWN: `AA_CONSENT_RECORD_WITHDRAWN`;
    - its `counterpartyRef` / `subjectRef` is not this counterparty (the hub's own matching rule): `AA_CONSENT_RECORD_SUBJECT`;
    - its `purpose` is not the policy's `processingPurpose` for `purposeCode`: `AA_CONSENT_RECORD_PURPOSE`;
    - that purpose is not ACTIVE: `AA_PURPOSE_NOT_ACTIVE`;
    - its `dataCategories` are stated and lack `AA_STATEMENTS`: `AA_CONSENT_RECORD_SCOPE`;
    - `consentStart` is before its `givenAt` date: `AA_CONSENT_BEFORE_RECORD`.

    An outage is 502 `AA_CONSENT_UNREADABLE` and nothing is stored.
  - **The write.** One transaction whose FIRST statement is `keyedLock.lock(LOCK, "handle/" + provider + "|" + handle)`. A held handle is 409 `AA_CONSENT_HANDLE_TAKEN`; the unique index backs it on PostgreSQL, and a loser's 23505 is 409. It then inserts the consent ACTIVE, with `consent_record_version` and `policy_version` pinned, and event `seq` 1 (`null → ACTIVE`, HUMAN, `REGISTERED`, reason "registered on CONSENT_RECORD <key> v<n>, evidence <kind> <ref>"). Audit `audit.human("AA_CONSENT_REGISTERED", "AaConsent", ref, ...)` carries the masked handle only.
- **Reads** (a person holding `external-data-fetch` OR `aa-consent-manage`; X-Actor 400, non-person 403).
  - **`GET /api/aa-consents?counterpartyRef=&status=`** lists consents. Each entry carries `effectiveStatus` (item 3), the masked customer handle and the terms.
  - **`GET /api/aa-consents/{ref}`** adds:
    - the event trail;
    - the live `CONSENT_RECORD` state, read fail-soft: `{key, pinnedVersion, currentVersion, status}` or `NOT_STATED` with the reason;
    - `fetches: {windowFrom, used, allowed, nextAllowedAt}`, counted exactly as the gate counts (item 4).
  - A view never carries `customer_handle` or `customer_handle_index`.
- **Personal data** (Tier 1: a new borrower-side table must be declared). `CounterpartyPersonalData` gains category `AA_CONSENTS` (a constant in `DataProtectionSeeds`) on `aa_consents`, appended to the list at `:181`.
  - Export columns: `reference`, `counterparty_ref`, `aa_provider_code`, `consent_handle`, `customer_handle_masked`, `purpose_code`, `fi_types`, `data_from`, `data_to`, `consent_start`, `consent_expiry`, `fetch_type`, `frequency_unit`, `frequency_value`, `consent_record_key`, `status` and `registered_at`. NEVER `customer_handle` (an export shows an encrypted column DECRYPTED, `DataProtectionService.java:576-582`) and never `customer_handle_index`. This follows the individuals register, which exports `national_id_masked` and never the clear ID, its index or its fingerprint (`CounterpartyPersonalData.java:57-59`, `:86-87`).
  - Anonymise: `customer_handle` and `customer_handle_masked` become `[ANONYMISED]`; `customer_handle_index` becomes NULL (a `null` value in the anonymise map, as the individuals category clears `id_index`, `:80`).
  - Clock and eligibility follow the counterparty's relationship, as the UBO category does (`:47-56`). Match `COUNTERPARTY_REF` `counterparty_ref = ?`. Not deletable.
  - **Its retention rule ships with the declaration (Tier 1).** With no `RETENTION_RULE` for a category, an erasure assessment of an ended relationship reads ERASABLE, "No retention obligation is recorded" (`DataProtectionService.java:314-338`). A consent is the evidence of the lawful basis of the statements fetched under it, so it must not be erasable while they are kept. `DataProtectionSeeds.retentionRules()` gains `AA_CONSENTS`: 2920 days ANONYMISE, clock "the relationship ends (the counterparty is CLOSED, DROPPED or DISCARDED; its last activity date)", obligation "evidence of the lawful basis of the Account Aggregator statements fetched under it, kept as long as they are (illustrative)", minimum 2920, `illustrative: true`. It is a new key, so the absent-only loop of `MasterSeeder` inserts it on a running bank too. Declare it in `u3-d.json` (item 7).
  - `aa_consent_events` is a trail like `audit_events`, which records the same reasons. It is NOT declared; say so in handoff §6. The UI hint asks for an operational reason, not personal detail.

**Item 3 — transitions, append-only, who and why.**
- **The endpoints.** `POST /api/aa-consents/{ref}/pause`, `/resume` and `/revoke`, each `{reason}`.
  - The caller: X-Actor 400, a non-person 403, `aa-consent-manage` required, a blank reason 400.
  - Allowed moves: ACTIVE → PAUSED, PAUSED → ACTIVE (resume), and ACTIVE | PAUSED → REVOKED. REVOKED and EXPIRED are terminal. Any other move is 409 `AA_CONSENT_TRANSITION_REFUSED`, naming from → to.
  - A resume first re-reads the `CONSENT_RECORD` strictly, outside the transaction. If it is withdrawn, the consent is revoked (below) and the resume is 409. If the consent has expired, the resume is 409.
- **The transaction.** It starts with `keyedLock.lock(LOCK, "ref/" + ref)` and only then reads the consent, so it is never a stale managed instance. It then appends the next event (`seq` = max + 1) and moves `status` / `status_changed_at`. Audit: `AA_CONSENT_PAUSED` / `_RESUMED` / `_REVOKED`, HUMAN.
- **Derived states** (`AaConsentState.effective(consent, today)`, one rule used by every read, the gate and the sweep).
  - EXPIRED when `today > consent_expiry` (UTC). Not yet in force when `today < consent_start`, read as ACTIVE with `notBefore`.
  - The first WRITE path that meets a derived EXPIRED, or a withdrawn `CONSENT_RECORD`, appends the event under the same lock, with SYSTEM as `system.counterparty-service` and source `EXPIRY` / `CONSENT_RECORD_WITHDRAWN`. It is idempotent: a terminal consent gets no second event. Audit `AA_CONSENT_EXPIRED` / `AA_CONSENT_REVOKED` (SYSTEM).
  - A GET never writes.

**Item 4 — the fetch gate in the hub (counterparty).** A new `aaconsent/AaConsentGate` holds the logic; `ExternalDataHub` gains only the call sites below.
- **The requests.** `RetrieveRequest` (`:144-146`) gains trailing components `consentRef`, `fiTypes` (List), `dataFrom` and `dataTo`. Every existing construction site is updated.
- **In `retrieve`, for the built-in AA domain only** (`domain.builtIn() == ExternalData.Domain.AA`), after `inScope` and BEFORE `subject(...)`. The checks, in this order (each one a 409 ending "nothing was sent", unless noted):
  - **Consent identification.**
    - No `consentRef` or `consentHandle`: `AA_CONSENT_REQUIRED`. It still names "consent", so `e2e_connector_hub.py:509-511` stays true.
    - Both given and disagreeing: 400 `AA_CONSENT_AMBIGUOUS`.
    - A handle no consent holds (of the given `providerCode`, else of any AA provider): `AA_CONSENT_NOT_REGISTERED`.
    - A handle held by consents of two AA providers, with no `consentRef` or `providerCode` to choose between them (the unique index is per provider): 400 `AA_CONSENT_AMBIGUOUS`, naming neither consent.
    - A consent of another counterparty: `AA_CONSENT_OTHER_COUNTERPARTY` (whose it is, is not said).
  - **The counterparty.** CLOSED / DROPPED / DISCARDED: `AA_COUNTERPARTY_NOT_LIVE`.
  - **Policy and G3** (strict reads, outside any transaction).
    - The policy is OFF: `AA_CONSENT_POLICY_OFF`. A config outage: 502 `AA_CONSENT_UNREADABLE`.
    - The `CONSENT_RECORD` was withdrawn: the consent is REVOKED (item 3), then `AA_CONSENT_RECORD_WITHDRAWN`.
    - The record is missing, its subject or purpose moved, or a later version states `dataCategories` that no longer include `AA_STATEMENTS`: `AA_CONSENT_RECORD_MISMATCH`, with no state change.
    - The purpose is no longer ACTIVE: `AA_PURPOSE_NOT_ACTIVE`.
  - **Liveness.** The effective state is not ACTIVE, or the consent is not yet in force: `AA_CONSENT_NOT_LIVE`, naming the state. A derived EXPIRED records itself (item 3).
  - **The provider.** A `providerCode` other than the consent's: `AA_CONSENT_PROVIDER_MISMATCH`. Otherwise `run` is called with the consent's `aa_provider_code` as the ONLY provider, so the routing order is never followed for AA. A consent handle issued by one AA is never sent to another.
  - **The cover.**
    - The requested FI types (default: the consent's FI types that the CURRENT policy marks landable) must be ⊆ the consent's: `AA_CONSENT_FI_TYPE_NOT_COVERED`. A requested type the policy does not mark landable is 400 `AA_FI_TYPE_NOT_LANDABLE`.
    - The requested range (default: `[data_from, min(data_to, today)]`) must lie within `[data_from, data_to]`: `AA_CONSENT_RANGE_NOT_COVERED`.

  Each of these refusals is audited `AA_FETCH_REFUSED` (HUMAN, subject `Counterparty/<ref>`, the code, the consent ref when one was identified) in its own short transaction. Like `EXTERNAL_DATA_SUBJECT_INCOMPLETE` today, it writes no call-log row, because no provider was chosen.
- **The subject is minimised for AA.** `{cpsReference, consentHandle: <the consent's handle>, country}` only. No legal name, PAN, CIN, GSTIN or registration number goes to an AA. For every OTHER domain, `subject()` no longer copies a consent handle; one supplied in the request is 400 `AA_CONSENT_HANDLE_NOT_FOR_DOMAIN` (counterparty `fetch` at `:174` and the GSTN `retrieve`). With no handle supplied, every other domain's request bytes are byte-identical.
- **The ticket.** The gate returns an `AaConsentGate.Ticket` (consent ref, handle, the requested FI types and range, frequency, the window, the policy version and the pinned policy's `accountTypes` map). `run` gains a trailing nullable `Ticket aa` parameter; `fetch` (`:180`) passes `null`, `retrieve` (`:199`) passes the gate's ticket for AA and `null` otherwise.
  - **The ticket rides on the attempt, so no other signature changes.** `Attempt` gains ONE nullable field, `AaConsentGate.Ticket aa;`, directly after `final ExternalDataCall row = new ExternalDataCall();` (`:857`). `run` sets it with ONE line, `a.aa = aa;`, directly after the `Attempt` construction (`:380`). `reserve`, `releaseIfUnfinished`, `callReserved` and `landOrHandOver` read `a.aa`; their signatures (`:483`, `:512`, `:529-531`, `:627-628`) and their call sites (`:444`, `:451`, `:453`, `:597-598`) are NOT edited. Leave the `Attempt` constructor body (`:859-879`) alone: U3 lane e adds its `wireMapping` stamp there (after `:874`).
  - **Register the quota namespace.** `lockAll` refuses a namespace that is not registered (`KeyedLock.java:171-180`, on SQLite too), and `external-data-quota` is only registered by the first `lock()` call (`:152-155`). So `AaConsentGate` declares `static final String QUOTA_NS = KeyedLock.register("external-data-quota");` (the same literal as `:484`) beside `aa-consent`. Without it, an AA reservation made before any other domain's reservation since the boot is a 500. Suite §E proves it (its first admitted fetch is the private counterparty's first reservation), and mutation 10 breaks it.
- **Frequency, counted on the hub's own call log.**
  - **The migration.** `V109.491__u3d_call_aa_consent_ref.sql` and its twin: `ALTER TABLE external_data_calls ADD COLUMN aa_consent_ref` (nullable, ≤ 40), and `CREATE INDEX idx_xdata_call_aa_consent ON external_data_calls (aa_consent_ref, started_at)`. `ExternalDataCall` gains `aaConsentRef`. It touches an existing table, so it needs a rows-present proof (suite §J).
  - **In `reserve`, for an AA attempt only** (`a.aa != null`). The first statement becomes ONE `keyedLock.lockAll(List.of(new KeyedLock.Key(LOCK, "ref/" + ref), new KeyedLock.Key(QUOTA_NS, code + "|" + period)))`. Non-AA attempts keep the single `lock` at `:484`, unchanged.
    - It then sets `aaConsentRef` on the row, so a row refused below names its consent too. A refused row has no `request_sha256` (`:501` is reached only on the admit path), so it is never counted.
    - Then it re-reads the consent and refuses unless it is effectively ACTIVE: outcome `AA_CONSENT_NOT_LIVE` through `refuse(a, ...)`. This closes the window between the `retrieve` check and the send; a revoke committed first wins.
    - Then it counts rows with this `aa_consent_ref`, `request_sha256 IS NOT NULL` and `started_at` inside the window. That is every request that left, or may have left, the bank, whatever the answer.
      - A PERIODIC consent uses a ROLLING window `(now − 1 unit, now]` (UTC, the calendar unit).
      - A ONETIME consent counts over its whole life, with limit 1.
    - When the count is at the limit, the refused row's outcome is `AA_CONSENT_FREQUENCY_EXHAUSTED`, with a message naming used / allowed and when the next request is allowed. The caller at `:445-448` throws THAT code, not `EXTERNAL_DATA_QUOTA_EXHAUSTED`: it reads the refused row's outcome. That outcome is exactly 30 characters, the column's limit (`ExternalDataCall.java:63-64`); `AA_CONSENT_NOT_LIVE`, `OUTSIDE_CONSENT` and `ABANDONED` fit too. Add no longer outcome.
    - Otherwise the quota check runs as today, and the IN_FLIGHT row is saved with `aaConsentRef`.

    `startedAt` is set in the `Attempt` constructor (`:877`), so it is on the row before `reserve` runs.
  - **`releaseIfUnfinished`.** For a row with `aaConsentRef` it sets outcome `ABANDONED` (not metered, so the quota count is unchanged) instead of deleting it, so a request that may have left still counts against the consent.
- **The request bytes.** For an AA ticket only, the request gains a top-level `"fiRequest": {"consentHandle": …, "fiTypes": […], "dataRange": {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}}`, directly after `subject`.
  - **Lane d does not edit `requestBody`** (`:1256-1272`): U3 lane e owns its body this week (its wire-mapping branch). Lane d wraps the call site instead: `:443` becomes `byte[] body = AaConsentGate.withFiRequest(json, requestBody(requestId, domain, p, subject), aa);`.
  - `AaConsentGate.withFiRequest` returns the bytes unchanged when `aa` is null. Otherwise it reads them back into a `LinkedHashMap`, refuses (500, nothing sent) unless `contract` is `ExternalData.REQUEST_CONTRACT`, puts `fiRequest` directly after `subject`, and writes the map again. No AA provider can carry a wire mapping (lane e's catalogue has none for AA), so an AA request is always canonical.
  - The request sha (`reserve`, `:501`) is taken over these final bytes, unchanged. Every other domain's bytes are unchanged. The customer handle is never sent.
- **The answer must be within the consent.** At `callReserved` `:578-582`, keep the Landing the shared connector returns. For an AA ticket, the new helix-common `ingest/AaConsentTerms.outside(landing, data, terms)` checks the raw answer's `data` (the `Aa` connector's canonical data drops `fiType`). `terms` is a helix-common record `AaConsentTerms.Terms(consentHandle, fiTypes, dataFrom, dataTo, accountTypes)`: the hub builds it from the ticket, origination with `Terms.of(answer.aaConsent)`. helix-common never sees the counterparty `Ticket` type. The checks:
  - `data.consentHandle` equals the terms';
  - `periodFrom` / `periodTo` lie within the requested range;
  - the FI type is in the requested types: `data.fiType` when stated, else `accountTypes[data.accountType]` from the pinned policy, else `FI_TYPE_NOT_STATED`.

  A `NO_RECORD` answer carries no data (`FinancialDataConnectors.java:70-73`): it is not outside the consent, it is handed over as today, and it counts against the frequency like every request that left.

  An answer outside the consent is an outcome `OUTSIDE_CONSENT` on the call row (metered: the AA answered). It is audited `AA_ANSWER_OUTSIDE_CONSENT` (SYSTEM, subject `AaConsent/<ref>`, the reason only, no figures). It returns `notStated(chain, cp, domain, "AA_ANSWER_OUTSIDE_CONSENT", reason, attempts)` and is never handed over. The evidence stays in the DMS, as for every answer. There is no fallback: the consent names one provider.
- **The handover.** A RETRIEVED AA answer carries `aaConsent: {reference, consentHandle, fiTypes, dataFrom, dataTo, accountTypes, policyVersion}`, the ticket's terms, so origination re-runs the SAME rule. The `accountTypes` map is load-bearing: the shipped answer states `accountType` and no `fiType`, so without the map origination would read every such statement as `FI_TYPE_NOT_STATED` and land nothing. It is ONE line in the `!land` branch of `landOrHandOver`, directly after `out.put("contractVersion", p.contractVersion());` (`:714`) and before `return out;`. U3 lane e edits the `EXTERNAL_DATA_FETCHED` detail just above it (`:702-708`) and `provenance` (`:1109-1114`); leave both alone.

**Item 5 — origination.**
- **The request.** `FinancialDataService.FetchRequest` gains `consentRef`, `fiTypes`, `dataFrom` and `dataTo`, all sent in the hub body. `FinancialDataController`'s request type follows; the record is the controller's body.
- **No served-from-record for AA.** The served-from-record shortcut (`:85-97`) is skipped for `Domain.AA`: every AA request goes to the hub and its consent gate, so a FRESH record is never served past a paused, revoked or expired consent. GSTN is unchanged.
- **Defence in depth.** On a RETRIEVED AA answer, after the mapping at `:117-119`, `AaConsentTerms.outside(landing, payload.data, AaConsentTerms.Terms.of(answer.aaConsent))` runs again. An AA answer with no `aaConsent` block is refused the same way (it did not come through the gate). A mismatch is 409 `AA_ANSWER_OUTSIDE_CONSENT`, nothing is landed, and it is audited `AA_ANSWER_OUTSIDE_CONSENT` on origination's trail. The hub should already have stopped it.
- **The record.**
  - **The migration.** `V106.490__u3d_record_aa_consent_ref.sql` and its twin: `ALTER TABLE external_data_records ADD COLUMN aa_consent_ref` (nullable, ≤ 40). `FinancialDataRecord` gains `aaConsentRef`. It touches an existing table, so it needs a rows-present proof (suite §J).
  - `land` stamps it from the answer. `view` adds `aaConsentRef` only when non-null, so a GSTN record's JSON is unchanged.
- **Personal data.** `OriginationPersonalData` gains category `AA_STATEMENTS` (a constant in `DataProtectionSeeds`) on `external_data_records` with baseWhere `domain = 'AA'`, so landed AA statements are declared at last.
  - Export: `counterparty_ref`, `application_ref`, `provider_code`, `provider_reference`, `as_of`, `fetched_at`, `aa_consent_ref`, `summary` and `data`.
  - Anonymise `data` → `{"anonymised":true}` AND `summary` → `{"anonymised":true}`. The `Aa` connector writes `fipName` and `accountRef` into the summary as well as into the data (`FinancialDataConnectors.java:186-197`), so keeping the summary would keep the account identifier. Only a DECLINED / WITHDRAWN application's statements are ever eligible (below), so no live triangulation reads a cleared summary.
  - **Its retention rule ships with the declaration (Tier 1)**, for the same reason as `AA_CONSENTS` (item 2): with no rule an eligible row reads ERASABLE. `DataProtectionSeeds.retentionRules()` gains `AA_STATEMENTS`: 2920 days ANONYMISE, clock "the statement is fetched, for an application that is DECLINED or WITHDRAWN", obligation "the bank's credit-file record-keeping policy (illustrative): credit files are kept for eight years", minimum 2920, `illustrative: true` (the `DEAL_DOCUMENTS` rule's shape, `DataProtectionSeeds.java:63-65`). A new key; declare it in `u3-d.json`.
  - The clock is `fetched_at`. Eligible only when the record's application is DECLINED / WITHDRAWN (`(SELECT a.status FROM loan_applications a WHERE a.reference = external_data_records.application_ref) IN ('DECLINED', 'WITHDRAWN')`); a record with no application is never eligible. State this.
  - Match `COUNTERPARTY_REF` `counterparty_ref = ?` and `APPLICATION_REF` `application_ref = ?`. Not deletable.

**Item 6 — the existing suites, and a shared fixture.**
- **New `scripts/_aa_consent_fixture.py`** (lane-owned):
  - `enable_policy(cfg, maker, checker)`: maker ≠ checker, setting `active: true` on the shipped payload, and restoring it at cleanup;
  - `consent_record(cfg, key, cp_ref, purpose, maker, checker)`;
  - `register(cp_url, body, actor)`;
  - `live_consent(...) -> ref`, with a range starting thirteen months back and running to today, so it covers the stub's sample.
- **`e2e_connector_hub.py` §9.**
  - Keep `:509-511`, the 409 naming "consent" with no hit.
  - ADD: the free-typed `"AA-CONSENT-0001"` is now 409 `AA_CONSENT_NOT_REGISTERED`, and the stub received nothing.
  - Then register a live consent (an actor holding `aa-consent-manage`, through `seed_actor`), and land AA on its `consentRef`. The landing assertions (annualised credits INR 300,000,000, and the stub's hit carrying the registered handle) stay.
  - Update the description at `run_regression.py:280`: "AA only inside a registered live consent (a free-typed handle 409, nothing sent)".
- **`e2e_report_intelligence.py:430-441`.** Register a live consent for its counterparty (the registrar is not `analyst.user`; ANALYST does not hold `aa-consent-manage`) and fetch with `consentRef`. Its triangulation assertions are unchanged.
- **Other users.** `grep -rn consentHandle scripts frontend/e2e` again at `<cut>`. Every other AA fetch found gets the same change.

**Item 7 — the suite `scripts/e2e_aa_consent.py`, registration, base posture and docs.**
- **The stack.** A private config + counterparty + origination stack, as `e2e_data_sources_config.py:437-441` boots it (`per_service_env` `{"counterparty": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}`), so all twelve `*_SERVICE_URL`s are pinned by the harness. `XS.Stub()` runs on an OS-assigned port, and the AA provider is governed approved on it.
- **Answer variants.** AA answers are varied by wrapping `XS.sample` at run time (period before `dataFrom`, after `dataTo`, a different `consentHandle`, `accountType` absent or unmapped). The stub is NOT edited.
- **Abort.** A section that aborts is a FAIL, never a skip.
- **The sections, each with what it asserts.**
  - **§A — the policy.**
    - The shipped seed is ILLUSTRATIVE and OFF.
    - The validator refuses each of: a key other than DEFAULT, an unknown key, `landable: true` on a non-DEPOSIT code, an unanchored pattern, an out-of-range cap, an `accountTypes` value naming no FI type. Each is 400 at submit AND at approval of a bulk row.
    - Maker ≠ checker. The fixture turns the policy on.
  - **§B — registration refusals.** Nothing is stored for any of them, and the count of `aa_consents` rows is unchanged:
    - X-Actor 400, AI agent 403, ANALYST 403, unknown counterparty 404;
    - policy OFF 409;
    - provider not AA 409;
    - each term problem 400, the handle never echoed;
    - each G3 failure 409: absent, withdrawn, other subject, other purpose, purpose inactive, scope without `AA_STATEMENTS`, start before `givenAt`;
    - config down 502;
    - a duplicate handle 409.
  - **§C — registration.** It lands ACTIVE with event 1 (who and why) and the masked handle. The clear customer handle appears in NO response, refusal, list, audit trail, call log row, stub hit or DSR export (§H's export is taken into this sweep). That is a sweep over every read the suite made, like `e2e_individuals_lifecycle`'s CLEAR check; the suite runs the sweep last.
  - **§D — the gate refuses, and the stub's hit count is unchanged for each case.** Each case is 409 with its code:
    - no consent; an unregistered free-typed handle; another counterparty's consent;
    - PAUSED; REVOKED; not yet in force;
    - EXPIRED: a PLANT, `consent_expiry` moved to yesterday in the PRIVATE store's sqlite3 file, written in the column's STORED representation (read the row's value back first and write the same shape: the SQLite dialect's date / timestamp text, not a guessed format). The first fetch records the EXPIRED event (SYSTEM), a second fetch records none;
    - a provider other than the consent's;
    - an FI type outside the consent; a non-landable type (400); a range outside;
    - the policy switched OFF, and then back on;
    - the `CONSENT_RECORD` withdrawn (a new version, maker-checker). The fetch is 409, the consent is REVOKED with a SYSTEM event sourced `CONSENT_RECORD_WITHDRAWN`, and a resume is 409;
    - config down: 502;
    - a consent handle typed on an MCA fetch and on a GSTN fetch: 400, nothing sent.
  - **§E — the gate admits.**
    - Fetch on `consentRef`. The stub's request body carries `fiRequest` (handle, FI types, range) and the subject is exactly `{cpsReference, consentHandle, country}`. The record lands in origination with `aaConsentRef`, and the call row carries it.
    - A second fetch without `force` goes to the hub (no SERVED_FROM_RECORD for AA) and is counted.
    - PERIODIC `{MONTH, 2}`: the third request is 409 `AA_CONSENT_FREQUENCY_EXHAUSTED`. It is a call-log row and sent nothing.
    - ONETIME: the second request is refused.
    - Quota refused BEFORE sending: the consent count is unchanged (the next fetch is admitted once the quota is granted).
    - The race: on a FRESH consent (nothing counted yet), with a 1.5 s stub delay (`POST /__mode {prefix, delay}`), 4 parallel fetches at `{DAY, 2}` send exactly 2, and the rest are 409.
    - The order matters: §E's FIRST admitted AA fetch is the first quota reservation the private counterparty JVM makes since its boot (no MCA / GSTN fetch before it in that JVM), so it proves the `external-data-quota` namespace is registered statically (item 4; mutation 10).
  - **§F — the answer must be within the consent.** For each variant (period before / after, another handle, an FI type not stated):
    - the hub's call row reads `OUTSIDE_CONSENT`;
    - the answer is NOT_STATED and is not handed over;
    - origination holds no new record;
    - the evidence document is in the DMS;
    - the request counted against the frequency.
  - **§G — transitions.**
    - Pause / resume / revoke: X-Actor 400, reason 400, non-person 403, a role without the action 403. Refused moves are 409.
    - The event `seq` is gap-free and append-only, and no event row is ever updated (a row count and the content hash before and after).
    - Every audit event names the person and the reason.
  - **§H — personal data.**
    - `/api/data-protection` on counterparty lists `AA_CONSENTS`; on origination it lists `AA_STATEMENTS`.
    - A DSR ACCESS export for the counterparty returns the consent with the MASKED customer handle only (no `customer_handle`, no index), and the AA statement.
    - A retention dry run states both categories and changes nothing.
    - An erasure assessment reaches ELIGIBLE rows, or mutation 13 cannot turn it red (a live row reads `REFUSED_PURPOSE_ACTIVE` with or without a rule, `DataProtectionService.java:319-322`). So, last in the suite, on a second counterparty with its own consent and AA record: withdraw its application as its RM of record and close it (the `e2e_data_protection.py:278-281` steps). Where the private stack cannot withdraw (it boots no decision-service), plant `loan_applications.status = 'WITHDRAWN'` in the PRIVATE origination store, as §D plants an expiry. The assessment then reads every `AA_CONSENTS` and `AA_STATEMENTS` row `REFUSED_OBLIGATION`, naming the rule's obligation (mutation 13).
  - **§I — figures of record unchanged.** Byte-identical before and after every section: the counterparty master (`e2e_connector_hub`'s `master_snapshot` helper), the application, its other external-data records (the GSTN one), and the counterparty's KYC / screening state.
  - **§J — rows present, `V109.491` and `V106.490`** (the `u1-lane-f.md:50` method). Each store is built at the floor with `SPRING_FLYWAY_TARGET`, populated (call rows, a GSTN record), then booted at the head. Every pre-existing row is byte-identical over the columns the FLOOR store had (read the floor's column list first: U3 lane e's `V109.500` adds its own column to `external_data_calls` after the merge), the new column is NULL, and the API JSON carries no `aaConsentRef` key.
- **Registration.** In `run_regression.py`, directly AFTER `e2e_report_intelligence` (`:281`), with a description listing §A–§J.
- **Base posture.** New `config/base-posture/in-force.d/u3-d.json` (`helix.base-posture/1`, lane `u3-d`) declaring `ACTION_ROLE/aa-consent-manage` ("the protected-action to role map every RBAC gate resolves") and `RETENTION_RULE/AA_CONSENTS` and `RETENTION_RULE/AA_STATEMENTS` (Tier 1, unconditionally; the shape of the retention-rule lines in `u1-a.json:592-600`). The policy itself is ILLUSTRATIVE and OFF, so it needs no in-force line.
- **Docs.**
  - **New `docs/AA-CONSENT.md`:** the lifecycle, the gate and its order, the frequency rule, the answer check, the refusal codes, personal data, and what is not built (inbound AA notifications, data-life retention, FI types beyond deposit statements).
  - **`INTEGRATIONS.md` §2d:**
    - the AA row `:254` gets "only inside a registered live consent";
    - the request example at `:288-292` loses `consentHandle` from the MCA subject, and an AA example shows the minimised subject and `fiRequest`;
    - one paragraph after `:262` explains the gate.
  - Handoff `docs/handoff/u3-lane-d.md` §1–§9, with the proposed CLAUDE.md bullet after the bullet beginning "**An external data provider is called only through the hub**" (the lane does not edit CLAUDE.md), the two `requireGlobal` lines, and the HA-DR rows for the `aa-consent` key and the `aa-consent-sweep` job.

### Tier 2

**Item 8 — purposes and the running-bank procedure.**
- **`DataProtectionSeeds`.** The constants `AA_CONSENTS` and `AA_STATEMENTS` already came with items 2 and 5. Insert both into `CREDIT_APPRAISAL` and `LOAN_MONITORING`, each DIRECTLY AFTER the last non-individual category:
  - `CREDIT_APPRAISAL`: `…, DOCUMENT_TRANSLATIONS, AA_CONSENTS, AA_STATEMENTS, INDIVIDUALS, …`;
  - `LOAN_MONITORING`: `COUNTERPARTY_IDENTIFIERS, DEAL_DOCUMENTS, AA_CONSENTS, AA_STATEMENTS`.

  This placement is load-bearing. `e2e_individuals_lifecycle`'s procedure strips its own categories and re-appends them at the end, so it still lands exactly on the fresh payload. Appending the AA categories at the end would break that suite.
- **The retention rules are NOT here.** `AA_CONSENTS` and `AA_STATEMENTS` ship in Tier 1 with their catalog declarations (items 2 and 5) and are declared in `u3-d.json` (item 7), because a declared category with no rule reads ERASABLE.
- **Without item 8** the two categories are declared and retained but serve no `PROCESSING_PURPOSE`. `DataProtectionService`'s erasure verdict then reads an eligible row `REFUSED_OBLIGATION` from its rule (`:314-338`) until the 2920-day minimum has run, not ERASABLE; the gap is that the purposes register does not name them. State it in handoff §6 if item 8 is cut.
- **The running-bank procedure.** `docs/AA-CONSENT.md` §"Existing deployments": a maker-checker edit of `PROCESSING_PURPOSE/CREDIT_APPRAISAL` and `/LOAN_MONITORING` inserting the two categories after `DOCUMENT_TRANSLATIONS` / `DEAL_DOCUMENTS`.
- **Suite §K.** It simulates the pre-lane payload (both categories removed), runs the procedure maker ≠ checker, asserts the result equals the fresh payload byte for byte, asserts the two Tier-1 rule keys are held, and restores what it found.

**Item 9 — the sweep.**
- `aaconsent/AaConsentSweep implements ScheduledSweep`, `aa-consent-sweep`, daily, through `ScheduledSweepRunner` (`ClusterLock.runIfFree`). It records EXPIRED for every consent past expiry, and REVOKED for every consent whose `CONSENT_RECORD` is withdrawn.
- The `CONSENT_RECORD`s are read once, strictly. An outage changes nothing and is logged; it is never treated as "withdrawn".
- Each consent is handled in its own transaction under its `ref/` key, and is idempotent.
- `POST /counterparty/api/sweeps/aa-consent-sweep/run-now` is a person's act.
- **Suite §L.** A planted expiry and a withdrawn record are both recorded once; a second run records nothing; config down changes nothing.

**Item 10 — the UI** (under `docs/UI-CONTRACT.md`).
- **New `frontend/src/pages/AaConsentsPanel.tsx`,** mounted inside `ExternalDataPanel.tsx` (so `Counterparties.tsx` is not edited), as ONE line directly after `{refusal && <RefusalNotice message={refusal} />}` (`:131`), plus its import. U3 lane e's Tier 4 line sits in the record's details below (after the "Evidence" row, `:140`).
  - It is a `Card` with a `DataTable`: reference, status through `StatusChip` / `statusTone`, the masked customer handle, purpose, FI types, range, frequency, validity, and the `CONSENT_RECORD` key with its live state.
  - A row's `Fold` shows the event trail.
  - Register, pause, resume and revoke are `GateButton`s (roles mirrored as `MANAGE_ROLES = ["RM", "CREDIT_OPS", "COMPLIANCE"]`; the server decides) through `useAction` / `useConfirm`, with a required reason field. The reason's hint says "an operational reason; no personal details".
  - Refusals go through `RefusalNotice`. No raw JSON: values go through `ValueView`.
- **The AA fetch dialog** (`ExternalDataPanel.tsx:71`). The free-typed handle is replaced by a choice of the counterparty's LIVE consents, which sends `consentRef`. With none, the fetch is a disabled `GateButton` whose reason names the panel.
- **`api.ts`.**
  - `fetchFinancial`'s body type gains `consentRef?`, `fiTypes?`, `dataFrom?` and `dataTo?`.
  - A new `aaConsents` block (`list`, `read`, `register`, `pause`, `resume`, `revoke`) goes directly after `externalData`, whose block closes at `:836`.
- **Checks.** Run `node frontend/scripts/ui-contract-lint.mjs --strict` on every changed `.tsx`, and `npm run rtl:selftest` if any CSS changes. Logical properties only. The lane adds no new screen, so `screen-loaders.ts` is untouched.

### Tier 3

**Item 11 — no consent handle outside the AA domain.** In `ExternalDataDomains`' payload validation, a domain record whose `landingConnector` is not `AA` (a built-in MCA / CIBIL / CRILC / GSTN / LITIGATION / RATING / NEWS record, or any FACTS / SCREENING domain) naming `consentHandle` among its `identifiers` is 400: "a consent handle is sent only to the Account Aggregator that issued it, under its consent". `consentHandle` is in `BUILT_IN_SUBJECT_KEYS` (`ExternalDataDomains.java:55-56`), so today any domain may list it (`:293-302`); an `identifierTypes` key of that name is already 400 (`:263`). Only `ExternalData.Domain.AA` lists it among the built-ins (`ExternalData.java:63-64`), so the seeded records stay valid and `e2e_data_sources_config.py:50`'s pin is unchanged. Suite §M covers a built-in MCA record and a FACTS record, each at submit and at approval of a bulk row.

**Item 12 — `frontend/e2e/aa_consent_ui.mjs`.** It registers through the dialog, pauses, sees the fetch disabled, resumes, fetches on the picker, and sees the masked handle only. Its stack is the private one from §A.

## Mutation proofs (each must turn the suite red; record them in the handoff)

1. Remove the gate call in `retrieve`: §D's unregistered handle reaches the stub.
2. Make the frequency count return 0: §E's third request is sent.
3. Skip the `CONSENT_RECORD` withdrawal check: §D's withdrawn case lands.
4. Skip the hub's answer check (origination's stays): §F's call row is not `OUTSIDE_CONSENT`.
5. Restore served-from-record for AA: §E's second fetch makes no hub call.
6. Put the clear customer handle in the list view: §C's sweep finds it.
7. Keep `consentHandle` in the subject for non-AA domains: §D's MCA case is not 400, and §E's subject is not minimised.
8. Delete the AA row in `releaseIfUnfinished` again: no suite can provoke it. Say so, and state the line.
9. Drop the `aa-consent` key from `lockAll`: on SQLite the single writer still serialises, so the race passes. The two-instance PostgreSQL proof is a follow-up for `e2e_postgres_profile` (handoff §9).
10. Remove the static `KeyedLock.register("external-data-quota")`: §E's first admitted AA fetch is a 500 (`lockAll` refuses an unregistered namespace, `KeyedLock.java:171-180`).
11. Drop `accountTypes` from the handover's `aaConsent` block: origination reads the stub's statement (no `fiType`, `accountType: CURRENT`) as `FI_TYPE_NOT_STATED` and §E's landing is refused.
12. Add `customer_handle` to the `AA_CONSENTS` export columns: §C's sweep finds the clear handle in §H's DSR export.
13. Remove the `AA_CONSENTS` retention rule from the seed: §H's erasure assessment reads the consent ERASABLE.

## Decisions taken (conservative defaults)

- **D1. The gate is always on.** There is no switch that lets AA data be fetched without a registered, live consent. The policy's `active: false` turns the whole AA lane OFF (registration and fetch); it never turns the gate off.
- **D2. One person registers.** The customer's consent is evidenced by the `CONSENT_RECORD`, which a second person already approved (G3). The registrar enters terms the bank itself asked the AA for, within the governed policy. A second-person verification is Q1.
- **D3. Each consent names its AA.** The fetch goes to that provider only, never down the routing order, because a handle is meaningless, and a disclosure, anywhere else.
- **D4. The AA request is minimised.** The subject is `{cpsReference, consentHandle, country}`, and the customer handle is never sent. A consent handle typed for any other domain is refused, never silently dropped.
- **D5. What counts against the frequency.** Every request that left or may have left the bank counts (timeouts, unavailable answers, answers outside the consent, abandoned rows). Refusals before sending do not. The window is ROLLING, which is stricter than calendar windows.
- **D6. AA is never served from record.** Serving a record would bypass the liveness check. Restoring it behind a liveness read is Q6.
- **D7. Revocation's reach.** A withdrawn `CONSENT_RECORD` revokes the AA consent: terminal, recorded SYSTEM with its source. A moved purpose or subject only refuses, leaving a person to decide. An outage never revokes.
- **D8. Revocation is not retroactive.** A request already sent when a revoke commits was inside a live consent; its answer lands. What is kept afterwards is a retention matter (item 8, Q3).
- **D9. Checked twice.** The answer is checked against the requested terms in the hub, before handover, and again in origination before landing.
- **D10. The customer handle is encrypted at rest,** matched by blind index, and shown masked by the server. The clear value never leaves the server, a DSR export included (it exports `customer_handle_masked`, as the individuals register exports `national_id_masked`), so no `PII_MASKING_POLICY` / `pii.ts` change is needed. Exporting the clear handle to the data protection officer would be a later, explicit decision.
- **D11. One FI type is landable as shipped: DEPOSIT,** because the shipped connector lands a deposit-account statement and nothing else. Other FI types may be listed with `landable: false`; a fetch never asks for them.
- **D12. Illustrative vocabularies.** The policy's purpose codes and vocabularies are seeded illustrative. The bank supplies its AA's codes as configuration (an overlay or a maker-checker edit), never code.
- **D13. The relationship gate.** A CLOSED / DROPPED / DISCARDED counterparty can neither register nor fetch.
- **D14. The event trail is not in any retention scope,** like `audit_events`.

## Open questions (for the owner)

- **Q1. A second person for the terms?** Should a second person verify a registered consent's terms before its first fetch? It would need a pre-ACTIVE state that the plan's four states do not include. Default: no.
- **Q2. Inbound notifications from the AA.** A customer pausing or revoking at the AA would reach the bank through a new API-client door, the channel-intake pattern. Default: not built; a person records the transition.
- **Q3. Data life.** An AA consent states how long fetched data may be kept. Should it drive a per-consent retention rule? Default: not built; the `AA_STATEMENTS` rule is illustrative.
- **Q4. The window.** Rolling (default) or calendar windows?
- **Q5. What counts.** Should an unavailable or timed-out request count against the consent? Default: yes.
- **Q6. Served from record.** Restore SERVED_FROM_RECORD for AA behind a liveness read of the consent? Default: no.
- **Q7. Data categories.** Must a `CONSENT_RECORD` behind an AA consent state `dataCategories` including `AA_STATEMENTS`? Default: checked only when stated; the capture screen offers no such field today.
- **Q8. Roles.** Which roles hold `aa-consent-manage`? Default: RM, CREDIT_OPS, COMPLIANCE.
- **Q9. Other FI types.** GST returns or other FI types through the AA would need a connector. Default: out of scope.
- **Q10. Policy scope.** One global `DEFAULT` policy, or a record per jurisdiction? Default: one global record.

## Shared files and anchors (edit only here)

- `helix-common/.../rbac/ProtectedAction.java`: after `:306`, `AA_CONSENT_MANAGE`.
- `config-service/.../api/MasterController.java`: after `:173`, the validator call.
- `frontend/src/pages/Masters.tsx`: after `:171-172`.
- `frontend/src/api.ts`: `fetchFinancial` `:833-835`, and the new block after `:836`.
- `frontend/src/pages/ExternalDataPanel.tsx`: `:56`, `:71` and the panel mount after `:131` (Tier 2).
- `scripts/run_regression.py`: the `:280` description, and the new entry after `:281`.
- `counterparty-service/.../extdata/ExternalDataHub.java`:
  - `RetrieveRequest` `:144-146`;
  - the `fetch` subject `:174`;
  - `retrieve` `:184-201`;
  - the `run` signature `:339`, and ONE line `a.aa = aa;` directly after the `Attempt` construction (`:380`);
  - the `Attempt` class: ONE field `AaConsentGate.Ticket aa;` directly after `:857` (the constructor body `:859-879` is lane e's, after `:874`);
  - the request call site and the reserve call and throw `:443-448` (the `withFiRequest` wrap; `requestBody` itself is lane e's);
  - `reserve` `:483-484`;
  - `releaseIfUnfinished` `:508-523`;
  - `callReserved` `:578-582` (its signature `:529-531` and `landOrHandOver`'s `:627-628` are unchanged: the ticket is read from `a.aa`);
  - `subject` `:1118-1127`;
  - the handover line after `:714` (`contractVersion`), before `return out;`.
- `counterparty-service/.../extdata/ExternalDataCall.java`: the new column, right after `private String requestSha256;` (`:88`). Lane e adds its field after `subjectMasked` (`:120`).
- `counterparty-service/.../service/CounterpartyPersonalData.java`: `:181`.
- `origination-service/.../extdata/FinancialDataService.java`: `:71-73`, `:84-105`, `:117-126`, and `land`.
- `origination-service/.../extdata/FinancialDataRecord.java` and `FinancialDataController.java`.
- `origination-service/.../service/OriginationPersonalData.java`: `:49`.
- `helix-common/.../privacy/DataProtectionSeeds.java`: constants `:14-28`, `retentionRules()` `:53-83` (the two Tier-1 rules, appended) and purposes `:33-51` (Tier 2).
- `helix-common/.../ingest/ExternalDataDomains.java`: the payload problems (Tier 3).
- `scripts/e2e_connector_hub.py`: `:509-516`.
- `scripts/e2e_report_intelligence.py`: `:430-441`.
- `docs/INTEGRATIONS.md`: `:254`, `:262`, `:284-292`.

## Do not touch

- **U2 lane a's single-owner files** (they are not in this lane's diff): `DealSelector`, `DoaRouter`, `StageWhen`, the workflow pool code, `ThemeMDatasets`, `DoaMatrixValidator`, `FacilityAmendmentService`, `ServicingAmendmentService`, helix-common `org/`, `UpstreamClient` `LoanApplicationRefDto`, and `DecisionService.java`.
- **U2 lane d's files:** `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md`, the `PAN_VERIFY` / `CKYC` domain data, `e2e_in_rbi_pack`, and `e2e_pan_ckyc_domains`. An overlay that switches `AA_CONSENT_POLICY` on for a deployment is DATA, and is not this lane's.
- **`scripts/external_data_stub.py`.** Vary answers by wrapping `XS.sample`. U3e may edit the stub.
- **The common-brief list,** and also: `CLAUDE.md`, every `application.yml`, `MasterSeeder.java`, `RulePackSeeder.java`, `MasterDataService.java`, `PromptNormaliser.java`, `_ai_safety_harness.py`, `airgap_check.py` (no new outbound path: AA calls stay on the hub's DATA channel), `e2e_ai_safety_boundary.py` (no model call), `docs/DEPLOYMENT-HA-DR.md` (the lock and sweep rows go in handoff §9), and `.github/workflows`.
- **Unchanged files:**
  - `FinancialDataConnectors.java`: the `Aa` connector is unchanged, and the consent rule lives in `AaConsentTerms`;
  - `DataProtection.java`: the consent rule is unchanged;
  - `DataProtectionHubService.java`;
  - `PiiMaskingPolicy.java` and `frontend/src/pii.ts`;
  - `e2e_individuals_lifecycle.py`: item 8's placement keeps it green. If it goes red, stop and report;
  - `e2e_data_sources_config.py`;
  - `ExternalDataHubClient.java`.

## Risks

- **U3 lane e edits the same hub** (MCA / CIBIL / CRILC / GSTN wire mappings). Its hunks: a refusal before `:413`, the body of `requestBody` (`:1256-1272`), one line after `:573`, the land-path record build (`:752-777`), the `EXTERNAL_DATA_FETCHED` detail (`:702-708`), its `wireMapping` stamp in the `Attempt` constructor (after `:874`), `recordView` / `callView` / `provenance`. Lane d's hunks are the ones listed above, each at least one unchanged line from lane e's (common brief, "Co-edited files"); lane d merges first.
- **The counterparty migrations** of U3 lanes d (`V109.490`, `V109.491`) and e (`V109.500`) are valid only when merged as one pull request. A deployment that applied `V109.500` first would refuse `V109.490`. Lane c writes none on counterparty.
- **A changed `run` signature and `RetrieveRequest` shape** break any other lane's new caller at the merge. The integrator adds `null`.
- **The `"AAC-"` reference is built by format.** If the integrator prefers a literal, `PREFIXES` needs `AAC`.

## Verification notes

Checked against the U2 integration tree (HEAD `e280987e`), every cited file:line opened. Changes made by the verifier:

1. **Ticket plumbing.** "`run` gains a parameter" alone did not reach `reserve` / `callReserved` / `landOrHandOver`. The ticket now rides on `Attempt` (a field after `:857`, set after `:380`), so no other signature or call site changes, and the `Attempt` constructor (`:859-879`) is left for lane e's stamp after `:874`.
2. **Quota namespace.** `KeyedLock.lockAll` refuses an unregistered namespace (`KeyedLock.java:171-180`, SQLite included) and `external-data-quota` is only registered lazily by `lock()` (`:152-155`). Added the static registration, the §E ordering that proves it, and mutation 10.
3. **Refused rows name the consent.** `aaConsentRef` is set before any refusal in `reserve`; refused rows have no `request_sha256` (`:501` is on the admit path only), so they are never counted. The 30-character outcome column (`ExternalDataCall.java:63-64`) is stated; `AA_CONSENT_FREQUENCY_EXHAUSTED` is exactly 30.
4. **Answer check type.** `AaConsentTerms` (helix-common) now takes its own `Terms` record, not the counterparty `Ticket`, with `Terms.of(Map)` for origination. NO_RECORD (empty Landing, `FinancialDataConnectors.java:70-73`) is handed over and counted.
5. **Handover.** `aaConsent` gains `accountTypes` and `policyVersion`: the stub's answer states `accountType: CURRENT` and no `fiType` (`external_data_stub.py:152-161`), so without the map origination's re-check refused every landing. Mutation 11.
6. **Personal data.** The clear customer handle is no longer exported (`plain()` decrypts, `DataProtectionService.java:576-582`; the individuals precedent exports the masked column only). §H / §C and D10 changed, mutation 12. `AA_STATEMENTS` anonymises `summary` too (it carries `fipName` / `accountRef`, `FinancialDataConnectors.java:186-197`).
7. **Retention rules moved to Tier 1.** With no `RETENTION_RULE` an erasure assessment reads ERASABLE (`DataProtectionService.java:314-338`). Both rules now ship with their declarations and are declared unconditionally in `u3-d.json`; item 8 keeps only the purposes and the procedure; "Never cut the retention rules" added; §H asserts the verdicts; mutation 13.
8. **Item 11 widened.** `consentHandle` is a built-in subject key (`ExternalDataDomains.java:55-56`), so a built-in MCA record could list it too, not only a configured domain. The rule now covers every domain whose `landingConnector` is not `AA`; only `Domain.AA` lists it (`ExternalData.java:63-64`).
9. **Suite fixes.** §D's EXPIRED plant writes the stored representation; §E's race runs on a fresh consent; §J compares the floor store's columns (lane e's `V109.500` adds a column after the merge).
10. **Anchors corrected.** CommitteeMeetingSeeder `:39`, `:46`; SUBJECT_INCOMPLETE `:348-354`; `releaseIfUnfinished` `:508-523`; `reserve` saves `:502-504`; base posture `e2e_base_posture.py:131-135`; ACTION_ROLE declarations `u1-a.json:21-109`; lane e's `EXTERNAL_DATA_FETCHED` detail `:702-708`; `DataProtectionService` export `:576-582`.

Residual risks: the two-instance PostgreSQL proof of the frequency reservation (mutation 9) and the `releaseIfUnfinished` ABANDONED row (mutation 8) cannot be provoked by this suite; `aa_consent_events` is a trail and undeclared by design; an AA record with no application is never eligible for erasure; the `V109.490` / `V109.491` < `V109.500` ordering holds only if lanes d and e merge in one pull request; the `AAC-` generator is invisible to `e2e_llm_cassette`'s grep.
