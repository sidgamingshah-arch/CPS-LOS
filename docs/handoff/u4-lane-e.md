# Week U4, lane e: India adapters II — litigation, news, sanctions and the person bureau (handoff)

Branch `claude/ubi-u4-e-india-adapters-2`, cut `cd91fc72` (`product/base`) with the two U3 lanes merged on it:
U3 lane d `3a6c5bdf` and U3 lane e `9c4eef7c` (merge `55ba53cd`). Before the final verification both U3 tips were
fetched again and merged: U3 lane e `885a71a6` (merge `39ebfbee`, which only re-merged `product/base`), then U3 lane d
`f4c05b5d` (merge `b69608e1`) and U3 lane e `f5aa43f7` (merge `1428cd00`), both clean. U3 lane d's tip carries its own
merge of `product/base` `3c0195e4` (U2 lane a org placement, U2 lane d IN-RBI review), so those arrive through it; no
other lane was merged directly. No fix commit was named to this lane.

Tiers 1 to 4 are built. Tier 5 (screens) is CUT (§7). Three suite sections of the brief are not written (§7).

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. The catalogue on configured domains | helix-common `ingest/wire/WireMapping` (`connector()`, `emits()`), `ExternalDataWires` (`problem(code, Spec)`, `namesDateOfBirth`) | A mapping declares its connector kind (SCREENING / FACTS) and, for FACTS, the fact paths it emits. `problem(code, Spec)` checks the mapping against the ACTIVE domain record: same domain, the kind matches `landingConnector`, every required fact path is emitted, every key it sends is an identifier or a declared identifier type of the domain. The catalogue refuses to load a mapping that names a date of birth. The validator (`governedSpec`), the registry view and the hub's H1 re-check ask it. |
| 2. Litigation and news mappings | `SyntheticLitigationWire`, `SyntheticNewsWire` | On U3e's envelope. Closed code tables (case status, forum, sentiment); amounts verbatim with their currency; a sentiment is refused unless its scale is stated as the canonical one (`sntScale`), never rescaled. |
| 3. Sanctions on `SCREENING_RT` | `SyntheticScreeningWire` (abstract), `SyntheticSanctionsWire` | Sends and requires `legalName`. A hit's score must be in [0, 1] and `scr.sc` is required. `res.cd 04` or any answer the mapping cannot read is unusable → NOT_PERFORMED, never clean; only an empty hit list in a FOUND answer is clean. |
| 4. Stub shapes | `scripts/external_data_wire_shapes_2.py` (new) | Five shapes with their canonical twins, the wire body, hand-written expected canonical data and `EXPECTED_FACTS`, and the unusable modes, each planting a searchable value. U3e's stub and shapes file are not edited. |
| 5. Suite, registration, docs | `scripts/e2e_india_adapters_2.py`; `run_regression.py` after `e2e_india_adapters_1`; `docs/INTEGRATIONS.md` §2d-W "Mappings II" | §4. |
| 6. A person-only bureau domain | helix-common `ExternalDataDomains` (`Spec.personFacts`); counterparty `ExternalDataHub` (`fetchOfPerson`, the fences, `subjectKind`, `PERSON_EVIDENCE_SUBJECT`), `ExternalDataViews`, `ExternalDataRecord.subjectKind`; config `ExternalDataMasterValidator.bureauInput` | `personFacts` is valid only on FACTS + CREDIT_BUREAU, `servedFromRecord` false, REQUEST identifiers only, no date-of-birth identifier type. Such a domain is refused on the generic fetch and `/facts` (409 `EXTERNAL_DATA_PERSON_BUREAU_DOOR`, naming the individuals door), on real-time screening (400 `EXTERNAL_DATA_NOT_SCREENING`), as a `SCORECARD_BUREAU_INPUT` (400) and as an `onlineChecks` domain (400); it is absent from the panel and freshness. Its records are `subject_kind INDIVIDUAL`; every generic record view states `withheld: PERSON_FACTS` with no data, summary or warnings; its evidence is stored under DMS subject `ExternalDataPerson`, read only by a person holding `individual-maintain` / `individual-idv-verify` (`IndividualReportEvidenceGuard`). |
| 7. The policy block | helix-common `IndividualIdentityPolicySchema` (`ConsumerBureau`, `BureauCheck`, `bureauChecks`); config `IndividualIdentityPolicyValidator.bureauProblems` | Optional `consumerBureau {checks[{idType, domain, identifierKey}], consentPurpose, validForDays}`: closed keys, an idType of the policy, one check per type, no date-of-birth key, an ACTIVE personFacts FACTS domain, a REQUEST identifier of it, an ACTIVE `PROCESSING_PURPOSE`, validForDays 1–3650. Shipped absent. |
| 8. The bureau door | counterparty `individual/IndividualBureauService`, `IndividualBureauCheck` (+ repository), `IndividualController` (POST / GET `/api/individuals/{ref}/bureau`) | A named person holding `individual-maintain` (and the hub's `external-data-fetch`); the policy read strictly; NOT_CONFIGURED / NO_CHECK_FOR_ID_TYPE / ANONYMISED / NO_ROLE; a GIVEN consent for the purpose and THIS counterparty read strictly (502 `INDIVIDUAL_BUREAU_CONSENT_UNREADABLE`, 409 `INDIVIDUAL_BUREAU_NO_CONSENT`); the hub called with the domain's request identifiers only; attribution through the call row (409 `INDIVIDUAL_BUREAU_UNATTRIBUTABLE`); then one transaction whose first statement is `KeyedLock("individual-bureau", <individual ref>)`, the identity fingerprint re-read (409 `INDIVIDUAL_BUREAU_STALE`), the pinned hub record re-read, a unique `call_uid`. Audits `INDIVIDUAL_BUREAU_RECORDED` / `_NOT_PERFORMED` (HUMAN) with no ID and no facts. The GET states each check with `stale` and `expired`. |
| 9. Consumer-bureau mapping | `SyntheticConsumerBureauWire` | FACTS on `IN_CONSUMER_BUREAU`; sends `panNumber` only. Closed file status; a score out of range or a score on a no-history file is unusable; the name, address, date of birth and lender list on the answer never land. |
| 10. Seeds | config `seed/IndiaAdaptersSeeder.java` `@Order(54)`; `config/base-posture/in-force.d/u4-e.json` | `EXTERNAL_DATA_DOMAIN/IN_CONSUMER_BUREAU` (personFacts, IN-RBI, illustrative), the unapproved stub provider `STUB_IN_CONSUMER_BUREAU` and its routing. Each payload validated before `seedIfAbsent`. The domain and routing are declared in the posture file. |
| 11. The derived person fact | helix-common `EligibilityPolicySchema.PERSON_FACTS` (`bureauScore` NUMBER); counterparty `IndividualService.bureauScoreReads` / `bureauScore` | Stated only from the person's latest check on THIS counterparty: FOUND, file SCORED, a numeric score, identity unchanged, as-of within `validForDays`, the pinned consent still GIVEN for the purpose and counterparty. The reads run before the transaction and any failure states nothing (NOT_EVALUATED downstream, never a decline). |
| 12. Reference provider seeds | `IndiaAdaptersSeeder` | `REF_LITIGATION_WIRE`, `REF_NEWS_WIRE`, `REF_SANCTIONS_WIRE`, `REF_CONSUMER_BUREAU_WIRE`, `REF_PERSON_SANCTIONS_WIRE`: global, `approved:false`, `baseUrl ""`, `host ""`, `illustrative:true`, path `/wire/<shape>`. No routing. |
| 13. Person-screening mapping | `SyntheticPersonSanctionsWire` | SCREENING on `SCREENING_RT_PERSON`; sends the screen name (and nationality), never a date of birth. |
| G3 | counterparty `CounterpartyPersonalData` (two local constants, two categories appended) | `INDIVIDUAL_BUREAU_CHECKS` (the check rows) and `INDIVIDUAL_BUREAU_REPORTS` (the `subject_kind INDIVIDUAL` hub records), both matched by INDIVIDUAL_REF; anonymise facts / data / summary and the masked subject. No retention rule is seeded. |

## 2. Commits

`700cea57` wire mappings on configured domains and the five adapters · `b8ffab40` stub shapes II · `9549512a` Tier 1
suite, registration, INTEGRATIONS · `28a7b7da` Tiers 2–4 (the person bureau, the policy block, the door, V109.560, G3,
seeds, `bureauScore`) · `71d3b713` the Tier 2–4 suite sections · `39ebfbee` merge of U3e `885a71a6` · `6dadc853`
review fixes · `23874398` suite fixes from the first full run · `b69608e1` / `1428cd00` merges of the moved U3 tips ·
this handoff.

## 3. Migrations

counterparty-service `V109.560__u4e_individual_bureau.sql` on both lines (`db/migration`, `db/migration-postgres`):
the `individual_bureau_checks` table, `ix_individual_bureau_checks_person (individual_id, counterparty_id, id)`, the
unique `ux_individual_bureau_checks_call (call_uid)`, and the nullable `external_data_records.subject_kind
varchar(20)` (`text` on PostgreSQL), no default. `check_migration_parity.py` OK. The block's unused numbers
`V109.561`–`V109.569` are lost. U3's `V109.490` / `V109.491` / `V109.500` sort below it.

**Borrower-side personal data: yes.** `individual_bureau_checks` (a person's bureau facts, masked ID, consent pin) and
the INDIVIDUAL hub records. Both are declared in `CounterpartyPersonalData` (above). The evidence bytes in the DMS are
NOT a G3 category (Decision 15, Q9).

## 4. Verification

All on the merged tip `ce607354` (U3d `f4c05b5d` + U3e `f5aa43f7` merged in), the Java 21 compiler release used here.

| Check | Result |
|---|---|
| `mvn -DskipTests clean package` | rc 0; `javap` on the deployed counterparty jar's helix-common shows `ExternalDataDomains$Spec.personFacts()` |
| fresh `HELIX_DATA_DIR`, `scripts/run-all.sh`, `e2e_base_posture --live` | 31 passed, 0 failed |
| full `scripts/run_regression.py` | **PASS — 263 suites, 21,634 checks passed, 0 failed**, 6,472 s; report `regression-reports/20261225T060002.md` / `.json` (committed `b83e905d`) |
| — this lane's suites in that run | `e2e_india_adapters_2` 214/0, `e2e_india_adapters_1` 220/0 |
| — neighbours touched by the merges | `e2e_aa_consent` 226/0, `e2e_postgres_profile` 142/0, `e2e_org_routing` 109/0, `e2e_org_rollups` 52/0, `e2e_channel_intake_safeguards` 83/0 |
| static guards | `check_client_content` rc 0 (hard), `check_migration_parity` OK, `check_http_client_timeouts`, `check_pinned_supply_chain`, `check_masters_catalogue`, `airgap_check`, `gen_http_client_inventory --check` all pass; `e2e_airgap_check` 84/0 |

**The first full run** (before `23874398` and the U3d tip `b6eef46f`) failed 6 checks, all fixed and green in the run above:

| Suite | Cause | Fix |
|---|---|---|
| `e2e_india_adapters_2` (2) | the suite's newly seeded `w2.*` actors met a stale RBAC directory cache | the suite invalidates the cache on counterparty and origination after seeding (`23874398`) |
| `e2e_india_adapters_2` (1) | the suite expected a second LANDED check on an unchanged provider reference; the hub answers DUPLICATE | the suite expects 409 `INDIVIDUAL_BUREAU_UNATTRIBUTABLE` naming DUPLICATE with no row, then a fresh reference lands a new check (decision 27, Q11) |
| `e2e_india_adapters_1` (1) | its §13 key check did not know lane II's wire-mapping references | `REFS_II` added to the expected set |
| `e2e_aa_consent` (1) | U3d's own uncounted second expired-consent refusal | U3d's moved tip `b6eef46f`, merged |
| `e2e_postgres_profile` (1) | jars older than the merged source | the clean rebuild |

**Mutation proofs** (each: one line changed, counterparty-service rebuilt, `e2e_india_adapters_2` run on its private stack, the line reverted and rebuilt; `git status` clean after):

| # | Line reverted | Result | Check that failed |
|---|---|---|---|
| M1 | `ExternalDataHub.personScreeningFence`: `if (d.personFacts() && !personDoor)` made `if (false && …)` | 213/1 | "the generic fetch of the domain is 409 EXTERNAL_DATA_PERSON_BUREAU_DOOR" — the call fell through to the subject check (409 `EXTERNAL_DATA_SUBJECT_INCOMPLETE`): still nothing sent, but the door guard is what the suite pins |
| M2 | `ExternalDataHub.storeEvidence`: subject `PERSON_EVIDENCE_SUBJECT` replaced by `"ExternalData"` | 212/2 | "the evidence document's subject is ExternalDataPerson"; "a person without individual-maintain / individual-idv-verify reading it is 403" (got 200) |
| M3 | `IndividualBureauService.consentOf`: the `GIVEN` status test removed | 212/2 | "a withdrawn consent: 409 INDIVIDUAL_BUREAU_NO_CONSENT" (got 200, a check landed); "every refusal: zero stub hits and no check row" |

Not run (time; each needs a rebuild and a ~3-minute suite run), listed for the integrator: leaving `data` in the withheld record view; dropping the unique `call_uid` index on both lines; stating `bureauScore` past `validForDays`; seeding a provider `approved: true`. Each has a direct assertion in `e2e_india_adapters_2` (§§ withheld view, unique index, staleness, catalogue) that would be expected to fail.

## 5. Independent review

Two reviewer subagents read the branch's diff against the cut, independently of this handoff: one on the backend
(correctness, concurrency, data integrity), one on test honesty (does each check prove what its label says).

**Backend: no correctness defect; four reliability items, all fixed in `6dadc853`.**
- A DUPLICATE hub answer on a repeat ask was refused with an unexplained text: now the text says it was a repeat and
  nothing was recorded (Decision 27).
- A failed audit write on a NOT_PERFORMED refusal was swallowed: now logged (Decision 28).
- `individual_bureau_checks.facts` was sized 4000, smaller than the hub record's data it copies: now 60000 on SQLite
  (`text` on PostgreSQL), with the comment corrected (`{}` once anonymised).
- `personFacts` was accepted on an ORIGINATION-owned domain and the generic `retrieve` did not refuse it: now the
  domain parse requires a COUNTERPARTY owner and `retrieve` refuses a personFacts domain first.

Quality items fixed: `expired` on the GET now uses the same date rule as `bureauScore` (UTC recorded date +
validForDays). Two are kept as built and documented. Consent and role are read at ask time, not again under the lock:
the brief asks for consent at ask time, and the lock re-checks identity and the pinned record. The evidence bytes are
outside G3 (Decision 15, Q9).

**Test honesty: fifteen items, most strengthened in `6dadc853`.** Self-approval is asserted 403. A positive control
was added for the wire-mapping check. The minimisation call is asserted 200 with exactly one stub hit, read from the
newest call row. SERVICE and AI-agent principals are refused on both doors. Each refusal names its own reason. The PAN
is shown absent from the answer, the GET, `external_data_calls` and every `audit_events` row; the name and date of
birth are absent from the person's events. Each unusable mode adds exactly one audit event. Supersession is asserted
precisely (B CURRENT, A SUPERSEDED). Both people's `bureauScore` are asserted. The eligibility probe is rejected and
the reject asserted. The reference providers are asserted unapproved, with empty `baseUrl` / `host` and usage
unchanged. The policy and routing restores are verified after cleanup. What remains uncovered is listed in §7.

**Found by the first full run and fixed in `23874398`.** The suite seeded its actors without invalidating the
services' RBAC caches, so two refusal checks read the stale directory. A repeat ask on an unchanged provider reference
is the hub's DUPLICATE, not a fresh landing, so the check now expects the 409 and a new reference to land.
`e2e_india_adapters_1` now expects this lane's five reference providers in its wire-mapping view check. The one
`e2e_aa_consent` failure of that run was U3 lane d's own uncounted second expired-consent refusal, which its moved tip
`b6eef46f` fixes; it passes after the merge.

**Co-edited hunks (anchor text).**
- `ExternalDataHub.java`: `personScreeningFence` — one `if (d.personFacts()) { throw personBureauDoor(d); }` test after
  its existing personScreening test (it reads the domain alone, never `personDoor`; round 2, u4e-backend-5);
  `factsOfRecord` — the personFacts 409 as its first check; the record build — `rec.setSubjectKind(...)` after
  `rec.setWireMapping(...)`; `storeEvidence` — the subject chosen by `personFacts`; `recordView` — the withheld branch
  before the data puts; the new `fetchOfPerson` method after `fetch`. No `fetch`, `subject()`, `requestBody` or
  `callReserved` hunk (H1's Spec check uses the overload `problem(code, Spec)`).
- `ExternalDataViews.java`: one `personFacts` skip in the panel loop and one `INDIVIDUAL` skip in freshness.
- `CounterpartyPersonalData.java`: two local constants and two entries appended after U3 d's entry in the `List.of`.
- `IndividualController.java`: the two bureau routes after the screening routes.
- `run_regression.py`: one entry directly after `("e2e_india_adapters_1", ...)`.
- `docs/INTEGRATIONS.md`: the "Mappings II (U4 lane e)" paragraph and table after the `e2e_india_adapters_1`
  reference-seeds paragraph in 2d-W.
- `scripts/e2e_india_adapters_1.py`: §1's U3e reference-provider check relaxed from the whole list to its first four
  entries (`[:4]`), since this lane's seeder adds five more; and `REFS_II` (this lane's five reference codes) added to
  the expectation of §13's "every provider view carries the wireMapping key" check. Both hunks survived the merge of
  U3e's moved tip unchanged.

## 6. Decisions taken

Decisions 1–16 of the brief stand as written. In addition (each the conservative reading):

17. **What a mapping may send** (corrected in round 2, u4e-suites-docs-15). The brief's "sends ⊆ the domain's
    identifiers" holds for every mapping but one: `panNumber` (IN_CONSUMER_BUREAU) and `personName`
    (SCREENING_RT_PERSON) are plain identifiers of their domains, and no mapping sends `screenName`. Only
    SYNTH_PERSON_SANCTIONS_WIRE_1's `nationality`, a declared identifier TYPE of SCREENING_RT_PERSON and not one of its
    identifiers, needed the widening. The rule is: every key sent is an identifier or a declared identifier type of the
    ACTIVE domain record; nothing else may be sent. §20 now proves the person-sanctions mapping through it.
18. **A stated sentiment needs its scale.** A news item stating a sentiment without `sntScale` is unusable, never read
    on an assumed scale.
19. **`scr.sc` is required** on a sanctions hit, and the hit lists are required on a FOUND answer: an absent list is
    unusable, never "no hits".
20. **Domain drift** is tested on `SCREENING_RT` itself (a domain edit that removes the key the mapping sends refuses
    the call before a byte leaves).
21. **Several consents.** Of the qualifying consents for (person, purpose, counterparty), the latest record id wins;
    a withdrawn latest one means no consent, whatever earlier ones say.
22. **`bureauScore` consent.** The derived fact re-reads the PINNED consent key and requires it still GIVEN for the
    same subject, purpose and counterparty; another consent given later does not revive a check pinned to a withdrawn
    one.
23. **`expired` on the GET** is null with a `policyNote` when the policy cannot be read; the read itself never fails
    on it (the checks are still listed).
24. **No RETENTION_RULE** is seeded for the two categories (Q1): an erasure assessment states the categories' rows
    with the ordinary verdicts (on the suite's stack REFUSED_PURPOSE_ACTIVE, the relationship being live).
25. **The consent read's limit.** `ConfigMasters.listActive` is read once per ask; a consent register too large for
    that read fails closed (502 `INDIVIDUAL_BUREAU_CONSENT_UNREADABLE`), never a partial read.
26. **The independent review** used two reviewer subagents (backend, test honesty) rather than a Workflow: the
    session had no explicit opt-in to multi-agent orchestration. No UI was touched, so there is no frontend lens.
27. **A check is recorded only from a report THIS call landed.** When the hub answers DUPLICATE (the provider repeated
    a reference and an answer it already gave, so nothing new landed) the door refuses 409
    `INDIVIDUAL_BUREAU_UNATTRIBUTABLE`, saying it was a repeat, and records nothing; the earlier check stands. A new
    report (a new provider reference) lands as a fresh check. The alternative, re-recording the earlier record as a new
    check, would date a report as of a call that did not produce it (Q11).
28. **A failed trail write on a NOT_PERFORMED refusal** is logged (WARN) and the refusal still answers; the refusal is
    never turned into a 500 because its own audit failed.
29. **A sanctions hit's matched-field list (`f[]`) is optional** (round 3, recorded from u4e-backend-1).
    `SyntheticScreeningWire` reads `f` as optional: an absent list lands as an empty `fields` list. Each code the list
    states is still checked against its table. The list is not a closed-table code, so U3e's rule that every
    closed-table code is required does not reach it.

Changed outputs that are not byte-identical: the U3e reference-provider list grows by five records (§1 of
`e2e_india_adapters_1` relaxed accordingly); `/domains` lists one more domain; `INDIVIDUAL_IDENTITY_POLICY` gains an
optional key (absent as shipped, so the shipped record is byte-identical); the G3 inventory lists two more categories;
`PERSON_FACTS` gains `bureauScore`. Every other existing output is byte-identical (`e2e_india_adapters_2` §21).

## 7. What was cut, and what must follow

- **Tier 5 (item 14, screens): CUT.** API only. A follow-up adds the "Bureau report" fold on the person's screen
  (`frontend/src/pages/Individuals*`), the withheld note on the hub record view, and the five mappings in the Data
  connectors fold; with a browser suite.
- **Suite sections not written:** none since round 2. §15 (STALE under a delayed stub answer and a parallel identity
  correction), §17 (rows present: a store at the floor `V109.500` booted to `V109.560`, `subject_kind` NULL on every
  copied row) and §20 (person screening through `SYNTH_PERSON_SANCTIONS_WIRE_1`) are written (u4e-backend-6).
- **Cases the suite still does not exercise:** the consent read's 502 (`INDIVIDUAL_BUREAU_CONSENT_UNREADABLE`, a
  consent register too large for one `listActive` read), and the door's own future-`givenAt` rule. The CONSENT_RECORD
  gate refuses a future `givenAt` with 400 before it can be recorded, so the door's rule is unreachable through the
  governed API. The suite asserts that 400 and says so; the door keeps its rule as defence in depth. Every other case
  the round-1 test-honesty review listed is now a case: `person_sanctions_v1`, eicar, notfound, consent latest-wins
  across keys, `NO_CHECK_FOR_ID_TYPE`, `ANONYMISED`, a `providerCode` on the request, and the exact erasure verdicts.
  The suite's probe master records (actors, providers) are left on its private stack, which it deletes.
- **Hub provider text: fixed in round 3** (the u4e-backend-4 follow-up). `ExternalDataHub.reasonOf` now masks every
  subject value of four or more characters the provider's text echoes, case-insensitively and before the 300-character
  cut. The diagnosis itself is kept: the 4xx call row and NOT_STATED reason, and the 5xx call row and
  `EXTERNAL_DATA_PROVIDER_UNAVAILABLE` summary, still carry it. The masking applies to every domain and to the AA path,
  which posts through the same `callReserved`. The suite's whole-store PAN scan (§22) now has no exception (§11).
- **Seeder types written** (`IndiaAdaptersSeeder`): `EXTERNAL_DATA_DOMAIN` (1), `EXTERNAL_DATA_PROVIDER` (6),
  `EXTERNAL_DATA_ROUTING` (1). No new master type.

## 8. Open questions for the owner

Q1–Q9 of the brief stand unchanged (retention; matching keys; who reads a report; existing person data in generic
views; seed or pack; the purpose register; review before use; evidence under G3; configured person domains). Added:

- **Q10.** Should a mapping be allowed to send a declared identifier TYPE of the domain that is not one of its
  identifiers (Decision 17; today only the person-sanctions mapping's `nationality`), or must a bank's person domain
  list such a key as a plain identifier too?
- **Q11.** When a person's bureau answer repeats a report already on record (the hub's DUPLICATE), should the door
  record a new check pointing at the old report (dated now), or keep refusing as built (Decision 27)?
- **Q12.** A report's validity window (`validForDays`, for `bureauScore` and the GET's `expired`) runs from the UTC
  date the check was recorded, not the provider's as-of. Should a report whose provider as-of already predates the
  window be refused at the door, or read as expired? As built, it is neither (u4e-backend-3, refuted as a defect).
- **Q13.** G3 records a withdrawal as a new version of the same consent key, and `bureauScore` reads the key's current
  version. So a re-grant of that key (a third version, GIVEN) revives a check recorded before the withdrawal. Should a
  check recorded under a version that was later withdrawn stay dead after the re-grant, so that only a fresh ask
  restores the fact? (u4e-suites-docs-13, refuted as a defect.)

## 9. Proposed text for the files the integrator edits

**CLAUDE.md**, two bullets after U3e's wire-mapping bullet (the external data hub bullets):

> **A wire mapping on a configured domain is checked against that domain's ACTIVE record** (U4e). helix-common
> `ingest/wire/ExternalDataWires.problem(code, Spec)`, run at submit, approval, registry read and call time. A mapping
> declares its connector kind (SCREENING / FACTS) and, for FACTS, every required fact path it emits; it sends only
> identifiers or declared identifier types of the domain. No mapping may send a date of birth (the catalogue refuses to
> load). Code tables are closed and scales are never converted. A sanctions answer a mapping cannot read is
> NOT_PERFORMED, never clean (`e2e_india_adapters_2`).

> **A person's bureau report is asked only through the individuals door, on a recorded consent, and leaves only
> derived** (U4e, counterparty V109.560). An `EXTERNAL_DATA_DOMAIN` marked `personFacts` (FACTS, CREDIT_BUREAU,
> REQUEST identifiers only) is refused on every generic hub door (409 `EXTERNAL_DATA_PERSON_BUREAU_DOOR`), on real-time
> screening, as a scorecard input and as an ID&V domain. `POST /counterparty/api/individuals/{ref}/bureau` needs a
> person holding `individual-maintain` and `external-data-fetch`, the policy's `consumerBureau` block (absent as
> shipped: 409), an active role on the counterparty and, for its purpose and that counterparty, a latest `CONSENT_RECORD`
> that is GIVEN (a withdrawn latest record, under any key, is no consent), read strictly (502); it sends the clear ID only, is attributed to its call and re-checked under
> `KeyedLock("individual-bureau")`. The hub record is withheld (`PERSON_FACTS`) and its evidence sits under the guarded
> DMS subject `ExternalDataPerson`. The only derived fact is `bureauScore` (unstale, within `validForDays`, the pinned
> consent and the latest consent record still given). Both tables are G3 categories; no retention rule ships (`e2e_india_adapters_2`).

**docs/DEPLOYMENT-HA-DR.md** (the brief's anchors at `cd91fc72`):

- §4 invariant table, after `:157`:
  > | One bureau check per hub call, recorded only while the person's identity is the one asked on | counterparty `IndividualBureauService.record` | `KeyedLock("individual-bureau", <individual ref>)` first; the fingerprint and the pinned hub record re-read under it; unique `ux_individual_bureau_checks_call (call_uid)` on both lines |
- §4 key map, after `:238`:
  > | `individual-bureau` | the individual's reference (never the ID) | counterparty-service |

**requireGlobal lines:** none (no new global-only master).

**FEATURE-COVERAGE.md:** one row under the external data hub:
> | Person credit-bureau report (consented, derived `bureauScore` only) | counterparty `individual/IndividualBureauService`, hub `fetchOfPerson` | API; screens a follow-up | `e2e_india_adapters_2` |

**Timeout tuple:** none (the suite fits the default 900 s).

## 10. Round 2 — integration review

The integrator's review of `b77c682b` (2026-12-25) confirmed eighteen findings and refuted two. Every confirmed finding
is fixed on the branch, one commit per finding or tight group. Each suite finding adds the case that would have caught
it, proved by a mutation (the table below).

**Merges.** `origin/product/base` `d94c71d7` (`a7b26aed`) and U3e `ceb0de13` (`3ab0ffcd`). Both were re-fetched before
the final regression and neither had moved, so there was no second merge.

### Findings and changes

| Finding | Change | Commit | Proof |
|---|---|---|---|
| u4e-backend-2 (consent: a withdrawal under a second key was ignored) | `IndividualBureauService.latestConsent`: of the ACTIVE CONSENT_RECORDs for the person, purpose and counterparty with `givenAt` no later than now, the highest id is the latest, whatever its status. The door asks only when that record is GIVEN, and pins it. `bureauScore` keeps the pinned-key test (Decision 22) and also requires the latest record to be GIVEN | `22b68051` | §11 person E (E1 given, E2 given then withdrawn: 409, nothing sent, no row); §18 A2 cycle (given 748, withdrawn absent, given again 748). Mutations R1, R2, S6 |
| u4e-backend-1 + suites-docs-8 (`rl` / `cat` / `r` read as optional) | read with `required=true`, as U3e's closed-table rule says; Mappings II states it | `323a77a0` | shapes_2 `absent_code` per shape (§3, §4, §5, §13, §20), plus `no_record_no_ref`, `sparse`, `empty_cases`, `snt_no_scale`, `empty_lists`; an unknown mode now raises. Mutations R8, R9, R10 |
| u4e-backend-6 + suites-docs-5 / -6 / -7 (§15, §17, §20 unwritten) | §15 STALE on dedicated person S (stub delay 3 s, provider timeout 10 000 ms, a parallel identity PUT that must return 200 before the delay ends); §17 rows present at the floor `V109.500` booted to the head `V109.560`; §20 person screening through `SYNTH_PERSON_SANCTIONS_WIRE_1` and its canonical twin, with a run-only `screening` block, restored in finally | `b3ca1279` | Mutations R4 (fingerprint re-check), R7 (`DEFAULT ''`), S8 (identifier-type arm) |
| suites-docs-3 (no config-down case) | §11 warms the RBAC directory, stops the private config-service (suite-side `restart_config`), asks, and expects 502, nothing sent, no row; config comes back and the policy is re-verified | `b3ca1279` | Mutation S1 |
| suites-docs-2 (A and B had the same report) | shapes_2 `ok_b` (655, no overdue amount or currency) and `EXPECTED_FACTS_B`; §14 compares A's GET with the literal; §18 A 748, B 655 | `b3ca1279` | Mutation S2 |
| suites-docs-12 (the latest-check rule never decided anything) | §18: B's latest check is a fresh NO_RECORD (absent, the earlier 655 not read); a twin NO_HISTORY answer with a score for person NH (absent) | `b3ca1279` | Mutations R6, S3 |
| suites-docs-4 (erasure verdicts not compared; no anonymisation) | §16 asserts A's two categories exactly {`REFUSED_PURPOSE_ACTIVE`} with no row lacking a verdict; d-privacy-1 anonymises a closed-relationship person through the hub (dpo.officer proposes, dpo.checker approves; the three individual retention rules shortened for the run and restored, also in finally) and reads the store; the suite now boots all nine services, since the hub proposes only on a complete assessment | `b3ca1279` | Mutation S4 |
| suites-docs-1 (the connector-kind and emits branches never ran) | after §11: IN_CONSUMER_BUREAU requires `report.unemitted` → (a) a new mapped provider 400, (b) WIRE2_E2E_CB's blocker, (c) the ask refused before a byte leaves; §7b drifts LITIGATION to FACTS (the domain gate refuses a FACTS SCREENING_RT, as the suite prints) | `b3ca1279`, `ef1b7014` (table example) | Mutations S9, S10 |
| suites-docs-9 (docs sections missing) | INDIVIDUALS.md §15; INTEGRATIONS §2d-P row and the personFacts paragraph | `61eed964` | — |
| u4e-backend-4 (provider text could echo the PAN) | the not-STATED branch writes only the hub's outcome code and the call uid (`lastCallUid`) to the NOT_PERFORMED event and the 502 | `330e15ca` | shapes_2 `reject_echo` (422 echoing `qry.panNumber`, person R): the PAN absent from the response and from every `audit_events` detail and summary; the event names outcome and call uid. Mutations R3, S5 |
| u4e-backend-5 + suites-docs-15 item 1 (fence read `personDoor`) | `if (d.personFacts()) throw personBureauDoor(d);`; §5's hunk text now matches | `4bf95d12` | Mutation R5 (no case can observe the change itself; the fence's test is what R5 removes) |
| u4e-backend-7 (seeder re-validated delivered records) | `seed()` returns first when `masters.delivered(type, key, null)` | `327f0997` | §7 restarts config during the SCREENING_RT drift and asserts no "REF_SANCTIONS_WIRE is refused by its validator" line. **The first version of this check was vacuous**: health answers before Spring's startup runners, so the log was read before the seeder ran and the check passed with the guard removed (S7 first run: 317/0). `2ae47f09` makes `restart_config` wait for the schema self-check line, written after the seeders, and requires it. S7 then fails as it should (316/1) |
| suites-docs-11 (searches narrower than claimed) | §22 scans every text column of every table of the private counterparty.db for every probe person's clear PAN, case-insensitively, with the `reject_echo` call row as the one stated exception; rv / hist / panel searched; every audit event's detail parsed for a `score` key or a 748 / 655 value | `b3ca1279` | Mutations R3, S5 |
| suites-docs-14 (the generic fetch carried no identifiers) | after §11 routes the domain: a generic fetch with `{panNumber}` and the domain's /facts are 409 `EXTERNAL_DATA_PERSON_BUREAU_DOOR`, zero stub hits, no call row | `b3ca1279` | Mutation R5 fails this case too (it lands a record: 1 hit, 1 call) |
| suites-docs-10 (`bad_url` could not fail) | the exact planted URL kept in `LAST_PLANTED`; the check is case-insensitive | `b3ca1279` | Mutation S11 |
| suites-docs-15 items 2-4 | Decision 17 and Q10 corrected (`panNumber` and `personName` are identifiers; only `nationality` needed the widening; no mapping sends `screenName`); the `run_regression.py` description and the suite docstring cover §1–§22 and no longer name a decision service | `b3ca1279`, `f4268be5` | — |
| u4e-backend-8 (mutations unlisted) | the twenty listed below with their result; this round's own sixteen besides | this commit | — |

**Refuted, no change.**
- u4e-backend-3 (window from the recorded date, not the provider's as-of) is now owner question Q12.
- u4e-suites-docs-13 (a re-grant of the same key revives an earlier check) is now owner question Q13.

**Decision 24 is right.** `erasureVerdict` refuses a row whose purpose is live before it reads any retention rule, so
a live relationship's rows read `REFUSED_PURPOSE_ACTIVE`. `NO_RULE` is the retention-sweep preview's category status,
not an erasure row's verdict. §16 now asserts the exact set.

**Found while proving, recorded as facts.**
- A future `givenAt` is refused 400 at the CONSENT_RECORD gate, so the door's own future-`givenAt` rule cannot be
  reached through the governed API. §11 asserts the 400, and the rule stays as defence in depth (§7).
- The 502 of an unusable bureau answer names SOURCE_UNAVAILABLE, the hub's outcome when no provider in the order gave a
  usable answer. The call-log row names INVALID_RESPONSE and the path, so the path checks read the call log.
- The screening connector does not keep `lists` on the hit record, so §20 compares hits without it.
- **Harness lesson.** A mutation run must rebuild every module the previous mutation changed. Restoring the source of
  a counterparty mutation does not rebuild its jar, so the next config-only mutation ran with the earlier mutated
  counterparty (S7's first run showed S6's consent failures). The script now rebuilds after every restore, and
  S7, S14 and S15 were re-run clean.

### Mutation proofs

Each one: the line changed, the module rebuilt (a helix-common change with `clean`), `e2e_india_adapters_2` run on its
private stack, the line restored and rebuilt. `git status` was clean after the last run. The unmutated suite is
317 passed, 0 failed.

**The brief's twenty:**

| # | Brief mutation | Run | Result | Check that failed |
|---|---|---|---|---|
| 1 | unknown `st` read as PENDING | R13 | 313/4 | LITIGATION bad_status: INVALID_RESPONSE, metered; the canonical twin answers |
| 2 | sanctions score above 1 accepted | R11 | 314/3 | sanctions bad_score: NOT_PERFORMED, no hit opened |
| 3 | `res.cd 04` read as clean | not run | — | expected: §5 `no_record` (screening NOT_PERFORMED, never clean) |
| 4 | sentiment rescaled | R12 | 314/3 | NEWS bad_scale: INVALID_RESPONSE, metered |
| 5 | H1's Spec check dropped | not run as one change; each arm of `problem(code, Spec)` removed separately: S8, S9, S10 | caught | the arms' cases (§20, the required-fact drift (a)–(c), §7b); the hub's own call of the check is expected to fail §7's "refused before any byte leaves" |
| 6 | the personFacts test dropped from the fence | R5 (and round 1's M1) | 314/3 | the generic fetch is 409 PERSON_BUREAU_DOOR; with identifiers it landed a record (1 hit, 1 call) |
| 7 | the full subject sent from `fetchOfPerson` | round 3, T1 | 320/2 | §18's canonical NH request: its subject is exactly {panNumber} (got the counterparty's cpsReference, legalName, registrationNo, CIN, PAN, GSTIN); its bytes hold no counterparty value. §12's wire check cannot catch it: a mapping sends only its sends() keys |
| 8 | the name put into the request | round 3, T2 | 320/2 | the same two §18 canonical-request checks (subject {panNumber, personName}; the name in the bytes) |
| 9 | `data` left in the withheld view | S12 | 315/2 | the record view and the counterparty's history state withheld with no data |
| 10 | evidence under `ExternalData` | round 1, M2 | 212/2 | the evidence subject is ExternalDataPerson; an unentitled reader is 403 |
| 11 | the consent read skipped (its GIVEN test) | round 1 M3; this round S6 | 313/4 | a withdrawn consent: 409 NO_CONSENT (got 200); every refusal: zero hits, no row; the second-key case |
| 12 | the policy read's strictness skipped | S1 | 316/1 | config down: 502, never 409 NOT_CONFIGURED |
| 13 | facts from the CURRENT hub record | S2 | 316/1 | A's GET states A's own facts, not B's |
| 14 | facts from `record.data` | not run as worded; S12 leaks the record's data into the hub view and is caught | — | expected: §12 "on the store … its data equals the check row's facts" and the withheld-view check |
| 15 | the unique `call_uid` index dropped (both lines) | S16 | 311/6 | one call cannot carry two rows (the copy landed and became A's latest check: A's facts and bureauScore then fail) |
| 16 | the fingerprint re-check dropped | R4 | 315/2 | 409 INDIVIDUAL_BUREAU_STALE (got 200); no check row, no RECORDED event |
| 17 | `bureauScore` past `validForDays` | S13 | 316/1 | at an asOf past validForDays it is absent |
| 18 | `subject_kind DEFAULT ''` (both lines) | R7 | 316/1 | subject_kind NULL on every copied row (got '') |
| 19 | the domain seeded without personFacts | S14 | 192/57 | /domains lists personFacts; every generic door 409; the run ends early |
| 20 | a provider seeded approved true | S15 | 307/10 | the validator refuses it (an approved provider needs a baseUrl), so the seeded stub, routing and references are absent; their ships-unapproved checks fail |

**This round's own:**

| Run | Change | Result | Check that failed |
|---|---|---|---|
| R1 | `latestConsent` picks among GIVEN records only | 314/3 | E's latest withdrawn: 409 NO_CONSENT (got 200); A's bureauScore absent under the withdrawn A2 |
| R2 | `bureauScore` without the latest-record test | 316/1 | A's bureauScore absent while A2 is withdrawn |
| R3 | the hub's reason text back in `why` | 308/9 | no audit event holds the clear PAN; the event names outcome and call uid; the whole-store PAN scan; the 502 quotes no path |
| R6 | `bureauScore` reads the first FOUND check, not the latest | 316/1 | B's latest is NO_RECORD: absent (an earlier 655 not read) |
| R8 / R9 / R10 | `rl` / `cat` / `r` back to optional | 313/4, 314/3, 314/3 | that shape's absent_code case (and person sanctions for `r`) |
| S3 | the SCORED test dropped | 316/1 | a NO_HISTORY file with a score states no bureauScore |
| S4 | repAnon `data` → `dat` | 315/2 | the erasure approval (500), and the report row's data anonymised |
| S5 | `" asked on " + clear` appended to `why` | 309/8 | every refusal quotes no PAN; the audit and store scans |
| S7 | the seeder's delivered guard removed | 316/1 (after `2ae47f09`; 317/0 before) | the config restart logs no validator line for REF_SANCTIONS_WIRE |
| S8 | the identifier-type arm removed | 290/3, run ended | REF_PERSON_SANCTIONS_WIRE absent; §20's WIRE2_E2E_PS refused at submit |
| S9 | the required-emits loop removed | 314/3 | the required-fact drift (a), (b), (c) |
| S10 | the connector-kind test removed | 316/1 | WIRE2_E2E_LIT names the mismatch and is not callable |
| S11 | the news URL refusal echoes the URL | 316/1 | NEWS bad_url quotes neither the planted value nor any fixture value |

Not run: the docs-14 variant that threads the request's identifiers into the fence. R5 removes the test outright,
which is strictly weaker, and is caught by that case.

### Counts

All checks ran on `2ae47f09`, the tip with both merges, built with the Java 21 compiler release.

| Check | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | rc 0; `javap` on the deployed counterparty jar's helix-common shows `ExternalDataWires.problem(String, ExternalDataDomains$Spec)` |
| full `scripts/run_regression.py` on a fresh `HELIX_DATA_DIR` | **PASS: 263 suites, 21,753 checks passed, 0 failed**, 5,230 s; report `regression-reports/20261225T163857.md` / `.json` |
| reference: product/base `20261225T093652` | 261 suites, 21,200 passed |
| the targeted suites in that run | `e2e_india_adapters_2` 317/0 (106 s, under 900 s, so no timeout entry), `e2e_india_adapters_1` 236/0, `e2e_connector_hub` 99/0, `e2e_data_sources_config` 81/0, `e2e_individuals` 84/0, `e2e_individuals_privacy` 121/0, `e2e_individuals_screening` 102/0, `e2e_individuals_ekyc_config` 25/0, `e2e_eligibility` 34/0, `e2e_base_posture` 31/0, `e2e_aa_consent` 226/0 |
| static checks | `check_migration_parity` rc 0, `airgap_check` rc 0, `check_client_content` rc 0 (hard), `check_http_client_timeouts`, `check_pinned_supply_chain`, `check_masters_catalogue` and `gen_http_client_inventory --check` all rc 0 |

The two extra suites over the reference are this lane's and U3e's own. `e2e_india_adapters_2` grew from 214 checks to
317 this round.

## 11. Round 3 — follow-ups of the round-2 review

Round 2 was verified READY_WITH_FOLLOWUPS at `e3e75147`. There was no product/base merge this round, as asked.

| Item | Change | Commit |
|---|---|---|
| u4e-r2-1 (nothing read a canonical person-bureau request's bytes) | after §18's canonical NH ask, the last twin hit's `subject` is exactly {panNumber: NH's PAN}, and its raw bytes hold none of NH's name or date of birth (ISO, dd-MM-yyyy, yyyyMMdd) nor cpA's legalName, PAN, CIN, reference or registration number | `666879aa` |
| Hub provider text (the u4e-backend-4 follow-up) | `callReserved` takes the subject. `reasonOf` masks each subject value of four or more characters, case-insensitively, before the 300-character cut (`maskEchoes`, using the hub's `mask`). The diagnosis is kept for the 4xx and 5xx call rows, the NOT_STATED reason and the UNAVAILABLE audit summary. Suite: the reject_echo row names the 422 and its "invalid PAN" text with no PAN. A shapes_2 `down_echo` mode (503 echoing `qry.panNumber`) and its case: the call row is UNAVAILABLE with the 503 diagnosis and no PAN, and the UNAVAILABLE event for that call names the 503 and holds no PAN. §22 drops its stated exception (and the docstrings' mentions); its positive control runs the scan's own query for the reject_echo row's known text and finds that row. §7's hub follow-ups bullet is updated | `b287380f`, `666879aa` |
| `_twin` unknown mode (nit) | `_twin` serves only `TWIN_MODES` (ok, slow, None, "", no_record, empty_hits, empty_cases, ok_b, sparse, no_history_scored) and raises ValueError otherwise; the shapes_2 docstring says so | `666879aa` |
| Screening `f[]` (record only) | Decision 29 in §6 | this commit |

**Mutations.** Counterparty-service was rebuilt after each mutation and each restore. Unmutated, the suite is 322/0.

| Run | Change | Result | Check that failed |
|---|---|---|---|
| T1 (brief #7) | `fetchOfPerson` passes `full` for `subject` | 320/2 | NH's canonical request subject is exactly {panNumber}; its bytes hold no counterparty value |
| T2 (brief #8) | the person's name added to the subject `fetchOfPerson` sends, past the hub's identifier check | 320/2 | the same two checks (subject {panNumber, personName}; the name in the bytes) |
| T3 | the old `reasonOf` (no masking) | 318/4 | the reject_echo row's PAN; the down_echo call row and its UNAVAILABLE event; §22's scan (an `audit_events` summary and the call rows) |
| item 3 (stack-free) | `_twin`'s raise removed, on a copy | unknown mode `okk` returns 200 | with the raise: `ValueError: unknown twin mode 'okk' for consumer_bureau_v1` |

The first T2 plant put `personName` into the door's identifiers. The hub refused it before sending (400
`EXTERNAL_DATA_IDENTIFIER_UNKNOWN`), so that plant proved nothing about the request bytes and was replaced by the one
above. Restoring a mutation with `git checkout` also discarded the uncommitted masking change once. It was re-applied
and committed (`b287380f`) before T2 and T3 were run.

**Runs on `666879aa`**, live on my own stack (fresh `HELIX_DATA_DIR`, `run-all.sh`): `e2e_india_adapters_2` 322/0,
`e2e_connector_hub` 99/0, `e2e_india_adapters_1` 236/0, `e2e_aa_consent` 226/0. Stack-free: `py_compile` of the suite
and shapes_2, and item 3's check. `check_client_content` rc 0. No migration, frontend file or helix-common changed. The
full regression was not re-run, as asked.

## 12. Round 4 — follow-ups of the round-3 review

| Item | What changed | Commit |
|---|---|---|
| u4e-r3-1 (suite only) | The down_echo block reassigned `s, b`, so §13's "R's response does not carry R's clear PAN" read DE's 502 and could not fail. R's answer is now kept as `s_r, b_r` and the check reads `msg(b_r)`. | `032baa1e` |
| u4e-r3-2 (a) | `maskEchoes` masks the longest subject value first. A value inside a longer one (a PAN inside a GSTIN) was masked first and left the longer one's state code and tail in clear. | `32b219f6` |
| u4e-r3-2 (b) | A plain-text body (one that, stripped, starts with none of `{`, `[`, `<`) is masked BEFORE `UpstreamErrors.messageOf`, whose 240-character cut could split a PAN that then no longer matched whole. The pass after `messageOf` stays. A JSON / XML body reaches the parser unaltered. No helix-common change. | `32b219f6` |
| suite / shapes_2 | §8: cpB is asked on the litigation twin under the new mode `reject_echo_ids` (a 422 echoing the subject's GSTIN and CIN), and the twin is set back to ok in `finally`. §13: a new person under the consumer-bureau wire mode `down_echo_long` (a plain-text 503: 'bureau busy', dot padding, the PAN at index 235). Both modes are in the shapes_2 docstring. | `032baa1e` (suite), `32b219f6` (shapes_2) |

`032baa1e` holds the whole suite file, so it carries item 2's two suite cases as well as item 1. Its message says so.

**Mutations.** Each mutation was rebuilt before its run, and counterparty-service was rebuilt again after each restore.
Everything was committed before mutating.

| Mutation | Plant | Suite result | Check that failed |
|---|---|---|---|
| R4-1 | `IndividualBureauService`'s not-STATED 502 text gains `+ ("REJECTED_BY_PROVIDER".equals(outcome) ? " on " + clear : "")`; `why` is untouched | round-4 suite 323/1; **round-3 suite (`3a84248d`) 322/0** | "...R's own response does not carry R's clear PAN". The round-3 suite stayed green under the plant, which confirms the finding. |
| R4-2a | the longest-first sort removed from `maskEchoes` | 323/1 | `reject_echo_ids`: the row read `gstin 27*******32C1ZA`, the GSTIN's tail in clear |
| R4-2b | round-3 order: `messageOf(raw)`, masked only after the cut | 323/1 | `down_echo_long`: the row held the PAN's first five characters before the "…" |

**Runs on `32b219f6`**, live on my own stack: `e2e_india_adapters_2` 324/0, and `e2e_connector_hub` 99/0 on a fresh
`data` under `run-all.sh`. Stack-free: `py_compile` of the suite and shapes_2. `check_client_content` rc 0. No
migration, frontend file or helix-common changed. The full regression was not re-run, as asked.

## 13. Round 5 — follow-up of the round-4 review

**u4e-r4-1 (suite only), commit `b1fcac88`.** The problem was in the down_echo_long check. It read the latest
consumer-bureau call row and that row's UNAVAILABLE event, and of DL's own answer it asserted only `s_l == 502`. Suppose
DL's 502 came before the hub wrote a row, for example from the strict consent read or from HUB_FAILED. The latest row
was then DE's down_echo row, and DE's row met every other condition. The check now also requires DL's 502 to be
`INDIVIDUAL_BUREAU_NOT_PERFORMED` and to name the call uid of the row it reads (the uid not null).

**Plants.** Both plants are on the suite only, so there was no rebuild. Each ran on a temporary copy of the file, and the
committed file was never edited.

| Plant | `478294c2` check | Fixed check (`b1fcac88`) |
|---|---|---|
| (i) DL's ask replaced by `s_l, b_l = 502, {"message": "INDIVIDUAL_BUREAU_CONSENT_UNREADABLE: planted"}`, so `llast` is DE's row | 324/0 (blind) | 323/1: down_echo_long fails |
| (ii) `llast = dlast` after `llast` is read | 324/0 (blind) | 323/1: down_echo_long fails (DL's 502 names its own uid, not DE's) |

**Run on `b1fcac88`**, live on my own stack: `e2e_india_adapters_2` 324/0. Stack-free: `py_compile` of the suite.
`check_client_content` rc 0. No Java, migration, frontend file or helix-common changed, and the full regression was not
re-run, as asked.
