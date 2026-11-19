# ADR-0015 — The defaults are data; criticality lives on the document list

**Status:** accepted · **Date:** 2026-08-24

## Context
Two problems with one shape between them.

**The defaults were Python.** Every master the platform ships with — the document
list, the code lists, the industry taxonomy, the sector metrics, the credit
policy checklists, the house style, the agent rules, the template and its 26
section prompts — was a literal in `scripts/format_masters.py` (74KB) and
`scripts/format_prompts.py` (173KB). That is the wrong medium for the content:

- These are **masters**: governed configuration, published under maker-checker
  and versioned per change (ADR-0003). Their audience is a credit-policy team and
  an MRM reviewer, and neither reads a Python dict.
- `format_prompts.py` was itself generated, by `_build_format_prompts.py`, from an
  authored JSON that was not in the repository. So the file in the tree was a
  build artefact of a source nobody had — and `pprint` had split its long strings
  across adjacent literals, which meant even a regex could not edit a prompt
  reliably. Every prompt change went through an AST script.
- A bank cannot change its own starting position without a Python change.

**Criticality was a second list.** The template carried
`required_doc_types: ["annual_report", "financial_spreads", "aecb_report",
"cbrb_report"]` — four codes typed on the template, unconnected to the document
list they name. The two agreed only because someone kept them agreeing. Withdraw
a document from the bank's list and the platform goes on demanding it; add one
the bank considers essential and nothing notices.

## Decision

### `seed/` holds the defaults, as data
A JSON and Markdown tree — one file per concern, one Markdown file per section
prompt. `scripts/format_masters.py` and `scripts/format_prompts.py` become
loaders: ~130 lines each, no authored content. `_build_format_prompts.py` is
deleted, because the seed tree *is* the authored form.

`seed/` is the bank's **starting position**, not a live configuration surface.
`make seed` still publishes every payload through the ordinary APIs under
maker-checker, so the governance story is unchanged; after that the database is
the source of truth and later changes belong in the masters UI, where they get a
maker, a checker and a version.

### The loaders refuse rather than publish
Data has no syntax error to protect it. A typo'd section code in a JSON file
loads fine and fails later as a 422, part-way through a seed, on an item nobody
edited. So the loaders raise `SeedError` at import for a section ordered with no
prompt, a prompt no template uses, a section grounding on a document type that
does not exist, a `depends_on` naming an absent section, orders that are not a
strict sequence, a product naming an unknown segment, metrics for an unknown
industry, and a retired doctype re-pointed at nothing.

`make seed-check` goes further: it runs `validate_payload` — the same validator
the endpoints use — over all 166 payloads offline, and reports every failure at
once instead of the first one after a partial write.

### Criticality is a property of the document list
`seed/doctypes.json` carries `"critical": true` on the entries a full review
cannot be written without, and `required_doc_types` is **read from there**. There
is no second list to keep in step. Two invariants make it structural rather than
conventional:

- **Only a document on the bank's own list may be critical.** Each entry carries
  `on_bank_list`; a critical code that is not on it fails the load. The one entry
  outside the list is `rac_criteria`, which exists because risk-acceptance
  criteria became an entity-specific upload (ADR-0010) and an upload needs a
  doctype — so it can never be critical, since the bank never asked for it.
- **At least one document must be critical.** Otherwise every transaction reports
  as complete and the completeness gate silently stops meaning anything.

The required set now also *orders* itself by the bank's own list, so a reader
comparing the completeness panel against the list they supplied finds them in the
same order.

## Consequences
- A bank changes what blocks a run by moving one flag. Nothing else is touched.
- A prompt is edited by opening `seed/prompts/<section_code>.md`.
- `scripts/` keeps only executable concerns. The sample RAC sheets moved to
  `scripts/format_samples.py`, with the other sample documents, because they are
  not masters (ADR-0010) — they are documents the showcase uploads.
- The 166 published payloads are unchanged by the move, with two deliberate
  exceptions: trailing newlines are stripped from prompt text (invisible on the
  page, and they travelled into every diff and into the prompt store), and
  `required_doc_types` now follows the bank's document order rather than the order
  the four codes happened to be typed in.
- `seed/` and a running deployment can legitimately differ, because the database
  is authoritative once seeded. That is the intended relationship, but it means
  `seed/` must not be read as a description of any particular deployment.
