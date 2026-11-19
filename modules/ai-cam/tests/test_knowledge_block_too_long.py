"""A knowledge block that alone fills the model's window (D-19 with D-15 and
D-18, SEAM-4).

The block has no cap, and accepted suggestions grow it. When a reading call is
still refused as too long at its smallest piece and the block is more than
half of that prompt, splitting the part further cannot help. The reading job
stops at once and names the rest of its part as not read, with words that
name the guides, their size in characters, and say an admin should shorten
them. The run's other reading jobs, which send the same block, then make no
call. A section still refused at its smallest budget fails with the same
words, and never advises a setting that cannot help. A block that is large
but not most of the prompt is split and halved as before.

Through the recording double of tests/grounding_support.py: synthetic text,
invented names, no model call."""
from __future__ import annotations

import copy

from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.common.errors import ApiError
from cam.services.orchestration import resolver, worker
from tests.grounding_support import (FACTS, SECTION_SPECS, job_of, jobs_of,
                                     read_like_the_stand_in, recorded, report, section, sha,
                                     start_run, template)
from tests.test_whole_documents_fix2 import connect

__all__ = ["recorded", "connect"]  # the fixtures, imported for pytest

BIG = "# General guide\n\n## Financial Analysis\n\n" + (
    "- In Financial Analysis, analysts add points the first draft leaves out.\n" * 1_800)
WINDOW = 120_000      # the scripted model takes prompts up to this many characters
SHORTEN = "An admin should shorten them in the knowledge base"


def _block(monkeypatch, text: str, names=("General guide",)):
    body = {"text": text, "sha256": sha(text), "chars": len(text), "est_tokens": len(text) // 4,
            "guides": [{"guide_id": f"g{i}", "scope": "general", "sector_code": "",
                        "name": name, "version_no": 9} for i, name in enumerate(names)],
            "skipped": []}
    monkeypatch.setattr(resolver, "fetch_knowledge_block", lambda sectors: copy.deepcopy(body),
                        raising=False)


def _too_long() -> ApiError:
    return ApiError(413, "prompt_too_long", "the prompt is longer than the model accepts",
                    {"attempts": 1, "reason": "status", "status": 400,
                     "code": "prompt_too_long", "request_id": None})


def _sent(payload: dict) -> int:
    """What the scripted model counts: the block and the document text."""
    docs = sum(len(d.get("text") or "") for d in payload.get("grounding_docs") or [])
    return len(payload.get("knowledge_block") or "") + len(payload.get("text") or "") + docs


def _window(rec, limit: int):
    """Every call the worker makes is refused as too long past `limit`."""
    def reading(payload):
        if _sent(payload) > limit:
            raise _too_long()
        return read_like_the_stand_in(payload)

    def drafting(agent, answer):
        def call(payload):
            rec.calls.append((agent, payload))
            if _sent(payload) > limit:
                raise _too_long()
            return answer(payload)
        return call

    rec.read_answer = reading
    return drafting


def _one_section(recorded, budget: int):
    spec = next(s for s in SECTION_SPECS if s[0] == "financial_analysis")
    recorded["template"] = template([section("financial_analysis", spec[1], spec[2],
                                             ["annual_report"], 1)],
                                    grounding_budget_chars=budget)


def _report(recorded, pages=30):
    text, page_map = report(pages, 3_000, facts={7: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    return text


def test_a_block_that_fills_the_window_stops_the_reading_and_names_the_guides(
        recorded, analyst_headers, monkeypatch):
    _block(monkeypatch, BIG, names=("General guide", "Steel sector guide"))
    text = _report(recorded)
    _one_section(recorded, 40_000)
    rec = recorded["rec"]
    drafting = _window(rec, WINDOW)
    monkeypatch.setattr(resolver, "genai_extract", drafting("extraction", lambda p: {
        "facts": [], "parse_ok": True, "model": "mock-cam-composer-v1",
        "usage": {"input_tokens": 1, "output_tokens": 1}}))
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = sorted(jobs_of(run["id"], "reading"), key=lambda j: j.grounding["part"])
        job = job_of(run["id"], "financial_analysis")
        shown = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
    assert len(BIG) > WINDOW
    parts = G.part_count(len(text), 40_000)
    assert len(readings) == parts == 3
    words = (f"the knowledge-base guides sent with every model call (General guide, "
             f"Steel sector guide) hold {len(BIG)} characters")
    # the first part is split down to its smallest piece, one call a level,
    # then the reading stops at once
    first = readings[0]
    levels = [t["level"] for t in first.agent_trace]
    assert levels == list(range(len(levels))) and 2 <= len(levels) <= G.SPLIT_LEVELS + 1
    assert all(t.get("error") == "prompt_too_long" for t in first.agent_trace)
    # the run's other readings send the same block and make no call at all
    assert [len(j.agent_trace) for j in readings[1:]] == [0] * (parts - 1)
    assert len(rec.of("read")) == len(levels)
    for j in readings:
        g = j.grounding
        assert j.status == "complete"
        assert {x["reason"] for x in g["gaps"]} == {"knowledge_too_long"}
        assert all(x.get("pages") for x in g["gaps"])
        # every stretch of the part is named as not read
        assert G._subtract([tuple(g["range"])],
                           G.union([(x["start"], x["end"]) for x in g["gaps"]])) == []
    rows = shown.get("readings") or []
    assert len(rows) == parts
    for row in rows:
        assert row["gaps"] and all(gap["reason"] == "knowledge_too_long" for gap in row["gaps"])
        assert all(gap["words"].startswith(words) and SHORTEN in gap["words"]
                   for gap in row["gaps"])
    # the section still halves its budget, then fails in words that name the
    # guides and advise no setting
    extractions = rec.of("extraction")
    assert len(extractions) == 1 + worker.MAX_BUDGET_HALVINGS
    assert job.status == "failed"
    assert job.error.startswith("the model rejected the prompt as too long even with 5000 "
                                "characters of document text per call.")
    assert words[0].upper() + words[1:] in job.error and SHORTEN in job.error
    assert "Lower" not in job.error and "Settings" not in job.error
    assert shown["status"] == "failed"


def test_a_large_block_that_is_not_most_of_the_prompt_is_split_as_before(
        recorded, analyst_headers, monkeypatch):
    block = "Placeholder guide: read the facility terms first.\n" * 600   # 30,000 characters
    _block(monkeypatch, block)
    _report(recorded)
    _one_section(recorded, 40_000)
    rec = recorded["rec"]
    _window(rec, 55_000)   # a whole part and the block are refused; half a part fits
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        job = job_of(run["id"], "financial_analysis")
    assert len(block) == 30_000
    # each part is refused whole, then read in halves: nothing is left unread
    for j in readings:
        assert j.grounding["split"] >= 1 and not j.grounding["gaps"]
        assert [t.get("error") for t in j.agent_trace][0] == "prompt_too_long"
    assert job.status == "complete" and not job.sources[0]["unread"]


def test_a_small_block_at_the_smallest_piece_keeps_todays_reason_and_calls(
        recorded, analyst_headers, monkeypatch):
    """A piece refused at its smallest size while the block is a small part of
    the prompt is named "too long for the model even when split", and every
    piece of the part is still tried, as with no block at all."""
    seen: dict[str, int] = {}
    _report(recorded)
    _one_section(recorded, 40_000)
    for name, block in (("none", ""), ("small", "Placeholder guide line.\n" * 80)):
        if block:
            _block(monkeypatch, block)
        recorded["rec"].calls.clear()
        rec = recorded["rec"]

        def reading(payload):
            if len(payload.get("text") or "") > 3_000:
                raise _too_long()
            return read_like_the_stand_in(payload)

        rec.read_answer = reading
        with TestClient(orch.app) as c:
            run = start_run(c, analyst_headers, recorded)
            worker.drain()
            readings = jobs_of(run["id"], "reading")
        seen[name] = len(rec.of("read"))
        reasons = {x["reason"] for j in readings for x in j.grounding["gaps"]}
        assert reasons == {"prompt_too_long"}, (name, reasons)
    assert seen["small"] == seen["none"] > 3 * (G.SPLIT_LEVELS + 1)


def test_a_large_block_that_is_not_most_of_the_prompt_still_halves_the_budget(
        recorded, analyst_headers, monkeypatch):
    block = "Placeholder guide: read the facility terms first.\n" * 600
    _block(monkeypatch, block)
    text, page_map = report(60, 3_000, facts={50: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    _one_section(recorded, 200_000)
    rec = recorded["rec"]

    def picky(payload):
        if sum(len(d.get("text") or "") for d in payload["grounding_docs"]) > 150_000:
            raise _too_long()
        return {"content": "A synthetic draft.", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "untraceable_numbers": []}

    rec.generate_answer = picky
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert job.status == "complete"
    assert job.grounding["budget_chars"] == 100_000 and job.grounding["halvings"] == 1


def test_a_section_with_a_small_block_still_too_long_names_the_budget_setting(
        recorded, analyst_headers, monkeypatch):
    _block(monkeypatch, "Placeholder guide line.\n" * 80)
    text, page_map = report(10, 3_000)   # no figures, so the reading takes no fact
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    _one_section(recorded, 200_000)

    def never(payload):
        raise _too_long()

    recorded["rec"].generate_answer = never
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert job.status == "failed"
    assert job.error.startswith("the model rejected the prompt as too long even with 25000 "
                                "characters of document text per call.")
    assert 'Lower "Document text per model call"' in job.error
    assert "knowledge-base guides sent with every model call" not in job.error
    # no fact was sent, so the facts setting is not offered as a fix
    assert "Facts per model call" not in job.error


def test_the_reason_words_name_the_guides_and_their_size():
    words = G.reason_words("knowledge_too_long", knowledge_chars=131_440,
                           guides="General guide")
    assert words == ("the knowledge-base guides sent with every model call (General guide) "
                     "hold 131440 characters, more than half of the prompt the model "
                     "refused as too long. An admin should shorten them in the knowledge base")
    assert G.reason_words("knowledge_too_long", knowledge_chars=50_000) == (
        "the knowledge-base guides sent with every model call hold 50000 characters, more "
        "than half of the prompt the model refused as too long. An admin should shorten "
        "them in the knowledge base")
    assert "knowledge_too_long" not in G.PASSABLE_REASONS


# ------------------------------------------- one measure of a refused prompt (FX2H-3)
#
# genai says how long the prompt it built was when the model refuses it as too
# long (`chars_sent`, the system and user turns), as it does for a prompt read
# only in part. The reading pass's test of the block's share and the section's
# error use that one value. A genai that does not say is measured by an
# estimate that counts its fixed reading instructions and the knowledge block's
# preamble as well as the fields the worker sent.

def _refuses_over(limit: int, seen: list):
    """A scripted Anthropic transport: a prompt whose system and user text is
    longer than `limit` characters is refused as too long; any other is
    answered with no facts."""
    import json as _json
    import re as _re

    from tests.test_genai_reliability import _sdk_http

    code = _re.compile(r"^- ([a-z_]+)[:.]", _re.M)

    def handler(request):
        sent = _json.loads(request.content)
        system = sent["system"] if isinstance(sent["system"], str) else "".join(
            b["text"] for b in sent["system"])
        content = sent["messages"][0]["content"]
        user = content if isinstance(content, str) else "".join(b["text"] for b in content)
        chars = len(system) + len(user)
        seen.append(chars)
        http = _sdk_http()
        if chars > limit:
            return http.Response(400, headers={"request-id": "req_2"}, json={
                "type": "error", "error": {"type": "invalid_request_error",
                                           "message": "prompt is too long: 250000 tokens > "
                                                      "200000 maximum"}})
        codes = code.findall(user.split("MEMO SECTIONS", 1)[-1])
        reply = ({"sections": {c: {"facts": [], "pages": [], "more": False} for c in codes}}
                 if codes else {"facts": []})
        return http.Response(200, headers={"request-id": "req_1"}, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "reported-x",
            "stop_reason": "end_turn", "stop_sequence": None,
            "content": [{"type": "text", "text": _json.dumps(reply)}],
            "usage": {"input_tokens": chars // 4, "output_tokens": 30}})
    return handler


def test_genai_says_how_long_the_prompt_it_built_was_when_it_is_refused(monkeypatch,
                                                                        service_headers):
    """Every route whose prompt can be long: the 413 a provider's refusal
    becomes carries the length of the system and user turns genai built."""
    import cam.services.genai.main as genai
    from cam.services.genai import reliability
    from tests.test_genai import GEN_BODY

    seen: list[tuple[str, str]] = []

    class Refusing:
        offline = False

        def __getattr__(self, role):
            if role.startswith("_"):
                raise AttributeError(role)

            def answer(request, system, user):
                seen.append((str(system), str(user)))
                # what a live provider raises for a prompt the model refused
                raise reliability.to_api_error(reliability.UpstreamFailure(
                    "status", status=400, code=reliability.PROMPT_TOO_LONG), 1)
            return answer

    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    monkeypatch.setattr(genai, "_provider", Refusing())
    text = "Page 1. Example Fabrikam Holdings revenue was 4,210 crore.\n" * 50
    bodies = {
        "/api/genai/read-part": {"doctype_code": "annual_report", "label": "FY2025",
                                 "part": 1, "parts": 2, "text": text,
                                 "sections": [{"code": "fin", "name": "Financial Analysis"}],
                                 "knowledge_block": "Placeholder guide line.\n" * 20},
        "/api/genai/extract": {"section_prompt": "Assess revenue.", "grounding_docs": [
            {"doctype_code": "annual_report", "label": "FY2025", "text": text}]},
        "/api/genai/generate": GEN_BODY,
        "/api/genai/edit": {"current_content": "Revenue was 4,210 crore.",
                            "instruction": "Say what the revenue was.",
                            "grounding_docs": [{"doctype_code": "annual_report",
                                                "label": "FY2025", "text": text}]},
    }
    with TestClient(genai.app) as c:
        for route, body in bodies.items():
            r = c.post(route, json=body, headers=service_headers)
            assert r.status_code == 413, (route, r.text)
            error = r.json()["error"]
            assert error["code"] == "prompt_too_long"
            system, user = seen[-1]
            assert error["details"]["chars_sent"] == len(system) + len(user), route
            # the provider's own details are kept
            assert error["details"]["attempts"] == 1
            assert error["details"]["code"] == "prompt_too_long"


def test_the_estimate_of_genai_s_own_words_is_genai_s():
    """When genai does not say, the worker adds genai's fixed reading words and
    the knowledge block's preamble to what it sent. The two sizes are genai's."""
    from cam.services.genai import agents, assembly

    request = {"doctype_code": "unknown", "label": "", "part": 1, "parts": 1, "text": "x",
               "marks": [], "sections": [{"code": "a", "name": "", "focus": ""}],
               "max_facts_per_section": 12}
    system = agents.build_read_part_system(request)
    user = agents.build_read_part_user(request)
    assert G.READING_FIXED_CHARS == len(system) + len(user) - len("x") - len("a")
    block = "Placeholder guide line.\n" * 10
    assert G.KNOWLEDGE_WRAP_CHARS == (len(assembly.system_with_knowledge(block, "S"))
                                      - len(block) - len("S"))


def test_a_genai_that_does_not_say_is_measured_with_its_own_words_counted():
    payload = {"knowledge_block": "B" * 6_000, "text": "T" * 4_000,
               "marks": [{"kind": "page", "n": 1, "label": "", "offset": 0}],
               "sections": [{"code": "financial_analysis", "name": "Financial Analysis",
                             "focus": "revenue"}], "agent_rules": None}
    sent = sum(worker._chars(payload.get(k)) for k in worker._PROMPT_FIELDS)
    older = _too_long()
    assert worker._prompt_chars(older, payload, reading=True) == (
        sent + G.READING_FIXED_CHARS + G.KNOWLEDGE_WRAP_CHARS)
    # a section's call: the block's preamble, and no reading words
    section = {"knowledge_block": "B" * 6_000, "section_prompt": "Assess.",
               "grounding_docs": [{"text": "D" * 3_000}]}
    assert worker._prompt_chars(older, section) == (
        6_000 + len("Assess.") + 3_000 + G.KNOWLEDGE_WRAP_CHARS)
    # no block, no preamble
    assert worker._prompt_chars(older, {"text": "T" * 10}, reading=True) == (
        10 + G.READING_FIXED_CHARS)
    # what genai says wins
    said = ApiError(413, "prompt_too_long", "too long", {"chars_sent": 13_012})
    assert worker._prompt_chars(said, payload, reading=True) == 13_012


def test_a_block_under_half_of_the_refused_prompt_halves_as_before_and_gives_one_cause(
        recorded, connect, analyst_headers, monkeypatch):
    """The hunt's case: a 6,000-character block, and a model that refuses any
    prompt over 9,000 characters. The prompt genai builds at the smallest piece
    is about 13,000 characters, so the block is under half of it: the reading
    is split to its smallest pieces as before, and each piece not read is named
    as too long for the model. The section's error gives the same cause and the
    same fix, and neither names the guides. Through the worker and the real
    genai app, with the Anthropic provider on a scripted transport."""
    from tests.test_genai_reliability import anthropic_provider

    guide = ("# General guide\n\n## Financial Analysis\n\n" + "- Explain how the order book "
             "converts to cash, and say what the covenant headroom is, and against what "
             "test date.\n" * 60)[:6_000]
    _block(monkeypatch, guide)
    text, page_map = report(40, 3_000, facts={n: FACTS["financial_analysis"]
                                              for n in range(1, 41, 5)})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    spec = next(s for s in SECTION_SPECS if s[0] == "financial_analysis")
    recorded["template"] = template([section("financial_analysis", spec[1], spec[2],
                                             ["annual_report"], 1)],
                                    grounding_budget_chars=60_000)
    seen: list[int] = []
    connect(recorded, anthropic_provider(monkeypatch, _refuses_over(9_000, seen)),
            ("read", "extraction"))
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        job = job_of(run["id"], "financial_analysis")
    assert len(guide) == 6_000 and seen and all(n > 9_000 for n in seen)
    # the smallest pieces' prompts, as genai built them: the block is under half
    smallest = min(seen)
    assert 2 * len(guide) < smallest
    reasons = {gap["reason"] for j in readings for gap in j.grounding["gaps"]}
    assert reasons == {"prompt_too_long"}, reasons
    # each part split to its smallest piece, as with no block at all
    for j in readings:
        assert max(t["level"] for t in j.agent_trace) == G.SPLIT_LEVELS, j.grounding["part"]
    assert job.status == "failed"
    assert SHORTEN not in job.error and "knowledge-base guides" not in job.error
    assert 'Lower "Document text per model call"' in job.error
