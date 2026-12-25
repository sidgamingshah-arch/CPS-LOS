# Week U3, lane d: Account Aggregator consents — handoff

Branch `claude/ubi-u3-d-aa-consent`, cut from `669c599a` (`product/base`). The lane depends on no other lane. All
three tiers are built and verified (§4). Nothing is cut.

**An AA fetch runs only inside a registered, live consent of the same counterparty.** The gate is always on. There
is no switch that lets an Account Aggregator request leave the bank without one. The policy ships `active: false`
and ILLUSTRATIVE, which turns the whole AA lane OFF (registration and fetch). It never turns the gate off. No figure
of record moves (§4, §I). No model is called and no AI capability is added. No new outbound path, HTTP client or
screen is added either: AA requests stay on the hub's DATA channel through the existing named clients.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. The policy master | helix-common `ingest/AaConsentPolicy.java`; config `api/MasterController.java` (the gate line after `CbsEndpointPolicy.validate`); config `seed/AaConsentSeeder.java` `@Order(47)`; `frontend/src/pages/Masters.tsx` (after `EXTERNAL_DATA_ROUTING`) | `AA_CONSENT_POLICY/DEFAULT` has a closed schema: purposes → G3 processing purposes, FI types (`landable` only for DEPOSIT), account types → FI type, fetch types, frequency units, the caps, an anchored customer-handle pattern, `active`, `illustrative`. `problems()` is shared by the gate, the seeder and the reader. The record is seeded OFF and illustrative, absent-only, after its own `problems()` check. The seeder writes ONE type: `AA_CONSENT_POLICY`. The handle pattern runs only on input of at most 120 characters (`MAX_HANDLE_LENGTH`). `requireGlobal(type, key, jurisdiction)` is written for the integrator's MasterDataService lines (§9) and called by nothing on this branch. The catalogue entry is "Account Aggregator consent policy" in Initiation, KYC & Screening. |
| 1. The policy read | counterparty `aaconsent/AaConsentConfig.java` | Reads the global DEFAULT strictly through helix-common `ConfigMasters` (the existing named client, so no inventory row). An outage is 502 `AA_CONSENT_UNREADABLE`. A record with a jurisdiction is 409 `AA_CONSENT_POLICY_NOT_GLOBAL`, an invalid one 409 `_INVALID`, `active: false` 409 `_OFF`. The version is pinned on everything it decides. |
| 2. The register | counterparty V109.490 (`aa_consents`, `aa_consent_events`); `aaconsent/AaConsent*.java`; `POST/GET /api/aa-consents`, `GET /api/aa-consents/{ref}` | A named person holding `aa-consent-manage` registers. Every remote read runs before the write: the policy, the counterparty (CLOSED / DROPPED / DISCARDED 409 `AA_COUNTERPARTY_NOT_LIVE`), the provider (409 `AA_CONSENT_PROVIDER_NOT_AA`), the terms against the policy (400 `AA_CONSENT_TERMS` naming each problem, never echoing the customer handle), and the G3 `CONSENT_RECORD` / `PROCESSING_PURPOSE` link (409 `_NOT_FOUND` / `_AMBIGUOUS` / `_WITHDRAWN` / `_SUBJECT` / `_PURPOSE` / `AA_PURPOSE_NOT_ACTIVE` / `_SCOPE` / `AA_CONSENT_BEFORE_RECORD`; 502 on an outage). The write takes `KeyedLock("aa-consent", "handle/<provider>|<handle>")` first and is backed by `ux_aa_consent_handle` on both lines (409 `AA_CONSENT_HANDLE_TAKEN`). The customer handle is `EncryptedStringConverter`, matched by `BlindIndex` and shown masked. A view never carries the clear handle or its index. The list is read one counterparty at a time (400 without `counterpartyRef`). `ProtectedAction.AA_CONSENT_MANAGE` sits after `EXTERNAL_DATA_QUOTA_OVERRIDE` (RM, CREDIT_OPS, COMPLIANCE; person-only, hard). |
| 3. Transitions | `aaconsent/AaConsentService.java`, `AaConsentState.java` | Pause / resume / revoke, each `{reason}`: ACTIVE ↔ PAUSED, ACTIVE / PAUSED → REVOKED. REVOKED and EXPIRED are terminal (409 `AA_CONSENT_TRANSITION_REFUSED`). Each runs under `ref/<AAC-n>` first, then the re-read. A resume re-reads the CONSENT_RECORD strictly first. `effective(consent, today)` is the one rule for EXPIRED and "not yet in force" (`notBefore`). The first write path that meets a derived expiry or a withdrawn CONSENT_RECORD appends the event as SYSTEM (`EXPIRY` / `CONSENT_RECORD_WITHDRAWN`), once. A GET never writes. The events are append-only and gap-free (`ux_aa_consent_event_seq`). |
| 4. The hub gate | counterparty `aaconsent/AaConsentGate.java`; `extdata/ExternalDataHub.java` (the anchored call sites); `ExternalDataCall.aaConsentRef` (V109.491) | Every refusal happens before any byte leaves and is audited `AA_FETCH_REFUSED` with its code: `AA_CONSENT_REQUIRED`, `_NOT_REGISTERED` (a free-typed handle), `_OTHER_COUNTERPARTY`, `_NOT_LIVE`, `_PROVIDER_MISMATCH`, `_FI_TYPE_NOT_COVERED`, `AA_FI_TYPE_NOT_LANDABLE` (400), `_RANGE_NOT_COVERED`, `_POLICY_OFF`, `_RECORD_WITHDRAWN` (which revokes), `_RECORD_MISMATCH`, `AA_CONSENT_UNREADABLE` (502). The request carries the REGISTERED handle and an `fiRequest` block and goes to the consent's own AA only (D3). The subject is minimised to `{cpsReference, consentHandle, country}` (D4). A consent handle typed for any other domain is 400 `AA_CONSENT_HANDLE_NOT_FOR_DOMAIN`. The reservation takes ONE `lockAll` of `aa-consent ref/<AAC-n>` and the quota key, then re-reads the consent and counts its frequency on the call log (ROLLING; every request that left or may have left counts; a refusal before sending does not; 409 `AA_CONSENT_FREQUENCY_EXHAUSTED`). `external-data-quota` is now registered statically. An unfinished AA row is kept ABANDONED (counted), never deleted. The answer is checked against the requested terms before handover (`OUTSIDE_CONSENT`, NOT_STATED, nothing handed over, the evidence kept). The handover carries `aaConsent {reference, terms, accountTypes, policyVersion}`. AA is never served from record (D6). |
| 5. Origination | `extdata/FinancialDataService.java`, `FinancialDataRecord.aaConsentRef` (V106.490), `FinancialDataController.java`, `OriginationPersonalData.java` | The AA fetch forwards `consentRef` / `fiTypes` / range. AA is never served from record. The handed answer is re-checked with helix-common `AaConsentTerms` (D9) before it lands. The landed record names its consent. `AA_STATEMENTS` is declared on the record table (`summary` anonymised too). |
| 5. Personal data | counterparty `CounterpartyPersonalData.java`; helix-common `privacy/DataProtectionSeeds.java` | `AA_CONSENTS` on `aa_consents`: exports the masked handle only, anonymises both handle columns and clears the index, with a relationship clock, not deletable. Two Tier-1 retention rules ship with the declarations: `AA_CONSENTS` and `AA_STATEMENTS`, 2920 days ANONYMISE, illustrative. |
| 6. Existing suites and the fixture | `scripts/_aa_consent_fixture.py`; `e2e_connector_hub.py` (§9 anchor), `e2e_report_intelligence.py` (`:430-441` anchor) | Both suites fetch AA on a registered consent and restore the policy in `finally`. `e2e_individuals_lifecycle` and `e2e_data_sources_config` are unchanged and green. |
| 7. The suite, registration, base posture, docs | `scripts/e2e_aa_consent.py` (registered after `e2e_report_intelligence`); `config/base-posture/in-force.d/u3-d.json`; `docs/AA-CONSENT.md`; `docs/INTEGRATIONS.md` §2d | The suite runs on its own private stack (§4). The base-posture file declares the three seeds that ship in force: `ACTION_ROLE/aa-consent-manage` and the two retention rules (the policy is ILLUSTRATIVE and OFF, so it needs no line). |
| 8. Purposes and the running-bank procedure | `DataProtectionSeeds.java` purposes; `docs/AA-CONSENT.md` §7 | The categories `AA_CONSENTS` / `AA_STATEMENTS` are added to the data categories of the seeded `PROCESSING_PURPOSE` records that cover them (`DataProtectionSeeds`). On a running bank, a maker-checker edit of the purpose payload adds the two categories (§K proves it lands byte for byte). |
| 9. The sweep | counterparty `aaconsent/AaConsentSweep.java` (`aa-consent-sweep`, cron `0 37 3 * * *`) | Through `ScheduledSweepRunner` (`ClusterLock.runIfFree counterparty-service.aa-consent-sweep`). It records a derived EXPIRED and a withdrawn CONSENT_RECORD once each, per consent under its `ref/` key, as SYSTEM. A config outage moves nothing. Run-now is a person's act. |
| 10. The UI | `frontend/src/pages/AaConsentsPanel.tsx`; `ExternalDataPanel.tsx` (the AA fetch picks a live consent and sends `consentRef`); `api.ts` (`aaConsents`, `fetchFinancial`) | A consents card: register through the confirm dialog, pause / resume / revoke as GateButtons with the reason shown before the click, the event trail, the masked handle, a `HumanBadge`, no AI badge. The AA Fetch is disabled until a live consent exists and follows the card at once (`onChanged`). Unreadable details and providers are a `DegradedNotice`, never hidden. English only; no `ar:` group; no new screen. |
| 11. No consent handle outside AA | helix-common `ingest/ExternalDataDomains.java` | A domain record whose `landingConnector` is not `AA` naming `consentHandle` among its identifiers is 400, at submit, in a bulk and at approval (§M). |
| 12. The browser suite | `frontend/e2e/aa_consent_ui.mjs` | Registers through the dialog (the app's calendar, by keyboard), checks the masked handle and the clear one nowhere, pauses (the fetch disabled at once and after a reload), resumes (enabled, no reload), fetches on the picker (the intercepted POST carries `consentRef` and no `consentHandle`), and an analyst sees Register / Pause disabled with the reason. It runs on the SHARED stack (D-x7). |

## 2. Commits

Oldest first, on the cut `669c599a`:

- `3f3823c` AA_CONSENT_POLICY schema, seed, gate hook and catalogue entry; AA_CONSENT_MANAGE; AA retention rules and purposes
- `89f1033` the AA consent register, its transitions and the hub's consent gate (counterparty V109.490, V109.491)
- `7115a1a` origination's consent check on the handed answer, the record's consent ref and the AA personal-data declarations
- `b360cf8` the shared AA consent fixture; the connector hub and report intelligence suites fetch AA on a registered consent
- `8a9650c` e2e_aa_consent (§A–§J) and its regression registration
- `1c9cf0d` the aa-consent-sweep, the base-posture declarations and the INTEGRATIONS §2d consent gate
- `dba8fac` docs/AA-CONSENT.md
- `f66857e` the Account Aggregator consents panel and the AA fetch on a registered consent
- `1ee6fd8` a consent handle is an identifier of the AA domain only
- `338ee2f` frontend/e2e/aa_consent_ui.mjs
- `e73f8f0` the registration placeholder is not a governed reference generator
- `4671e61` review fixes (frontend)
- `11316f2` review fixes (backend and suites)
- `3a6c5bd` regression report of the first full run
- `b6eef46` the second expired-consent refusal counted; the browser suite drives the app's calendar and waits for answers
- `280628e` the e2e_aa_consent registration names sections B' and M
- This handoff, the last commit on the branch.

## 3. Migrations

Both lines carry every one, with the same version and description (`check_migration_parity.py` OK):

- counterparty `V109.490__u3d_aa_consents.sql`: two NEW tables, `aa_consents` (`uq_aa_consents_reference`,
  `ux_aa_consent_handle (aa_provider_code, consent_handle)`, plus indexes on `counterparty_ref` and
  `customer_handle_index`) and `aa_consent_events` (`ux_aa_consent_event_seq (consent_id, seq)`). New tables, so they
  need no rows-present proof.
- counterparty `V109.491__u3d_call_aa_consent_ref.sql`: `external_data_calls.aa_consent_ref`, nullable, with an index.
- origination `V106.490__u3d_record_aa_consent_ref.sql`: `external_data_records.aa_consent_ref`, nullable (`varchar(40)`
  on SQLite, `text` on the PostgreSQL twin).

The two ADD COLUMNs touch tables that hold rows, and §J proves them over populated floor stores: each table is built
at the floor version, filled, then migrated, and every prior column of every row stays byte-identical. Config has no
migration.

**Unused block numbers:** counterparty 492–499, origination 491–499, config 490–499 (none used).

**Ordering with lane e.** Lane e writes counterparty `V109.500`. `V109.490` / `V109.491` sit below it, so they are
valid only if lanes d and e merge in one pull request, or d first. A deployment that applied `V109.500` first would
refuse both (`out-of-order` false, `validate-on-migrate` true).

## 4. Verification

**The lane's suite.** `scripts/e2e_aa_consent.py` runs on its own private stack: config, counterparty and origination
on OS-assigned ports, with the DATA egress boot list `127.0.0.1` only and the D3 contract stub with AA answers varied
at run time. It reads **173 passed, 0 failed** after the clean rebuild at `b6eef46`. Its sections:

- A: the policy and its validator.
- B, B': registration refusals with nothing stored; the per-counterparty list; the handle cap.
- C: registration.
- D: every gate refusal, with nothing sent, each audited with its own code. The count is exact: the suite records
  every refusal it provokes and compares the sorted codes.
- E: admits, frequency, the race, the static namespace.
- F: answers outside the consent.
- G: transitions.
- K: the running-bank purposes procedure.
- L: the sweep.
- M: item 11.
- H: personal data, the DSR export and the erasure verdicts.
- C (sweep): the clear customer handle is in no API read, no audit trail, no list, and no stored, data or log byte of
  the private stack (an `os.walk`). Every helper's body joins the sweep.
- I: figures of record byte-identical.
- J: the migrations over populated floor stores.

**Neighbours, on a fresh shared stack after the clean build:**

| Suite | Passed | Failed |
|---|---|---|
| `e2e_connector_hub` | 99 | 0 |
| `e2e_report_intelligence` | 70 | 0 |
| `e2e_data_sources_config` | 81 | 0 |
| `e2e_llm_cassette` | 15 | 0 |
| `e2e_individuals_lifecycle` | 172 | 0 |
| `e2e_smoke` | 549 | 0 |
| `e2e_base_posture --live` | 31 | 0 |
| `e2e_base_posture --selftest` | 26 | 0 |

**Full regression.** Two runs, both on a fresh `HELIX_DATA_DIR` after a clean build. Reports are committed in
`regression-reports/`.

- `20261224T184620`: 257 suites, 20,661 passed, 2 failed, 5528 s.
  - `e2e_llm_cassette`: the registration placeholder `"PENDING-" +` was read as an ungoverned prefix. It is fixed in
    `e73f8f0` (now `"pending/" + uuid`, replaced by `AAC-<id>` in the same transaction). Then 15/0.
  - `e2e_case_isolation`: a transient spread 502. Alone it ran 151/0.
- `20261225T015830`: 257 suites, 20,810 passed, 2 failed, 5163 s. Both failures are in `e2e_aa_consent`, on the
  suite as reviewed run against jars built before the review fixes. B' (the unscoped list) is green after the
  rebuild. §D's audit count missed the suite's own second refusal on the expired consent, which is fixed in
  `b6eef46`. Every other suite is green.
- Against the reference (256 suites, 20,639 passed, 0 failed): one suite more (`e2e_aa_consent`). The other 256 pass
  with 0 failed. The extra assertions are this lane's suite and its additions to `e2e_connector_hub` /
  `e2e_report_intelligence`.

**Frontend.**

- `tsc --noEmit` OK; `vite build` OK.
- Every `*:selftest` exits 0: case, work, nomenclature, workbench, lint, screens, session, export, i18n, rtl.
- `ui-contract-lint --strict` on the two pages: 0 violations.
- Against Vite dev on the shared stack:
  - `aa_consent_ui`: **20/0**.
  - `browser_smoke`: exit 0, 0 non-benign console errors.
  - `ui_contract_sweep` (after `contract_fixtures.mjs`): 90 routes, 2,945 assertions, 0 failed.
  - `ui_chains` (after `e2e_smoke` 549/0 had populated the book): 99 passed, 11 failed.
    - The 11 are links on Customer-360, CAD, the Decision Cockpit and My Workspace for the sample deal.
    - **The cut's own frontend gives the identical set.** Its `ui_chains`, served on another port against the same
      stack and data, also reads 99 passed and the same 11 failures (diffed). So they come from this stack's sample
      data, not from the lane: no failing screen renders a file this lane touched (the panel mounts only on
      Counterparties).
    - A first run on fixtures alone had 16 failures: no exposures or EWS rows existed yet.
- `rtl_ltr_parity` was not run (exit 2 at the reference too).

**Static guards, all OK:**

- `check_migration_parity`
- `gen_http_client_inventory --check` (no new client)
- `check_masters_catalogue` (96 seeded types, 108 entries)
- `check_http_client_timeouts`
- `check_pinned_supply_chain`
- `check_client_content` (0 hits)
- `airgap_check` (23/0)
- The commit-message deny check: 0 hits.

**Mutation proofs** (the brief's list). Each was planted, the module rebuilt, `e2e_aa_consent` run, then reverted and
rebuilt clean:

| # | Mutation | Site | Suite | First red checks |
|---|---|---|---|---|
| 1 | Remove the gate call in `retrieve` | `ExternalDataHub.retrieve`, the `aaConsentGate.admit(…)` ternary | 135/38 | §D "no consent → 409 AA_CONSENT_REQUIRED" (now `EXTERNAL_DATA_SUBJECT_INCOMPLETE`); "an unregistered free-typed handle → AA_CONSENT_NOT_REGISTERED" (now 400 `AA_CONSENT_HANDLE_NOT_FOR_DOMAIN`); every §D refusal after |
| 2 | The frequency count returns 0 | `AaConsentService.window`, `requestsSince` | 164/9 | §E "PERIODIC {MONTH, 2}: the third request is 409 AA_CONSENT_FREQUENCY_EXHAUSTED"; "the second fetch … is counted"; the quota and ONETIME checks |
| 3 | Skip the CONSENT_RECORD withdrawal check | `AaConsentGate.admit`, the `WITHDRAWN` branch | 168/5 | §D "the CONSENT_RECORD withdrawn → 409 AA_CONSENT_RECORD_WITHDRAWN" (200: it landed); "the consent is REVOKED by a SYSTEM event"; the later "nothing sent" counts |
| 4 | Skip the hub's answer check (origination's stays) | `ExternalDataHub.landOrHandOver`, `AaConsentGate.outside(…)` | 167/6 | §F "an answer with before / after / handle / no_fi: the call row OUTSIDE_CONSENT". Origination's own check now refuses each one (409 `AA_ANSWER_OUTSIDE_CONSENT`, nothing lands), so this mutation also shows the second check working |
| 5 | Restore served-from-record for AA | origination `FinancialDataService`, the `domain != Domain.AA` guard | 160/13 | §E "a second fetch without force goes to the hub (no SERVED_FROM_RECORD for AA)"; the frequency checks after it |
| 6 | Put the clear customer handle in the list view | `AaConsentService.view` | 171/2 | §C "the customer handle is shown masked only"; the §C sweep ("leaked in reads") |
| 7 | Keep `consentHandle` in the subject for non-AA domains | `ExternalDataHub.subject`, the `AA_CONSENT_HANDLE_NOT_FOR_DOMAIN` throw | 171/2 | §D "a consent handle typed on an MCA fetch → 400" and the GSTN one (both 200) |
| 10 | Remove the static `KeyedLock.register("external-data-quota")` | `AaConsentGate.QUOTA_NS` | 165/8 | §E "the first admitted fetch LANDS (the quota namespace is registered statically)" (400 `KeyedLock namespace 'external-data-quota' is not registered`); everything that needs the landing |
| 11 | Drop `accountTypes` from the handover's `aaConsent` block | `AaConsentGate.Ticket.handover` | 163/10 | §E "the first admitted fetch LANDS" (origination 409 `AA_ANSWER_OUTSIDE_CONSENT: FI_TYPE_NOT_STATED`); "the landed record names the consent" |
| 12 | Add `customer_handle` to the `AA_CONSENTS` export columns | `CounterpartyPersonalData`, the export list | 171/2 | §H "a DSR ACCESS export carries … the MASKED customer handle only"; the §C sweep ("leaked in reads") |
| 13 | Remove the `AA_CONSENTS` retention rule from the seed | helix-common `DataProtectionSeeds.retentionRules` | 171/2 | §K "the two Tier-1 retention rules are held" (`AA_CONSENTS` 404); §H "an erasure assessment reads every AA_CONSENTS row REFUSED_OBLIGATION" (ERASABLE, "No retention obligation is recorded") |

The driver first ran 6, 7, 10, 11 and 12 without rebuilding origination after reverting 5, so they carried mutation 5
as well. All five were re-run on a clean baseline (the counts above). 1–4 ran before 5, and 13 rebuilt every module
clean. After the last revert, config, counterparty and origination were rebuilt clean.

- **8. Delete the AA row in `releaseIfUnfinished` again:** this said "not provable by any suite"; that was wrong. The
  row is kept ABANDONED at `ExternalDataHub.java:552-558` when an exception escapes after the reservation and before the
  outcome is recorded, and a suite CAN provoke one: Round 2 swaps the private store's DMS `documents` directory for a
  plain file, so storing the AA's answer as evidence throws. The case is in §E and this mutation (34) is proved in §10.
- **9. Drop the `aa-consent` key from `lockAll`** (`ExternalDataHub.java:507-509`): not provable on SQLite. The single
  writer still serialises the four parallel requests, so §E's race passes. The two-instance PostgreSQL proof is a
  follow-up (§9).

**Not run, and why.** `e2e_postgres_profile` was not re-run for this lane: it takes about 20 minutes on a private
cluster, and the lane's PostgreSQL surface is the twins (checked by parity and by `MigrationParity` at boot) plus two
KeyedLock namespaces. The two-instance proof of the reservation is §9's follow-up.

## 5. Independent review

Three reviewers, each checked adversarially: a backend code reviewer, a frontend code reviewer, and a test-honesty
reviewer with a mutation map. Each finding is below with its verdict and what was done.

**Backend.** No ungated path, no leak, and no lock or migration defect.

- #2 `GET /api/aa-consents` with no `counterpartyRef` listed every consent bank-wide. CONFIRMED. Fixed in `11316f2`:
  400 "counterpartyRef is required…" (§B').
- #6 The customer-handle pattern ran on unbounded input. CONFIRMED. Fixed: `MAX_HANDLE_LENGTH = 120`, checked before
  `Pattern.compile` (§B').
- #1 An answer outside the consent leaves its bytes in the DMS. ACCEPTED, by design: E1 stores evidence before it is
  parsed, so an out-of-consent answer is kept as evidence, quarantined or not, and nothing lands. Recorded as D-x10.
- #3 `AA_CONSENT_OTHER_COUNTERPARTY` reveals that the reference exists. ACCEPTED, brief-mandated (u3-brief-d, "whose
  it is, is not said"): the message names neither the owner nor the terms.
- #4 The pre-send re-check under the lock does not re-read the CONSENT_RECORD withdrawal. ACCEPTED, residual: a
  withdrawal approved in the window between the gate's strict read and the post is caught by the next fetch or the
  sweep. Q11.
- #5 The range check is strict on statement boundaries. ACCEPTED, conservative. Q12.
- #7 `requireGlobal` is not called. By design: the integrator's lines (§9).

**Frontend.**

- 1. The fetch gate went stale after a register. CONFIRMED, fixed in `4671e61`.
- 2. The browser suite never really reloaded. CONFIRMED, fixed.
- 3. A swallowed consent-detail read. CONFIRMED, fixed.
- 4. A swallowed provider read. CONFIRMED, fixed.
- 5. A vacuous `rm.user` check. CONFIRMED, fixed.
- 6. `fetchFinancial`'s type still declares an unused `consentHandle`. NOTE, left: the server refuses a typed handle
  on AA (`AA_CONSENT_NOT_REGISTERED` unless it is a registered one), and the panel never sends one.

**Test honesty.** Fixed in `11316f2`:

- The clear-handle sweep did not see every surface. It now reads config, counterparty and origination audit, the
  per-counterparty lists and every stored file of the private stack, and every helper's body.
- §D compared a superset of codes. It is now the exact sorted list.
- Two `in (400, 403, 409)` checks are now `== 403`.
- `restore_policy()` in the two neighbour suites moved into `finally`.

The reviewer noted that origination's second answer check (`FinancialDataService`, the `AaConsentTerms` re-check)
cannot be reached while the hub's check works. Mutation 4 reaches it: with the hub's check removed, origination
refuses every out-of-consent answer (409 `AA_ANSWER_OUTSIDE_CONSENT`) and nothing lands. With both checks in place,
no suite reaches origination's.

**Co-edited hunks** (anchor text quoted, each at least one unchanged line from lane e's):

- `ExternalDataHub.java`:
  - `RetrieveRequest(...)` gains `consentRef, fiTypes, dataFrom, dataTo` after `String gstin`.
  - In `retrieve`, after `inScope(domain, cp);`: the `AaConsentGate.Ticket aa = …admit(…)` block.
  - The `run(…, boolean land, …Ticket aa)` signature, and `a.aa = aa;` directly after `Attempt a = new Attempt(`.
  - The `Attempt` field `AaConsentGate.Ticket aa;`.
  - The `AaConsentGate.withFiRequest(json, requestBody(…), aa)` wrap and the `refusalCode(a.row)` throw.
  - In `reserve`, the `lockAll(List.of(…AaConsentGate.LOCK, "ref/"…), …QUOTA_NS…)` block and `reserveRefusal`.
  - `releaseIfUnfinished`'s `if (r.getAaConsentRef() != null)` branch.
  - In `landOrHandOver`, `String outside = …AaConsentGate.outside(a.aa, handed, raw);`.
  - In `subject(…)`, the `AA_CONSENT_HANDLE_NOT_FOR_DOMAIN` throw.
  - The handover line `if (a.aa != null) out.put("aaConsent", a.aa.handover());` after `contractVersion`.
- `ExternalDataCall.java`: `private String aaConsentRef;` right after `private String requestSha256;`.
- `ExternalDataDomains.java`: the `consentHandle` refusal inside the identifiers loop, after the duplicate check.

## 6. Decisions taken

The brief's D1–D14 are taken as written: the gate always on; one person registers; each consent names its AA; the
request minimised; what counts against the frequency (rolling); AA never served from record; revocation's reach;
revocation not retroactive; checked twice; the handle encrypted and exported masked; DEPOSIT the one landable FI
type; illustrative vocabularies; the relationship gate; the event trail outside retention. In addition:

- **D-x1.** `aa_consent_events` is not declared as personal data: it is a trail like `audit_events`, and the UI hint
  asks for an operational reason.
- **D-x2.** An FI type resolved through the policy's `accountTypes` (the answer states an account type and no FI type)
  is accepted as that FI type, in the hub and in origination alike.
- **D-x3.** At the gate, an ambiguous CONSENT_RECORD (two ACTIVE lines of the key) reads `AA_CONSENT_RECORD_MISMATCH`:
  it refuses, and never revokes.
- **D-x4.** The registration's interim reference is `"pending/" + uuid`, replaced by `AAC-<id>` in the same
  transaction, so no `"<PFX>-" +` generator is added to the codebase.
- **D-x5.** §H reads the per-service erasure assessment with the relationship CLOSED and the statements' application
  WITHDRAWN planted in the private store, so both verdicts are read on rows that are actually eligible.
- **D-x6.** The suite's `seed_registrar` invalidates the RBAC cache after seeding an actor, and the DSR export goes
  through the hub.
- **D-x7.** The browser suite runs on the shared stack, not the private one the brief names. A browser needs the
  gateway and the whole UI; the fixture switches the policy on, registers on a fresh counterparty, and puts the
  policy back OFF in `finally`.
- **D-x8.** The UI reads each consent's detail (events, live CONSENT_RECORD, fetch window) per row.
- **D-x9.** The consent list needs `counterpartyRef` (400 otherwise), and the customer handle is capped at 120
  characters before the pattern runs.
- **D-x10.** An answer outside the consent stays in the DMS as evidence (E1 stores before it parses). It is never
  landed or handed over.

## 7. What was cut and what must follow

Nothing is cut. Follow-ups:

- The two-instance PostgreSQL proof of the frequency reservation (mutation 9), in `e2e_postgres_profile` (§9).
- The integrator's `requireGlobal` lines (§9). Until they land, a jurisdiction-scoped `AA_CONSENT_POLICY` can be
  stored, but it is never read as the policy (409 `AA_CONSENT_POLICY_NOT_GLOBAL`).
- Inbound AA notifications (Q2), per-consent data life (Q3) and other FI types (Q9) are not built.
- Seeded types: config `AaConsentSeeder` writes `AA_CONSENT_POLICY`. `DataProtectionSeeds` (seeded by the existing G3
  seeder) adds the two `RETENTION_RULE` records `AA_CONSENTS` / `AA_STATEMENTS` and the two categories on the seeded
  `PROCESSING_PURPOSE` records.

## 8. Open questions

Q1–Q10 are the brief's, each defaulted as it states:

- Q1: no second-person verification.
- Q2: no inbound notifications.
- Q3: no per-consent retention.
- Q4: rolling window.
- Q5: unavailable / timed-out requests count.
- Q6: no served-from-record.
- Q7: `dataCategories` checked only when stated.
- Q8: RM, CREDIT_OPS, COMPLIANCE.
- Q9: other FI types out of scope.
- Q10: one global record.

Two more:

- **Q11. The withdrawal window.** Should the reservation re-read the CONSENT_RECORD under the lock? That would be a
  strict remote read inside the critical section. The default is no: the next fetch or the sweep revokes.
- **Q12. The range boundary.** A statement whose period straddles the consent's `dataFrom` / `dataTo` is outside the
  consent. Should a provider's whole-month rounding be tolerated? The default is strict.

## 9. Proposed text for integrator-edited files

**CLAUDE.md**, after the "An external data provider is called only through the hub" bullet:

> - **An Account Aggregator fetch runs only inside a registered, live consent of the same counterparty** (U3 lane d,
>   counterparty `aaconsent/`, counterparty V109.490 / V109.491, origination V106.490, `docs/AA-CONSENT.md`).
>   - **The policy.** `AA_CONSENT_POLICY/DEFAULT` (helix-common `AaConsentPolicy`, one validator in `gate()`, the seeder
>     and the reader) states purposes → G3 processing purposes, FI types (only DEPOSIT landable), account types, fetch
>     types, frequency and validity caps and the customer-handle pattern. It ships OFF and illustrative. OFF turns the
>     AA lane off, never the gate.
>   - **The register.** A named person holding `aa-consent-manage` registers a consent against an approved
>     `CONSENT_RECORD` (read strictly before the write; `KeyedLock("aa-consent", "handle/<provider>|<handle>")` first,
>     `ux_aa_consent_handle` on both lines). The customer handle is encrypted, blind-indexed and shown masked, and
>     never returned, logged, audited or exported in clear. Transitions are append-only events under `ref/<AAC-n>`;
>     EXPIRED and a withdrawn CONSENT_RECORD are recorded once as SYSTEM (by the first write that meets them, or the
>     `aa-consent-sweep`).
>   - **The gate** (`AaConsentGate`, in the hub before any byte leaves): the consent's own AA only, its registered
>     handle only, a minimised subject, the FI types / range within it. The frequency is counted on the call log
>     inside ONE `lockAll` of the consent key and the quota key (rolling; a request that may have left counts).
>     Every refusal is audited `AA_FETCH_REFUSED` with its code. The answer is checked against the terms in the hub
>     and again in origination before it lands. AA is never served from record. A consent handle is an identifier
>     of the AA domain only (400 on any other domain's request or record).
>   - Nothing here writes a figure of record (`e2e_aa_consent`, `aa_consent_ui`).

**`MasterDataService`**: in `submit`, after `:112` (`com.helix.common.committee.CommitteeMeetingPolicy.requireGlobal(masterType, recordKey, jurisdiction);`):

```java
        com.helix.common.ingest.AaConsentPolicy.requireGlobal(masterType, recordKey, jurisdiction);
```

and in `approve`, after `:183` (`com.helix.common.committee.CommitteeMeetingPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());`):

```java
        com.helix.common.ingest.AaConsentPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
```

**`docs/DEPLOYMENT-HA-DR.md` §4**, one row for the invariant table:

> | one registration per (AA, consent handle); one consent transition / fetch reservation at a time (U3 d) | counterparty `AaConsentService.register` / transitions, `ExternalDataHub.reserve` | `KeyedLock` `aa-consent` on `handle/<provider>\|<handle>` (registration) and `ref/<AAC-n>` (every transition, the sweep's per-consent move, and the reservation, taken in ONE `lockAll` with `external-data-quota` `<provider>\|<period>`, now registered statically) as the first statement; then the consent re-read and its frequency counted on the call log; backed by `ux_aa_consent_handle` and `ux_aa_consent_event_seq` (counterparty V109.490, both lines) | `e2e_aa_consent` E (four parallel requests on a consent allowing two send exactly two, on SQLite); the two-instance PostgreSQL proof is a follow-up |

**§7**, one row for the jobs table:

> | AA consent sweep (U3 d) | counterparty | cron `0 37 3 * * *` (`helix.counterparty.aa-consent-sweep.cron`) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `counterparty-service.aa-consent-sweep`); each consent moved under its `aa-consent` `ref/` key, idempotently (a terminal consent gets no second event) |

**Upgrade step for an existing deployment** (CLAUDE.md bullet and the release notes; also `docs/AA-CONSENT.md` §6):

> Before upgrading, list the `EXTERNAL_DATA_DOMAIN` records whose `landingConnector` is not `AA` and whose
> `identifiers` include `consentHandle`, and re-author each without it (one maker-checker edit per record). After the
> upgrade such a record fails the registry's re-validation on every read: it is skipped with a WARN only, and its
> domain stops being served. The same holds for a record keyed `AA` whose connector is not `AA`, and for any record
> declaring `sourceSystem` `ACCOUNT_AGGREGATOR` whose connector is not `AA`.

**`PromptNormaliser.PREFIXES`**: the AA consent reference is built by `String.format("AAC-%d", id)`, which
`e2e_llm_cassette`'s grep for `"<PFX>-" +` cannot see. No AA reference reaches a prompt in this lane (no model call;
the copilot reads no external data). Add `AAC` to `PREFIXES` now if a literal is preferred. Any later change that puts
an AA consent reference into a prompt must add `AAC` first.

**Follow-up for `e2e_postgres_profile`**: two counterparty instances on one PostgreSQL. N parallel AA fetches on a
PERIODIC consent allowing k < N send exactly k (the stub's hit count), and the call log holds k counted rows.
Mutation 9 (drop the `aa-consent` key from the `lockAll`) must turn it red there.

## 10. Round 2 — integration review

Merged `origin/product/base` `3c0195e4` first (`e8aaeb2`, no conflict, migration parity OK). The hub edits stay where
they were. Each confirmed finding has its own commit; every suite finding has the case that would have caught it,
proved by a mutation (plant the defect, see the case go red, restore). The two refuted findings are noted at the end.

### Findings and changes

| Finding | Change | Commit |
|---|---|---|
| u3d-gate-1 | `ExternalDataDomains` refuses a record keyed `AA` whose connector is not AA, and any record declaring `sourceSystem` `ACCOUNT_AGGREGATOR` unless its connector is AA (submit, bulk, approval, and the registry's re-validation on read). `ExternalDataHub.fetch` (the counterparty-side door) refuses the AA domain or any AA source: 400 `AA_CONSENT_REQUIRED`, nothing sent. Other built-in keys on other connectors are unaffected (`e2e_data_sources_config` 81/0). §M cases. The intro's "no switch that lets an AA request leave without a consent" is now true of configuration as well. | `7e983ca` |
| u3d-expiry-1 | `reserveRefusal` records the derived EXPIRED (`recordDerivedExpiry`) when the consent stopped being live between admit and reserve. **No seam** lets a test straddle the two (there is no pause between them), so the closest proof is §D's EXPIRED case: one EXPIRY event, recorded by SYSTEM, a second refusal adding none. | `f292876` |
| u3d-ui-1 | The consent card's moves key on `effectiveStatus` (falling back to `status`). | `0181c01` |
| u3d-docs-1 | §3 names `external_data_records.aa_consent_ref` (nullable; `varchar(40)` on SQLite, `text` on PostgreSQL). §9 never named the table. | `94a6d9f` |
| u3d-config-1 | The upgrade step in `docs/AA-CONSENT.md` §6 and §9: before upgrading, list `EXTERNAL_DATA_DOMAIN` records whose connector is not AA and whose identifiers include `consentHandle` (and any record re-pointing AA or declaring `ACCOUNT_AGGREGATOR` on another connector), and re-author each by maker-checker; otherwise the registry skips it with a WARN only. | `94a6d9f` |
| u3d-th-1, th-4, th-2, th-3, th-8, th-9, th-10, th-6, test-1a | Suite cases in `e2e_aa_consent` (below). §N uses the new `scripts/aa_handover_stub.py` (a fake hub, OS-assigned port, one request per connection). | `d176e55`, `f4c05b5` |
| u3d-test-1b, th-5 | `aa_consent_ui.mjs`: the policy is read in its own call before it is switched on and the restore rests on that reading; a marker file lets the next run put back a policy a dead run left on; the browser launch is inside the try; the restore asserts `active: false`. Step 5 is the u3d-ui-1 check. | `4b823e3` |

**The suite cases.** th-1: `AA_CONSENT_RECORD_MISMATCH` (data categories moved; another subject), `AA_PURPOSE_NOT_ACTIVE`
at fetch, `AA_COUNTERPARTY_NOT_LIVE` (fetch and register), `AA_CONSENT_AMBIGUOUS` (a consentRef with another consent's
handle; one handle under two AAs with no provider, the message naming no `AAC-` reference), and §E's fetch admitted by
the registered handle. th-4: every §D refusal writes no call row, and §D ends with none metered and none carrying a
request digest. th-2: an AA answering 503, timing out or NO_RECORD counts (one row with a digest, the next request under
`{DAY, 1}` refused); and the round-1 residual: **ABANDONED is provoked** by swapping the private store's DMS
`documents` directory for a plain file, so storing the answer throws after the reservation — kept ABANDONED, not
metered, counted. th-3: the window's length (moved 10 days back: still 409 with `windowFrom` about a month back; 32 days:
admitted and sent; the ONETIME row moved a year back: still 409). th-10: the counted `requestSha256` equals the sha256 of
the bytes the AA received; §F's TERM_DEPOSIT under a DEPOSIT-only request is OUTSIDE_CONSENT. th-8: the list and detail
GETs — no X-Actor 400, AI_AGENT 403, a person with neither action 403, an analyst 200 masked. th-9: `figures_unchanged`
after D, E, F, G, H and L. th-6 (§N): a private origination booted against the fake hub (all twelve `*_SERVICE_URL`s
pinned by the harness, `COUNTERPARTY_SERVICE_URL` overridden) is handed a genuine RETRIEVED handover captured from the
real hub with its `aaConsent` block removed, and one with the consent's `dataFrom` a day after the statement's
`periodFrom`: each 409 `AA_ANSWER_OUTSIDE_CONSENT`, audited on origination's trail naming the person,
`external_data_records` unchanged; the genuine handover through the same fake hub lands (the control). test-1a: the suite
and `_aa_consent_fixture.py` use the UTC date. The named zones (Asia/Kolkata, Pacific/Kiritimati) are on the UTC date at
the hour the proof ran, so the proof used `TZ=Etc/GMT+12`, whose local date was a day behind: **224 passed, 0 failed**.

### Mutation proofs (`e2e_aa_consent`, each on its own checkout, restored and rebuilt after)

| # | Planted defect | Result | Red cases |
|---|---|---|---|
| 21 | gate-1: drop the validator's AA-key / AA-source checks | 196 / 9 | §M submit, bulk, approval, nothing stored |
| 22 | gate-1: drop `ExternalDataHub.fetch`'s AA refusal | 225 / 1 | §M counterparty-side fetch |
| 23 | th-1a: delete the mismatch refusal | 218 / 8 | §D both MISMATCH cases, then knock-on §D cases |
| 24 | th-1b: delete the active-purpose check | 220 / 6 | §D purpose case, then knock-on |
| 25 | th-1c: delete `requireLive(cp)` in the gate | 221 / 5 | §D closed counterparty, then knock-on |
| 26 | th-2: count only metered or IN_FLIGHT rows | 220 / 6 | §E 503, timeout and ABANDONED counted (NO_RECORD stays green: it is metered) |
| 27 | th-3: a one-day window for every unit | 225 / 1 | §E the 10-days-back case |
| 28 | th-4: persist a metered call row on the admit refusal path | 194 / 32 | every §D refusal's "no call row" |
| 29 | th-8: `requireReader` a no-op | 223 / 3 | §B' the three refused readers |
| 30 | th-10a: hash the body before `withFiRequest` | 225 / 1 | §E digest = bytes received |
| 31 | th-10b: remove the answer's FI-type comparison | 225 / 1 | §F TERM_DEPOSIT under DEPOSIT |
| 32 | th-6: delete origination's re-check (`FinancialDataService`) | 221 / 5 | §N both refusals and their audit |
| 33 | test-1a: the suite reads the local date, run under `TZ=Etc/GMT+12` | 55 / 4 | the suite cannot run (a CONSENT_RECORD dated a day early is refused) |
| 34 | round-1 mutation 8: delete the AA row in `releaseIfUnfinished` | 224 / 2 | §E ABANDONED kept and counted |

In 23–25 and 28 the later §D cases go red as a knock-on: once one refusal is skipped, that fetch is sent, and the next
cases meet a different state. The target case is red in each.

**Browser** (`aa_consent_ui`, shared stack + Vite): **26 passed, 0 failed**. The u3d-ui-1 mutation (the moves keyed on
`c.status` again) reads 24 / 2 (step 5's Pause and Revoke). `AA_UI_PLANT_FAILURE=after-enable` fails the fixture
right after the switch-on and the run ends with "the shared policy reads active: false" PASS. A dead run simulated
(policy on, marker left) is put right at the next start-up ("a previous run left AA_CONSENT_POLICY on: put back OFF"),
26 / 0.

### Counts after the clean build (`mvn -DskipTests clean package`)

| Suite | Passed | Failed |
|---|---|---|
| `e2e_aa_consent` | 226 | 0 |
| `e2e_connector_hub` | 99 | 0 |
| `e2e_report_intelligence` | 70 | 0 |
| `e2e_data_sources_config` | 81 | 0 |
| `e2e_individuals_lifecycle` | 172 | 0 |
| `aa_consent_ui` (browser) | 26 | 0 |

Full regression on a fresh shared stack (`run-all.sh` on an empty `HELIX_DATA_DIR`, jars from the clean build; no
Java changed between that build and `fbbfb684`): `regression-reports/20261225T093652` — **261 suites, 21,200 passed,
0 failed**, Overall PASS. Against the reference product/base report `20261225T031019` (`3bced540`: 260 suites,
20,973 passed, 0 failed) every reference suite keeps its count except `e2e_connector_hub` (98 → 99, the lane's AA
consent case); the one new suite is `e2e_aa_consent` (226). 20,973 + 1 + 226 = 21,200. `e2e_report_intelligence`
keeps 70 (the lane changed its fixture, not its count).

### Refuted, no action

- **u3d-privacy-1.** Refuted by the integrator; nothing changed. Left as an open question for a later G3 round, as the
  integrator allowed.
- **u3d-th-7.** Refuted by the integrator; nothing changed.

### Approvals nobody here can give

None. Every step ran in this session.
