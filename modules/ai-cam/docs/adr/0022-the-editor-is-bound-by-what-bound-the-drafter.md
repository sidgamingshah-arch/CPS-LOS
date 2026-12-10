# ADR-0022 — The editor is bound by exactly what bound the drafter

**Status:** accepted · **Date:** 2026-09-02

## Context

The platform runs seven model roles. Six of them — extraction, summarisation,
materiality, consistency, deviation, RAC extraction — receive two governed prompt
layers before they are allowed to write anything: the bank's **standing rules**
(`global_standing_rules`, the house method) and their own **agent rules**
(`agent_<role>_rules`, what that role may and may not do). Both are masters:
versioned, maker-checker approved, owned by the bank.

The seventh is the in-memo assistant — the chat panel an analyst uses to revise a
section after the draft exists. It received neither.

`/api/genai/edit` composed its system prompt from the house core (no fabrication,
injection defence) plus the analyst's style preferences, and nothing else. The
comment above `AGENT_RULE_KEYS` in `master_config/schemas.py` says every agent's
rules are governed masters. Six were. The one an analyst talks to directly was
hardcoded.

### What that actually cost

Not fabrication — the house core already forbids inventing a figure, and it held.
The cost was **doctrine**: the bank's method for turning true figures into a
credit statement.

The seeded standing rules include, among others:

- present everything in the transaction's presentation currency at the rate
  captured on the run;
- annualise a nine-month figure by the method stated, never by multiplying;
- never credit third-party support in a coverage ratio unless the support is
  legally committed;
- write a rating in the bank's notation.

A concrete failure, from the live probe. A section reads *"EBITDA of AED 400mn
against finance costs of AED 98.8mn."* The analyst types **"add the interest
cover."** Both figures are real, both are on the page, and 400 / 98.8 = 4.05x.
Under the bank's rules a guarantor's committed support is added to the numerator
for this borrower, which makes the cover **8.10x**. The ungoverned editor writes
4.05x — arithmetically correct, traceable to the grounding, and *wrong by the
bank's method*. It fabricates nothing. It just does not know the method, because
the drafter was told the method and the editor was not.

Worse, the two disagree inside one memo. Section 4, model-drafted under the
standing rules, says 8.10x. Section 7, revised through the chat panel, says 4.05x.
A reviewer reads a contradiction with no way to tell which half followed policy.

### And the rules could not be read even if they were passed

The standing rules are written with placeholders: *"write up in
`{{presentation_currency}}`"*, *"as at `{{today}}`"*, *"support from
`{{guarantors}}`"*. Orchestration resolves those against the run before handing
them to a pipeline role. The output service, which calls the editor, never had the
resolution — it holds a `Cam`, not a run. Passing the raw text would have handed
the editor a riddle.

## Decision

**The editor is composed exactly as the drafter is, with one word changed, and it
reads the rules the drafter read — resolved, and as of the run.**

1. **`agent_copilot_rules` is a governed master**, the seventh entry in
   `AGENT_RULE_KEYS`, seeded from `seed/agent-rules/copilot.md`, published under
   maker-checker like the other six. Its own rules are the ones only this role
   needs: it proposes and never decides; the standing rules bind it exactly as
   they bound the draft; it stays inside the instruction it was given; it may not
   introduce a figure, name, date or rating that is not already grounded — and
   **recomputing a ratio from figures already printed is forbidden**, because that
   is where doctrine hides; removing content must be said out loud; where the
   draft does not settle a question it says so rather than choosing.

2. **A new published endpoint** — `GET /api/masters/published/standing-rules?agent=`
   — returns both layers resolved to their currently-published text in one
   request. Pipeline roles get their rules from orchestration, which already holds
   them; the editor is called from the output service on a keystroke and needed a
   way to reach them. Either layer may be `null`: a bank that has published no
   house rules still gets a working assistant, composed from the house core alone.
   An unknown `agent` is a `404`, not a `null` — a typo in a caller must not read
   as "this bank published nothing".

3. **The memo snapshots the run's resolved placeholders.** `run_placeholders(run,
   resolution)` is now a named function in the worker, used for the per-job set and
   passed to `POST /api/cams` as `placeholders`, stored on `Cam`. The output service
   substitutes it into both rule layers before calling `/edit`. It is a **snapshot,
   not a live read**: the masters move on and the rates move on, and a memo signed in
   March must still be editable in June under the rules and the rate it was written
   under.

4. **The conversational register is a separate composition, not a separate rule
   set.** `build_system(..., conversational=True)` emits the same house core with
   an advising frame — *you propose a revision for a person to accept; you never
   decide* — instead of the drafting frame's *write the section body only*. The
   core itself is one copy (`_HOUSE_CORE`), so a change to the no-fabrication rule
   cannot apply to the drafter and miss the editor.

5. **Every suggestion records what produced it**: `model_identity`,
   `standing_rules_version`, `copilot_rules_version`. Accepting a suggestion puts
   model text into a memo a committee signs, and *"which rules was the assistant
   following"* is unanswerable after the fact unless the answer is stored with the
   proposal. `null` on any layer means it was unavailable for that turn — itself a
   finding.

## Consequences

**The two halves of a memo now agree.** The editor answers "add the interest
cover" with 8.10x, in AED, at the run's rate, in the bank's notation, and says in
its rationale which rule it applied. Under the probe the composed system prompt is
9,684 characters with no unresolved token in it.

**The bank can change how its assistant behaves without a deployment.** Publishing
a new version of the standing rules or of `agent_copilot_rules` changes the next
turn. Previously the only way to change what the editor knew was to edit
`rules_engine.py` and ship.

**Reading the rules is a network hop on the chat path.** Cached for
`STANDING_RULES_TTL_SECONDS` (60) and **fail-open**: if master-config is down the
turn still happens, composed from the house core, logged as a warning, and the
suggestion's `standing_rules_version` is `null` so the gap is visible rather than
inferred. Refusing to answer because a masters service blinked would be worse than
answering under the house core alone.

**A memo cannot be re-bound to today's rules.** That is deliberate — see (3) — but
it means an analyst editing an old memo is assisted under old doctrine. The version
stamps on each suggestion are what makes that legible.

**Old memos have no `placeholders`.** The column is added by `ensure_columns` and
is empty for memos created before this change; those turns compose with unresolved
tokens substituted to `[not available]` by `resolve_placeholders`, which is honest
and less useful. Re-running a case fixes it; nothing migrates it.

## Alternatives rejected

**Pass the raw standing rules without resolving them.** One less moving part, and
it hands the editor `{{presentation_currency}}` as literal text. The model then
either ignores the rule or invents a currency to satisfy it — the second being
exactly the failure the house core exists to prevent.

**Have orchestration proxy the editor** so the resolution stays in one place. It
puts a queue-backed service on a synchronous keystroke path, and orchestration
would have to hold a live run for a memo that may be months old. The snapshot moves
the data to where it is needed once, at creation.

**Give the editor its own standalone rule master** rather than the shared standing
rules. Then the bank maintains its method twice and the halves of a memo drift for
a new reason — which is the problem this ADR exists to close.

**Leave the editor hardcoded and check its output instead** (run figure
traceability and the structure contract on accept). Worth doing, and not a
substitute: a check can reject 4.05x only if it knows the method, which means the
method has to be passed to something regardless. Detecting a doctrine breach after
an analyst has read a confident proposal is later and weaker than not producing
one. Running those checks on `accept_suggestion` remains open.
