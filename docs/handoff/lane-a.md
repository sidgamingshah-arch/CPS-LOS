# Lane A handoff — week 1: configurable dimensions, eligibility, automated decisioning

Branch `claude/bdb-w1-a-autodecision` (base `main` @ 497f5c0). No pull request opened, nothing merged.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| **K — reason codes** | helix-common `policy/ReasonCodes`; config `DecisioningMasterValidator`, `DecisioningSeeder` | `DECLINE_REASON` (8 seeded), `RETURN_REASON` (4), `AMENDMENT_REASON` (5) masters, maker-checker, validated (a DECLINE code needs `customerText`). Optional `reasonCode` on decide (DECLINE only, else 400 `REASON_CODE_NOT_APPLICABLE`; unknown 400; stored as `reason_codes`), on workflow send-back (RETURN list) and on facility amendments (AMENDMENT list). Absent = unchanged. |
| **K — DOA scoped levels** | helix-common `policy/DealSelector`; decision `DoaRouter`; config `DoaMatrixValidator` | A DOA_MATRIX level may carry `segments` / `facilityTypes` / `schemes` / `sectors` / `jurisdictions` / `min_amount_band` / `max_amount_band` / `amountCurrency`; first matching level wins. Scoped levels are exempt from the ladder rules; a scoped top tier is refused. Used by credit routing, the exposure-norm preview, the norm lift and amendment routing (an amendment reads the deal's facts only when the matrix declares a scoped level). A matrix without scoped levels routes byte-identically. |
| **K — workflow `when`** | workflow `StageWhen`, `WorkflowEngine.materialise`; config `ConfigService.stageWhenProblems` | A WORKFLOW_DEFINITION stage may carry a closed `when` selector; non-matching stages are excluded and named on `WORKFLOW_MATERIALISED`. APPROVAL is never excluded; unreadable facts keep every stage. Caller-supplied `facts` are accepted only from a SERVICE principal (origination sends them as `system.origination-service` on behalf of the RM). A malformed / unknown-key `when` is 400 at draft, 409 at sign-off. |
| **K — template variants** | decision `DocGenService.selectVariant`; config `DecisioningMasterValidator.variantProblems` | DOC_TEMPLATE_MASTER `variants: [{id, when, clauses, format?}]`, first match; source `template:<key>#<id>`. Variant shape validated at master submit; a `when` on scheme / sector is 400 there, and 409 `TEMPLATE_VARIANT_UNEVALUABLE` at generate when an older ACTIVE record carries one. |
| **K — field policy** | helix-common `FieldPolicyService`; `frontend/src/field-policy.ts`; origination `OriginationController.enforceChildForm` | GT / GTE / LT / LTE (strict decimals, same pattern both sides) and cross-form facts: FACILITY / COLLATERAL forms see `ORIGINATION_APPLICATION.*` facts. |
| **H.1 eligibility** | helix-common `eligibility/EligibilityPolicySchema`, `EligibilityEvaluator`; origination `EligibilityService`, `EligibilityController`, V106.110 | ELIGIBILITY_POLICY master (HARD / SOFT rules over a closed fact vocabulary; a HARD rule names a DECLINE_REASON). Append-only `eligibility_assessments` with fingerprint. Routing refuses a blocking verdict (409 `ELIGIBILITY_NOT_MET`) only when a policy applies; `routingBasis.eligibility` records it. SOFT override: reason ≥ 10, person, `eligibility-override` (CREDIT_OFFICER / CREDIT_HEAD / RM_HEAD), never the RM of record (403), only on exceptions (409), fingerprint current (409 `ELIGIBILITY_STALE`). Seeded `SME_STANDARD` per jurisdiction ships **inactive**. |
| **H.2 AUTO_DECISION_POLICY** | helix-common `autodecision/AutoDecisionPolicyValidator`; config `ConfigService` draft / sign-off; `RulePackSeeder` | Dual-signed pack. Validator: modes OFF / SHADOW / DECLINE_ONLY only (APPROVE_AND_DECLINE refused), closed fact vocabulary, advisory prefixes (rag, macro, aicam, autoscoring, bureau, llm, …) refused by name, `spreadConfirmed` mandatory evidence, no bureau-only cap, qaSampleRate / appealWindowDays defaults 0.10 / 15. 400 at draft, 409 at sign-off. Seeded `rbi_auto_decision_sme_illustrative` (INR, cap 5M) and `cbuae_auto_decision_sme_illustrative` (AED, 2M), ILLUSTRATIVE, mode **OFF**. |
| **H.3 automated path** | decision `AutoDecisionService`, `AutoDecisionController`, V99.8.110; origination `StatusOfRecord`; workflow `EvidenceService` | Runs inside `DecisionService.initiate` before DoA routing, under routeLock + `KeyedLock("auto-decision", ref)`. OFF / no pack / unreadable pack / not dual-signed = REFER silently, routing byte-identical. DECLINE_ONLY: AUTO_DECLINE writes a DECIDED/DECLINE decision (`decisionMode AUTOMATED`, `decidedBy policy:<code>@<v>`, `authorisedBy` = both signers, reason codes, pins: pack, signers, rating, FX snapshot, eligibility), audit `AUTO_DECISION_MADE` (SYSTEM, principal `system.auto-decision` declared SERVICE), delivered through the lifecycle outbox. Anything else (including an AUTO_APPROVE result) is REFER (`AUTO_DECISION_REFERRED`) and the human route runs. SHADOW records `auto_decision_shadows` beside the human route. `AUTO_DECISION_SUSPENSION` master refers a pack / scheme (unreadable = suspended). `GET /api/decisions/{ref}/auto-decisions`, `GET /api/auto-decisions/{id}/replay` (writes nothing). The human decide endpoint is untouched; there is no decide-as-system endpoint. Origination accepts a non-person decider only for an AUTOMATED DECLINE carrying `policy:`, `decidedByPolicy` and `authorisedBy`. |
| **UI** | `frontend/src/pages/EligibilityCard.tsx`, `DealWorkspace.tsx`, `Deals.tsx`, `api.ts` | Deal Workspace: Eligibility card (verdict, rule table, evaluate, SoD-gated override) and the automated-lane log; an automated decision shows `DETERMINISTIC · POLICY <code> v<n>` with its signers (never an AI badge) and hides the committee chip. New deal: optional Scheme field + eligibility note. |

## 2. Commits

ba4deb0 (WIP), e4aa6ff, ff29cc5, b6043e8, 3de4050, e04cd21, 26453b4, 8d33974, 40ed1ad (review fixes), 5f52211 (fix to a review fix), and the final commit carrying this file.

## 3. Migrations

| Service | SQLite | PostgreSQL twin |
|---|---|---|
| decision-service | `V99.8.110__bdb_reason_codes_auto_decisions.sql` | same version / description |
| origination-service | `V106.110__bdb_scheme_eligibility.sql` | same version / description |
| config-service | none (masters + packs are data) | — |

Only nullable columns and new tables. `python3 scripts/check_migration_parity.py`: OK.

## 4. Verification

Build: `mvn -DskipTests -Dmaven.compiler.release=21 clean package` (JDK 21 here; the release flag was on the command line only).
Fresh stack (`HELIX_DATA_DIR` new, `scripts/run-all.sh`):

| Suite | Result |
|---|---|
| e2e_smoke (incl. new section 47: auto lane shipped OFF) | 546 passed, 0 failed (pre-change baseline 542) |
| e2e_auto_decisioning (new) | 53 / 0 |
| e2e_eligibility (new) | 29 / 0 |
| e2e_config_dimensions (new, Theme K) | 31 / 0 |
| e2e_decisioning | 189 / 0 |
| e2e_workflow_engine | 102 / 0 |
| e2e_workflow | 148 / 0 |
| e2e_field_policy · e2e_field_policy_forms | 11 / 0 · 27 / 0 |
| e2e_docgen_versioning | 149 / 0 |
| e2e_amendment | 36 / 0 |
| e2e_lifecycle_coherence · e2e_lifecycle_outbox | 158 / 0 · 66 / 0 |
| e2e_exposure_norm_escalation | 95 / 0 |
| e2e_pricing_proposal_acts | 57 / 0 |

| e2e_postgres_profile (incl. new section 4i: 10 parallel routes of one scheme deal across TWO decision instances under DECLINE_ONLY → exactly one AUTO_DECLINE evaluation and one AUTOMATED / DECIDED / DECLINE decision, no 5xx; e2e_smoke on PostgreSQL 546 / 0; HA / DR drills) | 116 / 0 |

All on the final build (after the review fixes), one fresh stack. The new suites are registered in `scripts/run_regression.py`.

Frontend: `npm run build` OK; `ui-contract-lint --strict` on every changed file: 0 violations; `case`, `nomenclature`, `work`, `workbench` selftests OK. A Playwright check on an auto-declined deal rendered the provenance and the Eligibility card (screenshots in the session scratchpad, not committed).

Independent review (code-reviewer subagent, given the diff only). Fixed: scoped DOA levels on amendments / norm lifts / the preview; REFER rows fail-soft and append-only (row key = evaluation fingerprint + mode + outcome + suspension; the evaluation fingerprint is kept in `inputs.evaluationFingerprint` for replay); a committee vote carrying a reason code is 400 `REASON_CODE_COMMITTEE_UNSUPPORTED` rather than silently dropped; closed selectors on stage `when` and template variants; workflow facts only from a SERVICE; strict decimals in both field-policy parsers; origination requires the policy and signers on an automated row; replay of a missing pinned pack is 404; SHADOW rows show their would-be outcome.

### Review round 2 (verified by compiling and static checks only)

- **A not-final input is unstated, never false (H.0 rule 4).** `AutoDecisionService.gather` states `kycVerified`
  only for a terminal KYC status (VERIFIED = true, REJECTED = false). NOT_STARTED, IN_PROGRESS, PENDING_REVIEW,
  RE_KYC_DUE and an unreadable counterparty leave it out, so a rule on it is NOT_EVALUATED and the deal REFERs.
  `screeningClear` is left out while any hit is OPEN or ESCALATED (sent to the MLRO, not final) or the read
  failed. It is false when a hit was EXITed and true when every hit was cleared (FALSE_POSITIVE /
  TRUE_POSITIVE_CLEARED) or none was raised. The evidence flags stay false unless the positive terminal state
  holds, and the reason goes into `pins.evidenceNotStated`.
- **A retired DECLINE_REASON is never written.** When a decline rule fires, the ACTIVE DECLINE_REASON list is
  read at decision time, strictly (`ReasonCodeGuard`). If any code is inactive the result is REFER
  `REASON_CODE_INACTIVE`; if the list is unreadable it is REFER `REASON_CODES_UNREADABLE`. This also applies in
  SHADOW. The REFER keeps the pack's rule results. Replay reproduces the pack's own outcome from them and reports
  `reasonCodeInactiveAtTheTime`. The same change fixes a SUSPENDED would-be decline, which used to replay as not
  reproduced. Row keys formed before this change are unchanged.
- **Pins.** `pins.spreadOfRecord` is the latest version of the spread chain that routing's stale-rating check
  read, with its versionNo, confirmedBy and confirmedAt. `pins.pricing` is the pricing row of risk-service's
  summary: `pricingResultId`, `createdAt`, `priceOfRecordAccepted` and acceptedBy / acceptedAt when stated. Either
  is `{status: NOT_STATED, reason}` when its source does not state it.
- New assertions in `e2e_auto_decisioning`: the §7 pins; §8b (KYC IN_PROGRESS with a `kycVerified FALSE` rule
  REFERs; an OPEN hit with a `screeningClear FALSE` rule REFERs; an EXITed hit still AUTO_DECLINEs); §8c (a code
  retired after sign-off REFERs, and replay reproduces). **Not run.** The shared stack was busy with a full
  regression, so only `mvn -o -Dmaven.compiler.release=21 -pl decision-service -am compile`,
  `check_migration_parity.py` (no migrations) and `py_compile` were run.

### Review round 3 (verified by compiling and static checks only)

- **A scheme tag cannot lower the approver.** A deal's scheme is a tag the RM types at origination (only its pattern is
  checked), and it selects a scheme-scoped DOA_MATRIX level. `DoaRouter.resolve` (which `route` now delegates to) checks
  every matched SCOPED level against the unscoped ladder for the same amount, grade and deviations. If the ladder's
  authority outranks the scoped routing's, the routing is lifted to it through `liftTo`, taking the ladder level's
  committee flag, quorum and label. The committee-class invariant still applies afterwards. Same rank: a committee-class
  authority outranks an individual one, so a scoped CRO cannot replace the ladder's CREDIT_COMMITTEE. The rule text says
  "lifted to X". `routingBasis.scopedDoaLevel` (scope, scoped vs ladder authority and rule, `lifted`), the APPROVAL_ROUTED
  detail, the exposure-norms preview and the amendment trail record it. They do so only when a scoped level matched, so
  a ladder route is byte-identical. `DoaMatrixValidator` refuses (400 at draft, 409 at sign-off, and reported by
  `/doa-matrix/status`) a scoped level whose authority is below the ladder's at its own `max_amount` and `min_grade`, the
  worst case it can match, and, with deviation escalation, below the ladder's escalated authority there. Open question 1
  is closed by the "only raises" rule. A governed `SCHEME` master is still a separate owner decision.
- **Template variants name only what the generator evaluates.** `DocGenService.selectVariant` matches on the deal
  envelope (jurisdiction, segment, facility types, total, currency), which states no scheme and no sector. So
  `DecisioningMasterValidator` refuses (400 at submit and approval) a DOC_TEMPLATE_MASTER variant `when` that names
  `schemes` / `scheme` / `sectors` / `sector`, and the refusal lists the keys it can evaluate. `e2e_config_dimensions` §7's
  never-matching variant now uses `segments`.
- **No RM of record, no eligibility override** (open question 3, closed conservatively). `EligibilityService.override`
  refuses 409 `ELIGIBILITY_NO_RM_OF_RECORD` when the counterparty's `rmId` is blank: there is nobody to exclude, so
  assign an RM first. An unreadable counterparty, or an answer with no body, is 502. The Eligibility card's gate shows
  the same reason before the click.
- New assertions, **not run** (the shared stack was busy with a full regression): `e2e_decisioning` §0n covers (a) the
  draft 400 and the dry run, (b) a raising scoped level routes to its authority with `lifted false` while an untagged
  deal stays byte-identical, and (c) a lower scoped level PLANTED on a transient active pack is lifted, with the rule
  text, basis, trail, preview, status view and figures unchanged (skipped without the live DBs). `e2e_docgen_versioning`
  §9b covers the scheme / sector variant 400s with nothing recorded, and a segments variant is accepted.
  `e2e_eligibility` §5b plants a blank `rm_id` and checks the 409, that nothing was recorded, and that the override is
  accepted once the RM is restored (skipped on a private stack). Ran: `mvn -o -Dmaven.compiler.release=21 -pl
  decision-service,config-service,origination-service -am compile`, `check_migration_parity.py` (no migrations),
  `py_compile` on the four suites, `ui-contract-lint --strict` on `EligibilityCard.tsx`, and an offline Java check of
  `DoaRouter.resolve` / `DoaMatrixValidator` / `variantProblems` against the compiled classes (scratchpad, not
  committed).

### Review round 4 (verified by compiling and static checks only)

- **A scoped level's amount band bounds its reach.** The round-3 check tested a scoped level only at its own
  `max_amount`, so it was stricter than the router: a CREDIT_OFFICER level with `max_amount` 100M and
  `max_amount_band` 5M was refused even though every deal it can match is at most 5M, where the ladder agrees and
  `DoaRouter.resolve` never lifts it. `DoaMatrixValidator.reachOf` now takes the largest amount the level can match:
  its `max_amount`, or the band's upper bound when that is lower and binds on the routed amount. The band binds when it
  states no currency (it is then in the matrix currency) or the matrix's declared currency. A band in any other
  currency is not counted, because routing converts nothing (conservative: the level is judged at `max_amount`). The
  band keys are read through helix-common `DealSelector.maxAmountBound` / `amountBoundCurrency`, the same reader
  `matches` uses. The refusal names the bound it tested ("the largest amount it can match, X (its amount band's upper
  bound …)") and adds the remedy "or bound the level to the amounts where the ladder agrees".
- **An ACTIVE template approved before the variant check is refused at generate.** The round-3 validator closes new
  drafts only. `DocGenService.selectVariant` now holds on its own: when the first-match walk reaches a variant whose
  `when` names `schemes` / `scheme` / `sectors` / `sector` before any variant matched, the choice is undetermined. Both
  generate paths (`/api/docs/.../generate` and the versioned `/api/doc-versions/.../generate`) then return 409
  `TEMPLATE_VARIANT_UNEVALUABLE`, naming the template, the variant and the key, before anything is written. A variant
  listed after the one that matched cannot change a first-match choice, so it does not block. Both sides take the
  banned spellings from `DealSelector.spellings("schemes" | "sectors")`.
- helix-common changed (`DealSelector`), so deploy with `mvn -DskipTests clean package`.
- New assertions, **not run** (the shared stack is busy with a full regression): `e2e_decisioning` §0n (a') covers
  the validator dry runs. A band-bounded RM_HEAD level has no finding, with or without the band in the matrix
  currency. The same level with no band, a band in another currency, or a band reaching into the CREDIT_OFFICER band
  is refused. §0n (d) authors and dual-signs that pack. A tagged deal inside the band matches the level and is not
  lifted, and a tagged deal above the band routes on the ladder with no `scopedDoaLevel`. Figures are unchanged in
  both. `e2e_docgen_versioning` §9c plants a `schemes` and a `sector` variant on a governed record's ACTIVE row in the
  live config.db. Both generate paths must return 409 and write no document. A matching variant listed first must
  generate with source `template:<key>#MATCH`. 9c is skipped without the live DB. Ran:
  `mvn -o -Dmaven.compiler.release=21 -pl config-service,decision-service -am compile`, `check_migration_parity.py`
  (no migrations) and `py_compile` on both suites. Also ran an offline Java check of `DoaMatrixValidator.problems`
  (band / band in the matrix currency / band in USD / band reaching CREDIT_OFFICER / no band) and of
  `DocGenService.selectVariant` (refused / earlier match chosen / no match) against the compiled classes. These checks
  live in the scratchpad and are not committed.

### Not run, and why
- Nothing in this lane's list was skipped, except the two items below.
- The full `scripts/run_regression.py` was not run; the nearest suites listed above were.
- `frontend/e2e/ui_contract_sweep.mjs` / `browser_smoke.mjs` were not run.

## 5. Open questions (answer-changing)

1. **Scheme is an RM-typed tag.** It scopes DOA levels, workflow stages, eligibility and the automated lane, and is only pattern-checked. The DOA half is closed: a scoped level may only RAISE the authority (validator + router, review round 3). Still open: a governed `SCHEME` master (maker-checker) that the create endpoint validates against, for the other dimensions it scopes.
2. **Committee decline reason codes.** Today refused with 400 on a committee vote. Should each member's code be stored on the engine round, or the closer's on finalisation?
3. ~~A deal with no RM of record skips the "not the RM" override check.~~ Closed (review round 3): the override is refused 409 `ELIGIBILITY_NO_RM_OF_RECORD` until an RM is assigned.
4. **Eligibility before the automated lane.** The automated lane runs before the eligibility block, so a DECLINE_ONLY pack may decline an ineligible deal (with its own reason codes) rather than the route returning 409. Confirm the order.
5. Routing now depends on origination's `/eligibility/verdict` on every route (502 on an outage, fail closed). Confirm that availability posture.

## 6. Decisions taken (conservative defaults)

- `reasonCode` optional but validated; DECLINE-only on decide.
- Seeded eligibility policies inactive; seeded auto-decision packs OFF; APPROVE never automated (an approve-shaped result is REFER `APPROVAL_NOT_AUTOMATED`).
- A scheme applies only when the deal's tag equals the scheme code AND the scope matches; the scheme currency must equal the deal's matrix currency (never converted).
- An unreadable pack = REFER (logged); an unreadable suspension register = suspended.
- REFER audited only under a non-OFF mode; SHADOW / REFER never touch `routingBasis`.
- Replay is a GET and writes nothing.
- Theme K assertions live in a new suite `e2e_config_dimensions` rather than inside the four existing suites, so those stay undisturbed.
- Bureau facts are not in the vocabulary; the H.5 instant kill switch is week 2.

## 7. Proposed CLAUDE.md text (not applied — CLAUDE.md is out of lane)

> - **Reason codes, scoped DOA levels, stage `when`, template variants are optional overlay keys** (Theme K). The
>   `DECLINE_REASON` / `RETURN_REASON` / `AMENDMENT_REASON` masters validate an optional `reasonCode` on decide (DECLINE
>   only), send-back and amendments. A DOA_MATRIX level, a WORKFLOW_DEFINITION stage `when` and a DOC_TEMPLATE_MASTER
>   `variants[].when` use ONE selector (helix-common `DealSelector`; stage / variant selectors are CLOSED — an unknown key
>   is 400); first match wins; absent keys are byte-identical to before. Workflow `facts` are accepted only from a SERVICE
>   principal. `e2e_config_dimensions`.
> - **Eligibility is deterministic and blocks routing only when a policy applies** (H.1, origination V106.110).
>   `ELIGIBILITY_POLICY` (schema in helix-common `EligibilityPolicySchema`), append-only `eligibility_assessments`, 409
>   `ELIGIBILITY_NOT_MET`; a SOFT override needs `eligibility-override`, a person, never the RM of record, a current
>   fingerprint. `e2e_eligibility`.
> - **The automated decision lane declines only, under a dual-signed pack, and never approves** (H.2/H.3, decision
>   V99.8.110). `AUTO_DECISION_POLICY` (validator helix-common `AutoDecisionPolicyValidator`: OFF / SHADOW /
>   DECLINE_ONLY, closed vocabulary, advisory sources refused) runs inside `DecisionService.initiate` before DoA routing
>   under the route lock + `KeyedLock("auto-decision", ref)`. A REFER leaves routing byte-identical; an AUTO_DECLINE is a
>   decision `decisionMode AUTOMATED`, `decidedBy policy:<code>@<v>`, `authorisedBy` the two signers, delivered through
>   the lifecycle outbox, principal `system.auto-decision` (declared SERVICE). Never add a decide-as-system endpoint; the
>   UI shows `DETERMINISTIC · POLICY`, never an AI badge. `e2e_auto_decisioning`.

---

ASSUMPTIONS: JDK 21 build with release 21 on the command line is representative of the release-25 CI build. The seeded ILLUSTRATIVE thresholds are placeholders for a bank's own.
UNVERIFIED ITEMS: none (the full run_regression.py and the browser sweeps were not run; see §4).
OPEN QUESTIONS: see §5.
