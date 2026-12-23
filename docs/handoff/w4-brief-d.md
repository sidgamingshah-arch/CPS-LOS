# BDB fast build, week 4, lane d: brief

Read `docs/handoff/w4-brief-common.md` first; its rules bind this lane.

**Lane d: Theme P at full depth (people across the lifecycle). KYC sign-off gated on people's ID&V by a governed policy that ships OFF. People already named elsewhere (the profile's key persons and shareholders, unlinked UBO nodes, origination's deal guarantors) are absorbed into the register only by a named person. FIELD_POLICY governs the person form. Per-person screening runs through the existing screening connector. ID-expiry reminders go out as lifecycle notices. A person's exposure is read from portfolio in one currency with a basis. The eKYC connector pattern is proven as configuration. The integrator items cover BH and a running bank. No path invents a person, moves a status or a figure of record, or lets a clear national ID leave a person's own entry.**
Branch `claude/bdb-w4-d-individuals`. Migration block `300`–`309`: counterparty-service `V109.300__p_people_absorption.sql` (P1) and `V109.301__p_people_screening.sql` (P2), each with its PostgreSQL twin of the same version and description. counterparty-service's floor is `V109.240` on both lines. No other service needs a migration: masters are rows, and the portfolio read is a derived query. Handoff `docs/handoff/w4-lane-d.md`. helix-common and helix-auth both change, so build `clean`.

Scope: plan Theme P (`docs/RFP-ROADMAP-PLAN.md`, week-4 lane d row) and the items week 3 left open (`docs/handoff/w3-lane-d.md` §7). Every new counterparty endpoint sits under `/counterparty/api/individuals/**`, which helix-auth `ApiClientScopes.INTERNAL_ONLY` already closes, so only the one portfolio door needs a scope line. Build on:
- counterparty `individual/`:
  - `IndividualService`: `register`, `correct`, `link`, `endRole`, `forCounterparty`, `static idvState(...)`, `policy()` (strict, 409 NOT_ACTIVE / INVALID), the lock namespaces `IDENTITY` / `ROLE` / `IDV` and the `MATCH` / `FINGERPRINT` `BlindIndex` purposes;
  - `IndividualIdvService.online`, the attribution pattern to copy: `hub.fetch` outside any transaction, an answer counted only on `LANDED`, the call row read through `calls.findFirstByCallUid`, the masked subject compared, then a re-read under `KeyedLock`;
  - `IndividualController`, `Individual`, `IndividualRole` (`ALL` scope or `application_scope`, `isActive()`).
- helix-common `IndividualIdentityPolicySchema` (`TYPE`, `RECORD_KEY`, `problems`, `onlineChecks`, `seed()`) and config `IndividualIdentityPolicyValidator`, already called from `MasterController.gate()`. Also config `IndividualsSeeder` `@Order(29)` (`masters.seedIfAbsent`, `populatedBeforeThisBoot()`).
- `CounterpartyService.verifyKyc`, the only writer of KYC `VERIFIED`. Its checks run in order: maker SoD, open hits at or above MEDIUM, then `profileService.completenessFor(cp)`. Also `UboNode` (`nodeType` PERSON, `ubo`, `nodeKey`).
- The hub:
  - `ExternalDataHub.realtimeScreening(counterpartyId, domainRaw, providerCode, applicationRef, identifiers, actor)` and `ExternalDataHub.mask`;
  - the CURRENT rule (one CURRENT record per counterparty and domain; a repeat of it is `DUPLICATE` with the call row's `recordId` set to it);
  - `ScreeningIngestionService.ingest`, `ScreeningHit`, and `scripts/external_data_stub.py`'s `EXTRA` map (a suite registers its own domain there, so the stub file is not edited).
- `DealClient.forCounterparty` and origination's open `GET /origination/api/applications/{ref}/structure`, which returns `DealParticipant` rows (role `GUARANTOR`, `name`, `externalRef`).
- portfolio `ExposureRecord` (`counterpartyRef`, `applicationReference`, `ead`, `currency`, `status`), `ExposureRecordRepository`, `BookMoney`, `BookFxClient`.
- helix-common `ScheduledSweep` / `ScheduledSweepRunner`, `LifecycleNoticeService.record(new Notice(...))` and `FieldPolicyService.enforceRecord`. Frontend: `policy-field.tsx` (`useFormPolicy`, `PolicyField`, `policyMissing`), `field-policy.ts`, `pages/IndividualsPanel.tsx`.
- G3: `CounterpartyPersonalData`, helix-common `DataProtectionSeeds`, and `config/jurisdiction-packs/BH-CBB/data-protection.json`.

**Priority and cut lines.** Build the tiers in this order.
- Each tier ends regression-green and committed before the next starts. The handoff names the last tier reached.
- A cut item lands only as a written follow-up in the handoff: its scope, anchors and acceptance assertions. Never a stub endpoint, an empty class, a policy key the validator accepts but nothing enforces, or a suite with no checks.
- Each tier's migration lands with that tier. A cut tier adds no table.

1. **P1 (must): people at KYC.** The KYC sign-off gate (OFF as shipped) and its readiness read. Absorption (candidates, absorb, dismiss, reopen) with `V109.300`. FIELD_POLICY `INDIVIDUAL`. The integrator items (BH, and the running-bank procedure). The suite `e2e_individuals_lifecycle`, the People-tab additions and the browser check.
2. **P2 (should): people over time.** Per-person screening with `V109.301`, and the gate's `requireScreening` (it enters the schema only with this tier). The ID-expiry sweep. A person's exposure and its portfolio door. The eKYC configuration proof. The suites `e2e_individuals_screening` and `e2e_individuals_exposure_expiry`.
3. **P3 (cut first).** Channel intake persons as candidates (a `helix.intake/2` envelope). Sanctioned limits from limit-service beside the booked exposure. Both are written below as follow-ups; build one only if P1 and P2 are green.

**Shared files: lane d's anchors.**
- Other lanes have their own anchors. Never move, reflow or re-punctuate a neighbour's lines. Each hunk sits at least one unchanged line away from another lane's.
- **`helix-common/.../rbac/ProtectedAction.java`** (P2): one entry, with its javadoc, directly after
  `    INDIVIDUAL_IDV_VERIFY("individual-idv-verify", Set.of("COMPLIANCE", "CREDIT_OPS")),`
  It is `INDIVIDUAL_EXPOSURE_READ("individual-exposure-read", Set.of("CREDIT_OFFICER", "CREDIT_HEAD", "RM_HEAD", "CRO", "COMPLIANCE")),` and is HARD, like `INDIVIDUAL_MAINTAIN`. The new line ends `),`. No neighbour's comma changes, and lane e's `SHARIA_BOARD_VOTE` `;` is untouched.
- **`config-service/.../seed/MasterSeeder.java`** (P1): ONE line, `                v("BH", "Bahrain"),`, directly after
  `                v("QA", "Qatar"),`
  Nothing else in MasterSeeder changes. Every other lane-d seed goes in lane d's own `IndividualsSeeder`.
- **`scripts/run_regression.py`**: the three entries go directly after the entry that starts
  `    ("e2e_individuals_privacy", "Individuals review fixes (Theme P, through the gateway;`
  They go in the order `e2e_individuals_lifecycle`, `e2e_individuals_screening`, `e2e_individuals_exposure_expiry`. `e2e_lifecycle_rekyc` stays LAST.
- **`helix-auth/.../ApiClientScopes.java`** (P2): `            "* /portfolio/api/portfolio/exposures/connected",` directly after
  `            "* /counterparty/api/individuals/**",`
- **`counterparty-service/.../service/CounterpartyService.java`** (P1): one call, `peopleGate.requireReady(cp, actor);`, between the completeness block's closing `        }` and
  `        cp.setKycStatus(KycStatus.VERIFIED.name());`
  It is an optional `ObjectProvider<IndividualKycGate>` field in the same hunk. The call is written `Map<String, Object> peopleGateDetail = peopleGate.requireReady(cp, actor);` (null unless the gate is IN_FORCE and passed). The audit detail `                Map.of("cddTier", cp.getCddTier()));` is edited IN PLACE to add the key `peopleGate` only when that detail is non-null. That is the one other line of `verifyKyc` that moves; it is lane d's alone this week.
- **`counterparty-service/.../extdata/ExternalDataHub.java`** (P2): the statement starting
  `            screened = screening.ingest(cp.getId(), new Ingestion.Envelope<>(com.helix.common.ingest.SourceSystem.SANCTIONS_SCREENING,`
  becomes the new four-argument overload. Its last argument is `saved.getId()`. Nothing else in the hub changes.
- **`counterparty-service/.../service/CounterpartyPersonalData.java`**: lane d's own line
  `        return List.of(ids, ubo, individuals, idv, roles);`
  gains `absorptions` (P1) and then `screenings` (P2).
- **`helix-common/.../privacy/DataProtectionSeeds.java`**: lane d's own week-3 lines. The new category constants go after `INDIVIDUAL_ROLES`. They are added to the `CREDIT_APPRAISAL` / `KYC_AML` lists, and their rules go after the `INDIVIDUAL_ROLES` rule.
- **`config/jurisdiction-packs/BH-CBB/data-protection.json`**: one rule per new category, beside the week-3 individual rules.
- **`scripts/e2e_field_policy_forms.py`** (P1): `    "INDIVIDUAL": "/counterparty",` directly after
  `    "DRAWDOWN_REQUEST": "/decision",`
- **Frontend.** No new screen, so `screens.ts`, `screen-loaders.ts`, `workbenches.ts`, `case-stages.ts`, `ui.tsx` and the pinned nav counts do not move.
  - `api.ts`: new methods inside the existing `individuals` namespace. They go directly after its last entry (the `idvDecide` line ending `{ reason }, actor),`) and before its `};`. A new `portfolio`-side call is not needed: the exposure is read through counterparty.
  - `field-policy.ts`: `"INDIVIDUAL"` is appended to the one-line `POLICY_FORMS` array (`... "DRAWDOWN_REQUEST"];` becomes `... "DRAWDOWN_REQUEST", "INDIVIDUAL"];`). If another lane appends to the same line, the integrator keeps both entries.
  - `pages/Counterparties.tsx`, two lines:
    - `  const peopleReadiness = useKycPeopleReadiness(id);` directly after `  const completeness = profileAsync.data?.completeness;`;
    - `          : peopleReadiness.blockedReason ? peopleReadiness.blockedReason` directly after the `signOffBlocked ?` line of `signReason`;
    - plus one import directly after `import IndividualsPanel from "./IndividualsPanel";`.
  - Lane d's own files: `pages/IndividualsPanel.tsx`, and new `pages/KycPeopleReadiness.tsx`, `pages/IndividualCandidates.tsx`, `pages/IndividualScreening.tsx`, `pages/IndividualExposureCard.tsx`. Status tones stay local, as in week 3.
- **Docs.** `docs/INDIVIDUALS.md` (lane d's) gains §7–§11. In `docs/INTEGRATIONS.md`, a new `#### 2d-P. Person screening and eKYC (Theme P)` goes directly before `### 2e. A sales channel's application → origination / counterparty / decision (Theme I + H.7, W3 lane a)`.
- **`docs/DEPLOYMENT-HA-DR.md`** (coordinator: §4 is the audit of every invariant, so the new locks and the new sweep are listed there; anchors chosen away from lanes a, b, c, e and f):
  - §4, directly after `| an ID&V check is recorded / decided against the identity it was taken on | Theme P \`IndividualIdvService\` …`: one row per new check-then-act invariant (the `individual-absorption` and `individual-screening` locks);
  - §4 "The human gates" table, a row for the absorb / dismiss / reopen decisions, directly after `| F4 value-chain lead decision, conversion, opportunity action | \`OpportunityService\` | …`;
  - §7, the `individual-id-expiry-sweep` row directly after `| report schedule sweep (Theme M) | portfolio | …` (lane b's row follows the origination outbox row, lane f's the seeders row).
- **Generated files.** One new HTTP client (`counterparty.portfolio`) and a new method on `counterparty.origination`. Run `check_http_client_timeouts.py`. Regenerate `docs/HTTP-CLIENT-INVENTORY.md` and commit it on this branch (CI runs `--check`); the integrator re-runs the generator after the merge, never hand-merging it. Not touched: no prompt, no dependency and no outbound host, so `sbom/`, `airgap_check.py` and `PromptNormaliser.PREFIXES` stay as they are.
- **Do NOT edit:** `MasterController.java`, `ConfigService.java`, `DecisionService.java`, `Canonical.ApplicationIntake`, `ui.tsx`, `App.tsx` or `_ai_safety_harness.py`.

**Coordinator's cross-lane resolution (binding; see also "Coordination" in the common brief).** Every anchor above was
checked verbatim at the cut and is distinct from every other lane's.
- **`MasterSeeder.java` is lane d's alone this week** (the one `BH` line). Every other lane seeds through its own
  `@Order`'d seeder: lane c 25, lane a 30, lane b 31; `IndividualsSeeder` keeps 29.
- **Neighbours.** `ProtectedAction`: lanes a, b, c insert mid-enum at their own constants and lane e appends at
  `SHARIA_BOARD_VOTE`. `ApiClientScopes`: lane a adds one line after `"POST /limits/api/limits/*/extend",`, 40 lines
  below yours. `run_regression.py`: lane e inserts after `e2e_islamic_finance`; `e2e_bahrain_pack` and
  `e2e_individuals` stay unchanged between its block and yours. `api.ts`: lane e edits the `sharia` namespace and
  `codeValues.get`, lanes a and c add namespaces near the amendments / preferences namespaces; none is in
  `individuals`. `INTEGRATIONS.md`: your `#### 2d-P` before `### 2e.` stands; lane e's `### 2g` moved to directly
  before `### Outbound read: Power BI` and lane b's `### 2f.` is before `### Wired adapter`. `field-policy.ts` /
  `e2e_field_policy_forms.py`: no other lane edits them.
- **Overlaps.** Lane d owns every counterparty KYC / form change (`Counterparties.tsx`, `FIELD_POLICY` `INDIVIDUAL`,
  `CounterpartyService.verifyKyc`); lane c edits no screen code. Lane c owns every `_AR` template and every
  `LifecycleNoticeService` change: your ID-expiry notices record through `record(...)` with no applicant leg and no
  `_AR` template. Lane e owns `e2e_postgres_profile.py`; prove the new locks on PostgreSQL in your own suite or state
  that it did not run.
- **Styles.** Lane c makes every `frontend/src/**/*.css` strict for right to left: add no rule to an existing sheet,
  and write any new style in logical properties only.
- **No `"<PFX>-" +` reference generator** (lane a owns `PromptNormaliser.PREFIXES`); use numeric ids.

**Invariants (every tier).**
- A person record is created only through `POST /counterparty/api/individuals`, by a named person, from their own entry. No absorb, screening, sweep or channel path creates or edits an `individuals` row.
- The clear national ID never appears in any response, refusal, audit detail, notice, log, call row or new column. Nor does a date of birth or ID expiry in clear outside the encrypted columns. Every suite greps for them.
- Nothing here writes a KYC status, the counterparty master, the profile's `keyPersons` / `shareholding`, the UBO graph, a deal participant, an exposure, a rating or a price. The suites assert each one byte-identical.
- Every new read and act needs X-Actor (400) and a PERSON (403 `forbiddenAutonomy`). The exception is the SERVICE-only portfolio door.
- A check-then-act takes its `KeyedLock` as the FIRST statement of its transaction. New namespaces (`individual-absorption`, `individual-screening`) are `KeyedLock.register` constants. A lock key holds references and keyed fingerprints, never a name, ID or date.

**P1a. KYC sign-off gated on people (governed, shipped OFF).**
- **Where the policy lives.** It is an optional `kycSignOffGate` list in `INDIVIDUAL_IDENTITY_POLICY` (maker-checker), validated by `IndividualIdentityPolicySchema.problems` at submit, at approval and on every read.
  - This follows the precedent of `BORROWER_PROFILE_POLICY`, a maker-checker master that already gates CDD sign-off. It needs no `ConfigService` / `MasterController` edit.
  - `seed()` stays byte-identical: the shipped record has no gate, so nothing changes until a bank authors one.
- **An entry:** `{jurisdictions[], appliesTo: NEW_COUNTERPARTIES | ALL, effectiveFrom (ISO date), roles[] ⊆ {UBO, GUARANTOR, KEY_PERSON}, requireUboCoverage}`, plus `requireScreening` from P2.
  - All keys except `requireScreening` are required (400 naming the key).
  - A jurisdiction may appear in one entry only.
  - `NEW_COUNTERPARTIES` covers counterparties created on or after `effectiveFrom`.
- **The rule:** `IndividualKycGate.evaluate(cp)`, one class used by both the sign-off and the readiness read.
  - Every person with an ACTIVE role in `roles` on the counterparty must read `VERIFIED` through the existing `idvState`. PENDING, REJECTED, NO_MATCH, EXPIRED, STALE and NONE all block. A registry MATCH still needs a person (week-3 Q1 unchanged).
  - With `requireUboCoverage`, every `UboNode` with `nodeType` PERSON and `ubo` true must be linked by an active UBO role naming its `nodeKey`.
  - A counterparty with no such role and no such node passes, stated `NO_PEOPLE`.
- **Read posture.**
  - When the counterparty has neither an active person role nor a PERSON UBO node, the policy is NOT read at all, so sign-off is byte-identical to today, outage included.
  - Otherwise the policy is read strictly:
    - unreachable is 502 `KYC_PEOPLE_GATE_UNAVAILABLE` (fail closed);
    - INVALID is the existing read's 409;
    - no ACTIVE record is `NOT_CONFIGURED` and passes.
  - So "OFF is byte-identical" holds only while config is reachable. As shipped (no gate block), a config outage now refuses (502) the sign-off of a counterparty WITH people, which passes today: the policy must be read to learn that the gate is OFF. That is decision 2 (fail closed); the handoff states it under owner question 1, and the outage case runs with the gate OFF too.
- **Refusal.** 409 `KYC_PEOPLE_NOT_VERIFIED: ` followed by one people-readable sentence through `HumanText` (references, roles and states, e.g. "IND-… (UBO) is PENDING REVIEW; UBO node P2 has no linked person"). It never carries a name or ID. It is not audited (it rolls back, like the open-hit refusal).
- **On a pass with the gate in force,** the existing `KYC_VERIFIED` audit detail gains `peopleGate {jurisdiction, appliesTo, persons, uboNodes}`. With the gate OFF or NOT_APPLICABLE, the detail is byte-identical.
- **Readiness read** `GET /counterparty/api/individuals/kyc-readiness?counterpartyId=`. It needs a person holding `individual-maintain` or `individual-idv-verify`. It returns `{gate: OFF | NOT_CONFIGURED | NOT_APPLICABLE | IN_FORCE, persons[{individualRef, roles, idv, passes, reason}], uboNodes[{nodeKey, linked, individualRef}], blocked, reasons}` from the gate's own rule.
- **The UI** (`KycPeopleReadiness.tsx`) shows it beside "Sign off CDD / Verify KYC", and the GateButton shows its reason before the click. A reader without the roles sees nothing; the server's 409 stays the gate of record.
- **Acceptance:**
  - OFF: a counterparty with an unverified UBO signs off 200 as before, with no `peopleGate` key.
  - ON for BH-CBB by maker-checker:
    - the same case is 409 naming the reference and state;
    - verify the person → 200;
    - a PERSON UBO node left unlinked → 409;
    - a counterparty created before `effectiveFrom` under `NEW_COUNTERPARTIES` → 200;
    - an IN-RBI counterparty → 200.
  - Readiness agrees with the sign-off verdict in every case.
  - A policy outage is 502 for a counterparty with people and 200 for one without. This runs on a private counterparty-service whose `CONFIG_SERVICE_URL` is a small in-suite fault proxy in front of the shared config-service (OS-assigned ports, every other `*_SERVICE_URL` pinned to the shared stack). A boot failure is a FAIL, never a NOTE.
  - The policy is restored at the end.

**P1b. Absorbing people already named elsewhere.**
- **Candidates** `GET /counterparty/api/individuals/candidates?counterpartyId=` (`individual-maintain`). The sources:
  - `PROFILE_KEY_PERSON`: every `keyPersons` entry → suggested role KEY_PERSON, with its designation.
  - `PROFILE_SHAREHOLDER`: `shareholding` entries with `holderCategory` PROMOTER only → UBO or KEY_PERSON, flagged "may be an entity".
  - `UBO_NODE`: PERSON nodes with no active UBO role naming their `nodeKey` → UBO.
  - `DEAL_GUARANTOR`: `DealParticipant` rows with role GUARANTOR on the counterparty's deals (`DealClient.forCounterparty`, then a new `DealClient.structure(ref)`) whose `externalRef` does not resolve to a counterparty → GUARANTOR with that `applicationRef`.
- **The source key** is a keyed fingerprint, `BlindIndex.forPurpose("individual.absorption-source")`, over the kind's natural key: name + designation; name + category; `nodeKey`; or `<applicationRef>#<participantId>`. A source entry that is later edited is a new candidate.
- **State** is the latest absorption row: OPEN, LINKED (with the reference and role) or DISMISSED (with who and when).
- **The listing is fail-soft per source.** Origination unreadable makes `DEAL_GUARANTOR` `NOT_STATED` with the upstream's reason, never an empty list.
- **No matching by name.** Names are encrypted and there is no name index, so the screen never suggests "this is IND-…". A person types the identity:
  - `register` answers a held identity with the week-3 409 naming the existing reference;
  - the screen then offers to absorb into that reference.
  - The candidate's name may prefill the form's name field, shown and editable. No ID is ever prefilled; a DIN is not an ID type.
- **Absorb** `POST /counterparty/api/individuals/candidates/absorb {counterpartyId, sourceKind, sourceKey, individualRef, role, designation?, uboNodeKey?, applicationRef?}` (`individual-maintain`).
  - `individualRef` is required: the person exists first, through the ordinary register door (FIELD_POLICY applies).
  - One transaction:
    - `KeyedLock.lockAll` over `individual-absorption <cpId>|<kind>|<key>` and the role key;
    - re-read the sources (a deal guarantor strictly: 502 `INDIVIDUAL_CANDIDATES_UNAVAILABLE`);
    - refuse a key not among them (409 `INDIVIDUAL_CANDIDATE_UNKNOWN`), an already LINKED / DISMISSED one (409 `INDIVIDUAL_CANDIDATE_DECIDED`, naming the outcome) and a role the kind does not allow (400);
    - then the week-3 link rules (UBO node key, PERSON_TYPE, the deal in the counterparty's book);
    - then a LINKED row.
  - The source lists are never edited.
- **Dismiss** and **reopen** take `{counterpartyId, sourceKind, sourceKey, reason}` (reason 400 when blank). The reason is encrypted on its row; the trail says `reasonGiven: true`, as week 3 did.
- **Audit:** `INDIVIDUAL_CANDIDATE_LINKED` / `_DISMISSED` / `_REOPENED` (HUMAN, subject `Individual/<ref>` or `Counterparty/<ref>`), with no name.
- **G3:** `individual_absorptions` is category `INDIVIDUAL_ABSORPTIONS`. The reason is anonymised, matched by INDIVIDUAL_REF only, with the KYC retention basis like `INDIVIDUAL_ROLES`.
- **Acceptance:**
  - Each source kind lists, absorbs and moves to LINKED.
  - 20 parallel absorbs of one candidate → 1 + 19 × 409.
  - Dismiss without a reason → 400; reopen → OPEN.
  - An unknown key → 409.
  - The `individuals` row count does not change during any absorb.
  - `keyPersons`, `shareholding`, the UBO graph and the deal structure are byte-identical.
  - The private-boot fault proxy on `ORIGINATION_SERVICE_URL` gives a guarantor `NOT_STATED` in the list and an absorb 502.

**P1c. FIELD_POLICY for the person form.**
- **The seed.** `FIELD_POLICY/INDIVIDUAL` is seeded absent-only in `IndividualsSeeder`, with no rule. Its fields are `PersonRequest`'s components: `fullName`, `idType`, `issuingCountry`, `nationalId`, `nationality`, `dateOfBirth`, `idExpiry`.
- **The register endpoint** calls `enforceRecord("INDIVIDUAL", req)` outside its transaction, as `CounterpartyController.enforceForm` does. A correction is not governed by it (it carries only the changed fields).
- **The screen.** `RegisterForm` renders `issuingCountry`, `nationality`, `dateOfBirth` and `idExpiry` through `PolicyField`, with `policyMissing` before submit. `fullName`, `idType` and `nationalId` stay plain `Field`s: the schema always requires them, and a policy `hidden` never hides them.
- **Acceptance:**
  - Served by `/counterparty/api/field-policy/INDIVIDUAL` (the one FORMS line), carrying no rule.
  - A maker-checker version making `nationality` required and relabelling `dateOfBirth`:
    - register without nationality → 400 naming the label, with no value echoed;
    - the browser check shows the label.
  - The policy is restored.

**P1d. Integrator items.**
- **BH** goes in MasterSeeder's fresh-install `COUNTRY` list (the anchor above). A fresh install's MU sorts one place later; an installed list is untouched.
- **The running-bank procedure** goes in `docs/INDIVIDUALS.md` §11, numbered steps, each one a maker-checker version (maker ≠ checker). No seeder ever writes an ACTIVE version of a record that already exists. The steps:
  1. `CODE_VALUE/COUNTRY`: add `{BH, Bahrain}`.
  2. `PII_MASKING_POLICY`: add CPR, DATE_OF_BIRTH and NATIONALITY exactly as `PiiMaskingPolicy.defaults()` states them.
  3. `PROCESSING_PURPOSE/KYC_AML` and `/CREDIT_APPRAISAL`: add the week-3 and week-4 individual categories.
  4. Check that the new-key records arrived on restart: the `RETENTION_RULE`s, `FIELD_POLICY/INDIVIDUAL`, `SCREENING_RT_PERSON` + its stub and routing, and the two notice routes and templates.
- **The suite runs the procedure.** It first approves versions that remove those items (a pre-week-3 install), then runs each step as maker and a different checker. It ends with every payload equal to the fresh-install payload it read at the start, and restores in a `finally`.

**P2a. Per-person screening.**
- **The domain.** `SCREENING_RT_PERSON` is seeded in `IndividualsSeeder`, absent-only. It has `landingConnector` SCREENING and source `SANCTIONS_SCREENING`, and `identifiers ["personName"]`. Its `identifierTypes` are `personName` and `nationality`, both `source: REQUEST` and both anchored patterns. It has no jurisdictions. The stub provider `STUB_SCREENING_RT_PERSON` is UNAPPROVED with a blank baseUrl, plus a routing record.
- **The policy block** `screening {domain, nameKey, nationalityKey?, validForDays}` sits in `INDIVIDUAL_IDENTITY_POLICY`. Absent means 409 `INDIVIDUAL_SCREENING_NOT_CONFIGURED`. The config validator checks the domain is SCREENING and declares both keys as REQUEST.
- **The date of birth is not sent.** `ExternalDataHub.mask` keeps a value's last three characters, so the call row would hold the day of birth.
- **The act** `POST /counterparty/api/individuals/{ref}/screening {counterpartyId, providerCode?}`:
  - It needs `individual-maintain`, plus the hub's own `external-data-fetch`.
  - The person needs an active role on that counterparty (409 `INDIVIDUAL_SCREENING_NO_ROLE`).
  - It calls `hub.realtimeScreening` outside any transaction, with the decrypted name and nationality.
  - It then re-reads under `KeyedLock("individual-screening", ref)`. An identity changed during the call is 409 `INDIVIDUAL_SCREENING_STALE`.
- **Attribution** (week-3 pattern):
  - `LANDED` counts when the call row is this actor's, this counterparty's and this domain's, its `recordId` is set, and its `subjectMasked` equals the hub's mask of what was sent.
    - That mask is a COMPOSITE, unlike week 3's single-ID check (`ExternalDataHub.mask(clear)`). The package-private `requestSubject` joins every REQUEST identifier sent, in the domain's declared order, with `", "`, each through `mask`, and cuts the result to 120. For example, `mask(name) + ", " + mask(nationality)`, where "BH" masks whole to `**`.
    - Compute it the same way from the exact strings sent, through the public `mask`. A single-identifier comparison makes every LANDED call read UNATTRIBUTABLE.
  - `DUPLICATE` counts as `REPEATED_CURRENT` only when its `recordId` is this person's latest pinned record on this counterparty and the call row is this actor's.
  - Anything else is 409 `INDIVIDUAL_SCREENING_UNATTRIBUTABLE`.
  - A hub refusal or outage passes through and is audited `INDIVIDUAL_SCREENING_NOT_PERFORMED`, with nothing written and never a clear result.
- **Hits** land on the counterparty through the existing connector, now tagged by the new nullable `screening_hits.external_record_id` (`@JsonInclude(NON_NULL)`, so every existing hit's JSON is byte-identical). The existing open-hit KYC block therefore applies unchanged. Risk to check: the hub's one call site also tags NEW counterparty-level `SCREENING_RT` hits, which then carry the key. Run `e2e_connector_hub`, `e2e_data_sources_config` and `e2e_bahrain_pack`, or pass the id only for the person domain.
- **One CURRENT record per (counterparty, domain)** (risk to check). A landing supersedes the domain's previous CURRENT record, so screening person B supersedes person A's. A's repeat is then a NEW landing (on an adverse answer, with new OPEN hits that block KYC again), never `REPEATED_CURRENT`, and the hub's panel shows only the last person. The derived state reads each person's OWN pinned record, never "the current record", and the suite runs a person's repeat before screening anyone else on that counterparty.
- **The state** is derived per (person, counterparty) from the latest row and its record's hits:
  - NONE;
  - CLEAR (no match);
  - MATCH_OPEN (any hit OPEN or ESCALATED);
  - DISPOSED (all hits disposed);
  - STALE (the identity fingerprint moved);
  - EXPIRED (older than `validForDays`).
  - A screening counts only for the counterparty it was requested for.
- **`requireScreening`** in the gate entry passes on CLEAR or DISPOSED. The schema accepts the key only together with a `screening` block.
- **G3:** `individual_screenings` is category `INDIVIDUAL_SCREENINGS`. `screening_hits` stays outside the catalog (open question).
- **Acceptance** (the suite registers `screening_rt_person` in the stub's `EXTRA`, then approves the provider and puts its host on the DATA channel by maker-checker):
  - unconfigured → 409;
  - unapproved → 409 with zero stub hits;
  - `ok` → CLEAR;
  - `adverse` → MATCH_OPEN with hits tagged by the record id, and KYC verify 409 by the existing rule; dispose → DISPOSED;
  - a repeat → REPEATED_CURRENT;
  - two people whose names share a three-character tail under one fixed provider reference → the second is 409, never mis-attributed. Their masks are equal only with the same name length (or both ≥ 23 characters, where the stars cap at 20) and the same nationality, and only an identical stub answer is a replay (the key hashes the parsed result). Assert that the stub answered both and that the hub returned DUPLICATE, so the case cannot pass vacuously;
  - `down` → 502 and no row;
  - a name correction → STALE;
  - no DOB on the stub's `/__hits`.
  - Everything is restored at the end.

**P2b. ID-expiry reminders.**
- **The sweep.** `IndividualIdExpirySweep implements ScheduledSweep`, name `individual-id-expiry-sweep`, `@Scheduled` on the cron `helix.counterparty.individuals.id-expiry-sweep.cron` (daily). It runs through `ScheduledSweepRunner` as `system.counterparty-service`, with `@EnableScheduling` on the sweep class. Run-now is the platform's person-only `POST /counterparty/api/sweeps/individual-id-expiry-sweep/run-now`.
- **OFF unless configured.** The policy block `idExpiryReminders {daysBefore}` (1–365) is absent as shipped, so every run records nothing and says `NOT_CONFIGURED`. A policy outage throws from the body and records nothing. `ScheduledSweepRunner.run` catches it, so run-now answers **200 with `outcome: FAILED`** and an `error`, and stamps `SCHEDULED_SWEEP_FAILED`, never a 502. Assert that, and do not change helix-common's runner.
- **One notice per state.** For each active role on a counterparty that is not CLOSED / DROPPED / DISCARDED, it records one notice per state:
  - `INDIVIDUAL_ID_EXPIRING` (within `daysBefore`) or `INDIVIDUAL_ID_EXPIRED`;
  - dedupe `id-expiry:<individualRef>:<counterpartyRef>:<fp16>:<state>`, where `fp16` is a keyed `BlindIndex` of the expiry (purpose `individual.id-expiry-notice`), never the date. A renewed ID starts a new cycle;
  - recipients are the counterparty's RM of record (named) plus the route's roles;
  - vars are only the reference, role, ID type, masked ID, state, `daysBefore` and the counterparty's reference and name. Never the person's name, date of birth or expiry date.
- **Routes and templates.** The `NOTIFICATION_ROUTE` (roles `["COMPLIANCE"]`, no applicant leg) and the `EMAIL_TEMPLATE`s are seeded absent-only in `IndividualsSeeder`.
- **It never moves a status:** no individual, role, check or KYC row is written. EXPIRED ID&V stays derived at read time.
- **Acceptance:**
  - OFF → zero notices.
  - ON → one EXPIRING and one EXPIRED notice; run twice → still one each.
  - Correct the expiry → a new notice.
  - A role on a CLOSED counterparty → none.
  - The vars hold no name, DOB or date.
  - Every individual / role / check row and the KYC status are byte-identical.

**P2c. A person's exposure (in one currency, with a basis).**
- **The read** `GET /counterparty/api/individuals/{ref}/exposure?reportingCurrency=` needs a person holding the new `individual-exposure-read`. It is audited `INDIVIDUAL_EXPOSURE_READ` (HUMAN, no figures).
- **The groups** come from the person's ACTIVE roles:
  - `GUARANTOR`: an application-scoped role gives that application; an `ALL` role gives the counterparty's book;
  - `CONNECTED`: UBO and KEY_PERSON roles give their counterparties' books.
- **The portfolio door.** Counterparty sends only references to the new portfolio door `POST /portfolio/api/portfolio/exposures/connected {groups[{key, counterpartyRefs, applicationRefs}], reportingCurrency?}`. The door:
  - is SERVICE-only (callers `helix.portfolio.connected-exposure.callers`, default `system.counterparty-service`), and on `INTERNAL_ONLY`;
  - is read-only and not `@Transactional`;
  - reads ACTIVE `ExposureRecord`s by new `findByCounterpartyRefIn` / `findByApplicationReferenceIn`;
  - counts each application once per group;
  - keeps totals per currency, then states one figure through `BookMoney` (`SINGLE_CURRENCY`, `FX_CONVERTED` with its snapshot, or `FX_UNAVAILABLE`, which is null with a warning).
- **Groups are never added together** (one deal can sit in both), and a null total reads Not stated.
- **The measure is labelled:** "EAD of active exposures of record — what the person is connected to, not the guarantee's own amount".
- **Failure.** Portfolio unreadable is 502 `INDIVIDUAL_EXPOSURE_UNAVAILABLE`, never zero. The client is `HelixRestClients` `counterparty.portfolio`, with base URL `@Value("${PORTFOLIO_SERVICE_URL:http://localhost:8086}")`. counterparty's `application.yml` (integrator-only) is not edited, and compose already gives counterparty-service `PORTFOLIO_SERVICE_URL`.
- **Acceptance:**
  - Book exposures on two counterparties in two currencies.
  - A person who is GUARANTOR of one application and UBO of the other counterparty → two groups, each total with its basis.
  - An RM → 403; a SERVICE caller of the counterparty read → 403; a person calling the portfolio door → 403.
  - The fault proxy on `PORTFOLIO_SERVICE_URL` → 502.
  - Exposures and limits are byte-identical.

**P2d. The eKYC connector pattern, proven as configuration.**
- **The pattern**, documented in `INTEGRATIONS.md` 2d-P and `INDIVIDUALS.md` §10:
  - an `EXTERNAL_DATA_DOMAIN` (FACTS, a REQUEST identifier, a match fact);
  - an `EXTERNAL_DATA_PROVIDER` (approved, licence, exact host);
  - an `EXTERNAL_DATA_ROUTING` record (fallback order);
  - the host on the DATA egress channel;
  - an `onlineChecks` mapping in `INDIVIDUAL_IDENTITY_POLICY`.
- **The proof.** The suite adds a suite-only domain for PASSPORT, with two providers in a routing order, all by maker-checker:
  - a PASSPORT holder's online check is PENDING_REVIEW and names the provider that answered after the first was `down`;
  - a 4xx from the first stops the chain;
  - everything is restored.
- Code changes only where the proof finds a CPR-only assumption. Each such change is named in the handoff.

**P3 (cut first): written follow-ups unless reached.**
- **Channel persons.** A new `helix.intake/2` envelope (`/1` stays closed and unchanged) may carry `persons[{role, fullName}]`, never an ID or a date of birth.
  - Each becomes a `CHANNEL_INTAKE` absorption candidate on the counterparty, absorbed only by a bank person through P1b.
  - No `individuals` row is created by a channel.
  - The channel sees no person state.
- **Sanctioned limits.** The exposure card adds limit-service's `GET /api/limits/view?cif=` sanctioned amounts per counterparty, as a third, separately stated figure.

**Refusal codes (new).**

| Code | Status | When |
|---|---|---|
| `KYC_PEOPLE_NOT_VERIFIED` | 409 | the gate is in force and a person is not VERIFIED, a UBO node is unlinked, or (P2) screening has not passed |
| `KYC_PEOPLE_GATE_UNAVAILABLE` | 502 | the policy is unreadable and the counterparty has people |
| `INDIVIDUAL_CANDIDATE_UNKNOWN` / `_DECIDED` | 409 | the key is not among the current candidates / it is already linked or dismissed |
| `INDIVIDUAL_CANDIDATES_UNAVAILABLE` | 502 | origination is unreadable on a guarantor absorb |
| `INDIVIDUAL_SCREENING_NOT_CONFIGURED` / `_NO_ROLE` / `_UNATTRIBUTABLE` / `_STALE` | 409 | as above |
| `INDIVIDUAL_EXPOSURE_UNAVAILABLE` | 502 | portfolio is unreadable |

**Data model and migrations (both lines; take a version strictly above the highest, `ls` both directories first).**
- **`V109.300__p_people_absorption.sql`** creates `individual_absorptions`:
  - `id` (identity), `counterparty_id` and `source_kind` NOT NULL, `source_key` (64, hex) NOT NULL, `outcome` (12) NOT NULL;
  - `individual_id`, `role_id`, `application_ref` (60), all nullable;
  - `reason` (encrypted, nullable), `decided_by` NOT NULL, `decided_at` NOT NULL;
  - index `(counterparty_id, source_kind, source_key)`. Append-only.
- **`V109.301__p_people_screening.sql`** creates `individual_screenings`:
  - `individual_id`, `counterparty_id`, `domain`, `provider_code`, `external_record_id`, `call_uid`;
  - `outcome` LANDED | REPEATED_CURRENT, `result` CLEAR | POTENTIAL_MATCH, `match_count` (`DEFAULT 0 NOT NULL`);
  - `identity_fingerprint`, `requested_by`, `screened_at`;
  - index `(individual_id, counterparty_id)`.
- The same migration adds `ALTER TABLE screening_hits ADD COLUMN external_record_id` (nullable, no default needed) plus an index on it.
- **PostgreSQL twins:** `text`, `bigint`, `timestamptz`, index columns `NULLS FIRST`. Run `check_migration_parity.py`.
- **Over populated rows.** `V109.301` touches an existing table, so prove it over a populated V109.240 counterparty database (a copy of a regression data dir): every existing hit is byte-identical and its new column is NULL. Record this in the handoff; a fresh stack cannot see the failure.

**Suites, registration and the browser check.**
- **`e2e_individuals_lifecycle`** (P1) covers P1a–P1d. Its private boot for the outage cases uses OS-assigned ports and pins all twelve `*_SERVICE_URL`s.
- **`e2e_individuals_screening`** (P2a, P2d).
- **`e2e_individuals_exposure_expiry`** (P2b, P2c).
- **All suites:** a run aborted by an exception is a FAIL. Each one ends with the masters it changed restored, and greps every response, notice, call row and audit detail it read for the clear ID and DOB.
- **Registration:** at the anchor, in that order, each with a plain description of what it proves. Only the tiers that landed are registered.
- **The browser check** `frontend/e2e/individuals_lifecycle_ui.mjs` (live stack):
  - the candidates list → absorb and dismiss;
  - the PolicyField label;
  - the sign-off GateButton's people reason;
  - the screening chip and the exposure card's basis;
  - no raw JSON, no clear ID in the DOM.
  - Extend lane d's `stackfree_individuals.mjs` with the same panels.
- **The frontend checks** of the common brief pass, with lint `--strict` on every changed file.

**Decisions taken (the most conservative option each time; each one is also an open question below).**
1. The gate lives in `INDIVIDUAL_IDENTITY_POLICY` and ships absent (OFF), with `seed()` byte-identical. A bank enables it per jurisdiction, with `appliesTo` and `effectiveFrom` stated.
2. Gate outage: the policy is not read at all for a counterparty without people (byte-identical), and is fail closed (502) for one with people.
3. The gate counts only `VERIFIED`. A registry MATCH still needs a person's decision.
4. Absorption never creates a person and never edits a source. Creating is the ordinary register door, and there is no name matching.
5. Shareholders are offered only when PROMOTER. A deal guarantor is offered only when its `externalRef` is not a counterparty.
6. FIELD_POLICY `INDIVIDUAL` governs registration only. The three schema-required identity fields are never hidden.
7. Person screening sends name and nationality only, never the date of birth. It counts only for the counterparty it was asked for.
8. A hub `DUPLICATE` counts only as a repeat of THIS person's own current record. Anything else is unattributable.
9. `SCREENING_RT_PERSON` ships with an unapproved stub. A real provider is not approved before week-3 Q7 is answered.
10. ID-expiry reminders are OFF as shipped, use one threshold, have no applicant leg, carry no name or date, and never move a status.
11. Exposure has its own HARD action, with RM excluded. The groups are never summed. The measure is EAD of ACTIVE exposures, and portfolio receives references only.
12. Channel persons are cut first. If built, they are candidates only, with no ID.
13. BH goes after QA in the fresh-install list. A running bank follows the maker-checker procedure; no seeder overwrites an installed record.
14. The new tables are declared in G3 and matched by INDIVIDUAL_REF only. `screening_hits` is not declared this week.

**Week-3 open questions (`w3-lane-d.md` §8): how each is treated.**
1. MATCH auto-verify: unchanged. A person decides, and the gate counts only VERIFIED.
2. `minPersons` default 1: unchanged.
3. A keyed identifier hash on the hub: not added. Person screening reuses the record-pin + masked-subject attribution, and a same-tail collision is refused 409, never mis-attributed.
4. Items outside the catalog: the two new tables are declared. `eligibility_assessments` person facts, DMS ID images, the hub's records and call log (now including masked person names) and `screening_hits` stay outside. Legal holds stay counterparty-only.
5. AADHAAR: still not seeded.
6. The correction reason on the trail: unchanged. The new dismiss / reopen reasons follow the encrypted-row pattern.
7. The hub's eKYC evidence read guard: unchanged, and more pressing, because person-screening evidence echoes the name. The new domain ships unapproved and the docs say so.
8. COUNTERPARTY_REF matchers: still removed. The new categories match INDIVIDUAL_REF only.

**New owner questions.**
1. Gate outage: is fail closed for counterparties with people right, or should sign-off stay fail-open like `BORROWER_PROFILE_POLICY`?
2. Should `appliesTo: NEW_COUNTERPARTIES` also apply when an existing counterparty is re-verified after re-KYC?
3. Should a GUARANTOR scoped to one application count toward the counterparty's KYC sign-off?
4. Is a repeat of a person's own current screening result (`REPEATED_CURRENT`) a fresh screening date?
5. Should one counterparty's screening of a person count for another counterparty the person is linked to?
6. Should the date of birth be sent to screening and eKYC providers? It needs a hub mask rule per identifier type first.
7. Should the ID-expiry notice name the person? Is one 30-day threshold enough?
8. Who may read a person's exposure? Should RMs read it for their own book? Should a guarantee's own amount be captured?
9. Should non-PROMOTER shareholders be offered as candidates?
10. Should origination's `deal_participants` (guarantor names in plain text) be declared in `OriginationPersonalData`?
11. Should `screening_hits` (encrypted matched names, now tied to people) join the data-protection catalog?
12. The channel-persons design (candidates only, no ID): confirm before it is built.

**Not this week:** data-subject request matching by national ID through the match index; a per-domain evidence read rule on the hub; legal holds placed on a person; and a person's own consent records.
