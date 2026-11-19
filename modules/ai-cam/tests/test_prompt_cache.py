"""One stable prefix per section (D-19, addendum A6). Every model call for a
section that needs the documents carries the knowledge block first, then the
section's documents block, then what differs by call type: the agent's
instructions, the facts and the question. So a section's extraction, drafting,
revision, retry, regeneration and chat calls send the same bytes up to the end
of the documents block, and a provider that caches a prompt's leading part
serves it from its cache. The checks carry no documents block and share the
knowledge block only (A6(a) as amended). The reading pass puts the part before
the section list, so every call on one part shares it (A6(d) as amended).
Offline throughout: spy providers, scripted transports and the mock's own
stand-in cache. Every name is invented."""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

import cam.services.genai.main as genai
from cam.common.tokens import heuristic_count
from cam.services.genai import agents, assembly, providers
from cam.services.genai.providers import GenResult
from tests.test_genai import GEN_BODY
from tests.test_genai_reliability import _sdk_http, anthropic_provider, openai

BLOCK = "# General guide\n\n## Financial Analysis\n\n- Explain how the order book converts to cash."

REPORT = "\n".join(f"Page {n}. Contoso Holdings revenue in segment {n} was {n * 11}.5 million, "
                   f"and its margin was {n % 9}.{n % 7}%." for n in range(1, 160))
TERM_SHEET = "Facility: term loan of 250 million. Tenor: five years. Margin: 2.25%."
DOCS = [{"doctype_code": "annual_report", "label": "annual_report:FY2025", "text": REPORT},
        {"doctype_code": "term_sheet", "label": "term_sheet", "text": TERM_SHEET}]
EXTERNAL = {"doctype_code": "external_news", "label": "news · Example Wire",
            "text": "Example Wire reported that Contoso opened a plant. " * 40}


class Spy:
    offline = False

    def __init__(self, reply: str = "{}"):
        self.reply = reply
        self.calls: list[tuple[str, dict, str, str]] = []

    def __getattr__(self, role: str):
        if role.startswith("_"):
            raise AttributeError(role)

        def answer(request: dict, system: str, user: str) -> GenResult:
            self.calls.append((role, request, system, user))
            return GenResult(content=self.reply, model="spy-model", usage={})
        return answer


@pytest.fixture
def spy(monkeypatch):
    provider = Spy()
    monkeypatch.setattr(genai, "_provider", provider)
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    return provider


@pytest.fixture
def client():
    with TestClient(genai.app) as c:
        yield c


def _section_calls(client, headers, docs, block=""):
    """A section's calls, as the worker makes them: extraction, the first draft,
    a revision after a check, and a chat revision attaching the same files."""
    facts = [{"source": "annual_report:FY2025", "item": "Revenue", "value": "11.5",
              "unit": "million", "quote": "segment 1 was 11.5 million", "page": 1}]
    base = {**GEN_BODY, "grounding_docs": docs, "knowledge_block": block}
    bodies = [
        ("/api/genai/extract", {"section_prompt": "Assess financial performance.",
                                "grounding_docs": docs, "knowledge_block": block}),
        ("/api/genai/generate", {**base, "extracted_facts": facts}),
        ("/api/genai/generate", {**base, "extracted_facts": facts,
                                 "feedback": {"omissions": ["covenant headroom"]}}),
        ("/api/genai/edit", {"current_content": "## Financial Analysis\nRevenue grew.",
                             "instruction": "Add the margin.", "scope": "section",
                             "grounding_docs": docs, "knowledge_block": block,
                             "facts": facts}),
    ]
    for route, body in bodies:
        r = client.post(route, json=body, headers=headers)
        assert r.status_code == 200, (route, r.text)


def _prefix(system: str, user: str) -> str:
    cuts = getattr(user, "cache_cuts", ())
    assert cuts, "a long documents block is cut for the cache"
    return system + "\x00" + user[:cuts[-1]]


@pytest.mark.parametrize("block", ["", BLOCK], ids=["no-knowledge-block", "knowledge-block"])
def test_a_sections_calls_share_one_prefix_up_to_the_end_of_the_documents(spy, client,
                                                                         service_headers,
                                                                         block):
    _section_calls(client, service_headers, DOCS, block)
    roles = [role for role, *_ in spy.calls]
    assert roles == ["extract", "generate", "generate", "edit"]
    prefixes = {_prefix(system, user) for _role, _request, system, user in spy.calls}
    assert len(prefixes) == 1
    (prefix,) = prefixes
    system = spy.calls[0][2]
    assert system == assembly.system_with_knowledge(block, assembly.MEMO_TASK_LINE)
    # the documents come first in the user turn, whole and in order, and every
    # instruction comes after them
    user = spy.calls[1][3]
    assert user.startswith(assembly.DOCUMENTS_HEADER + "\n<document doctype=\"annual_report\"")
    assert user.index("Page 159.") < user.index("YOUR INSTRUCTIONS:")
    assert user.index("YOUR INSTRUCTIONS:") < user.index("SECTION TASK:")
    assert "NO FABRICATION" in user[user.index("YOUR INSTRUCTIONS:"):]
    assert "NO FABRICATION" not in prefix
    # what differs by call type is after the prefix
    for words in ("EXTRACTION AGENT", "SECTION TASK", "FACTS EXTRACTED", "REVISION FEEDBACK",
                  "ANALYST INSTRUCTION", "covenant headroom"):
        assert words not in prefix, words


def test_the_prefix_is_the_same_bytes_on_a_retry_and_a_regeneration(spy, client,
                                                                   service_headers):
    _section_calls(client, service_headers, DOCS, BLOCK)
    first = [(_prefix(system, user), user) for _r, _q, system, user in spy.calls]
    spy.calls.clear()
    _section_calls(client, service_headers, [dict(d) for d in DOCS], BLOCK)
    again = [(_prefix(system, user), user) for _r, _q, system, user in spy.calls]
    assert again == first


def test_the_prefix_changes_when_a_document_or_the_knowledge_block_changes(spy, client,
                                                                         service_headers):
    _section_calls(client, service_headers, DOCS, BLOCK)
    base = _prefix(spy.calls[1][2], spy.calls[1][3])
    spy.calls.clear()
    changed = [{**DOCS[0], "text": REPORT.replace("Page 80.", "Page 80 (restated).")}, DOCS[1]]
    _section_calls(client, service_headers, changed, BLOCK)
    assert _prefix(spy.calls[1][2], spy.calls[1][3]) != base
    spy.calls.clear()
    _section_calls(client, service_headers, DOCS, BLOCK + "\n- A new point.")
    other = _prefix(spy.calls[1][2], spy.calls[1][3])
    assert other != base and other.split("\x00")[1] == base.split("\x00")[1]


def test_short_documents_keep_the_layout_they_had(spy, client, service_headers):
    """Below the shortest prefix a provider caches there is nothing to gain, so
    a call whose documents are short is laid out as it always was, byte for
    byte: the mock's pinned digest rests on it."""
    assert assembly.CACHE_MIN_TOKENS == 1_024
    assert heuristic_count(assembly.documents_block(GEN_BODY["grounding_docs"])[0]) < 1_024
    r = client.post("/api/genai/generate", json=GEN_BODY, headers=service_headers)
    assert r.status_code == 200
    (_role, request, system, user), = spy.calls
    assert type(user) is str and not getattr(user, "cache_cuts", ())
    assert user == assembly.build_generate_user(
        GEN_BODY["layers"]["section_prompt"], request["grounding_docs"], [], None)
    assert "NO FABRICATION" in system and assembly.MEMO_TASK_LINE not in system


def test_material_from_outside_the_file_comes_after_the_files_own_documents(spy, client,
                                                                          service_headers):
    """The extractor is never shown external material (ADR-0026), so the
    documents block puts the file's own documents first, with a cache point
    after them, and the external material after that: extraction and drafting
    still share the file's documents. The longest of them has a cache point of
    its own too (D-23)."""
    docs = [DOCS[0], EXTERNAL, DOCS[1]]
    _section_calls(client, service_headers, docs)
    (_r, _q, ex_system, ex_user), (_r2, _q2, gen_system, gen_user) = spy.calls[:2]
    assert len(ex_user.cache_cuts) == 2 and len(gen_user.cache_cuts) == 3
    assert ex_system == gen_system
    assert ex_user[:ex_user.cache_cuts[1]] == gen_user[:gen_user.cache_cuts[1]]
    assert ex_user.cache_cuts[0] == gen_user.cache_cuts[0]
    own = gen_user[:gen_user.cache_cuts[1]]
    assert "Example Wire" not in own and "Tenor: five years" in own
    assert "Example Wire" in gen_user[gen_user.cache_cuts[1]:gen_user.cache_cuts[2]]


# ------------------------------------------------------------- the providers

def _anthropic_ok():
    return _sdk_http().Response(200, headers={"request-id": "req_1"}, json={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "reported-x",
        "stop_reason": "end_turn", "stop_sequence": None,
        "content": [{"type": "text", "text": "drafted"}],
        "usage": {"input_tokens": 9, "output_tokens": 4}})


def test_anthropic_marks_the_knowledge_block_and_the_documents_block(monkeypatch, spy,
                                                                    client, service_headers):
    _section_calls(client, service_headers, DOCS, BLOCK)
    seen = []
    replies = iter([_sdk_http().Response(529, json={"error": {"type": "overloaded_error"}}),
                    _anthropic_ok(), _anthropic_ok()])

    def handler(request):
        seen.append(json.loads(request.content))
        return next(replies)

    monkeypatch.setattr("cam.services.genai.reliability._sleep", lambda s: None)
    prov = anthropic_provider(monkeypatch, handler)
    (_r, request, system, user), (_r2, request2, system2, user2) = spy.calls[:2]
    prov.extract(request, system, user)       # one 529, then an answer: a retry
    prov.generate(request2, system2, user2)
    retry, first, drafted = seen
    assert retry == first
    marker = {"type": "ephemeral"}
    assert first["system"] == [
        {"type": "text", "text": assembly.knowledge_prefix(BLOCK), "cache_control": marker},
        {"type": "text", "text": assembly.MEMO_TASK_LINE}]
    # the longest document, then the file's other documents, each closed by a
    # cache point (D-23), then the instructions
    longest, docs_block, rest = first["messages"][0]["content"]
    assert longest["cache_control"] == marker and docs_block["cache_control"] == marker
    assert "cache_control" not in rest
    assert longest["text"].startswith(assembly.DOCUMENTS_HEADER)
    assert longest["text"] + docs_block["text"] + rest["text"] == user
    # the drafting call sends the same cached blocks
    assert drafted["system"] == first["system"]
    assert drafted["messages"][0]["content"][:2] == [longest, docs_block]
    markers = sum(1 for b in drafted["system"] if "cache_control" in b) + sum(
        1 for b in drafted["messages"][0]["content"] if "cache_control" in b)
    assert markers <= 4


def test_openai_compatible_endpoints_get_the_same_leading_bytes(monkeypatch, spy, client,
                                                               service_headers):
    _section_calls(client, service_headers, DOCS, BLOCK)
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json={"model": "m1", "usage": {"prompt_tokens": 5,
                                                                    "completion_tokens": 1},
                                         "choices": [{"message": {"content": "{}"},
                                                      "finish_reason": "stop"}]})

    prov = openai(monkeypatch, handler)
    for role, request, system, user in spy.calls:
        getattr(prov, role)(request, system, user)
    systems = {messages[0]["content"] for messages in seen}
    assert len(systems) == 1
    cut = spy.calls[0][3].cache_cuts[-1]
    leads = {messages[1]["content"][:cut] for messages in seen}
    assert len(leads) == 1 and [m["role"] for m in seen[0]] == ["system", "user"]


@pytest.mark.parametrize("usage, read, written", [
    ({"prompt_tokens": 3200, "completion_tokens": 40, "cache_read_input_tokens": 3000,
      "cache_creation_input_tokens": 100}, 3000, 100),
    ({"prompt_tokens": 3200, "completion_tokens": 40, "prompt_cache_hit_tokens": 2048,
      "prompt_cache_miss_tokens": 1152}, 2048, None),
    ({"prompt_tokens": 3200, "completion_tokens": 40,
      "prompt_tokens_details": {"cached_tokens": 3072}, "cache_read_input_tokens": 1},
     3072, None),
], ids=["gateway-anthropic-names", "hit-and-miss-names", "openai-names-first"])
def test_cache_figures_in_other_usage_shapes_reach_the_call_record(monkeypatch, usage, read,
                                                                  written):
    def handler(request):
        return httpx.Response(200, json={"model": "m1", "usage": usage, "choices": [
            {"message": {"content": "ok"}, "finish_reason": "stop"}]})

    result = openai(monkeypatch, handler).generate({}, "s", "u")
    assert result.call.get("cache_read_input_tokens") == read
    assert result.call.get("cache_creation_input_tokens") == written
    assert result.usage == {"input_tokens": 3200, "output_tokens": 40, "method": "provider"}


# ------------------------------------------------------------- the mock's cache

@pytest.fixture
def mock(monkeypatch):
    monkeypatch.setattr(genai, "_provider", None)
    monkeypatch.setattr(genai, "_overrides", None)
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    providers.MOCK_PROMPT_CACHE.clear()
    yield
    providers.MOCK_PROMPT_CACHE.clear()


def test_the_mock_reports_a_cache_write_then_reads_when_a_prefix_repeats(mock, client,
                                                                        service_headers):
    body = {**GEN_BODY, "grounding_docs": DOCS}
    first = client.post("/api/genai/generate", json=body, headers=service_headers).json()
    written = first["call"]["cache_creation_input_tokens"]
    assert "cache_read_input_tokens" not in first["call"] and written >= 1_024
    second = client.post("/api/genai/extract", json={
        "section_prompt": "Assess.", "grounding_docs": DOCS}, headers=service_headers).json()
    assert second["call"] == {"cache_read_input_tokens": written}
    # the input count is the whole prompt either way; the cache figure is part of it
    assert second["usage"]["input_tokens"] > written
    changed = [{**DOCS[0], "text": REPORT + "\nPage 160. A late note."}, DOCS[1]]
    third = client.post("/api/genai/generate", json={**body, "grounding_docs": changed},
                        headers=service_headers).json()
    assert "cache_read_input_tokens" not in third["call"]
    assert third["call"]["cache_creation_input_tokens"] >= 1_024


def test_the_mock_reads_the_knowledge_block_from_its_cache_on_every_call(mock, client,
                                                                        service_headers):
    big = "# General guide\n\n" + "\n".join(f"- Point {i} on covenants and headroom."
                                           for i in range(400))
    for route, body in (("/api/genai/materiality", {"draft": "d", "knowledge_block": big}),
                        ("/api/genai/consistency", {"draft": "d", "knowledge_block": big})):
        r = client.post(route, json=body, headers=service_headers)
        assert r.status_code == 200, r.text
    calls = [c for c in (r.json().get("call"),)]
    assert calls[0]["cache_read_input_tokens"] >= 1_024


def test_short_prompts_never_report_a_cache(mock, client, service_headers):
    for _ in range(2):
        r = client.post("/api/genai/generate", json=GEN_BODY, headers=service_headers)
        assert "call" not in r.json()


# ------------------------------------------------------------- the reading pass

def _part_body(part: int, text: str, **kw) -> dict:
    return {"doctype_code": "annual_report", "label": "annual_report:FY2025", "part": part,
            "parts": 3, "text": text,
            "marks": [{"kind": "page", "n": 10 * part, "label": "", "offset": 0}],
            "sections": [{"code": "fin", "name": "Financial Analysis",
                          "focus": "revenue margin debt"},
                         {"code": "sec", "name": "Security", "focus": "charge collateral"}],
            "knowledge_block": BLOCK, **kw}


def test_the_reading_pass_puts_the_part_before_the_section_list(spy, client,
                                                                service_headers):
    """A6(d) as amended: the fixed instructions, the same for every reading
    call of a run; then the part, ended by the cache point; then the group's
    sections and the reminder (tests/test_reading_call_layout.py has the rest)."""
    spy.reply = json.dumps({"sections": {}})
    for part, text in ((1, "Contoso revenue was 11.5 million."),
                       (2, "Contoso margin was 2.5%. The charge is over the plant.")):
        assert client.post("/api/genai/read-part", json=_part_body(part, text),
                           headers=service_headers).status_code == 200
    (_r1, _q1, system1, user1), (_r2, _q2, system2, user2) = spy.calls
    assert system1 == system2 == assembly.system_with_knowledge(BLOCK, agents.READING_SYSTEM)
    head = user1[:user1.cache_cuts[0]]
    assert head.startswith("DOCUMENT PART 1 OF 3 (page 10):\n<document ")
    assert head.endswith("Contoso revenue was 11.5 million.\n</document>")
    assert "Financial Analysis" not in head
    # a different part is a different prefix
    assert user2[:user2.cache_cuts[0]] != head
    rest = user1[user1.cache_cuts[0]:]
    assert "- fin: Financial Analysis. Covers: revenue, margin, debt" in rest
    assert "Contoso" not in rest
    last = rest.rstrip().splitlines()[-1]
    assert last.startswith("Reply") and "JSON" in last
    # the fixed instructions name no number that changes from call to call
    assert "{max}" not in agents.READING_SYSTEM


def test_anthropic_marks_the_end_of_the_part(monkeypatch, spy, client, service_headers):
    spy.reply = json.dumps({"sections": {}})
    client.post("/api/genai/read-part", json=_part_body(1, "Contoso revenue was 11.5."),
                headers=service_headers)
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return _anthropic_ok()

    prov = anthropic_provider(monkeypatch, handler)
    (_role, request, system, user), = spy.calls
    prov.read_part(request, system, user)
    (sent,) = seen
    assert sent["system"][0]["cache_control"] == {"type": "ephemeral"}
    first, rest = sent["messages"][0]["content"]
    assert first["cache_control"] == {"type": "ephemeral"} and "Contoso" in first["text"]
    assert first["text"].endswith("</document>") and "Financial Analysis" in rest["text"]


# ------------------------------------------------------------- the check calls

def test_check_calls_share_the_knowledge_block_only_and_carry_no_documents(spy, client,
                                                                         service_headers):
    """The materiality and consistency checks carry no documents block (A6(a)
    as amended): sent beside them, the documents only added input tokens, at
    the cache-read rate at best. A check shares the knowledge block's cached
    prefix with the section's other calls, and nothing after it."""
    _section_calls(client, service_headers, DOCS, BLOCK)
    facts = [{"source": "annual_report:FY2025", "item": "Revenue", "value": "11.5",
              "unit": "million", "quote": "segment 1 was 11.5 million", "page": 1}]
    draft = "## Financial Analysis\nRevenue was 11.5 million."
    for route, body in (("/api/genai/materiality", {"draft": draft, "facts": facts,
                                                    "section_prompt": "Assess.",
                                                    "grounding_docs": DOCS,
                                                    "knowledge_block": BLOCK}),
                        ("/api/genai/consistency", {"draft": draft, "facts": facts,
                                                    "grounding_docs": DOCS,
                                                    "knowledge_block": BLOCK})):
        r = client.post(route, json=body, headers=service_headers)
        assert r.status_code == 200, (route, r.text)
    assert [role for role, *_ in spy.calls][-2:] == ["materiality", "consistency"]
    knowledge = assembly.knowledge_prefix(BLOCK) + "\n\n"
    for (_role, _request, system, user), rules in zip(
            spy.calls[-2:], (agents.MATERIALITY_SYSTEM, agents.CONSISTENCY_SYSTEM)):
        assert system.startswith(knowledge) and rules in system
        assert not getattr(user, "cache_cuts", ()) and draft in user
        assert "Page 159." not in system + user and assembly.DOCUMENTS_HEADER not in user
    # the section's other calls start with the same knowledge block
    assert all(system.startswith(knowledge) for _r, _q, system, _u in spy.calls)


def test_check_calls_without_documents_keep_the_layout_they_had(spy, client,
                                                                service_headers):
    body = {"draft": "d", "facts": [], "section_prompt": "Assess.", "knowledge_block": BLOCK}
    assert client.post("/api/genai/materiality", json=body,
                       headers=service_headers).status_code == 200
    assert client.post("/api/genai/consistency", json={"draft": "d", "knowledge_block": BLOCK},
                       headers=service_headers).status_code == 200
    (_r1, _q1, system1, user1), (_r2, _q2, system2, user2) = spy.calls
    assert system1 == assembly.system_with_knowledge(
        BLOCK, agents.role_system(agents.MATERIALITY_SYSTEM, None))
    assert user1 == agents.build_materiality_user("d", [], "", "Assess.")
    assert system2 == assembly.system_with_knowledge(
        BLOCK, agents.role_system(agents.CONSISTENCY_SYSTEM, None))
    assert user2 == agents.build_consistency_user("d", [], {})
