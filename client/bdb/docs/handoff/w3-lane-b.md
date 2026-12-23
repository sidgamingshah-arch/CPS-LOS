# Week 3 · Lane b handoff — H.3 APPROVE_AND_DECLINE (automated approvals, end to end) and the H.7 quote

Branch `claude/bdb-w3-b-auto-approve`, cut from `5d5377f`. No pull request was opened and nothing was merged.

The automated decision lane can now **approve**, not only decline. It does this under a dual-signed AUTO_DECISION_POLICY
in `APPROVE_AND_DECLINE` mode, and only after the same line has run the scheme in `DECLINE_ONLY` (owner decision 1).
Every approval needs:

- every evidence item, including the two new ones, `pricingAccepted` and `noDeviations`;
- an eligibility verdict of exactly ELIGIBLE;
- the deal within the scheme's `approveCaps`;
- a DoA tier, run dry at that moment, no higher than the cap's `maxAuthority` and never committee-class;
- no standing approval on the deal already, and no person's round pending on it. A retry of the same route on the
  same facts under the same pack version answers the approval it already made; nothing new is written.

Anything else is a REFER to people, which leaves routing byte-identical. People can reverse every approval:

- a person holding the routed authority overrides it before CAD opens, to DECLINE or CONDITIONAL_APPROVE;
- its applicant notice is HELD until a named non-signer releases it;
- QA samples it as `AUTO_APPROVE`;
- the kill switch REFERs it.

A person may also ask for an **indicative quote**: the policy in force run over a few entered facts. The quote is
recorded for them only and is never a decision.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| APPROVE_AND_DECLINE validates | helix-common `AutoDecisionPolicyValidator` | An approving scheme must list every `EVIDENCE` item plus `pricingAccepted` and `noDeviations`. It must state `approveCaps {maxAmount, maxTenorMonths, maxPd, maxAuthority}` (every key; `maxAmount` ≤ the scheme's `maxAmount`; `maxAuthority` never committee-class), at most 20 `standardConditions`, a `qaSampleRate` > 0 with `AUTO_APPROVE` in `qaSampleOutcomes`, and both approve drift keys or neither. `bureauOnlyCap` stays refused. OFF / SHADOW / DECLINE_ONLY packs validate exactly as before; in those modes caps and conditions are checked for shape only when present. |
| Caps in the evaluator, and `quote()` | helix-common `AutoDecisionEvaluator` | After the approve rules hold, `approveCaps` are checked: amount, tenor and PD each PASS / FAIL / NOT_EVALUATED (a fact not stated REFERs, never reads as 0). `quote(...)` runs scope, cap, decline, approve and caps on entered facts and reports every `requiredEvidence` item `TO_BE_EVIDENCED`. The route and the quote share one rule set. |
| Activation fence and rollout order | config `ConfigService` (`AUTO_APPROVAL_ENABLED`, `rolloutOrderReason`) | The activating sign-off of an APPROVE_AND_DECLINE version is 409 `AUTO_DECISION_ROLLOUT_ORDER` unless every approving scheme ran in an earlier dual-signed DECLINE_ONLY version of the same line. The fence (`AUTO_APPROVAL_NOT_ENABLED`) was ON through steps 1–3 and was lifted in its own commit (`ea61989`), only after the override, the held notice and the write were green together. Both reasons reach the sign-off buttons through the existing readiness read. |
| The AUTO_APPROVE write | decision `AutoDecisionService` (gather / evaluate / `approvalGate` / shared `write()`); `DecisionService.dryApprovalTier` (the one private helper after `evaluateReversalRoute`), passed in `RouteFacts.approvalTier` from `routeUnlocked` | Under the route lock and `KeyedLock("auto-decision", ref)`. The lane checks, in order: a standing approval (`STANDING_DECISION`), eligibility exactly ELIGIBLE (`APPROVAL_ELIGIBILITY`), then the dry DoA tier (`APPROVAL_AUTHORITY`: above `maxAuthority`, committee-class, a norm-lifted tier, or a refused dry route). Then it writes a DECIDED APPROVE, or CONDITIONAL_APPROVE when the scheme states standard conditions; the conditions become SANCTION CPs through `materializeFromDecision`, made as `system.auto-decision`. The write carries `decisionMode AUTOMATED`, `decidedBy policy:<code>@<v>`, `authorisedBy` = the two signers, and authority `AUTOMATED_POLICY`. It pins the approval gates, the caps, the dry tier and the conditions, and is delivered through the lifecycle outbox. `if (auto.decided() != null) return auto.decided();` is unchanged. |
| Replay | `AutoDecisionService.replay` | It reproduces AUTO_APPROVE and every approval REFER. The lane checks are read from the pins at the time (`approvalGatesAtTheTime`), like the registers. |
| Reversal side | decision `AutoDecisionReversalService`, `AutomatedDeclineNoticeGate` (`holdsApplicantLeg`, `applicantHoldReason`), `LifecycleNotices.people()`; workflow `EvidenceService`; origination `StatusOfRecord` / `ApplicationLifecycleService`; `AutoDecisionPreviewService` | **Override of an approval:** only to DECLINE or CONDITIONAL_APPROVE (APPROVE is 400), never after CAD opens (409 `AUTO_APPROVAL_IN_CAD`), and appeal is 409 `APPEAL_NOT_APPLICABLE`. **Applicant leg:** held for an automated approval as for a decline. **Notices:** `policy:` is never treated as a person. **Workflow:** APPROVAL closes through a narrow, re-fetched admission (`CREDIT_DECISION_DECIDED_BY_POLICY`). **Origination:** a superseded automated approval is non-binding. **Preview:** reads `deal.tenorMonths` by the live lane's rule on the DECISION_OF_RECORD basis; lists `wouldBeApprovalsOfDeclinedDeals`; for an APPROVE_AND_DECLINE candidate it also counts `approvalsNotAssessable`, the cases whose inputs state no `pricingAccepted` / `noDeviations`, each naming its `evidenceNotStated`. |
| QA and monitoring | `AutoDecisionQaService.qaOutcome`; `AutoDecisionMonitoringService` | CONDITIONAL_APPROVE samples as `AUTO_APPROVE`. **Monitoring:** `autoApproves` / `approveRate` (numerator + denominator) and `approvalChecks.byCheck` (the lane's checks, counted inside the refers). It also reports `approvalOverrides`, `qaByOutcome`, and early delinquency of the automated-approval cohort (scheme filter applied). **Drift:** a drift metric `approveRate` against `expectedApproveRate` ± `maxApproveRateDeviation`. The AUTO_DECISIONS dataset carries the AUTO_APPROVE rows. |
| The indicative quote (H.7) | decision `AutoDecisionQuoteService`, `AutoDecisionQuoteController`, entity `AutoDecisionQuote`, `V99.8.220`; `PrintService.indicativeQuote`; helix-common `ProtectedAction.AUTO_DECISION_QUOTE`, `PromptNormaliser.PREFIXES` += `ADQ` | **Endpoints:** `GET /quote/context?jurisdiction=` (the pack in force, its schemes, the enterable facts); `POST /quote`; `GET /quotes` (own only); `GET /quotes/{id}` (anyone else's is 404); `/replay` (writes nothing); `/print`. **Who may quote:** X-Actor is required (400); a non-person is 403; a person without `auto-decision-quote` (RM, RM_HEAD, CREDIT_OFFICER, CREDIT_HEAD) is 403. **What may be entered:** an unknown key, a non-numeric figure, a non-standard ratio or any evidence flag is 400. **Reads:** ELIGIBILITY_POLICY and the pack in force are read strictly (502), before anything is written. **Outcomes:** INDICATIVE_APPROVE / INDICATIVE_DECLINE / REFER (NO_POLICY, MODE_<mode>, APPROVAL_NOT_AUTOMATED, APPROVAL_ELIGIBILITY, SUSPENDED, or the evaluator's reasons). **What it records:** the DECLINE_REASON customer text, a SHA-256 fingerprint over {entered, pack pin, eligibility pin}, and an append-only row with reference `ADQ-<id>`, audited `AUTO_DECISION_QUOTED` (HUMAN). **Print page:** escaped by `PrintService.indicativeQuote` through the unchanged private `standalone`, so the CSP stays first. It writes no decision, automated row, assessment, outbox row or notice. |
| Deal Workspace card | `frontend/src/pages/AutoDecisionGates.tsx` (`AutoApprovalReviewCard`, chosen inside `AutoDecisionReversalCard` when `/auto/gates` states an approval; `DealWorkspace.tsx` untouched) | The *Automated approval · people's review* card shows `DETERMINISTIC · POLICY <code> v<n>`, both signers, the conditions, the QA sample state, and two GateButtons, *Override…* (DECLINE / approve with conditions) and *Release applicant notice…*, each showing the server's reason before the click. There is no appeal and no AI badge. |
| Quick decision screen | `frontend/src/pages/AutoDecisionQuote.tsx` (`autodecisionquote`, GROUP_ASSESS); registered after `raroccase` in `screens.ts`, `screen-loaders.ts`, `case-stages.ts` (`modules`), `workbenches.ts` (Pipeline & RM Book, "Quick decision" after "Quick price"), `role-scope.ts` (RM, RM_HEAD items); `api.ts` `autoDecisionQuote` after `autoDecisionMonitor` | The screen has a PageHeader, governed vocabularies through `Field` / `useCodes`, "Indicative — not a decision", the outcome StatusChip, rule and evidence tables (evidence *To be evidenced*), *Print / PDF* through `printing.openHtmlWindow`, and My recent quotes. |
| Monitoring + preview screens | `AutoDecisionMonitoring.tsx`; `AutoDecisionPreviewView` in `AutoDecisionGates.tsx` | **Monitoring:** automated approvals, the approval rate, the lane's checks before an approval, the approval override rate and the QA flag rate of approvals. **Rule-pack preview:** would-be approvals of deals people declined. |
| Contract and docs | `docs/UI-CONTRACT.md` §3.8; `docs/DEPLOYMENT-HA-DR.md` §4 row | §3.8 is the automated-decision provenance rule. The §4 row records one automated decision per application, pack version and facts. |
| Tests | `scripts/_auto_decision_harness.py` (stable, for lane a); `scripts/e2e_auto_decision_approve.py`; `scripts/e2e_auto_decision_quote.py`; `scripts/_auto_approve_fixture.py`; `frontend/e2e/auto_decision_ui.mjs` §4; `frontend/e2e/auto_decision_quote.mjs`; `e2e_postgres_profile` block 4i-b; `scripts/e2e_auto_approve_safeguards.py` (review round) | See section 4. Both suites are registered in `run_regression.py` directly after `e2e_auto_decision_preview`, and `e2e_auto_approve_safeguards` directly after `e2e_auto_decision_approve`; `e2e_lifecycle_rekyc` stays last. |
| Pinned nav counts (this branch only) | `workbench-selftest.mjs` (86 → 87 nav screens and tabs, the `wb-pipeline` WANT row, the RM row, four labelled tabs); `case-rules-selftest.mjs` (89 → 90; `modules` 41 → 42); `nav-baseline.json` (delta 10: `autodecisionquote` added for rm, analyst, credit officer, committee, CAD maker, demo, credit ops, CRO, policy officer); `scripts/case_nav_needles/nav_redesign.json` (the RM role-scope line) | Delta: +1 screen, +1 tab. The integrator recomputes the merged totals. |

## 2. Commits

| Commit | What |
|---|---|
| `6f77a81` | Step 1: the validator, activation fence, rollout order, caps in the evaluator, shared harness. |
| `ae739d5` | Step 2: the reversal side (override / notice hold / workflow admission / origination / preview), behind the fence. |
| `cb3a186` | Step 3: the AUTO_APPROVE write, the lane's approval checks and replay, behind the fence. |
| `793ce22` | `e2e_auto_decision_approve`, registered after the preview suite. |
| `ea61989` | The fence lifted (both constants), after steps 1–3 were green together. |
| `f3c3555` | Step 4: monitoring, drift and the dataset extended to automated approvals. |
| `9c84e1e`, `2003bcb` | Step 5: the indicative quote and its suite. |
| `b869744` | Step 6: the screens. |
| `31bf645`, `880429a` | The HA/DR row and the PostgreSQL AUTO_APPROVE race (4i-b); the quotes index on (`quoted_by`, `created_at`). |
| `2ad7b2b` | Fixes from the independent review (section 5). |
| (report) | `regression-reports/20261222T120904.*`, the full regression on this head. |
| (this file) | The handoff. |
| `4a192cb` … `c54c573` | The first review round (b-correctness-1..3, b-governance-1/2, b-autodecision-1): release refused after a later decision, the longest facility tenor, `StatusOfRecord` reading and `IN_PEOPLES_HANDS:`, the failed override's APPROVAL re-close, the CAD route lock, `subjectRef` shapes, `e2e_auto_approve_safeguards`. |
| `812630f` | Second round, b-r2-2: a person's pending round or send-back over an automated decision is review, not supersession (`DECISION_UNDER_REVIEW`); `sameApproval` answers only while nothing was written after the approval. |
| `7b6faf3`, `90118f4` | Second round, b-r2-1: the approval path's refusals and notice states say approval, not decline. |
| `5bd9e10` | Second round, b-r2-3: the H.6 preview reads the deal's tenor by the live lane's rule. |
| `179cea5` | Second round: `e2e_auto_approve_safeguards` asserts b-r2-1..3 (sections 1b, 4b, 6b, 8, 9). |
| `ea4ee5d` | Second round, b-r2-4: `e2e_auto_decision_approve` gets 30 minutes in `run_regression.py`, and its description says what it covers. |

## 3. Migrations

| Service | SQLite | PostgreSQL twin | What |
|---|---|---|---|
| decision-service | `db/migration/V99.8.220__w3b_auto_decision_quotes.sql` | `db/migration-postgres/V99.8.220__w3b_auto_decision_quotes.sql` | New table `auto_decision_quotes`: `reference` nullable, set right after the insert, with unique index `ux_auto_quote_reference`; index `idx_auto_quote_quoted_by` on (`quoted_by`, `created_at`). The column is `quoted_by`, which the brief calls `requested_by`. |

No other migration: no config, origination or workflow block was needed. `check_migration_parity.py` is OK.

## 4. Verification

All on the branch head with the review fixes (`2ad7b2b`), JDK 21 (`-Dmaven.compiler.release=21` on the command line).

| Check | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | OK |
| Fresh `HELIX_DATA_DIR` + `run-all.sh` + full `run_regression.py` | **PASS: 205 suites, 15,684 assertions, 0 failed** (2,808 s). The week-2 head ran 203 suites; the +2 are `e2e_auto_decision_approve` (87) and `e2e_auto_decision_quote` (47). Report: `regression-reports/20261222T120904.md`. |
| `e2e_postgres_profile` (HELIX_G1_SMOKE=0), incl. the new block 4i-b (APPROVE_AND_DECLINE race across two instances: one AUTO_APPROVE, one AUTOMATED decision) | 118/0, run before the review fixes. The fixes add no migration and no lock. |
| `e2e_llm_cassette` (the `ADQ` prefix) | 15/0 |
| Frontend: `npm ci`, `tsc --noEmit`, `vite build` | OK |
| `ui-contract-lint --strict` (196 files) | 0 violations |
| Every `npm run *:selftest` (case, work, nomenclature, workbench, lint, screens, session, export) | all pass |
| `browser_smoke.mjs` | 85/0, 0 non-benign console errors |
| `ui_contract_sweep.mjs` | 2,883 assertions, 0 failed (88 routes) |
| `auto_decision_ui.mjs` (§4 approval card) / `auto_decision_quote.mjs` | 21/0 / 13/0 |
| `scripts/case_nav_needles` | 444/0 |
| `check_migration_parity` / `check_http_client_timeouts` / `check_pinned_supply_chain` / `airgap_check` | OK / OK / OK / 18 checks, 0 failed |
| `gen_http_client_inventory --check` | Out of date by exactly one row, the quote's `decision.auto-decision.quote.config` client. Left for the integrator (section 7). |

A suite that counts database rows (`e2e_auto_decision_quote`) reads `HELIX_DATA_DIR`. Run it with the same value the
stack was booted with, or its "wrote nothing" check cannot open the databases and fails.

## 5. Independent review

Workflow `wf_ff839da8-095`: two lenses (backend, frontend) reviewed `git diff 5d5377f..HEAD` against the brief; an
adversarial verifier per lens tried to refute each finding.

| # | Lens | Finding | Verdict | What was done |
|---|---|---|---|---|
| B0 | backend | `approvalGate` never checked whether `approveCaps.maxAuthority` is itself committee-class (only its shape is validated), so `CREDIT_COMMITTEE` could let the lane approve at committee rank | CONFIRMED | Fixed: REFER `APPROVAL_AUTHORITY:` "… is committee-class". The `e2e_auto_decision_approve` scheme M asserts it. |
| B1 | backend | A failed approval override (ROUTE_FAILED after workflow applied the reopen) leaves the APPROVAL stage re-armed with stale evidence | PLAUSIBLE ("not permanently stuck") | Fixed in the review round (b-correctness-2): the failure's `AUTO_DECISION_REVERSAL_FAILED` evidence closes APPROVAL again on the approval's own evidence (`WORKFLOW_REOPEN_UNDONE`). Decision 9; `e2e_auto_approve_safeguards` section 5. |
| B2 | backend | A decline rule that held over a standing approval let the lane AUTO_DECLINE over it | CONFIRMED | Fixed: REFER `STANDING_DECISION:`, pinning the standing id. Asserted in section 6 of the approve suite (replay reproduces the AUTO_DECLINE; one automated decision; figures byte-identical). Decision 5 and open question 2 were updated. |
| B3 | backend | A retry of the same route after an approval REFERred STANDING_DECISION instead of answering the same approval (not idempotent) | PLAUSIBLE | Fixed: `sameApproval` answers the approval this pack version made on these facts (its row key), when it is still binding. Asserted: same id, nothing written, no REFER. |
| B4 | backend (nit) | The CAD check is not serialised against a CAD case opening at the same moment; a null `cadCases` bean failed open | PLAUSIBLE | Null now fails closed (409 `AUTO_APPROVAL_CAD_UNKNOWN`). The race was fixed in the review round (b-correctness-3): opening a CAD case persists under the credit-route lock the override holds. |
| F0 | frontend | After an override supersedes an automated approval, `automatedOutcome` is null and the Deal Workspace showed the *decline* card | CONFIRMED | Fixed: `/auto/gates` also states `lastAutomatedDecisionId` / `lastAutomatedOutcome` (additive keys). The approval card keeps showing the superseded approval, with a notice that people superseded it. |
| F1 | frontend (nit) | The quote's evidence chip was hard-coded rather than the row's `status` | PLAUSIBLE | Fixed: renders the row's status (label *To be evidenced* for TO_BE_EVIDENCED). |
| F2 | frontend (nit) | The browser suite's outcome regex matched any page | PLAUSIBLE | Tightened to the outcome codes and labels, case-sensitive. |
| F3 | frontend (nit) | A jurisdiction with no pack offers no scheme choices, so a NO_POLICY quote could not be reached from the screen | PLAUSIBLE | Fixed: with no schemes in the context, the scheme is a free-text code. |

After the fixes, these suites were re-run on a fresh stack and all passed:

| Suite | Result |
|---|---|
| `e2e_auto_decision_approve` | 87/0 (was 82) |
| `e2e_auto_decision_quote` | 47/0 |
| `e2e_auto_decision_override` | 93/0 |
| `e2e_auto_decision_monitoring` | 126/0 |
| `e2e_auto_decisioning` | 77/0 |
| `e2e_auto_decision_preview` | 49/0 |
| `auto_decision_ui.mjs` | 21/0 |
| `auto_decision_quote.mjs` | 13/0 |

### Second review round (b-r2)

The second round reviewed the first round's fixes. Each finding was fixed on `w3fx-b1`; earlier fixes are unchanged.

| # | Severity | Finding | Status | What was done |
|---|---|---|---|---|
| b-r2-2 | medium | The release read *any* later row as superseding the automated decision. A person's round still PENDING_APPROVAL, or a send-back (DECIDED REFER), was refused as "no longer the decision of record", although origination's `StatusOfRecord` and the lane's `standingApproval` both skip those rows and still read the automated decision as the one of record | FIXED (`812630f`) | `AutomatedDeclineNoticeGate` now separates the two. A later binding DECIDED row (APPROVE / CONDITIONAL_APPROVE / DECLINE), or a row naming the decision in `supersedesDecisionId`, takes it off record: `DECISION_SUPERSEDED`, as in the first round. A later PENDING or DECIDED REFER row with no binding decision after it means people hold the case: the release and its precheck are 409 `DECISION_UNDER_REVIEW` naming the round, and the applicant leg stays held. `sameApproval` answers the old approval only while no row was written after it, so the next route after a send-back reaches people rather than repeating the approval. `e2e_auto_approve_safeguards` sections 8 and 9 assert both states, including that a person's DECLINE / APPROVE after the round still gives `DECISION_SUPERSEDED`. |
| b-r2-3 | medium | The H.6 preview's DECISION_OF_RECORD basis read the application header's tenor, while the live lane reads the longest facility / sublimit tenor of record, so a tenor rule could be previewed differently from how it decides | FIXED (`5bd9e10`) | The preview reads origination's `/api/applications/{ref}/envelope` (outage tracked like every other read) and calls `AutoDecisionService.dealTenorMonths`, the live lane's own rule, not a copy. A facility with no positive tenor, or an unreadable envelope, leaves `deal.tenorMonths` NOT_STATED with the reason. `e2e_auto_approve_safeguards` section 6b: a deal with a 36-month header and an 84-month facility, decided APPROVE by a person, is a would-be AUTO_DECLINE under a 60-month tenor rule. |
| b-r2-1 | low | The rest of b-governance-4 (PARTLY_RESOLVED in the first round): refusals and notice states on the approval path still said "decline" — the override's unknown-outcome text, the release's person check, the notice state texts, `settled()` and the gate's open-reversal hold reason | FIXED (`7b6faf3`, `90118f4`) | The text follows the automated decision's outcome (`AutomatedDeclineNoticeGate.noun`): an approval's override offers DECLINE / CONDITIONAL_APPROVE, the release's person check names "an automated decision's applicant notice", the notice states and `settled()` say "the approval notice", and the hold reason says "review the approval". Decline texts are unchanged except the release's person check, which now reads "the release of an automated decision's applicant notice" for both outcomes (it named a decline's notice before). `e2e_auto_approve_safeguards` section 4b. |
| b-r2-4 | low | `e2e_auto_decision_approve` had grown (about 29 deals, several impact previews, an index refresh) close to the 900-second default timeout, and its description in `run_regression.py` no longer said what it covered | FIXED (`ea4ee5d`) | Its timeout is 1800 seconds; the description lists its coverage. The description of `e2e_auto_approve_safeguards` was updated with this round's cases as well. |

The second round's verifiers found one more item, fixed by the integrator: the b-r2-3 fix added a fourth bounded read per previewed case (origination's deal envelope, for the tenor of record), but the stated worst case per case and the boot warning still assumed three reads. `AutoDecisionPreviewService.ONE_CASE_READS_SECONDS` is now 44 s (four reads of 3 s + 8 s), the class javadoc says four reads (about 89 s with the default 45 s budget), and a budget above about 56 s now needs `helix.http.clients.config.decision-preview.read-timeout` raised. The boot warning uses the new figure.

## 6. Decisions taken (conservative defaults; each is also an open question)

1. **Approval evidence.** An approval requires every evidence item, plus `pricingAccepted` and `noDeviations`. Those two are gathered only when a scheme lists them, so a DECLINE_ONLY pack reads nothing new.
2. **Caps.** `approveCaps` is mandatory with all four keys. `maxAuthority` is checked against the dry DoA tier, and the tier must never be committee-class. A norm-lifted tier, or a dry route that is refused, REFERs (`APPROVAL_AUTHORITY:`). The tenor the cap and any tenor rule read is the deal's longest facility / sublimit tenor of record, not the application header's; a facility stating no positive tenor leaves it not stated. The H.6 preview reads the tenor by the same rule (`AutoDecisionService.dealTenorMonths`), from the deal's facilities of record (second round, b-r2-3).
3. **Eligibility** must be exactly ELIGIBLE. An overridden SOFT exception REFERs (`APPROVAL_ELIGIBILITY:`).
4. **Standard conditions** make the outcome CONDITIONAL_APPROVE, and they become SANCTION CPs.
5. **Never over a standing approval** (`STANDING_DECISION:`). The lane neither approves nor declines over a binding approval of record (a person's or its own). A decline rule that holds over one REFERs to people. The exception is a retry of the route that made the approval (same pack version, same facts): it answers that approval. The review found the earlier, narrower rule let the lane decline over an approval. The binding approval is read as origination's `StatusOfRecord` reads it: a pending row, a superseded automated row and a person's send-back (DECIDED REFER) are skipped, so a send-back never hides the approval beneath it. Nor does the lane decide a case whose latest decision is a person's round still PENDING_APPROVAL: it REFERs `IN_PEOPLES_HANDS:`, pinning the round's id (review round, b-governance-1 / b-autodecision-1). The retry exception holds only while no decision row was written after the approval: once people routed the case again or sent it back, the next route reaches people rather than answering the old approval (second round, b-r2-2).
6. **Rollout order** is enforced in code only for the step that starts approving, on the same pack line: every approving scheme must have run in an earlier, dual-signed DECLINE_ONLY version. SHADOW → DECLINE_ONLY is not enforced.
7. **QA rate.** There is no QA-rate floor in code beyond `qaSampleRate > 0` with `AUTO_APPROVE` sampled. The owner's 10 % is the illustrative seed.
8. **Notice hold.** The applicant leg of an approval is held until a named non-signer releases it. A later decision row is read as origination's `StatusOfRecord` reads it (second round, b-r2-2):
   - **Superseded.** A row naming the decision in `supersedesDecisionId` (an override or an appeal), or a later DECIDED APPROVE / CONDITIONAL_APPROVE / DECLINE (people, or the lane, decided the case after it), takes the automated decision off record. The release is 409 `DECISION_SUPERSEDED` and the leg stays held (review round, b-correctness-1).
   - **Under review.** A later round still PENDING_APPROVAL, or a person's send-back (DECIDED REFER) with no binding decision after it, leaves the automated decision of record while people hold the case. The release is 409 `DECISION_UNDER_REVIEW` naming the round, and the leg stays held. People leave this state by deciding the case, which supersedes the automated decision; their decision's own notice then tells the applicant.

   The class name `AutomatedDeclineNoticeGate` is kept so lane a's imports stay stable.
9. **Override.** Only before CAD, and only to DECLINE or CONDITIONAL_APPROVE. An approval cannot be appealed. A failed approval reversal (ROUTE_FAILED after workflow reopened) no longer leaves the APPROVAL stage re-armed: its `AUTO_DECISION_REVERSAL_FAILED` evidence closes APPROVAL again, append-only, on the approval's own re-fetched evidence and enters the next open stage (`WORKFLOW_REOPEN_UNDONE`), only while the lifecycle is as that reversal left it. A CAD case opens under the credit-route lock, so it never interleaves with an override's CAD check. Overriding to CONDITIONAL_APPROVE adds the person's conditions; the policy's standard conditions stay in force.
10. **Workflow.** APPROVAL closes through the narrow, re-fetched admission (`CREDIT_DECISION_DECIDED_BY_POLICY`), not a per-stage opt-in in WORKFLOW_DEFINITION.
11. **`bureauOnlyCap`** stays refused (owner decision 3).
12. **Quote:**
    - it reads the pack in force only, and entered facts only, never a read of record;
    - only a person may quote;
    - an outage is 502;
    - there is no channel or SERVICE quoting;
    - an INDICATIVE_APPROVE leaves STANDING_DECISION and APPROVAL_AUTHORITY to the route (`checkedAtRoute`), because a quote has no deal and no aggregate.
13. **Fence.** APPROVE_AND_DECLINE stayed behind the activation fence until the override, the held notice and the write were green together. The fence was then lifted in its own commit.

Smaller choices:

- **CAD register.** If the CAD register cannot be read, an override of an approval is refused (409 `AUTO_APPROVAL_CAD_UNKNOWN`). It is never let through.
- **Committee-class cap.** The validator checks `maxAuthority`'s shape only. A committee-class `maxAuthority` that reaches the route therefore REFERs (`APPROVAL_AUTHORITY:`), checked again at decision time.

- **Monitoring.** The lane's checks are counted inside the REFERs, as the lane's own behaviour, unlike the registers.
- **New refer-reason prefixes:** `APPROVAL_CAP:`, `APPROVAL_AUTHORITY:`, `APPROVAL_ELIGIBILITY:`, `STANDING_DECISION:`, `IN_PEOPLES_HANDS:`. The existing prefixes are unchanged.
- **New release refusals:** 409 `DECISION_SUPERSEDED` (review round) and 409 `DECISION_UNDER_REVIEW` (second round), both before anything is recorded (decision 8).
- **People in notices.** The `policy:` marker is dropped from `people()` for every automated decision, so this also fixes declines.
- **PromptNormaliser.** `ADQ` was added to its PREFIXES without bumping `VERSION` (the cassettes are pn-3); `e2e_llm_cassette` passes.
- **G3.** No catalog entry: `subjectRef` is a reference, not personal data. The review round (b-governance-2) took the conservative option: it must have the shape of a Helix counterparty, group or deal reference (`CP-XXXXXXXX`, `GRP-CP-XXXXXXXX`, `HLX-YYYY-XXXXXX`), or it is 400 and nothing is recorded. The shape is checked; it is not resolved against the owners.
- **Reading masters.** The quote reads the masters through its own strict, timeout-bounded config client (`decision.auto-decision.quote.config`), because decision-service's `MasterRecordDto` carries no record version and the quote pins one. `docs/HTTP-CLIENT-INVENTORY.md` is therefore one row behind (`gen_http_client_inventory.py --check` names exactly this client). Per the brief it is left for the integrator to regenerate, not hand-edited.
- **Who sees the screen.** Quick decision is GROUP_ASSESS like `raroccase`, so an analyst, the committee or a CAD maker can open it. Their quote is then refused 403 with the reason, and nothing is recorded.

## 7. What was cut, and what week 4 must pick up

- **`docs/HTTP-CLIENT-INVENTORY.md`.** It was not regenerated. `gen_http_client_inventory.py --check` names one
  missing row, the quote's `decision.auto-decision.quote.config` client. The integrator regenerates it after the merge.
- **A QA-rate floor for approvals** (open question 5) is not in code.
- **Merged nav totals.** The pinned nav counts are this branch's only (+1 screen, +1 tab). The integrator recomputes
  them after merging the other lanes.

## 8. Open questions for the owner (answer-changing only)

1. Should code enforce the rollout order at all? If so, should SHADOW → DECLINE_ONLY be enforced too, and should a rollout be allowed to move across pack lines (a new code)? Today it is enforced only for the APPROVE_AND_DECLINE step, on the same line.
2. A decline rule that holds over a standing approval now REFERs to people (the conservative reading of owner decision 5). Should the lane instead decline over an approval it made itself, when the facts have worsened?
3. Should the quote be offered to an applicant channel or a SERVICE client, for example the portal? Today only a person may quote.
4. Should an automated approval be overridable after CAD opens, through an amendment? Today it is 409 `AUTO_APPROVAL_IN_CAD`, and people use the amendment path.
5. Is a QA-rate floor for approvals wanted in code (for example ≥ 10 %), or does the dual sign-off of `qaSampleRate` suffice?

## 9. Proposed CLAUDE.md text

Replace the H.2/H.3 bullet's first sentence, and add one bullet after the H.6 preview bullet:

- **The automated decision lane declines, and approves only under APPROVE_AND_DECLINE** (H.2/H.3, BDB week 3).
  - **The pack.** `AUTO_DECISION_POLICY` (validator: OFF / SHADOW / DECLINE_ONLY / APPROVE_AND_DECLINE, closed vocabulary, advisory sources refused) runs inside `DecisionService.initiate` before DoA routing, under the route lock + `KeyedLock("auto-decision", ref)`.
  - **What an approving scheme states.** Every evidence item plus `pricingAccepted` / `noDeviations`, `approveCaps {maxAmount, maxTenorMonths, maxPd, maxAuthority}` (never committee-class), at most 20 `standardConditions`, and `AUTO_APPROVE` in `qaSampleOutcomes`.
  - **Activation.** An APPROVE_AND_DECLINE version activates only when every approving scheme ran in an earlier dual-signed DECLINE_ONLY version of the same line (409 `AUTO_DECISION_ROLLOUT_ORDER`).
  - **When the lane approves.** Only with eligibility exactly ELIGIBLE, within the caps, on a dry DoA tier (`DecisionService.dryApprovalTier`) no higher than `maxAuthority` and not norm-lifted, and never over a standing approval (read as `StatusOfRecord` reads it) or a person's pending round. Otherwise it REFERs: `APPROVAL_CAP:` / `APPROVAL_ELIGIBILITY:` / `APPROVAL_AUTHORITY:` / `STANDING_DECISION:` / `IN_PEOPLES_HANDS:`, and routing is byte-identical.
  - **The write.** An approval is `decisionMode AUTOMATED`, `decidedBy policy:<code>@<v>`, `authorisedBy` the two signers; standard conditions make it CONDITIONAL_APPROVE with SANCTION CPs.
  - **Reversal.** An approval is overridden only before CAD (409 `AUTO_APPROVAL_IN_CAD`) and only to DECLINE / CONDITIONAL_APPROVE; it is never appealed. Its applicant leg is held like a decline's; the release is 409 `DECISION_UNDER_REVIEW` while people hold a later round (pending, or sent back), and 409 `DECISION_SUPERSEDED` once a later decision supersedes it.
  - **Workflow.** APPROVAL closes on the re-fetched `CREDIT_DECISION_DECIDED_BY_POLICY` admission.
  - Never add a decide-as-system endpoint; the UI shows `DETERMINISTIC · POLICY`, never an AI badge (UI-CONTRACT §3.8). `e2e_auto_decisioning`, `e2e_auto_decision_approve`.
- **An indicative quote is recorded, never a decision** (H.7, decision V99.8.220).
  - **Endpoint and who may quote.** `POST /decision/api/auto-decision/quote`: a person holding `auto-decision-quote` (RM, RM_HEAD, CREDIT_OFFICER, CREDIT_HEAD).
  - **What may be entered.** Facts only: an unknown key, a non-numeric figure, a non-standard ratio and any evidence flag are 400.
  - **How it is evaluated.** `AutoDecisionEvaluator.quote` runs over the pack in force (read strictly, 502), reporting every evidence item `TO_BE_EVIDENCED`.
  - **What it records.** An append-only `auto_decision_quotes` row (`ADQ-<id>`, a fingerprint over the entered facts and the pinned pack + eligibility records), read back only by its quoter (404 otherwise). Replay writes nothing.
  - **The print page.** `PrintService.indicativeQuote`, escaped, with the nonce CSP first, headed INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER.
  - **Invariant.** It writes no decision, automated row, eligibility assessment, outbox row or notice (`e2e_auto_decision_quote` counts them).
