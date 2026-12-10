"""A part's cache point only where a call can read it (D-19; FIX2.md, Finish,
FX2H-1 and FX2V-2, amending A6(d); Finish 2, FX2R-1).

A cache point pays for itself only when a later call reads it: a provider that
caches bills a write above its plain input rate, and a read far below it. So
the read-part request carries `cache_part`, and the worker sends true only when
the call can read the part, or a later call will:

- another queued task has the same range (a part, or a piece of one after
  halving), so a later call reads what this one writes; or
- an earlier call on the same range sent true and was not refused as too long,
  so it may have written the part and this call can read it.

A task queued on a range that a call was refused on as too long counts as a
planned call on every piece the halving makes of that range: `split_range` is
deterministic, so that task's call is refused and halved the same way. Each
reading call's trace entry records what it sent, so a resumed attempt decides
the same way.

So a part one group reads, with no follow-up or with one, is never written; a
part two groups read is written by the first call and read by the next; a part
refused whole and read in halves by two groups has each half written by the
first group's call and read by the second's. When `cache_part` is false genai
leaves out the cut at the end of the part: no Anthropic marker there, and no
cut for the offline stand-in cache, so the part is neither written nor read.
The prompt's bytes are the same either way, and so is the reading prompt's
version.

FX2R-1 replaced FX2H-1's clause that a follow-up or a retry after a first call
sent with false sends true: such a call could read nothing, and wrote a part no
later call read. The tests that pinned that clause now pin the rule above.

Through the worker and the real genai app (the offline provider and its
stand-in cache, or the Anthropic provider on a scripted transport). Synthetic
text, invented names; no model is called."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import cam.services.genai.main as genai
import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.common.errors import ApiError
from cam.common.tokens import heuristic_count
from cam.services.genai import agents, assembly, providers, reliability
from cam.services.genai.providers import GenResult
from cam.services.orchestration import worker
from tests.grounding_support import (five_sections, jobs_of, recorded, report, section,
                                     start_run, template)
from tests.test_genai_reliability import _sdk_http, anthropic_provider
from tests.test_whole_documents_fix2 import (BUDGET, Recording, _knowledge, _revenue_lines,
                                             _ten_sections, connect)

__all__ = ["recorded", "connect"]  # the fixtures, imported for pytest

THREE = ("financial_analysis", "security", "liquidity")


def _three_sections(state, *, dense: bool, cash: bool = False, codes=THREE) -> str:
    """The given sections (three by default: one group a part) over one 20-page
    synthetic report. With `dense`, every page has four revenue sentences, more
    than one call takes for the financial analysis section, so each part gets a
    follow-up; with `cash` too, four cash sentences, so the liquidity section
    gets one as well."""
    if dense:
        facts = {n: _revenue_lines(n) + (" " + _cash_lines(n) if cash else "")
                 for n in range(1, 21)}
    else:
        facts = {n: f"Revenue of unit {n} was {n * 10} crore." for n in range(1, 21, 4)}
    text, page_map = report(20, 3_000, facts=facts)
    state["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                      filename="fabrikam-ar-2025.pdf")
    state["template"] = template([s for s in five_sections() if s["section_code"] in codes],
                                 grounding_budget_chars=BUDGET)
    return text


def _cash_lines(page: int) -> str:
    """Four sentences on a page that only the liquidity section's focus shares
    a word with."""
    return " ".join(f"Cash of unit {page}.{j} stood at {page * 7 + j} crore." for j in range(4))


def _run(state, analyst_headers) -> list:
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, state)
        worker.drain()
        return sorted(jobs_of(run["id"], "reading"), key=lambda j: j.grounding["part"])


def _by_part(provider: Recording) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for call in provider.of("read_part"):
        out.setdefault(call["request"]["part"], []).append(call)
    return out


def _sent(job) -> list:
    """What each reading call of the job sent, as its trace entry records it."""
    return [t.get("cache_part") for t in job.agent_trace]


def _written(call: dict) -> int:
    return int((call.get("call") or {}).get("cache_creation_input_tokens") or 0)


def _read(call: dict) -> int:
    return int((call.get("call") or {}).get("cache_read_input_tokens") or 0)


@pytest.mark.parametrize("block", [False, True], ids=["no-knowledge-block", "knowledge-block"])
def test_a_part_one_call_reads_is_not_written_to_the_cache(recorded, connect, analyst_headers,
                                                           monkeypatch, block):
    """One group, no follow-up: each part's only call sends `cache_part` false,
    its user turn has no cache point, and the stand-in cache writes nothing for
    the part. With a knowledge block, only the block is written, once."""
    text = _three_sections(recorded, dense=False)
    if block:
        _knowledge(monkeypatch, ("# General guide\n\n## Financial Analysis\n\n- Explain how "
                                 "the order book converts to cash.\n") * 60)
    provider = Recording()
    connect(recorded, provider, ("read",))
    readings = _run(recorded, analyst_headers)
    parts = G.part_count(len(text), BUDGET)
    assert len(readings) == parts >= 3
    assert all(j.status == "complete" and not j.grounding["gaps"] for j in readings)
    calls = provider.of("read_part")
    assert len(calls) == parts
    for job in readings:
        assert [t["task"] for t in job.agent_trace] == ["first"]
        assert _sent(job) == [False]
    for call in calls:
        assert call["request"]["cache_part"] is False
        assert call["cuts"] == ()
    written = [_written(c) for c in calls]
    read = [_read(c) for c in calls]
    if not block:
        assert written == [0] * parts and read == [0] * parts
    else:
        prefix, _rest = assembly.split_knowledge(calls[0]["system"],
                                                 calls[0]["request"]["knowledge_block"])
        tokens = heuristic_count(prefix)
        # the block's own prefix is written by the first call and read by the
        # others; no part is written or read
        assert written == [tokens] + [0] * (parts - 1)
        assert read == [0] + [tokens] * (parts - 1)


def test_two_groups_on_a_part_keep_it_and_the_second_reads_it(recorded, connect,
                                                               analyst_headers):
    """Ten sections, two groups: both group calls on a part send true, the
    first writes the part and the second reads it; the follow-up, after calls
    that sent true, sends true and reads it too."""
    text, _page_map = _ten_sections(recorded)
    provider = Recording()
    connect(recorded, provider, ("read",))
    readings = _run(recorded, analyst_headers)
    parts = G.part_count(len(text), BUDGET)
    assert len(readings) == parts >= 2
    for k, calls in _by_part(provider).items():
        assert [c["request"]["cache_part"] for c in calls] == [True, True, True], k
        first, *later = calls
        assert _written(first) > 0 and _read(first) == 0
        part_tokens = heuristic_count(calls[0]["request"]["text"])
        assert all(_read(c) >= part_tokens and _written(c) == 0 for c in later)
    for job in readings:
        assert [t["task"] for t in job.agent_trace] == ["first", "first", "more"]
        assert _sent(job) == [True, True, True]


def test_a_part_one_group_reads_with_one_follow_up_is_not_written_to_the_cache(
        recorded, connect, analyst_headers):
    """The recheck's first case. One group, and a section with more facts in
    each part than one call takes: the first call plans no other call on the
    part and sends false. The follow-up is the only call after it: nothing is
    queued on the range after it and the call before it wrote nothing, so it
    sends false too. Neither call writes the part or reads it, which costs what
    no cache point costs; at b92933f the follow-up wrote it and nothing read it."""
    text = _three_sections(recorded, dense=True)
    provider = Recording()
    connect(recorded, provider, ("read",))
    readings = _run(recorded, analyst_headers)
    parts = G.part_count(len(text), BUDGET)
    assert len(readings) == parts
    for job in readings:
        assert [t["task"] for t in job.agent_trace] == ["first", "more"]
        assert _sent(job) == [False, False]
    for k, calls in _by_part(provider).items():
        assert [c["request"]["cache_part"] for c in calls] == [False, False], k
        assert all(c["cuts"] == () for c in calls)
        assert [(_written(c), _read(c)) for c in calls] == [(0, 0), (0, 0)], k


def test_a_follow_up_after_a_call_sent_with_true_sends_true_and_reads(recorded, connect,
                                                                      analyst_headers):
    """One group, and two sections with more facts in each part than one call
    takes: two follow-ups are queued on the part's range. The first call sends
    false; the first follow-up sends true, since the second is queued on the
    same range, and writes the part; the second follow-up, after a call that
    sent true, sends true and reads it."""
    text = _three_sections(recorded, dense=True, cash=True)
    provider = Recording()
    connect(recorded, provider, ("read",))
    readings = _run(recorded, analyst_headers)
    assert len(readings) == G.part_count(len(text), BUDGET)
    for job in readings:
        assert [t["task"] for t in job.agent_trace] == ["first", "more", "more"]
        assert _sent(job) == [False, True, True]
    for k, calls in _by_part(provider).items():
        first, ask, again = calls
        assert [c["request"]["cache_part"] for c in calls] == [False, True, True], k
        assert first["cuts"] == () and len(ask["cuts"]) == len(again["cuts"]) == 1
        assert (_written(first), _read(first)) == (0, 0)
        assert _written(ask) > 0 and _read(ask) == 0
        assert _written(again) == 0 and _read(again) >= heuristic_count(ask["request"]["text"])


def _garbled_first(provider_cls):
    """A provider whose first answer on each part cannot be read, so the worker
    asks again on the same range."""
    seen: dict[int, int] = {}

    class Garbling(provider_cls):
        def __getattr__(self, role):
            call = super().__getattr__(role)
            if role != "read_part":
                return call

            def answer(request, system, user):
                result = call(request, system, user)
                seen[request["part"]] = seen.get(request["part"], 0) + 1
                if seen[request["part"]] == 1:
                    return GenResult(content="not json", model=result.model,
                                     usage=result.usage, call=result.call)
                return result
            return answer
    return Garbling()


@pytest.mark.parametrize("codes, tasks, flags", [
    (("financial_analysis",), ["first", "retry"], [False, False]),
    (THREE, ["first", "retry", "retry"], [False, True, True]),
], ids=["one-section", "three-sections"])
def test_a_retry_after_a_call_sent_with_false_sends_false_when_nothing_else_is_queued(
        recorded, connect, analyst_headers, codes, tasks, flags):
    """The first call on each part comes back unreadable, and the worker asks
    again on the same range. With one section there is one retry, nothing else
    is queued on the range, and the call before it wrote nothing: it sends
    false, and the part is never written. With three sections the sections are
    asked again in two calls on the same range: the first sends true, since the
    second is queued, and writes; the second reads."""
    _three_sections(recorded, dense=False, codes=codes)
    provider = _garbled_first(Recording)
    connect(recorded, provider, ("read",))
    readings = _run(recorded, analyst_headers)
    for job in readings:
        assert [t["task"] for t in job.agent_trace] == tasks
        assert _sent(job) == flags
    for k, calls in _by_part(provider).items():
        assert [c["request"]["cache_part"] for c in calls] == flags, k
        if flags[-1] is False:
            assert all((_written(c), _read(c)) == (0, 0) for c in calls), k
        else:
            assert (_written(calls[0]), _read(calls[0])) == (0, 0)
            assert _written(calls[1]) > 0 and _read(calls[1]) == 0
            assert _written(calls[2]) == 0 and _read(calls[2]) > 0


class Refusing(Recording):
    """The offline provider, refusing as too long (413 `prompt_too_long`) any
    prompt of more than `limit` characters, as a model with a smaller window
    would. A refused call is kept too, with `refused` set."""

    def __init__(self, limit: int):
        super().__init__()
        self.limit = limit

    def __getattr__(self, role: str):
        call = super().__getattr__(role)

        def guarded(request: dict, system: str, user: str) -> GenResult:
            if len(system) + len(user) > self.limit:
                self.calls.append({"role": role, "request": dict(request), "system": str(system),
                                   "user": str(user), "refused": True, "call": {},
                                   "cuts": tuple(getattr(user, "cache_cuts", ()))})
                raise ApiError(413, reliability.PROMPT_TOO_LONG,
                               reliability.PROMPT_TOO_LONG_MESSAGE, {})
            return call(request, system, user)
        return guarded


SEVEN = five_sections() + [
    section("industry", "Industry", "Describe the sector outlook.", ["annual_report"], 6),
    section("rating", "External Rating", "Report the rating.", ["annual_report"], 7)]


def _mixed_lines(n: int) -> str:
    return " ".join(f"Revenue of unit {n}.{j} was {n * 10 + j} crore and cash was {n + j} crore; "
                    f"the Northwind charge stood at {n * 3 + j} crore." for j in range(3))


def test_a_part_refused_whole_is_written_in_halves_by_one_group_and_read_by_the_other(
        recorded, connect, analyst_headers):
    """The recheck's second case. Seven sections read in two groups, and a model
    that refuses every whole part as too long. The first group's call on a part
    is refused and halved. Its call on each half sends true, since the second
    group's task, queued on the refused part, will be halved the same way, and
    writes the half. The second group's call on the whole part is refused and
    halved as before; it sends false, since the call before it on that range was
    refused and wrote nothing. Its call on each half sends true and reads what
    the first group's wrote. At b92933f the first group's halves sent false and
    the second group's wrote them again, for no later call."""
    text, page_map = report(40, 3_000, facts={n: _mixed_lines(n) for n in range(1, 41, 7)})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    recorded["template"] = template(SEVEN, grounding_budget_chars=60_000)
    provider = Refusing(40_000)
    connect(recorded, provider, ("read",))
    readings = _run(recorded, analyst_headers)
    assert len(readings) == G.part_count(len(text), 60_000) >= 2
    for job in readings:
        assert job.status == "complete" and not job.grounding["gaps"]
        steps = [(t["task"], t["level"], t.get("error")) for t in job.agent_trace]
        assert steps == [("first", 0, "prompt_too_long"), ("first", 1, None),
                         ("first", 1, None)] * 2
        assert _sent(job) == [True, True, True, False, True, True]
        whole = job.grounding["range"]
        halves = [tuple(t["range"]) for t in job.agent_trace if t["level"] == 1]
        assert halves[:2] == halves[2:] == G.split_range(text, page_map, *whole)
    for k, calls in _by_part(provider).items():
        answered = [c for c in calls if not c.get("refused")]
        groups = [len(c["request"]["sections"]) for c in answered]
        assert groups == [5, 5, 2, 2], k
        first, second = answered[:2], answered[2:]
        assert all(c["request"]["cache_part"] is True for c in answered)
        assert all(_written(c) > 0 and _read(c) == 0 for c in first), k
        for mine, theirs in zip(first, second):
            assert theirs["request"]["text"] == mine["request"]["text"]
            assert _written(theirs) == 0 and _read(theirs) == _written(mine), k
        refused = [c for c in calls if c.get("refused")]
        assert [c["request"]["cache_part"] for c in refused] == [True, False], k


def test_a_resumed_attempt_decides_from_the_trace(recorded, connect, analyst_headers):
    """The second follow-up on part 1 fails once and the reading job is claimed
    again. The resumed attempt starts from the trace it checkpointed, in which
    the first follow-up on the range sent true: so it sends true again and reads
    the part, as the attempt that failed would have. Every part's trace then
    records what an attempt that never failed records."""
    text = _three_sections(recorded, dense=True, cash=True)
    failed: list[dict] = []

    def second_follow_up_fails_once(request: dict) -> None:
        if (request["part"] == 1 and [s["code"] for s in request["sections"]] == ["liquidity"]
                and not failed):
            failed.append(dict(request))
            raise ApiError(502, "genai_upstream_error", "model endpoint failed",
                           {"attempts": 2, "reason": "connection", "status": None,
                            "code": None, "request_id": None})

    provider = Recording(faults={"read_part": second_follow_up_fails_once})
    connect(recorded, provider, ("read",))
    readings = _run(recorded, analyst_headers)
    assert len(readings) == G.part_count(len(text), BUDGET) and failed
    assert failed[0]["cache_part"] is True
    for job in readings:
        assert job.status == "complete" and not job.grounding["gaps"]
        assert [t["task"] for t in job.agent_trace] == ["first", "more", "more"]
        assert _sent(job) == [False, True, True]
        assert job.attempts == (2 if job.grounding["part"] == 1 else 1)
    one = _by_part(provider)[1]
    # the first call, the first follow-up, the failed second one, and the
    # second follow-up asked again by the resumed attempt
    assert [c["request"]["cache_part"] for c in one] == [False, True, True, True]
    resumed = one[-1]
    assert _written(resumed) == 0 and _read(resumed) >= heuristic_count(one[1]["request"]["text"])


def test_the_worker_rule_for_a_range():
    """`cache_part` is true only when the call can read the part (an earlier
    call on the range kept it and was not refused) or a later call will (a task
    is queued on the range, or on a range refused as too long that halves down
    to it)."""
    rule = worker._cache_part

    def halves(a: int, b: int) -> list[tuple[int, int]]:
        mid = (a + b) // 2
        return [(a, mid), (mid - 5, b)]

    def call(rng, sent, error=None):
        entry = {"agent": "reading", "range": list(rng), "task": "first", "cache_part": sent}
        if error:
            entry["error"] = error
        return entry

    whole = {"start": 0, "end": 100, "codes": ["a"]}
    other_range = {"start": 100, "end": 200, "codes": ["a"]}
    # nothing read yet, nothing else planned on this range
    assert rule([], [other_range], 0, 100, halves=halves) is False
    # another group planned on the same range
    assert rule([], [dict(whole, codes=["b"])], 0, 100, halves=halves) is True
    # an earlier call on the range: what it sent decides
    assert rule([call((0, 100), False)], [], 0, 100, halves=halves) is False
    assert rule([call((0, 100), True)], [], 0, 100, halves=halves) is True
    # a call from before the trace recorded it counts as one that sent false
    assert rule([{"agent": "reading", "range": [0, 100], "task": "first"}], [], 0, 100,
                halves=halves) is False
    # a call refused as too long wrote nothing, whatever it sent
    assert rule([call((0, 100), True, "prompt_too_long")], [], 0, 100, halves=halves) is False
    # a call on another range does not count
    assert rule([call((100, 200), True)], [], 0, 100, halves=halves) is False
    # a task queued on a refused range is a planned call on each of its halves,
    # and on theirs where a half was refused too; not on an unrefused range's
    refused = [call((0, 100), True, "prompt_too_long")]
    assert rule(refused, [whole], 0, 50, halves=halves) is True
    assert rule(refused, [whole], 45, 100, halves=halves) is True
    assert rule(refused, [whole], 0, 25, halves=halves) is False
    assert rule(refused + [call((0, 50), True, "prompt_too_long")], [whole], 0, 25,
                halves=halves) is True
    assert rule([], [whole], 0, 50, halves=halves) is False
    # without the halving, a refused range plans nothing beyond itself
    assert rule(refused, [whole], 0, 50) is False


# ------------------------------------------------------------- genai's side

def _part_body(cache_part: bool | None, block: str = "") -> dict:
    text, marks = "", []
    for n in range(1, 41):
        marks.append({"kind": "page", "n": n, "label": "", "offset": len(text)})
        text += (f"Page {n}. Example Fabrikam Holdings revenue in segment {n} was "
                 f"{n * 11}.5 crore and its net debt was {n * 3} crore.\n")
    body = {"doctype_code": "annual_report", "label": "annual_report:FY2025", "part": 1,
            "parts": 3, "text": text, "marks": marks,
            "sections": [{"code": "fin", "name": "Financial Analysis", "focus": "revenue"}],
            "max_facts_per_section": 12, "knowledge_block": block}
    if cache_part is not None:
        body["cache_part"] = cache_part
    return body


class _Recorder:
    offline = False

    def __init__(self):
        self.calls: list[tuple[dict, str, str]] = []

    def __getattr__(self, role: str):
        if role.startswith("_"):
            raise AttributeError(role)

        def answer(request: dict, system: str, user: str) -> GenResult:
            self.calls.append((request, system, user))
            return GenResult(content=json.dumps({"sections": {}}), model="recorder", usage={})
        return answer


@pytest.fixture
def genai_client(monkeypatch):
    provider = _Recorder()
    monkeypatch.setattr(genai, "_provider", provider)
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    with TestClient(genai.app) as c:
        yield c, provider


BLOCK = ("# General guide\n\n## Financial Analysis\n\n- Explain how the order book converts "
         "to cash.\n- Say what the covenant headroom is, and against what.")


def test_the_anthropic_marker_is_at_the_end_of_the_part_exactly_when_cache_part_is_true(
        monkeypatch, genai_client, service_headers):
    client, recorder = genai_client
    answers = []
    for flag in (True, False, None):
        r = client.post("/api/genai/read-part", json=_part_body(flag, BLOCK),
                        headers=service_headers)
        assert r.status_code == 200, r.text
        answers.append(r.json())
    marked, bare, default = recorder.calls
    # the same bytes either way, and the same reading prompt version
    assert str(marked[2]) == str(bare[2]) == str(default[2])
    assert marked[1] == bare[1]
    assert len({a["prompt_version"] for a in answers}) == 1
    assert answers[0]["prompt_version"] == agents.reading_prompt_version()
    assert len(marked[2].cache_cuts) == 1 and bare[2].cache_cuts == ()
    assert default[2].cache_cuts == marked[2].cache_cuts
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return _sdk_http().Response(200, headers={"request-id": "req_1"}, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "reported-x",
            "stop_reason": "end_turn", "stop_sequence": None,
            "content": [{"type": "text", "text": "{\"sections\": {}}"}],
            "usage": {"input_tokens": 9, "output_tokens": 4}})

    prov = anthropic_provider(monkeypatch, handler)
    for request, system, user in (marked, bare):
        prov.read_part(request, system, user)
    with_point, without = seen
    marker = {"type": "ephemeral"}

    def markers(sent):
        content = sent["messages"][0]["content"]
        blocks = content if isinstance(content, list) else []
        return (sum("cache_control" in b for b in sent["system"])
                + sum("cache_control" in b for b in blocks))

    part, rest = with_point["messages"][0]["content"]
    assert part["cache_control"] == marker and part["text"].endswith("</document>")
    assert "cache_control" not in rest
    # no marker at the end of the part: the user turn goes as one plain text
    assert without["messages"][0]["content"] == str(bare[2])
    # the knowledge block's marker stays on both
    assert with_point["system"][0]["cache_control"] == marker
    assert without["system"] == with_point["system"]
    assert markers(with_point) == 2 and markers(without) == 1
    assert max(markers(with_point), markers(without)) <= 4


@pytest.fixture
def mock(monkeypatch):
    monkeypatch.setattr(genai, "_provider", None)
    monkeypatch.setattr(genai, "_overrides", None)
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    providers.MOCK_PROMPT_CACHE.clear()
    yield
    providers.MOCK_PROMPT_CACHE.clear()


def test_the_stand_in_cache_neither_writes_nor_reads_a_part_sent_without_its_cache_point(
        mock, service_headers):
    with TestClient(genai.app) as client:
        def call(flag):
            r = client.post("/api/genai/read-part", json=_part_body(flag),
                            headers=service_headers)
            assert r.status_code == 200, r.text
            return r.json().get("call") or {}

        assert call(False) == {}
        assert call(False) == {}
        written = call(True)
        assert written.get("cache_creation_input_tokens", 0) > 0
        assert "cache_read_input_tokens" not in written
        # once written, a later call that keeps the part reads it
        assert call(True).get("cache_read_input_tokens", 0) > 0
        # a call that does not keep it reads nothing and writes nothing
        assert call(False) == {}


@pytest.fixture(autouse=True)
def _a_model_whose_longest_reply_is_8192_tokens(monkeypatch):
    """These tests read a part in groups of sections, which a model with a short
    longest reply needs. A reply now runs to the model's own maximum (D-23), so
    they size the groups for such a model, as the old 8,192-token cap did."""
    from cam.services.orchestration import worker as _worker
    monkeypatch.setattr(_worker, "_READING_FALLBACK_CAP", 8192)
