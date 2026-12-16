"""The reading pass (D-19, spec section 3): a document too long for a section's
calls is read in full first, part by part, by reading jobs queued like section
jobs; every section that uses it then gets the facts taken from every part.

All through the recording double of tests/grounding_support.py: synthetic text,
no model call."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.common.errors import ApiError
from cam.services.orchestration import analytics, auditcheck, worker
from cam.services.orchestration.models import Run, SectionJob
from tests.conftest import make_service_headers
from tests.grounding_support import (FACTS, FILLER, SECTION_SPECS, events, extraction_step,
                                     five_sections, job_of, jobs_of, plain, recorded,
                                     report, section, sha, start_run, template)

__all__ = ["recorded"]  # the fixture, imported for pytest

BUDGET = 20_000
PAGES = {"financial_analysis": 3, "security": 7, "management": 11, "liquidity": 15,
         "key_risks": 19}


def _annual_report(case, pages=20, page_chars=3_000, doc_id="doc-ar", **kw):
    text, page_map = report(pages, page_chars,
                            facts={PAGES[c]: FACTS[c] for c in FACTS if PAGES[c] <= pages})
    case.add(doc_id, "annual_report", text, page_map, label="FY2025",
             filename="fabrikam-ar-2025.pdf", **kw)
    return text, page_map


def _upstream(reason: str, status: int | None = None) -> ApiError:
    return ApiError(502, "genai_upstream_error", "model endpoint failed",
                    {"attempts": 2, "reason": reason, "status": status, "code": None,
                     "request_id": None})


def _settle(run_id: str):
    with orch.SessionLocal() as db:
        run = db.get(Run, run_id)
        db.expunge(run)
    return run


# ------------------------------------------------------------------ run start

def test_run_start_plans_one_reading_set_per_long_document(recorded, analyst_headers,
                                                           captured_audit):
    text, _ = _annual_report(recorded["case"])
    recorded["template"] = template(five_sections(), grounding_budget_chars=BUDGET)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        readings = jobs_of(run["id"], "reading")
        assert len(readings) == G.part_count(len(text), BUDGET) == 4
        assert {j.order_no for j in readings} == {-1}
        assert {j.section_code for j in readings} == {"_reading"}
        assert sorted(j.grounding["part"] for j in readings) == [1, 2, 3, 4]
        first = next(j for j in readings if j.grounding["part"] == 1)
        assert first.name == "Reading: Annual report — FY2025 (fabrikam-ar-2025.pdf), part 1 of 4"
        g = first.grounding
        assert g["doc_sha256"] == sha(text) and g["text_chars"] == len(text)
        assert g["cause"] == "run_start" and g["part_chars"] == BUDGET
        assert [s["section_code"] for s in g["sections"]] == [c for c, _n, _p in SECTION_SPECS]
        # the focus is the section's subject, never its instruction wording
        fin = g["sections"][0]
        assert "revenue" in fin["focus"].split() and "analyse" not in fin["focus"].split()
        assert len({j.grounding["set_id"] for j in readings}) == 1
        for code in FACTS:
            assert set(job_of(run["id"], code).grounding["waits_for"]) == {j.id for j in readings}
        planned = events(captured_audit, "run.reading_planned", run["id"])
        assert len(planned) == 1
        detail = planned[0]["detail"]
        assert detail["cause"] == "run_start" and detail["parts"] == 4
        assert sorted(detail["job_ids"]) == sorted(j.id for j in readings)
        assert set(detail["waiting_job_ids"]) == {job_of(run["id"], c).id for c in FACTS}
        # the run page lists the readings apart from the memo's sections
        shown = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        assert "_reading" not in {s["section_code"] for s in shown["sections"]}
        assert [r["part"] for r in shown["readings"]] == [1, 2, 3, 4]
        assert {r["status"] for r in shown["readings"]} == {"queued"}


def test_only_the_sections_that_need_a_reading_wait_for_it(recorded, analyst_headers):
    case = recorded["case"]
    note = plain(15_000, [FACTS["liquidity"]])
    case.add("doc-note", "site_note", note, filename="site-note.txt")
    case.add("doc-model", "financial_model", plain(15_000, [FACTS["financial_analysis"]]),
             filename="model.txt")
    recorded["template"] = template([
        section("liquidity", "Liquidity", SECTION_SPECS[3][2], ["site_note"], 1),
        section("financial_analysis", "Financial Analysis", SECTION_SPECS[0][2],
                ["site_note", "financial_model"], 2)], grounding_budget_chars=BUDGET)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        readings = jobs_of(run["id"], "reading")
        by_doc = {j.grounding["doc_id"]: j for j in readings}
        assert set(by_doc) == {"doc-note", "doc-model"}
        # the site note fits Liquidity's calls whole, so Liquidity does not wait,
        # but its reading names Liquidity too, for a later need
        assert [s["section_code"] for s in by_doc["doc-note"].grounding["sections"]] == [
            "liquidity", "financial_analysis"]
        assert not (job_of(run["id"], "liquidity").grounding or {}).get("waits_for")
        assert set(job_of(run["id"], "financial_analysis").grounding["waits_for"]) == {
            j.id for j in readings}
        worker.drain()
        agents = recorded["rec"].agents()
        # every reading call comes before the section that waits on it drafts
        fin_extract = [i for i, (a, p) in enumerate(recorded["rec"].calls)
                       if a == "extraction" and "revenue" in p["section_prompt"]]
        assert fin_extract and max(i for i, a in enumerate(agents) if a == "read") < fin_extract[0]
        assert _settle(run["id"]).status == "complete"
        liq = job_of(run["id"], "liquidity")
        assert [s["read"] for s in liq.sources] == ["whole"]


def test_a_document_planned_at_claim_time_makes_the_section_wait(recorded, analyst_headers,
                                                                 captured_audit):
    # the listing gave no length, so run start could not plan it
    _annual_report(recorded["case"], listed_chars=False)
    recorded["template"] = template([section("financial_analysis", "Financial Analysis",
                                             SECTION_SPECS[0][2], ["annual_report"], 1)],
                                    grounding_budget_chars=BUDGET)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        assert jobs_of(run["id"], "reading") == []
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert len(readings) == 4 and {j.grounding["cause"] for j in readings} == {"section"}
        job = job_of(run["id"], "financial_analysis")
        assert job.status == "complete" and job.grounding["waits"] == 1
        assert set(job.grounding["waits_for"]) == {j.id for j in readings}
        requeued = [e for e in events(captured_audit, "run.job_requeued", run["id"])
                    if e["detail"].get("reason") == "waiting_for_reading"]
        assert len(requeued) == 1 and requeued[0]["detail"]["job_id"] == job.id
        planned = events(captured_audit, "run.reading_planned", run["id"])
        assert planned[0]["detail"]["waiting_job_ids"] == [job.id]
        # the claim spent waiting is not a retry
        assert job.attempts == 2
        assert max(0, job.attempts - 1 - job.grounding["waits"]) == 0


# ------------------------------------------------------------ what is stored

def test_facts_are_stored_per_section_with_pages_and_never_the_text(recorded,
                                                                    analyst_headers):
    text, _ = _annual_report(recorded["case"])
    recorded["template"] = template(five_sections(), grounding_budget_chars=BUDGET)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        facts = [f for j in readings for f in j.facts]
        by_code = {f["section_code"]: f for f in facts}
        assert set(by_code) == set(FACTS)
        for code, fact in by_code.items():
            assert fact["page"] == PAGES[code] and fact["doc_id"] == "doc-ar"
            assert fact["quote"] == FACTS[code][:160] and fact["part"] >= 1
            assert fact["source"] == "annual_report:FY2025"
        for job in readings:
            stored = json.dumps({"g": job.grounding, "f": job.facts, "t": job.agent_trace})
            assert FILLER.strip()[:60] not in stored
            assert job.grounding["range"] and job.grounding["pages"]
            assert job.status == "complete" and job.grounding["calls"] >= 1
            assert job.agent_trace and {t["agent"] for t in job.agent_trace} == {"reading"}


def test_a_fact_in_the_overlap_of_two_parts_reaches_the_section_once(recorded,
                                                                     analyst_headers):
    text, page_map = report(60, 1_000)
    s2, _e2 = G.part_range(text, page_map, BUDGET, 2, G.part_count(len(text), BUDGET))
    _s1, e1 = G.part_range(text, page_map, BUDGET, 1, G.part_count(len(text), BUDGET))
    page = next(e["n"] for e in page_map if s2 <= e["char_start"] < e1 - 200)
    text, page_map = report(60, 1_000, facts={page: FACTS["financial_analysis"]})
    start = text.index(FACTS["financial_analysis"])
    parts = G.part_count(len(text), BUDGET)
    ranges = [G.part_range(text, page_map, BUDGET, k, parts) for k in (1, 2)]
    assert all(s <= start < e for s, e in ranges), "the fact must sit in both parts"
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    recorded["template"] = template([section("financial_analysis", "Financial Analysis",
                                             SECTION_SPECS[0][2], ["annual_report"], 1)],
                                    grounding_budget_chars=BUDGET)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        stored = [f for j in jobs_of(run["id"], "reading") for f in j.facts]
        assert len(stored) == 2  # each part took it
        drafted = recorded["rec"].of("generate")[-1]
        quotes = [f["quote"] for f in drafted["extracted_facts"]]
        assert quotes.count(FACTS["financial_analysis"][:160]) == 1


def test_twelve_sections_are_read_in_three_calls_per_part(recorded, analyst_headers):
    text, _ = _annual_report(recorded["case"])
    codes = [f"sec_{i:02d}" for i in range(12)]
    recorded["template"] = template(
        [section(code, f"Topic {code}", "Assess revenue and margin.", ["annual_report"], i + 1)
         for i, code in enumerate(codes)], grounding_budget_chars=BUDGET)
    assert G.sections_per_call(8192, 12) == 5
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert len(readings) == 4
        for job in readings:
            assert job.grounding["calls"] == 3
            assert [t["sections"] for t in job.agent_trace] == [5, 5, 2]
        # the same section list, in the same order, for each part: one cached prefix (A6)
        lists = {}
        for payload in recorded["rec"].of("read"):
            lists.setdefault(payload["part"], []).append(
                [s["code"] for s in payload["sections"]])
        assert len({json.dumps(v) for v in lists.values()}) == 1


# ------------------------------------------------------------------- replies

def _one_section(recorded, budget=BUDGET, code="financial_analysis"):
    spec = next(s for s in SECTION_SPECS if s[0] == code)
    recorded["template"] = template([section(code, spec[1], spec[2], ["annual_report"], 1)],
                                    grounding_budget_chars=budget)


def test_an_unparseable_reply_is_asked_once_more_then_named(recorded, analyst_headers):
    _annual_report(recorded["case"])
    recorded["template"] = template(five_sections(), grounding_budget_chars=BUDGET)

    def never_json(payload):
        return {"sections": {}, "missing_codes": [s["code"] for s in payload["sections"]],
                "facts_dropped": 0, "parse_ok": False, "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 10, "output_tokens": 5}, "offline": True}

    recorded["rec"].read_answer = never_json
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        for job in jobs_of(run["id"], "reading"):
            g = job.grounding
            # the group, then its two halves: never more calls than the cap
            assert g["calls"] == 3 <= 3 * 1 * 1 + 6
            assert {x["reason"] for x in g["gaps"]} == {"unparsed"}
            assert sorted(c for x in g["gaps"] for c in x["codes"]) == sorted(FACTS)
        fin = job_of(run["id"], "financial_analysis")
        assert fin.status == "complete"
        src = fin.sources[0]
        assert src["read"] == "parts"
        assert {u["reason"] for u in src["unread"]} == {"unparsed"}
        assert "the model's answer for this section could not be read" in {
            u["words"] for u in src["unread"]}


def test_codes_a_reply_leaves_out_are_asked_again(recorded, analyst_headers):
    _annual_report(recorded["case"])
    recorded["template"] = template(five_sections(), grounding_budget_chars=BUDGET)
    from tests.grounding_support import read_like_the_stand_in
    seen: list[list[str]] = []

    def drops_two(payload):
        codes = [s["code"] for s in payload["sections"]]
        seen.append(codes)
        reply = read_like_the_stand_in(payload)
        if len(codes) == 5:
            for code in codes[3:]:
                reply["sections"].pop(code)
            reply["missing_codes"] = codes[3:]
        return reply

    recorded["rec"].read_answer = drops_two
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        per_part = len(seen) // 4
        # the group of five, then the two it left out, in halves of one
        assert per_part == 3 and seen[1:3] == [["liquidity"], ["key_risks"]]
        assert all(not j.grounding["gaps"] for j in jobs_of(run["id"], "reading"))


def test_a_timeout_reads_the_group_again_in_halves(recorded, analyst_headers):
    _annual_report(recorded["case"])
    recorded["template"] = template(five_sections(), grounding_budget_chars=BUDGET)
    from tests.grounding_support import read_like_the_stand_in

    def slow_for_five(payload):
        if len(payload["sections"]) > 3:
            raise _upstream("timeout")
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = slow_for_five
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        for job in jobs_of(run["id"], "reading"):
            assert not job.grounding["gaps"]
            assert [t["sections"] for t in job.agent_trace] == [5, 3, 2]
            assert job.agent_trace[0]["error"] == "timeout"
        facts = {f["section_code"] for j in jobs_of(run["id"], "reading") for f in j.facts}
        assert facts == set(FACTS)


def test_more_facts_than_one_call_takes_are_read_alone_then_in_halves(recorded,
                                                                      analyst_headers):
    # 100,000 characters in parts of 60,000: a part can be halved
    many = {n: f"Revenue line {n} came to {n},210 crore in the year." for n in range(1, 41)}
    text, page_map = report(40, 2_500, facts=many)
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one_section(recorded, budget=60_000)
    calls: list[tuple[str, int, int]] = []
    from tests.grounding_support import read_like_the_stand_in

    def always_more(payload):
        reply = read_like_the_stand_in(payload)
        calls.append((payload["sections"][0]["code"], payload["max_facts_per_section"],
                      len(payload["text"])))
        for body in reply["sections"].values():
            body["more"] = True
        return reply

    recorded["rec"].read_answer = always_more
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert len(readings) == G.part_count(len(text), 60_000) == 2
        for job in readings:
            kinds = [t["task"] for t in job.agent_trace]
            assert kinds == ["first", "more", "more2", "more2"]
            assert [t.get("level", 0) for t in job.agent_trace][:2] == [0, 0]
            assert job.grounding["more_left"] == ["financial_analysis"]
            assert {x["reason"] for x in job.grounding["gaps"]} == {"more_than_limit"}
        limits = sorted({lim for _c, lim, _n in calls})
        assert limits == [12, G.solo_limit(8192)] == [12, 70]


EXTRA = [("industry", "Industry", "Describe the sector outlook and competitors."),
         ("esg", "ESG", "Assess environmental and social practices."),
         ("business", "Business Description", "Describe the products and customers."),
         ("rating", "External Rating", "Report the external rating and its outlook."),
         ("conduct", "Account Conduct", "Report account conduct and overdue history.")]


def test_follow_ups_on_a_figure_dense_part_stay_within_the_call_limit(recorded,
                                                                      analyst_headers):
    dense = ("The group reported revenue of {n}1 crore, cash and bank balances of {n}2 crore, "
             "a board of {n} directors, security cover of {n}.5 times, litigation of {n}3 "
             "crore, sector demand up {n} percent, products sold {n}4 tonnes and customers "
             "{n}5. ")
    text, page_map = report(40, 2_500, facts={p: dense.format(n=p) * 4 for p in range(1, 41)})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    sections = five_sections() + [section(c, n, p, ["annual_report"], 6 + i)
                                  for i, (c, n, p) in enumerate(EXTRA)]
    recorded["template"] = template(sections, grounding_budget_chars=60_000)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert readings
        for job in readings:
            groups = job.grounding["groups"]
            assert groups == 2
            # every group's first call comes before any follow-up, and follow-ups
            # stop at the part's call limit rather than raising it (VA-11)
            assert [t["task"] for t in job.agent_trace[:groups]] == ["first"] * groups
            assert len(job.agent_trace) <= 3 * groups + 6
            facts = {f["section_code"] for f in job.facts}
            assert {"financial_analysis", "liquidity", "management"} <= facts
        usage = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()["usage"]
        assert usage["reading_parts"] == len(readings)
        assert usage["reading_calls"] == sum(len(j.agent_trace) for j in readings)
        assert usage["reading_follow_up_calls"] == sum(
            1 for j in readings for t in j.agent_trace if t["task"] != "first")


def test_a_part_too_long_for_the_provider_is_split_down_to_the_floor(recorded,
                                                                     analyst_headers):
    text, page_map = report(40, 2_500)
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one_section(recorded, budget=60_000)
    lengths: list[int] = []
    from tests.grounding_support import read_like_the_stand_in

    def too_long_over(payload):
        lengths.append(len(payload["text"]))
        if len(payload["text"]) > 3_000:
            raise ApiError(413, "prompt_too_long", "the prompt is longer than the model accepts")
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = too_long_over
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        for job in jobs_of(run["id"], "reading"):
            g = job.grounding
            assert g["split"] >= 1
            assert {x["reason"] for x in g["gaps"]} == {"prompt_too_long"}
            # the whole part is accounted for: what was not read is named with its pages
            assert all(x.get("pages") for x in g["gaps"])
            assert all(t.get("error") == "prompt_too_long" for t in job.agent_trace)
            assert max(t["level"] for t in job.agent_trace) == G.SPLIT_LEVELS
        assert min(lengths) <= 2 * G.MIN_SPLIT_CHARS
        fin = job_of(run["id"], "financial_analysis")
        assert "it is too long for the model even when split" in {
            u["words"] for u in fin.sources[0]["unread"]}


def test_a_part_at_the_smallest_budget_is_split_when_the_provider_rejects_it(
        recorded, analyst_headers):
    text = plain(60_000, [FACTS["financial_analysis"]])
    recorded["case"].add("doc-a", "annual_report", text, filename="a.txt")
    _one_section(recorded, budget=20_000)
    from tests.grounding_support import read_like_the_stand_in

    def over_eight_thousand(payload):
        if len(payload["text"]) > 8_000:
            raise ApiError(413, "prompt_too_long", "the prompt is longer than the model accepts")
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = over_eight_thousand
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        # every part is shorter than 20,000 characters and is still split (VA-06)
        assert all(j.grounding["split"] >= 1 for j in readings)
        assert not [x for j in readings for x in j.grounding["gaps"]]
        fin = job_of(run["id"], "financial_analysis")
        assert not fin.sources[0]["unread"]
        assert any(f["quote"] == FACTS["financial_analysis"][:160] for f in fin.facts)


def test_a_part_too_short_to_split_is_not_said_to_be_split(recorded, analyst_headers):
    # six notes of 5,000 characters share a 20,000 budget: each is read in one
    # part of 5,000, which is too short to split
    for i in range(6):
        recorded["case"].add(f"doc-{i}", "annual_report", plain(5_000, tag=str(i)),
                             filename=f"note-{i}.txt")
    _one_section(recorded, budget=20_000)

    def never(payload):
        raise ApiError(413, "prompt_too_long", "the prompt is longer than the model accepts")

    recorded["rec"].read_answer = never
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert len(readings) == 6 and all(j.grounding["split"] == 0 for j in readings)
        fin = job_of(run["id"], "financial_analysis")
        words = {u["words"] for s in fin.sources for u in s["unread"]
                 if u["reason"] == "prompt_too_long"}
        # no split was made, so the words do not claim one (VA-06)
        assert words == {"it is too long for the model"}


def test_a_part_split_once_reads_every_page_when_the_halves_fit(recorded, analyst_headers):
    text, page_map = report(40, 2_500, facts={33: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one_section(recorded, budget=60_000)
    from tests.grounding_support import read_like_the_stand_in

    def too_long_over(payload):
        if len(payload["text"]) > 40_000:
            raise ApiError(413, "prompt_truncated", "the model's server read only part")
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = too_long_over
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        for job in jobs_of(run["id"], "reading"):
            assert job.grounding["split"] == 1 and not job.grounding["gaps"]
            assert job.agent_trace[0]["error"] == "prompt_truncated"
        facts = [f for j in jobs_of(run["id"], "reading") for f in j.facts]
        assert {f["page"] for f in facts} == {33}


def test_an_unrecognised_400_is_treated_once_as_too_long(recorded, analyst_headers):
    text, page_map = report(40, 2_500)
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one_section(recorded, budget=60_000)
    from tests.grounding_support import read_like_the_stand_in

    def odd_400(payload):
        if len(payload["text"]) > 40_000:
            raise _upstream("status", 400)
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = odd_400
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert len(readings) == 2
        for job in readings:
            assert job.status == "complete" and job.grounding["split"] == 1
            assert not job.grounding["gaps"]


# -------------------------------------------------------------- claims, fails

def test_a_claim_that_raises_resumes_without_repeating_an_answered_call(
        recorded, analyst_headers, captured_audit):
    _annual_report(recorded["case"])
    codes = [f"sec_{i:02d}" for i in range(7)]
    recorded["template"] = template(
        [section(code, f"Topic {code}", "Assess revenue and margin.", ["annual_report"], i + 1)
         for i, code in enumerate(codes)], grounding_budget_chars=BUDGET)
    from tests.grounding_support import read_like_the_stand_in
    state = {"failed": set()}

    def second_group_fails_once(payload):
        key = (payload["part"], payload["sections"][0]["code"])
        if payload["sections"][0]["code"] == "sec_05" and key not in state["failed"]:
            state["failed"].add(key)
            raise _upstream("connection")
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = second_group_fails_once
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        reads = recorded["rec"].of("read")
        firsts = [(p["part"], p["sections"][0]["code"]) for p in reads]
        # each part's first group answered once; its second group failed once, then answered
        assert sorted(firsts) == sorted([(k, "sec_00") for k in range(1, 5)]
                                        + [(k, "sec_05") for k in range(1, 5)] * 2)
        for job in jobs_of(run["id"], "reading"):
            assert job.status == "complete" and job.attempts == 2 and not job.grounding["gaps"]
        requeued = [e for e in events(captured_audit, "run.job_requeued", run["id"])
                    if e["detail"].get("reason") == "reading_failed"]
        assert len(requeued) == 4


def test_a_part_that_fails_every_claim_settles_failed_and_is_named(
        recorded, analyst_headers, captured_audit):
    text, page_map = _annual_report(recorded["case"])
    recorded["template"] = template(five_sections(), grounding_budget_chars=BUDGET)
    from tests.grounding_support import read_like_the_stand_in

    def part_three_down(payload):
        if payload["part"] == 3:
            raise _upstream("connection")
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = part_three_down
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        third = next(j for j in jobs_of(run["id"], "reading") if j.grounding["part"] == 3)
        assert third.status == "failed" and third.attempts == worker.MAX_SECTION_ATTEMPTS
        assert {x["reason"] for x in third.grounding["gaps"]} == {"part_failed"}
        assert {x["upstream"] for x in third.grounding["gaps"]} == {"connection"}
        requeued = [e for e in events(captured_audit, "run.job_requeued", run["id"])
                    if e["detail"].get("job_id") == third.id]
        assert len(requeued) == worker.MAX_SECTION_ATTEMPTS - 1
        failed = events(captured_audit, "run.reading_failed", run["id"])
        assert len(failed) == 1 and failed[0]["detail"]["part"] == 3
        # the sections still draft, and name part 3's pages and why
        fin = job_of(run["id"], "financial_analysis")
        assert fin.status == "complete"
        words = {u["words"] for u in fin.sources[0]["unread"]}
        assert "the model could not read this part (could not be reached)" in words
        pages = G.pages_in(page_map, len(text), *third.grounding["range"])
        assert any(G.render_pages(pages) in u["pages"] or u["pages"] for u in
                   fin.sources[0]["unread"])
        trailer = next(s["content"] for s in recorded["cams"][-1]["sections"]
                       if s["section_code"] == "_gaps")
        assert "**Pages not read:**" in trailer and "could not be reached" in trailer
        assert _settle(run["id"]).status == "complete"
        # a reading with pages not read is never said to be read in full (VA-08)
        src = fin.sources[0]
        assert src["reading_line"].startswith("read in 4 parts") and "in full" not in \
            src["reading_line"]
        assert "pages not read" in src["reading_line"]
        record = extraction_step(fin)["grounding"][0]
        assert "read in 4 parts" in record["line"] and "in full" not in record["line"]
        memo = next(s["content"] for s in recorded["cams"][-1]["sections"]
                    if s["section_code"] == "_sources")
        line = next(ln for ln in memo.splitlines() if "fabrikam-ar-2025.pdf" in ln)
        assert ", read in 4 parts" in line and "in full" not in line
        # one entry for each reason, its pages under one prefix (VA-12)
        reasons = [u["reason"] for u in src["unread"]]
        assert len(reasons) == len(set(reasons))
        prefixes = re.compile(r"\bpp?\. ")
        assert all(len(prefixes.findall(u["pages"])) <= 1 for u in src["unread"])
        pages_line = next(ln for ln in trailer.splitlines() if "could not be reached" in ln)
        assert len(prefixes.findall(pages_line)) == 1


def test_a_text_that_changed_after_planning_is_not_read(recorded, analyst_headers):
    text, _ = _annual_report(recorded["case"])
    _one_section(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        recorded["case"].change("doc-ar", text.replace("Revenue", "Turnover"))
        worker.drain()
        readings = [j for j in jobs_of(run["id"], "reading")
                    if j.grounding.get("doc_sha256") == sha(text)]
        assert readings and all(j.status == "complete" for j in readings)
        assert {x["reason"] for j in readings for x in j.grounding["gaps"]} == {"text_changed"}
        assert all(j.grounding.get("calls", 0) == 0 for j in readings)


# -------------------------------------------------------------------- cancel

def test_a_cancelled_run_reads_nothing_more(recorded, analyst_headers, captured_audit):
    _annual_report(recorded["case"])
    recorded["template"] = template(five_sections(), grounding_budget_chars=BUDGET)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        assert len(jobs_of(run["id"], "reading")) == 4
        resp = c.post(f"/api/runs/{run['id']}/cancel", headers=analyst_headers)
        assert resp.status_code in (200, 202), resp.text
        worker.drain()
        assert recorded["rec"].of("read") == []
        assert {j.status for j in jobs_of(run["id"], "reading")} == {"skipped"}
        statuses = {j.status for j in jobs_of(run["id"])}
        assert "queued" not in statuses and "running" not in statuses


def test_a_running_reading_stops_before_its_next_call_on_cancel(recorded, analyst_headers):
    _annual_report(recorded["case"])
    codes = [f"sec_{i:02d}" for i in range(7)]
    recorded["template"] = template(
        [section(code, f"Topic {code}", "Assess revenue and margin.", ["annual_report"], i + 1)
         for i, code in enumerate(codes)], grounding_budget_chars=BUDGET)
    from tests.grounding_support import read_like_the_stand_in
    holder: dict = {}

    def cancel_after_first(payload):
        reply = read_like_the_stand_in(payload)
        if "cancelled" not in holder:
            holder["cancelled"] = True
            with orch.SessionLocal() as db:
                db.get(Run, holder["run"]).status = "cancelled"
                db.commit()
        return reply

    recorded["rec"].read_answer = cancel_after_first
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        holder["run"] = run["id"]
        worker.process_next()
        first = next(j for j in jobs_of(run["id"], "reading") if j.status != "queued")
        assert first.status == "complete" and first.grounding["calls"] == 1
        assert {x["reason"] for x in first.grounding["gaps"]} == {"run_cancelled"}
        assert len(recorded["rec"].of("read")) == 1


def test_a_section_about_to_wait_on_a_cancelled_run_drafts_without_waiting(recorded,
                                                                           analyst_headers):
    _annual_report(recorded["case"], listed_chars=False)
    _one_section(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        job = job_of(run["id"], "financial_analysis")
        with orch.SessionLocal() as db:
            row = db.get(SectionJob, job.id)
            row.status, row.attempts = "running", 1
            db.get(Run, run["id"]).status = "cancelled"
            db.commit()
        result = worker._run_agent_pipeline(_settle(run["id"]), job_of(run["id"],
                                                                      "financial_analysis"),
                                            [])
        assert result["content"]
        assert jobs_of(run["id"], "reading") == []
        src = result["sources"][0]
        assert src["read"] == "passages"
        assert {u["reason"] for u in src["unread"]} <= {"no_reading", "reading_pending"}


# ------------------------------------------------------- retry, regeneration

def test_a_retry_reads_again_only_the_part_that_failed_once(recorded, analyst_headers):
    _annual_report(recorded["case"])
    _one_section(recorded)
    from tests.grounding_support import read_like_the_stand_in
    down = {"on": True}

    def part_two_down(payload):
        if payload["part"] == 2 and down["on"]:
            raise _upstream("connection")
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = part_two_down
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        assert job.status == "complete"
        before = len(recorded["rec"].of("read"))
        # an analyst retry is only allowed on a failed section: fail it by hand
        with orch.SessionLocal() as db:
            row = db.get(SectionJob, job.id)
            row.status = "failed"
            db.get(Run, run["id"]).status = "partial"
            db.commit()
        down["on"] = False
        resp = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
                      headers=analyst_headers)
        assert resp.status_code in (200, 202), resp.text
        worker.drain()
        reread = recorded["rec"].of("read")[before:]
        assert reread and {p["part"] for p in reread} == {2}
        job = job_of(run["id"], "financial_analysis")
        assert job.status == "complete" and len(job.grounding["rereads"]) == 1
        assert not job.sources[0]["unread"]
        rereads = [j for j in jobs_of(run["id"], "reading") if j.grounding["cause"] == "reread"]
        assert len(rereads) == 1 and rereads[0].grounding["part"] == 2


def test_a_regeneration_with_a_new_long_document_reads_it_and_waits(recorded,
                                                                    analyst_headers):
    case = recorded["case"]
    case.add("doc-short", "annual_report", plain(5_000, [FACTS["financial_analysis"]]),
             filename="short.txt")
    _one_section(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert jobs_of(run["id"], "reading") == []
        text, page_map = report(20, 3_000, facts={9: FACTS["financial_analysis"]})
        case.add("doc-new", "annual_report", text, page_map, label="FY2026",
                 filename="fabrikam-ar-2026.pdf")
        resp = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
                      json={}, headers=analyst_headers)
        assert resp.status_code in (200, 202), resp.text
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert readings and {j.grounding["doc_id"] for j in readings} == {"doc-new"}
        assert {j.grounding["cause"] for j in readings} == {"regeneration"}
        regen = [j for j in jobs_of(run["id"]) if j.kind == "regeneration"][-1]
        assert regen.status == "complete" and regen.grounding["waits"] == 1
        assert {s["doc_id"]: s["read"] for s in regen.sources}["doc-new"] == "parts"


def test_a_chat_reading_on_a_finished_run_does_not_settle_it(recorded, analyst_headers,
                                                             captured_audit):
    _annual_report(recorded["case"], doc_id="doc-chat")
    case = recorded["case"]
    case.add("doc-short", "annual_report", plain(5_000), filename="short.txt")
    # the chat file is tagged with a doctype no section maps
    case.docs[0]["tags"] = [{"doctype_code": "site_visit", "period_label": None,
                             "seq_order": 0}]
    _one_section(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert _settle(run["id"]).status == "complete"
        completed = len(events(captured_audit, "run.completed", run["id"]))
        resp = c.post(f"/api/runs/{run['id']}/readings", headers=make_service_headers(),
                      json={"doc_id": "doc-chat", "section_codes": [],
                            "focus": "revenue margin", "cause": "chat"})
        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["parts"] == 4 and len(body["job_ids"]) == 4
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert {j.status for j in readings} == {"complete"}
        assert {s["section_code"] for j in readings for s in j.grounding["sections"]} == {"_chat"}
        assert _settle(run["id"]).status == "complete"
        assert len(events(captured_audit, "run.completed", run["id"])) == completed
        planned = events(captured_audit, "run.reading_planned", run["id"])
        assert planned[-1]["detail"]["cause"] == "chat"
        # asked again, the same reading is returned, not a new one
        again = c.post(f"/api/runs/{run['id']}/readings", headers=make_service_headers(),
                       json={"doc_id": "doc-chat", "section_codes": [], "cause": "chat"})
        assert again.json()["set_id"] == body["set_id"]
        # a document of another case is refused
        other = c.post(f"/api/runs/{run['id']}/readings", headers=make_service_headers(),
                       json={"doc_id": "doc-elsewhere", "section_codes": []})
        assert other.status_code == 403


# ------------------------------------------------ not a section of the memo

def test_reading_jobs_are_not_sections_anywhere_a_section_is_counted(recorded,
                                                                     analyst_headers,
                                                                     auditor_headers):
    _annual_report(recorded["case"])
    _one_section(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        with orch.SessionLocal() as db:
            row = db.get(Run, run["id"])
            jobs = list(db.scalars(select(SectionJob).where(
                SectionJob.run_id == run["id"])).all())
            rows = [{"kind": j.kind, "status": j.status, "tokens_in": j.tokens_in,
                     "tokens_out": j.tokens_out, "checks": j.checks, "untraceable": []}
                    for j in jobs]
            facts = analytics.run_facts(row, rows)
            reading_tokens = sum(j.tokens_in for j in jobs if j.kind == "reading")
        assert facts["blocks"]["total"] == 1
        assert reading_tokens > 0 and facts["tokens_in"] == sum(r["tokens_in"] for r in rows)
        usage = c.get("/api/runs/usage/summary", headers=auditor_headers)
        assert usage.status_code == 200, usage.text
        # a failed reading is never "a section failed to draft"
        with orch.SessionLocal() as db:
            for j in db.scalars(select(SectionJob).where(SectionJob.run_id == run["id"],
                                                         SectionJob.kind == "reading")):
                j.status = "failed"
            db.commit()
        findings = c.get("/api/analytics/findings", headers=auditor_headers)
        if findings.status_code == 200:
            body = json.dumps(findings.json())
            assert "_reading" not in body
        evidence = c.get(f"/api/runs/{run['id']}/sections/_reading/evidence",
                         headers=analyst_headers)
        assert evidence.status_code == 404
        detail = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        assert [s["section_code"] for s in detail["sections"]] == ["financial_analysis"]
        assert len(detail["readings"]) == 4
        assert any(j["kind"] == "reading" for j in detail["jobs"])


def test_the_audit_contract_is_unchanged_and_readings_settle_by_their_own_events():
    assert auditcheck.AUDIT_CONTRACT == 2
    assert auditcheck._SETTLED["reading"] == ("run.reading_completed", "run.reading_failed")


@pytest.fixture(autouse=True)
def _a_model_whose_longest_reply_is_8192_tokens(monkeypatch):
    """These tests read a part in groups of sections, which a model with a short
    longest reply needs. A reply now runs to the model's own maximum (D-23), so
    they size the groups for such a model, as the old 8,192-token cap did."""
    from cam.services.orchestration import worker as _worker
    monkeypatch.setattr(_worker, "_READING_FALLBACK_CAP", 8192)
