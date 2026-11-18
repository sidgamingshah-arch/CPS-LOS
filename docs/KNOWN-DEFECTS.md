# Known defects — open, scoped, and deliberately not yet fixed

Every entry here was **found by a verifier and reproduced**, not speculated about. An entry stays
until a commit closes it *and* an e2e assertion would fail if it reopened. The point of the file is
that a known defect which lives only in a conversation is a defect that will be rediscovered at
full price — this repository has already paid that twice.

Ordered by consequence, not by effort.

---

## D1 — `audit.ai` stamped where, on the shipped default configuration, no model is called

**Severity: high — it is the platform's central claim. CLOSED.**

**39 `audit.ai` call sites across six services became 5.** (An earlier version of this line said 53. That counted javadoc and comment mentions of `audit.ai(..)` alongside real calls — `git grep -c` does not know the difference and neither did I. This file exists to be exact, so: 53 matching LINES, 39 of them calls.) Each survivor stays `audit.ai` on
proof, not assumption: its event is written only inside a branch that a usable `LlmResult` is
required to enter, so on `provider: none` the event is not written at all. `WorkflowEngine` and
`WorkItemService` are the exception worth knowing — their `audit.ai` is selected by the CALLER'S
declared actor type, and rewriting it to SYSTEM would contradict the `WorkflowTransition` row and
the stage's `completedByType`, erasing a real AI act. Under-claiming is a trail lie too.

Everything else routes through one new primitive, `AuditService.advisory(modelCalled, capability,
…)`, which follows the branch that actually ran and keeps `capability` AND `modelCall` on the
detail of BOTH branches — `audit.engine` stamps the actor as the literal `"engine"`, so the naive
rewrite would have silently dropped the governed capability and left a SYSTEM advisory event that
no longer joins to the AI_GOVERNANCE master that permitted it.

**What makes this verified rather than merely done.** The round's first pass proved only half the
contract — that a no-model run stamps SYSTEM. Nothing proved that `advisory(true, …)` yields AI
when a model genuinely answers, so a regression that stamped SYSTEM *even on a real model call*
would have passed all 137 suites. `scripts/e2e_llm.py` is the only suite in the repo that runs with
a provider CONFIGURED; all seventeen of its advisory events are now opted into its attribution
contract, which asserts both branches (configured → `actorType` AI, actor = the capability,
`modelCall` true; `none` → SYSTEM/`engine`, `modelCall` false, capability retained).

Three further gaps closed with it, each found by a refutation lens rather than by the gate:
`CreditProposalService.preview` made up to five real model calls against a named deal and wrote NO
audit event at all; `FACILITY_ROUTED_FROM_DOC` — the one site whose class changed unconditionally,
on every run and every provider — was asserted nowhere; and three `run_regression.py` manifest
descriptions still CERTIFIED events as AI that are now SYSTEM, which the regression report
reproduces verbatim into a regulator-facing artefact.

Reopening any of it fails `e2e_llm` (279), `e2e_doc_routing` (32), `e2e_proposal_format` (53),
`e2e_audit_attribution`, or one of the twelve service suites the units amended.

<details><summary>The defect as originally found (kept for the record)</summary>

`config/llm.yml:43` ships `provider: ${HELIX_LLM_PROVIDER:none}`, and `NoneLlmClient` is what every
capability resolves to by default. Each of these services' advisory paths branches on whether a
model actually answered, records the outcome as `llmDrafted` in its own audit detail — and then
stamps `audit.ai(...)` either way. So on the configuration the regression, the demo and any
evaluation deployment run under, the append-only trail records `actorType = AI` for runs in which
nothing but deterministic Java executed.

This is the same defect unit 2 of the seam-defect round was assigned and closed in `ModelEngine`
(`MODEL_SUGGESTED` is now `audit.engine` with `modelCall: false`). It was closed there and nowhere
else.

Why it matters more than a mislabelled field: a false AI attribution is worse than no attribution.
It manufactures evidence of a model decision that never happened, on a platform whose stated
promise is that the trail distinguishes HUMAN / AI / SYSTEM — and an examiner reading it would see
proof of exactly the thing the product promises does not occur.

**Sites** (each already carries `llmDrafted` in its detail, which is the fix's own input):

| Service | File |
|---|---|
| copilot | `CopilotService` |
| counterparty | `GroupIdentificationService`, `UboService`, `ScreeningService` |
| decision | `GroupInsightsService`, `CadDocAiService`, `CovenantIntelligenceService` (×2), `ClientPlanningTemplateService`, `CreditProposalService`, `CommentaryService`, `DocGenService` |
| origination | `CollateralIntelligenceService` (×2), `DocIntelligenceService` (×4), `BankingAsrService`, `OriginationService` |

**The fix**, uniformly: `llmDrafted ? audit.ai(capability, …) : audit.engine(…)` with
`modelCall: false` and the governed `capability` key retained on both branches — a SYSTEM-stamped
event must still be joinable back to the AI_GOVERNANCE master that authorised it. `ModelEngine`'s
`suggestDetail(...)` is the worked example.

**Why it is not in this round.** Flipping ~20 stamps moves `actorType` from AI to SYSTEM on events
that existing suites across the 133-suite gate assert directly. Those assertions encode the current,
wrong behaviour and must change with it — but which ones break is only discoverable by running the
full gate, iterating, and re-running. That is a round of work with its own verification, and
bundling it into a round whose subject was five different defects would have made both unauditable.
It is the next round's first item.

**Related, and reported by the same verifier:** every green run of every advisory-invariant
assertion in all 133 suites was made with **no model in the loop**. What those assertions prove is
that the *deterministic fallback* path leaves authoritative figures untouched. The thing the
product most needs proven — that a real model's output cannot reach a figure of record — is
unproven by construction and cannot be proven by this suite set as configured. Closing that needs a
CI lane with a real or recorded provider. Note the dependency: D1's fix makes the trail honest about
which branch ran, which is a precondition for a recorded-provider lane meaning anything.

---

</details>

---

## D2 — `StandaloneScorer`'s `> 0` guards are now redundant and hide the fix beneath them

**Severity: low. CLOSED** — guards dropped; availability is now tested as `spreadConfirmed` + key
presence + `StandardRatios.undefinedKeys`, exactly the rule `ModuleSourceResolver` applies to a
`RATIO:*` parameter. Reopening it fails `scripts/e2e_ratingmodel.py` section 5, which scores two
deals that both publish `CURRENT_RATIO = 0.0` and asserts the genuine zero takes its -15 while the
undefined one contributes nothing — and that the two therefore recommend different scores, where
pre-fix they were identical.

`StandardRatios.undefinedKeys()` now lets a consumer tell safeDiv's fallback from a figure, which is
the remedy unit 2's verifier proposed for the undefined-vs-zero conflation. The `> 0` guards inside
`StandaloneScorer` were written as a workaround for its absence and should be dropped, so the
scorer reads a genuine zero as the signal it is. Advisory path only — no authoritative figure moves
either way, which is why it is low rather than a correctness item.

---

## D3 — authored `FINANCIAL_TEMPLATE` ratios have no undefined-denominator story

**Severity: low, but it is the same shape as a defect that was high. CLOSED (in part — see below).**
`FormulaEvaluator.evalRoundedFigure` now reports whether a published figure rests on a substituted
fallback, observed at evaluation time rather than re-derived from the formula, and discounting a
substitution inside the untaken branch of an `IF` so that the one formula shape which HANDLES the
zero case is not reported as the undefined one. `OriginationService.mergeTemplateRatios` OMITS an
undefined authored ratio instead of publishing `0.0`, which lands on the presence test every
consumer already applies. Reopening it fails `scripts/e2e_fintemplate.py` section 3b.

Still open, and deliberately not invented here: a template cannot DECLARE its own convention for
the zero-denominator case (the `coverage()` 99.0 analogue). That needs a new field on the
`FINANCIAL_TEMPLATE` payload and therefore a governed master change. An author can already write
the intent explicitly today as `IF(TOTAL_DEBT > 0, PROMOTER_NET_WORTH / TOTAL_DEBT, 99)`. The
authored DERIVED LINES are also untouched: a derived line goes into the CHART, every chart consumer
reads it with `getOrDefault(key, 0.0)`, so there "absent" and "zero" are already the same value and
omission buys nothing — that needs an `undefinedKeys`-shaped side channel on the chart itself.

`StandardRatios.undefinedKeys()` speaks only for the standard set it defines. A template ratio's
denominator is authored config, and its own evaluator owns that question — so an authored ratio with
a zero denominator still publishes whatever its fallback is, indistinguishably from a real figure.
Nothing today scores a mandatory parameter off an authored ratio, which is the whole of why this is
low. That is a property of current configuration, not of the code.

---

## D4 — `/model/suggest` resets a CONFIRMED instance to DRAFT unconditionally

**Severity: medium. CLOSED.** `/suggest` and `/resolve` now REFUSE 409 on a CONFIRMED instance:
neither can carry accountability for destroying a sign-off (`/suggest` is `audit.engine`/SYSTEM by
design and its actor is a header default, not a signature; `/resolve` takes no `X-Actor` at all).
`answer` / `adopt` / `discard` — already named-human acts — instead CLEAR the sign-off and stamp
`MODEL_CONFIRMATION_WITHDRAWN` (HUMAN) naming whose confirmation was withdrawn, the composite that
was signed, and that the grade of record falls back to the scorecard. No deal is trapped: the
refusals lift once a named human withdraws. Reopening it fails `scripts/e2e_model_of_record_gate.py`
section 8b, which asserts both directions — the refusals leave grade/pd/modelScore byte-identical,
and the audited withdrawal really does drop the grade to the scorecard.

<details><summary>The defect as originally found (kept for the record)</summary>

Running Auto-score on an already-confirmed `ratingModelOfRecord` instance silently sets it back to
DRAFT, so the next `/rate` drops the authoritative grade from the model of record back to the
scorecard. No warning, no refusal, and the screen that triggered it says nothing. Either the call
should refuse on a CONFIRMED instance, or it should state plainly that it is unwinding a
confirmation — which is a governed act and currently reads as a refresh.

</details>


---

## D5 — every advisory-invariant assertion in the gate has only ever run with no model in the loop

**Severity: medium. OPEN — and it is now the most significant thing on this list.**

`config/llm.yml` ships `provider: none`, so the 137-suite gate exercises the DETERMINISTIC FALLBACK
of every advisory path. What those assertions prove is that the fallback leaves authoritative
figures untouched. The thing the product most needs proven — that a REAL model's output cannot
reach a figure of record — is unproven by construction and cannot be proven by this suite set as
configured.

D1's closure changes what it would take. Before it, a recorded-provider lane would have been close
to meaningless: every advisory event was stamped AI regardless, so the trail could not distinguish
"a model answered" from "the fallback ran", and a lane with a real provider would have asserted the
same strings as a lane without one. Now `modelCall` and `actorType` genuinely follow the branch,
and `e2e_llm.py` already drives all seventeen capabilities against a mock provider and asserts both
branches — so the remaining work is to run a lane with a RECORDED (or real) provider and assert the
figure invariants there, not to build the observability from scratch.

What it needs: a CI lane setting `HELIX_LLM_PROVIDER` to a recorded-cassette client, the cassettes
themselves, and the existing advisory-invariant assertions re-run under it. The assertions do not
need rewriting; they need a second configuration to run in.

## D6 — the CLAUDE.md recipe for checking a deployed `helix-common` silently returns nothing

**Severity: low, but it misleads in the worst direction.** CLAUDE.md documents

    unzip -p <svc>/target/<svc>.jar BOOT-INF/lib/helix-common-0.1.0.jar > /tmp/hc.jar
    unzip -p /tmp/hc.jar com/helix/common/<pkg>/<Class>.class | javap -p /dev/stdin | grep <method>

to confirm which `helix-common` a service actually embeds. Piping a class file to `javap` through
`/dev/stdin` produces NO output in this environment — so the check reads as "my change was not
deployed" exactly when it was, which is the opposite of the conclusion the recipe exists to let you
draw safely. Extract to a real file instead and `javap` that. Fixed in CLAUDE.md.


---

## D7 — six advisory DTOs do not expose their own drafting flag, so the UI cannot be honest on both branches

**Severity: low. OPEN, and the remaining residue of D1.**

`doc-intel`'s checks / normalise / translate responses, and the RAG, macro-impact and
pricing-optimiser advisory outputs, all carry an `advisory` note but **no `llmDrafted` field**. Their
backends stamp `audit.advisory(llmDrafted, …)`, so the fact is known server-side and simply not
published — which leaves the screen with no honest way to label the lane per object. Those six chips
now read `ADVISORY` (true on the shipped `provider: none` default) instead of the hard
`AI · advisory` they carried, which was false on every default deployment.

That is the best the client can currently do, not the right answer. **The fix is one field per DTO:**
expose `llmDrafted` beside the existing `advisory` note, and each chip becomes a `ProvenanceBadge
modelDrafted={…}` which is then correct on BOTH branches rather than on one. Until then the label
under-claims on a configured deployment — the mirrored defect, knowingly accepted here and written
down rather than hidden, because the alternative (keeping the AI claim) is wrong far more often.

Verified absent, not assumed: `grep -rn 'llmDrafted' origination-service/src/main/java/com/helix/origination/dto/`
and the same over `RagAssessment` / `MacroImpactAssessment` return nothing.

Chips that legitimately KEEP their AI badge, because their event only exists when a model answered:
`RiskNotes` (`RISK_NOTE_AI_DRAFTED`), `RatingExplain` (`RATING_EXPLANATION_NARRATED`), `Annexures`
(`ANNEXURE_AI_DRAFTED`). `DocGen`'s clause chip and `DealWorkspace`'s extraction chip are already
per-row conditional on real persisted provenance.

---

## The lesson this file exists to carry: a list-shaped brief produces list-shaped fixes

Four units, three rounds, one pattern. Every unit fixed the sites it was *named* and left the same
defect standing **in the same file**, usually within a few lines:

| What was fixed | What was left, where |
|---|---|
| `CreditProposalService`'s commentary claim (line 455) | the headline provenance bullet (line 835) asserting "AI-assisted" on **every** proposal in every format |
| `Committee.tsx`'s `GovFlow` (line 130) | the button on **line 131** reading "Generate sanction letter (AI draft)" |
| `WorkflowEngine.record()`'s stamp | `materialise`'s, **two methods above the resolver's own helper** |
| `TaskController`'s "never trust the body" instinct | its own second, divergent copy of the rule |
| `spreadFromExtraction`'s cell provenance | the period caption `AI-DRAFT`, **nine lines below** the flag that would make it truthful |
| the collateral `extractedBy` literal | the byte-identical covenant one, in another service |

A false-attribution claim is a **CLASS**, not a set of coordinates. Briefing it as a checklist gets
the checklist done and nothing more — which is a flaw in the brief, not in the units, and it
repeated until the brief changed. Sweep the file for the class; cite the list only as examples.

Two corollaries worth keeping:

**An assertion can certify the defect.** `e2e_llm` asserted
`extractedBy.startswith("ai:")` *unconditionally*, pinning a literal the service wrote on every run
including from the deterministic fallback parser. It looked like coverage and was locking the lie
in. An assertion that passes on both the fixed and the broken code is worse than none, because it
is counted.

**The mirror is the same defect.** Three separate fixes in this round over-corrected into
under-claiming — hard-coding the deterministic lane on two-branch UI paths, computing a document's
`llmDrafted` without looking at the commentary woven into it, stamping `engine:` in a parser that
runs on both branches. Recording SYSTEM for work a model really did hides a real model decision
exactly as recording AI invents one. Every provenance fix needs an assertion **per branch**, or it
closes one direction and opens the other. The certificate case proves the rule: the per-branch
assertion was written minutes before it failed, and what it caught was the fix shipping beside it.
