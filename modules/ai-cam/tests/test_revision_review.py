"""A revision is reviewed in the document, not read in the chat.

A proposal used to arrive as a unified diff inside the assistant's 372px rail:
raw markdown `+`/`-` lines in monospace, under up to five warning paragraphs,
with the accept button below all of it — so the button moved depending on how
much the checks had found. The memo renders as markdown everywhere else in the
product, so deciding whether a revision was right meant comparing diff syntax in
one column against a rendered section in another, and the format's mandated
Group Credit Appetite block is eight rows by seven columns.

Splitting the reading area to show before and after side by side was considered
and rejected on the numbers: it halves a ~770px column, and that table needs
about 740px, so both halves scroll sideways independently and nothing is gained.

So the proposal is reported as BLOCKS of the memo, rendered at full width with
the changed ones marked. What is pinned here:

  * blocks are aligned, not compared by index — an inserted paragraph must not
    report every block after it as changed;
  * a table is one block, and its changed CELLS are named;
  * a REMOVED block stays in the sequence, in position. A single pane cannot
    mark content that is not there, so without this the change most likely to
    matter is the one least likely to be seen, and the whole case for one pane
    over two collapses;
  * reflow and emphasis are not changes;
  * the review is snapshotted on the suggestion beside the unified diff, and a
    row written before it existed falls back to the diff rather than showing an
    empty pane;
  * the surfaces that must warn BEFORE the click still do.

See docs/adr/0028-a-revision-is-reviewed-in-the-document.md.
"""
from __future__ import annotations

import pathlib
import re

from cam.common import blockdiff
from cam.common.blockdiff import block_review, review_summary, split_blocks

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "frontend" / "src"

# The bank's own mandated table, trimmed to four columns: what a revision to a
# fixed-format section actually looks like.
TABLE_BEFORE = """| Limit Type | Existing Approved | Proposed Total Limit (a) | Inc / (Dec) |
|---|---|---|---|
| Funded Limit | 900.0 | 900.0 | — |
| Unfunded Limit | 1,100.0 | 1,100.0 | — |
| Sub-Total | 2,000.0 | 2,000.0 | — |"""

TABLE_AFTER = """| Limit Type | Existing Approved | Proposed Total Limit (a) | Inc / (Dec) |
|---|---|---|---|
| Funded Limit | 900.0 | 840.0 | (60.0) |
| Unfunded Limit | 1,100.0 | 1,100.0 | — |
| Sub-Total | 2,000.0 | 2,000.0 | — |"""


def _status(blocks: list[dict]) -> list[str]:
    return [b["status"] for b in blocks]


# --------------------------------------------------- blocks are what a reader sees
class TestABlockIsWhatTheReaderSees:
    def test_a_table_is_one_block_not_one_per_row(self):
        """Its header, rule and rows render as a single grid. Split per line, one
        edited figure would report six changed blocks and mark the rows around it
        as untouched neighbours of themselves."""
        blocks = split_blocks(f"Intro paragraph.\n\n{TABLE_BEFORE}\n\nClosing note.")
        assert len(blocks) == 3
        assert blocks[1] == TABLE_BEFORE

    def test_a_table_with_no_blank_line_around_it_is_still_its_own_block(self):
        """Markdown does not require one, and a drafter who omits it has not
        merged the table into the paragraph above."""
        blocks = split_blocks(f"Intro paragraph.\n{TABLE_BEFORE}\nClosing note.")
        assert blocks == ["Intro paragraph.", TABLE_BEFORE, "Closing note."]

    def test_a_heading_is_its_own_kind(self):
        blocks = block_review("## Leverage\n\nText.", "## Leverage\n\nText.")
        assert [b["kind"] for b in blocks] == ["heading", "prose"]

    def test_blank_runs_do_not_become_blocks(self):
        assert split_blocks("A.\n\n\n\nB.\n\n") == ["A.", "B."]

    def test_a_prose_line_containing_a_pipe_is_not_a_table(self):
        (block,) = split_blocks("Cover is 4.15x | annualised, per the certificate.")
        assert blockdiff._kind(block) == blockdiff.KIND_PROSE


# --------------------------------------------------- alignment, not position
class TestBlocksAreAlignedNotComparedByIndex:
    BASE = "Para one.\n\nPara two.\n\nPara three."

    def test_an_inserted_paragraph_does_not_change_the_ones_after_it(self):
        """The failure mode of comparing index by index, and the reason a review
        that reports everything as changed reports nothing."""
        blocks = block_review(self.BASE, "Para one.\n\nNew para.\n\nPara two.\n\nPara three.")
        assert _status(blocks) == ["same", "added", "same", "same"]

    def test_a_dropped_paragraph_is_reported_where_it_was(self):
        blocks = block_review(self.BASE, "Para one.\n\nPara three.")
        assert _status(blocks) == ["same", "removed", "same"]
        assert blocks[1]["text"] == "Para two."

    def test_a_removed_block_carries_the_text_that_is_going(self):
        """It exists only in the current section, so `text` must be the CURRENT
        form — there is no proposed form of a deletion to render."""
        (block,) = [b for b in block_review("Keep.\n\nGoing away.", "Keep.")
                    if b["status"] == "removed"]
        assert block["text"] == "Going away."

    def test_reflow_and_emphasis_are_not_changes(self):
        """A drafter who re-wrapped a paragraph or bolded a row label has not
        changed the memo, and reporting it trains a reviewer to stop reading the
        marks."""
        blocks = block_review("Leverage eased to **2.43x** on\na net basis.",
                              "Leverage eased to 2.43x on a net basis.")
        assert _status(blocks) == ["same"]
        # ...and the text carried is the PROPOSED form, since that is rendered
        assert blocks[0]["text"] == "Leverage eased to 2.43x on a net basis."

    def test_a_figure_change_is_a_change(self):
        blocks = block_review("Leverage eased to 2.43x.", "Leverage eased to 2.96x.")
        assert _status(blocks) == ["changed"]

    def test_a_replacement_that_adds_a_block_reports_the_surplus_as_added(self):
        """Two paragraphs rewritten as three. The pairs are `changed`; the third
        is `added`, and dropping it would lose a paragraph of the memo from the
        review entirely."""
        blocks = block_review("Alpha one.\n\nBravo two.",
                              "Alpha changed.\n\nBravo changed.\n\nCharlie brand new.")
        assert _status(blocks) == ["changed", "changed", "added"]
        assert blocks[2]["text"] == "Charlie brand new."

    def test_a_replacement_that_drops_a_block_reports_the_surplus_as_removed(self):
        """Three paragraphs rewritten as two, which is the same hole the other
        way round — and the direction that loses a DELETION, which is the one a
        single-pane review exists to keep visible."""
        blocks = block_review("Alpha one.\n\nBravo two.\n\nCharlie three.",
                              "Alpha changed.\n\nBravo changed.")
        assert _status(blocks) == ["changed", "changed", "removed"]
        assert blocks[2]["text"] == "Charlie three."

    def test_an_empty_current_section_is_all_additions(self):
        assert _status(block_review("", "Only block.")) == ["added"]

    def test_an_empty_proposal_is_all_removals(self):
        """The route refuses an empty proposal outright, so this should never
        reach a reader — but a review that silently reported nothing would be
        the worst possible answer if it ever did."""
        assert _status(block_review("A.\n\nB.", "")) == ["removed", "removed"]


# --------------------------------------------------- prose: which words moved
class TestWhichWordsMoved:
    def test_only_the_changed_runs_are_reported(self):
        """The block is rendered in full directly above them, so a reader looking
        for what moved does not need the words that stayed."""
        (block,) = block_review("Gross leverage of 5.93x on interim EBITDA.",
                                "Gross leverage of 2.96x on annualised EBITDA.")
        assert [r["op"] for r in block["runs"]] == ["del", "ins", "del", "ins"]
        assert [r["text"] for r in block["runs"]] == ["5.93x", "2.96x", "interim", "annualised"]

    def test_a_replaced_figure_is_one_edit_not_four_characters(self):
        """A character diff reports 2.43x → 2.96x as `2.` kept, `4`/`9` swapped,
        `3`/`6` swapped: true, and useless to somebody deciding whether the new
        number is right."""
        (block,) = block_review("Cover of 2.43x.", "Cover of 2.96x.")
        assert [r["text"] for r in block["runs"]] == ["2.43x.", "2.96x."]

    def test_a_span_of_replaced_words_is_one_run_each_way(self):
        """Not one run per word. `get_opcodes` reports a replaced span as a
        single opcode, which is why no same-op merge is needed downstream — a
        merge branch there could never fire (checked over 40k randomised word
        edits), and one written anyway is dead code claiming a guarantee it does
        not provide."""
        (block,) = block_review("a b c d", "a X Y d")
        assert [r["op"] for r in block["runs"]] == ["del", "ins"], block["runs"]
        assert block["runs"][0]["text"] == "b c"
        assert block["runs"][1]["text"] == "X Y"

    def test_the_runs_never_report_two_of_the_same_op_in_a_row(self):
        """The property the absent merge relies on, pinned rather than assumed —
        over a spread of edit shapes, including the ones that alternate."""
        cases = [("a b c d e", "a X c Y e"), ("a b c", "x y z"),
                 ("a b c d", "a d"), ("a d", "a b c d"),
                 ("one two three four five", "one 2 three 4 five"),
                 ("", "all new words here"), ("all old words here", "")]
        for before, after in cases:
            blocks = block_review(before, after)
            for block in blocks:
                ops = [r["op"] for r in block.get("runs") or []]
                assert all(x != y for x, y in zip(ops, ops[1:])), (before, after, ops)

    def test_many_scattered_edits_are_capped_and_say_so(self):
        """A paragraph with fifty scattered edits is not one a reviewer reads run
        by run. ALTERNATING kept and changed words, because a wholesale rewrite
        is a single replaced span and produces two runs — it would pass a cap
        assertion without ever engaging the cap.
        """
        kept = [f"w{i}" for i in range(80)]
        before = " ".join(kept)
        after = " ".join(w if i % 2 else f"x{i}" for i, w in enumerate(kept))
        (block,) = block_review(before, after)
        assert len(block["runs"]) == blockdiff.MAX_RUNS
        # a strip that silently stops is worse than one that says it stopped
        assert block["truncated"] is True

    def test_a_paragraph_within_the_cap_is_not_marked_truncated(self):
        (block,) = block_review("Cover of 2.43x.", "Cover of 2.96x.")
        assert "truncated" not in block

    def test_the_current_form_travels_with_a_changed_block(self):
        """So the Current flip needs no second fetch, and so it is the form as it
        stood when the proposal was made rather than whatever the section says
        by the time somebody opens it."""
        (block,) = block_review("Cover of 2.43x.", "Cover of 2.96x.")
        assert block["was"] == "Cover of 2.43x."


# --------------------------------------------------- tables: which cells moved
class TestWhichCellsMoved:
    def test_the_changed_cells_are_named(self):
        """"This table changed" is not a reviewable statement about an
        eight-by-seven grid of AED'M."""
        (block,) = block_review(TABLE_BEFORE, TABLE_AFTER)
        assert block["kind"] == "table" and block["status"] == "changed"
        # row 1 is the first data row (row 0 is the header); columns 2 and 3
        assert block["cells"] == [[1, 2], [1, 3]]

    def test_the_header_row_is_row_zero(self):
        """So a reported coordinate reads the way a person counts."""
        after = TABLE_BEFORE.replace("Inc / (Dec)", "Inc / (Dec) in GCA")
        (block,) = block_review(TABLE_BEFORE, after)
        assert block["cells"] == [[0, 3]]

    def test_the_separator_rule_is_not_a_row(self):
        (block,) = block_review(TABLE_BEFORE, TABLE_AFTER)
        rows = blockdiff._grid(block["text"])
        assert len(rows) == 4  # header + 3 data rows, no rule
        assert not any(set(r[0]) <= set("-:| ") for r in rows)

    def test_a_gained_row_marks_its_cells_rather_than_nothing(self):
        """A cell that exists on one side only has changed from nothing."""
        after = f"{TABLE_BEFORE}\n| Settlement Limit | 75.0 | 75.0 | — |"
        (block,) = block_review(TABLE_BEFORE, after)
        assert block["cells"] == [[4, 0], [4, 1], [4, 2], [4, 3]]

    def test_bold_row_labels_are_not_a_cell_change(self):
        """The format authors its total rows bold; a drafter who does or does not
        is not editing the memo.

        Asserted on the CELL comparison as well as on the block status. Bolding
        alone leaves the block `same` because block alignment already normalises
        emphasis — so a status assertion passes even with the cell rule broken,
        and the case that matters is a table changed SOMEWHERE ELSE that also
        happens to have been re-bolded.
        """
        bolded = TABLE_BEFORE.replace("| Sub-Total |", "| **Sub-Total** |")
        (block,) = block_review(TABLE_BEFORE, bolded)
        assert block["status"] == "same", block.get("cells")

        # a real edit in row 1, plus bolding in row 3: only row 1 is marked
        both = TABLE_AFTER.replace("| Sub-Total |", "| **Sub-Total** |")
        (block,) = block_review(TABLE_BEFORE, both)
        assert block["status"] == "changed"
        assert block["cells"] == [[1, 2], [1, 3]], block["cells"]

    def test_whitespace_inside_a_cell_is_not_a_cell_change(self):
        """INSIDE the cell, not around it: the grid already strips each cell, so
        padding at the edges never reaches the comparison and testing it proves
        nothing. A run-together double space is what the normalisation is for."""
        respaced = TABLE_AFTER.replace("| Funded Limit |", "| Funded  Limit |")
        (block,) = block_review(TABLE_BEFORE, respaced)
        assert block["cells"] == [[1, 2], [1, 3]], block["cells"]

        # ...and the header too, where a column name is re-spaced
        respaced = TABLE_AFTER.replace("Inc / (Dec)", "Inc  /  (Dec)")
        (block,) = block_review(TABLE_BEFORE, respaced)
        assert block["cells"] == [[1, 2], [1, 3]], block["cells"]

    def test_a_table_replaced_by_prose_falls_back_to_word_runs(self):
        """Not a table-to-table comparison, so cell coordinates would be a lie."""
        (block,) = block_review(TABLE_BEFORE, "The limits table has been withdrawn.")
        assert "cells" not in block
        assert block["runs"]


# --------------------------------------------------- the summary
class TestTheSummaryAnswersScaleFirst:
    def test_it_counts_each_status(self):
        blocks = block_review("A.\n\nB.\n\nC.", "A.\n\nB changed.\n\nD.")
        summary = review_summary(blocks)
        assert summary == {"blocks": 3, "changed": 2, "added": 0,
                           "removed": 0, "unchanged": 1}

    def test_it_survives_no_blocks(self):
        assert review_summary([])["blocks"] == 0
        assert review_summary(None)["changed"] == 0


# --------------------------------------------------- it reaches the reader
class TestTheReviewIsServedWithTheProposal:
    def test_the_suggestion_carries_it(self):
        """Computed in the service, not the browser: it is deterministic logic
        that decides what a reviewer is shown, so it belongs where it can be
        tested exactly."""
        from cam.services.output.models import Suggestion

        row = Suggestion(cam_id="c", section_id="s", instruction="i",
                         proposed_content="x", diff="d",
                         block_review=block_review("Cover 2.43x.", "Cover 2.96x."))
        served = row.to_dict()
        assert served["block_review"][0]["status"] == "changed"
        # the unified diff is still there, for the line-exact view
        assert served["diff"] == "d"

    def test_a_row_written_before_this_existed_serves_an_empty_review(self):
        """And the reader falls back to the unified diff rather than showing an
        empty pane claiming there is nothing to see."""
        from cam.services.output.models import Suggestion

        assert Suggestion(cam_id="c", section_id="s", instruction="i",
                          proposed_content="x", diff="d").to_dict()["block_review"] == []

    def test_the_column_is_migrated_onto_an_existing_database(self):
        source = (ROOT / "src" / "cam" / "services" / "output" / "main.py").read_text()
        block = source[source.index('ensure_columns(engine, "suggestions"'):]
        assert '"block_review": "TEXT"' in block[:400]

    def test_the_route_computes_it_from_the_same_two_texts_the_diff_uses(self):
        """Against `base_version_no`'s content, not whatever the section says
        later — the same snapshot rule the unified diff follows, and for the same
        reason: the section moves on while the proposal waits."""
        source = (ROOT / "src" / "cam" / "services" / "output" / "main.py").read_text()
        assert 'diff=_unified_diff(current_content, proposed,' in source
        assert 'block_review=blockdiff.block_review(current_content, proposed)' in source


# --------------------------------------------------- the surfaces
class TestTheReviewIsInTheDocumentColumn:
    def test_the_proposal_opens_in_the_memo_not_the_rail(self):
        page = (UI / "pages" / "cams" / "CamPage.tsx").read_text()
        doc = page[page.index('className="cam-doc"'):page.index('className="cam-assistant"')]
        # Matched as a WHOLE tag name: `<RevisionReview` is a prefix of
        # `<RevisionReviewX`, so a substring check passes on a renamed component
        # that no longer exists — which is how a mount point silently vanishes.
        assert re.search(r"<RevisionReview\b", doc), \
            "the review is not mounted in the document column"
        # ...and the chat is handed the opener rather than rendering it itself
        assistant = page[page.index('className="cam-assistant"'):]
        assert "onReview={openReview}" in assistant
        assert "RevisionReview" not in assistant

    def test_the_conversation_carries_a_referral_and_not_a_diff(self):
        """A rail whose every turn is 400px of monospace is no longer a
        conversation."""
        panel = (UI / "pages" / "cams" / "ChatPanel.tsx").read_text()
        assert "ReviewReferral" in panel
        assert "DiffView" not in panel and "SuggestionCard" not in panel

    def test_the_orphaned_card_is_gone(self):
        """Dead UI that still compiles is how a stale surface comes back."""
        assert not (UI / "pages" / "cams" / "SuggestionCard.tsx").exists()

    def test_the_review_follows_the_section_the_proposal_revises(self):
        """Leaving the outline pointing elsewhere would put a reviewer in one
        section reading a revision of another — and would render the wrong
        section's text under the Current flip."""
        page = (UI / "pages" / "cams" / "CamPage.tsx").read_text()
        opener = page[page.index("const openReview"):]
        assert "setSelectedId(s.section_id)" in opener[:400]
        # the reviewed section is looked up by the PROPOSAL's id, not `selected`
        assert "sections.find((x) => x.id === reviewing.section_id)" in page

    def test_accept_lives_only_where_the_change_is_visible(self):
        """Rejecting needs no review — the analyst has decided against it — but
        accepting changes the memo, so it is offered only from the pane that
        shows what would change."""
        panel = (UI / "pages" / "cams" / "ChatPanel.tsx").read_text()
        assert "/accept" not in panel
        assert "/reject" in panel
        page = (UI / "pages" / "cams" / "CamPage.tsx").read_text()
        assert "/accept" in page


class TestThePanelWarnsBeforeTheClickRatherThanAfter:
    """The server refuses a stale or arithmetically-contradicted accept. A refusal
    on click teaches nothing and the analyst has already decided by then, so the
    review marks it and the accept button is disabled rather than merely failing.

    Pinned as TWO links, because the review composes them: `blocked` must include
    staleness and arithmetic, and the accept button's `disabled` must include
    `blocked`. Either link breaking puts a refused revision behind a live button.
    """

    def _review(self) -> str:
        return (UI / "pages" / "cams" / "RevisionReview.tsx").read_text()

    def test_staleness_is_derived_from_the_two_version_numbers(self):
        source = self._review()
        assert "suggestion.base_version_no !== section.current_version_no" in source
        # ...and it says WHICH two, because "stale" alone is not actionable
        assert "v{suggestion.base_version_no}" in source
        assert "v{section.current_version_no}" in source

    def test_both_refusals_feed_the_blocked_flag(self):
        source = self._review()
        blocked = re.search(r"blocked:\s*([^}]*)\}", source)
        assert blocked, "no `blocked` is computed"
        assert "arithmetic" in blocked.group(1), blocked.group(1)
        assert "stale" in blocked.group(1), blocked.group(1)

    def test_the_blocked_flag_disables_accept(self):
        source = self._review()
        head = source[:source.index("Accept\n")]
        disabled = re.findall(r"disabled=\{([^}]*)\}", head)
        assert disabled, "the accept button has no disabled expression"
        assert "f.blocked" in disabled[-1], disabled[-1]

    def test_reject_stays_available(self):
        """Or a refused proposal blocks finalisation forever."""
        source = self._review()
        reject = source[source.index("btn btn-sm btn-danger"):]
        assert "onReject(suggestion)" in reject[:500]
        assert "f.blocked" not in reject[:300]

    def test_asking_again_is_offered_as_the_way_out(self):
        """Without it the only exits from a refused proposal are reject and
        retype, and the instruction was fine — the arithmetic was not."""
        source = self._review()
        assert "onAskAgain(suggestion)" in source
        page = (UI / "pages" / "cams" / "CamPage.tsx").read_text()
        assert "setAskAgainSeed" in page
        panel = (UI / "pages" / "cams" / "ChatPanel.tsx").read_text()
        # It lands back in the composer rather than being sent again: the same
        # instruction would produce the same refused revision, and the point is
        # to change it. Asserted on the effect that seeds the box — it must set
        # the input and must NOT call send.
        seed = panel[panel.index("if (!askAgain) return;"):]
        seed = seed[:seed.index("}, [askAgain")]
        assert "setInput(askAgain.text)" in seed
        assert "setScope('section')" in seed, "the box is not scoped to the section"
        assert "send()" not in seed, seed


class TestADeletionIsVisible:
    def test_a_removed_block_is_rendered_in_place(self):
        """The whole case for one pane over two. A rendering of the proposed text
        alone cannot mark content that is not there."""
        source = (UI / "pages" / "cams" / "RevisionReview.tsx").read_text()
        assert "review-${block.status}" in source
        css = (UI / "styles.css").read_text()
        removed = css[css.index(".review-removed {"):]
        assert "line-through" in removed[:600], "a removed block is not struck through"

    def test_the_changed_cells_are_outlined(self):
        source = (UI / "pages" / "cams" / "RevisionReview.tsx").read_text()
        assert "cell-changed" in source
        css = (UI / "styles.css").read_text()
        assert ".review-table .cell-changed" in css

    def test_the_actions_do_not_move_with_the_findings(self):
        """Today's button sat below up to five warning paragraphs, so where it
        was depended on how much the checks had found."""
        css = (UI / "styles.css").read_text()
        actions = css[css.index(".review-actions {"):]
        assert "border-top" in actions[:300]
        source = (UI / "pages" / "cams" / "RevisionReview.tsx").read_text()
        # The class is matched WHOLE: "review-body" is a prefix of
        # "review-bodyX", so a substring check survives a renamed element that
        # picks up none of the scrolling — and then the actions scroll away.
        body = re.search(r'className="(review-body)(?:[ "])', source)
        assert body, "the scrolling review body is not there to pin the actions against"
        assert source.index(body.group(0)) < source.index('className="review-actions"')
        assert "overflow-y: auto" in css[css.index(".review-body {"):][:300]
