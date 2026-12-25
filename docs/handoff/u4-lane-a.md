# U4 lane a — the charge filing outbox (handoff)

Branch `claude/ubi-u4-a-charge-filing`, cut `0e5bdbc1c06049d3b3d9c59c5b2ce07e77fe12e0` (`product/base`). Brief:
`docs/handoff/u4-brief-a.md` with `docs/handoff/u4-brief-common.md`.

A charge the bank holds over a deal's collateral is prepared by a person, approved by a different person, and posted
by decision-service's outbox to an approved registry endpoint (the central registry of security interests, or the
companies registry) on a new FILING egress channel, on the Theme Q core-banking outbox pattern. The statutory window
is a governed rule. Delivery is OFF as shipped: no endpoint and no rule is seeded.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. FILING egress channel | helix-common `llm/LlmEgressPolicy.java`; config `LlmEgressAllowlistValidator` (javadoc) | `Channel.FILING`; boot list `helix.llm.egress.filing-allowed-hosts` = `HELIX_FILING_EGRESS_ALLOWED_HOSTS` (loopback by default); an `LLM_EGRESS_ALLOWLIST` record naming `FILING` opens a host; DATA / CBS never do |
| 2. The two masters | helix-common `filing/FilingEndpointPolicy`, `ChargeFilingRulePolicy`, `FilingRules`; config `MasterController.gate()` | closed schemas run at submit, bulk and approval and again by every reader; SYNC and CREATION only (`FILING_ACK_MODE_NOT_BUILT`, `FILING_KIND_NOT_BUILT`); no credential field; one global record per code (`requireGlobal` written, wiring is the integrator's, §9) |
| 3. The tables | decision `V99.8.520__u4a_charge_filings.sql` (both lines) | `charge_filings`, `charge_filing_attempts`; `uq_charge_filing_reference`, `uq_charge_filing_live` (the live key), due / application / attempt indexes |
| 4. Authorities | helix-common `rbac/ProtectedAction` | `charge-filing-prepare` (CAD_OPS, CREDIT_OPS), `charge-filing-approve` (CAD_HEAD, CREDIT_ADMIN, LEGAL), `charge-filing-operate` (CAD_OPS, CAD_HEAD, CREDIT_ADMIN) |
| 5. Prepare / approve / reject / withdraw / requeue | decision `filing/ChargeFilingService`, `ChargeFilingController` (`/api/charge-filings`) | person-only, X-Actor 400, maker ≠ checker by `ActorIdentity.same` (403 `forbiddenAutonomy`), reasons required; the binding approval and an open CAD case; strict reads (502, nothing written); payload in the DMS pinned by sha256; the facts fingerprint re-checked at approval (`CHARGE_FILING_INPUTS_MOVED`); one live filing per charge (`KeyedLock("charge-filing", …)` + `uq_charge_filing_live`) |
| 6. The outbox and sweep | decision `filing/ChargeFilingOutbox`, `ChargeFilingSweep` (`charge-filing-sweep`, `ScheduledSweepRunner`), `ChargeFilingHttp` (`decision.charge-filing`), `ChargeFilingReads` (`decision.charge-filing-reads`), `FilingEndpointRegistry`, `ChargeFilingRuleReader` | the records read strictly; the endpoint re-resolved on every claim and pinned at the first post; the FILING egress check; `IN_FLIGHT` + lease, no transaction across the post, redirects never followed; the answer stored in the DMS and quarantine-checked before any parse; the mark never overwrites a decided status or an `OUTCOME_UNKNOWN`; late answers kept and surfaced; the status table of `docs/INTEGRATIONS.md` §2f-F |
| 7. The deadline and the work item | `ChargeFilingRuleReader`, the outbox's deadline pass | one rule = `RULE` (due date pinned with key + version), none = `DEADLINE_NOT_GOVERNED` (no item), two = `RULE_AMBIGUOUS` (never the shorter); one `CHARGE_FILING_DUE` item in `cad.queue` (SLA = whole hours to the end of the due date), closed on REGISTERED on behalf of the approver or superseded on behalf of the successor's preparer; OVERDUE noticed once |
| 8. Seeder | config `seed/ChargeFilingSeeder` (`@Order(50)`) | `EMAIL_TEMPLATE` + `NOTIFICATION_ROUTE` for `CHARGE_FILING_FAILED` and `CHARGE_FILING_OVERDUE` (CAD_OPS, CREDIT_ADMIN), absent-only, validated before insert; declared in `config/base-posture/in-force.d/u4-a.json` |
| 9. Catalogue, air gap | `frontend/src/pages/Masters.tsx`, `scripts/check_masters_catalogue.py` (`AUTHORED_ONLY`), `scripts/airgap_check.py` (`EGRESS_FILING`, live enabled `FILING_ENDPOINT` records), `scripts/e2e_airgap_check.py` (pass + plant), `docs/DEPLOYMENT-AIR-GAPPED.md` (row) | the new outbound path in the posture table and the checks |
| 10. The required-filings read (Tier 2) | `GET /decision/api/charge-filings/required/{applicationRef}` | every collateral × every rule that covers it, the latest filing's state or `NOT_PREPARED` |
| 11. The suite and stub | `scripts/e2e_charge_filing.py` (registered after `e2e_cbs_writeback`), `scripts/charge_filing_stub.py` | sections 0–14 of the brief, 87 checks on a private stack in ~130 s |
| 12. Docs | `docs/INTEGRATIONS.md` §2f-F; `docs/HTTP-CLIENT-INVENTORY.md` regenerated | the two keys, both contracts, the status table, the deadline rule, what is never written |

## 2. Commits

```
20c24d7 U4 lane a: FILING egress channel, filing schemas, gate, authorities, seeder, outbox tables
fe793bd U4 lane a: charge filing service, outbox, sweep and doors
de87ea1 U4 lane a: catalogue, airgap checks, base posture and the registry stub
6f55a3b U4 lane a: compare the secured amount by value; the charge filing suite, sections 0-8 (work in progress)
85560b2 U4 lane a: the charge filing suite, sections 0-14, registered after the CBS write-back suite
ba87192 U4 lane a: the integrations section, the regenerated HTTP client inventory, a requeue check
(review fixes, suite tightening and this handoff follow; see `git log 0e5bdbc1..`)
```

## 3. Migrations

- decision `V99.8.520__u4a_charge_filings.sql` on `db/migration/` and its twin on `db/migration-postgres/` (same
  version and description; `check_migration_parity.py` OK). Floor was `V99.8.450`; U3 c's 480s are below it.
- `V99.8.521`–`V99.8.529` unused (lost). origination `V106.520`–`V106.529` reserved and UNUSED (origination is read
  only, D14) — lost.
- New tables only; no rebuild. No borrower-side personal data in either table (D17): references, codes, dates,
  amounts and hashes. The payload and the registry's answers naming the chargor are DMS documents of the deal.

## 4. Verification

**The lane's suite.** `python3 scripts/e2e_charge_filing.py` (private stack on OS-assigned ports, the registry stub
`scripts/charge_filing_stub.py`): **87 passed, 0 failed** in about 130 s, on the final code.

**Related suites** (on the jars before the review fixes, which touched only `filing/`): `e2e_cbs_writeback` 173/0,
`e2e_commodity_murabaha` 102/0, `e2e_connector_hub` 98/0, `e2e_ai_safety_boundary` 63/0, `e2e_airgap_check` 86/0,
`e2e_base_posture --selftest` 26/0.

**Static guards:** `check_migration_parity.py` OK; `check_http_client_timeouts.py` OK;
`gen_http_client_inventory.py --check` up to date; `check_masters_catalogue.py` OK (95 seeded, 4 authored-only,
2 excluded, 109 entries); `airgap_check.py` 24/0; `check_pinned_supply_chain.py` OK; `check_client_content.py`
(hard) 0 hits before every push, the commit messages included.

**Frontend** (only `Masters.tsx` changed): `npm ci`, `tsc`, `vite build`, `ui-contract-lint --strict` on Masters.tsx
(0 violations), and the rtl / i18n / case / workbench / screens / lint selftests all pass.

**Fresh stack** (`HELIX_DATA_DIR` new, `bash scripts/run-all.sh`, clean build): `e2e_base_posture --live` **31/0**
on the untouched stack (reference 31/0).

**Full regression** (`python3 scripts/run_regression.py` on that fresh stack, at `55908b88`, 93 min): **259 suites,
20,882 assertions passed, 0 failed, overall PASS**. `e2e_charge_filing` ran in the regression at 87/0 (122 s).
Against the reference (`a2b8c7a4`: 256 suites, 20,639 passed, 0 failed), the delta is this lane's suite and the
suites the cut added after the reference; no suite failed, so nothing needed a rerun or a comparison on the cut
(`e2e_channel_intake_safeguards` passed first time, 83/0). The stack was stopped afterwards.

**Mutation proofs** (each applied to the code alone, decision rebuilt, the suite run, the file reverted; the tree
clean and the jars rebuilt after). Every one is caught:

| # | Mutation | Result | Caught by |
|---|---|---|---|
| 1 | skip the FILING egress check | 83/4 | 6a–6d |
| 2 | check the CBS channel instead of FILING | 86/1 | 6d |
| 3 | skip `notServedBecause` on the registry's answer | 85/2 | 8e, 9d |
| 5 | a fresh Idempotency-Key per attempt | 54/33 | 6e, 7a–7g and on |
| 6 | drop `ActorIdentity.same` on approve | 20/3, aborted | 4a |
| 7 | a literal 30-day window instead of the rule | 81/6 | 3a, 3e, 12a, 12d, 12e |
| 8 | pick one of two matching rules | 86/1 | 12c |
| 9 | validate the record only at submit (not on read) | 86/1 | 10f |
| 10 | accept a jurisdiction-carrying record | 86/1 | 10g |
| 14 | close the work item on REJECTED_BY_REGISTRY | 85/2 | 8a, 12e |
| 15 | ignore the pinned endpoint code | 86/1 | 10c |

Not run as mutations: 4 and 16 (the late answer across two instances) need the cut Tier 2 section 15; 11 (two
concurrent prepares without the lock) cannot fail on SQLite's single writer and is proved only by the unique index
and the PostgreSQL follow-up; 12 and 13 were judged by reading (the overdue notice dedupe; the mark's
never-overwrite re-read, exercised by 11a/11b).

**Not run, and why**

- The browser suites (`browser_smoke`, `ui_contract_sweep`, `ui_chains`, …): the only UI change is a catalogue
  entry on Masters, covered by the lint and the build; the suites need a Vite dev server and about an hour.
- `e2e_postgres_profile` (~20 min, private PostgreSQL 16): not run in this lane; the twin migration is covered by the
  parity check. Command: `python3 scripts/e2e_postgres_profile.py`.
- Not run (needs approval): none outstanding.


## 5. Independent review

Two reviewers that did not write the code (a backend lens over the decision / helix-common / config diff, and a
test-honesty lens over the suite and stub), each verified by reading the code. No UI was touched beyond one catalogue
entry, so there was no frontend lens (the frontend build, lint and every selftest ran, §4).

**Backend findings and verdicts**

| # | Finding | Verdict | Action |
|---|---|---|---|
| 1 | `requireGlobal` not called for either type in `MasterDataService` | CONFIRMED, by design: those lines are the integrator's (common brief, "Co-edited files") | proposed in §9; the readers refuse a jurisdiction-carrying record meanwhile (`RECORD_AMBIGUOUS` / rule skipped) |
| 2 | the failure notice's dedupe key `<ref>:<status>:<attempts>` repeats after a requeue, so a second failure is never noticed | CONFIRMED | fixed: the key carries the deciding attempt row id; suite 9d |
| 3 | the registry's `filingKey` / `status` text echoed into `lastReason`, the trail and the notice | CONFIRMED | fixed: never echoed (a status is quoted only when it is a short code word) |
| 4 | `registeredOn` one day ahead (a registry in a zone ahead of the server) read as "in the future", retried to FAILED although registered | CONFIRMED | fixed: one day of slack (D18) |
| 5 | a REGISTERED mark between `mirrorTask`'s check and its create leaves the new item open | CONFIRMED (narrow race) | fixed for REGISTERED: re-read under the lock after the create and close the item; the superseded variant stays a follow-up (§7) |
| 6 | an invalid stored record missing `registryKind` / `jurisdictions` holds every filing | CONFIRMED, deliberate (fail closed) | documented; only stale pre-gate data can reach it |
| 7 | `LlmEgressPolicy.check` may refresh its cache over HTTP inside the claim transaction | CONFIRMED, inherited from Theme Q's `CbsDeliveryService` | follow-up for both outboxes (§7) |
| 8 | history growth: superseded filings re-checked each pass; `list()` unpaged, N+1 `latestOfKey` | CONFIRMED (performance) | follow-up (§7) |
| 9 | three `lastReason` writes not cut to the column | CONFIRMED | fixed |
| 10 | an answer whose DMS store failed is not recorded with its real HTTP status | CONFIRMED (nit) | left; the same key and bytes are posted again and the registry de-duplicates |
| 11 | no unique index on `(filing_id, attempt_no)` | CONFIRMED (nit), same as Theme Q | follow-up with the PostgreSQL two-instance proof |

**Test-honesty findings** (all fixed in the suite unless said): 6a's "names the FILING channel" was always true (now
the refused host must be named); 4f could be satisfied by the task's own creation (the successor is now prepared by
the OTHER preparer and the timeline must carry `CHARGE_FILING_SUPERSEDED`); the 4a "preparer" entry was a role refusal
(relabelled; the dual-role holder is the four-eyes proof); 13b passed on a NULL applicant outcome (now must be a
stated no-applicant value, with the reference in the vars); 14a could compare two errors (14a' asserts the baselines
are real reads) and hid a prepare-side write to deal C behind the re-baseline (4c' reads deal C's collaterals before
and after prepare); 1d now names the schema errors; 6b asserts SYSTEM; 8b tells NOREF / BADSTATUS apart; 9b asserts
3 earlier posts, 4 attempt rows and the reset count; 10's `pinned2` is parked so a slow pass cannot re-post it; 12e
asserts ONE overdue notice and the item still open; 13a includes FAILED; 14b includes REJECTED / WITHDRAWN. Not
changed: the planted `WITHDRAWN` status (restored exactly; a real withdrawal needs the RM-of-record path on a spare
deal — follow-up), the planted integrity `REJECTED` for a clean text instrument (no finding exists to disposition;
named here), the exact backoff equality (exact by construction), and the direct config.db plants for states the API
refuses (10d–10g, each named in the suite).

**Co-edited hunks, with their anchor text**

- `LlmEgressPolicy.java`: `FILING` appended to the enum line `public enum Channel { LLM, OCR, SCAN, DATA, CBS, BROKER,
  FILING }`; the FILING initializer + `setFilingHosts` directly after the BROKER initializer; `case FILING ->
  "helix.llm.egress.filing-allowed-hosts";` after `case CBS`.
- `LlmEgressAllowlistValidator.java`: one javadoc item for `FILING`.
- `ProtectedAction.java`: the three entries directly after `CBS_DELIVERY_OPERATE`.
- `MasterController.gate()`: `FilingEndpointPolicy.validate(...)` and `ChargeFilingRulePolicy.validate(...)` directly
  after `CommitteeMeetingPolicy.validate`, before `// Theme M: REPORT_SCHEDULE`.
- `Masters.tsx`: two entries directly after `CHECKLIST_MASTER`.
- `check_masters_catalogue.py`: two lines directly after `AUTHORED_ONLY = {`.
- `run_regression.py`: one line directly after `("e2e_cbs_writeback", …)`, before `("e2e_npa_staging_pack", …)`.
- `airgap_check.py` / `e2e_airgap_check.py` / `DEPLOYMENT-AIR-GAPPED.md`: at the brief's anchors (the docstring line,
  `check_filing_egress`, the live-record loop, `lists.update(...)`; the pass check and plant; the row after
  Core-banking).
- `INTEGRATIONS.md`: `#### 2f-F` directly before `### Wired adapter: Auto-scoring PD calibration → config-service`.

## 6. Decisions taken

D1–D17 of the brief stand as written. Added on the way:

- **D18.** A REGISTERED answer's `registeredOn` may be one day after the server's date (a registry in a zone ahead);
  anything later, or before the creation date, is `UNREADABLE_ANSWER` and retried. (Q7, decided: keep.)
- **D19.** The facts fingerprint compares the secured amount by VALUE (`25000000.00` = `25000000`): the stored
  column comes back at its own scale. The payload states the amount as the preparer entered it.
- **D20.** The chargor's `registrationIdentifier` is counterparty-service's `registrationNo`, else its `cin`.
- **D21.** Approval re-checks the deal's binding approval of record as well as every quoted fact (a decision
  superseded after prepare is 409 `CHARGE_FILING_DECISION_NOT_APPROVED`).
- **D22.** Prepare reads the FILING_ENDPOINT records strictly (502 when unreadable) to state the `filerReference` of
  the one endpoint that would carry the filing; with none, the payload carries no `filerReference`. Known gap: the
  payload's `filerReference` is not re-compared with the pinned endpoint's at the first post (§7).
- **D23.** A record that is invalid or ambiguous but whose stored payload says it covers a filing HOLDS that filing
  (`RECORD_INVALID` / `RECORD_AMBIGUOUS`); it is never routed around to another record.
- **D24.** Coverage states `SUPERSEDED` for a filing that is not the latest of its charge (its deadline is carried by
  the later filing).
- **D25.** The registry's error MESSAGES are never kept on a row; only error codes in the code shape
  (`[A-Z0-9_]{1,60}`). A registry reference must match `[A-Za-z0-9._/:-]{1,200}`.
- **D26.** The ack's `contract` must equal `helix.charge-filing.ack/1`, else `UNREADABLE_ANSWER`.

Outputs that are not byte-identical: none of the existing reads, figures or suites changes. New outputs only.

## 7. What was cut, and what must follow

- **Item 11, the panel (Tier 2)** — cut. Follow-up: `frontend/src/pages/ChargeFilingPanel.tsx` mounted in
  `Perfection.tsx` after the `)}` closing the tab ternary, before `{opening && ref && (`; the `chargeFiling` namespace
  in `api.ts` before `// ---- MOE / mortgage security perfection ----`; the contract of brief item 11; the browser
  suite `frontend/e2e/charge_filing_ui.mjs` (renders on a deal with a filing, the approve button disabled with the SoD
  reason for the preparer, a refusal in plain words, no raw JSON).
- **Item 12, the late answer across two instances (Tier 2)** — cut. Follow-up: suite section 15 as `e2e_cbs_writeback`
  §16 (a second decision JVM on the same file; the last attempt's lease runs out while its post waits; instance 2
  records `OUTCOME_UNKNOWN` and FAILS the row; the late REGISTERED is kept under `lateAnswers`, audited
  `CHARGE_FILING_LATE_ANSWER`, never applied; a person's requeue posts the same key and bytes). It is also the proof
  for mutations 4 and 16 (code-reviewed, not run, §4).
- **Items 13 (asynchronous acknowledgement) and 14 (modification / satisfaction)** — not built; the validator refuses
  `ASYNC`, `MODIFICATION` and `SATISFACTION`, so nothing can be switched on ahead of them.
- **Review follow-ups:** a superseded filing's item created in the same race as finding 5 (close it on behalf of the
  successor's preparer); the egress decision taken before the claim transaction (both outboxes); mark superseded
  filings as not owing an overdue notice and page `list()`; a unique index on `(filing_id, attempt_no)`; re-compare
  the payload's `filerReference` with the pinned endpoint's at the first post (D22).
- **Suite follow-ups:** a real withdrawal through the RM of record instead of the planted status; an instrument that
  produces an integrity finding so the disposition endpoint runs; "two ACTIVE lines of one code" and a
  jurisdiction-carrying submit (400 once §9's `requireGlobal` is wired); PAYLOAD_CHANGED, PAYLOAD_NOT_SERVED,
  HOST_MISMATCH and FILING_KIND_NOT_SUBSCRIBED states; the PostgreSQL two-instance proof in `e2e_postgres_profile`
  (as Theme Q's).
- **Seeder types:** `EMAIL_TEMPLATE` (`CHARGE_FILING_FAILED`, `CHARGE_FILING_OVERDUE`) and `NOTIFICATION_ROUTE`
  (the same two keys). Nothing else is seeded; no `FILING_ENDPOINT`, no `CHARGE_FILING_RULE`.

## 8. Open questions for the owner

Q1–Q6 of the brief stand with their defaults (no rule shipped; calendar days, no fee; the chargor is the deal's
counterparty; REGISTERED perfects nothing; SYNC only; approvers CAD_HEAD / CREDIT_ADMIN / LEGAL). Two more were
raised in this lane and the owner DECIDED both on the recommendation (2026-12-25):

- **Q7, decided: keep one day of slack** on the registry's stated registration date (D18). No time-zone field is
  added to the endpoint record; revisit only if a registry is found that states dates more than a day ahead.
- **Q8, decided: no seed change.** No seeded person holds CAD_HEAD or CREDIT_ADMIN, so in the shipped directory only
  LEGAL can approve a filing. A bank grants CAD_HEAD / CREDIT_ADMIN through ACTOR_ROLE as part of its own set-up.

The `requireGlobal` lines (§9) stay with the integrator, as the brief assigns them; the readers fail closed on a
jurisdiction-carrying record until they are wired.

## 9. Proposed text for the integrator

**CLAUDE.md**, a new bullet directly after "**The core banking system is written to only through the CBS outbox, only
for an approved endpoint, and only on the CBS channel**" (and its sub-bullets):

> - **A charge is filed with a registry only through the charge filing outbox, only for an approved endpoint, and only
>   on the FILING channel** (U4 lane a, decision `filing/`, decision V99.8.520, `docs/INTEGRATIONS.md` §2f-F). Two
>   keys, each maker-checker: an APPROVED, `enabled` `FILING_ENDPOINT` record (helix-common `FilingEndpointPolicy`,
>   closed, ONE global record per code scoped by `jurisdictions`, SYNC and CREATION only, no credential field; run at
>   submit, bulk and approval and on every read) and its exact host on the `FILING` egress channel
>   (`HELIX_FILING_EGRESS_ALLOWED_HOSTS`, or an `LLM_EGRESS_ALLOWLIST` record naming FILING; DATA / CBS never open it).
>   No record ships: delivery is OFF. A person holding `charge-filing-prepare` prepares (binding approval and an open
>   CAD case required; origination, counterparty-service, the rules and the records read strictly, 502 with nothing
>   written; the payload stored in the DMS and pinned by sha256; one live filing per charge under
>   `KeyedLock("charge-filing", …)` + `uq_charge_filing_live`); a DIFFERENT person holding `charge-filing-approve`
>   approves after every quoted fact is re-read (409 `CHARGE_FILING_INPUTS_MOVED`). The `charge-filing-sweep`
>   re-resolves the endpoint on every claim and pins it at the first post, writes the attempt `IN_FLIGHT` with a
>   lease, posts with no transaction open (same `Idempotency-Key` = the reference every time, redirects never
>   followed), stores the answer in the DMS before parsing it, never overwrites a decided status or an
>   `OUTCOME_UNKNOWN`, and keeps late answers surfaced, never applied; REFUSED / FAILED / ANSWER_QUARANTINED go back
>   only by a person's requeue (`charge-filing-operate`). The window is a governed `CHARGE_FILING_RULE` (one rule
>   `RULE`, none `DEADLINE_NOT_GOVERNED`, two `RULE_AMBIGUOUS`, never the shorter); a governed due date opens one
>   `CHARGE_FILING_DUE` item in `cad.queue` that follows the charge, not the filing. No rule ships. Nothing here
>   writes a collateral, perfection step, CAD item, decision, limit or figure of record, and REGISTERED perfects
>   nothing (`e2e_charge_filing`).

**`requireGlobal`**, in `config-service/.../service/MasterDataService.java`, after U3 d's `AaConsentPolicy` line
(itself after `CommitteeMeetingPolicy.requireGlobal`), in both `submit` (and bulk) and `approve`:

```java
        com.helix.common.filing.FilingEndpointPolicy.requireGlobal(masterType, recordKey, jurisdiction);
        com.helix.common.filing.ChargeFilingRulePolicy.requireGlobal(masterType, recordKey, jurisdiction);
```
```java
        com.helix.common.filing.FilingEndpointPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
        com.helix.common.filing.ChargeFilingRulePolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
```
Suite case to add with them: `e2e_charge_filing` section 1 submits each type with `jurisdiction: "IN-RBI"` → 400.

**`docs/DEPLOYMENT-HA-DR.md` §4** (invariants), a row after the CBS delivery row:

> | one live charge filing per (deal, collateral, registry kind, filing kind); a filing claimed and marked once (U4 lane a) | decision `ChargeFilingService` / `ChargeFilingOutbox` | `KeyedLock` `charge-filing` on the live key (prepare) and on the filing's lock key (approve, reject, withdraw, requeue, claim, mark, the closer, overdue) as the first statement of each transaction + `uq_charge_filing_live` (decision V99.8.520, both lines); the post runs with no transaction open behind a lease (`nextAttemptAt` = timeout + 60 s), its attempt row `IN_FLIGHT` and closed `OUTCOME_UNKNOWN` by the first claim after the lease; the mark never overwrites a status set meanwhile nor an `OUTCOME_UNKNOWN`; the sweep under `ClusterLock.runIfFree` `decision.charge-filing-sweep` | `e2e_charge_filing` §3g (two concurrent prepares) and §11 (decision killed mid-post); the two-instance proof (Tier 2 §15) and the PostgreSQL proof are follow-ups |

**§4 key map**, a row after `cbs-delivery`:

> | Charge filing prepare / approve / reject / withdraw / requeue (a named person) and the outbox's claim / mark | decision `ChargeFilingService`, `ChargeFilingOutbox` | `charge-filing` (the live key `<ref>|<collateral>|<kind>|<filing kind>` at prepare; the filing's lock key after) |

**§7 scheduled jobs**, a row after the CBS delivery sweep:

> | Charge filing sweep (U4 lane a) | decision | 60 s (`helix.decision.charge-filing.sweep-interval-ms`; not run while nothing is claimable, `IN_FLIGHT`, owed a work item or overdue) | SAFE: `ClusterLock.runIfFree` `decision.charge-filing-sweep` — one instance per tick; each filing claimed / marked under `charge-filing`, with a lease across the post; at most `max-per-pass` (20) posts a pass |

**Timeout tuple:** none — the suite runs in about 130 s, inside the default 900 s.

**`FEATURE-COVERAGE.md`:** none proposed.
