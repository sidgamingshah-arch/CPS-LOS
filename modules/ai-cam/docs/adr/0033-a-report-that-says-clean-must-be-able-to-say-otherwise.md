# ADR-0033 — A report that says `clean` must be able to say otherwise

**Status:** accepted · **Date:** 2026-09-24
**Amends:** ADR-0019 (removes the positional column default; makes row placement
order-preserving)

## Context

A functional review walked twelve journeys through the product. The worst thing
it found was not a missing feature. It was this line, in `house.py`:

```python
c = col_of.get(key, j if j < len(table.rows[r].cells) else None)
```

The default for an unmatched column header was the memo's own column index.
`cells_unmatched` — the entry that fails `clean` — was appended only when `c is
None`, which happens when the bank's template has FEWER columns than the memo.
The dangerous direction is the other one: same or more columns, different
wording. That wrote positionally and reported nothing.

Reproduced against the mandated eight-column Group Credit Appetite table: the
existing-limit figure was written by label into column 2, then overwritten by
the exposure figure through the positional default; `cells_unmatched` was empty;
the report came back `{'tables_populated_by_label': 1, 'clean': True}`.

The trigger is mundane and it ships: `seed/house-style.md` mandates UK English
("Utilisation") and `docs/formats/credit-application-full-review.md` transcribes
"Utilization".

This contradicted the module's own contract, in its own words —

> *"Keyed on row label x column header, NOT position: a bank that reorders its
> own rows, or adds a column, must not silently get the wrong figures in the
> right cells — which is the single worst thing a formatter of a credit memo can
> do."*

— and ADR-0019, also in its own words: **"Position is a reported fallback, not a
silent one."** Both were right. The code was not.

The same path serves `GET /house-template/check`, which the memo workspace
labels as the thing to run before the pack goes out. So the check a credit
officer is told to trust returned `clean: true` over a misplaced mandated figure.

## Decision

**1. There is no positional default for a column.** `Columns.column_for`
resolves a header by exact key, then by the same key with en-GB/en-US spelling
folded together (`_spelling_key`), and returns `None` otherwise. Position is
used only where the template's header cell is genuinely blank — the one case
where there is no label to key on, and `Columns.labelled` is what says so.

**2. A header the template words differently fails `clean`.** New on the report:
`columns_unmatched`, naming the memo's header and every header in the template's
table. The figure is NOT written. A mandated number in the wrong column is
worse than a gap, because the gap is visible to whoever reads the report and the
wrong number is visible only to the committee.

**3. Spelling is not a column.** The fold is deliberately narrow — `-ise`/`-ize`
and their inflections — because the shipped configuration is exactly that
disagreement. It rescues the real case and leaves a genuinely different header
("Current Outstanding" where the memo says "Utilization") to be reported.

**4. A row the template does not draw goes where the memo puts it.** It was
appended after the last row, so a mandated `Grand Total` printed below the
`Sub-Total` it totals — in a format whose prompt master says "Add no rows,
remove no rows, reorder nothing". `_clone_row(table, before=...)` inserts at the
memo's own position, and the anchors still to be used are re-based as it goes.
`rows_added` therefore stays out of `clean`: the row now keeps both its content
AND its order, which is the whole reason that entry was ever benign.

> **Corrected after review.** The first version of this shifted `row_of` and
> `lead_of` after each insert — two dicts the matching pass has finished with by
> then and nothing reads again. The anchors that DO go stale are the ones held
> in `pending`, which every later insert reads. So the fix worked for the first
> added row in a table and no others: a second row anchored to a pre-insert
> index, and two rows sharing one neighbour both resolved to the same position
> and came out REVERSED — reinstating the exact defect, with `clean: true`, for
> any table the memo adds more than one row to. `_fill_table` now re-bases
> `pending`'s own anchors and remembers where the last row for each anchor went.
> Pinned by `test_two_rows_the_template_lacks_go_in_the_memo_s_order_not_reversed`
> and `test_a_second_insert_lower_down_is_not_thrown_off_by_the_first`; both
> existing row-order tests added exactly one row, which is why it survived.

## Consequences

- The `HouseReport` wire shape gained a field, which the SPA's contract test
  caught within a minute of the change. The template-check modal explains the
  new finding in the terms an admin can act on: reword the template's header, or
  the format master's, so the two agree.
- A bank whose template genuinely uses different wording now gets a refused
  `clean` instead of a wrong number. That is the trade, and it is the right way
  round: the report exists to be believed.
- Row insertion makes `_fill_table` responsible for re-basing every index it
  still intends to use as rows move beneath it. That bookkeeping is the cost of
  placing a row rather than appending it. It is local to one function, but it is
  the part of this change that was got wrong once already, so a test that adds
  TWO rows to one table is the one worth keeping.

## What this does not do

- It does not fuzzy-match beyond spelling. A synonym ("Outstanding" for
  "Utilisation") is a mapping decision, and this platform has a place for
  mapping decisions under maker-checker — not a heuristic in a formatter.
- It does not touch the whole-table positional fallback, which still fires when
  NO row label lines up, and is still counted separately and loudly.
