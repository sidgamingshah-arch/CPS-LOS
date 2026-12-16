# ADR-0019 — The bank's template is populated by a formatter, never by an agent

**Status:** accepted · **Date:** 2026-08-26

## Context

`render_docx` built the exported memo from scratch: python-docx defaults, no cover
page, no house font, no logo, a generic table style. The content was the bank's;
the document was ours. A bank has its own CAM template — headings in its own
numbering, tables already drawn with its borders, banding and column widths, a
letterhead and a cover page that a credit committee recognises. The request was to
put the generated memo into that template.

The obvious framing, given the rest of this platform, was another agent: a
"formatter agent" that reads the template and lays the memo out inside it. Every
other stage of generation is an agent, so a fourteenth one is the path of least
surprise.

It is the wrong shape, and the reason is governance rather than cost.

## Decision

**Export is a pure function of stored content plus the template.** Every block that
comes out of `house.fill` came out of a `SectionVersion`, byte for byte. No model
is invoked at export time, so nothing can be re-flowed, re-worded, merged, split or
summarised on the way into the bank's paper.

### Why a model must not touch it

The exported document has to be *the same artefact that was reviewed, finalised and
audited*. Section versions are stored and versioned; edits are optimistically
locked; finalisation is an audited event; the hash chain records it. A model that
rewrote content at export time would hand the credit committee a document that
differs from the one that was approved, with **nothing in the trail saying so** —
the memo would be signed against text no one had read. That is not a quality risk
to be managed with a better prompt; it is a break in the chain that the whole
review workflow exists to maintain.

The second reason is that there is nothing to decide. Sections already carry
`section_code` and `name`; content is already written and already structurally
verified against its per-section contract (ADR-0018). Placement is a lookup —
heading text, normalised, with the template's own numbering stripped. A model
asked to perform a lookup will perform it correctly almost always, and the
almost is the problem: a silent mis-placement puts the risk-rating table under
security cover.

### How a template is read

Headings, with pre-drawn tables:

- **Headings are the anchors.** Matching normalises case, whitespace and
  punctuation, and strips the template's own numbering — `3.2 Working Capital`,
  `PART II: Working capital` and `Working Capital` are the same anchor. The
  template numbers its own headings, so the memo's content must not fight it.
- **A pre-drawn table is populated in place, keyed on its labels.** Row label and
  column header, not row index and column index, so the bank's borders, banding,
  widths and fonts survive exactly. Writing into a cell reuses its existing
  paragraph and run rather than replacing them, which is what keeps the cell's
  formatting.
- **Position is a reported fallback, not a silent one.** Where labels do not line
  up at all, cells are filled by position and the report counts it as
  `tables_populated_by_position`, because the bank drew that table for a reason
  and a positional fill may have honoured its shape while ignoring its meaning.
- **Extra tables are appended in the template's own table style.** A memo can
  legitimately produce more tables than the template drew — `p2_financial_analysis`
  is per-entity, so a three-borrower group yields three. Appending them in the
  template's style is right; refusing to would lose content, and drawing them in
  our own style would make the addition obvious for the wrong reason.
- **An extra ROW is appended by cloning, not dropped.** Same argument one level
  down, and this one was a real defect on the way here: the first version dropped a
  memo row whose label the template's pre-drawn table lacked, and named it in the
  report. That is data loss into a credit committee pack — the report is read by
  whoever exported, the missing line is read by the committee. The row is now
  appended as a *clone* of the table's last row, so it carries that row's own cell
  borders, shading and widths rather than looking like a python-docx default.
- **An extra COLUMN cannot be appended, and is reported as dropped.** Adding a
  column redistributes every width in the bank's table. This is the one case where
  content is genuinely lost, so it is the case that fails `clean`.
- **A SECTION the template does not anchor is appended at the end**, under a
  heading of its own in the template's heading style. This was the design's worst
  mistake before a live run caught it: the platform generates two sections that no
  bank's CAM format declares — the data-gap disclosures (`_gaps`) and the policy &
  RAC deviations (`_deviations`) — so no uploaded template has a heading for
  either, and both were being dropped. They are precisely what a credit committee
  must see. A section absent from a pack is the only gap nobody reading the pack
  can detect, so an imperfectly-placed section beats a missing one, always.
  `sections_appended` records what landed there.
- **`**emphasis**` becomes bold runs**, as it does in `render_docx`. Writing the
  stored text raw put literal asterisks on bank letterhead; a formatter that leaves
  markup visible has not formatted anything.

### Nothing is silent, and `clean` means "nothing needs a human's eye"

Every gap is counted and named in a `Report`. `clean` is false when a *numbered*
section had no heading to go under, a pre-drawn table was left empty, a table had
to be matched by position, or a cell was dropped for want of a column — the four
outcomes where either content is missing or a figure may be sitting in the wrong
cell. Note the asymmetry that follows from appending: nothing is lost in any of
these cases any more, so `clean` no longer means "nothing was dropped" — it means
**nothing needs a human's eye before this pack goes out**.

It is deliberately **not** false for `rows_added` (content was kept, in the bank's
own row formatting), for `sections_appended` (the two platform trailers land there
on every export onto every template), or for `headings_unclaimed` (a template
heading no section claimed is usually the bank's own — approvals, signatures, cover
page). Any of those three would make `clean` false always, and mean nothing.

`GET /api/cams/{id}/house-template/check` runs the whole formatter as a **dry run**
against a real memo and returns only the report, so "would exporting this be clean?"
is answerable before it is exported.

A formatter that quietly drops a mandated table is worse than one that fails,
because the gap arrives in a credit committee pack instead of in a log.

### The draft marking is stamped on the template too

FR-E08 requires an "AI-ASSISTED DRAFT — not for credit decision" marking on a draft
export, in the page header and as a banner. `render_docx` applies it; the house
path does not run `render_docx`, so it applies it itself — a header paragraph of its
own, so the template's letterhead is untouched, and the banner above the template's
own cover page. Losing the marking here would be the most dangerous place to lose
it: the document looks issued. It drops on finalisation, as it always did.

### Configuration is a different power from reading

Uploading, downloading and retiring the template are gated on `masters:settings` —
the capability that governs the platform's other configuration — and reading its
metadata on `masters:read`. Deliberately not `cam:download`: reading one memo and
deciding what every memo looks like are different powers, and the second is
bank-wide.

Validation happens at upload rather than at export: an empty file, a non-`.docx`
name, over 10 MB, an unreadable zip, or a document with no headings at all is each
refused with the reason. A template that cannot anchor anything must be rejected
by the administrator uploading it, not discovered by an analyst exporting onto it.

### Replacement is by supersession

A new upload deactivates the previous row; it never overwrites it, and there is no
delete. The export event records the template's sha256, and an auditor asking
"which template produced the memo I am reading" must be able to be told. The bytes
live in the row, next to the hash, so the hash and the content are provably the
same object — reasoning that applies to one rarely-changed file of a few hundred
kilobytes and explicitly does **not** extend to a transaction's documents, which are
many, large, and already have a blob store.

## Consequences

- The bank's own document, with the memo in it, and byte-identical content to what
  was approved. `?house=false` still forces the generic render, for comparing them.
- The formatter is a pure function, so it is testable without a stack, a model or a
  network: 25 tests drive it directly on a synthesised bank template that carries a
  house font, a cover page, numbered headings and per-cell shading and widths. The
  other 18 exercise the service around it, including two guards over the front-end
  — that every `house-template` path the SPA calls resolves to a declared route,
  and that every field of the report has the type the SPA declares. Both were
  written after the corresponding bug: a shadowed route answering "cam not found",
  and `sections_placed` typed as an array when the wire carries a count, so the UI
  called `.length` on a number and rendered a silent blank.
- Presentation is now the bank's problem and the bank's lever. Renumbering a
  heading, restyling a table or adding a cover page is a re-upload, not a change to
  our renderer — and `?house=false` plus the dry run make the effect visible before
  a pack goes out.
- What the formatter cannot do is invent an anchor in the right place. A section
  whose heading the template lacks goes to the end of the document rather than
  where the bank would have put it; the fix is to add the heading to the template,
  and the dry run says which one.
- Every export event now carries `detail.house_template` — `null` when none was
  used, including for PDF, which has no house path. A key that appears only
  sometimes reads as missing data.
