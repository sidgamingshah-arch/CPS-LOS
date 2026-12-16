# ADR-0018 — The critic is per section, and a mandated shape is checked by a parser

**Status:** accepted · **Date:** 2026-08-25

## Context

The question that started this was "is there any benefit in converting each
section into an agent of its own?" — and the answer turned out to be mostly no,
because the sections already were. Each has its own governed prompt master with
industry and product variants, its own `source_doc_types`, its own
`model_overrides`, its own `depends_on` edges feeding it upstream sections'
generated output, its own retrieval scope, its own job row, and per-party fan-out.
Each already runs a five-stage chain: retrieval → extraction → summarisation →
materiality with a bounded revision loop → consistency.

One thing was not per section, and it was the thing the sections differ over most.

**There was one `materiality.md` for all twenty-six sections.** It asks: *does this
draft cover everything material to a credit decision?* That is the right question
for `p2_business_assessment`. It is a meaningless question for
`p1_group_credit_appetite`, whose entire contract is eight named rows in a fixed
order with `Sub-Total` as the arithmetic sum of the three above it, AED'M to one
decimal, decreases in brackets. **Twelve of the twenty-six sections are
`fixed_format`, and the agent pipeline never read that flag.**

Two costs followed. Roughly twelve of the ~78 base model calls in a single-party
run were a critic asking the wrong question. And worse than wasted: on a
`passed: false` the bounded revision loop feeds back `{"omissions": [...]}` — an
instruction to cover more ground, delivered to a section whose whole contract is
that nothing may be added. What stopped it adding a ninth row was the prompt text
saying "add no rows", not the orchestration. The guardrail held exactly as well as
the prompt did.

Meanwhile the check that *would* be sharp for those sections — are all eight rows
present, in order, and does `Sub-Total` actually equal its three constituents? —
was not being made by anything.

## Decision

### `checks` on the prompt master

Which critics a section gets is now the section's own governed configuration:

```
checks: {materiality, consistency, structure, critic_prompt?,
         tables?, decimals?, no_empty_cells?, headings?, required_lines?,
         max_extra_lines?,
         table_specs?: [{columns?, rows?,                        # exact, in order
                         column_count?, columns_start?, columns_end?,
                         rows_required?, rows_prefixed?, row_count?, min_rows?,
                         totals?: [{row, of}], decimals?, no_empty_cells?}]}
```

It is a master, so it is versioned, maker-checker'd, diffable, rolled back by a
checker, and snapshotted on `run.resolution` with everything else — a memo stays
explicable under the contract it was actually checked against. That placement is
the whole point: **the bank owns the contract, not the vendor's release cycle.**
The alternative shape — an autonomous per-section agent deciding its own checks —
would have moved that judgement out of maker-checker and into code, which in a
bank is a regression however good the agent is.

`critic_prompt` is appended to the materiality role's governed rules for that
section alone, so `p2_financial_analysis` can say that re-quoting a figure already
visible in its table is not coverage, without every other section inheriting the
wording.

### The global switch stays a kill switch

A check runs only when `agents_materiality_enabled` / `agents_consistency_enabled`
allows it **and** the section asks for it. A section can decline a critic the bank
has left on; a section cannot turn on a critic the bank has turned off. An
administrator disabling a critic platform-wide must mean it, and a per-section
opt-in that could override that would make the setting a lie.

### The structure verifier is a parser, not an agent

`cam.common.structure` costs no tokens, makes no network call, and returns the
same verdict every time. A language model answers "does this table have all eight
of its mandated rows, and is the total really the sum of its constituents?"
unreliably and for money; a parser answers it perfectly and for nothing.

It is nonetheless **traced like an agent** — `agent: "structure"`, zero tokens,
`token_method: "deterministic"` — because *what verified this section, and did it
pass* is an audit question, and a zero-token check leaving no record answers it
badly.

Three details that are the difference between a check and a checkbox:

- **The verdict carries `checked`**: the constraints actually evaluated. A contract
  declaring one thing proves one thing, and a green tick either way would
  overstate it. `verify(draft, {})` returns `passed: true` with `checked: []` —
  and the master schema refuses to save that contract at all.
- **Violations are fed back verbatim** as `feedback.structural_violations`.
  *"under 'Existing Approved Total Limits', 'Sub-Total' states 165.0 but
  100.0 + 50.0 + 10.0 = 160.0"* names the row, the column and the arithmetic. That
  is an instruction; "cover more ground" is not.
- **A gap is silent, not wrong.** The prompts mandate `[not provided]` over a
  partial total, so a column with an unevidenced constituent is skipped rather
  than reported as an arithmetic error. `nil` is an answer in this format, not a
  blank.

### Pin the mandated part, not the authored placeholder

Eleven sections carry contracts, derived from their own authored prompts — which
contain the mandated tables verbatim, so the two cannot silently disagree (a test
re-derives and compares).

The first pass left several loose out of caution, and that caution was half right
and half wrong. Right: **a false structural failure costs a redraft of a section
that was already correct**, and over-specifying teaches the reader to ignore the
verdict. Wrong: "loose" was not the only alternative to a bad pin. Two of the
shipped contracts were not merely loose but **broken** —

- `p1_financials_at_a_glance` pinned five row labels its prompt calls "RELATIVE,
  not literal: replace them with the two latest audited years, the latest
  year-to-date period, then the two forecast years actually available", and pinned
  a first column the prompt says to "replace with the single presentation unit
  used throughout".
- `p1_relationship_economics` pinned six period headers its prompt says to
  "relabel with the evidenced periods".

Both would have failed **every** compliant draft, forever, costing a redraft each.
They passed review because nothing compared a contract against a draft that obeyed
the prompt.

So the vocabulary grew to say what these formats actually mandate: `column_count`
and `columns_start` (the header is generated, the count and the literal first
column are not), `rows_prefixed` (`CBRB [Date]` — the label is a prefix, the date
is supplied), `row_count` and `min_rows` (the number of rows is mandated even where
the labels are relative), and `required_lines` for mandated lines that are neither
table nor sub-heading — the two page-header fields `p1_glcms_facts` is told to open
with, the `Pack gaps:` line `p3_attachments` must close with. Those lines used to
count against `max_extra_lines`, so the only way to admit a compliant draft was to
widen the prose cap until it checked nothing; pinning them instead checks more.

One correction was in the verifier, not the contract: `<br/>` and `<br />` are
normalised to `<br>`, so the sign-off grid's authored `RCO<br>Name:` labels can be
pinned exactly without a drafter's markup style failing a grid that is otherwise
right. And `p2_financial_analysis` is `commentary=per_entity`, so one JOB drafts one
party's block — "one table per material obligor" is the fan-out ACROSS jobs, not
tables within a draft, and its table count is pinnable after all.

The eleven contracts went from 19 verified constraints to 73.

**`tests/test_compliant_drafts.py` is what makes this safe without a live model in
front of you.** It synthesises, per section, the draft the prompt asks for — the
prompt's own tables filled in, relative labels resolved the way the prompt says to
resolve them, mandated lines present — and asserts the contract passes it, that it
checked at least three things, that removing a row it mandates is still caught, and
that a prompt telling the drafter to REPLACE a label is never paired with a
contract pinning that label verbatim. It found both broken contracts, and it found
a chained-total bug in its own fixture (`Grand Total` includes `Sub-Total`, so
summing filler values gives the wrong answer) — which is the verifier working.

`p2_policy_exceptions` is `fixed_format` and carries no checks, because the worker
composes it deterministically (`kind="policy"`) and it never reaches the pipeline.
Configuration against it would be inert and would look live.

### Six ways to author a check that cannot fail, all refused

At save time: `structure: true` with nothing behind it; a contract declared with
`structure` off, so none of it runs; a table spec beyond the declared table count,
unreachable and therefore dead; a total naming a row the table's declared rows do
not contain; a total naming itself as its own operand; the exact and tolerant forms
of the same constraint set together. In the seed, three more that only the seed can
see: a structural contract on a section the template does not mark `fixed_format`;
checks on a worker-built section; and a `fixed_format` section with no contract at
all. All nine are proven to fire by mutation, not assumed.

## Consequences

- The twelve table sections stop being asked a question they cannot fail, and the
  eleven a model drafts start being checked on the thing that actually matters
  about them. Net token cost goes **down**.
- `run.resolution` now snapshots the contract too, so an MRM reviewer reading a
  six-month-old memo can see what was verified at the time rather than what the
  current master would verify.
- The masters workbench shows it: the prompt document gained a Checks part
  summarising which critics run and what the contract pins ("1 table, 8 rows, 8
  columns, 2 totals recomputed, 1 decimal place"), and the version view renders
  the totals as a contract — `Sub-Total | Funded Limit + Unfunded Limit + PSR
  Limit`. The structural contract is edited as JSON, because a bespoke row builder
  for a shape this nested would be used twice and maintained forever.
- The masters workbook carries `checks` as a JSON cell — and `uses_rac_parameters`,
  which it had been silently dropping. Import creates a new version, so a prompt
  round-tripped through a workbook that could not express its contract came back
  with the contract gone, and approving that draft would have published a section
  nobody was checking any more.
- **What was NOT done, deliberately:** per-section autonomous tool loops. They
  break the reproducibility `run.resolution` exists to guarantee (two runs of one
  case could take different paths), move behaviour out of maker-checker into code,
  and remove the cost ceiling that `agent_revision_limit` (capped at 3 by schema)
  provides. Those are three separate reasons and each is sufficient on its own for
  a regulated credit memo.
- `structure.verify` is a shape the codebase now has: a deterministic verifier
  whose contract is bank-owned data. The next check that is really a parse — a
  covenant table, an annexure checklist — should reuse it rather than reach for
  another agent.
- **`make structure`** measures what a contract COULD pin from real drafts, per
  section and per undeclared constraint: PIN where every draft agrees, VARIES where
  they differ, NO EVIDENCE below three usable drafts — then prints the `checks`
  JSON to paste, validated against the same schema the API enforces so a proposal
  can never be a paste that gets rejected. No arguments: it is the default way to
  answer "what else can be pinned", the tightening above having gone only as far as
  the PROMPTS license, which is a different and smaller question than what a real
  model reliably produces. It changes nothing and never proposes REMOVING a
  constraint — what the bank mandates is not something a sample of drafts can
  license. A draft from the offline stand-in is reported as an anomaly with the env
  vars to fix it, because for this tool an unconfigured model is a broken run, not a
  normal one.
- Running it turned up a latent defect in the verifier itself: `parse_number`
  stripped ANY trailing letters, so the credit rating `3A` parsed as the number 3
  and `USD5b` as 5. A ratings table therefore looked like a table of figures, and
  the tool proposed pinning `decimals: 0` off the ORRs — a constraint that would
  fire the moment a rating or a comment carried a decimal. Trailing units are now a
  known list (`x`, `bps`, currency codes, scale suffixes), and a rating is not a
  figure.
- One limit worth stating: the verifier checks **shape, not truth**. That
  `Sub-Total` equals its constituents says nothing about whether the constituents
  are the right figures; that is what extraction, the citations arc and the
  consistency critic are for. A section can be structurally perfect and factually
  wrong, and the run view must not let a green structural tick imply otherwise —
  which is why the verdict carries `checked` and the UI prints what it means.
