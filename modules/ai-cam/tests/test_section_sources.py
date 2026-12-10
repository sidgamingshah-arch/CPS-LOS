"""Per-section source attribution: WHICH documents a drafted block rests on and
WHERE IN THEM (`SectionJob.sources`), and how each was read (D-19, spec 7.1).

The locator never claims more precision than the evidence carries: the pages
of the passages sent when the document's page map pins them, the passage
numbers when nothing maps the text, the whole document when all of it was
sent. That is ADR-0009's rule for figures, applied to prose. The page map comes
with the document's extract; nothing asks the case for its page maps.

Driven at the `_section_payload` seam with SimpleNamespace (no DB), mirroring
test_rag_worker, plus one real run for the persistence hop. Synthetic text and
invented names only.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.services.orchestration import worker
from cam.services.orchestration.models import Run, SectionJob
from tests.test_orchestration import FIN_TEXT, _create_run, wired  # noqa: F401

BUDGET = 20_000
FILL = ("This placeholder page describes the Example Fabrikam Holdings group in plain "
        "words with nothing a memo would use. ")
CASH = "Cash flow from operations rose to 3,120 crore."

# the keys spec 7.1 adds to every document entry
READ_KEYS = {"read", "chars", "pages_total", "parts", "pages_read", "facts", "passages",
             "ranker", "page_scores_used", "offline", "unread", "reading_job_ids",
             "reading_line"}


def _page(chars: int, lead: str = "") -> str:
    body = lead + " " if lead else ""
    while len(body) < chars - len(FILL):
        body += FILL
    return body.rstrip() + "\n"


def _paged(pages: list[tuple[int, str, str]]) -> tuple[str, list[dict]]:
    """A synthetic extract and its page map, as intake records them."""
    text, page_map = "", []
    for n, label, body in pages:
        page_map.append({"n": n, "label": label, "char_start": len(text)})
        text += body
    return text, page_map


def _run_and_job(*, mode="embedding", uses_external=False, connector_docs=None,
                 input_docs=None):
    resolution = {
        "sections": [{"section_code": "fa", "order": 1, "prompt": {"payload": {
            "prompt_text": "Analyse {{borrower_name}} cash flow.",
            "uses_industry_kpis": False,
            "uses_external_context": uses_external}}}],
        "template": {"template_instructions": ""},
        "settings": {"rag_mode": mode, "grounding_budget_chars": BUDGET},
        "kpis": [], "industry_name": "Steel", "global_rules": None, "case": {},
        "connector_context": {"news": connector_docs} if connector_docs else {},
    }
    run = SimpleNamespace(resolution=resolution, case_id="case-sources",
                          borrower_name="Example Northwind Alloys", applied_preferences={})
    job = SimpleNamespace(
        section_code="fa", fixed_format=False, length_guidance=None,
        input_docs=input_docs if input_docs is not None else [
            {"doc_id": "d1", "doctype_code": "audited_financials",
             "label": "audited_financials:FY2025"}])
    return run, job


def _serve(monkeypatch, text: str, page_map: list[dict], *, embed: str = "mock",
           retrieve=None):
    monkeypatch.setattr(worker.resolver, "fetch_document_extract", lambda d: {
        "text": text, "page_map": page_map, "text_chars": len(text), "extract_cuts": [],
        "empty_pages": [], "sha256": None, "no_text_reason": None}, raising=False)
    monkeypatch.setattr(worker.resolver, "fetch_genai_config",
                        lambda: {"provider": "mock", "model": "m", "embed_provider": embed},
                        raising=False)
    monkeypatch.setattr(worker.resolver, "retrieve_chunks",
                        retrieve or (lambda ids, q, k, mode="embedding": {}))

    def never(case_id):
        raise AssertionError("the page map comes with the extract")

    monkeypatch.setattr(worker.resolver, "fetch_document_page_maps", never, raising=False)


# ---- case 1: a long document sent as its most relevant passages ------------

def test_a_pdf_cites_the_pages_its_passages_fall_on(monkeypatch):
    """Pages, and the passages themselves: the reader is told where to turn,
    and the record holds what the draft was grounded on. Page 2 was a scan with
    no text layer, so it is absent from the map: `n` is the real page number."""
    text, page_map = _paged([(1, "", _page(9_900)), (3, "", _page(9_900, CASH)),
                             (4, "", _page(9_900, "Cash flow cover held at 1.8 times.")),
                             (5, "", _page(9_900)), (6, "", _page(9_900))])
    _serve(monkeypatch, text, page_map)

    run, job = _run_and_job()
    source, = worker._section_payload(run, job)["sources"]

    assert source["kind"] == "pages"
    assert {3, 4} <= set(source["pages"]) and 2 not in source["pages"]
    assert source["locator"] == G.render_pages(source["pages"])
    assert source["doc_id"] == "d1" and source["external"] is False
    assert source["label"] == "audited_financials:FY2025"
    assert READ_KEYS <= set(source)
    assert source["read"] == "passages" and source["chars"] == len(text)
    assert source["pages_total"] == 5 and source["parts"] == 0
    assert source["ranker"] == "builtin" and source["chunks"] == []
    scored = {p["label"] for p in source["passages"] if p["score"] > 0}
    assert {"p. 3", "p. 4"} <= scored
    # what was not sent is named, with its reason
    assert source["unread"] and {u["reason"] for u in source["unread"]} == {"no_reading"}
    # two stretches of one page left out are one entry, not two of the same words
    named = [(u["pages"], u["reason"]) for u in source["unread"]]
    assert len(named) == len(set(named))


def test_a_workbook_cites_its_sheets_by_name(monkeypatch):
    """A sheet is identified by its title; its index stays in `pages` for
    anything that counts, but "sheet 2" is not what a reader opens."""
    text, page_map = _paged([(1, "Balance Sheet", _page(5_500)),
                             (2, "Cash Flow", _page(5_500, CASH)),
                             (3, "Notes", _page(5_500)), (4, "Ratios", _page(5_500)),
                             (5, "Debt", _page(5_500))])
    _serve(monkeypatch, text, page_map)

    run, job = _run_and_job()
    source, = worker._section_payload(run, job)["sources"]

    assert 2 in source["pages"]
    assert source["locator"].startswith("sheet") and "Cash Flow" in source["locator"]
    assert "p. " not in source["locator"] and "sheet 2" not in source["locator"]


def test_passages_of_an_unpaged_document_are_cited_by_passage_number(monkeypatch):
    """A .docx has no pages to name, so the honest locator is the passages
    themselves, not a page number the file does not have."""
    para = (FILL * 5).strip()
    text = "\n\n".join([para] * 10 + [CASH] + [para] * 30)
    _serve(monkeypatch, text, [])

    run, job = _run_and_job()
    source, = worker._section_payload(run, job)["sources"]

    assert source["kind"] == "passages" and source["pages"] == []
    assert source["locator"].startswith("passage")
    assert all(p["label"].startswith("passage") for p in source["passages"])
    assert source["pages_total"] is None


def test_a_page_map_that_does_not_fit_the_text_is_not_cited(monkeypatch):
    """Page map entries that cannot be read, or whose offsets run past the
    text, pin nothing. Citing the passages is a weaker claim about the same
    evidence; citing pages nobody resolved would be a wrong one."""
    para = (FILL * 5).strip()
    text = "\n\n".join([para] * 10 + [CASH] + [para] * 30)
    _serve(monkeypatch, text, [{"n": "one", "label": "", "char_start": "0"},
                               {"n": 2, "label": "", "char_start": len(text) * 10}])

    run, job = _run_and_job()
    source, = worker._section_payload(run, job)["sources"]

    assert source["kind"] == "passages" and source["locator"].startswith("passage")


def test_hits_without_offsets_rank_nothing(monkeypatch):
    """A retrieval backend that returns no span pins no passage, so the
    section is ranked by the built-in ranking and says so."""
    para = (FILL * 5).strip()
    text = "\n\n".join([para] * 10 + [CASH] + [para] * 30)
    _serve(monkeypatch, text, [], embed="openai",
           retrieve=lambda ids, q, k, mode="embedding": {"results": [
               {"doc_id": "d1", "chunks": [{"ordinal": 9, "score": 0.9, "text": "passage 9"}]}]})

    run, job = _run_and_job()
    payload = worker._section_payload(run, job)
    source, = payload["sources"]

    assert source["ranker"] == "builtin"
    record = next(r for r in payload["grounding_records"] if r["kind"] == "document")
    assert record["ranker_note"] == "embedding ranking unavailable, built-in ranking used"


# ---- case 2: retrieval ran and found nothing -------------------------------

def test_no_retrieval_hit_still_plans_from_the_whole_document(monkeypatch):
    """Nothing falls back to the document's opening characters: the built-in
    ranking reads the whole text and the passage that matters is sent."""
    para = (FILL * 5).strip()
    text = "\n\n".join([para] * 40 + [CASH] + [para] * 5)
    _serve(monkeypatch, text, [], embed="openai",
           retrieve=lambda ids, q, k, mode="embedding": {
               "query_embedded": True, "results": [{"doc_id": "d1", "chunks": []}]})

    run, job = _run_and_job()
    payload = worker._section_payload(run, job)
    source, = payload["sources"]

    assert CASH in payload["grounding_docs"][0]["text"]
    assert "retrieval" not in payload
    assert source["read"] == "passages" and source["ranker"] == "builtin"


def test_a_document_that_fits_cites_the_whole_document(monkeypatch):
    _serve(monkeypatch, "FULL EXTRACT", [])

    run, job = _run_and_job()
    payload = worker._section_payload(run, job)
    source, = payload["sources"]

    assert source["kind"] == "whole" and source["locator"] == "whole document"
    assert source["pages"] == [] and source["chunks"] == []
    assert source["read"] == "whole" and source["passages"] == []
    assert payload["grounding_docs"][0]["text"] == "FULL EXTRACT"


# ---- case 3: retrieval off ----------------------------------------------

def test_with_retrieval_off_the_sources_come_from_the_mapped_documents(monkeypatch):
    """The documents come from `input_docs`; each that fits is sent whole."""
    monkeypatch.setattr(worker.resolver, "fetch_document_text", lambda d: "FULL EXTRACT")

    run, job = _run_and_job(mode="off", input_docs=[
        {"doc_id": "d1", "doctype_code": "audited_financials", "label": "af:FY2025"},
        {"doc_id": "d2", "doctype_code": "sanction_letter", "label": "sl:2024"}])
    payload = worker._section_payload(run, job)

    assert "retrieval" not in payload
    assert [(s["doc_id"], s["kind"], s["locator"]) for s in payload["sources"]] == [
        ("d1", "whole", "whole document"), ("d2", "whole", "whole document")]


# ---- case 4: external material -------------------------------------------

_NEWS = [{"doctype_code": "external_news", "label": "NEWS:Example Daily 2026-02-01",
          "text": "Alloy prices firmed through the quarter."}]


def test_external_material_is_cited_and_marked_external(monkeypatch):
    """ADR-0026 withholds this from the fact extractor, not from the drafter, so
    it genuinely feeds prose — and the memo has to show which paragraphs had a
    news result behind them rather than the file."""
    monkeypatch.setattr(worker.resolver, "fetch_document_text", lambda d: "FULL EXTRACT")

    run, job = _run_and_job(mode="off", uses_external=True, connector_docs=_NEWS)
    sources = worker._section_payload(run, job)["sources"]

    internal, external = sources
    assert internal["external"] is False
    assert external["external"] is True
    assert external["label"] == "NEWS:Example Daily 2026-02-01"
    assert external["doctype_code"] == "external_news"
    # a web result has no pages and no retrieval behind it
    assert external["kind"] == "whole" and external["locator"] == "whole document"
    assert external["doc_id"] == ""  # it never came through intake


def test_a_search_that_did_not_happen_is_not_a_source(monkeypatch):
    """The stand-in for an unperformed search is a disclosure, not a source:
    nothing was read. Listing "NEWS:NOT-PERFORMED" under the memo's sources
    would contradict the gap trailer that reports it as outstanding."""
    monkeypatch.setattr(worker.resolver, "fetch_document_text", lambda d: "FULL EXTRACT")
    stand_in = [{"doctype_code": "external_news",
                 "label": f"NEWS:{worker.resolver.NOT_PERFORMED} n/a",
                 "text": "No news screen was performed: no endpoint is configured."}]

    run, job = _run_and_job(mode="off", uses_external=True, connector_docs=stand_in)
    payload = worker._section_payload(run, job)

    # still handed to the model (the disclosure is part of its grounding)...
    assert any(worker.resolver.NOT_PERFORMED in d["label"]
               for d in payload["grounding_docs"])
    # ...and absent from what the memo claims to rest on
    assert [s["label"] for s in payload["sources"]] == ["audited_financials:FY2025"]


# ---- a document nothing could be read from --------------------------------

def test_documents_that_all_read_empty_are_not_claimed_as_sources(monkeypatch):
    """`grounding_empty`: the block was written from the prompt and nothing else.
    Claiming the files it could not read as sources would be the one claim a
    credit file cannot carry; they are named as not read instead, so the gap is
    never silent (D-19, VA-14)."""
    monkeypatch.setattr(worker.resolver, "fetch_document_text", lambda d: "")

    run, job = _run_and_job(mode="off")
    payload = worker._section_payload(run, job)

    assert payload["grounding_empty"] is True
    assert [(s["read"], s["locator"]) for s in payload["sources"]] == [("none", "not read")]
    assert worker._source_line(payload["sources"][0]).endswith(
        "not read: no text could be read from the file")


def test_only_the_documents_that_actually_read_are_cited(monkeypatch):
    """The same rule per document: a section with one readable statement and one
    unreadable scan cites the statement alone, and names the scan as not read."""
    monkeypatch.setattr(worker.resolver, "fetch_document_text",
                        lambda d: "FULL EXTRACT" if d == "d1" else "")

    run, job = _run_and_job(mode="off", input_docs=[
        {"doc_id": "d1", "doctype_code": "audited_financials", "label": "af:FY2025"},
        {"doc_id": "d2", "doctype_code": "sanction_letter", "label": "sl:2024"}])
    payload = worker._section_payload(run, job)

    assert payload["grounding_empty"] is False  # one document did read
    assert [s["doc_id"] for s in payload["sources"] if s["read"] != "none"] == ["d1"]
    assert [s["doc_id"] for s in payload["sources"] if s["read"] == "none"] == ["d2"]


# ---- the persistence hop --------------------------------------------------

@pytest.mark.usefixtures("wired")
def test_a_drafted_section_persists_what_it_was_drafted_from(analyst_headers):
    """The record exists so an export can render it, which it cannot do from a
    payload key or a trace entry."""
    with TestClient(orch.app) as c:
        run_id = _create_run(c, analyst_headers).json()["id"]
        worker.drain()

    try:
        with orch.SessionLocal() as db:
            job = db.scalar(select(SectionJob).where(
                SectionJob.run_id == run_id,
                SectionJob.section_code == "financial_analysis"))
            assert job.status == "complete"
            assert job.sources == [{
                "doc_id": "doc-1", "label": "audited_financials:FY2025",
                "filename": "fin2025.pdf",
                "doctype_code": "audited_financials", "external": False,
                "kind": "whole", "pages": [], "chunks": [],
                "locator": "whole document",
                "read": "whole", "chars": len(FIN_TEXT), "pages_total": None,
                "parts": 0, "pages_read": "", "facts": 0, "passages": [],
                "ranker": "", "page_scores_used": 0, "offline": False, "unread": [],
                "reading_job_ids": [], "reading_line": ""}]
    finally:
        # the suite shares one database and the worker is off in unit tests, so a
        # run left behind counts against the concurrency cap another test asserts on
        with orch.SessionLocal() as db:
            for row in db.scalars(select(SectionJob).where(
                    SectionJob.run_id == run_id)).all():
                db.delete(row)
            db.delete(db.get(Run, run_id))
            db.commit()
