# Week 3, lane d hand-off: individuals (Theme P) as a thin slice that works end to end

Branch `claude/bdb-w3-d-individuals`, cut from `5d5377f`. No pull request was opened and nothing was merged.

The one path the brief asked for works through the gateway and the UI: **register a person → link them to a
counterparty → verify them (by a document, and online through the eKYC hub) → per-person eligibility rules on a deal →
routing blocked or allowed by the verdict.**

A worked example, in plain terms: a Bahrain company asks for a loan, guaranteed by its owner. The RM registers the
owner once (name, CPR, date of birth, nationality, ID expiry), links them to the company as GUARANTOR of that
application, and uploads the CPR card. A compliance officer who did not record the check looks at it and verifies it.
The bank's eligibility policy says "the guarantor's identity must be verified and they must be at most 70 at
maturity". Until the check is verified the deal reads INCOMPLETE and routing is refused; once it is verified, and the
owner is young enough, routing goes ahead. If the same owner later guarantees a second company, they are the SAME
record linked twice, not a second copy.

## 1. What was built

| Item | Where | In plain terms |
|---|---|---|
| Person register | counterparty `individual/` (`Individual`, `IndividualService`, `IndividualController`); tables `individuals`, `individual_roles`, `individual_idv_checks` | `POST /counterparty/api/individuals`, `GET` / `PUT …/{ref}` (a correction needs a reason). Reference `IND-<8>` (`References.forIndividual`). Name, national ID, nationality, date of birth and ID expiry are encrypted at rest; the ID is stored beside them only masked and as a keyed match index. |
| One person per identity | `IndividualService.register` / `correct`; unique index on `(id_type, issuing_country, id_index)` on both lines | `KeyedLock("individual-identity", "<type>\|<country>\|<matchIndex>")` first; a second registration of the same ID (any spacing or case) is 409 `INDIVIDUAL_ALREADY_REGISTERED` naming the existing reference. Twenty parallel registrations give 1 success and 19 × 409. |
| Keyed match index | helix-common `crypto/BlindIndex`, `EncryptedStringConverter.derivedKey(purpose)` | HMAC-SHA256 under a key derived from `HELIX_FIELD_KEY` for this one purpose. Never a plain hash; never a lock key holding the clear value. |
| Gates | helix-common `ProtectedAction.INDIVIDUAL_MAINTAIN` (RM, RM_HEAD, ANALYST, CREDIT_OPS, COMPLIANCE) and `INDIVIDUAL_IDV_VERIFY` (COMPLIANCE, CREDIT_OPS) | Every read and write needs X-Actor (400) and a PERSON (403 for a SERVICE / AI kind, or a kind that cannot be resolved). Only a holder of either action sees `dateOfBirth`; others get `dateOfBirthStated`. No list carries a date of birth. |
| Roles | `IndividualService.link` / `endRole`; `POST /counterparty/api/counterparties/{id}/individuals`, `…/roles/{roleId}/end` | `UBO` (must name a PERSON node of the current UBO graph; share read live, Not stated when a resolve dropped the node), `GUARANTOR` (optionally one application of the counterparty, checked against its book, stored in the book's own spelling), `KEY_PERSON` (designation from the existing `PERSON_TYPE` list; `BENEFICIAL_OWNER` refused). One active role per (person, counterparty, role, application): lock + partial unique index. Ending stamps who / when / why and never deletes. |
| `INDIVIDUAL_IDENTITY_POLICY` master | helix-common `IndividualIdentityPolicySchema`; config `IndividualIdentityPolicyValidator` (anchored in `MasterController`), `IndividualsSeeder` `@Order(29)` | ID types (pattern, normalisation, keepLast, country), manual document kinds, `validForDays`, online mappings, `onlineMatchNeedsReview`. Checked at submit, approval and every read; an online mapping is checked against its `EXTERNAL_DATA_DOMAIN`. Seeded ILLUSTRATIVE: CPR (BH, online via `BH_EKYC`), PASSPORT, EMIRATES_ID, PAN. |
| Manual ID&V | `IndividualIdvService.manual`; `POST …/individuals/{ref}/idv/manual` | The document must be in counterparty-service's DMS for subject `Individual` / this person; a quarantined or rejected document is 409 and nothing is recorded. Row is PENDING_REVIEW, pinning a keyed identity fingerprint. |
| Online ID&V | `IndividualIdvService.online`; `POST …/{ref}/idv/online` | Calls `ExternalDataHub.fetch` in-process, outside any transaction, with every hub rule standing (approved provider and host, quota, evidence in the DMS, BH-only scope). The answer counts only when the hub LANDED a new record, the call-log row is this actor's / counterparty's / domain's / record's, the masked subject agrees, and the identity did not move during the call (re-read under `KeyedLock("individual-idv", ref)`). Otherwise 409 `INDIVIDUAL_IDV_UNATTRIBUTABLE` / `INDIVIDUAL_IDV_STALE`, audited `INDIVIDUAL_IDV_NOT_PERFORMED`, nothing written. A MATCH is PENDING_REVIEW; non-match / NO_RECORD is NO_MATCH; a hub outage is 502. |
| Verify / reject | `POST …/idv/{checkId}/verify\|reject {reason}` | `individual-idv-verify`, person only, never the recorder or requester (403), only the latest performed check while PENDING_REVIEW and the identity unchanged (409 `INDIVIDUAL_IDV_STALE`). VERIFIED is valid until min(verified + validForDays, ID expiry). Derived state on every read: VERIFIED · PENDING · REJECTED · NO_MATCH · EXPIRED · STALE · NONE. |
| Per-person eligibility | helix-common `EligibilityPolicySchema` (`applies`, `minPersons`, closed `PERSON_FACTS`), `EligibilityEvaluator` (persons overload); origination `EligibilityService` | A rule can apply to `UBO` / `GUARANTOR` / `KEY_PERSON` / `ANY_PERSON`; each person is one result carrying `subject {individualRef, role}`. A policy without person rules is byte-identical to before. The 3-argument `evaluate` reads person rules NOT_EVALUATED. Missing evidence is NOT_EVALUATED (INCOMPLETE, routing blocked), never a decline. |
| Facts door (SERVICE-only) | `GET /counterparty/api/individuals/eligibility-facts` | Derived facts only (whole-year ages, ID booleans, nationality, `idvVerified`, UBO share) — no name, ID or date of birth. Callers: principal kind SERVICE and on `helix.counterparty.individuals.facts-callers` (default `system.origination-service`); everyone else 403. Origination reads it on its existing client, strictly (502 on an outage), only when a matching policy has a person rule. |
| API-client fence | helix-auth `ApiClientScopes.INTERNAL_ONLY` (+ `ClientTokenAndScopesTest`) | `* /counterparty/api/individuals` and `/**` are internal-only; `GET /counterparty/api/counterparties/**` stays grantable. |
| G3 (data protection) | `CounterpartyPersonalData` categories `INDIVIDUALS`, `INDIVIDUAL_IDV_CHECKS`; `DataProtectionSeeds` (retention rules, purposes); `PiiMaskingPolicy.defaults()` + `frontend/src/pii.ts` (CPR, DATE_OF_BIRTH, NATIONALITY); BH-CBB `data-protection.json`; hub identifier kind `INDIVIDUAL_REF` | Export shows the masked ID, never the clear one; anonymise blanks the encrypted columns and nulls the match index / fingerprint so the person can never match again; eligible only when no linked counterparty is live; the retention clock runs from the last relationship's end. |
| UI | `frontend/src/pages/IndividualsPanel.tsx` (People tab on Counterparties), `api.ts` `individuals`, `Masters.tsx` row, `EligibilityCard` Person column | Linked-people table (masked ID, nationality / DOB masked by policy, UBO share with DeterministicBadge or Not stated, ID&V status chip); Register and Link-existing forms (a 409 duplicate offers Link); End role with a reason; ID&V history with manual upload (integrity state shown), online check (only when mapped; quotes the hub's refusal) and Verify / Reject GateButtons showing the SoD reason first. |
| Docs | `docs/INDIVIDUALS.md` (new); `docs/DEPLOYMENT-HA-DR.md` §4 three rows | What is stored / encrypted / matched, who may do what, the facts door, the policy master, G3, what a bank must supply. |
| Suites | `scripts/e2e_individuals.py` (registered directly after `e2e_bahrain_pack`); `frontend/e2e/individuals_ui.mjs` | See §4. |

## 2. Commits

| Commit | What |
|---|---|
| `60597fe` | helix-common + helix-auth groundwork (references, prefixes, ProtectedActions, BlindIndex, schemas, evaluator, PII defaults, INTERNAL_ONLY) |
| `87f9763` | Register, roles, ID&V, facts door, policy master + seeder, migrations, G3 categories, origination facts read |
| `d0a868e` | `e2e_individuals`, registered after `e2e_bahrain_pack`; DSR identifier `INDIVIDUAL_REF` |
| `4b0f9b9` | People tab, `individuals` api namespace, Masters row, EligibilityCard Person column |
| `8863cf2` | `individuals_ui` browser suite |
| `92a0680` | `docs/INDIVIDUALS.md` and the three HA-DR rows |
| `fb15770` | Fixes for the independent review's confirmed findings (§5) |
| (this file) | Hand-off |

## 3. Migrations

| Service | SQLite | PostgreSQL twin |
|---|---|---|
| counterparty-service | `V109.240__p_individuals.sql` | `V109.240__p_individuals.sql` (same version and description) |

Three tables, the unique reference index, the identity unique index, the partial unique "one active role" index
(`WHERE ended_at IS NULL`) and lookup indexes, on both lines. No other service has a migration (masters are rows;
eligibility inputs are already JSON). `check_migration_parity.py`: OK.

## 4. Verification

All on JDK 21 with `-Dmaven.compiler.release=21` on the command line only (no pom change).

| Step | Result |
|---|---|
| 1. `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | BUILD SUCCESS on the final code (`fb15770`); deployed helix-common checked in origination's fat jar (`EligibilityEvaluator` carries the B2 fix) |
| `mvn -pl helix-auth test` | 14 tests, 0 failures (`ClientTokenAndScopesTest` 7: `GET /counterparty/api/individuals/**` refused, `GET /counterparty/api/counterparties/**` grantable) |
| 2. Fresh `HELIX_DATA_DIR`, `run-all.sh`, full `run_regression.py` **on the final build** (report `regression-reports/20261222T125115.md`) | **204 suites, 15 410 assertions, 0 assertion failures.** 203 suites exit 0. `e2e_individuals` **83 passed, 0 failed**. One suite, `e2e_lifecycle_hardening_workflow`, crashed mid-run (a `None` read from one of the private workflow stacks it boots; 5 checks passed, 0 failed before the crash). Re-run alone on the same stack, twice: **230 passed, 0 failed** both times. It touches no lane-d code; recorded as an intermittent harness failure. |
| Earlier full run on the pre-review build (fresh data dir; report kept out of the repo) | 204 suites. 202 green. `e2e_auto_movement` 68/1 (the sweep's move count read 0 while the following checks showed the moves done — a scheduled sweep got there first); re-run alone twice: 69/0 both times, and 69/0 again in the final run. `e2e_individuals` 81/2: that run picked up the edited suite while still running the unfixed services, so the two NEW checks for review findings B2 and B4 failed exactly as they should — evidence they are not vacuous. |
| Affected suites on the final build (same stack, before the final full run) | `e2e_individuals` 82/0 · `e2e_eligibility` 29/0 · `e2e_data_protection` 64/0 · `e2e_auto_decisioning` 77/0 · `e2e_bahrain_pack` 47/0 (`e2e_individuals` counted 83/0 in the final full run; the one-check difference is the at-rest encryption check, which the standalone re-run SKIPPED (and said so) because it was started without `HELIX_DATA_DIR` and could not open the live counterparty.db; the full run asserted it) |
| 3. Frontend: `npm ci`, `tsc --noEmit`, `vite build`, `ui-contract-lint --strict` (all source files), every `*:selftest` | all clean: 0 type errors, 0 lint violations; case, work, nomenclature, workbench, lint, screens, session, export selftests ok |
| `browser_smoke.mjs` | exit 0, 0 non-benign console errors |
| `ui_contract_sweep.mjs` (after `contract_fixtures.mjs`) | 2 852 assertions, 0 failed |
| `individuals_ui.mjs` (lane suite) | 12 passed, 0 failed |
| 4. Static guards | `check_migration_parity` OK · `check_http_client_timeouts` OK · `gen_http_client_inventory --check` up to date · `check_pinned_supply_chain` OK · `airgap_check` 18 checks, 0 failed |

Not run: `build_sbom.py --online` (no prompt or dependency changed); the PostgreSQL profile suite (not required by the
brief; the twin migration is checked by `check_migration_parity`).

## 5. Independent review

One Workflow (run `wf_b62a56df-522`): a backend reviewer and a frontend reviewer who did not write the code, each
followed by an adversarial verifier told to refute every finding.

| # | Lens | Finding | Verdict | Fix |
|---|---|---|---|---|
| B1 | backend | The retention clock ran from the person's registration, so a person still guaranteeing a long-lived company could fall due | CONFIRMED | Both clocks are now the latest of the row's own time, every linked counterparty's last activity, and every role's end |
| B2 | backend | The eligibility fingerprint ignored WHO holds a role, so linking a person whose facts are absent left an override current | CONFIRMED | Inputs gain `persons.<role>` (only for policies with person rules); shortfall rows carry `subject {individualRef: null, role}` |
| B3 | backend | A correction locked and wrote from fields read before the lock, so a concurrent correction could be lost | CONFIRMED | Re-read inside the transaction under the lock; recomputed identity; 409 `INDIVIDUAL_CHANGED` if the lock key moved |
| B4 | backend | A guarantor's `applicationRef` in another letter case opened a second active role on the same deal | CONFIRMED | Stored in the book's own spelling; the e2e asserts the case variant is 409 |
| B5 | backend | A hub NOT_STATED answer surfaced as 502 | REFUTED | An unusable hub answer is an outage-class refusal; 502 is the brief's rule |
| U1 | frontend | The e2e's SoD assertions were vacuous: the recorder lacked the verify role, so the 403 came from the role gate | CONFIRMED | The recorder / requester is now `compliance.officer` (who holds the role); their verify is 403 naming SoD; `credit.ops` verifies |
| U2 | frontend | The duplicate-registration parser failed for ID labels containing "I" (Emirates ID, PAN) | CONFIRMED | Non-greedy match on the `IND-<8>` reference |
| U3 | frontend | A shortfall row read "The deal" and hid why | CONFIRMED | Shows the role and the server's reason |
| U4 | frontend | "Value read" showed a person's nationality unmasked | CONFIRMED | Masked under `PII_MASKING_POLICY` for a reader without an unmasked role |
| U5 | frontend | The decide gates used the newest PENDING row (the server uses the latest PERFORMED check), ignored a STALE identity, and compared names case-sensitively | CONFIRMED | Same rule as the server; STALE disables with its reason; `sameActor` |
| U6 | frontend | The browser suite's restore failed when there was no prior masking record (an empty list is refused), leaving its policy in force | CONFIRMED | With no prior record it proposes, and restores to, the shipped built-in policy |
| U7 | frontend | The attribution test leaned on a fixed stub reference | REFUTED | It exercises exactly the hub's replay rule the brief describes |

Affected suites were re-run on the fixed build (§4).

## 6. Decisions taken (the conservative defaults)

- `onlineMatchNeedsReview` must be true: a registry MATCH is PENDING_REVIEW, never VERIFIED on its own.
- A correction needs a reason; a correction of an identity field makes earlier checks STALE.
- Running the online check also needs `individual-maintain` (on top of the hub's `external-data-fetch`).
- A `designation`, `uboNodeKey` or `applicationRef` sent with the wrong role is 400, never silently ignored.
- A principal whose kind cannot be resolved is refused (403), like a SERVICE / AI kind.
- An invalid or absent identity policy is 409; an outage reading it is 502 and nothing is written.
- A newer PENDING check shadows an older VERIFIED one (state PENDING) until it is decided.
- A hub outage / NOT_STATED is 502 `INDIVIDUAL_IDV_NOT_PERFORMED`, audited, nothing written.
- Two CPRs with the same last three digits under one provider reference are refused 409 `INDIVIDUAL_IDV_UNATTRIBUTABLE`
  (the hub treats the second as a replay and keeps no identifier hash; per the brief the hub was not changed). Once a
  different person's check is current, the second lands normally.
- Erasure eligibility blocks on ANY link to a live counterparty; the retention clock runs from the last relationship's end.
- `INDIVIDUAL_REF` was added to the hub's data-subject identifier kinds. A person's erasure is assessed per service
  (`GET /counterparty/api/data-protection/erasure/assessment?subjectRef=IND-…`), because the hub's ERASURE request is
  keyed by COUNTERPARTY_REF.
- The eligibility fingerprint includes `persons.<role>`; `applicationRef` is stored in the deal book's spelling.
- AADHAAR is not seeded (the law limits storing it). BH is NOT added to `CODE_VALUE/COUNTRY` (see §7).
- ID&V status tones are set locally in the People panel, not added to the shared tone table.
- An absent `minPersons` means 1: a person rule with nobody in its role is NOT_EVALUATED, never a silent pass.

## 7. What was cut, and what week 4 must pick up

Nothing in the brief's build list was cut. Left for week 4 / the integrator:

- **Integrator:** add `BH` to the fresh-install `COUNTRY` list in `MasterSeeder` (lane e's file this week), plus a
  maker-checker COUNTRY version where the list is already installed.
- **Integrator:** a running bank adds the CPR / DATE_OF_BIRTH / NATIONALITY masking kinds, the two categories in the
  KYC_AML and CREDIT_APPRAISAL purposes, and the two retention rules by maker-checker (the seeds are absent-only).
- Regenerate `docs/HTTP-CLIENT-INVENTORY.md` / `sbom/` after the merge (no new client or prompt here; `--check` was clean).
- Per-person screening; a person's exposure across counterparties; absorbing the profile's `keyPersons` /
  `shareholding` and origination's `DealParticipant` GUARANTOR rows; gating KYC sign-off on people's ID&V;
  `FIELD_POLICY` for the person form; ID-expiry reminder sweeps; lane a's intake creating persons; person erasure
  through the hub.

## 8. Open questions for the owner (answer-changing only)

1. May a registry MATCH verify a person on its own (a maker-checker policy change), or must a person always decide?
2. Is "at least one person in the role" (`minPersons` default 1) the right default, or should an absent role pass?
3. Should the hub keep a keyed identifier hash so two people with the same CPR tail can be told apart under one provider reference?
4. Should the items left outside the data-protection catalog (person facts pinned in `eligibility_assessments`, ID
   document images in the DMS, the eKYC answers on the hub's records and call log) be declared, and legal holds be
   placeable on a person rather than only a counterparty?
5. AADHAAR: may it be stored at all, and if so under what masking?

## 9. Proposed CLAUDE.md text

> - **An individual is one encrypted record per identity, read only by people, and its facts leave only derived**
>   (Theme P, counterparty `individual/`, V109.240). Name, ID, nationality, date of birth and expiry are encrypted
>   (`EncryptedStringConverter`); the ID is matched only by helix-common `BlindIndex` (HMAC under a derived key) and
>   shown masked — the clear ID is never returned, logged, audited or used as a lock key, and leaves only as the eKYC
>   request's identifier. `KeyedLock("individual-identity" | "individual-role" | "individual-idv")` first, with a unique
>   index on both lines. Every read and write is a named PERSON (`individual-maintain`; `individual-idv-verify` decides
>   a check, never its recorder or requester, only the latest performed check, only while the identity is unchanged).
>   The governed `INDIVIDUAL_IDENTITY_POLICY` holds ID types and online mappings (`onlineMatchNeedsReview` true). An
>   online check counts only when the hub LANDED a record for THIS call (else 409 `INDIVIDUAL_IDV_UNATTRIBUTABLE`).
>   Eligibility person rules (`applies`, `minPersons`, closed `PERSON_FACTS`) read the SERVICE-only
>   `GET /counterparty/api/individuals/eligibility-facts` (callers `helix.counterparty.individuals.facts-callers`; on
>   `ApiClientScopes.INTERNAL_ONLY`); missing evidence is NOT_EVALUATED, never a decline; a policy without person rules
>   is byte-identical. A NEW door exposing derived personal facts is SERVICE-only and on INTERNAL_ONLY, and a NEW
>   personal column is declared in `CounterpartyPersonalData` and masked by `PII_MASKING_POLICY`.
>   `e2e_individuals`, `individuals_ui`.

---

- ASSUMPTIONS: the shared stack's seeded actors (`compliance.officer`, `credit.ops`, `rm.user`, `analyst.user`,
  `credit.officer`) hold the roles `MasterSeeder` gives them; the eKYC provider is the contract stub only.
- UNVERIFIED ITEMS: the PostgreSQL twin migration has been checked for parity but not applied to a live PostgreSQL cluster; no real eKYC provider was reachable (the contract stub stands in).
- OPEN QUESTIONS: §8.
