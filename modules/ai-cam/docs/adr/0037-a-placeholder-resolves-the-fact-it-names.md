# ADR-0037 — A placeholder resolves the fact it names, and a verdict names its party

**Status:** accepted · **Date:** 2026-09-24
**Amends:** ADR-0010 (party attribution is not free on the assessment path) ·
ADR-0011 (the exception family and the test are authorable) · ADR-0025 (a
section's queries have a surface) · ADR-0003 (effective-dating has an input)

## Context

Four findings with one shape: a fact the platform holds, and a path that does
not carry it.

**`{{case_type}}` resolved to the coverage segment.** At all three runtime sites
and in the prompt sandbox, `case_type` was `case.get("segment", "")`. The
segment code list admits exactly `corporate | institutional | privileged`, so
`{{case_type}}` could never contain "ntb", "annual review" or "renewal" — and
four shipped prompts branch on precisely those words. One of them mandates a
literal output: on an ETB annual review, the commonest wholesale credit file
there is, Section 12 Credit Structure could print `NA — not an annual review.`
in place of the pari passu ranking and bank-share-of-limits narrative the format
requires. There was no field on the intake screen to correct it with.

The fact was not missing. The `review_type` code list has shipped from the
start, described as *"Nature of the credit application (drives the format's
conditional guidance)"*, and **nothing read it**.

**The policy/RAC assessment did not know which party anything was about.** The
snapshot handed to the agent was `[{"section_code", "name", "content"}]`, and
`drafted` holds one row PER PARTY for a per-entity section. The block
instruction actively strips the subject ("Do not write a heading of your own;
the renderer prints {subject_name} above your block"), so the agent received
several identically-titled blocks — while the memo prints `Under: RAC —
<party name>` above the verdict it reached. A gearing breach belonging to
obligor B could print against obligor A's negotiated criteria. There was also a
ref collision: `rac:{source_key}:{code}` where `source_key` is a document label,
so two parties' sheets both called `RAC.pdf` with criterion `GEAR-01` produced
one ref and one verdict printed twice.

ADR-0010 claims *"An FI guarantor is therefore never judged against the
borrower's sector parameters."* That is true of the per-entity commentary path,
which filters RAC parameters by subject, and false of the path that produces the
verdict.

**Governed fields with no input.** `PolicyItem` carries `exception_family`,
`metric`, `operator`, `threshold`, `unit` and `basis`; the form rendered none of
them, so every bank-authored item was filed as `credit_policy` and every
measurable requirement reached the agent as prose to have an opinion about.
`external_queries` likewise: the prompt editor prints *"Declare queries to ask
it something this section actually needs"* and there was no field, so all five
shipped externally-grounded sections carry zero queries. `effective_from` is
complete on the server, marked ✔ implemented in traceability, and the version
editor never sent it.

## Decision

**1. `{{case_type}}` resolves from `Case.review_type`, as the code list's
LABEL.** The label, because the prompts branch on prose: "Annual Review —
unchanged basis" is what a model can match against "an annual review or
renewal"; `annual_review` is a key. `{{relationship}}` keeps carrying etb/ntb,
which is a different fact — `contracts.md` lists the two side by side as
separate placeholders, which is evidence the binding was a defect rather than a
choice. Required at intake when the bank has published the list, and not when it
has not, so an install in stages never blocks intake. Snapshotted onto the run
with every other credit fact.

**2. The subject travels with the block, end to end.** `subject_name` on the
assessment snapshot and in the agent's section heading; `party_name` on the
checklist line; pooled facts tagged with their party; the RAC ref scoped by
`party_id` first; `transaction` naming every party rather than only the primary
borrower. The deviation agent is told the rule in as many words: two blocks with
different subjects are different entities, and a criterion negotiated with a
guarantor is not a test of the borrower.

**3. The same fix for the reconcile pass.** Its contract was keyed on
`section_code` alone, so a per-entity section's blocks collapsed to one key,
only the last party's could be flagged, and it was re-drafted to resolve figures
that legitimately differ. Keyed on `(section_code, subject)` now, in the
payload, in the verdict and in the trail — which reports `12 (Acme Steel Ltd)`
rather than `12`.

**4. The governed fields have inputs.** A family select, an operator select and
metric/threshold/unit/basis on the policy form — clearing the measurement when
the requirement stops having one, because a threshold nobody set is worse than
none. A JSON textarea for `external_queries`, plus a `uses_rac_parameters`
checkbox. A date input for `effective_from` on both posts, and a published
version dated forward renders as **scheduled** rather than as plain
`published` — the two were indistinguishable, so there was no way to tell which
one was resolving.

## Consequences

- The RAC ref changed shape, so stored refs from before this are not comparable
  with new ones. They are per-run snapshots, and a memo carries its own; nothing
  reads a ref across runs.
- `external_queries` is edited as JSON, following ADR-0018's precedent: a
  bespoke row builder for a shape this nested would be used twice and maintained
  forever. The placeholder shows a worked example rather than an empty box.
- The policy form's `exception_family` list now matches the backend Literal.
  `types.ts` declared `'other'`, which was in no Literal and would have 422'd.
