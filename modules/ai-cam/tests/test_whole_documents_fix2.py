"""Fix round 2 of whole-document reading across the services (D-19, ADR-0049).

Each test drives a run through the orchestration worker with its genai calls
sent to the real genai app (FastAPI TestClient), so what orchestration sends and
what genai gives the provider are held together:

a. A6(a): the materiality check, its recheck and the consistency check carry no
   documents block, and the system and user turns genai gives the provider are
   the golden turns of tests/fixtures/genai/check_turns_73dd813.json for the
   same inputs.
b. A6(d): every call on one part of a long document (each group's call and the
   follow-up) sends the same bytes through the end of the part, marked there
   for Anthropic's prompt cache. The offline provider's stand-in cache serves
   the part to the second and later calls on it, and the run's usage counts
   those reads.
c. RC-VB7-RES: a reading or drafting call the model's server read only in part
   was answered and billed; its output tokens reach the trace step and the
   job's totals.
d. RC-REUSE-LINE: a later run that reuses some parts of a reading says which, in
   the memo's source line, the reading line and the trace line, and lists them
   in `reused_parts`; a run that reuses every part says "reused from run <id>".

Synthetic documents and invented names only (Example Fabrikam Holdings,
Northwind, Contoso, Test Person). No model is called: a scripted provider, the
offline provider, or the Anthropic provider on a scripted transport.
"""
from __future__ import annotations

import collections
import copy
import hashlib
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import cam.services.genai.main as genai
import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.common.http import raise_for_error
from cam.common.tokens import heuristic_count
from cam.services.genai import agents, providers, reliability
from cam.services.genai.providers import GenResult
from cam.services.orchestration import resolver, worker
from tests.grounding_support import (FACTS, FILLER, SECTION_SPECS, extraction_step, five_sections,
                                     job_of, jobs_of, recorded, report, section, start_run,
                                     template)
from tests.test_genai_reliability import _sdk_http, anthropic_provider

__all__ = ["recorded"]  # the fixture, imported for pytest

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "genai"
                     / "check_turns_73dd813.json").read_text(encoding="utf-8"))["cases"]


def _golden(name: str) -> dict:
    return next(case for case in GOLDEN if case["name"] == name)


# The block the consistency check is given for the context the worker sends
# (FIX2.md, Finish, FX2H-2), before the facts.
CONTEXT_HEAD = ("CONTEXT THE DRAFT MAY RELY ON (benchmarks, parameters and case values, not "
                "the borrower's results):")


# ------------------------------------------------------------------ the chain

ROUTES = {"extraction": ("genai_extract", "/api/genai/extract"),
          "generate": ("genai_generate", "/api/genai/generate"),
          "materiality": ("genai_materiality", "/api/genai/materiality"),
          "consistency": ("genai_consistency", "/api/genai/consistency"),
          "read": ("genai_read_part", "/api/genai/read-part")}


@pytest.fixture
def connect(monkeypatch, service_headers):
    """`connect(state, provider, agents)`: the worker's calls of those agents go
    to the real genai app, which calls `provider`; the others stay on the
    recording double. genai's model view (the reading prompt's version among
    it) is read from its own config route, as the worker reads it in a
    deployment."""
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    monkeypatch.setattr(genai, "_overrides", None)
    providers.MOCK_PROMPT_CACHE.clear()
    client = TestClient(genai.app)
    client.__enter__()

    def via(rec, route: str, agent: str):
        def call(payload):
            rec.calls.append((agent, payload))
            resp = client.post(route, json=payload, headers=service_headers)
            raise_for_error(resp, agent)
            return resp.json()
        return call

    def config() -> dict:
        resp = client.get("/api/genai/config", headers=service_headers)
        raise_for_error(resp, "genai config")
        body = resp.json()
        return {k: body[k] for k in ("provider", "model", "embed_provider",
                                     "reading_prompt_version") if isinstance(body.get(k), str)}

    def wire(state, provider, agents_=tuple(ROUTES)):
        monkeypatch.setattr(genai, "_provider", provider)
        for agent in agents_:
            name, route = ROUTES[agent]
            monkeypatch.setattr(resolver, name, via(state["rec"], route, agent), raising=False)
        monkeypatch.setattr(resolver, "fetch_genai_config", config, raising=False)
        return client

    yield wire
    client.__exit__(None, None, None)
    providers.MOCK_PROMPT_CACHE.clear()


class Scripted:
    """A provider genai calls in place of a model. It keeps every call's role,
    the request genai built and the system and user turns it gave, and answers
    `answers[role](request, n)` with the provider's own token counts:
    `(content, input_tokens or None, output_tokens)`."""

    offline = False

    def __init__(self, answers: dict):
        self.answers = answers
        self.model = "scripted"
        self.calls: list[dict] = []
        self.count: collections.Counter = collections.Counter()

    def __getattr__(self, role: str):
        if role.startswith("_") or role not in self.answers:
            raise AttributeError(role)

        def answer(request: dict, system: str, user: str) -> GenResult:
            self.count[role] += 1
            self.calls.append({"role": role, "request": copy.deepcopy(request),
                               "system": str(system), "user": str(user)})
            content, tokens_in, tokens_out = self.answers[role](request, self.count[role])
            if tokens_in is None:
                tokens_in = (len(system) + len(user)) // 4
            return GenResult(content=content, model="scripted",
                             usage={"input_tokens": tokens_in, "output_tokens": tokens_out,
                                    "method": "provider"})
        return answer

    def of(self, role: str) -> list[dict]:
        return [c for c in self.calls if c["role"] == role]


class Recording:
    """The offline provider, with every call it is given kept: the request, the
    system and user turns, the user turn's cache points and genai's call record
    (the stand-in cache's figures)."""

    offline = True

    def __init__(self, faults: dict | None = None):
        from cam.common.config import get_settings
        self.inner = providers.MockProvider(get_settings("genai"))
        self.model = self.inner.model
        self.faults = faults or {}
        self.calls: list[dict] = []

    def __getattr__(self, role: str):
        if role.startswith("_"):
            raise AttributeError(role)
        fn = getattr(self.inner, role)

        def call(request: dict, system: str, user: str) -> GenResult:
            entry = {"role": role, "request": copy.deepcopy(request), "system": str(system),
                     "user": str(user), "cuts": tuple(getattr(user, "cache_cuts", ()))}
            self.calls.append(entry)
            hook = self.faults.get(role)
            if hook is not None:
                hook(request)
            result = fn(request, system, user)
            entry["call"] = dict(getattr(result, "call", None) or {})
            return result
        return call

    def of(self, role: str) -> list[dict]:
        return [c for c in self.calls if c["role"] == role]


def _knowledge(monkeypatch, text: str) -> None:
    """The run's knowledge-base block, as the document service would render it."""
    body = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest(),
            "chars": len(text), "est_tokens": len(text) // 4,
            "guides": [{"guide_id": "general", "scope": "general", "sector_code": "",
                        "name": "General guide", "version_no": 1}], "skipped": []}
    monkeypatch.setattr(resolver, "fetch_knowledge_block", lambda sectors: copy.deepcopy(body),
                        raising=False)


def _document(quotes: list[str], chars: int = 20_000) -> str:
    """A synthetic document of about `chars` characters that holds each quote
    once, between paragraphs of filler."""
    paras: list[str] = []
    for quote in quotes:
        paras += [(FILLER * 4).strip(), quote]
    while sum(len(p) + 2 for p in paras) < chars:
        paras.append((FILLER * 4).strip())
    return "\n\n".join(paras)


def _verdict(passed: bool, kind: str) -> str:
    if kind == "materiality":
        return json.dumps({"passed": passed, "flags": [], "notes": "placeholder verdict",
                           "omissions": [] if passed else ["the gearing"]})
    return json.dumps({"passed": passed, "notes": "placeholder verdict",
                       "inconsistencies": [] if passed else ["revenue differs"]})


def _check_answers(facts: list[dict], draft: str) -> dict:
    """The scripted replies of a section whose materiality check fails once, so
    the draft is revised (to the same text) and checked again."""
    return {"extract": lambda req, n: (json.dumps({"facts": facts}), None, 20),
            "generate": lambda req, n: (draft, None, 40),
            "materiality": lambda req, n: (_verdict(n > 1, "materiality"), None, 10),
            "consistency": lambda req, n: (_verdict(True, "consistency"), None, 10)}


# ------------------------------------------------------------------------ a

def _checks_of_a_run(state, provider) -> tuple[list[tuple[str, dict]], list[dict]]:
    """The check calls of the run as the worker sent them, and as genai gave
    them to the provider, in order."""
    sent = [(agent, payload) for agent, payload in state["rec"].calls
            if agent in ("materiality", "consistency")]
    given = [c for c in provider.calls if c["role"] in ("materiality", "consistency")]
    return sent, given


def test_a_run_s_checks_carry_no_documents_and_are_the_golden_turns(recorded, connect,
                                                                   analyst_headers,
                                                                   monkeypatch):
    """A run whose section has a long document, the knowledge block and the
    golden inputs of `materiality: every field and the knowledge block`: the
    golden case's draft, facts, KPI framework text, section task and rules.
    The materiality check and its recheck are that case's turns byte for byte.
    The consistency check has the golden consistency case's system turn, and
    its user turn is that case's with the other sections' figures as this
    one-section run has them (none yet): a run cannot hold another section's
    figures in the case's form. It starts with the context the worker sends,
    a block of its own (FX2H-2). No check carries the documents; the
    extraction and the drafts still do."""
    case = _golden("materiality: every field and the knowledge block")
    cons = _golden("consistency: every field and the knowledge block")
    body = case["body"]
    facts, draft, block, rules = body["facts"], body["draft"], body["knowledge_block"], \
        body["agent_rules"]
    assert cons["body"]["knowledge_block"] == block and cons["body"]["agent_rules"] == rules
    text = _document([f["quote"] for f in facts])
    recorded["case"].add("doc-ar", "annual_report", text, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    state = recorded
    state["template"] = {**template([section("financial_analysis", "Financial Analysis",
                                             body["section_prompt"], ["annual_report"], 1)]),
                         "agent_rules": {role: {"prompt_key": f"{role}_rules", "version": 1,
                                                "prompt_text": rules}
                                         for role in ("materiality", "consistency")}}
    _knowledge(monkeypatch, block)
    # the KPI framework text a section is given while no central framework is
    # injected: the golden case's
    monkeypatch.setattr(worker, "KPI_INJECTION_OFF", body["industry_kpis"])
    provider = Scripted(_check_answers(facts, draft))
    connect(state, provider, ("extraction", "generate", "materiality", "consistency"))
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, state)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert job.status == "complete", job.error
    sent, given = _checks_of_a_run(state, provider)
    assert [agent for agent, _ in sent] == ["materiality", "materiality", "consistency"]
    assert [step["agent"] for step in job.agent_trace
            if step["agent"].startswith(("materiality", "consistency"))] == [
        "materiality", "materiality:recheck", "consistency"]
    for (_agent, payload), call in zip(sent, given):
        # no documents block: not sent by the worker, not read by genai
        assert "grounding_docs" not in payload, sorted(payload)
        assert not call["request"].get("grounding_docs")
        assert payload["knowledge_block"] == block
    materiality, recheck, consistency = given
    for call in (materiality, recheck):
        assert call["system"] == case["system"]
        assert call["user"] == case["user"]
    assert consistency["system"] == cons["system"]
    head, rest = cons["user"].split("KEY FIGURES ALREADY USED BY OTHER SECTIONS:\n", 1)
    _others, tail = rest.split("\n\nDRAFT SECTION:", 1)
    # the case's values, the KPI framework and the RAC parameters, as sent
    context = sent[2][1]["context"]
    assert context
    assert consistency["user"] == (f"{CONTEXT_HEAD}\n{context}\n\n"
                                   f"{head}KEY FIGURES ALREADY USED BY OTHER SECTIONS:\n"
                                   f"(none yet)\n\nDRAFT SECTION:{tail}")
    # the calls that need the documents still carry them whole
    for call in provider.of("extract") + provider.of("generate"):
        assert [d["text"] for d in call["request"]["grounding_docs"]] == [text]
        assert text[:2_000] in call["user"]
    for call in given:
        assert FILLER.strip()[:60] not in call["system"] + call["user"]


def test_a_run_s_checks_with_the_least_inputs_are_the_golden_turns(recorded, connect,
                                                                  analyst_headers,
                                                                  monkeypatch):
    """A run with a long document, no knowledge block, no rules, no facts, an
    empty section task and the draft `d`: the inputs of the golden `the least
    it takes` cases. The materiality check and its recheck are that case's
    turns byte for byte, and the consistency check is its case's turns after
    the context the worker sends (FX2H-2), though the section's extraction
    and drafts carry the whole document."""
    m_case = _golden("materiality: the least it takes")
    c_case = _golden("consistency: the least it takes")
    assert m_case["body"] == c_case["body"] == {"draft": "d"}
    text = _document(["Placeholder note: the Contoso facility is 250 crore."])
    recorded["case"].add("doc-ar", "annual_report", text, label="FY2025",
                         filename="contoso-ar-2025.pdf")
    state = recorded
    state["template"] = template([section("financial_analysis", "Financial Analysis", "",
                                          ["annual_report"], 1)])
    monkeypatch.setattr(worker, "KPI_INJECTION_OFF", "")
    provider = Scripted(_check_answers([], "d"))
    connect(state, provider, ("extraction", "generate", "materiality", "consistency"))
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, state)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert job.status == "complete", job.error
    sent, given = _checks_of_a_run(state, provider)
    assert [agent for agent, _ in sent] == ["materiality", "materiality", "consistency"]
    for (_agent, payload), call in zip(sent, given):
        assert "grounding_docs" not in payload, sorted(payload)
        assert not call["request"].get("grounding_docs")
    context = sent[2][1]["context"]
    assert context
    expected = [(m_case["system"], m_case["user"]), (m_case["system"], m_case["user"]),
                (c_case["system"], f"{CONTEXT_HEAD}\n{context}\n\n{c_case['user']}")]
    assert [(c["system"], c["user"]) for c in given] == expected
    for call in provider.of("extract") + provider.of("generate"):
        assert [d["text"] for d in call["request"]["grounding_docs"]] == [text]


# ------------------------------------------------------------------------ b

BUDGET = 20_000
EXTRA = [("industry", "Industry", "Describe the sector outlook and competitors."),
         ("esg", "ESG", "Assess environmental and social practices."),
         ("business", "Business Description", "Describe the products and customers."),
         ("rating", "External Rating", "Report the external rating and its outlook."),
         ("conduct", "Account Conduct", "Report account conduct and overdue history.")]


def _revenue_lines(page: int) -> str:
    """Four sentences on a page that only the financial analysis section's
    focus shares a word with."""
    return " ".join(f"Revenue of unit {page}.{j} was {page * 10 + j} crore." for j in range(4))


def _ten_sections(state) -> tuple[str, list[dict]]:
    """Ten sections over one 20-page synthetic report: each part is read by two
    group calls, and the financial analysis section has more facts in every
    part than one call takes."""
    text, page_map = report(20, 3_000, facts={n: _revenue_lines(n) for n in range(1, 21)})
    state["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                      filename="fabrikam-ar-2025.pdf")
    sections = five_sections() + [section(c, n, p, ["annual_report"], 6 + i)
                                  for i, (c, n, p) in enumerate(EXTRA)]
    state["template"] = template(sections, grounding_budget_chars=BUDGET)
    return text, page_map


_CODE_LINE = re.compile(r"^- ([a-z_]+)[:.]", re.M)


def test_b_every_call_on_a_part_sends_the_same_bytes_with_the_anthropic_marker_there(
        recorded, connect, analyst_headers, monkeypatch):
    """The reading calls go through genai to the Anthropic provider on a
    scripted transport, which keeps every request. Each part is read by two
    group calls and a follow-up. Every one of them sends the same system blocks
    and the same first user block, the part with its markers, marked for the
    cache at its end; the group's sections and the reminder follow, unmarked.
    With the knowledge block's marker that is two markers a call."""
    text, _page_map = _ten_sections(recorded)
    block = ("# General guide\n\n## Financial Analysis\n\n- Explain how the order book "
             "converts to cash.\n- Say what the covenant headroom is.\n") * 6
    _knowledge(monkeypatch, block)
    seen: list[dict] = []

    def handler(request):
        sent = json.loads(request.content)
        seen.append(sent)
        content = sent["messages"][0]["content"]
        codes = _CODE_LINE.findall("".join(b["text"] for b in content)
                                   if isinstance(content, list) else content)
        reply = {"sections": {c: {"facts": [], "pages": [],
                                  "more": c == "financial_analysis" and len(codes) > 1}
                              for c in codes}}
        chars = len(json.dumps(sent["system"])) + sum(len(b["text"]) for b in
                                                      sent["messages"][0]["content"])
        return _sdk_http().Response(200, headers={"request-id": "req_1"}, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "reported-x",
            "stop_reason": "end_turn", "stop_sequence": None,
            "content": [{"type": "text", "text": json.dumps(reply)}],
            "usage": {"input_tokens": chars // 3, "output_tokens": 30}})

    connect(recorded, anthropic_provider(monkeypatch, handler), ("read",))
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = sorted(jobs_of(run["id"], "reading"), key=lambda j: j.grounding["part"])
    parts = G.part_count(len(text), BUDGET)
    assert len(readings) == parts >= 2
    assert all(j.status == "complete" for j in readings)
    marker = {"type": "ephemeral"}
    by_part: dict[int, list[dict]] = collections.defaultdict(list)
    for sent in seen:
        content = sent["messages"][0]["content"]
        assert isinstance(content, list) and len(content) == 2, content
        whole = "".join(b["text"] for b in content)
        by_part[int(re.search(r"DOCUMENT PART (\d+) OF ", whole).group(1))].append(sent)
    assert sorted(by_part) == list(range(1, parts + 1))
    heads = set()
    for k, calls in by_part.items():
        # two group calls and the follow-up for the section with more facts
        assert len(calls) == 3, (k, len(calls))
        firsts = [s["messages"][0]["content"][0] for s in calls]
        systems = [s["system"] for s in calls]
        # the same bytes through the end of the part, on every call on it
        assert all(f == firsts[0] for f in firsts) and all(s == systems[0] for s in systems)
        tails = [s["messages"][0]["content"][1] for s in calls]
        assert [len(_CODE_LINE.findall(t["text"])) for t in tails] == [5, 5, 1]
        part = firsts[0]
        assert part["cache_control"] == marker
        assert part["text"].startswith(f"DOCUMENT PART {k} OF {parts}")
        assert part["text"].endswith("</document>") and part["text"].count("</document>") == 1
        assert "MEMO SECTIONS" not in part["text"]
        for t in tails:
            assert "cache_control" not in t
            assert t["text"].startswith("\n\nMEMO SECTIONS")
            assert t["text"].rstrip().endswith(agents.READING_REMINDER)
        assert systems[0][0]["cache_control"] == marker
        assert block.strip()[:80] in systems[0][0]["text"]
        for s in calls:
            markers = sum("cache_control" in b for b in s["system"]) + sum(
                "cache_control" in b for b in s["messages"][0]["content"])
            assert markers == 2
        heads.add(part["text"])
    # another part sends other bytes
    assert len(heads) == parts
    for job in readings:
        assert [t["task"] for t in job.agent_trace] == ["first", "first", "more"]


def test_b_the_stand_in_cache_serves_a_part_to_its_later_calls_and_the_usage_counts_it(
        recorded, connect, analyst_headers):
    """The reading calls go through genai to the offline provider. Its stand-in
    cache writes each part's prefix on the first call and serves it to the
    second group's call and the follow-up: the whole part and the
    instructions before it. The reading steps carry the reads, and the run's
    usage totals them."""
    text, _page_map = _ten_sections(recorded)
    provider = Recording()
    connect(recorded, provider, ("read",))
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = sorted(jobs_of(run["id"], "reading"), key=lambda j: j.grounding["part"])
        usage = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()["usage"]
    parts = G.part_count(len(text), BUDGET)
    assert len(readings) == parts >= 2
    calls = provider.of("read_part")
    assert len(calls) == 3 * parts
    expected_reads = 0
    for job in readings:
        k = job.grounding["part"]
        mine = [c for c in calls if c["request"]["part"] == k]
        assert len(mine) == 3
        prefixes = {c["system"] + "\x00" + c["user"][:c["cuts"][0]] for c in mine}
        assert len(prefixes) == 1
        prefix = heuristic_count(prefixes.pop())
        part_tokens = heuristic_count(mine[0]["request"]["text"])
        first, *later = (c["call"] for c in mine)
        assert first.get("cache_creation_input_tokens", 0) > 0
        assert "cache_read_input_tokens" not in first
        for call in later:
            assert call["cache_read_input_tokens"] == prefix >= part_tokens
        steps = [t for t in job.agent_trace if t.get("agent") == "reading"]
        assert [t["task"] for t in steps] == ["first", "first", "more"]
        assert "cache_read_tokens" not in steps[0]
        assert [t["cache_read_tokens"] for t in steps[1:]] == [prefix, prefix]
        expected_reads += 2 * prefix
    assert usage["cache_read_tokens"] == expected_reads > 0
    assert usage["cache_share"] > 0
    assert usage["reading_calls"] == 3 * parts
    assert usage["reading_follow_up_calls"] == parts


# ------------------------------------------------------------------------ c

OUT = 77
CUT = 1_000


def test_c_a_call_read_only_in_part_is_billed_with_its_output_tokens(recorded, connect,
                                                                    analyst_headers):
    """Every genai call of the run goes to a provider that reports its own
    token counts. The first reading call and the first drafting call are read
    only in part by the model's server: it counts 1,000 input tokens for a
    prompt far longer than that, and bills 77 output tokens. genai refuses
    both answers (413 prompt_truncated) with those counts, and the worker
    keeps them on the rejected step and in the job's and the run's totals."""
    text, page_map = report(100, 3_000, facts={50: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    spec = next(s for s in SECTION_SPECS if s[0] == "financial_analysis")
    recorded["template"] = template([section(spec[0], spec[1], spec[2], ["annual_report"], 1)])
    provider = Scripted({
        "read_part": lambda req, n: (json.dumps(agents.mock_read_part(req)),
                                     CUT if n == 1 else None, OUT),
        "extract": lambda req, n: (json.dumps(agents.mock_extract(req)), None, OUT),
        "generate": lambda req, n: ("A synthetic draft on Example Fabrikam Holdings.",
                                    CUT if n == 1 else None, OUT),
        "materiality": lambda req, n: (_verdict(True, "materiality"), None, OUT),
        "consistency": lambda req, n: (_verdict(True, "consistency"), None, OUT)})
    connect(recorded, provider)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        readings = jobs_of(run["id"], "reading")
        usage = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()["usage"]
    assert job.status == "complete", job.error
    rejected = [t for t in job.agent_trace if t["agent"] == "prompt_rejected"]
    assert len(rejected) == 1 and rejected[0]["error"] == "prompt_truncated"
    assert rejected[0]["call"] == "summarisation"
    assert (rejected[0]["tokens_in"], rejected[0]["tokens_out"]) == (CUT, OUT)
    assert rejected[0]["token_method"] == "provider"
    assert job.tokens_out == sum(int(t.get("tokens_out") or 0) for t in job.agent_trace)
    assert job.tokens_in == sum(int(t.get("tokens_in") or 0) for t in job.agent_trace)
    cut_steps = [(j, t) for j in readings for t in j.agent_trace
                 if t.get("error") == "prompt_truncated"]
    assert len(cut_steps) == 1
    reading_job, step = cut_steps[0]
    assert (step["tokens_in"], step["tokens_out"]) == (CUT, OUT)
    assert reading_job.tokens_out == sum(int(t.get("tokens_out") or 0)
                                         for t in reading_job.agent_trace)
    assert reading_job.tokens_out >= 2 * OUT
    jobs = jobs_of(run["id"])
    assert usage["tokens_out"] == sum(j.tokens_out or 0 for j in jobs)
    assert usage["tokens_in"] == sum(j.tokens_in or 0 for j in jobs)
    # every call the provider answered is billed, the two refused ones included
    assert usage["tokens_out"] == OUT * len(provider.calls)


# ------------------------------------------------------------------------ d

HEAD = "Annual report — FY2025 (fabrikam-ar-2025.pdf)"


def _two_sections(state) -> None:
    text, page_map = report(20, 3_000, facts={7: FACTS["financial_analysis"],
                                              8: FACTS["security"]})
    state["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                      filename="fabrikam-ar-2025.pdf")
    specs = {c: (n, p) for c, n, p in SECTION_SPECS}
    state["template"] = template(
        [section("financial_analysis", *specs["financial_analysis"], ["annual_report"], 1),
         section("security", *specs["security"], ["annual_report"], 2)],
        grounding_budget_chars=BUDGET)


def _memo_line(state, head: str) -> str:
    cam = state["cams"][-1]
    content = next(s["content"] for s in cam["sections"] if s["section_code"] == "_sources")
    return next(line for line in content.splitlines() if line.startswith(head))


def _lines(state, job) -> dict[str, str]:
    """The source's reading line, the trace's line and the memo's source line
    for the report."""
    src = next(s for s in job.sources if s.get("doc_id") == "doc-ar")
    record = next(r for r in extraction_step(job)["grounding"] if r.get("doc_id") == "doc-ar")
    return {"reading": src["reading_line"], "trace": record["line"],
            "memo": _memo_line(state, HEAD)}


def _down(request: dict) -> None:
    raise reliability.to_api_error(reliability.UpstreamFailure("connection"), 1)


def test_d_a_run_that_reuses_some_parts_names_them_in_every_line(recorded, connect,
                                                                analyst_headers):
    """Run 1 reads the report through genai's offline provider but cannot read
    part 2: the model service is down for it. Run 2 of the same case reuses
    parts 1, 3 and 4 and reads part 2 again. Its source line, reading line and
    trace line say "parts 1, 3–4 reused from run <run 1>", and the source
    entry and the trace record list the parts by run."""
    _two_sections(recorded)
    down = {"on": True}
    provider = Recording(faults={"read_part": lambda req: _down(req)
                                 if req["part"] == 2 and down["on"] else None})
    connect(recorded, provider)
    with TestClient(orch.app) as c:
        first = start_run(c, analyst_headers, recorded)
        worker.drain()
        failed = [j for j in jobs_of(first["id"], "reading") if j.status != "complete"]
        assert [j.grounding["part"] for j in failed] == [2]
        down["on"] = False
        before = len(provider.of("read_part"))
        second = start_run(c, analyst_headers, recorded)
        worker.drain()
        again = provider.of("read_part")[before:]
        readings = jobs_of(second["id"], "reading")
        jobs = {code: job_of(second["id"], code) for code in ("financial_analysis",
                                                              "security")}
    assert {c["request"]["part"] for c in again} == {2}
    assert {j.grounding["part"] for j in readings if j.grounding.get("reused_from")} == {1, 3, 4}
    words = f"parts 1, 3–4 reused from run {first['id']}"
    for code, job in jobs.items():
        assert job.status == "complete", job.error
        for name, line in _lines(recorded, job).items():
            assert line.endswith(f"; {words}"), (code, name, line)
            assert f"; reused from run {first['id']}" not in line, (code, name, line)
        src = next(s for s in job.sources if s.get("doc_id") == "doc-ar")
        record = next(r for r in extraction_step(job)["grounding"]
                      if r.get("doc_id") == "doc-ar")
        assert src["reused_from"] == [first["id"]] == record["reused_from"]
        assert src["reused_parts"] == [{"run_id": first["id"], "parts": [1, 3, 4]}]
        assert record["reused_parts"] == src["reused_parts"]
        assert src["parts"] == 4 and src["reading_status"] == "complete"


def test_d_a_run_that_reuses_every_part_says_reused_from_run(recorded, connect,
                                                            analyst_headers):
    """Run 2 of the same case reads nothing: every part of run 1's reading is
    reused. Each line says "reused from run <run 1>", and the source entry
    lists every part under that run."""
    _two_sections(recorded)
    provider = Recording()
    connect(recorded, provider)
    with TestClient(orch.app) as c:
        first = start_run(c, analyst_headers, recorded)
        worker.drain()
        reads = len(provider.of("read_part"))
        second = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(second["id"], "security")
        parts = len(jobs_of(second["id"], "reading"))
    assert len(provider.of("read_part")) == reads
    assert job.status == "complete", job.error
    for name, line in _lines(recorded, job).items():
        assert line.endswith(f"; reused from run {first['id']}"), (name, line)
        assert "parts 1" not in line and "part 1 " not in line, (name, line)
    src = next(s for s in job.sources if s.get("doc_id") == "doc-ar")
    assert src["reused_from"] == [first["id"]]
    assert src["reused_parts"] == [{"run_id": first["id"], "parts": list(range(1, parts + 1))}]


@pytest.fixture(autouse=True)
def _a_model_whose_longest_reply_is_8192_tokens(monkeypatch):
    """These tests read a part in groups of sections, which a model with a short
    longest reply needs. A reply now runs to the model's own maximum (D-23), so
    they size the groups for such a model, as the old 8,192-token cap did."""
    from cam.services.orchestration import worker as _worker
    monkeypatch.setattr(_worker, "_READING_FALLBACK_CAP", 8192)
