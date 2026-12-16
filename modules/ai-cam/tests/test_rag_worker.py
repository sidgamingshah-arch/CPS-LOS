"""Passage ranking in the section payload (D-19). A document that fits goes
whole and nothing is retrieved. A longer one is sent as its most relevant
passages: ranked by the built-in ranking, or in hybrid mode by the built-in
ranking fused with the embedding ranking; a retrieval error, keyword mode and
the mock embedder all use the built-in ranking. Nothing falls back to a full
text cut at 30,000 characters, and there is no top_k. Driven at the
_section_payload seam with SimpleNamespace (no DB), mirroring test_connectors.
Synthetic text only."""
from __future__ import annotations

from types import SimpleNamespace

from cam.services.orchestration import worker

FILLER = ("This placeholder paragraph describes the Example Fabrikam Holdings group in "
          "plain words, with nothing in it that a memo would use. ")
FACT = "Cash flow from operations was Rs 3,120 Cr in the year under review."
# shares no word with the section's query: only the embedding ranking finds it
SEMANTIC = "Receipts from customers net of payments to suppliers came to Rs 2,940 Cr."


def _long_text(chars: int = 300_000, at: int = 250_000, semantic_at: int | None = None) -> str:
    """A document with no pages: filler paragraphs, and the one paragraph a
    cash flow section needs placed near character `at` (and, when asked, a
    paragraph only an embedding would match near `semantic_at`)."""
    paras, total = [], 0
    todo = sorted([(at, FACT)] + ([(semantic_at, SEMANTIC)] if semantic_at else []))
    while total < chars:
        if todo and total >= todo[0][0]:
            para = todo.pop(0)[1]
        else:
            para = (FILLER * 5).strip()
        paras.append(para)
        total += len(para) + 2
    return "\n\n".join(paras)


def _run_job(*, mode, budget=20_000, legacy=False):
    settings = ({"rag_enabled": True} if legacy else {"rag_mode": mode})
    settings["grounding_budget_chars"] = budget
    resolution = {
        "sections": [{"section_code": "fa", "order": 1, "prompt": {"payload": {
            "section_name": "Cash Flow", "prompt_text": "Analyse {{borrower_name}} cash flow.",
            "uses_industry_kpis": False, "uses_external_context": False}}}],
        "template": {"template_instructions": ""},
        "settings": settings,
        "kpis": [], "industry_name": "Steel", "global_rules": None, "case": {},
        "connector_context": {},
    }
    run = SimpleNamespace(resolution=resolution, borrower_name="Acme", applied_preferences={})
    job = SimpleNamespace(section_code="fa", fixed_format=False, length_guidance=None,
                          input_docs=[{"doc_id": "d1", "doctype_code": "af", "label": "AF FY25"}])
    return run, job


def _serve(monkeypatch, text: str, *, embed: str = "openai", retrieve=None):
    calls: list[tuple] = []

    def extract(doc_id):
        assert doc_id == "d1"
        return {"text": text, "page_map": [], "text_chars": len(text), "extract_cuts": [],
                "empty_pages": [], "sha256": "s" * 64, "no_text_reason": None}

    def fake_retrieve(doc_ids, query, top_k, mode="embedding"):
        calls.append((tuple(doc_ids), query, top_k, mode))
        return retrieve(doc_ids, query) if retrieve else {}

    monkeypatch.setattr(worker.resolver, "fetch_document_extract", extract, raising=False)
    monkeypatch.setattr(worker.resolver, "retrieve_chunks", fake_retrieve)
    monkeypatch.setattr(worker.resolver, "fetch_genai_config",
                        lambda: {"provider": "mock", "model": "m", "embed_provider": embed},
                        raising=False)
    return calls


def _doc_record(payload: dict) -> dict:
    return next(r for r in payload["grounding_records"] if r["kind"] == "document")


def test_a_document_that_fits_goes_whole_and_nothing_is_retrieved(monkeypatch):
    text = "Cash flow from operations improved. " * 100
    calls = _serve(monkeypatch, text)
    run, job = _run_job(mode="embedding")
    payload = worker._section_payload(run, job)
    assert payload["grounding_docs"][0]["text"] == text
    assert "retrieval" not in payload
    assert calls == []
    assert _doc_record(payload)["read"] == "whole"


def test_hybrid_mode_orders_passages_by_the_fused_ranking(monkeypatch):
    text = _long_text(semantic_at=120_000)
    at = text.index(SEMANTIC)
    # the built-in ranking alone does not reach the paragraph with no query word
    _serve(monkeypatch, text, embed="mock")
    builtin = worker._section_payload(*_run_job(mode="embedding"))
    assert FACT in builtin["grounding_docs"][0]["text"]
    assert SEMANTIC not in builtin["grounding_docs"][0]["text"]

    def hits(doc_ids, query):
        assert "cash" in query.lower()
        return {"query_embedded": True, "results": [{"doc_id": "d1", "chunks": [
            {"ordinal": 142, "text": SEMANTIC, "score": 0.98,
             "char_start": at, "char_end": at + len(SEMANTIC)}]}]}

    calls = _serve(monkeypatch, text, retrieve=hits)
    run, job = _run_job(mode="embedding")
    payload = worker._section_payload(run, job)
    sent = payload["grounding_docs"][0]["text"]
    # fused: the embedding's hit and the built-in ranking's paragraph both arrive
    assert SEMANTIC in sent and FACT in sent
    assert len(sent) <= 20_000 + 2_000
    # one retrieval for the section, with no top_k from the settings
    assert len(calls) == 1 and calls[0][3] == "embedding"
    record = _doc_record(payload)
    assert record["read"] == "passages" and record["ranker"] == "hybrid"
    assert record["ranker_note"] == ""


def test_a_retrieval_error_uses_the_built_in_ranking(monkeypatch):
    def broken(doc_ids, query):
        raise RuntimeError("index unavailable")

    _serve(monkeypatch, _long_text(), retrieve=broken)
    run, job = _run_job(mode="embedding")
    payload = worker._section_payload(run, job)
    assert FACT in payload["grounding_docs"][0]["text"]
    record = _doc_record(payload)
    assert record["ranker"] == "builtin"
    assert record["ranker_note"] == "embedding ranking unavailable, built-in ranking used"


def test_no_retrieval_hit_still_plans_from_the_whole_document(monkeypatch):
    _serve(monkeypatch, _long_text(),
           retrieve=lambda ids, q: {"results": [{"doc_id": "d1", "chunks": []}]})
    run, job = _run_job(mode="embedding")
    payload = worker._section_payload(run, job)
    assert FACT in payload["grounding_docs"][0]["text"]
    assert _doc_record(payload)["ranker"] == "builtin"


def test_keyword_and_off_read_as_the_built_in_ranking_and_never_retrieve(monkeypatch):
    for mode in ("keyword", "off"):
        calls = _serve(monkeypatch, _long_text())
        run, job = _run_job(mode=mode)
        payload = worker._section_payload(run, job)
        assert calls == [], mode
        assert FACT in payload["grounding_docs"][0]["text"], mode
        record = _doc_record(payload)
        assert record["ranker"] == "builtin" and record["ranker_note"] == "", mode


def test_the_mock_embedder_never_ranks(monkeypatch):
    calls = _serve(monkeypatch, _long_text(), embed="mock")
    run, job = _run_job(mode="embedding")
    payload = worker._section_payload(run, job)
    assert calls == []
    record = _doc_record(payload)
    assert record["ranker"] == "builtin"
    assert record["ranker_note"] == "no embedding model is set up, built-in ranking used"


def test_nothing_falls_back_to_a_full_text_cut(monkeypatch):
    text = _long_text()
    _serve(monkeypatch, text, retrieve=lambda ids, q: {})
    run, job = _run_job(mode="embedding")
    payload = worker._section_payload(run, job)
    sent = payload["grounding_docs"][0]["text"]
    assert sent != text[:30_000]
    assert not sent.startswith(text[:5_000])
    assert len(sent) < 30_000


def test_legacy_rag_enabled_reads_as_hybrid(monkeypatch):
    text = _long_text()
    at = text.index(FACT)
    calls = _serve(monkeypatch, text, retrieve=lambda ids, q: {"results": [
        {"doc_id": "d1", "chunks": [{"ordinal": 1, "text": FACT, "score": 0.9,
                                     "char_start": at, "char_end": at + len(FACT)}]}]})
    run, job = _run_job(mode=None, legacy=True)
    payload = worker._section_payload(run, job)
    assert calls and calls[0][3] == "embedding"
    assert _doc_record(payload)["ranker"] == "hybrid"
