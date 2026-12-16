# ADR-0030 — Evidence about a prompt is not a prompt

**Status:** accepted · **Date:** 2026-09-08

**Amended by ADR-0031:** `rewritten_by_hand` is no longer one of this
surface's three SIGNALS. A redraft rate is a measurement with several possible
causes rather than evidence about a prompt, so it became an OBSERVATION: it is
reported with its explanations deducted per run, it names no action, and it does
not rank anything. Two signals rank, and neither contains any inference.

## Context

The dashboard reports that a section is rewritten by hand on most memos, and
calls it what it is: the strongest available evidence that its **prompt** is weak
(ADR-0019, `_rewritten_by_hand`). That finding is true, actionable in principle,
and where the trail goes cold.

Its own action line reads *"Open the prompt; compare each industry variant with
its base."* So an administrator opens `p2_financial_analysis`, reads wording that
looks perfectly reasonable, and has no way to see what the analysts who rewrote
its output were reaching for. The finding names the failing prompt and says
nothing about how it fails. The next step was a guess.

### Two signals were already being recorded and read by nothing at all

**The prompt-lookup ladder.** `_select_prompt` walks candidate keys most-specific
first and records every rung it tried in `selected.considered`, which is
snapshotted onto `Run.resolution`. ADR-0025 described that field precisely — *"the
difference between 'the bank chose this wording' and 'the bank has not written
that wording yet'"* — and then nothing ever read it. Counted across a window it
is a demand signal with **no inference in it whatsoever**: N real transactions
wanted a steel variant of this section and were served the generic one.

**The instructions themselves.** Every revision an analyst asked the assistant
for is stored verbatim on `Suggestion.instruction`, with its decision, the rule
versions in force, and the deterministic verdict on what it produced. The
lifecycle aggregate counted those requests and served none of them.

### The constraint that shaped the answer

The obvious product is the one that must not be built: read the instructions,
compose a better prompt, offer it. That is **unapproved instruction text on a
round trip**, and the platform's whole architecture exists to prevent it.

- A prompt is a versioned master under maker-checker; the approver must differ
  from the maker (FR-A03, ADR-0010).
- Every text-producing turn records which rule versions governed it (ADR-0022),
  which is only meaningful if the rule text came from somewhere accountable.
- ADR-0024 settled that not even a deterministic, bank-owned, maker-checker
  published contract may overrule the accountable officer. A fortiori, text the
  platform inferred from analyst chatter may not enter the prompt that drafts a
  credit memo.

So the deliverable is **evidence**, and the control is a person reading it.

## Decision

**The platform reports what the evidence says about each section prompt. It never
writes one. `Start a draft` copies the base prompt's own published text and
nothing else.**

### 1 — Three signals, and the compound case is the interesting one

| | source | threshold |
|---|---|---|
| `unauthored_variant` (signal) | `prompt.selected.considered` — keys looked for and not found | 3+ runs |
| `recurring_request` (signal) | `Suggestion.instruction`, clustered | 3+ requests at 34% term overlap |
| ~~`rewritten_by_hand`~~ → `redraft` (observation, ADR-0031) | head `SectionVersion.source`, narrative sections only | **none** — reported, not triggered |

Ranked by **how many independent signals agree**, then by each in turn:
`(-signals, -demand_runs, -hand_written_share, -recurring_requests, key)`. Every
component is published on the row, so the order can be checked rather than
trusted.

Corroboration outranks magnitude deliberately. Three measurements agreeing about
one prompt is a stronger case than one large number — and one large number with
nothing beside it is exactly where the dashboard already leaves the reader. The
pinned consequence: a variant with 40 runs of demand and nothing corroborating it
sorts **below** a base prompt no run demanded at all that carries two other
signals.

### 2 — The unit is a prompt KEY; section signals attach to every key serving it

A demanded variant and the base it would specialise are two documents with two
version histories and two approvers, so they are two proposals.

The hand-rewrite rate and the recurring requests are measured per section
**code** — whichever variant served a given memo — and they bear on the base
wording and on a variant of it alike: an author writing the steel variant wants
to read what analysts asked for on that section as much as an author revising the
base does. Each basis line says `of this section CODE, whichever prompt served
them`, so the number is never read as being about one key.

### 3 — A narrower key never outranks the key that generalises it

The ladder tries the most specific key **first**, so every run that looked for
`p2_x__steel__term_loan` also looked for `p2_x__steel__any` a rung later. A
narrower key therefore **cannot** have more demand than a key that generalises
it, which makes proposing both a worklist with a duplicate in it — and a
duplicate whose choice the numbers cannot settle.

So a key is dropped when some key generalising it, on the same section, has
demand at least as large. Three details carry the weight:

- **Containment, not axis count.** `p2_x__cement__any` carries fewer axes than
  `p2_x__steel__term_loan` and would suppress it on a count. It must not: a
  cement prompt does not serve a steel term loan. *(Found by mutation testing —
  the tests passed until a case was added where the two relations disagree.)*
- **Same section.** Axis sets do not carry the section code, so
  `p9_other__steel__any` is a strict subset of `p2_x__steel__term_loan`'s axes.
  Without the section filter, a busy steel variant of an unrelated section
  suppresses this one. *(Also found by mutation testing.)*
- **After the catalogue filter, not before.** Otherwise a variant the bank has
  already written hides the narrower one it has not, and the demand vanishes with
  nothing to act on.

Dropped is not discarded: the surviving proposal reports what it absorbed, with
counts, so an author who would rather write at that granularity can see the
demand supports it.

### 4 — Clustering is descriptive, deterministic, and nothing else

No model is consulted. Requests are grouped by shared significant terms —
lowercased, stopped, numbers dropped — with **single-link** agglomeration against
every existing member rather than against a representative: a request matching
the third member of a cluster belongs in it, and comparing only to the first
makes membership depend on which request arrived first.

**Document-frequency filtering, per section.** Every request on the financial
analysis section says "financial", which raises the overlap of every pair equally
and pushes unrelated requests over the threshold. Terms in 80% or more of a
section's corpus are dropped before clustering — above a floor of 6 requests,
below which a term in most of them is far more likely to be the signal.

The failure this prevents is not hypothetical and is pinned by test: eight
requests that all say "financial", three of which also say "statement" and ask
for three **different** things, score 0.50 against each other on unfiltered terms
and produce a cluster labelled `financial statement` that nobody asked for. A
false cluster reads as evidence, and the prompt gets revised toward a request
that was never made.

**A cluster's label is the terms its members share**, ordered by frequency then
alphabetically. That is a *description* of text a person wrote. The property is
asserted directly: every word of a label appears in a member, and every quoted
example is byte-identical to an input. If either stops holding, something on this
surface has started writing rather than reporting.

**A request whose revisions broke arithmetic is marked, not filtered.** An author
about to enshrine a recurring instruction should see that six of its nine
accepted revisions contradicted their own printed totals. That is a reason not
to, and excluding those clusters would hide the reason with them.

### 5 — `Start a draft` copies an approved document

For a variant nobody has written, the draft is pre-filled with the **base
prompt's own published text**, with the variant's axes set so the composed key
follows from the payload. A copy of an approved document, not a composition.

- The **published** version specifically, never the latest: the latest may be a
  draft or an in-review proposal, and specialising unapproved wording would put
  text into a new master that no checker has passed — under maker-checker's own
  affordance. Where the base has no published version the action is refused and
  says the base is the thing to fix first.
- The **change note** is pre-filled with the evidence and the base version it
  came from, so the reason this variant exists survives into the master's version
  history instead of living only on a screen.
- It lands as **draft v1**. `masters:draft` to create, a different admin to
  approve. Nothing on this surface reaches a memo, and the panel is pinned
  against ever reaching `/submit`, `/approve` or a publish.

For a prompt that exists, the action hands the key to the editor: revising it
means a new **version**, which the editor already does properly.

### 6 — A signal that could not be measured is named

Two of the three cross a service boundary. Each failure lands in `not_assessed`
with its reason, and the catalogue's failure says explicitly that a variant
authored since is **still listed**. A panel that quietly falls back to one signal
when the output service blinks looks exactly like a platform whose prompts are
fine — the same reasoning as the dashboard's third panel (ADR-0019).

The catalogue lookup gets a test of its own, because it is the one mistake here
that fails **open**: master-config maps URL segment → mtype
(`{"prompts": "prompt", …}`), so `/api/masters/prompt` 404s, and
`fetch_prompt_keys` swallows that into "the catalogue could not be read". The bug
would present as a service being down. It was written wrong first time and caught
by writing that test. The segment is now pinned against `models.MTYPES`.

### 7 — The corpus endpoint carries no memo

`GET /api/cams/revision-instructions` joins each request to its section **code**,
which a `Suggestion` cannot reach alone because it carries a section id.

- `instruction` is verbatim and capped at 400 characters. Verbatim analyst free
  text at this gate is not new — `reject_reasons` has sat beside it since the
  aggregate existed. The cap is because an instruction is a sentence of intent
  and a *pasted section* is memo content.
- `verification` is loaded and reduced to two **numbers** before it leaves. Its
  violation strings, its untraced figures and its arithmetic findings all quote
  the memo.
- `proposed_content`, `diff` and `block_review` are **not selected at all**.
  `block_review` least of all: it holds every block's text, so counting four
  status labels off it would pull the memo corpus into memory — the same
  reasoning the lifecycle query's column list already follows.

## Consequences

**Two recorded signals became readable.** Neither needed a schema change, a
migration or a model call. The ladder had been written to the database on every
run since ADR-0025 and read by nothing.

**`lifecycle.py`'s headline had to change.** It claimed "counts only, never
content" and now carries a verbatim instruction. The module says so, and says
which fields are deliberately not read.

**The hand-rewrite rate is read two ways, and that is a real risk.** The
dashboard read it as *this prompt is weak*; nothing may read the same number as
*this analyst has a style*. A per-user profile that conflated them would relabel
prompt defects as personal taste.

*Superseded by ADR-0031, which resolved this the other way round: the number does
not support EITHER reading on its own, so the dashboard's rule was removed and
the observation now separates the one-person case explicitly.*

**Mutation testing found two correctness bugs and one piece of dead code**, none
of which the passing tests caught: domination by axis count instead of
containment, domination across sections, and a "prefer the coarsest dominator"
branch that is provably unreachable with two axes — every comparable pair of
dominators involves the base key, and the base is the last ladder rung, so it
never appears as unmet demand. The branch is gone; the `sorted()` that replaced
it cannot be observed today and is kept for the day a third axis exists.

## What this does not do

**It does not write prompt text.** Not a word. See the Decision — this is the
boundary, not a backlog item.

**It does not learn a per-user style, and does not curate output.** Different
requirement, a much harder governance problem, deliberately separate.

**It does not read the chat transcript.** Only `Suggestion.instruction` — a
request that produced a proposal. Advisory document-scope chat produces no
suggestion and is not evidence about a section prompt.

**Formatting-only requests are invisible.** A request that only changed emphasis
or whitespace produces a revision `blockdiff` reports as unchanged by design, and
the instruction still lands in the corpus — so the request is counted while its
effect is not. Consistent, and worth knowing.

**Clustering does not stem.** "shorten" and "shortened" stay distinct. Loses a
little recall and keeps the function something a reader can predict exactly; a
clusterer that surprises the person reading its output is worse than one that
under-groups.

**Order-dependence is real and bounded.** A request that could join two clusters
joins the earlier one. Input order is the corpus order (newest first), so a given
window always clusters the same way.

**No suggested prompts for the ANALYST.** This surface addresses the
administrator who authors masters. Offering an analyst a set of section-level
starter instructions drawn from the same corpus is a different feature on a
different screen, and it has its own trap: suggesting "soften the risk language"
because others did would be the platform nudging toward laundering a finding.

## Alternatives rejected

**Compose the revised prompt and offer it for approval.** The obvious product,
and it inverts the control: an approver comparing two machine-written wordings is
rubber-stamping, not checking. Maker-checker means a *person* made it.

**Put the demand signal on the dashboard as a fourth finding.** It belongs where
the work happens. A finding whose action is "go to another screen and author a
master" is the gap this closes, not the shape of the answer.

**Compute it in master-config, next to the prompts.** It needs the run
resolutions and the memo lifecycle, so master-config would grow two outward calls
and stop being the config authority that everyone reads and nothing depends on.
Orchestration already holds the ladders locally and already fetches the
lifecycle.

**Report demand for every rung of the ladder.** What the first version did. It
doubles the worklist with duplicates whose choice the numbers cannot settle — see
Decision 3.

**Serve the whole `Suggestion` row to the workbench.** Simplest, and it ships the
memo to an analytics screen. The corpus endpoint selects columns, not rows.

**Rank by a weighted score.** A single number is easier to sort and impossible to
argue with. The tuple is published on every row and each component is a fact
about the prompt, so a reader who disagrees with the ORDER can see exactly which
component to argue about.
