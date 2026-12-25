# Week U4, lane e: India adapters II — litigation, news, sanctions and the person bureau (handoff)

Branch `claude/ubi-u4-e-india-adapters-2`, cut `cd91fc72` (`product/base`) with the two U3 lanes merged on it:
U3 lane d `3a6c5bdf` and U3 lane e `9c4eef7c` (merge `55ba53cd`). U3 lane e later moved to `885a71a6`, which only
re-merged `product/base`; it is merged too and brought no content change. No other lane was merged. No fix commit was
named to this lane.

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
seeds, `bureauScore`) · `71d3b713` the Tier 2–4 suite sections · the merge of U3e `885a71a6` · REVIEW_FIXES · this
handoff.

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

VERIFICATION

## 5. Independent review

REVIEW

**Co-edited hunks (anchor text).**
- `ExternalDataHub.java`: `personScreeningFence` — one `if (domain.personFacts())` test before its existing test;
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
- `scripts/e2e_india_adapters_1.py` §1: the U3e reference-provider check relaxed from the whole list to its first four
  entries (`[:4]`), since this lane's seeder adds five more.

## 6. Decisions taken

Decisions 1–16 of the brief stand as written. In addition (each the conservative reading):

17. **What a mapping may send.** The brief's "sends ⊆ the domain's identifiers" would refuse every person mapping,
    whose keys (`panNumber`, `screenName`) are declared identifier TYPES of the domain, not counterparty identifiers.
    The rule is: every key sent is an identifier or a declared identifier type of the ACTIVE domain record. Nothing
    else may be sent.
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

Changed outputs that are not byte-identical: the U3e reference-provider list grows by five records (§1 of
`e2e_india_adapters_1` relaxed accordingly); `/domains` lists one more domain; `INDIVIDUAL_IDENTITY_POLICY` gains an
optional key (absent as shipped, so the shipped record is byte-identical); the G3 inventory lists two more categories;
`PERSON_FACTS` gains `bureauScore`. Every other existing output is byte-identical (`e2e_india_adapters_2` §21).

## 7. What was cut, and what must follow

- **Tier 5 (item 14, screens): CUT.** API only. A follow-up adds the "Bureau report" fold on the person's screen
  (`frontend/src/pages/Individuals*`), the withheld note on the hub record view, and the five mappings in the Data
  connectors fold; with a browser suite.
- **Suite sections not written:** §15 (STALE: an identity correction during the call refuses the record — the guard
  is built, the case needs a delayed stub answer and a concurrent PUT), §17 (rows present: a store at the post-U3
  floor `V109.500` booted to `V109.560`, `subject_kind` NULL on every existing row), §20 (person screening through
  `SCREENING_RT_PERSON` on the individuals screening door). §18's identity correction does prove a stale check no
  longer states `bureauScore`.
- **Seeder types written** (`IndiaAdaptersSeeder`): `EXTERNAL_DATA_DOMAIN` (1), `EXTERNAL_DATA_PROVIDER` (6),
  `EXTERNAL_DATA_ROUTING` (1). No new master type.

## 8. Open questions for the owner

Q1–Q9 of the brief stand unchanged (retention; matching keys; who reads a report; existing person data in generic
views; seed or pack; the purpose register; review before use; evidence under G3; configured person domains). Added:

- **Q10.** Should a mapping be allowed to send a declared identifier TYPE of the domain (Decision 17), or must a bank's
  person domain list the key as a plain identifier too?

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
