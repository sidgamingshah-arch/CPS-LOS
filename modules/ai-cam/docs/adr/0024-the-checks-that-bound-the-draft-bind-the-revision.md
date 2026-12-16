# ADR-0024 — The checks that bound the draft bind the revision

**Status:** accepted · **Date:** 2026-09-02

## Context

A model-drafted section passes two deterministic checks before it reaches a memo:

- **`cam.common.structure.verify`** (ADR-0018) enforces the section's declared
  contract — exact rows and columns in order, decimal places, no empty cells,
  and every declared total **recomputed from its own named constituents**.
- **`cam.common.citations.cite_figures`** (the figure-integrity arc) traces every
  printed figure to a fact extracted from that section's own source documents, or
  to the statements it is computed from, re-checking the arithmetic.

Both are deterministic and cost zero tokens. Both ran only at generation.

**Accepting a chat suggestion ran neither.** They live in orchestration, keyed to
the run's job; the output service, which owns editing, had no structure or
citation code at all. So the one path a person actually uses to change a memo was
the one path with no arithmetic check on it.

### What that cost, concretely

Section `p4_financial_analysis` declares a table whose `Sub-Total` is recomputed
from `Revenue` and `Other`. The analyst types *"add FY2025 to the table."* The
model adds a column:

| Item | FY24 | FY25 |
|---|---|---|
| Revenue | 100.0 | 110.0 |
| Other | 50.0 | 55.0 |
| Sub-Total | 150.0 | **180.0** |

110.0 + 55.0 is 165.0. Accept appended that as v2 with the total never re-summed
and the three new figures never traced — while the **Data Gaps annexure**, written
at generation from what the run actually had, still stated that FY2025 statements
were unavailable. The memo printed figures its own annexure denied existed, over
arithmetic that contradicted itself two rows up.

Governing the assistant's prompt (ADR-0022) makes that much less likely. It is not
a check.

## Decision

**A proposed revision is re-verified against the same contract and the same facts
the draft it revises was verified against — when it is proposed, and again when it
is accepted.**

### 1. The contract is pinned, not looked up

`SectionJob.structure_contract` stores the resolved `checks` block at generation.
The prompt master moves on; a revision accepted in June must be measured against
the contract the memo was written under in March, not against one nobody applied
to it. Served from
`GET /api/runs/{run}/sections/{code}/evidence` beside the facts that endpoint
already returned. Empty for a section with no contract and for jobs written before
this existed — and a caller must report those as **not assessed**, never as a pass.

### 2. Only what the revision INTRODUCES is traced

`verify_revision(current, proposed, evidence)` compares the figures in the proposal
against the figures in the text it revises, and reports only the new ones that
match no extracted fact. A figure already in the section is a pre-existing
condition: naming it here would blame this edit for it, and bury the one figure
that is actually new behind a list of ones that are not.

The finding is stated as exactly what is known — *matches no fact extracted for
this section*. The generation-time check has the source documents' text in hand
and can separate "in the file but not among the extracted facts" (a retrieval
shortfall) from "in no source at all" (fabrication). Here only the facts are
available, and claiming the stronger finding would make a retrieval shortfall look
like a fabrication.

### 3. Arithmetic is refused; everything else is recorded

`structure.verify` now returns an additive **`arithmetic`** list: the subset of
violations in which a stated total contradicts the constituents printed beside it.
Callers reading `violations` see no difference.

- **Arithmetic → `422`.** A total that disagrees with its own printed parts is
  false on the page, in a way no reading of the contract changes. It must not
  become a version of a credit memo. The message names the table, the column, the
  stated figure and the recomputed one, so the analyst can re-ask precisely. The
  proposal stays **pending** — a refusal is not a decision, and reject is the way
  out.
- **Everything else → accepted, and recorded.** A missing mandated row, wrong
  decimal places, an untraceable figure. A contract can legitimately be narrower
  than what the bank now wants a section to say, and a figure can legitimately come
  from a source the extractor missed. Refusing on those would make the assistant
  unusable on exactly the sections whose contracts are strictest — and a platform
  that blocks a credit officer's edit because a deterministic check disagreed with
  it has overruled the person accountable for the memo.

### 4. Checked before the decision, recorded after it

The verdict is computed when the proposal is **made** and stored on the
`Suggestion`, so the card prints what the revision would break while there is
still a decision to make. A verdict recorded only afterwards is archaeology, not a
control: the analyst is the only person who can act on it, and only beforehand.

At accept it is **re-run, not trusted from the row** — the stored verdict describes
the proposal when it was made, and a section regenerated in between changes both
the baseline text and the pinned contract. The fresh verdict lands on the new
`SectionVersion`, and its headline goes into `cam.suggestion_accepted`, because
*"was this revision checked, and did it pass"* is a question an auditor asks about
a memo rather than about a row.

### 5. Fails open, and says so

An unreachable orchestration must not stop an analyst editing a memo, so
`fetch_section_evidence` returns `None` and the verdict is `assessed: false` with
the reason. Failing open **silently** would be worse than not checking: a verdict
reading "passed" because nothing ran is a lie a reviewer would act on. The history
drawer prints *accepted unchecked* for such a version.

### 6. The whole memo is swept at sign-off

The accept path checks what the MODEL proposes. It cannot check what a person
TYPES: autosave fires 1.2 seconds after a keystroke stops, and a gateway hop per
save is not on. So a total an analyst typed by hand — or a figure with nothing
behind it — reached a signed memo with nothing anywhere having looked at it.

`sweep_memo` closes that at **sign-off**, which is the one moment where a single
pass over the whole memo is both cheap and exactly right: it happens once, the
text is final, and the person doing it is the person accountable for what it says.

It sweeps every section whose head is `manual` or `chat_suggestion` — precisely
the text no check has seen. `generated` and `regeneration` heads are skipped
deliberately: the pipeline already verified those and recorded its verdict on the
run, including a FAILED one it chose not to block on, which is generation's
decision to have made and not this sweep's to overturn. Re-checking them here
would also fail every mandated-table section on a run with no model configured —
truthfully, but about the offline stand-in rather than about the bank's memo. It
also keeps sign-off cheap: a handful of hops rather than one per section.

The same line holds. **Arithmetic blocks sign-off** (`409`, naming the section,
the column, the stated figure and the recomputed one). A section that no longer
matches its declared shape, or carries a figure matching no extracted fact, is
recorded and signed.

`GET /api/cams/{id}/pre-finalise` runs the same sweep as a **read**, so the
dialog can print what will block and what will merely be on the record while
there is still something to do about either — a finding recorded on a version is
not a finding the signer sees. The report is stored on the memo (`Cam.verification`)
and its headline goes into `cam.finalised`, because *"was this checked when it was
signed, and what did it find"* is asked of a signed memo long after the response
that carried the answer is gone. An unassessed section never blocks and is never
rendered as a pass.

### 7. The Data Gaps annexure is amended at sign-off

The annexure (FR-D05) discloses the inputs the RUN did not have — including the
figures the drafter could not trace. It is never editable and it was never
recomputed. So a memo could be signed asserting figures that the same memo said
were unavailable.

That is worse than a plain error. It is not a wrong statement about the run; it is
a statement that had stopped describing the document it sits in. A reviewer
checking one part of a memo against another found it arguing with itself, which
costs them their reason to trust any of it.

At sign-off, `build_annexure_amendment` produces a trailer and the platform
**appends** it as a new version of the `_gaps` section:

- **the figures the sweep found in text added after drafting**, section by
  section, stated as what is known — they match no fact extracted from the
  documents this draft was written from, and may come from a source the
  extraction did not reach;
- **the edited sections that could not be re-checked**, whose text is neither
  verified nor known to be wrong.

Structural findings are deliberately **kept out**. A table that no longer matches
its declared shape is a formatting matter; putting it here would make the annexure
about two things and dilute the one thing a reviewer reads it for. Those stay on
`Cam.verification` and in the sign-off dialog.

Three properties matter more than the wording:

- **Appended, never rewritten.** The original text is the run's own honest record
  and stays word for word. The amendment is a new `SectionVersion`, so the history
  says when it was added and why.
- **Nothing is appended when there is nothing to say.** A memo nobody edited keeps
  a single-version annexure, exactly as generated.
- **Its own source, `sign_off_amendment`.** Not `manual` — no person typed it, and
  that would also put it inside the sweep's own scope and have the sweep verify its
  own output. Not `generated` — that would claim the pipeline drafted it, print
  *"Drafted by the model"* in the history over text no model wrote, and count as
  machine drafting in the lifecycle roll-up. Registered in `lifecycle.SOURCES`,
  because a source that module does not know is counted in `versions_total` and
  dropped from the per-source breakdown, so the two silently stop adding up.

The annexure remains **never editable by a person**: the platform writing it is
not a human edit, and the refusal that says so is unchanged.

## Consequences

**The example above is now refused**, with *"under 'FY25', 'Sub-Total' states 180.0
but 110.0 + 55.0 = 165.0"*, and the same revision with the total corrected is
accepted — with its three introduced figures on the record, visible on the card
before the click and on the version afterwards.

**The card is where this pays.** It prints the arithmetic finding, the contract
violations, the introduced figures and their bearing on the Data Gaps annexure.
Most of the value is in the accept that never happens.

**A chat turn now makes one more gateway hop.** Deterministic and zero-token once
the evidence is in hand, and on the same request that already calls a model — so
it is not the slow part.

**Old memos degrade honestly.** A job written before the contract was pinned serves
an empty contract, so `structure` is `None` — no verdict rather than an unearned
pass. Figure tracing still works: it needs only the facts, which were always there.

**Sign-off has two gates, in that order.** Every AI proposal must be decided, and
then the sweep must find no false total. The order matters: sweeping a memo whose
proposals are still pending would report on text nobody has settled.

**A memo now records how it was checked when it was signed.** `Cam.verification`
carries the sweep — which sections were re-verified, which could not be, and what
was found and signed anyway. On the acceptance walkthrough's own signed memo that
is one section swept and three figures matching no extracted fact recorded.

**Signing costs a handful of gateway hops**, one per hand-edited or accepted
section and none for the rest. A 26-section memo with two edited sections makes
two.

**A memo can still be signed carrying a finding**, by design: a broken contract or
an untraceable figure is stated and signable. What changed is that it can no
longer be signed *without anyone having been told* — the analyst on the card, the
signer in the dialog, and now the memo's own reader in its annexure.

**The annexure is no longer a pure function of the run.** It is the run's
disclosure plus, where the memo was edited, what the sign-off found. That is the
cost of it describing the document it sits in rather than the process that started
it, and it is the right trade — but a reader who assumed the trailer was
reproducible from run data alone will find it is not, which is why the amendment
says on its face when it was added.

## What this deliberately does not cover

**Every keystroke.** Autosave fires 1.2 seconds after typing stops, and a figure a
person types is that person's own statement, attributed to them in the version
history. It is checked once, at sign-off, rather than a thousand times while being
written.

**Judgement.** Materiality and consistency are not re-run on an edit or at
sign-off. They cost tokens and latency, and they are the class of finding a credit
officer is entitled to overrule. Only the deterministic pair is checked.

## Alternatives rejected

**Refuse any contract violation.** Simple and wrong: a bank whose section contract
mandates three rows would find the assistant unable to add a fourth, and the
platform would be enforcing a master against the judgement of the officer signing
the memo.

**Record everything and refuse nothing.** Consistent with generation, where a
structural violation records FAILED and does not stop the run — but generation has
a revision loop and a person reading the run page afterwards. An accept is a
person committing text *now*, and a self-contradicting total is the one finding
where there is nothing to weigh.

**Re-run the model's own critics (materiality, consistency) too.** They cost tokens
and latency on a synchronous keystroke path, and they are judgement rather than
arithmetic — the class of finding an analyst is entitled to overrule. The
deterministic pair is what a person cannot reasonably disagree with.

**Parse the violation strings to classify them.** The obvious shortcut, and
fragile: the classification would live in a regex over English prose that the
verifier is free to reword. `_check_totals` knows what it found, so it says so.
