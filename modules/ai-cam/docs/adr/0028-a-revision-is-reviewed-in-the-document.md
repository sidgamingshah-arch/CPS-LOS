# ADR-0028 — A revision is reviewed in the document, not read in the chat

**Status:** accepted · **Date:** 2026-09-08

## Context

Asking the assistant to change a section is the one path an analyst actually
uses to edit a memo. ADR-0022 governed what the assistant may propose; ADR-0024
made the deterministic checks run on the proposal *before* the accept. Neither
looked at where the proposal is **read**.

It was read here: a `SuggestionCard` rendered inline in the assistant's column,
which is `372px` wide by the workspace's own grid (`252px | 1fr | 372px`). The
card held

- the instruction,
- up to five warning paragraphs — stale base version, arithmetic contradicted,
  declared structure broken, figures matching no fact, nothing checked — each
  with its own bullet list,
- a **unified diff**: raw markdown `+`/`-` lines, `11.5px` monospace,
  `max-height: 420px`, with its own horizontal *and* vertical scrollbars,
- then Accept and Reject.

Five separate problems, and only the first is about width.

**The representation is wrong.** A CAM section is prose and mandated tables, and
the memo renders as markdown everywhere else in the product. A unified diff of
the format's Group Credit Appetite block — eight rows by seven columns of
AED'M — is not that table; it is the table's source, wrapped at 350px. Deciding
whether a revision is right meant reading diff syntax in one column and
comparing it, from memory, against the rendered section in another.

**The decision moves.** Accept sat *below* however many warnings the checks had
produced, so where the button was depended on what the verifier found. The one
click that changes a credit memo had no fixed position.

**The rail scrolls itself.** `chat-messages` scrolls to the bottom on every
render, so a second proposal pushes the first out of view, and reading upward
through a long diff fights the autoscroll.

**A deletion is invisible.** A `-` block in a 420px monospace pane, among other
`-` blocks that are merely rewrites, is the change most likely to matter and
least likely to be noticed.

**And none of it was necessary.** `proposed_content` was already on the payload.
Nothing forced a diff-only view; it was simply what got built.

### The alternative that was measured and rejected

Splitting the document column to show current and proposed side by side is the
obvious answer, and it was mocked at the real proportions before this was
decided. On a 1440px window the document column is about **770px**; two panes
make that **~375px each**, and the Group Credit Appetite table needs about
**740px**. So both halves scroll sideways independently — today's defect, one
column wider — and a reviewer reads the whole section twice to find the one row
that moved. Side-by-side wins on prose and loses on tables, and this bank's
format is full of mandated tables.

## Decision

**A proposal is a review of the document. It opens where the section lives, at
full width, and the conversation keeps a one-line referral.**

### 1 — The proposal is reported as BLOCKS of the memo

`cam.common.blockdiff` answers a different question from `difflib`: *given the
section as it stands and the section as proposed, which blocks of the memo would
change, and what changed inside them.*

| status | meaning |
|---|---|
| `same` | identical — rendered plainly, out of the way |
| `changed` | in both and differing: the exact table **cells** that differ, or the word **runs** that moved |
| `added` | the revision introduces this block |
| `removed` | the current section has it and the proposal drops it |

Four things this gets right that a line diff cannot:

**A table is one block.** Its header, rule and rows render as a single grid, so
splitting per line would report "six blocks changed" for one edited figure and
mark the rows around it as untouched neighbours of themselves.

**Blocks are aligned, not compared by index.** A revision that inserts a
paragraph must not report every block after it as changed — which is exactly
what position-by-position comparison does, and a review that reports everything
as changed reports nothing.

**Reflow and emphasis are not changes.** The same normalisation `structure.py`
applies to a table cell, for the same reason: a drafter who re-wrapped a
paragraph or bolded a total row has not changed the memo, and reporting it
trains a reviewer to stop reading the marks.

**Word runs are word-level.** `2.43x` → `2.96x` is one figure replaced. A
character diff reports `2.` kept, `4`/`9` swapped, `3`/`6` swapped — true, and
useless to somebody deciding whether the new number is right.

Computed **in the output service**, beside the unified diff, not in the browser.
It is deterministic logic that decides what a reviewer is shown, so it belongs
where it can be tested exactly — and it is snapshotted against
`base_version_no` for the same reason `diff` is: the section moves on while the
proposal waits. A row written before this existed serves an empty review, and
the reader falls back to the unified diff rather than showing an empty pane
claiming there is nothing to see.

### 2 — A deleted block stays on screen

This is the one that earns the single pane. A rendering of the proposed text
alone **cannot mark content that is not there**, so a dropped paragraph would
vanish silently. Removed blocks are kept in the sequence, in the position they
occupied, rendered struck through. Without that, the case for one pane over two
collapses — and it is the only thing side-by-side does structurally better.

### 3 — The findings are chips, and the actions are pinned

Five stacked warning paragraphs become a chip strip: `Arithmetic contradicted`,
`Revises older text`, `Breaks declared structure`, `Figures matching no fact`,
`Not checked`. Each expands on click; only findings that exist appear, because a
chip reading "0 problems" is a claim and a reader who learns the strip is always
populated stops reading it. They are ordered by consequence rather than by where
the verifier produced them: the one that **refuses** the accept is first.

**Accept, Reject and Ask again sit in a bar pinned below the scrolling body**,
so the decision does not move with however much the checks found. What is
refused is still refused, and says so at the click.

### 4 — Ask again is a first-class exit

A refused proposal previously had two exits: reject, or retype the instruction.
Neither is right when the instruction was fine and the arithmetic was not.
**Ask again** hands the instruction back to the composer, scoped to the section,
for the analyst to reword — and does **not** send it, because the same
instruction would produce the same refused revision. The proposal stays pending:
a follow-up question is not a rejection.

### 5 — The rail refers; it does not render

The conversation keeps a compact card: what was proposed, how many blocks it
moves, how many findings, and whether accepting is refused. Two buttons:
**Review** and **Reject**.

**Reject stays in the rail** — the analyst has decided against it, and making
them open a proposal to dismiss it is friction with no purpose. **Accept lives
only in the review**, because accepting changes the memo and should not be
possible without the change on screen. Asking for a revision opens the review
immediately; the analyst asked for a change, and making them click again to see
it is the friction this replaced.

Review state lives on `CamPage`, not in either column: the conversation is one
column and the memo is another, and the page is the only thing that can see
both. Opening a review **takes the outline to the section the proposal revises**,
and the reviewed section is looked up by the proposal's own `section_id` rather
than by whatever is selected — those agree when the review opens and can
diverge afterwards, and rendering another section's text under the Current flip
would be a comparison against the wrong document.

## Consequences

**The reading area triples**, from ~350px of monospace to the full ~770px
document column, rendered as the memo.

**A reviewer sees the memo, not its source.** A table is a table, a total is in
its row, and a changed cell is outlined where it sits.

**Word marks are listed beside a changed paragraph, not highlighted inside it.**
Aligning marks onto rendered markdown means substituting into sanitised HTML,
and a substitution that lands one word off puts a false strike-through in the
text of a credit memo. A list is exact by construction. This is a deliberate
step down in polish for a step up in truthfulness.

**Tables are rendered from their cells**, not through the markdown pipeline,
because the marking has to be per cell. That means the review's table rendering
and the memo's are two code paths for the same content — a real cost, accepted
because "this table changed" is not a reviewable statement about an
eight-by-seven grid.

**The conversation is a conversation again.** A rail whose every turn is 400px
of monospace was not one.

**`SuggestionCard.tsx` is deleted, not left unused.** Dead UI that still
compiles is how a stale surface comes back.

**One test moved rather than lapsing.** `test_the_panel_warns_before_the_click_rather_than_after`
pinned the old card. Its guarantee is unchanged and now lives in
`tests/test_revision_review.py`, pinned as **two links** because the review
composes them: `blocked` must include both staleness and arithmetic, and the
accept button's `disabled` must include `blocked`. Either link breaking puts a
refused revision behind a live button. What stays in `test_output_service.py` is
the one assertion that has to: that nothing put the old surface back.

## What this does not do

**No inline word marks in the rendered prose.** See above — the honest version
needs plain-text alignment between the markdown source and the rendered output,
which is machinery this does not have. The "what moved" strip is the interim.

**No review of a whole-document proposal.** Document-scope chat does not produce
a suggestion at all (only `scope: "section"` does), so there is nothing to
review. Unchanged by this.

**No side-by-side option.** It was measured and rejected on the table case, and
adding it as a toggle would mean maintaining two review surfaces for the
minority case the Current flip already covers.

**The Current flip shows the section as it is NOW**, not the base version the
proposal was computed against. Those differ exactly when the proposal is stale —
which is a refusal with its own chip and its own explanation, so the flip is not
where that has to be caught. Rendering the base version would need a version
fetch and would show text nobody can accept onto.

## Alternatives rejected

**Side-by-side rendered panes.** Measured above: ~375px per pane against a table
needing ~740px, and the whole section read twice to find one row.

**Inline track-changes marks in the rendered prose.** What an analyst knows from
Word, and the most familiar of the three. Marking a changed table *cell* inline
needs cell-level diffing and re-rendering anyway, and marking prose needs the
alignment machinery above — so the familiar version is the one most likely to
put a strike-through through the wrong words in a credit memo.

**A modal over the workspace.** Full width without touching the layout, and it
hides the outline and the conversation the review is about. A review is not an
interruption of the work; it is the work.

**Keep the diff and widen the chat column.** Cheapest, and it fixes none of the
five problems: the representation is still diff syntax, the button still moves,
the rail still autoscrolls, and a deletion is still invisible.

**Compute the block review in the browser.** `proposed_content` is already
client-side, so it is possible. It puts deterministic logic that decides what a
reviewer is shown outside the reach of the test suite, and it would recompute on
every render of a 28-section memo rather than once when the proposal is made.
