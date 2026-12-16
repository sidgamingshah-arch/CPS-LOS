"""What a proposed revision changed, block by block, so it can be READ.

A revision used to reach the analyst as a unified diff — `+`/`-` lines of raw
markdown, rendered in the assistant's 372px rail. Two things were wrong with
that, and only the second is about width.

The first is representation. A CAM section is prose and mandated tables, and the
memo renders as markdown everywhere else in the product. A unified diff of a
seven-column AED'M table is not the table; it is the table's source, wrapped.
Deciding whether a revision is right meant reading diff syntax in one column and
comparing it, from memory, against the rendered section in another.

The second is that the diff cannot be given room. Splitting the reading area to
show before and after side by side halves it again, and the format's own Group
Credit Appetite block is eight rows by seven columns — it does not fit in half a
column, so both halves scroll sideways independently and nothing is gained.

So this module answers a different question: *given the section as it stands and
the section as proposed, which BLOCKS of the memo would change, and what changed
inside them.* The caller renders the proposed section at full width, marks those
blocks, and offers a flip to the current text for the cases where a reader wants
the exact before.

  same     the block is identical — rendered plainly, out of the way
  changed  the block exists in both and differs. For a table, the exact CELLS
           that differ; for prose, the word runs that were inserted and removed
  added    the revision introduces this block
  removed  the CURRENT section has this block and the proposal drops it

`removed` is the one that earns its keep. A rendering of the proposed text alone
cannot show a deletion — the content is not there to mark — so a reviewer would
have no way to see that a paragraph disappeared, which is the change most likely
to matter and least likely to be noticed. Keeping removed blocks in the sequence,
in position, is what makes a single-pane review honest.

Deterministic throughout: no model is consulted, so what this reports is a fact
about the two texts rather than a second opinion that can itself be wrong. Same
reasoning as `citations.py` and `structure.py`, and the same consequence — it can
be tested exactly.
"""
from __future__ import annotations

import difflib
import re

from .structure import is_separator

# A block whose rendered form we would not mark word-by-word: a table is marked
# per CELL, a heading is short enough that "changed" is the whole story.
KIND_PROSE = "prose"
KIND_TABLE = "table"
KIND_HEADING = "heading"

SAME = "same"
CHANGED = "changed"
ADDED = "added"
REMOVED = "removed"

# Runs reported inside one changed prose block. A paragraph rewritten wholesale
# produces one insert and one delete; a paragraph with fifty scattered edits is
# not a paragraph a reviewer reads run by run, so the tail is summarised rather
# than printed. Kept generous: the cap is a guard against noise, not a budget.
MAX_RUNS = 24

# Cells reported for one changed table. Beyond this the honest report is "this
# table was rewritten", and a hundred outlined cells is not a marking, it is a
# second table.
MAX_CELLS = 60

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
_WORD = re.compile(r"\S+\s*")


# ------------------------------------------------------------------- blocks

def _kind(text: str) -> str:
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if lines and all(ln.strip().startswith("|") for ln in lines):
        return KIND_TABLE
    if len(lines) == 1 and _HEADING.match(lines[0]):
        return KIND_HEADING
    return KIND_PROSE


def split_blocks(text: str) -> list[str]:
    """The section as the reader sees it: one entry per rendered block.

    Blank lines separate blocks, EXCEPT that a run of pipe-led lines stays whole.
    A markdown table is one object on the page — its header, its rule and its
    rows render as a single grid — so splitting it per line would report "six
    blocks changed" for one edited figure and mark the rows around it as
    untouched neighbours of themselves.
    """
    blocks: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        while buffer and not buffer[-1].strip():
            buffer.pop()
        if buffer:
            blocks.append("\n".join(buffer))
        buffer.clear()

    in_table = False
    for line in (text or "").split("\n"):
        piped = line.strip().startswith("|")
        if piped and not in_table:
            flush()          # a table starts its own block
            in_table = True
        elif in_table and not piped:
            flush()          # ...and ends where the pipes do
            in_table = False
        if not line.strip() and not in_table:
            flush()
            continue
        buffer.append(line)
    flush()
    return blocks


def _signature(block: str) -> str:
    """The form two blocks are ALIGNED on.

    Whitespace and emphasis markers are presentation — the same normalisation
    `structure.py` applies to a table cell, for the same reason: a drafter who
    re-wrapped a paragraph or bolded a row label has not changed the memo, and
    reporting it as a change trains a reviewer to stop reading the marks.
    """
    return re.sub(r"\s+", " ", block.replace("*", "").replace("`", "")).strip().lower()


# ------------------------------------------------------------------ prose

def _runs(before: str, after: str) -> list[dict]:
    """Word runs that were kept, inserted and removed, in reading order.

    Word-level rather than character-level: "2.43x" changing to "2.96x" is one
    figure replaced, and a character diff reports it as `2.` kept, `4`/`9`
    swapped, `3`/`6` swapped — true, and useless to somebody deciding whether the
    new number is right.
    """
    a = _WORD.findall(before)
    b = _WORD.findall(after)
    out: list[dict] = []

    def push(op: str, text: str) -> None:
        # No same-op merge here, and deliberately not: `get_opcodes` never emits
        # two adjacent non-`equal` opcodes — a delete beside an insert is one
        # `replace` — and the `equal` between two gaps is never whitespace-only,
        # because the tokens are non-empty by construction. So a merge branch
        # could not fire, and one written "just in case" is dead code whose
        # comment claims a guarantee it does not provide.
        if not text.strip():
            return
        out.append({"op": op, "text": text.strip()})

    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, [w.strip() for w in a], [w.strip() for w in b],
            autojunk=False).get_opcodes():
        if op == "equal":
            push("keep", "".join(a[i1:i2]))
        else:
            if i1 != i2:
                push("del", "".join(a[i1:i2]))
            if j1 != j2:
                push("ins", "".join(b[j1:j2]))
    return out


def _trim_runs(runs: list[dict]) -> tuple[list[dict], bool]:
    """The runs worth printing, and whether any were dropped.

    Only the CHANGED runs are printed — a reviewer reading "what moved in this
    paragraph" does not need the words that stayed, and the block itself is
    rendered in full directly above. `truncated` is reported rather than hidden:
    a strip that silently stops is worse than one that says it stopped.
    """
    changed = [r for r in runs if r["op"] != "keep"]
    return changed[:MAX_RUNS], len(changed) > MAX_RUNS


# ------------------------------------------------------------------ tables

def _grid(block: str) -> list[list[str]]:
    """A pipe table as a grid, header first, the separator rule dropped.

    Row 0 is the header, so a reported cell coordinate reads the way a person
    counts: `[0, 3]` is the fourth column's heading, `[1, 3]` the first data row
    under it.
    """
    rows: list[list[str]] = []
    for line in block.split("\n"):
        if not line.strip().startswith("|") or is_separator(line):
            continue
        rows.append([c.strip() for c in line.strip().strip("|").split("|")])
    return rows


def _cells_differing(before: str, after: str) -> tuple[list[list[int]], bool]:
    """`[row, column]` for every cell whose content differs.

    Compared by POSITION rather than by matching row labels. A mandated table has
    a fixed row order that its structural contract already enforces (ADR-0018),
    so position is the meaning; and where the revision has moved rows, marking
    every cell in the moved rows is the truthful report rather than a clever
    realignment that hides a reordering the contract forbids.

    A grid that gained or lost rows or columns marks the surplus as changed: a
    cell that exists on one side only has changed from nothing, or to nothing.
    """
    a, b = _grid(before), _grid(after)
    out: list[list[int]] = []
    for r in range(max(len(a), len(b))):
        row_a = a[r] if r < len(a) else []
        row_b = b[r] if r < len(b) else []
        for c in range(max(len(row_a), len(row_b))):
            cell_a = row_a[c] if c < len(row_a) else None
            cell_b = row_b[c] if c < len(row_b) else None
            if _norm_cell(cell_a) != _norm_cell(cell_b):
                out.append([r, c])
    return out[:MAX_CELLS], len(out) > MAX_CELLS


def _norm_cell(cell: str | None) -> str | None:
    if cell is None:
        return None
    return re.sub(r"\s+", " ", cell.replace("*", "")).strip()


# ------------------------------------------------------------------- review

def _block(text: str, status: str, **extra) -> dict:
    return {"kind": _kind(text), "status": status, "text": text, **extra}


def _changed(before: str, after: str) -> dict:
    """One block present in both texts and differing.

    Reported against the PROPOSED text, because that is what the caller renders:
    `text` is the proposal, and `was` carries the current form so a reader can be
    shown the exact before without a second fetch.
    """
    kind = _kind(after)
    if kind == KIND_TABLE and _kind(before) == KIND_TABLE:
        cells, truncated = _cells_differing(before, after)
        return _block(after, CHANGED, was=before, cells=cells,
                      **({"truncated": True} if truncated else {}))
    runs, truncated = _trim_runs(_runs(before, after))
    return _block(after, CHANGED, was=before, runs=runs,
                  **({"truncated": True} if truncated else {}))


def block_review(current: str, proposed: str) -> list[dict]:
    """The proposed section as a sequence of blocks, each saying what happened.

    Order is the PROPOSED document's order, with removed blocks held in the
    position they occupied — so the sequence renders top to bottom as the memo
    would read, with the deletions still visible in it.

    Aligned on normalised block text rather than on position: a revision that
    inserts a paragraph must not report every block after it as changed, which
    is the failure mode of comparing index by index.
    """
    a, b = split_blocks(current), split_blocks(proposed)
    sa, sb = [_signature(x) for x in a], [_signature(x) for x in b]
    out: list[dict] = []

    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, sa, sb, autojunk=False).get_opcodes():
        if op == "equal":
            out += [_block(x, SAME) for x in b[j1:j2]]
        elif op == "insert":
            out += [_block(x, ADDED) for x in b[j1:j2]]
        elif op == "delete":
            out += [_block(x, REMOVED) for x in a[i1:i2]]
        else:  # replace — pair them up, then report the surplus on either side
            pairs = min(i2 - i1, j2 - j1)
            for k in range(pairs):
                out.append(_changed(a[i1 + k], b[j1 + k]))
            out += [_block(x, ADDED) for x in b[j1 + pairs:j2]]
            out += [_block(x, REMOVED) for x in a[i1 + pairs:i2]]
    return out


def review_summary(blocks: list[dict]) -> dict:
    """Counts for the header line: how much of the section this revision moves.

    A reviewer's first question is scale — one figure or a rewrite — and it
    governs how they read the rest. Answered before they scroll.
    """
    statuses = [b.get("status") for b in blocks or []]
    return {"blocks": len(statuses),
            "changed": statuses.count(CHANGED),
            "added": statuses.count(ADDED),
            "removed": statuses.count(REMOVED),
            "unchanged": statuses.count(SAME)}
