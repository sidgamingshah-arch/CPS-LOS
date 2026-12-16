# ADR-0013 — The policy assessment runs inside the declared dependency graph

**Status:** accepted · **Date:** 2026-08-24

## Context
ADR-0011 made `p2_policy_exceptions` a generated `policy` job and said scheduling
needed no special case. That was true of the job's *release* — the sections that
declare `depends_on: [p2_policy_exceptions]` are freed by the ordinary machinery —
and false of its *inputs*.

`_assess_policy` pooled **every `initial` job on the run that had reached
`complete`** and assessed the checklist against that. Three consequences, none of
them visible in the output:

- **The evidence set was whatever had finished.** Six Part I sections have
  dependencies satisfied early and complete before the policy job is claimed, so
  they were read as evidence. The format's own rule is that Part I summarises
  Part II and introduces no new fact — so a control could be concluded from a
  *summary of* the evidence rather than the evidence.
- **It was scheduling-dependent.** Which sections had finished is a function of
  worker concurrency, so the same run could be assessed on a different pool
  twice, with no record of which.
- **Declaring `depends_on` on the job was decorative.** Narrowing the declared set
  moved the release gate and changed nothing about what was assessed. A
  configuration field that has no effect is worse than an absent one.

And the section the format most wants to consume the assessment could not.
Section 24 asks Key Risks and Mitigants for *"the basis of risk acceptance"* —
an argument about the exceptions the assessment names. ADR-0012 handed that
section the obligor's *parameters* instead and reasoned that a verdict could not
reach a Part II section without a cycle. That reasoning was sound given a
computed evidence set that included everything, and wrong once the set is
declared: the assessment does not need Key Risks, so the edge only has to run one
way.

## Decision
**One declared graph, in both directions, validated on publish.**

- `p2_policy_exceptions` declares its evidence: the twelve Part II sections that
  establish facts, plus `p1_relationship_economics`. It excludes itself and it
  excludes `p2_key_risks_mitigants`.
- `p2_key_risks_mitigants` declares `p2_policy_exceptions` alongside the three
  sections it argues from, so it is drafted **after** the assessment and receives
  the rendered table as `section_output` grounding — the same mechanism the Part I
  summary sections use.
- `_assess_policy` **filters the pool to the declared set**. The declaration is
  now the definition of the evidence, not a hint about ordering.

`p1_relationship_economics` is in the evidence set despite being Part I. It has no
dependencies of its own, and its RAROC (Direct APR) row is the only place in the
memo that figure is established, so a risk-acceptance parameter written against
RAROC cannot be positioned without it. Presentation order is untouched — these
edges control what must be drafted first, nothing else.

### A cycle must fail loudly, because it used to fail silently
Declaring edges by hand in both directions makes a cycle one edit away, and a
cycle had **the worst failure mode a pipeline can have**: every job stays
`queued`, `_claim_next` finds nothing claimable and returns None, and
`reap_stuck_jobs` cannot help because it only looks at jobs whose status is
`running`. The run sat at "running" with no error, no log and no notification.

Three guards, deliberately layered, because each catches what the others cannot:

1. **The publish-time validator** already rejects a cyclic graph. It is the only
   guard that prevents the state rather than reporting it — and it is now
   exercised against the *shipped* template, both that it passes and that
   reversing one declared edge is refused.
2. **`fail_blocked_runs(grace)`** fails the queued jobs of a run that is admitted,
   has queued work, has nothing running, and has nothing claimable. The jobs are
   failed rather than the run, because `_maybe_finalize` returns early unless the
   run is queued or running — failing the run directly would strand it with no CAM
   hand-off, no gap trailer and no completion event. The error names the unmet
   dependencies and says plainly that retrying cannot help: `depends_on` is
   snapshotted on the job row from the run's immutable resolution, so only a new
   run picks up a template fix.
3. **`drain()` no longer treats an empty claim as an empty queue.** A synchronous
   drain asks the detector with grace 0 (it has no concurrent claimer that could
   be mid-flight) and stops only when that finds nothing either. Failing a blocked
   job releases anything waiting on it, so the loop resumes rather than returning.

The detector's predicate is narrow on purpose: a healthy run has
queued-but-unready jobs for as long as their dependencies are drafting, and a
detector firing on "nothing claimable right now" would fail perfectly good runs.
Both halves are tested — the blocked run fails, the mid-flight run does not. The
readiness rule itself is extracted as `_job_ready`, because a detector that
re-implemented half of it would call a legitimately waiting memo-level phase
blocked.

### The fact cap no longer cuts what the selection chose
Two caps sat in series and only the first knew about the checklist: the worker
ranked facts for relevance and cut to `MAX_ASSESSMENT_FACTS`, then the prompt
builder printed its own first 40. A fact deliberately selected for a check could
be dropped after being selected. `MAX_FACTS_IN_PROMPT` is now aligned to the
selection cap, and a genuine overflow prints `N further fact(s) not shown` rather
than truncating in silence.

## Consequences
- Verified live on the bank's format. The policy job is claimed 26th of 35 —
  after all twelve Part II evidence sections and `p1_relationship_economics` —
  `p2_key_risks_mitigants` is claimed after it, and its grounding now lists
  **`Section output · Policy Exception / Breaches`**. The ordering is data, not
  luck: the same graph produces the same evidence under any concurrency.
- **Filtering the pool changed one verdict, in the direction that matters.**
  Measured on the same seed with the filter off and on: 9 compliant / 6 not
  assessable becomes 8 / 7. The control that moved is
  `policy:ae:documentation_standards`, which was being concluded from
  `p1_security_collateral_summary` — a Part I summary — rather than from the
  Part II section that establishes documentation status. Nothing was lost; a
  conclusion drawn from a restatement is now correctly reported as not assessable.
- **ADR-0011 said "the annexure now sees Part II rather than the whole memo".**
  That was not true when it was written: six Part I sections completed first and
  were pooled. It is true now, and is a property of the declared graph rather
  than an accident of ordering.
- **ADR-0012's "Not addressed" is closed.** A departure reaches Key Risks as the
  assessment's own wording, not only as an un-positioned parameter. The section
  still declares `uses_rac_parameters`, because the table names departures and not
  the criteria a departure was measured against — it needs both.
- **Not addressed:** the evidence set is hand-declared per template, so a bank
  authoring its own format must get it right. The validator catches a cycle and an
  unknown code; it cannot tell that a section carrying evidence was left out of
  the set, which would show up as a control that is quietly never assessable.
