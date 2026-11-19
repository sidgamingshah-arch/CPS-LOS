# ADR-0011 — One policy assessment, two renderings; the checklist made objective

**Status:** accepted · **Date:** 2026-08-23

## Context
The memo carried **two independent policy surfaces**, and nothing reconciled them.

- **`p2_policy_exceptions`** — the format's mandated "Policy Exception / Breaches"
  table. A drafted section: its prompt told the model to read breached parameters
  out of the source documents and fill a fixed three-row table.
- **`_deviations`** — the Policy & RAC Deviations annexure. A generated section: an
  agent tested the published checklist against the drafted memo and reported a
  verdict per item.

Both were defensible on their own terms. Neither consulted the other. So the same
transaction could be reported as clean in the table and in breach in the annexure,
with no way to say which was wrong — because on its own inputs, neither was.

Two further problems sat underneath that:

- **The checklist was not objective.** A `PolicyItem` carried `requirement` as
  free prose. "Aggregate exposure must not exceed 15% of the capital base" and
  "KYC must be complete" were the same kind of thing to the platform, so a
  measurable limit could be answered with an opinion and nothing noticed.
- **Nothing said which row of the format's table an item belonged to**, which is
  why the table had to be written by a model rather than rendered: the data could
  not say where anything went.

## Decision

### The assessment happens ONCE
`_assess_policy(run_id)` tests the transaction against every check on its
checklist and returns the verdicts. Both surfaces render those verdicts:

- **`p2_policy_exceptions` is now a `policy` JOB, not a drafted section.** It runs
  the assessment and renders the format's table from the result. Its three rows,
  their order and their labels come from the format, so they cannot drift — which
  is the argument for rendering rather than prompting a mandated structure.
- **`_deviations` renders the same verdicts**, reading them from the policy job
  rather than asking again. `checks.deviation.reused_policy_assessment` records
  whether it did, because a shared assessment and two that happened to agree are
  not the same thing and must be distinguishable after the fact.
- **The fallback is explicit.** A template that does not carry the section (the
  demonstrator's does not) leaves the annexure to assess for itself, once. It
  loses the shared provenance, never its content.

**Scheduling needed no special case** — true of the job's RELEASE, false of its
INPUTS, which ADR-0013 corrects. The job's `section_code` *is*
`p2_policy_exceptions`, so the three Part I sections that already declare
`depends_on: [p2_policy_exceptions]` — and the two summary sections that depend on
every Part II section — are released by the ordinary dependency machinery once it
is rendered. What did need widening was every query that filtered on
`kind == "initial"`: a job that produces a section of the memo must count for
dependency satisfaction, cross-section consistency, the reconcile snapshot, the
CAM hand-off and run finalisation. `CONTENT_KINDS = ("initial", "policy")` names
that set, because filtering on `initial` alone excluded it from all five silently.

### The checklist is objective
A `PolicyItem` now carries, in addition to its prose requirement:

- **`exception_family`** — `credit_policy` | `tmrac` | `documentation`. Which row
  of the format's table this item reports under. This is what makes the table
  renderable at all. Every criterion read from an uploaded risk-acceptance sheet
  reports under `tmrac`.
- **The test, where the requirement has one** — `metric`, `operator`, `threshold`,
  `unit`, `basis`, the same vocabulary a risk-acceptance criterion uses. Not the
  same *shape by coincidence*: the same, deliberately, so a limit reads
  identically whether the bank set it in policy or negotiated it per obligor. One
  breach described two ways in one document is the thing this ADR exists to stop.

A genuinely qualitative requirement leaves the test unset and is still assessed,
in words. What it must not do is masquerade as a measurement — inventing a
threshold for "KYC must be complete" invites a verdict reporting an observed value
against a limit nobody set.

Of the 15 shipped items, 4 are measurable (accounts age, review currency, OLMPL
headroom, bureau-report age) and 11 are qualitative. That ratio is the honest one:
most credit policy is a requirement to have done something, not a number.

### "None identified" now means something
The format lets that phrase be written only where a source positively evidences
absence. Applied to verdicts, the rule becomes: every check in the family was
**assessed and passed**. A family where some checks were assessed and others were
not reads "None identified in the 3 check(s) assessed; 2 could not be assessed";
a family where none could be assessed reads `[not provided]` with "Absence of
evidence is not compliance". Reading an unassessed check as clean is precisely the
silent pass the agent is forbidden from making, and the renderer must not make it
on the agent's behalf.

### The agent is told to answer a measurement with a measurement
`DEVIATION_SYSTEM` previously required an observed value against the threshold for
a RAC criterion only. It now requires it for any check that states a test, from
either source, and requires the stated basis to be honoured — annualise an interim
figure where the test says annualised, do not where it says as-reported, and say
which period was used where the test is silent rather than assuming annual
accounts.

## Consequences
- Verified on the bank's format: 28 checks (15 policy items + 13 criteria from four
  uploaded sheets), one agent call, both surfaces reporting the same counts, and
  `reused_policy_assessment: true`. The table's rows populate from the families —
  9 under Credit Policy, 13 TMRAC, 6 Documentation Standards.
- The `p2_policy_exceptions` prompt master is retained, because the template names
  the section and the renderer takes its heading and order from the governed
  masters. Its text now says the section is generated and is never sent to a
  model — a master whose instructions nothing follows is worse than no master.
- ~~The annexure now sees Part II rather than the whole memo, since it renders an
  assessment made before Part I is drafted.~~ **This was not true when written.**
  `_assess_policy` pooled every `initial` job that had reached `complete`, and six
  Part I sections have their dependencies satisfied early enough to be in that
  pool — so the assessment did read Part I, and which parts of it depended on
  worker concurrency. The reasoning underneath the claim was right (Part I
  summarises Part II and introduces no new fact, so the evidence was never only in
  Part I), which is why the error was invisible in the output. ADR-0013 makes the
  evidence a declared set and the statement true.
- **Not addressed:** the assessment is still one agent call over the whole
  checklist. A bank with a 200-item policy will hit a prompt-size limit long
  before it hits a correctness limit, and the fix — batching by family, with the
  verdicts merged — is a change to `_assess_policy` alone.
