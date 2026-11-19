# ADR-0038 — A memo names what each section was drafted from, and no locator claims precision the evidence lacks

**Status:** accepted · **Date:** 2026-10-21
**Amends:** ADR-0009 (the evidence appendix it left to the bank is now decided)

## Context

ADR-0009 traced every figure in a drafted section to the fact it was quoted from
or the statements it was computed from, and closed by leaving the exports alone:

> The exports (DOCX/PDF) are unchanged. Whether a committee pack should carry an
> evidence appendix is a format decision for the bank, not a default to assume.

**The bank has now made that decision, and asked for it in these words:**

> "I want to just cite which pages and which document are we using to generate
> the output, anyways the sentences could be very different and analytical
> thoughts." … "it could be a chunk as well — if there is a RAG or it could be a
> page number"

So this reverses that last paragraph of ADR-0009 deliberately and on the record.
It also settles, in the bank's favour, the gap ADR-0009 named as not covered:
**qualitative claims**. The answer is not sentence-level support. The prose is
analytical — a paragraph about concentration risk is a reading of a receivables
ageing, not a restatement of it — so markers against sentences would be either
wrong or vacuous, and the request is for the documents and the place in them,
which is a claim the platform can make deterministically.

What was actually missing is narrower than "citations". A reviewer could open a
figure and reach the sentence behind it. A section with no figures at all —
Borrower Profile, Industry & Market, Management Assessment — had nothing: the run
carried `SectionJob.input_docs` and the retrieval record reached the agent trace,
and the memo itself carried neither. A credit committee pack named no source for
any of its prose, and the committee is the audience that never opens the app.

`input_docs` is not that answer. It is what was **mapped** to the section, which
includes a document whose extract read as an empty string (a scan with no text
layer — ADR-0034) and a connector stand-in for a search that did not run
(ADR-0027). A list of documents the memo demonstrably did not read is worse than
no list: it is a provenance claim that is false in exactly the cases provenance
is asked about.

## Decision

**Per drafted section, the memo names the documents the draft rests on and, for
each one, a locator as precise as that document's own evidence allows — and no
more.**

### 1 — The locator is polymorphic, and that is the decision

Three kinds, in descending order of precision, rendered by
`cam.services.document.locators.describe`:

| kind | when | reads |
|---|---|---|
| `pages` | a page map pins the retrieved passages' offsets to pages, or a workbook's to their sheets | `pp. 4–7, 12` · `sheet Balance Sheet` |
| `chunks` | retrieval narrowed the document, and nothing maps its text to pages | `chunks 3, 7` |
| `whole` | everything else | `whole document` |

**Always citing pages was the obvious shape and it would have been a lie most of
the time.** The drafter is routinely handed a whole document: retrieval is off by
default; it falls back to the full extract for any document with no chunks or an
unembeddable query; `.docx`, `.csv` and `.txt` carry no page concept at all; and
external material is a paragraph a vendor's ranker returned, which pins nothing.
On every one of those paths a page number would have to be inferred from a span
nothing maps — which is precisely the overstated provenance ADR-0009 refuses for
figures ("'consistent with', never 'computed from'") and ADR-0026 refuses for
material from outside the file.

*"Probably page 4"* is the one answer a credit file cannot use. A reviewer who
turns to page 4, finds nothing, and comes back is no longer reading the other
locators on the page — one wrong citation costs the reader's trust in every
other one, which is ADR-0009's finding about coincidental arithmetic arriving at
prose. So **"whole document" is a complete answer, not a missing one**, and it is
said in those words on the workspace panel and in the appendix's own intro line,
rather than left in an ADR nobody in a committee reads.

### 2 — Rendered once, stored as text

`SectionJob.sources[].locator` holds the **rendered string**, beside the
structured `pages` and `chunks` it was rendered from. The export, the workspace
panel and anything else reading the record print it verbatim.

Two surfaces wording the same evidence differently — `pp. 4–7` in the DOCX and
*"pages 4 to 7"* in the SPA — is not a cosmetic difference to a reader comparing
a pack against a screen; it reads as two claims about the same section. Storing
the render is what makes them structurally incapable of disagreeing.

### 3 — Built by the pass that builds the grounding

`_document_source` is called from the two grounding branches of
`_section_payload`, so the record cannot describe a read that did not happen.
Three consequences follow from that placement rather than being decided
separately:

- **A document that read as an empty string is not claimed**, and the test is per
  document, not run-wide: a section with one readable statement and one
  unreadable scan cites the statement. Where *every* mapped document read empty,
  `grounding_empty` already discloses it and the section cites nothing.
- **A stand-in for a search that did not happen is not a source.** It stays in the
  grounding, because the drafter should see the disclosure, and it is excluded
  from the record — the gap trailer reports that screen as outstanding, and
  naming it as a source in the same memo would contradict it.
- **A re-draft re-records.** `_revise_section_for_consistency` re-runs retrieval,
  so a document that fell back to the whole extract on the second pass must not
  keep the first draft's `pp. 3–4` against prose written from the whole of it.

### 4 — External material is a source for prose, named as external

ADR-0026's asymmetry, made visible to the committee rather than only to the
evidence panel: connector documents appear in the record with `external: true`,
`doc_id` empty (they never came through intake) and the locator `whole document`.
`external_queries.is_external` is the one definition, shared with the boundary
that keeps the same material out of the fact extractor.

Nothing about the rule changes. This names what informed the prose; no figure in
a credit memo may rest on it, and the appendix sits beside the Data Gaps trailer
that says so.

### 5 — Generated means uneditable

`_sources` is a third auto-generated section beside `_gaps` and `_deviations`:
rendered, exported, placed in the template's generated-sections part, refused by
every edit path, and excluded from every edit-rate denominator. **A provenance
record an analyst can retype is not a provenance record** — and counting it as
machine-written-and-untouched would flatter the edit rate with a section nobody
could have touched.

## Consequences

**This cites what fed a SECTION, not what a sentence rests on.** It is the
boundary of the claim and the reason the appendix is admissible at all. A reader
must not take a locator as support for the sentence beside it: the drafter was
handed those documents and wrote an analytical reading of them, and which pages
carried which thought is not recorded anywhere, because nothing deterministic
knows it. The intro line on the page says "documents this draft was generated
from", not "sources for the statements below", for that reason.

**Figure-level support is unchanged and remains the stronger claim.** ADR-0009's
chain — figure → extracted fact → verbatim sentence, or figure → operands →
arithmetic — is what a committee arguing about a number uses. The appendix is
what a committee asks when there is no number to argue about.

**A page map is a by-product of extraction, not a second read.** `extract_with_pages`
returns the text and the map together, so the offsets index the extract that was
actually stored, under the cap that was actually applied. The alternative — read
the text in one place and the map in another — pairs a map with text re-extracted
under a different cap and cites the wrong pages, silently.

**A page that yielded no text is omitted from the map, so `n` has gaps and is
always the real page number.** Keeping such pages had every image page of a
mostly-scanned report join the locator: one chunk off page 1 citing `pp. 1–50`,
which is a true statement about the file and a useless instruction to a reader.

**The record is served per section, not on the run.** The run view polls every
1.5 seconds and carries counts; `GET /api/runs/{id}/sections/{code}/evidence`
carries the sources beside the facts. Provenance is read one section at a time,
which is the same reasoning and the same route as ADR-0009's evidence.

**Page maps are read once per section payload, and only when some retrieval hit
carries a real span.** A backend that returns no offsets pins no page, so the
call would buy nothing; and it fails open to no maps, in which case the section
cites the passages instead of the pages behind them — a weaker claim about the
same evidence, never a wrong one.

**Both columns are additive and nullable.** `Document.page_map` and
`SectionJob.sources` are added by the existing `ensure_columns` pattern, so an
installed database gains them without a migration. A document uploaded before
this has no map and cites whole documents; a section drafted before it carries an
empty list, which a caller must not read as "drafted from nothing".

## What this does not do

**It does not say which page backed which claim.** The appendix says this section
was drafted from pages 4–7 and 12 of the audited accounts; it does not say that
the sentence about interest cover came from page 7. Recording that would mean
either asking the model to report its own sources — the thing ADR-0026 refuses to
make load-bearing — or matching prose to source text, which works for figures
(ADR-0009) and says nothing about an analytical paragraph.

**A format with no pages cites the whole document.** `.docx`, `.csv` and `.txt`
have no page concept to extract, so a section drafted from a management-prepared
Word commentary names the file and nothing narrower, even where retrieval found
the paragraph. With retrieval on it cites chunks, which is a passage a reviewer
can be shown but not a page they can turn to. The bank's own statements arrive as
PDF and workbooks, which is why this is a documented narrowing rather than a
blocker.

**It does not survive a rewrite.** The record is written when the section is
drafted. An analyst who rewrites a section by hand leaves it naming what the
*draft* was written from, and nothing knows what the analyst read — the same
limit ADR-0026 states for a hand-typed web figure. The sign-off sweep re-verifies
the arithmetic of an edited section (ADR-0024); it does not re-derive its
provenance, because there is nothing to derive it from.

**It does not quote the passage.** A chunk is named by the ordinal it is stored
under, so a reviewer asking "which passage" can be shown it from the record. The
appendix prints `chunks 3, 7`, which is a locator and not a quotation, and an
ordinal means nothing to a reader without the platform in front of them. For a
PDF this is why the page upgrade matters: a page number is a locator a reader can
act on with the file alone.

**It does not disclose which searches ran.** Still open from ADR-0025 and
ADR-0026. The appendix names the connector material a section was drafted from
and the gap trailer names the screens that did not run; neither states the
questions asked.

## Alternatives rejected

**Always cite pages, estimating where no map exists.** One kind, one sentence to
explain, no polymorphism in the payload — and it fabricates. The estimate would
be derived from a chunk offset on a format with no pages, or from no offsets at
all, and it would be indistinguishable in the appendix from a page a map pinned.
Everything else here follows from refusing this.

**Cite sentences, with model-emitted markers.** Richer, and it answers the
question a reader actually has. It is also exactly the scheme ADR-0009 rejected
for figures — "as fallible as the draft they annotate" — and the bank asked for
the opposite, on the grounds that the prose will not resemble its sources. A
marker that is wrong is worse than no marker, because it is checked least where
it is needed most.

**Name `input_docs` and stop.** Already stored, already per section, zero new
state. It names documents the memo did not read: an empty scan, a search that did
not run. A provenance list is read as a claim that each entry supports the text,
and this one would be false in the cases that matter.

**Store the pieces and let each consumer render them.** The payload already
carries `kind`, `pages` and `chunks`, so the appendix and the panel could each
format them. Two formatters drift — the pluralisation, the dash, the collapsing
of a run of pages — and a reviewer comparing a pack against the screen reads the
difference as a disagreement about the evidence.

**Put the appendix behind a setting.** ADR-0009's position was that the bank
decides. The bank has decided, and a switch would preserve the state this ADR
exists to leave behind: a committee pack that names no source for its prose.
