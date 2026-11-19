"""What every model call of a section carries (D-19, spec sections 2, 5.1, 7
and 10.4), through the recording double: whole documents when they fit, the
reading's facts and the most relevant passages when they do not, never the
opening slice; the provenance in sources, trace and memo; the stable prefix
a provider can cache (A6) and a reading reused across runs (A7)."""
from __future__ import annotations

import copy
import json

from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.common.errors import ApiError
from cam.common.numbers import extract_numbers
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import Run, SectionJob
from tests.grounding_support import (FACTS, FILLER, SECTION_SPECS, events, extraction_step,
                                     five_sections, job_of, jobs_of, plain, read_like_the_stand_in,
                                     recorded, report, section, sha, start_run, template)

__all__ = ["recorded"]

PROMPT = dict((c, p) for c, _n, p in SECTION_SPECS)
EXTRA = [("industry", "Industry", "Describe the sector outlook and competitors."),
         ("esg", "ESG", "Assess environmental and social practices."),
         ("business", "Business Description", "Describe the products and customers."),
         ("rating", "External Rating", "Report the external rating and its outlook."),
         ("conduct", "Account Conduct", "Report account conduct and overdue history.")]


def _generate_for(rec, code: str) -> list[dict]:
    return [p for p in rec.of("generate") if p["layers"]["section_prompt"] == PROMPT[code]]


def _extract_for(rec, code: str) -> list[dict]:
    return [p for p in rec.of("extraction") if p["section_prompt"] == PROMPT[code]]


def _trailer(state, code: str = "_gaps") -> str:
    return next(s["content"] for s in state["cams"][-1]["sections"]
                if s["section_code"] == code)


def _run(run_id: str) -> Run:
    with orch.SessionLocal() as db:
        row = db.get(Run, run_id)
        db.expunge(row)
    return row


def _one(recorded, code="financial_analysis", doctypes=("annual_report",), **settings):
    spec = next(s for s in SECTION_SPECS if s[0] == code)
    recorded["template"] = template([section(code, spec[1], spec[2], list(doctypes), 1)],
                                    **settings)


# ------------------------------------------------------------- probe 1: depth

def test_every_fact_deep_in_a_long_report_reaches_its_section(recorded, analyst_headers):
    depth = {"financial_analysis": 15, "security": 105, "management": 180,
             "liquidity": 255, "key_risks": 297}
    text, page_map = report(300, 3_000, facts={p: FACTS[c] for c, p in depth.items()})
    assert len(text) >= 880_000
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    sections = five_sections() + [section(c, n, p, ["annual_report"], 6 + i)
                                  for i, (c, n, p) in enumerate(EXTRA)]
    recorded["template"] = template(sections)  # the default budget, 200,000
    rec = recorded["rec"]
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        # a reading reply runs to the model's own maximum (D-23), so the eleven
        # sections of a part go in one call, where an 8,192-token reply took two
        assert len(readings) == 6 and all(j.grounding["calls"] == 1 for j in readings)
        assert len(rec.of("read")) == 6
        for code, page in depth.items():
            drafted = _generate_for(rec, code)[-1]
            cited = [f for f in drafted["extracted_facts"] if f["quote"] == FACTS[code][:160]]
            assert cited and cited[0]["page"] == page, code
            job = job_of(run["id"], code)
            src = job.sources[0]
            assert src["read"] == "parts" and src["parts"] == 6
            assert src["reading_line"].startswith("read in full in 6 parts")
            record = extraction_step(job)["grounding"][0]
            assert record["read"] == "parts" and "read in full in 6 parts" in record["line"]
            assert record["facts"] >= 1
        opening = text[:30_000]
        for agent, payload in rec.calls:
            for doc in payload.get("grounding_docs") or []:
                assert opening not in (doc.get("text") or ""), agent
        assert _run(run["id"]).status == "complete"


# ---------------------------- probe 2: relevant pages behind opening filler

def test_the_pages_sent_are_the_relevant_ones_not_the_opening_ones(recorded, analyst_headers):
    facts = {85: FACTS["financial_analysis"],
             95: "Net profit rose to 612 crore on a margin of 14.5 percent.",
             110: "Total debt stood at 2,040 crore with interest cover of 3.1 times."}
    text, page_map = report(120, 3_000, facts=facts)
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one(recorded, grounding_budget_chars=20_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        src = job_of(run["id"], "financial_analysis").sources[0]
        sent = [p for passage in src["passages"] for p in range(passage["pages"][0],
                                                               passage["pages"][1] + 1)]
        assert {85, 95, 110} <= set(sent)
        assert sent == sorted(sent)
        assert not set(range(1, 11)) & set(sent)
        assert src["page_scores_used"] >= 3


# --------------------------------------------------------- probe 3: budget edges

def test_a_document_one_character_over_the_budget_is_read_in_two_parts(recorded,
                                                                       analyst_headers):
    text = plain(20_001, [FACTS["financial_analysis"]])
    assert len(text) == 20_001
    recorded["case"].add("doc-a", "annual_report", text, filename="a.txt")
    _one(recorded, grounding_budget_chars=20_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        assert len(jobs_of(run["id"], "reading")) == 2
        worker.drain()
        assert job_of(run["id"], "financial_analysis").sources[0]["parts"] == 2


def test_documents_that_fit_together_all_go_whole_with_no_reading(recorded, analyst_headers):
    case = recorded["case"]
    for i in range(12):
        case.add(f"doc-{i}", "annual_report", plain(1_500, tag=chr(65 + i)), filename=f"small-{i}.txt")
    _one(recorded, grounding_budget_chars=20_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert jobs_of(run["id"], "reading") == []
        drafted = recorded["rec"].of("generate")[-1]
        assert len(drafted["grounding_docs"]) == 12
        assert all("reading" not in d for d in drafted["grounding_docs"])
        assert drafted["extracted_facts"] == []
        job = job_of(run["id"], "financial_analysis")
        assert {s["read"] for s in job.sources} == {"whole"}
        assert {s["locator"] for s in job.sources} == {"whole document"}


def test_nineteen_outputs_a_term_sheet_and_a_model_that_fit_all_go_whole(recorded,
                                                                         analyst_headers):
    """Ruling G-06's case: 19 dependency outputs of 5,000, a 20,000 term sheet and an
    80,000 model at a 200,000 budget all go whole, with no facts."""
    case = recorded["case"]
    case.add("doc-ts", "term_sheet", plain(20_000), filename="term-sheet.txt")
    case.add("doc-fm", "financial_model", plain(80_000), filename="model.txt")
    deps = [section(f"part_{i:02d}", f"Part {i}", "Describe the facility.", [], i + 1)
            for i in range(19)]
    summary = section("exec_summary", "Executive Summary", "Summarise the proposal.",
                      ["term_sheet", "financial_model"], 20, depends_on_all=True)
    recorded["template"] = template(deps + [summary])
    rec = recorded["rec"]
    rec.generate_answer = lambda payload: {
        "content": "Placeholder section output. " * 179, "model": "mock-cam-composer-v1",
        "usage": {"input_tokens": 10, "output_tokens": 10}, "untraceable_numbers": []}
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert jobs_of(run["id"], "reading") == []
        summary_call = [p for p in rec.of("generate")
                        if p["layers"]["section_prompt"] == "Summarise the proposal."][-1]
        docs = summary_call["grounding_docs"]
        assert len(docs) == 21 and all("reading" not in d for d in docs)
        assert sum(len(d["text"]) for d in docs) <= 200_000
        assert summary_call["extracted_facts"] == []


def test_many_documents_over_the_budget_are_water_filled(recorded, analyst_headers):
    case = recorded["case"]
    case.add("doc-small", "annual_report", plain(5_000, [FACTS["liquidity"]]),
             filename="small.txt")
    for i in range(11):
        case.add(f"doc-{i}", "annual_report", plain(30_000, [FACTS["financial_analysis"]], tag=chr(65 + i)),
                 filename=f"large-{i}.txt")
    _one(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        reads = {s["doc_id"]: s["read"] for s in job.sources}
        assert reads["doc-small"] == "whole"
        assert {reads[f"doc-{i}"] for i in range(11)} == {"parts"}
        record = {r["doc_id"]: r for r in extraction_step(job)["grounding"]}
        shares = {record[f"doc-{i}"]["share"] for i in range(11)}
        assert len(shares) == 1 and record["doc-small"]["share"] == 5_000


def test_an_empty_document_still_grounds_nothing(recorded, analyst_headers, captured_audit):
    recorded["case"].add("doc-empty", "annual_report", "", filename="empty.pdf")
    recorded["case"].add("doc-p", "annual_report", plain(3_000, [FACTS["liquidity"]]),
                         filename="plain.txt")
    _one(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        assert job.grounding_empty is False
        # the file that read as nothing is named, not left out (VA-14)
        empty = [s for s in job.sources if s["doc_id"] == "doc-empty"]
        assert [(s["read"], s["unread"]) for s in empty] == [
            ("none", [{"pages": "all pages", "reason": "no_text",
                       "words": "no text could be read from the file"}])]
        records = extraction_step(job)["grounding"]
        assert [r["read"] for r in records if r.get("doc_id") == "doc-empty"] == ["none"]
        assert ("Annual report (empty.pdf), all pages: no text could be read from the file"
                in _trailer(recorded))
        # a section whose only file is empty still says it drafted from nothing
        recorded["case"].docs[:] = [d for d in recorded["case"].docs if d["id"] == "doc-empty"]
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        assert job.grounding_empty is True
        assert [s["read"] for s in job.sources] == ["none"]


def test_a_document_with_no_pages_is_cited_by_passage(recorded, analyst_headers):
    text = plain(60_000, [FACTS["financial_analysis"]])
    recorded["case"].add("doc-txt", "annual_report", text, filename="notes.txt")
    _one(recorded, grounding_budget_chars=20_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        facts = [f for j in jobs_of(run["id"], "reading") for f in j.facts]
        assert facts and all(f.get("passage") for f in facts) and not any(
            f.get("page") for f in facts)
        src = job_of(run["id"], "financial_analysis").sources[0]
        assert src["kind"] == "passages" and src["locator"].startswith("passage")
        assert src["pages_read"] == f"all {len(text)} characters"
        assert all(p["label"].startswith("passage") for p in src["passages"])


# ----------------------------------------------------- probe 4: ranking modes

def test_hybrid_ranking_down_uses_the_built_in_ranking_never_a_slice(recorded,
                                                                     analyst_headers,
                                                                     monkeypatch):
    text, page_map = report(20, 3_000, facts={14: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one(recorded, grounding_budget_chars=20_000, rag_mode="embedding")
    monkeypatch.setattr(resolver, "fetch_genai_config",
                        lambda: {"provider": "openai", "model": "x", "embed_provider": "openai"},
                        raising=False)

    def down(*_a, **_k):
        raise RuntimeError("retrieval unavailable")

    monkeypatch.setattr(resolver, "retrieve_chunks", down)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        record = extraction_step(job_of(run["id"], "financial_analysis"))["grounding"][0]
        assert record["ranker"] == "builtin"
        assert record["ranker_note"] == "embedding ranking unavailable, built-in ranking used"
        drafted = recorded["rec"].of("generate")[-1]
        assert text[:5_000] not in drafted["grounding_docs"][0]["text"]


def test_the_mock_embedder_never_ranks_a_real_document(recorded, analyst_headers,
                                                       monkeypatch):
    text, page_map = report(20, 3_000, facts={14: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one(recorded, grounding_budget_chars=20_000, rag_mode="embedding")
    asked: list = []
    monkeypatch.setattr(resolver, "retrieve_chunks",
                        lambda *a, **k: asked.append(a) or {"results": []})
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert asked == []
        record = extraction_step(job_of(run["id"], "financial_analysis"))["grounding"][0]
        assert record["ranker"] == "builtin"


def test_an_old_snapshot_plans_at_the_default_with_the_built_in_ranking(recorded,
                                                                        analyst_headers,
                                                                        monkeypatch,
                                                                        captured_audit):
    recorded["case"].add("doc-a", "annual_report", plain(150_000, [FACTS["liquidity"]]),
                         filename="a.txt")
    _one(recorded, rag_mode="keyword", rag_top_k=3)
    asked: list = []
    monkeypatch.setattr(resolver, "retrieve_chunks",
                        lambda *a, **k: asked.append(a) or {"results": []})
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        step = extraction_step(job_of(run["id"], "financial_analysis"))
        assert step["budget_chars"] == 200_000 and asked == []
        assert step["grounding"][0]["read"] == "whole"
        assert "settings_clamped" not in (_run(run["id"]).resolution or {})
        assert events(captured_audit, "run.limit_clamped", run["id"]) == []


# ------------------------------------------- probe 7: a drafting call too long

def test_a_drafting_call_too_long_halves_the_budget_and_reads_in_parts(recorded,
                                                                       analyst_headers):
    text, page_map = report(60, 3_000, facts={50: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one(recorded)
    rec = recorded["rec"]

    def picky(payload):
        if sum(len(d.get("text") or "") for d in payload["grounding_docs"]) > 150_000:
            raise ApiError(413, "prompt_too_long", "the prompt is longer than the model accepts")
        return {"content": "A synthetic draft.", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "untraceable_numbers": []}

    rec.generate_answer = picky
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        assert jobs_of(run["id"], "reading") == []  # 180,000 fits 200,000
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        assert job.status == "complete"
        assert job.grounding["budget_chars"] == 100_000 and job.grounding["halvings"] == 1
        readings = jobs_of(run["id"], "reading")
        assert readings and {j.grounding["part_chars"] for j in readings} == {100_000}
        assert {j.grounding["cause"] for j in readings} == {"prompt_too_long"}
        rejected = [t for t in job.agent_trace if t["agent"] == "prompt_rejected"]
        assert len(rejected) == 1 and rejected[0]["budget_chars"] == 200_000
        assert "knowledge_chars" in rejected[0] and "facts_sent" in rejected[0]
        # the calls the rejected claim made stay in the trace, before the wait
        agents = [t["agent"] for t in job.agent_trace]
        assert agents[:3] == ["extraction", "prompt_rejected", "extraction"]
        assert rejected[0]["call"] == "summarisation"
        steps = [t for t in job.agent_trace if t["agent"] == "extraction"]
        assert [s["budget_chars"] for s in steps] == [200_000, 100_000]
        assert "facts_sent" in steps[-1]
        assert job.tokens_in == sum(t["tokens_in"] for t in job.agent_trace)
        assert job.sources[0]["read"] == "parts"


def test_a_reading_planned_after_a_halving_keeps_the_smallest_part_size(recorded,
                                                                         analyst_headers):
    recorded["case"].add("doc-a", "annual_report", plain(19_000, [FACTS["liquidity"]]),
                         filename="a.txt")
    _one(recorded, grounding_budget_chars=20_000)

    def picky(payload):
        if sum(len(d.get("text") or "") for d in payload["grounding_docs"]) > 15_000:
            raise ApiError(413, "prompt_too_long", "the prompt is longer than the model accepts")
        return {"content": "A synthetic draft.", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "untraceable_numbers": []}

    recorded["rec"].generate_answer = picky
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        assert job.status == "complete" and job.grounding["budget_chars"] == 10_000
        # the section's budget is 10,000, but no reading part is cut below the
        # smallest part size (VB-8)
        readings = jobs_of(run["id"], "reading")
        assert readings and {j.grounding["part_chars"] for j in readings} == {G.MIN_PART_CHARS}
        assert len(readings) == G.part_count(19_000, G.MIN_PART_CHARS) == 1


def test_a_drafting_call_still_too_long_after_three_halvings_fails_in_plain_words(
        recorded, analyst_headers):
    recorded["case"].add("doc-a", "annual_report", plain(30_000, [FACTS["liquidity"]]),
                         filename="a.txt")
    _one(recorded)

    def never(payload):
        raise ApiError(413, "prompt_too_long", "the prompt is longer than the model accepts")

    recorded["rec"].generate_answer = never
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        assert job.status == "failed"
        assert job.error.startswith("the model rejected the prompt as too long even with 25000 "
                                    "characters of document text per call.")
        assert 'Lower "Document text per model call"' in job.error


# --------------------------------------------- probe 8: no reading made twice

def test_a_retry_a_reconcile_redraft_and_a_regeneration_read_nothing_again(
        recorded, analyst_headers):
    text, page_map = report(20, 3_000, facts={9: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    spec = SECTION_SPECS[0]
    recorded["case"].add("doc-note", "site_note", plain(2_000, tag="N"), filename="note.txt")
    recorded["template"] = template([section(spec[0], spec[1], spec[2], ["annual_report"], 1),
                                     section("liquidity", "Liquidity", PROMPT["liquidity"],
                                             ["site_note"], 2)],
                                    grounding_budget_chars=20_000,
                                    consistency_scope="post_generation")
    rec = recorded["rec"]

    def flag(payload):
        rec.calls.append(("reconcile", payload))
        return {"sections": [{"section_code": s["section_code"], "subject": "",
                              "consistent": False, "issues": ["figures differ"],
                              "guidance": "Align the revenue figure."}
                             for s in payload["sections"]],
                "parse_ok": True, "notes": "", "model": "mock-cam-composer-v1", "usage": {}}

    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(resolver, "genai_reconcile", flag)
    rec.generate_answer = lambda p: {"content": f"Draft {len(rec.of('generate'))}.",
                                     "model": "mock-cam-composer-v1",
                                     "usage": {"input_tokens": 1, "output_tokens": 1},
                                     "untraceable_numbers": []}
    try:
        with TestClient(orch.app) as c:
            run = start_run(c, analyst_headers, recorded)
            worker.drain()
            reads = len(rec.of("read"))
            assert reads == 4
            drafts = _generate_for(rec, "financial_analysis")
            assert len(drafts) == 2  # the draft, then the reconcile re-draft
            assert drafts[0]["grounding_docs"] == drafts[1]["grounding_docs"]
            resp = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
                          json={}, headers=analyst_headers)
            assert resp.status_code in (200, 202), resp.text
            worker.drain()
            assert len(rec.of("read")) == reads
            regen = _generate_for(rec, "financial_analysis")[-1]
            assert regen["grounding_docs"] == drafts[0]["grounding_docs"]
    finally:
        mp.undo()


# ------------------------------------------------- probe 16: traced figures

def test_source_numbers_hold_only_figures_from_the_stretches_read(recorded, analyst_headers):
    text, page_map = report(20, 3_000, facts={3: FACTS["financial_analysis"],
                                              17: "An unrelated figure of 98,765 sits here."})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one(recorded, grounding_budget_chars=20_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        drafted = recorded["rec"].of("generate")[-1]
        numbers = set(drafted["source_numbers"])
        # every page was read, so a figure on a page that was not sent is still traced
        assert numbers == extract_numbers(text) and numbers


def test_a_document_sent_as_passages_traces_only_what_was_sent(recorded, analyst_headers):
    text, page_map = report(20, 3_000, facts={17: "An unrelated figure of 98,765 sits here."})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         listed_chars=False)
    _one(recorded, grounding_budget_chars=20_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        payload = worker._section_payload(_run(run["id"]), job_of(run["id"],
                                                                  "financial_analysis"))
        assert payload["source_numbers"] == []
        assert payload["sources"][0]["read"] == "passages"
        assert payload["grounding_docs"][0]["reading"]["mode"] == "passages"


# ----------------------------------------------------- probe 19: unreadable

def test_a_file_nothing_could_be_read_from_is_named(recorded, analyst_headers):
    case = recorded["case"]
    case.add("doc-25", "annual_report", plain(4_000, [FACTS["financial_analysis"]]),
             label="FY2025", filename="ar-2025.pdf")
    case.add("doc-24", "annual_report", "", label="FY2024", filename="ar-2024-scan.pdf",
             status="no_text", no_text_reason="no_text_layer")
    case.add("doc-sl", "sanction_letter", "", filename="sanction-scan.pdf",
             status="no_text", no_text_reason="no_text_layer")
    _one(recorded, doctypes=("annual_report", "sanction_letter"))
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        unread = {s["doc_id"]: s for s in job.sources if s["read"] == "none"}
        assert set(unread) == {"doc-24", "doc-sl"}
        words = "it is a scanned image with no text, and OCR is off"
        assert unread["doc-24"]["unread"] == [{"pages": "all pages", "reason": "no_text_layer",
                                              "words": words}]
        records = extraction_step(job)["grounding"]
        assert {r["doc_id"] for r in records if r.get("read") == "none"} == {"doc-24", "doc-sl"}
        trailer = _trailer(recorded)
        assert "**Pages not read:**" in trailer
        assert ("- Financial Analysis: Annual report — FY2024 (ar-2024-scan.pdf), "
                f"all pages: {words}") in trailer
        assert "Sanction letter (sanction-scan.pdf), all pages" in trailer
        sources = _trailer(recorded, "_sources")
        assert "Annual report — FY2024 (ar-2024-scan.pdf), not read: " + words in sources


# ------------------------------------------------------ probe 22: shared quotes

def test_one_quote_serves_two_sections_and_two_values_of_one_row_both_arrive(
        recorded, analyst_headers):
    row = "Revenue was 4,210 crore in FY2025 and 3,760 crore in FY2024."
    text, page_map = report(20, 3_000, facts={12: row})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    recorded["template"] = template([
        section("financial_analysis", "Financial Analysis", PROMPT["financial_analysis"],
                ["annual_report"], 1),
        section("summary", "Executive Summary", "Summarise revenue and the facility.",
                ["annual_report"], 2)], grounding_budget_chars=20_000)

    def two_values(payload):
        reply = read_like_the_stand_in(payload)
        for code, body in reply["sections"].items():
            extra = []
            for fact in body["facts"]:
                if fact["quote"] == row:
                    fact.update(value="4,210", period="FY2025")
                    extra.append({**fact, "value": "3,760", "period": "FY2024"})
            body["facts"] += extra
        return reply

    recorded["rec"].read_answer = two_values
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        rec = recorded["rec"]
        fin = [p for p in rec.of("generate")
               if p["layers"]["section_prompt"] == PROMPT["financial_analysis"]][-1]
        summ = [p for p in rec.of("generate")
                if p["layers"]["section_prompt"] == "Summarise revenue and the facility."][-1]
        fin_values = {(f["value"], f["period"]) for f in fin["extracted_facts"] if f["quote"] == row}
        assert fin_values == {("4,210", "FY2025"), ("3,760", "FY2024")}
        assert any(f["quote"] == row for f in summ["extracted_facts"])


def test_a_reading_fact_keeps_its_page_when_the_extraction_finds_the_same_quote(
        recorded, analyst_headers):
    text, page_map = report(120, 3_000, facts={95: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    _one(recorded, grounding_budget_chars=20_000)
    rec = recorded["rec"]
    quote = FACTS["financial_analysis"][:160]
    # the extraction agent finds the sentence in the passages too, with no page
    rec.extract_facts = [{"item": "Revenue", "value": "4,210", "unit": "crore", "period": "",
                          "quote": quote, "source": "annual_report:FY2025"}]
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        drafted = _generate_for(rec, "financial_analysis")[-1]["extracted_facts"]
        checked = rec.of("materiality")[-1]["facts"]
        for facts in (drafted, checked):
            same = [f for f in facts if f["quote"] == quote]
            # one fact, the reading's, with the page it was read on (VA-01)
            assert len(same) == 1 and same[0]["page"] == 95 and same[0]["part"]
        stored = job_of(run["id"], "financial_analysis").facts
        assert [f["page"] for f in stored if f["quote"] == quote] == [95]


# -------------------------------------------------------- probe 33: offline

def test_a_reading_by_the_offline_stand_in_says_so(recorded, analyst_headers):
    text, page_map = report(20, 3_000, facts={3: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    _one(recorded, grounding_budget_chars=20_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        src = job_of(run["id"], "financial_analysis").sources[0]
        assert src["offline"] is True
        assert src["reading_line"].startswith(
            "read in full in 4 parts by the offline stand-in, not a model (pp. 1–20)")
        assert ("Annual report — FY2025 (fabrikam-ar-2025.pdf), read in full in 4 parts by "
                "the offline stand-in, not a model (pp. 1–20); passages sent: ") in _trailer(
            recorded, "_sources")


# ------------------------------------------------- probe 34: failed dependency

def test_a_failed_dependency_is_named_to_the_model_and_in_the_trailer(recorded,
                                                                      analyst_headers):
    recorded["case"].add("doc-a", "annual_report", plain(3_000), filename="a.txt")
    recorded["template"] = template([
        section("financial_analysis", "Financial Analysis", PROMPT["financial_analysis"],
                ["annual_report"], 1),
        section("exec_summary", "Executive Summary", "Summarise the proposal.", [], 2,
                depends_on=["financial_analysis"])])
    rec = recorded["rec"]

    def fails_for_financials(payload):
        if payload["layers"]["section_prompt"] == PROMPT["financial_analysis"]:
            raise RuntimeError("the model could not be reached")
        return {"content": "A summary.", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 1, "output_tokens": 1}, "untraceable_numbers": []}

    rec.generate_answer = fails_for_financials
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        summary = [p for p in rec.of("generate")
                   if p["layers"]["section_prompt"] == "Summarise the proposal."][-1]
        missing = [d for d in summary["grounding_docs"] if (d.get("reading") or {}).get(
            "mode") == "missing"]
        assert len(missing) == 1 and missing[0]["text"] == ""
        assert missing[0]["reading"]["unread"] == "it failed to draft"
        job = job_of(run["id"], "exec_summary")
        records = extraction_step(job)["grounding"]
        assert any(r.get("kind") == "section_output" and r.get("reason") == "failed"
                   for r in records)
        trailer = _trailer(recorded)
        assert "**Sections drafted without a section they use:**" in trailer
        assert ("- Executive Summary: Financial Analysis is not available "
                "(it failed to draft)") in trailer


# ------------------------------------------------- the planned RAC text

def test_the_materiality_check_gets_the_planned_rac_text(recorded, analyst_headers):
    """A parameters block longer than its share is planned like any other item,
    and the materiality check is handed the same text the draft was, not the
    whole block."""
    from cam.common.rac import render_parameters
    recorded["case"].add("doc-a", "annual_report", plain(3_000), filename="a.txt")
    spec = section("financial_analysis", "Financial Analysis", PROMPT["financial_analysis"],
                   ["annual_report"], 1)
    spec["prompt"]["payload"]["uses_rac_parameters"] = True
    recorded["template"] = template([spec], grounding_budget_chars=20_000)
    rec = recorded["rec"]
    basis = ("Placeholder basis on which acceptance is normally sought, written out at "
             "length so that the negotiated parameters run past one share. ") * 5
    checklist = [{"kind": "rac", "code": f"R{i}",
                  "statement": f"Placeholder parameter {i} at most {i}.5 times",
                  "severity": "deviation", "guidance": basis} for i in range(40)]
    checklist[0]["statement"] = "Gearing at most 2.5 times"
    block = render_parameters(checklist)
    assert len(block) > 20_000
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        with orch.SessionLocal() as db:
            row = db.get(Run, run["id"])
            resolution = copy.deepcopy(row.resolution)
            resolution["checklist"] = checklist
            row.resolution = resolution
            db.commit()
        worker.drain()
        drafted = rec.of("generate")[-1]
        rac = [d for d in drafted["grounding_docs"] if d["doctype_code"] == "rac_criteria"]
        assert len(rac) == 1 and len(rac[0]["text"]) < len(block)
        checked = rec.of("materiality")[-1]
        assert checked["rac_parameters"] == rac[0]["text"]


# ------------------------------------------------- A6: one stable prefix

def _prefix(payload: dict) -> str:
    """What a provider caches up to the end of the documents block: the
    knowledge block, then the file's own documents in the order sent."""
    own = [d for d in payload.get("grounding_docs") or []
           if not str(d.get("doctype_code", "")).startswith("external")]
    return (payload.get("knowledge_block") or "") + "\x00" + json.dumps(own, sort_keys=True)


def _block(monkeypatch, text: str):
    body = {"text": text, "sha256": sha(text), "chars": len(text), "est_tokens": len(text) // 4,
            "guides": [{"guide_id": "general", "scope": "general", "sector_code": "",
                        "name": "General guide", "version_no": 1}], "skipped": []}
    monkeypatch.setattr(resolver, "fetch_knowledge_block", lambda sectors: copy.deepcopy(body),
                        raising=False)


def test_every_call_of_a_section_shares_one_prefix(recorded, analyst_headers, monkeypatch):
    _block(monkeypatch, "Placeholder guide: read the facility terms first.\n" * 40)
    text, page_map = report(20, 3_000, facts={9: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    recorded["case"].add("doc-ts", "term_sheet", plain(2_000), filename="term-sheet.txt")
    _one(recorded, doctypes=("term_sheet", "annual_report"), grounding_budget_chars=20_000)
    rec = recorded["rec"]
    state = {"materiality": 0, "generate": 0}

    def fails_once(payload):
        rec.calls.append(("materiality", payload))
        state["materiality"] += 1
        return {"passed": state["materiality"] > 1, "omissions": ["the revenue figure"],
                "flags": [], "notes": "", "model": "mock-cam-composer-v1", "usage": {}}

    def first_claim_fails(payload):
        state["generate"] += 1
        if state["generate"] == 1:
            raise RuntimeError("the model could not be reached")
        return {"content": "A synthetic draft.", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 1, "output_tokens": 1}, "untraceable_numbers": []}

    monkeypatch.setattr(resolver, "genai_materiality", fails_once)
    rec.generate_answer = first_claim_fails
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert job_of(run["id"], "financial_analysis").status == "failed"
        resp = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
                      headers=analyst_headers)
        assert resp.status_code in (200, 202), resp.text
        worker.drain()
        resp = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
                      json={}, headers=analyst_headers)
        assert resp.status_code in (200, 202), resp.text
        worker.drain()
        calls = _extract_for(rec, "financial_analysis") + _generate_for(rec, "financial_analysis")
        # extraction and drafting of the failed claim, its retry (with the revision
        # the materiality check asked for) and the regeneration
        assert len(calls) >= 7
        assert len({_prefix(p) for p in calls}) == 1
        # the checks and their rechecks carry no documents block (A6(a), as
        # amended): they share the knowledge block's prefix only
        checks = rec.of("materiality") + rec.of("consistency")
        assert len(rec.of("materiality")) >= 3 and rec.of("consistency")
        assert all("grounding_docs" not in p for p in checks)
        assert {p["knowledge_block"] for p in checks} == {calls[0]["knowledge_block"]}
        first = calls[0]
        assert first["knowledge_block"].startswith("Placeholder guide")
        # whole documents first, then passages: the term sheet, then the report
        assert [d["doctype_code"] for d in first["grounding_docs"]] == ["term_sheet",
                                                                        "annual_report"]
        assert "reading" not in first["grounding_docs"][0]
        assert first["grounding_docs"][1]["reading"]["mode"] == "parts"


def test_the_prefix_changes_when_a_document_or_the_knowledge_block_changes(
        recorded, analyst_headers, monkeypatch):
    _block(monkeypatch, "Placeholder guide, first edition.\n" * 40)
    recorded["case"].add("doc-a", "annual_report", plain(3_000, [FACTS["liquidity"]]),
                         filename="a.txt")
    _one(recorded)
    rec = recorded["rec"]
    with TestClient(orch.app) as c:
        start_run(c, analyst_headers, recorded)
        worker.drain()
        first = _prefix(rec.of("generate")[-1])
        recorded["case"].change("doc-a", plain(3_100, [FACTS["liquidity"]]))
        start_run(c, analyst_headers, recorded)
        worker.drain()
        second = _prefix(rec.of("generate")[-1])
        _block(monkeypatch, "Placeholder guide, second edition.\n" * 40)
        start_run(c, analyst_headers, recorded)
        worker.drain()
        third = _prefix(rec.of("generate")[-1])
        assert len({first, second, third}) == 3


def test_documents_keep_the_section_order_then_the_upload_order(recorded, analyst_headers):
    case = recorded["case"]
    case.add("doc-ar25", "annual_report", plain(1_000, tag="A"), label="FY2025", filename="ar25.txt")
    case.add("doc-fm", "financial_model", plain(1_000, tag="B"), filename="model.txt")
    case.add("doc-ar24", "annual_report", plain(1_000, tag="C"), label="FY2024", filename="ar24.txt")
    _one(recorded, doctypes=("financial_model", "annual_report"))
    with TestClient(orch.app) as c:
        start_run(c, analyst_headers, recorded)
        worker.drain()
        docs = recorded["rec"].of("generate")[-1]["grounding_docs"]
        assert [d["label"] for d in docs] == ["financial_model:model.txt",
                                             "annual_report:FY2025", "annual_report:FY2024"]


def test_cache_reads_are_recorded_per_call_and_shown_for_the_run(recorded, analyst_headers):
    recorded["case"].add("doc-a", "annual_report", plain(3_000, [FACTS["liquidity"]]),
                         filename="a.txt")
    _one(recorded)
    rec = recorded["rec"]
    seen: set[str] = set()

    def cached(agent, payload, tokens_in):
        key = _prefix(payload)
        hit = key in seen
        seen.add(key)
        call = {"attempts": 1, ("cache_read_input_tokens" if hit else
                                "cache_creation_input_tokens"): 800}
        return {"model": "mock-cam-composer-v1", "call": call,
                "usage": {"input_tokens": tokens_in, "output_tokens": 10}}

    def extract(payload):
        rec.calls.append(("extraction", payload))
        return {"facts": [], "parse_ok": True, **cached("extraction", payload, 1_000)}

    rec.extract_answer = extract
    rec.generate_answer = lambda payload: {"content": "A synthetic draft.",
                                           "untraceable_numbers": [],
                                           **cached("generate", payload, 1_000)}
    rec.extract_answer = lambda payload: {"facts": [], "parse_ok": True,
                                          **cached("extraction", payload, 1_000)}
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        steps = {t["agent"]: t for t in job.agent_trace}
        assert steps["extraction"]["cache_write_tokens"] == 800
        assert steps["summarisation"]["cache_read_tokens"] == 800
        shown = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        usage = shown["usage"]
        assert usage["cache_read_tokens"] == 800 and usage["cache_write_tokens"] == 800
        assert usage["cache_share"] == round(800 / usage["tokens_in"], 4)


# ------------------------------------------------- A7: reuse across runs

def test_a_reading_is_reused_by_a_later_run_of_the_same_case(recorded, analyst_headers,
                                                             captured_audit):
    text, page_map = report(20, 3_000, facts={9: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    _one(recorded, grounding_budget_chars=20_000)
    rec = recorded["rec"]
    with TestClient(orch.app) as c:
        first = start_run(c, analyst_headers, recorded)
        worker.drain()
        reads = len(rec.of("read"))
        assert reads == 4
        second = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert len(rec.of("read")) == reads
        readings = jobs_of(second["id"], "reading")
        assert len(readings) == 4 and {j.status for j in readings} == {"complete"}
        assert {j.grounding["reused_from"]["run_id"] for j in readings} == {first["id"]}
        assert any(j.facts for j in readings)
        src = job_of(second["id"], "financial_analysis").sources[0]
        assert f"reused from run {first['id']}" in src["reading_line"]
        record = extraction_step(job_of(second["id"], "financial_analysis"))["grounding"][0]
        assert f"reused from run {first['id']}" in record["line"]
        drafted = rec.of("generate")[-1]
        assert any(f["quote"] == FACTS["financial_analysis"][:160]
                   for f in drafted["extracted_facts"])
        completed = [e for e in events(captured_audit, "run.reading_completed", second["id"])]
        assert len(completed) == 4


def test_a_reading_is_read_again_when_reuse_is_off_or_the_model_or_prompt_changed(
        recorded, analyst_headers, monkeypatch):
    text, page_map = report(20, 3_000, facts={9: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one(recorded, grounding_budget_chars=20_000)
    rec = recorded["rec"]
    with TestClient(orch.app) as c:
        start_run(c, analyst_headers, recorded)
        worker.drain()
        assert len(rec.of("read")) == 4
        _one(recorded, grounding_budget_chars=20_000, reading_reuse_enabled=False)
        start_run(c, analyst_headers, recorded)
        worker.drain()
        assert len(rec.of("read")) == 8
        _one(recorded, grounding_budget_chars=20_000)
        resolver._genai_config_cache["value"] = None
        monkeypatch.setattr(resolver, "fetch_genai_config",
                            lambda: {"provider": "mock", "model": "another-model",
                                     "embed_provider": "mock"}, raising=False)
        start_run(c, analyst_headers, recorded)
        worker.drain()
        assert len(rec.of("read")) == 12
        _one(recorded, grounding_budget_chars=40_000)  # other parts
        start_run(c, analyst_headers, recorded)
        worker.drain()
        reads = len(rec.of("read"))
        assert reads > 12
        # the same document, cut and model, under another reading prompt
        resolver._genai_config_cache["value"] = None
        monkeypatch.setattr(resolver, "fetch_genai_config",
                            lambda: {"provider": "mock", "model": "another-model",
                                     "embed_provider": "mock",
                                     "reading_prompt_version": "0123456789ab"},
                            raising=False)
        start_run(c, analyst_headers, recorded)
        worker.drain()
        assert len(rec.of("read")) > reads
        reads = len(rec.of("read"))
        start_run(c, analyst_headers, recorded)
        worker.drain()
        assert len(rec.of("read")) == reads  # the same prompt again: reused


def _down(reason: str = "connection") -> ApiError:
    return ApiError(502, "genai_upstream_error", "model endpoint failed",
                    {"attempts": 2, "reason": reason, "status": None, "code": None,
                     "request_id": None})


def test_a_later_run_reads_again_a_part_a_re_read_covered_for_one_section_only(
        recorded, analyst_headers):
    # two sections map one report; part 2 (pages 6 to 10) cannot be read in run 1
    text, page_map = report(20, 3_000, facts={7: FACTS["financial_analysis"],
                                              8: FACTS["security"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    specs = {c: (n, p) for c, n, p in SECTION_SPECS}
    recorded["template"] = template(
        [section("financial_analysis", *specs["financial_analysis"], ["annual_report"], 1),
         section("security", *specs["security"], ["annual_report"], 2)],
        grounding_budget_chars=20_000)
    down = {"on": True}

    def part_two_down(payload):
        if payload["part"] == 2 and down["on"]:
            raise _down()
        return read_like_the_stand_in(payload)

    rec = recorded["rec"]
    rec.read_answer = part_two_down
    with TestClient(orch.app) as c:
        first = start_run(c, analyst_headers, recorded)
        worker.drain()
        down["on"] = False
        resp = c.post(f"/api/runs/{first['id']}/sections/financial_analysis/regenerate",
                      json={}, headers=analyst_headers)
        assert resp.status_code in (200, 202), resp.text
        worker.drain()
        rereads = [j for j in jobs_of(first["id"], "reading")
                   if j.grounding.get("cause") == "reread"]
        assert [[s["section_code"] for s in j.grounding["sections"]] for j in rereads] == [
            ["financial_analysis"]]
        before = len(rec.of("read"))
        second = start_run(c, analyst_headers, recorded)
        worker.drain()
        # the one-section re-read is not the part's reading for both sections, so
        # part 2 is read again; the other parts are reused (VA-02, VB-1)
        assert {p["part"] for p in rec.of("read")[before:]} == {2}
        part_two = [j for j in jobs_of(second["id"], "reading") if j.grounding["part"] == 2]
        assert len(part_two) == 1 and not part_two[0].grounding.get("reused_from")
        security = job_of(second["id"], "security")
        assert not any(u["reason"] == "part_failed" for u in security.sources[0]["unread"])
        assert [f.get("page") for f in security.facts
                if f["quote"] == FACTS["security"][:160]] == [8]


def test_a_rejected_or_truncated_call_counts_the_tokens_the_provider_billed(
        recorded, analyst_headers):
    text, page_map = report(60, 3_000, facts={50: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one(recorded)
    rec = recorded["rec"]
    state = {"calls": 0}

    def truncated_once(payload):
        state["calls"] += 1
        if state["calls"] == 1:
            raise ApiError(413, "prompt_truncated", "the model's server read only part",
                           {"chars_sent": 190_000, "tokens_counted": 3_000})
        return {"content": "A synthetic draft.", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "untraceable_numbers": []}

    def reading_truncated(payload):
        if payload["part"] == 1 and not state.get("cut"):
            state["cut"] = True
            raise ApiError(413, "prompt_truncated", "the model's server read only part",
                           {"chars_sent": len(payload["text"]), "tokens_counted": 2_000})
        return read_like_the_stand_in(payload)

    rec.generate_answer = truncated_once
    rec.read_answer = reading_truncated
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        rejected = [t for t in job.agent_trace if t["agent"] == "prompt_rejected"]
        # the provider answered and billed the call: its count is kept (VB-7)
        assert rejected[0]["tokens_in"] == 3_000 and rejected[0]["token_method"] == "provider"
        assert job.tokens_in == sum(t.get("tokens_in", 0) for t in job.agent_trace)
        part_one = next(j for j in jobs_of(run["id"], "reading") if j.grounding["part"] == 1)
        cut = [t for t in part_one.agent_trace if t.get("error") == "prompt_truncated"]
        assert cut and cut[0]["tokens_in"] == 2_000 and cut[0]["token_method"] == "provider"
        usage = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()["usage"]
        assert usage["tokens_in"] >= 3_000 + 2_000


# ------------------- section 9: the memo text the memo-level calls read

NET_WORTH = "Net worth stood at 812 crore at the year end."


def _draft(chars: int, figure: str | None = None, at: int = 0) -> str:
    """A long synthetic draft of about `chars` characters, with `figure` as the
    paragraph that starts at or after character `at`."""
    para = (FILLER * 6).strip()
    paras: list[str] = []
    total, placed = 0, figure is None
    while total < chars:
        if not placed and total >= at:
            paras.append(figure)
            placed = True
        else:
            paras.append(para)
        total += len(paras[-1]) + 2
    return "\n\n".join(paras)


def _two_sections(recorded, **settings):
    spec = SECTION_SPECS[0]
    recorded["case"].add("doc-ar", "annual_report", plain(3_000, [FACTS["financial_analysis"]]),
                         filename="ar.txt")
    recorded["case"].add("doc-note", "site_note", plain(2_000, tag="N"), filename="note.txt")
    recorded["template"] = template([section(spec[0], spec[1], spec[2], ["annual_report"], 1),
                                     section("liquidity", "Liquidity", PROMPT["liquidity"],
                                             ["site_note"], 2)], **settings)


def _long_drafts(rec, chars: int, at: int):
    """The financial analysis draft holds the net worth figure past `at`; the
    liquidity draft is filler of the same length."""
    drafts = {PROMPT["financial_analysis"]: _draft(chars, NET_WORTH, at),
              PROMPT["liquidity"]: _draft(chars)}
    rec.generate_answer = lambda p: {
        "content": drafts[p["layers"]["section_prompt"]], "model": "mock-cam-composer-v1",
        "usage": {"input_tokens": 1, "output_tokens": 1}, "untraceable_numbers": []}
    rec.extract_facts = [{"item": "Net worth", "value": "812", "unit": "crore",
                          "period": "FY2025", "source_label": "ar.txt", "quote": NET_WORTH}]
    return drafts


def test_the_reconcile_reads_each_section_whole_when_the_memo_fits(recorded, analyst_headers):
    """A figure past character 6,000 of a section was never reconciled (section 9):
    with the memo inside the budget, every section goes whole."""
    _two_sections(recorded, consistency_scope="post_generation")
    rec = recorded["rec"]
    drafts = _long_drafts(rec, 10_000, 8_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        sent = rec.of("reconcile")[-1]["sections"]
        assert {s["content"] for s in sent} == set(drafts.values())
        reconcile = next(j for j in jobs_of(run["id"]) if j.kind == "reconcile")
        assert "grounding" not in reconcile.agent_trace[0]


def test_the_reconcile_sends_the_relevant_paragraphs_of_a_memo_over_the_budget(
        recorded, analyst_headers):
    _two_sections(recorded, consistency_scope="post_generation", grounding_budget_chars=20_000)
    rec = recorded["rec"]
    drafts = _long_drafts(rec, 15_000, 12_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        sent = {s["section_code"]: s["content"] for s in rec.of("reconcile")[-1]["sections"]}
        fin = drafts[PROMPT["financial_analysis"]]
        # the paragraph the memo's facts name, from past character 12,000
        assert NET_WORTH in sent["financial_analysis"]
        assert fin.index(NET_WORTH) > 12_000
        # never the opening characters, and the whole within the budget
        assert not sent["financial_analysis"].startswith(fin[:10_000])
        assert sum(len(t) for t in sent.values()) <= 20_000 + 2_000
        reconcile = next(j for j in jobs_of(run["id"]) if j.kind == "reconcile")
        records = reconcile.agent_trace[0]["grounding"]
        assert {r["section_code"] for r in records} == {"financial_analysis", "liquidity"}
        assert {r["read"] for r in records} == {"passages"}
        assert all(r["chars"] > r["sent_chars"] for r in records)


def _with_checklist(monkeypatch, rec) -> list[dict]:
    monkeypatch.setattr(resolver, "fetch_checklist", lambda country, products, industry: {
        "policy_items": [{"code": "nw", "requirement": "Net worth must be positive",
                          "metric": "Net worth", "operator": "gte", "threshold": "0",
                          "unit": "crore", "severity": "breach", "source": "generic",
                          "source_key": "generic", "policy_name": "Group policy",
                          "guidance": "", "category": "financial", "evidence_doc_types": []}],
        "master_versions": {"policy": {"generic": 1}}, "empty": False})
    seen: list[dict] = []

    def deviations(payload):
        seen.append(copy.deepcopy(payload))
        rec.calls.append(("deviations", payload))
        return {"findings": [{"ref": i["ref"], "status": "compliant", "observed": "812 crore",
                              "rationale": "positive"} for i in payload["checklist"]],
                "notes": "1 assessed", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 5, "output_tokens": 3}}

    monkeypatch.setattr(resolver, "genai_deviations", deviations)
    return seen


def test_the_assessment_reads_the_paragraphs_its_checklist_names(recorded, analyst_headers,
                                                                 monkeypatch):
    _two_sections(recorded, grounding_budget_chars=20_000)
    rec = recorded["rec"]
    drafts = _long_drafts(rec, 15_000, 12_000)
    seen = _with_checklist(monkeypatch, rec)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert seen, "the deviation pass did not run"
        sent = {s["section_code"]: s["content"] for s in seen[-1]["sections"]}
        fin = drafts[PROMPT["financial_analysis"]]
        assert NET_WORTH in sent["financial_analysis"]
        assert not sent["financial_analysis"].startswith(fin[:10_000])
        deviation = next(j for j in jobs_of(run["id"]) if j.kind == "deviation")
        entry = deviation.agent_trace[0]
        assert {r["read"] for r in entry["grounding"]} == {"passages"}
        assert "facts_left_out" not in entry


def test_the_assessment_says_how_many_facts_its_limit_left_out(recorded, analyst_headers,
                                                               monkeypatch):
    _two_sections(recorded, grounding_max_facts=20)
    rec = recorded["rec"]
    _long_drafts(rec, 3_000, 1_000)
    rec.extract_facts = [{"item": f"Placeholder line {i}", "value": str(i), "unit": "",
                          "period": "FY2025", "source_label": "ar.txt",
                          "quote": f"Placeholder line {i} was {i}."} for i in range(18)] + [
        {"item": "Net worth", "value": "812", "unit": "crore", "period": "FY2025",
         "source_label": "ar.txt", "quote": NET_WORTH}]
    seen = _with_checklist(monkeypatch, rec)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        pooled = sum(len(j.facts or []) for j in jobs_of(run["id"], "initial"))
        assert pooled > 20
        payload = seen[-1]
        assert len(payload["facts"]) == 20
        # the fact the checklist names is sent first, whatever its place
        assert payload["facts"][0]["item"] == "Net worth"
        deviation = next(j for j in jobs_of(run["id"]) if j.kind == "deviation")
        entry = deviation.agent_trace[0]
        assert entry["facts_left_out"] == pooled - 20
        # the memo fits the budget: nothing is cut, so nothing is recorded
        assert "grounding" not in entry
        assert {s["content"] for s in payload["sections"]} == {
            j.content for j in jobs_of(run["id"], "initial")}
