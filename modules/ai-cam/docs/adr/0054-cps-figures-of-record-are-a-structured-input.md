# ADR-0054 — CPS's figures of record are a structured run input, not a document

Status: accepted (embedded in CPS, module step 4)

## Context

Inside CPS, AI CAM writes the credit memo's NARRATIVE; CPS's figures of record (confirmed spread,
ratios, rating, capital, pricing, facilities, collateral, covenants, DoA routing) must go in as input
and must never be re-typed by a model. AI CAM drafted strictly from case documents.

Two ways in were considered: CPS generates a document and uploads it to the case, or the run takes a
structured input.

## Decision

`POST /api/runs` accepts an optional `cps_input`
`{source, reference, package_sha256, text, text_sha256, package, skip[{section_code, reason}]}`.

- `text_sha256` is verified at intake (422 on mismatch); `text` is at most 200,000 characters and
  `package` at most 400,000 serialised; every `skip` code must be a section of the resolved template
  (422 naming the code). `package_sha256` is recorded as CPS's own statement of its canonical bytes.
- The input is frozen on the run's immutable `resolution["cps_input"]`, like the knowledge block
  (ADR-0048), the RAC parameters (ADR-0012) and the peers (ADR-0050).
- Every drafted section receives the text as a grounding item of kind `cps` (doctype `cps_figures`),
  sent WHOLE ahead of the documents (`plan_call` treats `cps` like `rac`), and its Sources name it.
- Each listed section is created `skipped` with CPS's reason, so no model drafts a figure section CPS
  renders itself, or a section CPS does not import (recommendation, sign-off, policy exceptions,
  attachments). The policy job honours the skip too.
- The run echoes an acknowledgement `cps_input {source, reference, package_sha256, text_sha256, chars,
  skipped}` (POST 202, GET, list) and `run.started` records it; CPS cancels a run whose echo does not
  match (a build without this field would silently ignore it).
- Each drafted section records `cps {drafted_offline, model}`, read from the drafting call that produced
  the kept draft: the module's OWN record of whether a model wrote it. A per-entity section reports
  `drafted_offline` only when every block was.
- The platform-written peer comparison (ADR-0050) is not appended on a CPS run: those figures are not
  CPS's figures of record, and CPS imports the block as AI CAM narrative.

## Why not a generated document

1. Provenance: an uploaded document is recorded as `origin: upload, uploaded_by: <human>`; the trail
   would say a person uploaded a borrower document CPS generated.
2. Routing: which sections read a document depends on the classifier (the probe was tagged
   `financial_spreads` at 0.625); a structured input reaches every drafted section by construction.
3. Integrity: a case document can be re-tagged, deleted or retention-swept; the run input is frozen
   and hashed.
4. Figure sections: a document cannot stop a model drafting them; the skip list can.

## Inertness

Every change is gated on `resolution["cps_input"]`; a run without it is byte-for-byte what it was
(no new keys on the run, its sections, `master_versions` or `run.started`). `tests/test_cps_input.py`
pins this.
