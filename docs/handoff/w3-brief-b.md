# BDB fast build, week 3, lane b: brief

Read `docs/handoff/w3-brief-common.md` first; its rules bind this lane.

**Lane b: H.3 APPROVE_AND_DECLINE switched on (automated approvals, end to end) and the H.7 calculator quote.**
Branch `claude/bdb-w3-b-auto-approve`. Migration block `220`–`229`. Handoff `docs/handoff/w3-lane-b.md`.

Scope: plan H.0, H.2, H.3, H.5, H.6 and the H.7 calculator, plus owner decisions 1–5 (2026-12-21). It builds on:
- week-1 lane a: `AutoDecisionService`, helix-common `AutoDecisionEvaluator` / `AutoDecisionPolicyValidator`, replay;
- week-2 lane a: `AutoDecisionReversalService`, `AutomatedDeclineNoticeGate`, `AutoDecisionPreviewService`, config preview-ack;
- week-2 lane b: `AutoDecisionQaService`, `AutoDecisionMonitoringService`, `AutoDecisionControlService`.

Lane b owns these classes this week. It also owns `DecisionService.routeUnlocked` and `AutoDecisionService.RouteFacts`. Lane a (channels) only calls `DecisionService.initiate`. What lane b provides to lane a is listed under "Contract with lane a".

- **Build order and the activation fence.** The slice must be real end to end. APPROVE_AND_DECLINE must never be activatable on this branch before a person can reverse an automated approval and its applicant notice is held (H.0 rule 7).
  - **The fence** is in place from step 1, in two places:
    - the ACTIVATING sign-off of an APPROVE_AND_DECLINE version is 409 `AUTO_APPROVAL_NOT_ENABLED` (`ConfigService.signoffRefusals`, in lane b's block below);
    - `AutoDecisionService` keeps answering `MODE_NOT_ENABLED` for that mode.
  - Both are lifted in ONE commit of their own, made only when the e2e sections for steps 2 and 3 are green.
  - Steps:
    1. Validator and evaluator. APPROVE_AND_DECLINE validates at draft, and the fence refuses its activation. Also the shared e2e harness, with its API fixed (see e2e).
    2. The reversal side, built before the write it reverses:
       - the override of an automated approval;
       - the held applicant notice, its release and the public hold predicate;
       - the preview's cover of APPROVE_AND_DECLINE. Today `modeNote` falls to "In OFF the policy is not evaluated" and `actedOn` answers REFER for that mode, so the model-risk signer's preview-ack would not show the approvals it activates.
    3. The AUTO_APPROVE write and what follows it (origination, workflow, CAD run by people, QA, kill switch, replay), plus the rollout-order check. Steps 2 and 3 are tested together, with the fence lifted locally.
    4. Monitoring, drift and reporting extended to approvals (H.0 rule 8).
    5. The quote.
    6. UI. Do the Deal Workspace card (override and release controls) first and the quote screen last.
  - Commit as you go: behind the fence, none of steps 2–3 is reachable.
  - If time runs short, stop at a step boundary. The handoff then:
    - lists what was not reached;
    - says plainly whether APPROVE_AND_DECLINE can activate;
    - with the fence still up, has `e2e_auto_decision_approve` assert the 409.
  - Never leave a stub.

- **The mode** (helix-common `AutoDecisionPolicyValidator`: 400 at draft, 409 at sign-off, also run by decision-service before it acts).
  - `APPROVE_AND_DECLINE` joins `MODES` and `REFUSED_MODE` is retired. `decidesAnything` stays true for it, so the H.6 preview-ack already gates its activation.
  - **Every new rule below applies only when `mode` is APPROVE_AND_DECLINE.**
    - An OFF, SHADOW or DECLINE_ONLY pack validates exactly as it does at the week-2 head, and `DEFAULT_QA_OUTCOMES` stays `[AUTO_DECLINE]`. The DECLINE_ONLY packs of lanes a and c, the seed and every existing suite therefore still validate.
    - In those modes, `approveCaps` and `standardConditions` are checked for shape only when present (a SHADOW pack may carry them for the preview). They are never required.
  - An APPROVE_AND_DECLINE pack needs at least one approving scheme, meaning one with `approveWhen`; otherwise 400 "use DECLINE_ONLY". In such a pack, a scheme without `approveWhen` declines only.
  - An approving scheme must state three things:
    - **`requiredEvidence`** (the plan calls it `requires`) must hold EVERY item of `EVIDENCE` plus two new items:
      - `pricingAccepted`: risk's price of record was accepted by a named person (`acceptedBy` on the summary, the D-L2 act).
      - `noDeviations`: the route's deviation list is empty.
      - `AutoDecisionService.gather` adds the two only when a scheme of the pack in force lists them. The evaluator's fingerprint covers every gathered evidence key, so a pack that names neither keeps its evidence map, fingerprints and row keys.
      - `spreadConfirmed` stays mandatory for every scheme.
    - **`approveCaps {maxAmount, maxTenorMonths, maxPd, maxAuthority}`**, every key required.
      - `maxAmount` is at most the scheme's `maxAmount`, in the scheme currency, and is never converted.
      - `maxPd` is a ratio.
      - `maxAuthority` is an authority name. decision-service re-checks that it is on `Authorities` and is not committee-class; otherwise the case REFERs.
    - **`standardConditions[]`** is optional. Each entry is `{code, title, description?, mandatory?}` (the `Dtos.ConditionSpec` shape without `facilityRef`), at most 20.
  - The pack must list `AUTO_APPROVE` in `qaSampleOutcomes`, with `qaSampleRate` > 0 (seeded 0.10, owner decision 4). There is no floor in code.
  - Unchanged, and asserted:
    - `bureauOnlyCap` is still refused (owner decision 3: no bureau-only path).
    - Every advisory prefix is refused in `approveWhen` / `approveCaps`.
    - The `FACTS` vocabulary stays closed.
  - Drift: `expectedApproveRate` and `maxApproveRateDeviation` join `DRIFT_RATIO_KEYS`, stated together or not at all.
  - Seed (`RulePackSeeder.autoDecisionPolicy`, absent-only):
    - mode stays OFF;
    - `qaSampleOutcomes` becomes `["AUTO_DECLINE","AUTO_APPROVE"]`;
    - it gains illustrative `approveCaps` / `standardConditions`, labelled ILLUSTRATIVE.

- **Activation** (config `ConfigService`).
  - Where the code goes:
    - The draft change stays inside the existing AUTO_DECISION_POLICY block of the draft hook.
    - Lane b's sign-off block goes directly after the AUTO_DECISION_POLICY preview-ack refusal in `signoffRefusals`, before the RATING_PD_MAP preview check. Lane e works after the WORKFLOW_DEFINITION blocks.
  - The fence (above), until it is lifted.
  - **Rollout order.** The activating sign-off of an APPROVE_AND_DECLINE version is 409 `AUTO_DECISION_ROLLOUT_ORDER` unless every approving scheme code ran in an earlier dual-signed DECLINE_ONLY version of the same pack: same jurisdiction and code, a lower version, both signatures recorded.
    - This enforces the order owner decision 1 states, read conservatively, and only for the step that starts approving.
    - The SHADOW → DECLINE_ONLY step is not newly enforced; week-1 behaviour is kept.
    - Whether code should enforce the order at all is recorded as an open question.
  - The existing gates still apply:
    - policy approver + model-risk signer, neither the author, both persons;
    - that model-risk signer's preview-ack;
    - the stale guard.

- **Evaluator** (pure).
  - After `approveWhen` passes, the caps apply:
    - an amount, tenor or PD over its cap ⇒ REFER `APPROVAL_CAP:` naming the cap;
    - a cap's fact unstated ⇒ REFER `NOT_EVALUATED:`.
  - A pack without `approveCaps` keeps its fingerprints, so every existing row's replay still reproduces.
  - `AutoDecisionEvaluator.quote(...)` (below) lives here, so the route and the quote share one rule set.

- **The AUTO_APPROVE write** (`AutoDecisionService`, called from `DecisionService.initiate` before DoA routing, under the route lock + `KeyedLock("auto-decision", ref)`).
  - **Where it sits in `DecisionService`.** Lane b edits only three things there:
    - `routeUnlocked`: the lane call, with `takenOver` extended;
    - the `RouteFacts` that `routeUnlocked` builds;
    - one new private helper placed directly after `evaluateReversalRoute`. Never put it at the end of the class, where lanes e and a add theirs.
  - Leave the `readRoute` and `resolveRoute` bodies alone; lane e adds one line in `readRoute`.
  - Keep the line `if (auto.decided() != null) return auto.decided();` unchanged and in place. Lane a adds one guarded line right after it.
  - One write path serves both outcomes (extract it from `decline`). It writes a `CreditDecision` that is:
    - DECIDED, `decisionMode AUTOMATED`;
    - `decidedBy policy:<code>@<v>`, with `decidedByPolicy` and `policyPackVersion`;
    - `authorisedBy` the two signers;
    - `requiredAuthority` / `deciderRole` = `AUTOMATED_POLICY`.
  - Pins: H.0 rule 5, plus `approveCaps`, the DoA tier the case was checked against, and the standard conditions.
  - Audit `AUTO_DECISION_MADE`: SYSTEM, actor `system.auto-decision`, `deterministic:true`, `modelCall:false`.
  - `LifecycleOutbox.enqueueDecided` runs in the same transaction.
  - Outcome:
    - `APPROVE` when the scheme states no standard conditions;
    - otherwise `CONDITIONAL_APPROVE`, carrying the titles on `conditions` and SANCTION CPs through `ConditionPrecedentService.materializeFromDecision` (actor `system.auto-decision`), as the human decide does.
  - Before an approval is written, three more REFERs:
    - **`APPROVAL_AUTHORITY:`** when the DoA tier the case routes to NOW is above `maxAuthority`, is committee-class, or was lifted by a norm.
      - The tier comes from the ordinary router, run dry: the private `resolveRoute` behind `evaluateReversalRoute`.
      - Run it on a COPY of `exposure.basis()`. `resolveRoute` writes the eligibility, scoped-level and norms keys into the basis it is handed.
      - Hand it to the lane as a lazy supplier on `RouteFacts`.
      - A refusal there, such as ELIGIBILITY_NOT_MET, is a REFER, never a 409 from the lane.
    - **`APPROVAL_ELIGIBILITY:`** when the verdict is not exactly ELIGIBLE. With-exceptions (even overridden) and NO_POLICY go to people.
    - **`STANDING_DECISION:`** when the decision of record is already a binding APPROVE / CONDITIONAL_APPROVE. A re-route over an approval goes to people: H.4's `takenOver` extended.
  - The dry DoA runs only when the pack is APPROVE_AND_DECLINE and the evaluator said AUTO_APPROVE. So OFF / SHADOW / DECLINE_ONLY routes, and every REFER's human route, stay byte-identical.
  - It is idempotent per facts + pack.
  - `replay` reproduces AUTO_APPROVE (today it maps everything except a decline to REFER).
    - The three REFERs above are the lane's checks, not the pack's outcome.
    - Store each one's input on the row (the dry tier, the eligibility outcome, the standing decision id).
    - Replay treats them as it treats a register's REFER today (`byRegister`): the pack's own AUTO_APPROVE is reproduced and the gate's stored input is stated.
  - The human `decide` stays person-only. There is no decide-as-system endpoint.

- **What follows an automated approval** (each change narrow, each asserted).
  - **Origination.** `StatusOfRecord.assertDecidedByAPerson` accepts an AUTOMATED APPROVE / CONDITIONAL_APPROVE only when the row carries all three of:
    - the policy marker;
    - `decidedByPolicy`;
    - `authorisedBy` naming two distinct people.
    The status is then derived APPROVED / CONDITIONALLY_APPROVED, basis LIFECYCLE.
  - **Workflow.** `EvidenceService.closable`: APPROVAL (a humanGate) closes on such a row only through a narrow admission re-fetched from decision.
    - The row must be AUTOMATED, DECIDED APPROVE / CONDITIONAL_APPROVE, and state its policy and its two signers.
    - The trail stays SYSTEM, attributed to `policy:<code>@<v>` with the signers named. There is no new actor kind.
    - Every other humanGate / `D` stage is unchanged.
  - **CAD, sanction letter, limits and MER** follow unchanged. CAD initiate, complete and limit-release stay person gates. Assert one limit release run by people on an automated approval.
  - **QA.** `AutoDecisionQaService.consider` samples CONDITIONAL_APPROVE as AUTO_APPROVE. Today it builds `"AUTO_" + outcome` = `AUTO_CONDITIONAL_APPROVE`, which would never be sampled.
  - **Kill switch.** A suspension REFERs approvals as it does declines.
  - **Notices.** Checked at the week-2 head:
    - `LifecycleNotices.decided` sets no `addressedRoles`. Only `routed` does, from `requiredAuthority`, and an automated decision is never routed, so `AUTOMATED_POLICY` never becomes an addressed role.
    - Assert that an automated approval's internal notice reaches the LIFECYCLE_APPROVED / LIFECYCLE_CONDITIONALLY_APPROVED route roles and the router.
    - Assert that `policy:<code>@<v>` is not addressed as a person. Today it is passed to `people(...)` as `decidedBy`, as it is for declines. If it is addressed, drop the `policy:` marker in `LifecycleNotices.people` (one line, which fixes declines too) and say so.

- **Monitoring, drift, preview and reporting extended to approvals.**
  - `AutoDecisionPreviewService` (step 2):
    - `actedOn` / `modeNote` cover APPROVE_AND_DECLINE.
    - A new `wouldBeApprovalsOfDeclinedDeals` list (with the people's reason codes) sits beside `wouldBeDeclinesOfApprovedDeals`.
    - On the DECISION_OF_RECORD basis pricing is NOT_STATED, so only cases with the lane's stored SHADOW inputs can be approved in a preview. SHADOW first is how the bank builds that evidence.
  - `AutoDecisionMonitoringService` (step 4):
    - the approve rate with numerator and denominator; its basis text no longer says approvals are refused;
    - overrides of automated approvals over automated approvals, counted apart from overrides of declines;
    - QA sampled share and flag rate per outcome;
    - the automated early-delinquency cohort, stated once approvals exist and NOT_STATED otherwise;
    - `assessDrift` on the approve rate.
  - The H.8 `AUTO_DECISIONS` dataset already projects every evaluation row. Assert that an AUTO_APPROVE and an approval override appear. Leave portfolio's `ThemeMDatasets` alone; a missing field is a handoff note, not an edit.

- **Override of an automated APPROVAL** (`AutoDecisionReversalService`).
  - Same endpoint and gates as H.4:
    - X-Actor 400, reason 400, non-person 403;
    - authority at least the tier the case routes to NOW;
    - never the RM of record, never a signer of the pinned or the in-force pack;
    - within `overrideWindowDays`;
    - append-only supersession through the ordinary route + decide.
  - Outcome DECLINE or CONDITIONAL_APPROVE only; APPROVE is 400.
  - 409 `AUTO_APPROVAL_IN_CAD` once any CAD case exists for the application (`CadCaseRepository`).
  - An appeal of an approval is 409 `APPEAL_NOT_APPLICABLE`.
  - Workflow:
    - `fetchAct` (AUTO_DECISION_REVERSED) accepts an AUTOMATED approval.
    - `reopened` on the ACTIVE instance re-arms APPROVAL and every later stage (`rearm`; a BLOCKED later stage refuses).
  - Origination:
    - `StatusOfRecord.derive`'s superseded set includes AUTOMATED approvals.
    - `ApplicationLifecycleService.moveCheck` allows APPROVED / CONDITIONALLY_APPROVED → PENDING_APPROVAL only for a superseded one.

- **Applicant notice of an automated approval is HELD** (conservative default; owner question).
  - `AutomatedDeclineNoticeGate.holdReason` also covers `LIFECYCLE_APPROVED` / `LIFECYCLE_CONDITIONALLY_APPROVED` in AUTOMATED mode.
  - It uses the route flag `holdApplicantWhenAutomated` read per event type, absent = true, so no seeder edit is needed.
  - `…/auto/release-notice` accepts an automated approval:
    - a named non-signer releases it, under the route lock;
    - it is refused while a reversal is OPEN, and for a superseded approval.
  - Internal legs go out as today. Keep the class name and say so in the handoff.
  - **The hold predicate, for lane a's channel status.** One rule, so the channel never shows APPROVED while the applicant's notice is held.
    - `public static boolean holdsApplicantLeg(String decisionMode, String outcome, Boolean holdFlag)`: AUTOMATED, outcome DECLINE / APPROVE / CONDITIONAL_APPROVE, and `holdFlag` not FALSE (null = absent = hold).
      - Its signature and body are fixed by this brief. Place it directly under `FLAG`, away from lane b's edits in `holdReason` / `underReview`.
      - At the week-2 head no AUTOMATED approval can exist, so the same text is the decline-only rule there. A lane that adds the identical text from that head merges cleanly.
    - `public String applicantHoldReason(CreditDecision d)`: the full verdict, combining the predicate, the release record, the under-review state and the route flag. It returns the reason `holdReason` would give, or null.
    - `holdReason` delegates to both. List both signatures in the handoff.

- **H.7 calculator quote.** The quote is indicative and recorded, and never a decision.
  - **`GET /decision/api/auto-decision/quote/context?jurisdiction=`** returns:
    - the pack in force: code, version, mode, suspended;
    - its schemes: code, label, currency, cap, `approveCaps`, standard conditions;
    - the facts that may be entered.
  - **`POST /decision/api/auto-decision/quote`** takes `{jurisdiction, currency, amount, segment, scheme, facilityType?, sector?, tenorMonths?, collateralValue?, secured?, collateralType?, ratios?{KEY:n}, rating?{grade?,pd?}, subjectRef?}`.
    - **Who may quote:**
      - X-Actor required (400).
      - A person holding a new `AUTO_DECISION_QUOTE` (`auto-decision-quote`: RM, RM_HEAD, CREDIT_OFFICER, CREDIT_HEAD). A non-person is 403.
      - In `ProtectedAction`, insert it directly after `AUTO_DECISION_QA_REVIEW`, ending with a comma, so no neighbour's line changes.
    - **Input refusals (400):**
      - an unknown key;
      - a non-numeric figure;
      - a ratio outside `StandardRatios.KEYS`;
      - any evidence flag (spreadConfirmed, kycVerified, screeningClear, rating.confirmed …). Evidence flags are listed "to be evidenced", never entered.
    - **Eligibility:**
      - The jurisdiction's ACTIVE `ELIGIBILITY_POLICY` via `UpstreamClient.mastersStrict` (502 on an outage).
      - Run through `EligibilityEvaluator` over the entered facts, with spreadConfirmed unstated.
    - **Policy:**
      - The pack IN FORCE only, read strictly: 502 on an outage, and nothing is recorded.
      - `AutoDecisionEvaluator.quote` runs scope, cap, decline, approve and caps.
      - Every `requiredEvidence` item is reported TO_BE_EVIDENCED, never true.
    - **Outcomes:**
      - `INDICATIVE_DECLINE` under DECLINE_ONLY / APPROVE_AND_DECLINE, when a decline rule holds or a HARD eligibility rule fails. It carries the DECLINE_REASON `customerText` of ACTIVE codes only (`ReasonCodeGuard`; otherwise REFER).
      - `INDICATIVE_APPROVE` only under an ACTIVE APPROVE_AND_DECLINE pack, with the standard conditions. With the fence up there is none.
      - Otherwise `REFER`, with the reason:
        - OFF / SHADOW / no pack: people decide;
        - an approval-shaped result under DECLINE_ONLY: APPROVAL_NOT_AUTOMATED;
        - suspended, or the switch unreadable: SUSPENDED;
        - a fact not entered: NOT_EVALUATED, never 0.
    - The amount is the request only. The quote says that the route adds the obligor's other live exposure.
    - **Recording:**
      - Append-only, in `auto_decision_quotes`.
      - The reference is `"ADQ-" + id`, set in the same transaction right after the insert, from the persisted id: no counter, no lock.
      - Add `"ADQ"` to `PromptNormaliser.PREFIXES` in its alphabetical place on the existing first line (between `"ACCOUNT"` and `"AMD"`), without re-wrapping the list; lane d inserts `IND` the same way. `e2e_llm_cassette` fails if it is missing.
      - Do NOT bump `PromptNormaliser.VERSION`, even though that suite's hint says to:
        - every committed cassette under `cassettes/` carries `normaliser` pn-3, and `LlmCassetteSelfCheck` refuses any other value;
        - no stored prompt holds an `ADQ-` token, so every key still recomputes.
        Say so in the handoff.
      - The row holds the inputs labelled ENTERED, the pack and eligibility pins, the rule results and a fingerprint (same inputs + pins ⇒ same fingerprint).
      - `modelCall:false`, `notADecision:true`.
      - Audit `AUTO_DECISION_QUOTED` (HUMAN).
    - There is no personal-data field (`subjectRef` is a reference pattern), so no G3 catalog entry.
    - There is no check-then-act, so no lock is needed.
  - **Reads:**
    - `GET …/quotes` returns the caller's own quotes.
    - `GET …/quotes/{id}` returns one of the caller's own (anyone else's is 404).
    - `GET …/quotes/{id}/replay` writes nothing.
    - `GET …/quotes/{id}/print`:
      - Renders through a NEW public `PrintService.indicativeQuote(...)`. That method escapes every value itself and calls the private `standalone`, which stays private and unchanged, so the nonce CSP stays the first element of head.
      - The page is headed "INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER", with the pack version and the evidence still to be shown.
  - A quote never writes a credit decision, an automated-decision row, an eligibility assessment, an outbox row or a notice.

- **Contract with lane a.**
  - Do not change `DecisionService.initiate(reference, actor)`. Keep the `auto.decided()` return line in `routeUnlocked` in place.
  - `GET /decision/api/decisions/{ref}/auto-decisions` may only gain keys.
  - Keep the existing refer-reason prefixes (`OUT_OF_SCOPE:`, `MISSING_EVIDENCE:`, `NOT_EVALUATED:`, `SUSPENDED:` …). List the new ones in the handoff (`APPROVAL_CAP:`, `APPROVAL_AUTHORITY:`, `APPROVAL_ELIGIBILITY:`, `STANDING_DECISION:`).
  - The hold predicate and `applicantHoldReason` (above), with the signatures fixed.
  - `scripts/_auto_decision_harness.py` (below). It is a stable module lane a imports inside try/except. Lane a reports its AUTO_APPROVE section SKIPPED when the import fails or an APPROVE_AND_DECLINE activation is refused.
  - `AutoDecisionProvenance` / `AutoDecisionLog` in `EligibilityCard.tsx` keep their export names and props (`{ d }`, `{ reference }`). Lane a reuses them without editing them.

- **UI.** No AI badge anywhere; provenance is DETERMINISTIC · POLICY.
  - **Deal Workspace.** All of it goes inside `AutoDecisionGates.tsx`, plus `AutoDecisionProvenance` / `AutoDecisionLog` in `EligibilityCard.tsx`.
    - There are no `DealWorkspace.tsx` mount edits: lane a mounts near CaseHeader, lane e after PricingCard, and lane d edits only the eligibility table.
    - An *Automated approval · people's review* card shows:
      - `DETERMINISTIC · POLICY <code> v<n>` with both signers;
      - the conditions and the QA state;
      - *Override…* and *Release applicant notice…* GateButtons, each showing `…/auto/gates`' reason before the click.
  - **New screen** `pages/AutoDecisionQuote.tsx` (key `autodecisionquote`, GROUP_ASSESS like `raroccase`).
    - Register it next to its relative, never at a file's tail:
      - `screens.ts`: right after `S("raroccase", …)`;
      - `screen-loaders.ts`: right after `raroccase`;
      - `case-stages.ts`: its own `autodecisionquote: "modules",` line directly under the `raroccase` line;
      - `workbenches.ts`: a `wb-pipeline` tab "Quick decision", right after "Quick price";
      - `role-scope.ts`: items for RM and RM_HEAD.
    - The new `api.ts` namespace `autoDecisionQuote` goes directly after `autoDecisionMonitor`, never at end of file.
    - No `CODE_DOMAINS`, `Masters.tsx` or `config-forms.tsx` edit: lane b adds no master and no code domain.
    - On screen:
      - PageHeader; `Field` + `term()`;
      - the outcome as a StatusChip with "Indicative — not a decision";
      - rule and evidence DataTables;
      - *Print / PDF* via `printing.openHtmlWindow`;
      - My recent quotes.
  - **Pinned navigation counts, for this branch only.** Lane b owns the `wb-pipeline` WANT row and states its delta (+1 screen, +1 tab) in the PR.
    - Edit these on lane b's branch:
      - `workbench-selftest.mjs`: 86 → 87 nav screens and tabs (L118–121, L275), the `wb-pipeline` WANT row (L79), and the RM `workbenchTabs("wb-pipeline", rm)` row (L164);
      - `case-rules-selftest.mjs`: 89 → 90 (L111–113);
      - `nav-baseline.json`: `autodecisionquote` added to the `add` delta of each persona that can open it;
      - `scripts/case_nav_needles/foundation.json`: only the needles whose text lane b changes, such as the RM role-scope line.
    - The integrator recomputes the merged totals and regenerates the baseline and needles; they are never hand-merged.
  - **Monitoring screen:** approvals.
  - **Rule-pack sign-off:** the declined-deal approvals list and the rollout-order / fence reasons.
  - **`docs/UI-CONTRACT.md`:** the automated-decision provenance rule, as a new §3.8 after "3.7 AI off-switch". Lane c's RTL text goes elsewhere.

- **e2e.**
  - **Shared harness** `scripts/_auto_decision_harness.py`.
    - It lands in the first commit. It is built on `_knowledge_harness`, goes through the gateway and binds no port.
    - It works at the week-2 head for SHADOW / DECLINE_ONLY. Its API is fixed and listed in the handoff:
      - `policy(mode, schemes=None, **over)` → payload.
      - `activate_policy(mode, payload=None, jurisdiction="IN-RBI")` → the active pack.
        - The author is not either signer, and all three are persons. The model-risk signer records the preview-ack.
        - For APPROVE_AND_DECLINE it first activates a DECLINE_ONLY version of the same schemes when the line holds none.
        - It raises `PolicyRefused(status, message)` when config refuses (at the week-2 head an APPROVE_AND_DECLINE draft is 400).
      - `make_ready_deal(tag, scheme, amount=None)` → ref: KYC / screening clear, the spread confirmed by a second person, the rating confirmed, priced, and the price accepted by an RM (`POST /risk/api/risk/{ref}/pricing/accept`).
      - `probe_thresholds(ref)`: the deal's own confirmed ratios / PD, read first, from which every threshold is taken.
      - `figures(ref)`: rating, pricing, capital and spread, for byte-identical comparisons.
      - `with_eligibility_policy(scheme)`, `retire_eligibility(key)` and `restore_off(jurisdiction)` (a dual-signed OFF head), all safe in `finally`.
    - It uses a suite-only scheme code and a scheme-scoped ELIGIBILITY_POLICY.
  - **`e2e_auto_decision_approve.py`:**
    - **Validator**, 400 at draft / 409 at sign-off:
      - no approving scheme;
      - each of the ten evidence items missing;
      - `approveCaps` missing, above the cap, or in another currency;
      - AUTO_APPROVE not sampled, or a rate of 0;
      - `bureauOnlyCap`;
      - an advisory fact.
      - Also: a DECLINE_ONLY pack with `approveWhen` and no `approveCaps` still validates.
    - **Activation:**
      - the rollout-order 409;
      - the preview-ack 409;
      - an author or non-person signer 403;
      - with the fence still up: the fence 409 and nothing past step 1.
    - **AUTO_APPROVE lands:**
      - APPROVE and CONDITIONAL_APPROVE, with conditions + SANCTION CPs, the pins and both signers;
      - origination APPROVED / CONDITIONALLY_APPROVED, basis LIFECYCLE;
      - workflow APPROVAL closed, attributed to the policy, the cursor moved on;
      - CAD → limit release run by people;
      - the internal notice to the route roles and the router, and `policy:` not addressed as a person.
    - **REFER**, with the route byte-identical to the human route, for:
      - price not accepted;
      - a deviation;
      - eligibility exceptions;
      - a tier above `maxAuthority`;
      - a norm breach;
      - each cap;
      - the kill switch;
      - a re-route over an approval.
      - Also: DECLINE_ONLY still REFERs `APPROVAL_NOT_AUTOMATED`.
    - **Idempotence and replay:**
      - an idempotent re-route;
      - replay reproduces, including each approval-gate REFER;
      - the human decide 403s `system.auto-decision`.
    - **QA:**
      - the hash recomputed at the pinned rate;
      - CONDITIONAL_APPROVE sampled;
      - the confirm / flag gates.
    - **Monitoring:** reconciles with the rows; the approve-rate drift alert.
    - **Override of an approval:**
      - authority, window;
      - RM / signer 403; APPROVE 400; after CAD 409; appeal 409;
      - the automated row byte-identical;
      - origination PENDING_APPROVAL, then the people's decision;
      - workflow re-armed.
    - **Applicant notice:** held, then released; `holdsApplicantLeg` / `applicantHoldReason` agree with the notice row.
    - **Reporting:** the AUTO_DECISIONS row.
    - **Figures of record:** rating, pricing, capital and spread byte-identical before and after the approval and the override.
  - **`e2e_auto_decision_quote.py`:**
    - the 400 / 403 refusals;
    - each mode's outcome (OFF, SHADOW, DECLINE_ONLY, APPROVE_AND_DECLINE, suspended), with the rule results recomputed in Python;
    - evidence TO_BE_EVIDENCED, never true;
    - a fact not entered is NOT_EVALUATED;
    - the customer text;
    - a stable fingerprint, and replay;
    - print: the CSP first, and a planted `<script>` in `sector` escaped;
    - nothing else written: decision / automated-decision / eligibility / outbox / notice counts, and a baseline deal's figures and history, byte-identical;
    - quote latency reported (median / max of 10), not gated.
  - **Existing suites** (update, never delete): in `e2e_auto_decisioning` (~L113) and `e2e_auto_decision_preview` (~L138), "APPROVE_AND_DECLINE is 400" becomes "400 unless the approval rules hold". The bureau-only refusal stays.
  - **PostgreSQL race.** Write the AUTO_APPROVE race in `e2e_postgres_profile` §5 as its own block, `4i-b`, directly after the 4i block's OFF restore and before section 6. It uses two instances and must produce one decision, reusing 4i's dual-signed DECLINE_ONLY version for the rollout order. Run it if time allows.
  - **Browser:** extend `auto_decision_ui.mjs` and add `auto_decision_quote.mjs`.
  - **Registration:** both suites in `run_regression.py`, inserted directly after `e2e_auto_decision_preview` (L278). Do not append: `e2e_lifecycle_rekyc` stays last.

- **Migrations.**
  - decision-service `V99.8.220`, on both lines: `auto_decision_quotes`, with `reference` nullable plus a unique index (set right after the insert), and an index on (`requested_by`, `created_at`).
  - Nothing else is expected. If needed: config `V2.220`, origination `V106.220`, workflow `V1.220`.

- **Shared docs and generated files.**
  - `docs/DEPLOYMENT-HA-DR.md` §4: one row for the automated lane ("one automated decision per application, pack version and facts", `KeyedLock("auto-decision", ref)` under the route lock, approvals included), directly after the "routes and decides never interleave" row.
  - No new HTTP client and no prompt are expected. If one is added, run `gen_http_client_inventory.py` / `build_sbom.py` locally only to verify. The integrator regenerates `docs/HTTP-CLIENT-INVENTORY.md` and `sbom/` after the merge; they are never hand-merged.
  - Proposed CLAUDE.md text goes in the handoff.

- **Conservative defaults.** Record each under Decisions taken and as an open question:
  1. Approvals require every evidence item, plus `pricingAccepted` and `noDeviations`.
  2. `approveCaps` is mandatory, including `maxAuthority` against the dry DoA tier; never committee-class.
  3. Eligibility must be exactly ELIGIBLE.
  4. Standard conditions ⇒ CONDITIONAL_APPROVE.
  5. Never over a standing approval.
  6. Rollout order is enforced only for the APPROVE_AND_DECLINE step, as the reading of owner decision 1. Open: should code enforce it at all, and should SHADOW → DECLINE_ONLY be enforced too?
  7. No QA-rate floor in code.
  8. The applicant leg of an approval is held until it is released.
  9. Override only before CAD, to DECLINE / CONDITIONAL_APPROVE; no appeal of an approval.
  10. APPROVAL closes through the narrow re-fetched admission, not a per-stage opt-in in WORKFLOW_DEFINITION.
  11. `bureauOnlyCap` stays refused.
  12. Quote:
      - the pack in force only;
      - entered facts, no reads of record;
      - person-only;
      - an outage is 502;
      - no channel / SERVICE quoting.
  13. APPROVE_AND_DECLINE stays behind the activation fence until the override, the held notice and the write are green together.
  14. Every new validator rule applies only to APPROVE_AND_DECLINE packs.