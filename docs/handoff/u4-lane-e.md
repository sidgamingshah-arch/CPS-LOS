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
- **Hub follow-ups (not this lane, u4e-backend-4).** Two hub-level copies of provider text remain:
  - `external_data_calls.message` keeps the provider's own text for every domain. The `reject_echo` call row holds
    the echoed PAN, and it is the one stated exception in the suite's whole-store PAN scan (§22).
  - The hub's 5xx `EXTERNAL_DATA_PROVIDER_UNAVAILABLE` audit summary carries the provider's text
    (`ExternalDataHub.java:1036-1045`).

  A follow-up should keep only the hub's outcome code there, as the person door now does, or mask a declared
  identifier's value before storing either.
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
> shipped: 409), an active role on the counterparty and a GIVEN `CONSENT_RECORD` for its purpose and that counterparty,
> read strictly (502); it sends the clear ID only, is attributed to its call and re-checked under
> `KeyedLock("individual-bureau")`. The hub record is withheld (`PERSON_FACTS`) and its evidence sits under the guarded
> DMS subject `ExternalDataPerson`. The only derived fact is `bureauScore` (unstale, within `validForDays`, the pinned
> consent still given). Both tables are G3 categories; no retention rule ships (`e2e_india_adapters_2`).

**docs/DEPLOYMENT-HA-DR.md** (the brief's anchors at `cd91fc72`):

- §4 invariant table, after `:157`:
  > | One bureau check per hub call, recorded only while the person's identity is the one asked on | counterparty `IndividualBureauService.record` | `KeyedLock("individual-bureau", <individual ref>)` first; the fingerprint and the pinned hub record re-read under it; unique `ux_individual_bureau_checks_call (call_uid)` on both lines |
- §4 key map, after `:238`:
  > | `individual-bureau` | the individual's reference (never the ID) | counterparty-service |

**requireGlobal lines:** none (no new global-only master).

**FEATURE-COVERAGE.md:** one row under the external data hub:
> | Person credit-bureau report (consented, derived `bureauScore` only) | counterparty `individual/IndividualBureauService`, hub `fetchOfPerson` | API; screens a follow-up | `e2e_india_adapters_2` |

**Timeout tuple:** none (the suite fits the default 900 s).
