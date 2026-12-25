# Fast build, week U4, lane e: brief

Read `docs/handoff/u4-brief-common.md` first. Its rules bind this lane. Where this brief and the common brief differ, the common brief wins. It carries forward the earlier weeks' Ground rules, Coordination, Verification and Handoff §1–§9 (`docs/handoff/u3-brief-common.md`).

**Lane e: India data adapters II.** "Provider" means a registry, court-records, media, watch-list or credit-bureau data vendor. Nothing in this lane names a real one. The lane covers four subjects, all through U3 lane e's wire-mapping mechanism and never beside it:

- **Litigation and news wire mappings.** Two SYNTHETIC catalogue entries, on the existing built-in LITIGATION and NEWS domains. They turn the hub's request into a provider's own wire request and translate the wire answer back into the canonical `helix.external-data.response/1` map, which the existing `Litigation` / `News` connectors read unchanged.
- **A sanctions wire mapping onto the existing `SCREENING_RT` domain** (`MasterSeeder.java:1085`). Its answer lands through the existing screening connector as OPEN hits, exactly as a canonical answer does. An answer the mapping cannot read is NOT_PERFORMED, never a clean result.
- **A consumer bureau for individuals.** Today a person's facts leave only derived (Theme P), and a person reaches a provider only through a door that checks the person. This lane gives a registered person a consumer bureau check on the same terms:
  - a governed FACTS domain marked `personFacts`, which only the individuals door may ask;
  - a `consumerBureau` block on `INDIVIDUAL_IDENTITY_POLICY`, which maps an ID type to that domain and names the consent purpose;
  - a recorded consent required before anything is sent;
  - the clear ID sent as the ONLY identifier: never the name, never the date of birth;
  - the person's facts withheld from every generic hub view;
  - a SYNTHETIC consumer-bureau wire mapping.
- **A person-screening wire mapping onto `SCREENING_RT_PERSON`** (later tier). It sends the name and nationality, never the date of birth.

**What is code and what is configuration** (U3e's rule, unchanged, BUILD-PLAN §1.1, `docs/rfp/BUILD-PLAN-U1-U5.md:207-208`):
- **Code:** a wire format, in the closed helix-common catalogue, and the person-bureau door.
- **Configuration:** which mapping a provider speaks (`EXTERNAL_DATA_PROVIDER.wireMapping`), the domain record, routing, the policy block and the consent record.

The lane adds no landing connector and no egress channel. Its one new domain record is configuration (Tier 2).

**No real host, credential or licensed schema** goes into the repo. Every shape is invented, every adapter carries `synthetic: true`, and every provider record this lane seeds ships with `approved: false`, `baseUrl ""` and `host ""`. A provider is still called only through the hub, only when APPROVED, and only on a host on the DATA channel.

**Nothing of record moves.**
- These stay byte-identical: the counterparty master, the individuals register (identity, fingerprint, roles, ID&V and screening rows), every figure of record, and every seeded domain, provider and routing record this lane does not add.
- So do every canonical provider's request and answer path.
- `e2e_connector_hub`, `e2e_data_sources_config`, `e2e_india_adapters_1` (except the one relaxation in item 5), every `e2e_individuals*` suite and `e2e_base_posture` pass.

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u4-e-india-adapters-2`, cut at `<cut>`.
- **Services:** counterparty and helix-common (`clean` build). Config-service gets validator hunks and one seeder.
- **Migrations:** block counterparty `V109.560`–`569`. The lane uses `V109.560` only (Tier 2), with its PostgreSQL twin. Config needs no migration.
- **Seeder:** config `@Order(54)`, USED. One new seeder, `IndiaAdaptersSeeder`. It carries Tier 2's domain, stub provider and routing, and Tier 4's reference providers.
- **Suites:** `e2e_india_adapters_2`.
- **Handoff:** `docs/handoff/u4-lane-e.md`.
- **Depends on:** U3 lane e (the wire catalogue, the `wireMapping` key, the hub hunks H1–H4, the stub's `WIRE` hook, `e2e_india_adapters_1`). This brief is written against U3e's DESIGN (`docs/handoff/u3-brief-e.md`). Every point that depends on U3e's final code is marked **[check at cut: U3e]**. Points on files that U3 lane d co-edits are marked **[check at cut: U3d]**.
- **Off limits:**
  - U2 lane d's `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md` and the PAN_VERIFY / CKYC domain data;
  - every file a U3 lane's co-edits list names, except at the anchors below;
  - the FinExtract ICON template.

**What this lane builds on.** Anchors were measured at `cd91fc72` (`product/base`). U3e's files do not exist there yet. Re-check each anchor verbatim at `<cut>`; if a line moved, anchor on the same text.

- **Migration floors on BOTH lines.**
  - counterparty `db/migration/` and `db/migration-postgres/` top out at `V109.390__counterparty_home_branch.sql`. U3 adds `V109.490` / `V109.491` (lane d) and `V109.500` (lane e), all below this block. The post-U3 floor is therefore `109.500` **[check at cut: U3e]**.
  - Config needs none.
- **Seeder orders in use:** 20–37, 40, 42, 43 and 60 (`@Order(` across `config-service/.../seed/`); U3 holds 44–49. Order 54 is this lane's.
- **The domain vocabulary** (`helix-common/.../ingest/ExternalData.java`).
  - `enum Domain` `:55`: LITIGATION `:65` and NEWS `:67` take `legalName` only.
  - SCREENING_RT is NOT in the enum: it is a configured SCREENING domain (`MasterSeeder.java:1085`, identifiers `legalName`). U3e's static code check ("a `sends` key that is not one of `ExternalData.Domain.<D>`'s identifiers", u3-brief-e §1) cannot place a mapping on any configured domain. Item 1 extends it.
- **Governed domains** (`helix-common/.../ingest/ExternalDataDomains.java`).
  - The payload javadoc is `:14-40` (`personScreening` at `:33-35`).
  - `record Spec(...)` `:101-104` has `personScreening` as its LAST component, and the one constructor call is `:400-402`.
  - The `personScreening` parse block is `:383-399`: SCREENING only, and every identifier must be a REQUEST identifier type.
  - Its view key is put only when true (`:158`). U3 lane d edits the identifiers check `:293-302` **[check at cut: U3d]**.
- **Connectors** (canonical shapes, read there and never restated).
  - `CounterpartyDomainConnectors.java`: `Litigation` `:286-332`, `News` `:376-414`.
  - `GovernedConnectors.java`: `forSpec` `:46-52`, `FactsConnector` `:92-165` (lands ONLY the domain's declared facts; a required one missing is `InvalidResponse`), `ScreeningAnswerConnector` `:167-218` (NO_RECORD is refused, since "NO_RECORD is not a screening result"; `screenedName` and a `matches` list are required).
  - The screening connector requires a match `score` but checks no range (`GovernedConnectors.java:196-197`), so the sanctions mapping must refuse a score outside [0, 1] itself.
- **The hub** (`counterparty-service/.../extdata/ExternalDataHub.java`).
  - `FetchRequest` `:139-140`.
  - Public `fetch` `:151-153`; the private `fetch` `:155-181` (`personScreeningFence(domain, personDoor)` `:160`, the subject line `:174` that U3d edits **[check at cut: U3d]**).
  - `realtimeScreeningOfPerson` `:221-224`, `realtimeScreening` `:226-273` (it refuses a non-SCREENING domain 400 before the fence, and passes `personDoor` on to the private `fetch` at `:246-247`), `personScreeningFence` `:281-287`, `factsOfRecord` `:300-335` (`Spec d = domain(domainRaw);` `:302`), `run` `:339` (signature edited by U3d **[check at cut: U3d]**).
  - `storeEvidence` `:609-625`. It stores every answer under DMS subject `ExternalData` / the counterparty reference (`:610`).
  - The CURRENT rule for a request identifier is `:641-672`: a newer answer on (counterparty, domain) supersedes the older one, whoever it was asked on.
  - The landed record build is `:752-777` (`rec.setSubjectMasked(...)` `:767`).
  - The private `recordView` is `:1030-1065` (`summary` `:1060`, `warnings` `:1061`, `data` `:1062`). EVERY record view goes through it: `ExternalDataViews.java:208`, `:344`, `:368` and the hub's own `:322`, `:730`, `:744`, `:813`, `:962`. `:813` is the LANDED fetch answer's `record`, which `IndividualIdvService` reads its facts from (`:259-261`).
  - `subject()` `:1118-1155` puts all eight base keys for EVERY domain. `mask` `:1187-1191`.
- **Views** (`ExternalDataViews.java`). Freshness loop `:225`; the panel skips a person-screening domain at `:301` (`if (d.personScreening()) continue;`).
- **Other readers of hub records**, both through doors this lane fences: decision's company intelligence reads the panel (`CompanyIntelService.java:333`) and risk's scorecard reads `GET /api/external-data/facts` (`BureauScorecardInputs.java:188`). No other service reads `external_data_records`.
- **Records.** `ExternalDataRecord.java`: `@Table(name = "external_data_records")` `:31`, `domain` is varchar(20) (`:48-49`), `subjectMasked` `:90`, `data` `:107-108`. A domain code must therefore fit 20 characters.
- **Validators (config).**
  - `ExternalDataMasterValidator.java`: `validate(masterType, key, payload)` `:64-72` (void; it throws a 400 and dispatches EXTERNAL_DATA_DOMAIN, SCORECARD_BUREAU_INPUT, EXTERNAL_DATA_PROVIDER, EXTERNAL_DATA_ROUTING), `provider()` `:77`, `timeoutMs` 500–60000 `:108-110`, the path rule `:112-117`, `if (approved) {` `:151`.
  - `bureauInput` `:215`; its CREDIT_BUREAU / COUNTERPARTY test is `:233-237`.
  - `IndividualIdentityPolicyValidator.java`: `domainProblems` `:84-118` (FACTS test `:93-95`); the screening-domain check `:48-82`.
- **Individuals.**
  - `IndividualService.java`: locks `:67-69` (`KeyedLock.register`); `requireIdentityDocumentReader` `:165-174`; `currentFingerprint` `:239`; `eligibilityFacts` `:757-811` (facts assembled at `:798`); `facts(...)` `:813-835`.
  - `IndividualIdvService.online` `:191-324` is the pattern to copy: the hub call outside any transaction (`:219-221`, the PUBLIC generic `hub.fetch`, so the generic fences apply to it), not-performed handling `:222-237`, attribution `:239-258`, then the lock and fingerprint re-check (`:280`, STALE `:319`). It copies the facts from the answer's `record.data` (`:259-261`); the bureau door cannot (item 8, step 8).
  - `IndividualController.java`: the screening routes `:131-143`.
  - `IndividualDocumentGuard.java:15-36` guards DMS subject `Individual` with `requireIdentityDocumentReader`.
- **Policy schema** (`helix-common/.../individual/IndividualIdentityPolicySchema.java`).
  - `record Policy(...)` `:106-108`; its last components are `Screening screening, Integer idExpiryDaysBefore`. The one constructor call is `:408`.
  - Closed key sets `GATE_KEYS` `:129`, `SCREENING_KEYS` `:133`, `REMINDER_KEYS` `:136`; `problems` `:141-249`.
  - The seeded PAN pattern is `^[A-Z]{5}[0-9]{4}[A-Z]$` (`:424`).
- **Eligibility.** `helix-common/.../eligibility/EligibilityPolicySchema.java`: `APPLIES` `:70`, `PERSON_FACTS` `:77-90` (closed). Person-rule validation is `:158-174`.
- **Consent.**
  - `helix-common/.../privacy/DataProtection.java`: the CONSENT_RECORD payload javadoc `:24`, `SUBJECT_TYPES` `:50`, `consentStatus` `:222`.
  - The strict reader `ConfigMasters.listActive` (`helix-common/.../privacy/ConfigMasters.java:22`, `Read` `:32`), used by `DataProtectionHubService.consents` (`counterparty-service/.../service/DataProtectionHubService.java:161-183`). An outage is reported, never read as "no consent".
- **G3.**
  - `counterparty-service/.../service/CounterpartyPersonalData.java`: the IDV category `:95-114` stores the registry's facts on the check row (the precedent this lane follows) and anonymises `facts` → `{}`, `subject_masked` → `[ANONYMISED]`, `identity_fingerprint` → null (`:95-99`); the screenings category `:163-180`; the list `:181`, where U3d appends **[check at cut: U3d]**. No counterparty category covers the DMS `stored_document` table, so the hub's evidence bytes (IDV evidence included) are outside G3 today.
  - `PersonalDataCatalog.Category` `:41-52`.
  - `DataProtectionSeeds.java` (helix-common, `:18-28`, purposes `:33-51`) is U3d-owned: this lane does not edit it.
- **Seeds.**
  - `IndividualsSeeder.java` (`@Order(29)`) is the shape for a person-facing domain: domain `:58`, stub provider `:59`, routing `:60`; it validates the domain payload with `ExternalDataDomains.validate("SHIPPED_CHECK", p)` (`:118`); provider `timeoutMs` 5000 `:140`; routing order `:150`; `populatedBeforeThisBoot` `:185`.
  - `MasterSeeder.themeUDomain` (`:1143-1165`, private static) is the full shape of a seeded domain payload: `label`, `sourceSystem`, `owner` COUNTERPARTY, `landingConnector`, `identifiers`, `identifierTypes`, `evidence` = `ExternalDataDomains.evidenceRule()`, `freshness {servedFromRecord: !SCREENING}`, `facts`, `jurisdictions`, `illustrative`, `note`. It is not callable from another seeder, so item 10 copies its keys.
  - `config/base-posture/in-force.d/u1-a.json` declares every shipped EXTERNAL_DATA_DOMAIN (`:414-426`) and EXTERNAL_DATA_ROUTING (`:427-439`). A global domain or routing record is IN_FORCE and needs a declaration. An `illustrative: true` provider with `approved: false` is ILLUSTRATIVE (`e2e_base_posture.py:131-135`).
- **Stub.** `scripts/external_data_stub.py`: `EXTRA = {}` `:61`; `_subject_key` `:88`; `sample()` `:105` (litigation `:162`, news `:180`, screening_rt `:187`); the existing samples name real institutions and courts, so new shapes invent theirs. The `slow` mode sleeps 8 s (`:21`), past a 5 s provider timeout, so it reads NOT_PERFORMED; `POST /__mode {prefix, delay}` (`:33-34`, applied before any mode `:278-281`) holds a call for a chosen time instead.
- **Scopes.** `helix-auth/.../ApiClientScopes.java:66-67` already closes `/counterparty/api/individuals/**` to API clients, so the new routes need no scope edit.
- **Regression.** `scripts/run_regression.py`: `e2e_data_sources_config` `:306`. U3e registers `e2e_india_adapters_1` after it **[check at cut: U3e]**. `e2e_lifecycle_rekyc` (`:338`) stays LAST (checked at `:384-385`).
- **Docs.**
  - `docs/INTEGRATIONS.md`: §2d-P `:375-399` (its table `:380-383`, its `personScreening` paragraph `:390-394`); §2e `:401`. U3e adds `#### 2d-W` before `:401` **[check at cut: U3e]**.
  - `docs/INDIVIDUALS.md` ends at §14 (`:415-437`).
  - `docs/DEPLOYMENT-HA-DR.md`: the person-screening rows are `:157` and `:238`.

**Priority and cut lines.**
- **Tier 1 (must):** items 1–5, the litigation, news and sanctions mappings and their suite.
- **Tier 2 (the consumer bureau for individuals):** items 6–10.
  - Items 6, 7, 8 and 10 are ONE unit: they ship together or none ships. Seeding the `personFacts` domain (item 10) without the fence (item 6) would let the generic fetch door ask a person's bureau report and show it on the counterparty. Item 10 is never merged without item 6.
  - Item 9 (the consumer-bureau mapping) may be cut alone: the door then speaks the canonical contract only.
- **Tier 3:** item 11, the derived `bureauScore` person fact.
- **Tier 4:** item 12, the reference provider seeds, and item 13, the person-screening mapping.
- **Tier 5 (cut first):** item 14, the screens.

No tier turns anything ON:
- every provider stays unapproved;
- the policy's `consumerBureau` block ships ABSENT, so the door answers 409 NOT_CONFIGURED;
- the only path to a real call is a bank's own maker-checker approval of a provider, its host on the DATA channel, the policy block, and a recorded consent.

### Items

1. **The catalogue on configured domains** (helix-common `ingest/wire/`, U3e's package; `clean` build) **[check at cut: U3e]**.
   - **Two default methods on `WireMapping`.**
     - `connector()`: for a built-in domain, the domain's own name. A mapping on a configured domain MUST override it with `SCREENING` or `FACTS`.
     - `emits()`: the canonical `data` paths a FACTS mapping states. It is empty for every other kind.
   - **The static check, by kind** (in U3e's `ExternalDataWires` initialiser).
     - A built-in domain keeps U3e's rule unchanged.
     - A configured domain: `connector()` is SCREENING or FACTS; `sends` keys are camelCase (`^[a-z][A-Za-z0-9]{1,39}$`); `requiresOneOf ⊆ sends`; a FACTS mapping declares a non-empty `emits()`.
     - For EVERY mapping, no `sends` key may name a date of birth: refuse any key equal to `dob`, or containing `birth`, case-insensitive. The catalogue then refuses to load, as U3e's other static failures do.
   - **The runtime check: `ExternalDataWires.problem(String code, ExternalDataDomains.Spec domain)`.** It returns null or one sentence that names the code and never a value. The one-argument `problem(code, domainCode)` stays and delegates for a built-in domain. The sentence covers:
     - an unknown code, or a mapping of another domain;
     - `connector()` ≠ `domain.connector()`;
     - `requiresOneOf ⊄ domain.identifiers()`, or `sends ⊄ domain.identifiers()`;
     - a FACTS mapping whose `emits()` misses a path of a REQUIRED governed fact. An optional fact not emitted is allowed: it is absent, never 0.
   - **Callers** move to the Spec overload where a Spec is in hand. Each is a one-token change inside U3e's hunks:
     - the config validator, which parses the ACTIVE domain record it already reads in `governedDomains()`;
     - the registry's `toProvider` (U3e's view blocker);
     - the hub's H1. A domain record edited after a provider was approved therefore refuses the call before any byte leaves (U3e's `EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN`, with the mismatch sentence).
   - **`describe()`** adds `connector`, and `emits` for FACTS mappings only. U3e's four entries otherwise read unchanged.
2. **Litigation and news mappings.** These are two new adapter classes beside U3e's four, named in U3e's pattern **[check at cut: U3e]**, on U3e's common envelope: `{hdr {ver, msgId, ts}, res {cd, ref, asOn dd-MM-yyyy}, body}`. The rules are U3e's: `res.cd` `00` FOUND, `04` NO_RECORD, anything else InvalidResponse; `res.ref` required; `hdr.msgId` echoed; `hdr.ver` checked; `unit` absent or `"1"`.
   - **`SYNTH_LITIGATION_WIRE_1` (LITIGATION).** It sends and requires `legalName`.
     - `body.cs[]` maps onto the canonical case fields: `no` → `caseNumber` (required), `ct` → `court` (required), `fd` dd-MM-yyyy → `filedOn`, `nh` dd-MM-yyyy → `nextHearing`, `ty` → `caseType`, `sm` → `summary`.
     - `rl` is coded `R` / `P` / `O` → `RESPONDENT` / `PETITIONER` / `OTHER`.
     - `st` is coded `PND` / `DSP` → `PENDING` / `DISPOSED`. An unknown or absent code is InvalidResponse naming `body.cs[i].st`. The canonical connector reads any non-DISPOSED status as pending (`:310`), so a guess here would move the pending count.
     - `amt` (read verbatim) → `amountClaimed`, and `ccy` → `currency`. An amount with no currency is InvalidResponse.
     - An empty `cs` list is a FOUND with zero cases. Only `res.cd 04` is NO_RECORD.
   - **`SYNTH_NEWS_WIRE_1` (NEWS).** It sends and requires `legalName`.
     - `body.it[]` maps `hl` → `headline` (required), `pb` → `publisher`, `pd` dd-MM-yyyy → `publishedOn`, `u` → `url`.
     - A `u` whose scheme is not `http` or `https` is InvalidResponse naming the path.
     - `snt` → `sentiment`. A stated `sntScale` other than `"-1..1"` is InvalidResponse: no rescaling, as with U3e's Decision 5.
     - `cat` is coded `ADV` / `BUS` / `REG` / `GEN` → `ADVERSE` / `BUSINESS` / `REGULATORY` / `GENERAL`.
     - The canonical connector still computes `adverse` (`:401`); the mapping never states it.
   - **Text is data.** Headlines, summaries and court names land as text through the canonical `plain(...)` caps. No model reads them on this path, and the mapping never interprets one.
3. **Sanctions mapping onto `SCREENING_RT`.** `SYNTH_SANCTIONS_WIRE_1`, with `connector()` SCREENING. It sends and requires `legalName`.
   - **FOUND.** It requires `body.scr.nm` → `screenedName` and a non-empty `body.scr.lst` → `lists`. The list codes are `UN` / `OF` / `EU` / `LC` → `UN` / `OFAC` / `EU` / `LOCAL`; an unknown one is InvalidResponse.
   - **Score scale.** `body.scr.sc` must be `"0-1"`. Any other stated scale is InvalidResponse: no rescaling.
   - **Hits.** `body.hit[]` → `matches`: `l` (a list code, as above) → `list`; `n` → `name`; `s` → `score`, which must lie in [0, 1], else InvalidResponse; `r` `H` / `M` / `L` → `HIGH` / `MEDIUM` / `LOW`; `f[]` coded `NM` / `CT` / `AL` → `NAME` / `COUNTRY` / `ALIAS`.
   - **A clean answer** is an empty `hit` list in a FOUND answer, and it lands NO_MATCH through the connector.
   - **NOT_PERFORMED, never clean.** `res.cd 04` translates to canonical NO_RECORD. The screening connector refuses that (`GovernedConnectors.java:177-180`), the attempt is INVALID_RESPONSE, and the screening reads NOT_PERFORMED through the existing `screeningNotPerformed` path.
4. **Stub shapes** (new `scripts/external_data_wire_shapes_2.py`). U3e's `scripts/external_data_wire_shapes.py` and the stub are NOT edited.
   - **Registration on import** into U3e's `XS.WIRE` **[check at cut: U3e]**, reusing U3e's envelope helpers where that module exposes them:
     - `litigation_v1`, `news_v1`, `sanctions_v1` (Tier 1);
     - `consumer_bureau_v1` (Tier 2, item 9);
     - `person_sanctions_v1` (Tier 4, item 13).
   - **Canonical twins** `canonical_litigation`, `canonical_news`, `canonical_sanctions`, `canonical_consumer_bureau` serve the same fixtures as `helix.external-data.response/1`.
   - **Modes:** U3e's ten (`ok`, `no_record`, `notfound`, `wire_error`, `unknown_code`, `wire_v2`, `wrong_request`, `unit_scaled`, `bad_date`, `no_ref`), plus per-shape `bad_scale`, `bad_score`, `bad_url`, `unknown_list`, `empty_hits`, `bad_status`, `score_out_of_range`, `no_history_with_score` and `amount_no_currency`. The unusable modes plant a distinctive token that must never appear in any message.
   - **Fixtures** use `Court A`, `Tribunal B`, `Publisher A`, `Lender A` / `Lender B`, invented case numbers, INR amounts and synthetic person names and IDs. They name no real court, publisher, list owner or bureau.
   - **`expected_canonical(shape, subject)`** is written by hand, so the suite compares values without calling Java.
5. **Suite, registration, docs (Tier 1 sections).**
   - **Suite.** `scripts/e2e_india_adapters_2.py`, registered directly after `e2e_india_adapters_1` in `run_regression.py` **[check at cut: U3e]**. `e2e_lifecycle_rekyc` stays LAST.
   - **Stack.** A private config, counterparty and origination in U3e's `e2e_india_adapters_1` shape (`HELIX_DATA_EGRESS_ALLOWED_HOSTS=127.0.0.1` on counterparty, the stub and both shapes modules on an OS-assigned port). Probe providers are `WIRE2_E2E_<D>` (mapped) and `WIRE2C_E2E_<D>` (canonical twin), governed maker-checker.
   - **U3e's suite relaxation.** If `e2e_india_adapters_1` §1 asserts that the catalogue lists EXACTLY its four codes, relax it to "the four U3e codes are listed, with their U3e fields unchanged". This is the one edit to that file. Note it in the handoff **[check at cut: U3e]**.
   - **Docs.** Append to U3e's `#### 2d-W` (`docs/INTEGRATIONS.md`): the configured-domain rule, the three mappings, and NOT_PERFORMED for a sanctions answer the mapping cannot read **[check at cut: U3e]**.
6. **A person-only bureau domain** (Tier 2; helix-common, counterparty, config).
   - **Domain flag** (`ExternalDataDomains.java`): an optional `personFacts` boolean, parsed beside the `personScreening` block (after `:399`).
     - It applies only to a FACTS domain whose `sourceSystem` is CREDIT_BUREAU.
     - Every identifier must be a REQUEST identifier type.
     - `freshness.servedFromRecord` must be false.
     - No identifier type key may name a date of birth (item 1's rule).
     - The new LAST `Spec` component is `boolean personFacts` (the single constructor `:400`). `view()` puts it only when true (`:158` pattern). Add one javadoc line after `:35`.
   - **Hub fences** (`ExternalDataHub.java`).
     - **`personScreeningFence` body (`:281-287`).** Add a second test: a `personFacts` domain is 409 `EXTERNAL_DATA_PERSON_BUREAU_DOOR`, naming `POST /counterparty/api/individuals/{ref}/bureau`. The test reads `d.personFacts()` ALONE, never `personDoor`: `personDoor` is true on the person-SCREENING door (`:246-247`), which is not the bureau door, and `fetchOfPerson` never passes through this fence (it calls `run` directly). It runs before anything is sent or logged. The generic fetch (`:160`) is covered by this, with no edit to `fetch`, and so is IDV's online check, which calls the public `fetch` (`IndividualIdvService.java:219-221`). Real-time screening already refuses a FACTS domain with 400 `EXTERNAL_DATA_NOT_SCREENING` before the fence (`:232-235`).
     - **`factsOfRecord`.** One line after `:302`: the same 409. A person's report is never a counterparty's fact of record or a scorecard input.
   - **The person entry.** A new public `fetchOfPerson(Long counterpartyId, String domainRaw, String providerCode, Map<String, String> identifiers, String actor)`, placed directly after `realtimeScreeningOfPerson` (`:224`). No controller maps it. In order, it runs:
     - `requirePerson` and `EXTERNAL_DATA_FETCH`;
     - `domain(...)`, refusing a domain that is not `personFacts` with 409 `EXTERNAL_DATA_NOT_PERSON_BUREAU`;
     - the owner check, the counterparty, `inScope`;
     - `subject(cp, null, null, domain, identifiers)` (shape 400s unchanged), then the subject cut to `domain.identifiers()`. The request therefore carries the person's ID only: none of the counterparty's eight base keys.
     - `requestSubject`, then `run(...)` with `land = true`. It is never served from record **[check at cut: U3d]** (the `run` signature).
     - The private `fetch` and `subject()` are not edited.
   - **Record stamp.** One line after `:767`: `rec.setSubjectKind(domain.personFacts() ? "INDIVIDUAL" : null)`, a new nullable column (item 8's migration).
   - **Evidence subject.** `storeEvidence` (`:610`) stores a `personFacts` domain's answer under DMS subject `ExternalDataPerson`, and every other domain's under `ExternalData` as before. A new `counterparty-service/.../individual/IndividualReportEvidenceGuard.java` (the `IndividualDocumentGuard` shape) guards that subject with `requireIdentityDocumentReader`.
   - **Withholding.** In the private `recordView` (`:1030-1065`), a record with `subjectKind` INDIVIDUAL keeps its metadata but puts `"withheld": "PERSON_FACTS"` in place of `summary`, `warnings` and `data` (`:1060-1062`). Every record view goes through this method, so the panel, history, `/records/{id}` and the fetch answer (`:813`) all withhold. `fetchOfPerson`'s own answer is withheld too, so the bureau door reads the facts from the landed row, never from the answer (item 8, step 8). Records with no `subjectKind` are byte-identical.
   - **Views.** In the panel, one line beside `:301`: `if (d.personFacts()) continue;`. In freshness, the first statement of the `:225` loop skips a record whose `subjectKind` is INDIVIDUAL.
   - **Validators (config).**
     - `ExternalDataMasterValidator.bureauInput`: one test after `:237`. A `personFacts` domain is 400 ("a person's bureau report is not a counterparty scorecard input").
     - `IndividualIdentityPolicyValidator.domainProblems`: one test after `:95`. An `onlineChecks` domain marked `personFacts` is refused (it is asked only through the bureau door).
7. **The policy block** (Tier 2; `IndividualIdentityPolicySchema.java` + `IndividualIdentityPolicyValidator.java`).
   - **Shape.** An optional `consumerBureau` block: `{checks: [{idType, domain, identifierKey}], consentPurpose, validForDays}`.
     - Its keys are CLOSED (`BUREAU_KEYS` and `BUREAU_CHECK_KEYS`, beside `:133`).
     - `idType` is in `idTypes`, at most one check per ID type; `validForDays` is 1–3650.
     - The new LAST `Policy` component is `ConsumerBureau consumerBureau`, null when absent (the single constructor `:408`). Problems go through a `bureauProblems` called beside `:233-235`.
   - **Validator (config, in-process).**
     - The domain is an ACTIVE EXTERNAL_DATA_DOMAIN record, FACTS, marked `personFacts`, whose `identifierKey` is a REQUEST identifier type.
     - `consentPurpose` is an ACTIVE `PROCESSING_PURPOSE` record.
     - Each refusal is 400 naming the check.
   - **The seed is byte-identical.** `seed()` (`:416-441`) carries no block, so the door is 409 NOT_CONFIGURED until a bank adds one through maker-checker.
8. **The bureau door** (Tier 2; counterparty `individual/`).
   - **New files:** `IndividualBureauService.java`, `IndividualBureauCheck.java` (entity) and `IndividualBureauCheckRepository.java`.
   - **Routes,** directly after `:143` in `IndividualController.java`:
     - `POST /counterparty/api/individuals/{ref}/bureau` with body `{counterpartyId, providerCode?}`;
     - `GET /counterparty/api/individuals/{ref}/bureau?counterpartyId=`.
   - **Lock.** `public static final String BUREAU = KeyedLock.register("individual-bureau");` in the service.
   - **POST, in order** (refusal codes in brackets; nothing is sent before the hub call):
     1. X-Actor required (400). A named PERSON (a SERVICE / AI principal is 403 `forbiddenAutonomy`). `individual-maintain` (403).
     2. The policy read strictly (502). No `consumerBureau` block is 409 `INDIVIDUAL_BUREAU_NOT_CONFIGURED`. The person's ID type has no check: 409 `INDIVIDUAL_BUREAU_NO_CHECK_FOR_ID_TYPE`. An anonymised person: 409 `INDIVIDUAL_ANONYMISED`.
     3. An active role on the counterparty, else 409 `INDIVIDUAL_BUREAU_NO_ROLE`.
     4. **Consent**, read STRICTLY with `ConfigMasters.listActive(DataProtection.CONSENT)`. An outage is 502 `INDIVIDUAL_BUREAU_CONSENT_UNREADABLE`. A qualifying record has `subjectRef` = the person's reference, `purpose` = the policy's `consentPurpose`, `consentStatus` GIVEN (`DataProtection.java:222`: not withdrawn as of now), a `givenAt` on or before now, and a stated `counterpartyRef` (an optional key of the payload, `:24`) equal to the counterparty's. A consent with no `counterpartyRef` never qualifies. None qualifies: 409 `INDIVIDUAL_BUREAU_NO_CONSENT`, which states the purpose, never a value. The qualifying record's key and version are pinned.
     5. `hub.fetchOfPerson(cp, domain, providerCode, Map.of(identifierKey, clear))`, outside any transaction. The clear ID leaves only here, as in `IndividualIdvService.java:219-221`. It sends no name and no date of birth.
     6. Not performed (a hub refusal, failure or `SOURCE_UNAVAILABLE` / `NOT_STATED`): 502 `INDIVIDUAL_BUREAU_NOT_PERFORMED`, audited `INDIVIDUAL_BUREAU_NOT_PERFORMED` (HUMAN), with no row. A hub 4xx refusal keeps its own status and code (the IDV pattern `:222-237`).
     7. Attribution, as IDV (`:239-258`), on the answer's metadata, which the withheld view keeps (`id`, `callUid`, `resultStatus`): LANDED by THIS call, the call row's requester, counterparty, domain, record and masked subject all equal. Else 409 `INDIVIDUAL_BUREAU_UNATTRIBUTABLE`.
     8. One transaction: `keyedLock.lock(BUREAU, ref)` FIRST, then the identity fingerprint and blind index re-read. A move is 409 `INDIVIDUAL_BUREAU_STALE` and nothing is recorded. Then the landed `ExternalDataRecord` is read by the attributed record id (`ExternalDataRecordRepository`, same service). It must have `subjectKind` INDIVIDUAL, the call's `callUid` and the asked domain, else 409 `INDIVIDUAL_BUREAU_UNATTRIBUTABLE`. Its `data` (the declared facts the FACTS connector landed) and `resultStatus` are what the check row copies. The answer's `record` is withheld (item 6), so the IDV pattern of copying `record.data` from the answer (`IndividualIdvService.java:259-261`) cannot apply.
     9. Save the check row (the unique `call_uid` index refuses a second row for one call: 409) and audit `INDIVIDUAL_BUREAU_RECORDED` (HUMAN). The detail is refs, domain, provider, `callUid`, `recordId`, `resultStatus` and the consent key + version; never the ID or a fact value.
   - **The check row** (append-only, numeric id, no prefixed reference, so `PromptNormaliser.PREFIXES` is untouched):
     - who and what: individual id + ref, counterparty id + ref, policy version, domain, ID type, provider code;
     - the call: `call_uid`, `hub_record_id`, `evidence_stored_doc_id`, `result_status` (FOUND / NO_RECORD), `as_of`;
     - the inputs: consent record key + version, identity fingerprint, `subject_masked`;
     - `facts`: a copy of the landed row's declared facts (step 8), as the IDV check keeps the registry's facts (`CounterpartyPersonalData.java:95-114`);
     - `requested_by`, `recorded_at`.
   - **The hub's CURRENT rule** (`:641-672`) supersedes one person's record with the next person's on the same counterparty. The row pins its record and its own facts, so the record's state never changes what the check states.
   - **GET.** Requires X-Actor (400) and `requireIdentityDocumentReader` (`individual-maintain` or `individual-idv-verify`; 403; an RBAC outage is the posture's refusal or 503). It lists the person's checks on that counterparty, newest first, each with:
     - its facts;
     - `stale` (the identity fingerprint moved since the check);
     - `expired` (older than the policy's `validForDays` on the read date; Not stated when the policy cannot be read);
     - provider, as-of and `resultStatus`.
     It never returns the clear ID.
   - **Migration `V109.560__u4e_individual_bureau.sql`**, on BOTH lines with the same version and description. Copy the `V109.301__p_people_screening.sql` pair's types.
     - `CREATE TABLE individual_bureau_checks (...)` plus `CREATE INDEX ix_individual_bureau_checks_person ON individual_bureau_checks (individual_id, counterparty_id, id)` and `CREATE UNIQUE INDEX ux_individual_bureau_checks_call ON individual_bureau_checks (call_uid)` (one check per hub call: the CLAUDE.md uniqueness rule, on BOTH lines; `call_uid` is NOT NULL). The PostgreSQL twin uses `bigint GENERATED BY DEFAULT AS IDENTITY`, `text`, `timestamp(6) with time zone` and `NULLS FIRST` index columns, as `V109.301`'s twin does.
     - `ALTER TABLE external_data_records ADD COLUMN subject_kind varchar(20);`, nullable and NULL on every existing row (PostgreSQL `text`).
     - `ExternalDataRecord.java` gets the field after `subjectMasked` (`:90`).
     - Run `python3 scripts/check_migration_parity.py`.
   - **G3** (`CounterpartyPersonalData.java`). Two categories, appended after whatever U3d leaves at `:181` **[check at cut: U3d]**. Their codes are local constants in this class: `DataProtectionSeeds` is not edited.
     - `INDIVIDUAL_BUREAU_CHECKS`, on `individual_bureau_checks`, in the IDV category's shape (`:95-114`). Export the refs, domain, status, as-of, `subject_masked`, `facts`, `evidence_stored_doc_id` and `recorded_at`. Anonymise exactly as IDV does: `facts` → `{}`, `subject_masked` → `[ANONYMISED]`, `identity_fingerprint` → null.
     - `INDIVIDUAL_BUREAU_REPORTS`, on `external_data_records`, `baseWhere` `subject_kind = 'INDIVIDUAL'`. It matches INDIVIDUAL_REF through `id IN (SELECT hub_record_id FROM individual_bureau_checks WHERE individual_ref = ?)`, and anonymises `data` / `summary` → `{}` and `subject_masked` → `[ANONYMISED]`.
     - A report with no check row (STALE or UNATTRIBUTABLE after landing) follows its counterparty reference, as the absorptions category's null-person rows do.
     - No RETENTION_RULE is seeded: the category reads NO_RULE (Q1).
     - **The evidence bytes stay outside G3** (Decision 15). The DMS document under `ExternalDataPerson` holds the provider's whole answer, which may carry a name, address or date of birth the mapping never copies. No counterparty category covers `stored_document` today (IDV evidence included), and a category over the shared DMS table is a cross-cutting G3 change, not this lane's. The handoff names the gap (Q9).
   - **HA-DR.** `docs/DEPLOYMENT-HA-DR.md` is the integrator's file (U4 common brief). PROPOSE in handoff §9 one invariant row after `:157` and one key-map row after `:238`, for `individual-bureau` **[check at cut]**.
9. **Consumer-bureau mapping** (Tier 2, cuttable alone). `SYNTH_CONSUMER_BUREAU_WIRE_1`, with `connector()` FACTS, on `IN_CONSUMER_BUREAU`.
   - **Request.** It sends and requires `panNumber`: `{hdr, qry {panNumber}}`.
   - **Answer.** `body.rpt`:
     - `fs` coded `S` / `N` → `report.fileStatus` `SCORED` / `NO_HISTORY` (required).
     - `sc.v` → `report.score`, stated only when `fs` is `S`. A NO_HISTORY file stating a score is InvalidResponse. When `sc.min` / `sc.max` are stated, a score outside them is InvalidResponse naming the path. The bounds are not landed.
     - `enq12` → `report.enquiriesLast12m`; `odAcc` → `report.overdueAccounts`; `odAmt` (verbatim) → `report.overdueAmount`, which needs `ccy` → `report.overdueCurrency`.
   - **Nothing else is copied.** A name, address, lender list or date of birth in the wire body reaches only the evidence bytes, never the canonical `data` and never the record. The FACTS connector would land only declared facts anyway (`GovernedConnectors.java:111-123`).
   - **`emits()`** is the six paths.
10. **Seeds** (Tier 2). New `config-service/.../seed/IndiaAdaptersSeeder.java`, `@Order(54)`, in the `IndividualsSeeder` shape: absent-only and `populatedBeforeThisBoot`. Each payload goes through `ExternalDataMasterValidator.validate` (injected) BEFORE `seedIfAbsent`. A refused one stays absent and is logged.
    - **Domain `IN_CONSUMER_BUREAU`** (global record, `payload.jurisdictions ["IN-RBI"]`, `illustrative: true`). The payload carries every key `MasterSeeder.themeUDomain` puts (`:1143-1165`, copied, never called), and is checked with `ExternalDataDomains.validate("SHIPPED_CHECK", p)` as `IndividualsSeeder.java:118` does, then by the injected validator.
      - Label "Consumer credit bureau report (individual)"; `landingConnector` FACTS; `sourceSystem` CREDIT_BUREAU; `owner` COUNTERPARTY; `evidence` = `ExternalDataDomains.evidenceRule()`; `personFacts: true`; a `note`.
      - Identifier type `panNumber` (REQUEST, the policy's PAN pattern `:424`), identifiers `[panNumber]`.
      - `freshness.servedFromRecord: false` (themeUDomain would put `true` for a FACTS domain: this record must not), `path` absent.
      - Facts: `fileStatus` TEXT required, plus optional `score` NUMBER, `enquiriesLast12m` NUMBER, `overdueAccounts` NUMBER, `overdueAmount` NUMBER and `overdueCurrency` TEXT, at the item 9 paths.
    - **Provider `STUB_IN_CONSUMER_BUREAU`** (the `IndividualsSeeder` stub shape: `baseUrl ""`, `host ""`, approved false, illustrative, INR, unitCost 0, refreshDays 30, `timeoutMs` 5000).
    - **Routing `IN_CONSUMER_BUREAU`:** `{order: [STUB_IN_CONSUMER_BUREAU], illustrative: true}`.
    - **Posture.** A new `config/base-posture/in-force.d/u4-e.json` (`helix.base-posture/1`, lane `u4-e`) declares the domain and the routing record, with reasons in the `u1-a.json:414-439` register: "a person-only bureau domain; only the individuals door asks it; no provider is approved and the policy block is absent, so nothing is called". The provider is ILLUSTRATIVE and needs no declaration.
11. **The derived person fact** (Tier 3).
    - **Schema.** `bureauScore` (NUMBER) is added to `PERSON_FACTS` (`EligibilityPolicySchema.java:77-90`), with one line of javadoc.
    - **Door.** In `IndividualService.eligibilityFacts`, at `:798` (the map `facts(...)` returns), the fact is put only when all of these hold:
      - the person's latest check on this counterparty is FOUND / SCORED and states a score;
      - it is not stale;
      - it is within the policy's `validForDays` at the door's `asOf`;
      - its pinned consent is still GIVEN.
    - **Reads.** The consent is read once per request, strictly, and only when some person has a check. Any failure leaves the fact ABSENT, never a 0 and never a decline (the evaluator's NOT_EVALUATED). The policy is read only when a person has a check.
    - **Unchanged.** A policy with no rule naming `bureauScore` is byte-identical, and the door stays SERVICE-only.
12. **Reference provider seeds** (Tier 4, same seeder). These are global, `approved: false`, `baseUrl ""`, `host ""`, `illustrative: true`, with path `/wire/<shape>`:
    - `REF_LITIGATION_WIRE`, `REF_NEWS_WIRE` and `REF_SANCTIONS_WIRE` (SCREENING_RT);
    - `REF_CONSUMER_BUREAU_WIRE` (only with item 9);
    - `REF_PERSON_SANCTIONS_WIRE` (only with item 13).
    No routing is seeded or changed. They are ILLUSTRATIVE, so no declaration is needed.
13. **Person-screening mapping** (Tier 4). `SYNTH_PERSON_SANCTIONS_WIRE_1`, with `connector()` SCREENING, on `SCREENING_RT_PERSON`.
    - It sends `personName` and `nationality` and requires `personName`. It never sends a date of birth: item 1's static rule, and the individuals door sends none (`docs/INTEGRATIONS.md:383`).
    - The answer rules are item 3's.
    - It is reached only through `realtimeScreeningOfPerson`; the hub's person-screening fence is unchanged.
14. **Screens** (Tier 5).
    - **Component.** New `frontend/src/pages/IndividualBureau.tsx`, mounted directly after the exposure card (`IndividualsPanel.tsx:345`), keyed by person like its neighbours.
    - **Content.**
      - A `GateButton` "Ask the bureau", which shows before the click why it is refused: no policy block, no consent, no active role, no permission.
      - The latest check, with `StatusChip` (FOUND / NO_RECORD / STALE / EXPIRED), provider and as-of.
      - The facts through `KeyValue` / `ValueView`, an absent one reading **Not stated**.
      - No AI badge and no DeterministicBadge (provider-stated facts; UI-CONTRACT §3.1, `docs/UI-CONTRACT.md:113`). No raw JSON.
    - **`api.ts`.** `bureau` and `bureauChecks` inside `individuals`, directly after `exposure` (`:879-880`).
    - **Language.** The texts stay English; no `ar:` namespace.
    - **Checks.** `ui-contract-lint --strict` on both files, then `browser_smoke.mjs`, `ui_contract_sweep.mjs` and `individuals_ui.mjs`.

### Suites

`scripts/e2e_india_adapters_2.py`, one suite, one section group per tier. A cut tier removes its sections. It boots private config, counterparty and origination, plus two more counterparty boots for §17; if it cannot fit the default 900 s, propose its entry in the 1800 s tuple in handoff §9 (common brief) and do not edit the timeout block.

- **Tier 1**
  1. **The catalogue.** `GET /counterparty/api/external-data/wire-mappings` lists the new codes, `synthetic: true`, with `connector` (and `emits` for FACTS). U3e's four are listed unchanged.
  2. **The validator.** Each is 400 at submit, and nothing is left pending:
     - the litigation mapping on a NEWS provider;
     - the sanctions mapping on a FACTS domain (a private probe domain);
     - a FACTS mapping on a domain missing a required emitted path;
     - a mapping whose `sends` is not in the domain's identifiers.
     A valid mapped record is approved by a second person; self-approval is 403.
  3. **Litigation equivalence.**
     - The mapped and canonical providers serve one fixture to two counterparties. The landed `data`, `summary` (`cases`, `pending`, `pendingAsRespondent`, `claimedAgainstPending`), `resultStatus` and `asOf` are equal.
     - Spot values hold: `R` → RESPONDENT, `PND` → PENDING, dd-MM-yyyy → ISO, and the amount is verbatim.
     - `bad_status`, `amount_no_currency` and U3e's modes are each INVALID_RESPONSE, metered. The message names the path and the code, and contains neither the planted token nor a fixture value. The twin then answers (`fallbackUsed`).
  4. **News equivalence.** The same comparison (`items`, `adverse`, `latestPublishedOn`). `bad_scale` and `bad_url` are each INVALID_RESPONSE, with no value echoed.
  5. **Sanctions.**
     - `POST …/screening/realtime` on a mapped provider lands OPEN hits equal to the twin's: list, name, score, risk, fields. `empty_hits` lands NO_MATCH.
     - `no_record`, `bad_scale`, `bad_score` and `unknown_list` each read `screening.state NOT_PERFORMED`, with `SCREENING_REALTIME_NOT_PERFORMED` on the trail and NO hit opened.
  6. **Minimisation.** For each of the three, the recorded wire request holds the envelope plus `legalName` only. The counterparty's PAN, CIN, registration number and `cpsReference` appear nowhere in the bytes (byte search). The call's `requestSha256` equals the stub's sha.
  7. **Domain drift.**
     - On the private store, a second person approves a new version of a PROBE configured SCREENING domain with a different identifier.
     - The approved mapped provider on it is then refused before any byte leaves (U3e's H1 code, with the mismatch sentence), with zero hits.
     - The providers view lists the blocker.
     - The probe domain is restored.
  8. **Canonical unchanged.** A canonical probe's request keeps U3e §13's key order and subject. Every canonical provider view has no `wireMapping`.
- **Tier 2**
  9. **The shipped domain.**
     - `/domains` lists `IN_CONSUMER_BUREAU`, with `personFacts: true` and `jurisdictions ["IN-RBI"]`. `STUB_IN_CONSUMER_BUREAU` is approved false. The seeded routing names it alone.
     - The generic fetch of the domain is 409 `EXTERNAL_DATA_PERSON_BUREAU_DOOR`, with zero hits and NO call row. `GET …/facts` is the same 409. Real-time screening is 400 `EXTERNAL_DATA_NOT_SCREENING`.
     - An IN-RBI counterparty's panel does not list the domain.
     - A `SCORECARD_BUREAU_INPUT` naming it is 400, and so is an `onlineChecks` entry naming it.
  10. **The policy block.** Each of these is 400: an unknown key, a non-`personFacts` domain, an inactive purpose, an ID type not in `idTypes`, a duplicate ID type. A valid block is approved by a second person. The policy's other keys are byte-identical.
  11. **The door's refusals.** Each writes no row and leaves zero stub hits:
      - no X-Actor 400; a SERVICE principal 403; a person without `individual-maintain` 403; a person holding `individual-maintain` but not `external-data-fetch` 403 from the hub (its code kept, item 8 step 6);
      - no block 409; another ID type 409; no role 409;
      - no consent 409; a withdrawn consent 409; a consent for another counterparty 409;
      - config down: 502. The policy's strict read (`IndividualService.java:190-192`) refuses before the consent read, so this case proves "nothing sent on an outage", not the consent code itself. `INDIVIDUAL_BUREAU_CONSENT_UNREADABLE` maps `ConfigMasters.Read.ok() == false` exactly as `DataProtectionHubService.java:162-164` does; the handoff names this limit.
  12. **The happy path.**
      - A person holding `individual-maintain` and `external-data-fetch` records a FOUND check whose facts equal `expected_canonical`.
      - The wire request is the envelope plus `qry.panNumber` only. It contains NEITHER the person's name, NOR their date of birth in ISO, dd-MM-yyyy or yyyyMMdd form, NOR the counterparty's legal name, PAN or CIN (byte search).
      - The hub record's view (`/records/{id}`, history and the fetch answer) states `withheld: PERSON_FACTS`, with no `data`, `summary` or `warnings`.
      - The evidence document's subject is `ExternalDataPerson`. A person without `individual-maintain` / `individual-idv-verify` reading it is 403.
      - The check row's facts equal the landed record row's `data` (read on the private store), while every hub view of that record is withheld.
      - One call cannot carry two rows: on the private store, inserting a copy of the check row with the same `call_uid` fails on the unique index.
      - The trail holds `INDIVIDUAL_BUREAU_RECORDED`, and no audit detail anywhere holds the clear PAN or the score value.
  13. **Unusable answers.** `score_out_of_range`, `no_history_with_score` and `bad_status` are each 502 NOT_PERFORMED, audited, with no row. `no_record` records a NO_RECORD check that states no facts.
  14. **Two people, one counterparty.** B's check supersedes A's hub record (`recordState` SUPERSEDED). A's GET still states A's own facts, unchanged.
  15. **STALE.** The probe provider's `timeoutMs` is 10000. The stub holds the call with `POST /__mode {prefix, delay: 3}` (never the `slow` mode: 8 s is past the shipped 5 s timeout and reads NOT_PERFORMED, not STALE), while a parallel thread corrects the person's ID and waits for its 200 before the delay ends. The answer is 409 `INDIVIDUAL_BUREAU_STALE`, with no row. The trail holds `INDIVIDUAL_BUREAU_NOT_PERFORMED` or nothing; never RECORDED. The hub record landed and follows its counterparty (item 8, G3). A run where the correction did not finish inside the delay is a FAIL of the setup, never a pass. **[check at cut: U3e]** that the stub's `WIRE` hook answers after the per-prefix delay; if not, run this case on the canonical twin.
  16. **G3.**
      - `GET /counterparty/api/data-protection` lists both categories.
      - The person's subject rows include the check rows and their hub record, and no export column holds the clear PAN.
      - An erasure assessment of the person reads NO_RULE for both categories.
      - In `e2e_individuals_privacy`'s d-privacy-1 shape (a probe person whose every counterparty is closed; a second person approves the hub erasure), the check row afterwards reads `subject_masked` `[ANONYMISED]`, `facts` `{}` and a null fingerprint, and the report row's `data` / `summary` read `{}` (read on the private store). The evidence document is unchanged (Decision 15), and the suite states that.
  17. **Rows present.** `migration_proof` in the `e2e_org_hierarchy.py:338` shape for `external_data_records`. Boot a private counterparty at the post-U3 floor: `--spring.flyway.target=` the highest counterparty version on BOTH lines at `<cut>` (expected `109.500`; a later U3 fix migration raises it) **[check at cut: U3e]**, copy this suite's landed rows over the floor's columns only, then boot at the head. `subject_kind` is present and NULL on every copied row, every floor column is identical, and `flyway_ok(109.560)` holds.
- **Tier 3**
  18. **Eligibility facts.** `GET /counterparty/api/individuals/eligibility-facts` (as the SERVICE caller) states `bureauScore` for A. It is absent for the NO_RECORD person, at an `asOf` past `validForDays`, after an identity correction, and after the consent is withdrawn. An `ELIGIBILITY_POLICY` draft with a person rule on `bureauScore` validates.
- **Tier 4**
  19. **Reference seeds.** Each is approved false, connected false and callable false, with U3e's blockers. An explicit `providerCode` fetch is 409 `EXTERNAL_DATA_PROVIDER_NOT_APPROVED`, with zero hits and unmetered. The seeded routing is unchanged.
  20. **Person screening.** `POST …/individuals/{ref}/screening` on a mapped probe provider lands the same hits as the canonical twin. The request carries `personName` + `nationality` only: no date of birth and no counterparty identifier.
- **Every tier**
  21. **Nothing of record moves.**
      - `master_snapshot` is byte-identical for every counterparty. Every probe person's register row and fingerprint are unchanged by any bureau call.
      - The payloads of `SCREENING_RT`, `SCREENING_RT_PERSON`, `BH_EKYC`, `BH_CREDIT_BUREAU`, `LITIGATION`, `NEWS` and their routing are byte-identical.
      - There are no AI-actor audit events.
      - Every probe provider is reset to approved false, `baseUrl ""`, `host ""` in `finally`.
  22. **Also run unchanged:** `e2e_india_adapters_1` (after item 5's relaxation), `e2e_connector_hub`, `e2e_data_sources_config`, `e2e_individuals`, `e2e_individuals_privacy`, `e2e_individuals_screening`, `e2e_individuals_ekyc_config`, `e2e_eligibility`, `e2e_base_posture`, `e2e_smoke` and `scripts/airgap_check.py`.

### Shared files: lane e's anchors

- **U3e's `helix-common/.../ingest/wire/*`** **[check at cut: U3e]**: two default methods on `WireMapping`; the static check and the `problem(code, Spec)` overload in `ExternalDataWires`; new adapter classes; five CATALOGUE entries appended after U3e's four.
- **`ExternalDataHub.java`:**
  - one test inside `personScreeningFence` (`:281-287`);
  - one line after `:302`;
  - the new `fetchOfPerson` after `:224`;
  - one line after `:767`;
  - the subject argument of `dms.store` at `:610`;
  - the `recordView` body `:1060-1062`;
  - the one-token `problem(...)` change in U3e's H1.
  It stays out of `fetch` / `retrieve` (`:149-201`), `subject()` (`:1118-1155`), `requestBody`, `callReserved` and every U3d hunk **[check at cut: U3d]**.
- **`ExternalDataViews.java`:** one line beside `:301`, and one line at the top of the `:225` loop.
- **`ExternalDataRecord.java`:** one field after `:90`. U3e adds `wireMapping` at the same place, so put this field after U3e's **[check at cut: U3e]**.
- **`ExternalDataRegistry.java`:** the one-token `problem(...)` change in U3e's `toProvider` hunk **[check at cut: U3e]**.
- **`ExternalDataDomains.java`:** the javadoc after `:35`; the `Spec` last component (`:104`); the `personFacts` block after `:399`; the constructor `:400-402`. The identifiers check `:293-302` is U3d's **[check at cut: U3d]**.
- **`ExternalDataMasterValidator.java`:** one test after `:237`, and the one-token `problem(...)` change in U3e's block between `:117` and `:151` **[check at cut: U3e]**.
- **`IndividualIdentityPolicySchema.java`:**
  - the key sets after `:136`;
  - the `Policy` last component (`:108`);
  - one call beside `:233-235`;
  - the parse at `:408`;
  - a new `bureauProblems` method after `screeningProblems` (`:311-334`).
- **`IndividualIdentityPolicyValidator.java`:** one test after `:95`, and a `bureauDomainProblems` called after `screeningDomainProblems` in `validate` (`:30-42`).
- **`IndividualController.java`:** two routes after `:143`. **`IndividualService.java`:** at `:798` only.
- **`EligibilityPolicySchema.java`:** one map entry after `:88` (Tier 3).
- **`CounterpartyPersonalData.java`:** two categories before the closing list, appended to it after U3d's entry **[check at cut: U3d]**.
- **`scripts/run_regression.py`:** after U3e's `e2e_india_adapters_1` **[check at cut: U3e]**.
- **`scripts/e2e_india_adapters_1.py`:** the §1 relaxation only (item 5) **[check at cut: U3e]**.
- **`docs/INTEGRATIONS.md`:**
  - an append to U3e's §2d-W **[check at cut: U3e]**;
  - one §2d-P table row after `:383`;
  - one paragraph after `:394`.
  U3c's paragraph after `:327` and U3d's anchors near `:254-292` are far from these.
- **`docs/INDIVIDUALS.md`:** a new `## 15. A person's consumer bureau report` after `:437`.
- **`docs/DEPLOYMENT-HA-DR.md`** (the integrator's): rows PROPOSED in handoff §9, after `:157` and `:238`.
- **`frontend/src/pages/IndividualsPanel.tsx`:** one mount after `:345`. **`frontend/src/api.ts`:** after `:880`.
- **New files:**
  - `IndividualBureauService.java`, `IndividualBureauCheck.java`, `IndividualBureauCheckRepository.java`, `IndividualReportEvidenceGuard.java`;
  - both `V109.560` files;
  - `IndiaAdaptersSeeder.java`, `config/base-posture/in-force.d/u4-e.json`;
  - `scripts/external_data_wire_shapes_2.py`, `scripts/e2e_india_adapters_2.py`;
  - `frontend/src/pages/IndividualBureau.tsx`;
  - `docs/handoff/u4-lane-e.md`.

**Do NOT edit:**
- `MasterSeeder.java`, `MasterDataService.java`, `MasterController.java`, `IndividualsSeeder.java`, `CLAUDE.md` and any `application.yml`.
- `scripts/external_data_stub.py`, `scripts/external_data_wire_shapes.py` (U3e's), `scripts/run-all.sh`, `scripts/_ai_safety_harness.py`, `scripts/e2e_smoke.py`, `scripts/e2e_connector_hub.py`, `scripts/e2e_data_sources_config.py` and the `e2e_individuals*` suites.
- `CounterpartyDomainConnectors.java`, `GovernedConnectors.java`, `FinancialDataConnectors.java`: the canonical shapes are the contract.
- `IndividualIdvService.java`, `IndividualScreeningService.java`, `IndividualDocumentGuard.java`.
- `helix-common/.../privacy/DataProtectionSeeds.java` (U3d) and `helix-auth/.../ApiClientScopes.java` (already covers the tree).
- `airgap_check.py` and `docs/HTTP-CLIENT-INVENTORY.md`: no new outbound path or client.
- U2 lane d's IN-RBI pack files and its PAN_VERIFY / CKYC domain data.
- The FinExtract ICON template.

### Mutation proofs

Run each on a throwaway stack, then revert. State the failing case in the handoff.
- Read an unknown litigation `st` as PENDING: §3 `bad_status` fails.
- Accept a sanctions score above 1: §5 `bad_score` lands a hit.
- Read a sanctions `res.cd 04` as a clean FOUND: §5 reads NO_MATCH, not NOT_PERFORMED.
- Rescale a stated sentiment scale: §4 `bad_scale` fails.
- Drop the Spec check from H1: §7 sends a byte.
- Drop the `personFacts` test from `personScreeningFence`: §9's generic fetch lands.
- Send the full `subject()` from `fetchOfPerson`: §12's byte search finds the counterparty's PAN.
- Put the name into the bureau request: §12's byte search fails.
- Leave `data` in the withheld view: §12 fails.
- Store the person's evidence under `ExternalData`: §12's 403 fails.
- Skip the consent read: §11's no-consent case calls the stub.
- Skip the policy read's strictness (read an outage as "no block"): §11's config-down case is 409, not 502.
- Read facts from the CURRENT hub record instead of the pinned one: §14 shows B's facts on A.
- Read facts from the fetch answer's `record.data` (the IDV pattern): §12's facts are empty and the case fails.
- Drop the unique `call_uid` index: §12's duplicate insert succeeds.
- Drop the fingerprint re-check: §15 records.
- State `bureauScore` past `validForDays`: §18 fails.
- Declare `subject_kind` `DEFAULT ''`: §17's NULL check fails.
- Seed the domain without `personFacts`: §9 and `e2e_base_posture` fail.
- Seed a provider `approved: true`: §19 and `e2e_base_posture` fail.

### Decisions taken (conservative defaults)

1. Litigation, news, sanctions and the consumer bureau are wire formats in U3e's closed catalogue. There is no declarative mapping master.
2. A mapping on a configured domain declares its connector kind. It is checked against the ACTIVE domain record at submit, approval, registry read and call time, so a domain edit can only refuse a call, never reshape one.
3. Every code table is closed. An unknown code makes the answer unusable: metered, then the next provider. It is never guessed.
4. No scale is ever converted: sentiment, screening score and amounts are refused unless stated on the canonical scale.
5. A sanctions answer the mapping cannot read, including an explicit no-hit, is NOT_PERFORMED, never clean. Only an empty hit list in a FOUND answer is clean.
6. A person's bureau domain is a new kind (`personFacts`), never a reuse of `BH_CREDIT_BUREAU`, which keeps its generic-door behaviour byte for byte (Q4).
7. The person door sends only the domain's REQUEST identifiers. With the shipped domain that is the clear ID, and never the name or the date of birth.
8. A bureau check needs a GIVEN consent for the policy's purpose, read strictly before anything is sent and pinned on the row. A later withdrawal stops new checks and the derived fact, and never un-records a check.
9. A person's report is withheld from every generic hub view and kept on the check row, with its evidence under a guarded DMS subject. Its facts reach a decision only as the derived `bureauScore`, through the SERVICE-only door.
10. No second-person review of a bureau report: the facts are a provider's statement, as any landed record is. The derived fact can only ADD a rule input; absent evidence is NOT_EVALUATED, never a decline.
11. The consumer bureau domain is seeded global, scoped to IN-RBI in its payload and illustrative, with a posture declaration. It lives on no jurisdiction pack (U2d's) and in no overlay (Q5).
12. No new ProtectedAction, master type, egress channel, HTTP client or audit event type beyond `INDIVIDUAL_BUREAU_RECORDED` / `_NOT_PERFORMED`. The doors use `individual-maintain` + `external-data-fetch`.
13. No retention rule is seeded for the new categories (Q1).
14. The ID check (`panNumber`) uses the policy's own PAN pattern. The key name matches U2 lane d's PAN domains so that one entered value means one thing, but this lane never reads or edits their records.
15. The person's report evidence in the DMS (`ExternalDataPerson`) is guarded for reading but is not a G3 category in this lane: a category over the shared DMS table is a cross-cutting change that IDV's evidence also lacks (Q9). An erasure of the person therefore leaves the evidence bytes, as it leaves IDV's today, and the handoff states it.
16. A consent qualifies only when it names the counterparty (`counterpartyRef`) and was given on or before now; a consent without a counterparty never stands for every relationship.

### Open questions

- **Q1. Retention.** How long may a person's bureau report and its check be kept? The default is no rule (NO_RULE, "nothing is due"). A rule would be one maker-checker `RETENTION_RULE` per category.
- **Q2. Matching keys.** Real consumer bureaus often match on name and date of birth as well as the ID. This lane sends the ID only. Should a bank be able to add the name, and should the date of birth ever leave, with what consent wording?
- **Q3. Who reads a report.** The default reader is anyone holding `individual-maintain` or `individual-idv-verify`. Should a narrower role (for example `individual-bureau-read`) read the facts?
- **Q4. Existing person data in generic views.** `BH_CREDIT_BUREAU` (a CPR entered on the generic fetch), `BH_EKYC` (online ID&V) and `SCREENING_RT_PERSON` records still show their data in generic hub views, and their evidence sits under `ExternalData`. Should a follow-up mark them `personFacts` / withhold them, changing their byte-identical behaviour?
- **Q5. Seed or pack.** Should `IN_CONSUMER_BUREAU` move into the IN-RBI jurisdiction pack's overlay (U2 lane d's precedent for PAN_VERIFY / CKYC), rather than ship as a global illustrative seed?
- **Q6. The purpose register.** The seeded purposes (`DataProtectionSeeds.java:33-51`, U3d's file) do not list the two new categories. Should `CREDIT_APPRAISAL` name them?
- **Q7. Review before use.** Should a bureau report need a second person's review before `bureauScore` is stated, as an online ID&V match does (`onlineMatchNeedsReview`)?
- **Q9. Evidence under G3.** Should the DMS evidence of a person's report (and IDV's) become a G3 category, so an erasure or retention sweep reaches the bytes? The default is no (Decision 15): the bytes are guarded and kept, and the gap is stated.
- **Q8. Configured person domains.** Should a bank be able to add its own person-bureau domain for another ID type purely by configuration, as eKYC already is (`docs/INDIVIDUALS.md` §10)? The door supports that; only the mapping is code.

### Cut lines

These are the tier list above.
- Tier 2's items 6, 7, 8 and 10 are one unit: cutting any of them cuts all four, and with them items 9, 11 and the bureau entries of item 12. The Tier 1 catalogue is then the whole lane.
- Item 9 cut → the door speaks the canonical contract only.
- Item 11 cut → no derived fact, and `PERSON_FACTS` is unchanged.
- Item 12 cut → no reference record.
- Item 13 cut → no person-screening mapping.
- Item 14 cut → API only.
- `u4-e.json` is cut whenever item 10 is cut, since a declaration with no record fails `e2e_base_posture`.

### Risks

- **U3e is a design, not code, when this brief is written.** Every **[check at cut: U3e]** point must be re-anchored on U3e's merged code. In particular check:
  - the names of `WireMapping` / `ExternalDataWires` / `problem(...)`;
  - the H1 hunk, the `describe()` fields and the shapes module's helpers;
  - whether U3e's §1 asserts an exact list.
  If U3e is not merged at `<cut>`, this lane does not start.
- **Migration order.** U3's counterparty `V109.490` / `V109.491` / `V109.500` sort below `V109.560`. The integrator merges U3 first and runs the merged regression on a fresh data directory. The rows-present proof boots at the post-U3 floor and compares over the floor's columns.
- **`ExternalDataHub.java`** is co-edited by U3d and U3e (both merged before this lane) and possibly U3c's readers. Every hunk here is a line or a method body named above. No `fetch`, `subject()`, `requestBody` or `callReserved` hunk.
- **Shared library.** Every helix-common change needs `mvn -DskipTests clean package`. Verify the deployed catalogue and `ExternalDataDomains.Spec` with the `javap` recipe.
- **A seeded domain the panel does not list** could hide a misconfiguration. §9 asserts the domain is listed by `/domains` and refused at every generic door.
- **U3c's EWS reads of LITIGATION / NEWS** see canonical data whichever provider answered, so a mapped provider changes no trigger.

### Proposed CLAUDE.md text

Two bullets, after U3e's wire-mapping bullet:

> **"A wire mapping on a configured domain is checked against that domain's ACTIVE record."** helix-common `ingest/wire/ExternalDataWires.problem(code, Spec)`, run at submit, approval, registry read and call time. A mapping declares its connector kind (SCREENING / FACTS) and, for FACTS, every required fact path it states. No mapping may send a date of birth (the catalogue refuses to load). Code tables are closed, and scales are never converted. A sanctions answer a mapping cannot read is NOT_PERFORMED, never clean (`e2e_india_adapters_2`).

> **"A person's bureau report is asked only through the individuals door, on a recorded consent, and leaves only derived."** An `EXTERNAL_DATA_DOMAIN` marked `personFacts` (FACTS, CREDIT_BUREAU, REQUEST identifiers only) is refused on every generic hub door (409 `EXTERNAL_DATA_PERSON_BUREAU_DOOR`) and as a scorecard input. `POST /counterparty/api/individuals/{ref}/bureau` works as follows:
> - It needs a person holding `individual-maintain`, the policy's `consumerBureau` block (absent as shipped: 409), an active role, and a GIVEN `CONSENT_RECORD` for its purpose, read strictly (502).
> - It sends the clear ID only.
> - It is attributed and re-checked under `KeyedLock("individual-bureau")`.
> - The hub record is withheld (`PERSON_FACTS`), and its evidence is under the guarded DMS subject `ExternalDataPerson`.
> - The only derived fact is `bureauScore`: unstale, within `validForDays`, consent still given (`e2e_india_adapters_2`).

## Verification notes

Adversarial pass against `product/base` at `cd91fc72` (read only). Every file:line this brief cites was re-read. Fixes made in place:

- **The withheld answer cannot carry the facts.** `fetchOfPerson`'s answer is built by the private `recordView` (`ExternalDataHub.java:813`), which item 6 withholds for an INDIVIDUAL record. The IDV pattern copies facts from the answer's `record.data` (`IndividualIdvService.java:259-261`), so the door as drafted would always have recorded empty facts. Item 8 step 8 now reads the landed `ExternalDataRecord` row by the attributed record id, inside the locked transaction, requiring `subjectKind` INDIVIDUAL, the call's `callUid` and the domain; §12 compares the row's facts with the record's `data`, and a mutation proof covers it.
- **The fence test is unconditional.** `personScreeningFence(d, personDoor)` gets `personDoor = true` from the person-screening door (`:246-247`). The `personFacts` test now reads the domain flag alone; `fetchOfPerson` never passes the fence (it calls `run`), and IDV's online check, which uses the public `fetch` (`:151-153`), is fenced too. Today the conditional and the unconditional forms behave alike (real-time screening refuses a FACTS domain first, `:232-235`), so this is a design rule, not a mutation proof.
- **Score range.** The screening connector requires a score but checks no range (`GovernedConnectors.java:196-197`); "only WARNED" was wrong.
- **The domain payload** now carries `owner` COUNTERPARTY, `evidence` = `ExternalDataDomains.evidenceRule()` and a `note`, copied from `MasterSeeder.themeUDomain` (`:1143-1165`, private), with `servedFromRecord: false` in place of that helper's FACTS default, checked by `ExternalDataDomains.validate("SHIPPED_CHECK", p)` (`IndividualsSeeder.java:118`) and the injected validator (`ExternalDataMasterValidator.validate` `:64-72` dispatches EXTERNAL_DATA_DOMAIN).
- **§15 STALE could not pass.** The stub's `slow` mode sleeps 8 s (`external_data_stub.py:21`), past the 5 s provider timeout, so it reads NOT_PERFORMED. The case now uses the per-prefix `delay` (`:33-34`, `:278-281`) under a 10 s probe `timeoutMs` (range 500–60000, `ExternalDataMasterValidator.java:108-110`).
- **Uniqueness.** One check per hub call is a uniqueness: a unique index on `call_uid` on both lines, with a store-level assertion and a mutation proof. The PostgreSQL types follow the `V109.301` twin.
- **G3 shape.** The check category now anonymises exactly as IDV does (`subject_masked` → `[ANONYMISED]`, `CounterpartyPersonalData.java:95-99`) and exports `evidence_stored_doc_id`; §16 adds an erasure in `e2e_individuals_privacy`'s d-privacy-1 shape. The IDV category's line range is `:95-114`, the screenings category `:163-180`.
- **Evidence outside G3.** No counterparty category covers the DMS `stored_document` table, so a person's report bytes (like IDV evidence today) survive an erasure. Recorded as Decision 15 and Q9; the handoff states the gap.
- **Consent.** A qualifying consent must also have been given on or before now and must name the counterparty (`counterpartyRef` is optional in the payload, `DataProtection.java:24`); Decision 16.
- **Readers.** Decision's company intelligence (`CompanyIntelService.java:333`, the panel) and risk's scorecard (`BureauScorecardInputs.java:188`, `/facts`) are the only other readers of hub records; both go through doors this lane fences. Recorded under "What this lane builds on".
- **One more refusal case.** A person holding `individual-maintain` but not `external-data-fetch` is refused by the hub (403), nothing sent.

Confirmed unchanged: the migration floor `V109.390` on both lines and the U3 claims below `V109.560`; seeder order 54 free (in use 20–37, 40, 42, 43, 60; U3 44–49); `ApiClientScopes.java:66-67` covers the new routes; `requireIdentityDocumentReader` (`IndividualService.java:165-174`) is package-private and the new classes sit in its package; `DocumentReadGuard` supports a second guard by subject type (`IndividualDocumentGuard.java:15-36`); the hub's CURRENT rule (`:641-672`) supersedes a request-identifier record whoever asked, so §14 holds; `EligibilityEvaluator` fingerprints only the facts a rule names, so a policy with no `bureauScore` rule is byte-identical (Tier 3). No anchor collides with a U3 d / e co-edit (`u3-coedits-d.json`, `u3-coedits-e.json`). No client name (the policy's deny patterns, case-sensitive), no model identifier and no scratch path appears.

