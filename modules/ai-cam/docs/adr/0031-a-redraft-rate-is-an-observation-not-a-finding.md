# ADR-0031 — A redraft rate is an observation, not a finding

**Status:** accepted · **Date:** 2026-09-08
**Amends:** ADR-0020 (removes a rule) · ADR-0030 (demotes a signal to an observation)

## Context

Two of this platform's screens rested on one sentence, written in
`lifecycle.py` and repeated in `findings.py`, ADR-0030, the README and
`contracts.md`:

> *"Rolled up per section CODE, a high hand-rewrite rate is the strongest
> available evidence that a PROMPT is weak."*

It is not evidence of that. It is a **cause asserted as arithmetic**, and the
platform holds itself to a higher standard than that everywhere else. `verify.py`
refuses the identical move, in as many words:

> *"Stated as what is KNOWN: these figures match no fact extracted for this
> section. Whether they appear in a source document the extractor did not reach
> is a question only the generation-time check can answer, and claiming the
> stronger finding would make a retrieval shortfall look like a fabrication."*

What the number measures is that **the signed text was not the model's draft**.
At least six things produce that, and only one of them is a wording defect:

1. **The evidence was not there.** No prompt can source a figure from a document
   nobody uploaded. The prompt writes `[not provided]` exactly as instructed, and
   the analyst types the real figures afterwards — the platform working as
   designed. The bank has a whole Data Gaps annexure about this.
2. **The section is inherently judgemental.** A recommendation or a risk view is
   the accountable officer's opinion, and no prompt can write an opinion someone
   will sign as their own. `fixed_format` is the wrong proxy for this: it is about
   mandated tables, and a narrative section can be pure judgement.
3. **The model was unavailable** and the offline stand-in drafted placeholder
   prose.
4. **The credit committee asked for a change**, which is evidence about the
   committee.
5. **The format mandates content from systems the platform does not read** —
   group structure, sanction terms, security.
6. **One prolific analyst rewrites everything**, so the rate is about them.

The consequence was not academic. `findings.py` reported *"Financials at a Glance
is rewritten by hand on most memos"*, attributed it to **Configuration**, and
gave the action *"open the prompt; compare each industry variant with its base"*.
For a section whose source documents were absent on most of those memos, that is
the wrong person being sent to fix the wrong thing — while the actual problem,
document collection, is owned by Credit.

## Decision

**The number is reported as an observation, with its explanations deducted per
run and the readings of the remainder stated in the plural. It names no owner, no
action, and it ranks nothing.**

### 1 — Why it cannot be a finding

This platform defines a finding as *a number **and** the rule that produced it,
its threshold, its denominator, **who owns it**, **what to do**, and the exact
transactions behind it* (ADR-0020). A measurement whose cause is genuinely
ambiguous cannot supply an owner or an action. It was therefore never a finding;
it was an observation wearing a finding's clothes, and the clothes are what did
the damage.

So `_rewritten_by_hand` is **removed** from the findings engine — the rule, its
`cleared` line and its `not_assessed` line. The cleared line has to go too: *"no
narrative section is rewritten by hand on most memos"* is a claim about prompt
quality in the same way the finding was, just with the opposite sign.

Nothing actionable is lost. `_finalised_on_an_incomplete_pack` already reports a
memo signed while a required document was missing, as **blocking**, owned by
**Credit** — which is the genuinely actionable half of what the de-confounding
below discovers.

### 2 — Two of the six causes can be deducted, exactly

Both are facts about a particular **run**, which is why the join could not happen
where the rate was computed: the output service knows the signed text was not the
model's draft and cannot know why; orchestration knows why and cannot see the
signed text.

| deduction | how |
|---|---|
| `missing_evidence` | the prompt's declared `source_doc_types` ∩ `Run.gaps[].doctype_code` — both snapshotted, so a prompt whose sources were widened since does not change what this run was drafted from |
| `drafted_offline` | `checks.structure.drafted_offline`, which `findings.py` already honours in its structure rule and which the redraft rate never got |

`lifecycle.summarise` therefore emits a **per-(run, section) redraft list** beside
the rate. It already loaded every input needed — cams with `run_id`, sections with
`section_code`, versions with `source` *and* `created_by` — and was simply rolling
them up a step too early.

Three details are load-bearing:

- **Each redraft is attributed to ONE cause**, the first that applies in `CAUSES`
  order, so the explained counts and the remainder always add back to the total.
  A breakdown whose arithmetic does not close is one a reader will correctly stop
  trusting.
- **Evidence absence outranks the stand-in** in that order, because it is the more
  informative explanation: it points at document collection, which is somebody's
  actual job.
- **A section that declares no source documents cannot be explained away.** An
  empty intersection is not an absolution, and `declared and declared & gapped`
  is what stops one.

### 3 — The third cause the platform CAN separate: one person

Among the *unexplained* redrafts, `rewriters` gives the distinct authors. Where
that is one person, the observation says so and stops: the number is about that
analyst's style, not about what the bank published.

This is the same confound that makes a per-analyst style profile hard to justify,
seen from the other side — and it is why the existing per-section-code rate could
never have served both purposes. One number cannot simultaneously mean "this
prompt is weak" and "this analyst has a voice".

### 4 — The remainder gets readings, plural

With the evidence present, a real model, and the rewriting spread across a desk,
what is left is **either** a wording defect **or** a section that is the analyst's
own judgement. The platform cannot tell which, so it says both and does not
choose. An administrator knows which of their own sections are judgement calls;
the recurring-requests cluster beside it usually settles it in seconds.

A UI that rendered only the first reading would be the discarded claim
reintroduced as a layout decision, so the front end is pinned against
`readings[0]`.

### 5 — The observation does not rank

The order of the prompt-demand list means *how many independent signals agree
about this prompt*. A measurement whose cause cannot be established is not an
agreeing signal, and letting it count would restate the discarded claim as
arithmetic — one indirection along, where it is harder to see.

So ADR-0030's three signals become **two signals and one observation**. The two
that rank contain no inference at all: N runs looked for a key that does not
exist, and N requests asked, in writing, for the same thing.

### 6 — Stored and read, not triggered

The observation has **no threshold**, deliberately, and its basis line says so:
*"no threshold: this is reported, not triggered"*. A threshold would be a decision
about when the number means something, which is precisely the decision this ADR
says the platform is not entitled to make.

Nothing new is persisted. Every input is durable and append-only — version rows,
`Run.gaps`, job `checks` — so any past window recomputes identically, and there is
no snapshot to pin (contrast ADR-0022 §3, where an answer must not change).

`memos` and `redrafted` come from the aggregate's exact tally; the attribution
comes from the per-run list, which is capped. Where that list does not cover every
redraft the tally counted, `attribution_partial` says the deductions are a
**floor** — the rate is never reduced to whatever the list happened to carry. That
shortfall is **counted per section** rather than read off the aggregate's global
cap flag, because a capped list can still hold every row for one section, and
calling its attribution partial then is simply wrong.

## Consequences

**A number that sent people to the wrong work stopped doing so.** On the worked
example — 12 memos, signed by hand on 9, of which 5 ran without `financial_spreads`
and 2 were drafted offline — the dashboard said *"75%, Configuration, open the
prompt"*. It now says 2 remain unexplained, by 2 people, and names what those 2
could mean.

**The de-confounding made the number more useful, not less.** The same arithmetic
now routes a reader between "fix document collection" and "look at the wording",
which is the decision they actually have.

**One dashboard rule fewer.** A visible product deletion, taken deliberately: a
finding that cannot name an owner is worse than no finding, because it names one
anyway.

**Mutation testing found a redundant flag.** `redrafts_truncated` was consulted
alongside the per-section count, and the count subsumes it while the flag adds
false positives. Removed from the consumer; it stays in the payload as honest
metadata about the list.

**`lifecycle.py`'s headline changed twice in one day** — from "counts only, never
content" (wrong once `instruction_row` landed) and then this. The claim it
withdrew is quoted in its own docstring rather than deleted, so the next reader
sees what was believed and why it was wrong.

## What this does not do

**It does not deduct the other three causes.** A committee-driven rewrite is
recorded nowhere; content mandated from systems the platform does not read is
invisible unless the doc type is both declared and gapped; and a document that was
*present but unusable* is a separate signal (`document.quarantined`) this does not
consult. Each is a real gap and none is silently absolved — they land in the
unexplained remainder, which is where an unexplained thing belongs.

**It does not declare which sections are judgemental.** That would be a flag on
the prompt master under maker-checker: precise, auditable, and a master schema
change (validation, the Excel round-trip, the workbench form, the shipped
baseline for 26 sections). Reporting both readings costs nothing and asserts
nothing, so it ships first.

**It does not measure what the rewrite DID.** `blockdiff.block_review` over the
generated head against the signed head would discriminate a wholesale replacement
(judgement) from a targeted change (wording), needs no schema change since both
texts are stored, and is the obvious next step. It inherits `blockdiff`'s
blindness to formatting-only edits.

**It does not pin a per-period snapshot.** There is no month-over-month series to
compare; the window is recomputed on read.

## Alternatives rejected

**Keep the finding and soften its wording.** The cheapest fix and the least
honest: the owner and the action are the claim, not the headline. A finding that
says "possibly the prompt" and still routes to Configuration routes to
Configuration.

**Drop the number entirely.** Clean, and it discards something genuinely
informative — the de-confounded remainder is worth reading, and the *explained*
portion is worth reading too, because "five of these ran without their evidence"
is a fact about the bank's document collection nobody was being shown.

**Add an "Observations" panel to the findings dashboard.** A fourth panel for a
single rule, on a screen whose whole design is "a number and what to do about
it". The prompts workbench is where an administrator is already looking at
prompts, so the observation goes where it is read rather than where it was
computed.

**Threshold the observation so it only appears when it is bad.** A threshold is a
claim that the number means something past a line. That is the claim being
withdrawn.

**Deduct the confounds inside the output service.** It holds the redraft and not
the reason; it would need `Run.gaps` and the job checks pushed into it, coupling
the memo store to the pipeline's internals to compute an analytics figure.
