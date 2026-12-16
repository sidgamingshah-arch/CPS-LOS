# ADR-0009 — Figure-level citations, computed figures included

**Status:** accepted · **Date:** 2026-08-23

## Context
The extraction agent already recorded, for every fact, the source document and the
verbatim sentence it came from. That evidence reached the summarisation agent as
its primary grounding and was then dropped: `SectionJob.facts` was stored and
never exposed, `CamSection` carried only `content`, and the workspace rendered
that content as plain markdown. A reviewer reading "EBITDA margin was 18.2%" had
the doctype-level list of documents that fed the section, a passage list if RAG
happened to be enabled, and a flag if the figure was untraceable — but no way to
reach the sentence the platform had already extracted and stored.

Most figures in a credit memo make this harder, not easier: leverage, cover,
margin and days are COMPUTED, so they appear in no source and cannot be quoted at
all. A citation scheme that only matched figures to text would be silent on
exactly the numbers a credit committee argues about.

## Decision
**Every figure in a drafted section is traced deterministically, and a computed
figure cites the statements it is computed FROM.**

- **Deterministic, not model-emitted.** Numbered inline markers the model writes
  itself (`[3]` against a facts list) would cover qualitative claims as well as
  figures, but they would be as fallible as the draft they annotate. Matching
  values and arithmetic is a statement about the numbers, not a second opinion:
  it can be checked, and it cannot hallucinate a source.

- **Three outcomes, kept distinct.** `quoted` (in an extracted fact), `derived`
  (reproduced by arithmetic over facts), `unattributed` (nothing supports it).
  The third is not folded into "derived, probably" — an unsupported figure in a
  credit memo is the finding.

- **The tolerance is the figure's own printed precision.** "2.43x" claims three
  significant figures, so a candidate matches when it rounds to 2.43 at two
  decimals: 705/290 = 2.43103… matches, 2.44 does not. No epsilon to tune and no
  false match from a figure that merely happens to be close. Read from the token
  AS WRITTEN — taking it from the normalised key would compare a figure printed to
  one decimal at whole-number precision, loosening the tolerance rather than
  tightening it.

- **Searched within one document first.** A genuine ratio's inputs come off one
  statement, so the per-document operand pool is a fraction of the section's and
  searching it first cuts coincidental matches by an order of magnitude. Searching
  everything at once and merely RANKING the results left a 40-fact section
  reporting nine combinations per figure: truthful, and useless. Pairs before the
  one three-operand form `(a − b) / c`, which is net leverage — the most common
  computed figure in a credit memo and the one a pairs-only search cannot reach.
  Nothing wider is attempted: a search large enough to explain any figure explains
  nothing.

- **Coherence rules, learned from the first live run.** It reported
  "2024 = 2025 − 1.25", pairing a covenant test date with a covenant strike. The
  arithmetic was true, the claim was meaningless, and one citation like that costs
  a reviewer's trust in every other one on the page. So: a difference or a sum is
  only offered between operands in the same unit, a bare four-digit year never
  enters the arithmetic (years stay citable by quote), and two facts carrying the
  same value are one derivation rather than two.

- **"Consistent with", never "computed from".** With enough numbers on a page some
  combination reproduces some figure by coincidence. The arithmetic is the only
  claim that is certainly true, and `ambiguous` marks a figure that more than one
  distinct arithmetic reproduces so a reviewer looks rather than trusts.

- **Keyed by the figure, not by position.** A character offset would point into
  the middle of a word after the analyst's first insertion. The index survives
  editing, and a figure typed by hand simply has no entry — which is the truth
  about it.

- **Served per section.** The run view polls every 1.5 seconds while a run is live
  and a section's fact set runs to kilobytes, so the run carries counts and
  `GET /api/runs/{id}/sections/{code}/evidence` carries the evidence. A per-entity
  section returns one block per party.

## The offline provider had to learn arithmetic
A real model drafting a Financial Analysis section COMPUTES: leverage, cover and
margin appear in no source, which is the whole reason this feature exists. The
offline provider stitches source sentences together, so it computed nothing, and
the first version of this shipped with a demo that exercised the quoted path only
and was silent on the derived one — unfaithful in exactly the dimension the
feature was built for.

`MockProvider` now computes the ratios a draft computes, from recognised line
items, and three things had to be true for that to work at all:

- **An already-computed metric is not an operand.** "Gross Leverage (Debt/EBITDA)
  3.05x" matches both the debt and the EBITDA keyword, and taking it had the mock
  report leverage of 1.00x.
- **A line item's value is the FIRST figure in reading order.** The extractor took
  the lexicographically smallest, so "Sales Revenue 1,240.0 (FY2023: 1,105.0)"
  had a value of 1,105 — the prior year.
- **Role patterns must match how THIS bank writes.** The cash pattern list held
  "cash and marketable"; the bank's own statements say "Ending Cash + Marketable
  Securities", so the cash line was invisible and net leverage — the one figure
  the three-operand search exists for — never appeared.

Sample documents matter as much as code here. Rendered as one flowing paragraph, a
statement wrapped at the page width and text extraction returned
"(External) 1,150.0." with "Total Debts" stranded on the line above: the label no
longer identified the figure, and no leverage ratio could form. Statements are laid
out one line item per line, as they are in reality.

## Consequences
- Measured on the bank's format with the offline provider: 314 figures, 289 traced
  to the source sentence behind them, 25 computed figures traced to the statements
  they are computed from — every one with a single candidate, none unattributed.
- All four arithmetic forms are exercised end to end through a real PDF in the
  acceptance run, with the arithmetic re-checked against the cited operands there
  rather than trusted.
- On real extracted facts, genuine ratios resolved to the correct operands with one
  candidate each; every ratio built from a year or a calendar day was refused.
- Digits inside an identifier or a period label are not figures at all
  (`cam.common.numbers.is_standalone`): the grounding line's filenames
  (`..._Jun2025.txt`) and a spread's `FY2023` comparatives. Unit suffixes are the
  opposite case and survive — `2.99x`, `512.0mn`, `74bps`.

  This rule first shipped in the SPA only, which marks the prose, and not in the
  tokeniser, which counts. The live memo therefore reported seven unattributed
  figures where it had none: every one a year inside a filename, offered as an
  unsupported number a reviewer must chase and simultaneously unclickable. A
  reviewer cannot audit a count the interface will not let them open, so the rule
  belongs to the definition of a figure rather than to its presentation.

  Deliberately no trailing-unit exemption. Measured over the 448 KB demonstrator
  corpus, the character-before test accounts for all 1,039 rejections, so a rule
  that also dropped `512.0mn` would buy nothing and would exempt a real figure from
  the no-fabrication backstop in order to suppress a citation nobody wanted.
- What counts as a figure now lives in `cam/common/numbers.py`, shared with the
  no-fabrication backstop so the two cannot disagree. Widening it to count a
  decimal or percent as a measurement also closed a hole in that backstop: a
  fabricated "9.0x DSCR" was previously exempt from it as a single digit.
- NOT covered: qualitative claims. A citation scheme built on values says nothing
  about "management has a track record of delivery". That needs model-emitted
  markers, with the fallibility that implies.
- The exports (DOCX/PDF) are unchanged. Whether a committee pack should carry an
  evidence appendix is a format decision for the bank, not a default to assume.
