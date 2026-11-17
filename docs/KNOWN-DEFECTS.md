# Known defects — open, scoped, and deliberately not yet fixed

Every entry here was **found by a verifier and reproduced**, not speculated about. An entry stays
until a commit closes it *and* an e2e assertion would fail if it reopened. The point of the file is
that a known defect which lives only in a conversation is a defect that will be rediscovered at
full price — this repository has already paid that twice.

Ordered by consequence, not by effort.

---

## D1 — `audit.ai` is stamped on ~20 paths where, in the shipped default configuration, no model is called

**Severity: high — it is the platform's central claim.**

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

Running Auto-score on an already-confirmed `ratingModelOfRecord` instance silently sets it back to
DRAFT, so the next `/rate` drops the authoritative grade from the model of record back to the
scorecard. No warning, no refusal, and the screen that triggered it says nothing. Either the call
should refuse on a CONFIRMED instance, or it should state plainly that it is unwinding a
confirmation — which is a governed act and currently reads as a refresh.
