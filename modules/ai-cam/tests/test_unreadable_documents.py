"""A document nothing can be read from is not a document the memo was written on.

The defect this file pins ran the length of the product. A scanned PDF is stored
`no_text` and then auto-tagged from its filename — deliberately, because the name
still carries signal — and every downstream gate filtered on quarantine alone. So
`Acme_Audited_Financials_FY2025.pdf` satisfied a `required_doc_types` entry, the
analyst saw a green "Present" chip at the one moment they could have acted, the
section was grounded on an empty string, and the Data Gaps & Disclosures annexure
— the artefact a credit committee reads to calibrate how much to trust the memo —
disclosed nothing.

OCR is a documented v1 gap (architecture.md, FR-C08, extraction.py). That is why
the text is missing. It was never an argument for reporting the document as read.
"""
from __future__ import annotations

from types import SimpleNamespace

from cam.services.orchestration import worker
from cam.services.orchestration.main import UNUSABLE_DOC_STATUSES, _case_tags, _unreadable_tags

DOCS = [
    {"id": "d1", "status": "ready", "filename": "kyc.pdf", "sha256": "a",
     "tags": [{"doctype_code": "kyc"}]},
    {"id": "d2", "status": "no_text", "filename": "Acme_Audited_Financials_FY2025.pdf",
     "sha256": "b", "tags": [{"doctype_code": "financials"}]},
    {"id": "d3", "status": "quarantined", "filename": "bad.txt", "sha256": "c",
     "tags": [{"doctype_code": "projections"}]},
]


def test_an_unreadable_document_grounds_nothing():
    """`_case_tags` is the set every other surface reads from: the 409 block, the
    run's gaps, and therefore the annexure and the dashboard rule."""
    assert sorted(_case_tags(DOCS)) == ["kyc"]
    assert "no_text" in UNUSABLE_DOC_STATUSES


def test_an_unreadable_document_is_a_different_gap_from_an_absent_one():
    """Both are gaps; only one of them can be fixed by re-uploading. The reason
    string and the trailer heading say which is which, and the filename is named
    because "your financials are unreadable" is only actionable with the name."""
    assert _unreadable_tags(DOCS) == {"financials": ["Acme_Audited_Financials_FY2025.pdf"]}
    # a quarantined document is NOT reported this way: its remedy is not a
    # re-upload of the same file, and it is already surfaced as quarantined
    assert "projections" not in _unreadable_tags(DOCS)


def _section(**kw):
    base = dict(name="Financial Analysis", status="complete", skip_reason=None,
                error=None, untraceable=[], checks={}, facts=[], citations=[],
                subject_name="", grounding_empty=False)
    return SimpleNamespace(**{**base, **kw})


def test_the_trailer_tells_a_committee_the_document_was_supplied_and_unreadable():
    run = SimpleNamespace(gaps=[
        {"doctype_code": "projections", "kind": "missing",
         "reason": "required by template, not present on case"},
        {"doctype_code": "financials", "kind": "unreadable",
         "reason": "present but unreadable — no text could be extracted from "
                   "Acme_Audited_Financials_FY2025.pdf (OCR is off or unavailable)"},
    ], resolution={})
    trailer = worker.build_gap_trailer(run, [_section()])
    # the two are not pooled under one heading, because they are not one fact
    assert "Missing required documents" in trailer
    assert "supplied but unreadable" in trailer
    assert "nothing in this memo rests on them" in trailer
    assert "Acme_Audited_Financials_FY2025.pdf" in trailer
    # and the absent one still reads as absent
    absent_block = trailer[trailer.index("Missing required documents"):
                           trailer.index("supplied but unreadable")]
    assert "projections" in absent_block and "financials" not in absent_block


def test_a_gap_with_no_kind_still_reads_as_missing():
    """Runs created before this existed carry gaps with no `kind`. They are
    absent documents, which is what they always were."""
    run = SimpleNamespace(gaps=[{"doctype_code": "kyc", "reason": "not present"}],
                          resolution={})
    trailer = worker.build_gap_trailer(run, [_section()])
    assert "Missing required documents" in trailer
    assert "supplied but unreadable" not in trailer


def test_a_section_grounded_on_nothing_says_so_per_section():
    """A run-level gap cannot say which block was written from the prompt alone,
    and that is the question a committee reading one section has."""
    run = SimpleNamespace(gaps=[], resolution={})
    trailer = worker.build_gap_trailer(run, [
        _section(grounding_empty=True, subject_name="Acme Steel Ltd"),
        _section(name="Ownership & Management")])
    assert "no readable source document" in trailer
    assert "Financial Analysis — Acme Steel Ltd" in trailer
    assert "Ownership & Management" not in trailer.split("no readable source document")[1]
