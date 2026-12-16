# ADR-0034 — An unreadable document is not a present document

**Status:** accepted · **Date:** 2026-09-24
**Amends:** ADR-0013 (a gap has two kinds) · records what FR-C08's OCR gap does
and does not excuse

## Context

A scanned PDF with no text layer is stored `status=no_text, extraction=empty`
and then auto-tagged from its filename. That is deliberate, and the comment
saying so is honest about it:

> *`# Auto-tag (fail-open): filename still carries signal even when no text.`*

So `Acme_Audited_Financials_FY2025.pdf` acquired a confident `audited_financials`
tag over an empty extract. Every gate downstream filtered on quarantine alone:

- the completeness endpoint, so the analyst saw a green **Present** chip and no
  "Proceed with gaps" checkbox — at the one moment they could have acted;
- `_case_tags`, whose docstring claimed "usable (non-quarantined) documents",
  and from which both the 409 block and `run.gaps` are derived;
- `build_gap_trailer`, which opens by promising it "discloses the inputs that
  were missing or unusable" and had no branch for document status at all;
- `findings.py`'s most serious dashboard rule, which reads the same `run.gaps`.

It then became grounding: `input_docs` is built from tags, and the worker
appends `{"doctype_code", "label", "text": ""}` unconditionally because
`read_extract` is documented fail-open.

The result is the one outcome this platform is built to prevent. A memo drafted
from nothing, certified complete, with a Data Gaps & Disclosures annexure — the
artefact a credit committee reads to calibrate how much to trust the document —
saying nothing was unusable.

Two surfaces on one screen even contradicted each other: the documents card
rendered `extraction: empty` while the generate card rendered the same doctype
as a green chip under **Present**.

## Decision

**1. `no_text` is not usable.** `UNUSABLE_DOC_STATUSES = ("quarantined",
"no_text")` in the orchestration service, honoured by `_case_tags`; and the
completeness endpoint computes `present` from `status == "ready"`. Those are the
two sets every other surface reads from, so the gap row, the checkbox, the
trailer entry and the dashboard rule all come right through code that already
existed.

**2. A gap has a kind.** `{"doctype_code", "kind", "reason"}` where `kind` is
`missing` or `unreadable`, because they are different facts with different
remedies: nobody supplied it, versus it was supplied and could not be read —
which an analyst can fix by re-uploading. The trailer prints them under separate
headings and the unreadable one names the file. A gap with no `kind`, written
before this existed, reads as `missing`, which is what it was.

**3. A section grounded on nothing says which section.** `SectionJob.
grounding_empty` is set when a section had mapped documents and every one of
them read as an empty string. A run-level gap cannot say which block was
written from the prompt alone, and that is the question a committee reading one
section has.

## Consequences

- OCR remains a documented v1 gap (`architecture.md`, FR-C08,
  `extraction.py`). That is why the text is missing. It was never an argument
  for reporting the document as read, and this ADR is the line between the two.
- A bank with many scanned packs will see more gaps disclosed. That is the
  correct number; it was always the correct number.
- The analyst's screen gained a banner for the one thing they can act on, and
  the amber chip now says `· unreadable` so the two surfaces agree.
