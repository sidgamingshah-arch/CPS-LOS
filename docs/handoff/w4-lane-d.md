# Week 4, lane d hand-off: people across the lifecycle (Theme P at full depth)

Branch `claude/bdb-w4-d-individuals`, cut from `f1cd787`. No pull request was opened and nothing was merged.

**Last tier reached: P2 (should), complete and verified.** P3 (cut first) was not built; it stands as written follow-ups
in §7.

A worked example, in plain terms: a Bahrain company's owner is named in three places before anyone registers them: the
borrower profile lists them as a director, the UBO graph has a PERSON node for them and a deal lists them as guarantor.
The People tab now shows these as **people named elsewhere**. A named RM registers the owner once and links them from
that list. The candidate is never turned into a person automatically. If the bank switches the **KYC sign-off people
gate** on for BH-CBB, the counterparty cannot be signed off until that owner reads VERIFIED (and, if asked, screened
clear). The owner can be **screened** on their own through the external data hub; the hub sends the name and nationality,
never the date of birth. Thirty days before the owner's CPR expires, the RM gets an **ID-expiry reminder**. A credit
officer can read the owner's **connected exposure**: what they guarantee and what their companies owe, per group and in
one currency with a basis, never added across groups.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| KYC sign-off people gate (P1a) | counterparty `individual/IndividualKycGate`; `CounterpartyService.verifyKyc` (one optional `ObjectProvider` field, one call, the audit detail edited in place); helix-common `IndividualIdentityPolicySchema.kycSignOffGate`; config `IndividualIdentityPolicyValidator` | An optional `kycSignOffGate` list in `INDIVIDUAL_IDENTITY_POLICY` (per jurisdiction: `appliesTo` ALL / NEW_COUNTERPARTIES, `effectiveFrom`, `roles`, `requireUboCoverage`, P2's `requireScreening`). **Shipped absent (OFF)** and `seed()` is byte-identical. In force, every person with an active role in `roles` must read VERIFIED, and every PERSON UBO node must be linked. Otherwise the result is 409 `KYC_PEOPLE_NOT_VERIFIED` with one sentence naming references, roles and states, never a name or an ID. The policy is not read at all for a counterparty without people (byte-identical, outage included). For one with people, an unreadable policy is 502 `KYC_PEOPLE_GATE_UNAVAILABLE` (fail closed, owner question 1). On a pass the `KYC_VERIFIED` detail gains `peopleGate`. |
| Readiness read | `GET /counterparty/api/individuals/kyc-readiness?counterpartyId=`; UI `KycPeopleReadiness.tsx` | The gate's own verdict (`gate`, `persons[]`, `uboNodes[]`, `blocked`, `reasons`), for `individual-maintain` / `individual-idv-verify` holders. The "Sign off CDD / Verify KYC" GateButton shows the people reason before the click. Any failed read except a 403 is a reason; the server's 409 stays the gate of record. |
| Absorption of people named elsewhere (P1b) | `IndividualAbsorptionService`, `IndividualAbsorption` (V109.300); `GET …/individuals/candidates`, `POST …/candidates/absorb|dismiss|reopen`; UI `IndividualCandidates.tsx` | The sources are profile key persons, PROMOTER shareholders, PERSON UBO nodes, and deal guarantors whose `externalRef` is not a counterparty. Each source is READ or NOT_STATED with its reason. Absorb LINKS an already-registered person through the ordinary link rule: it never registers a person and never edits a source. All remote reads run before the locked transaction (review D1). Dismiss and reopen need a reason, kept encrypted. 20 parallel absorbs give 1 + 19 × 409. |
| FIELD_POLICY INDIVIDUAL (P1c) | `MasterSeeder` / `IndividualsSeeder`; register door `FieldPolicyService.enforceRecord`; `field-policy.ts`; register form `PolicyField` | Seeded with its seven fields and no rule. Governs registration only. The three schema-required identity fields are never hidden. |
| BH in COUNTRY + the running-bank procedure (P1d) | `MasterSeeder` (`v("BH", "Bahrain"),` after QA); docs/INDIVIDUALS.md §11 | Fresh installs list BH after QA. A running bank follows the maker-checker procedure in §11; no seeder overwrites an installed record. |
| Per-person screening (P2a) | `IndividualScreeningService`, `IndividualScreening` (V109.301, plus `screening_hits.external_record_id`); `GET/POST …/individuals/{ref}/screening`; seeded `SCREENING_RT_PERSON` domain, **unapproved** stub provider, routing; UI `IndividualScreening.tsx` | Screens one person on ONE counterparty through the policy's governed SCREENING domain: name and nationality as REQUEST identifiers, never the date of birth. The hub is called outside any transaction. A result counts only when it is attributable to this call: LANDED on this actor, counterparty, domain, record and composite masked subject, or REPEATED_CURRENT of the person's own pinned record. Otherwise 409 `INDIVIDUAL_SCREENING_UNATTRIBUTABLE` / `_STALE`, audited NOT_PERFORMED, with nothing written. The derived state is one of NONE / CLEAR / MATCH_OPEN / MATCH_EXIT / DISPOSED / STALE / EXPIRED. The gate's `requireScreening` passes only on CLEAR or DISPOSED. |
| ID-expiry reminders (P2b) | `IndividualIdExpirySweep` (`individual-id-expiry-sweep`, `ScheduledSweepRunner`); policy `idExpiryReminders {daysBefore}` | **OFF as shipped** (NOT_CONFIGURED). The sweep records `INDIVIDUAL_ID_EXPIRING` / `_EXPIRED` lifecycle notices once per person per live counterparty per state, with no applicant leg, no name and no date. A corrected expiry gives a new notice. An unreadable policy fails the run. No status ever moves. |
| A person's connected exposure (P2c) | `IndividualExposureService`, `GET …/individuals/{ref}/exposure`; portfolio SERVICE-only `POST /api/portfolio/exposures/connected` (`ConnectedExposureService`, on `ApiClientScopes.INTERNAL_ONLY`); `ProtectedAction.INDIVIDUAL_EXPOSURE_READ` (RM excluded); UI `IndividualExposureCard.tsx` | GUARANTOR group: the guaranteed application, or the whole book for a relationship guarantee. CONNECTED group: the books of the counterparties the person owns or is a key person of. Each group is the EAD of ACTIVE exposures of record, per currency, then one figure with a basis (`SINGLE_CURRENCY` / `FX_CONVERTED` / `FX_UNAVAILABLE`). The groups are never summed. Portfolio receives references only. Portfolio unreadable is 502 `INDIVIDUAL_EXPOSURE_UNAVAILABLE`. |
| The eKYC pattern as configuration (P2d) | `scripts/e2e_individuals_ekyc_config.py`; docs/INDIVIDUALS.md §10 | A passport online check on an IN-RBI counterparty, built from maker-checker records only: a FACTS domain, two providers in routing order, and a PASSPORT mapping. Fallback works on an outage, and a 4xx stops the chain. **The proof found no CPR-only assumption, so no code changed.** |
| G3 | `CounterpartyPersonalData` (`INDIVIDUAL_ABSORPTIONS`, `INDIVIDUAL_SCREENINGS`), `DataProtectionSeeds`, BH-CBB `data-protection.json` | Both new tables are declared, matched by INDIVIDUAL_REF only, with retention rules and purposes. |
| Docs | `docs/INDIVIDUALS.md` §7–§14; `docs/INTEGRATIONS.md` `#### 2d-P`; `docs/DEPLOYMENT-HA-DR.md` (lock rows, sweep row); `docs/HTTP-CLIENT-INVENTORY.md` (regenerated: `PortfolioClient`) | |
| Suites | `e2e_individuals_lifecycle`, `e2e_individuals_screening`, `e2e_individuals_exposure_expiry`, `e2e_individuals_ekyc_config` (registered after `e2e_individuals_privacy`, in that order); browser `frontend/e2e/individuals_lifecycle_ui.mjs`; stack-free `stackfree_individuals.mjs` sections L, R, S | See §4. |

## 2. Commits

| Commit | What |
|---|---|
| `8874fec` | P1: KYC sign-off people gate, absorption candidates, FIELD_POLICY INDIVIDUAL, BH country |
| `ff55dec` | P1: `e2e_individuals_lifecycle` |
| `c6b1a72` | P1: People tab (readiness card, candidates, FIELD_POLICY on the register form); docs §7–§9, §11 |
| `589fb39` | P2a: per-person screening (V109.301) |
| `bf7a621` | P2b + P2c: ID-expiry reminders, connected exposure, the SERVICE-only portfolio door |
| `e3389de` | P2c: the exposure card |
| `f7f8a7f` | P2d: `e2e_individuals_ekyc_config` |
| `cf7aa93` | docs: INDIVIDUALS §10, §12–14; INTEGRATIONS 2d-P; HA-DR rows; HTTP client inventory |
| `40e9545` | browser checks cover the screening chip and the exposure basis (stack-free S; live exposure basis) |
| `1ea0a4c` | review fixes: remote reads before the locked absorb, readiness policy read outside its transaction, People tab refreshes and honest states (stack-free R) |
| `71f33c1` | review fixes: test honesty (T1–T10) |
| `a87ecca` | INDIVIDUALS §8: the holder's UBO node, remote reads before the lock, an ended absorbed role |
| `828c5ff` | `individuals_lifecycle_ui` waits out the field-policy cache after its restore |
| (last) | this hand-off |

## 3. Migrations (counterparty-service only; both lines, identical version and description)

| Version | SQLite `db/migration/` | PostgreSQL `db/migration-postgres/` |
|---|---|---|
| `V109.300__p_people_absorption.sql` | `individual_absorptions` (append-only) + index `(counterparty_id, source_kind, source_key)` | twin (`text`, `bigint`, `timestamptz`, `NULLS FIRST`) |
| `V109.301__p_people_screening.sql` | `individual_screenings` + index `(individual_id, counterparty_id)`; `ALTER TABLE screening_hits ADD COLUMN external_record_id` (nullable) + index | twin |

The floor was `V109.240` on both lines. Both versions sit inside the lane block (300–309). `check_migration_parity.py`
passes.

**Over populated rows (V109.301 touches `screening_hits`).** I ran a scratch proof that is not committed: it depends on
a worktree build of the cut. The week-4-cut counterparty-service jar (`f1cd787`) booted on a private data dir and an
OS-assigned port, and populated 3 counterparties with 8 screening hits through the API: runs, a disposition and
connector ingests. That jar was stopped, and this branch's jar booted over the same file. Result: **20 passed, 0
failed.**
- Both migrations were recorded successful.
- Every pre-existing hit kept its id and was byte-identical in every column it had.
- `external_record_id` was NULL on every one of them.
- The indexes survived, and the new one was added.
- The API's screening read was unchanged per counterparty.
- The candidates read answered 200 on the migrated file.

## 4. Verification

All runs used this container's JDK 21, with `-Dmaven.compiler.release=21` on the command line only.

1. **Build.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package` succeeded, both before and after the review
   fixes. helix-auth unit tests (`mvn -pl helix-auth test`): 14 run, 0 failures (`ClientTokenAndScopesTest` 7,
   `SessionTokenTest` 7).
2. **Full regression.**
   - **Run 1** (fresh `HELIX_DATA_DIR`, jars at `cf7aa93`, before the review fixes): 218 suites, **16,970 passed, 0
     failed**, Overall PASS. The suite scripts were edited while this run was going, so the lane's own suites in it ran
     partly edited.
   - **Run 2** (FRESH `HELIX_DATA_DIR`, jars rebuilt `clean` with every review fix): 218 suites, **16,970 passed, 0 failed**, Overall PASS, 2,874 s (report SHA `828c5ff`). Every lane-d suite green: `e2e_individuals` 84, `e2e_individuals_privacy` 117, `e2e_individuals_lifecycle` 125, `e2e_individuals_screening` 58, `e2e_individuals_exposure_expiry` 47, `e2e_individuals_ekyc_config` 25, all 0 failed.
   - Lane suites on the fixed build, before run 2: `e2e_individuals_lifecycle` 125 / 0, `e2e_individuals_screening`
     58 / 0, `e2e_individuals_exposure_expiry` 47 / 0, `e2e_individuals_ekyc_config` 25 / 0.
   - The week-3 head ran 214 suites with 16,714 passed. This branch adds the four suites above.
3. **Frontend.**
   - `npm ci`, `npx tsc --noEmit -p .`, `npx vite build`: OK.
   - `ui-contract-lint --strict`: 0 violations in 206 files.
   - Every `*:selftest` passed: case 268, work 110, nomenclature 14, workbench 139, lint 194, screens 18, session 66,
     export 27, i18n 210, rtl 0 failures.
   - Against the live stack on `npm run dev`:
     - `individuals_lifecycle_ui` 16 / 0;
     - `individuals_ui` (week 3) 26 / 0. It failed once when run directly after `individuals_lifecycle_ui`: the field
       policy was still cached. Fixed by waiting out the cache after the restore, then re-run green in that order;
     - `browser_smoke` 46 / 0;
     - `ui_contract_sweep` (after `contract_fixtures`): 89 routes, 2,914 assertions, 0 failed.
   - Stack-free: `stackfree_individuals` 31 / 0 (minimum raised to 24).
4. **Static guards.** `check_migration_parity` OK. `check_http_client_timeouts` OK. `check_pinned_supply_chain` OK.
   `airgap_check` 19 checks, 0 failed. `gen_http_client_inventory --check` up to date. The SBOM was not regenerated:
   no prompt-site file in `sbom/helix-ai-bom.json` and no frontend dependency changed (checked against the diff).
5. **Not run.** Nothing in the list above was skipped. `scripts/e2e_postgres_profile.py` belongs to lane e and was not
   run. The PostgreSQL twins are covered by the parity check only.

## 5. Independent review

I ran a Workflow with three reviewers who did not write the code (backend, frontend and test honesty). Each reviewer was
followed by an adversarial verifier that tried to refute every finding.

| # | Lens | Finding | Verdict | Fix |
|---|---|---|---|---|
| D1 | backend | Absorb made origination / config HTTP calls inside its locked write transaction (pool-1 SQLite stall; PostgreSQL pool exhaustion under parallel absorbs) | CONFIRMED | Guarantors read strictly and the link planned (PERSON_TYPE, deal book) BEFORE the transaction; only local reads inside; dismiss / reopen likewise |
| D2 | backend | The readiness GET read the policy over HTTP inside its read transaction | CONFIRMED (low) | Policy read before the transaction (`PolicyRead`); the sign-off path keeps its existing single transaction (verifyKyc was already transactional with a config read) |
| D3 | backend | An ended absorbed role leaves the candidate LINKED with no path back | REFUTED (documented: re-link through the ordinary link door) | Documented in INDIVIDUALS §8 |
| F1 | frontend | A PROMOTER holder could not be absorbed as UBO: no node sent | CONFIRMED (high) | The absorb form asks for the UBO graph node; stack-free R proves it |
| F2 | frontend | Ending a role did not refresh the people readiness | CONFIRMED | `reload: changed` |
| F3 | frontend | KYC-tab screening / disposition did not refresh the readiness | CONFIRMED | `reloadCore` invalidates it |
| F4 | frontend | An unread policy showed "screening is not configured" | CONFIRMED | Loading shows nothing; an error is a DegradedNotice; stack-free R proves it |
| F5 | frontend | Non-502 readiness failures (409 invalid policy, 503) gave the sign-off button no reason | CONFIRMED | Any non-403 failure is a reason |
| F6 | frontend | Exposure table sort value `?? 0` | REFUTED (a minimal table: no export) | — |
| F7 | frontend | The candidates list was not refreshed after an ordinary link | CONFIRMED (low) | The panel bumps a read counter |
| T1 | tests | The profile snapshot read keys at the wrong level (always None) | CONFIRMED (high) | Reads under `profile` and adds a non-vacuity check |
| T2 | tests | "Unapproved → 409" passed on the no-endpoint refusal | CONFIRMED (high) | Points the provider at the stub, still unapproved, and asserts the approval wording |
| T3 | tests | No check that screening leaves the master / KYC status alone | CONFIRMED | Full master compared before the first and after the last screening |
| T4 | tests | Hits and call rows were not in the clear-value sweep; the eKYC suite never read call rows | CONFIRMED | Both swept |
| T5 | tests | The individuals row count SKIPped (or read a stale file) | PLAUSIBLE | FAILs unless the file is the live store, which must hold this run's counterparty |
| T6 | tests | A failed master restore in the browser suite was only a WARN | CONFIRMED | FAIL, read back |
| T7 | tests | Leftover pending COUNTRY version; suite-only domain / routing left ACTIVE | CONFIRMED (low) | The pending version is rejected. The master engine has no retire, so the domain stays under ONE fixed key and its providers are read back unapproved with no endpoint (see §7) |
| T8 | tests | No raw-JSON check; the clear-ID grep covered `.content` only | CONFIRMED (low) | Raw-JSON walk and a whole-document grep |
| T9 | tests | Limits not snapshotted; the private FAILED sweep ran with reminders OFF | CONFIRMED (low) | Limits view snapshotted; reminders ON for that run, plus a positive control |
| T10 | tests | "CPR check still answers" only compared the policy payload | CONFIRMED (low) | Renamed to what it checks; e2e_individuals drives the CPR check itself |

After the fixes I re-ran every affected suite and browser check green (§4), followed by the full run 2.

## 6. Decisions taken (the most conservative option; each is also an open question)

These are the brief's 14 decisions, all kept:
1. The gate is OFF as shipped.
2. Fail closed only for counterparties with people.
3. The gate counts only VERIFIED.
4. Absorption never creates a person or edits a source, and never matches by name.
5. A shareholder is offered only when PROMOTER; a guarantor only when it is not a counterparty.
6. FIELD_POLICY governs registration only.
7. Screening sends name and nationality only, for one counterparty.
8. A hub DUPLICATE counts only as THIS person's own current record.
9. `SCREENING_RT_PERSON` ships with an unapproved stub.
10. Expiry reminders are OFF, use one threshold, have no applicant leg and carry no name or date.
11. Exposure has its own action with the RM excluded; the groups are never summed; EAD of ACTIVE exposures; portfolio
    receives references only.
12. Channel persons are cut.
13. BH goes after QA, and a running bank follows the procedure.
14. The new tables are declared and matched by INDIVIDUAL_REF; `screening_hits` is not declared.

Taken in this session:
15. **The KYC sign-off keeps its policy read inside its existing transaction** (review D2, sign-off side). verifyKyc
    was already one `@Transactional` with a config read. Only the readiness GET moved its read outside.
16. **An absorbed guarantor is checked against a strict read made just before the lock**, not inside it (review D1).
    The brief asked for the re-read inside one transaction. A guarantor removed from origination between that read and
    the commit can still be absorbed in that window. The link door had the same window in week 3.
17. **An ended absorbed role does not reopen its candidate.** The person is linked again through the ordinary link door
    (review D3, refuted, documented).

## 7. What was cut, and what must follow

**P3 (cut first), not built.** No endpoint, class, policy key or suite was added for either item.
- **Channel persons.**
  - Scope: a new `helix.intake/2` envelope (`/1` stays closed and unchanged) may carry `persons[{role, fullName}]`,
    never an ID or a date of birth. Each becomes a `CHANNEL_INTAKE` absorption candidate on the counterparty, absorbed
    only by a bank person through P1b. A channel creates no `individuals` row and sees no person state.
  - Anchors: origination `intake/` envelope parser; counterparty `ChannelIntakeService`;
    `IndividualAbsorptionService.allowedRoles` / `localSources` (a fifth source kind); docs/INTEGRATIONS.md §2e.
  - Acceptance: a `/2` envelope with persons gives candidates and no person row. `/1` is byte-identical. A person
    field holding an ID / DOB shape is 400 and not echoed. The channel's status read carries no person key. Absorb
    needs a bank person (a channel principal 403).
- **Sanctioned limits beside the booked exposure.**
  - Scope: the exposure card adds limit-service's `GET /api/limits/view?cif=` sanctioned amounts per counterparty, as
    a third, separately stated figure in its own currency with a basis, never added to EAD.
  - Anchors: `IndividualExposureService` (a strict limits read); `IndividualExposureCard.tsx`;
    `e2e_individuals_exposure_expiry` §1.
  - Acceptance: a sanctioned figure equal to limit-service's view; limit-service down 502 (or NOT_STATED, owner's
    call); never summed with EAD; limits byte-identical.

**Follow-up for the integrator.**
- **Master retire.** The suite-only `EXTERNAL_DATA_DOMAIN` `SUITE_PASSPORT_EKYC` and its routing stay ACTIVE after
  `e2e_individuals_ekyc_config` (one fixed key, re-used each run). The master engine has no retire or deactivate, and
  the providers are read back unapproved with no endpoint, so the domain can call nothing. A governed retire is a
  config-service change outside this lane.
- **Smoke section.** Per the common brief, no smoke section was added. A people-gate section in `e2e_smoke` after the
  merge is optional: the gate ships OFF.

## 8. Open questions for the owner (answer-changing only)

1. Gate outage: is fail closed for counterparties with people right, or should sign-off stay fail-open like
   `BORROWER_PROFILE_POLICY`?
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
13. (Decision 16) Is the short window between the strict guarantor read and the locked absorb acceptable, or must the
    absorb re-read origination under a `ClusterLock`?

Week-3 open questions: each one is treated as the brief says (`w4-brief-d.md`, "Week-3 open questions"). None was
reversed.

## 9. Proposed CLAUDE.md text

Append to the **individuals** bullet (after "`e2e_individuals`, `e2e_individuals_privacy`, `individuals_ui`."):

> **People across the lifecycle** (Theme P week 4, counterparty V109.300 / V109.301). The KYC sign-off people gate is the
> policy's optional `kycSignOffGate` (shipped absent = OFF; `IndividualKycGate` is the one rule behind the sign-off and
> `GET …/individuals/kyc-readiness`): in force, every person with an active gated role reads VERIFIED (and, with
> `requireScreening`, CLEAR or DISPOSED) and every PERSON UBO node is linked, else 409 `KYC_PEOPLE_NOT_VERIFIED` naming
> references and states only; the policy is not read for a counterparty without people, and is fail closed (502) for
> one with people. People named elsewhere (profile key persons, PROMOTER holders, PERSON UBO nodes, non-counterparty deal
> guarantors) are absorption CANDIDATES: a named person links an already-registered individual through the ordinary link
> rule, never a new person, never an edit to the source; remote reads run before the locked transaction. Per-person
> screening goes only through the policy's SCREENING domain (name + nationality, never the date of birth), counts only
> when attributable to the call and only for the counterparty asked. ID-expiry reminders (`idExpiryReminders`, OFF as
> shipped) are lifecycle notices with no applicant leg, name or date. A person's connected exposure is EAD of ACTIVE
> exposures per group (GUARANTOR / CONNECTED), one currency with a basis, never summed, read from portfolio's SERVICE-only
> `POST /api/portfolio/exposures/connected` (on INTERNAL_ONLY). A new eKYC ID type is configuration (domain + providers +
> routing + mapping), not code. `e2e_individuals_lifecycle`, `e2e_individuals_screening`,
> `e2e_individuals_exposure_expiry`, `e2e_individuals_ekyc_config`, `individuals_lifecycle_ui`.
