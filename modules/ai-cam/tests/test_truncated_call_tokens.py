"""A call the model's server read only in part was still answered and billed
(D-19, RC-VB7-RES). genai refuses its answer with 413 `prompt_truncated`, and
the error's details carry what the provider counted: the input tokens
(`tokens_counted`) and the output tokens (`output_tokens`). Orchestration adds
both to the step and to the job's and the run's totals. Through the genai
routes with a scripted provider, and end to end through the worker with its
genai calls sent to the genai app. No model is called; synthetic text and
invented names only."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import cam.services.genai.main as genai
import cam.services.orchestration.main as orch
from cam.common.http import raise_for_error
from cam.services.genai import agents
from cam.services.genai.providers import GenResult
from cam.services.orchestration import resolver, worker
from tests.grounding_support import (FACTS, SECTION_SPECS, job_of, jobs_of, recorded, report,
                                     section, start_run, template)
from tests.test_genai import GEN_BODY

__all__ = ["recorded"]

OUT = 77
# the input tokens a server reports when it read only part of a prompt
CUT = 1_000


class Scripted:
    """A provider that answers every call, and reports for the calls `cut`
    picks a count of input tokens no tokenizer gives for the prompt: the server
    read only part of it. Each answer reports `OUT` output tokens."""

    offline = False

    def __init__(self, cut=lambda role, n: False, out: int | None = OUT):
        self.cut = cut
        self.out = out
        self.seen: dict[str, int] = {}

    def __getattr__(self, role: str):
        if role.startswith("_"):
            raise AttributeError(role)

        def answer(request: dict, system: str, user: str) -> GenResult:
            n = self.seen[role] = self.seen.get(role, 0) + 1
            chars = len(system) + len(user)
            tokens = CUT if self.cut(role, n) else chars // 4
            usage = {"input_tokens": tokens, "method": "provider"}
            if self.out is not None:
                usage["output_tokens"] = self.out
            if role == "read_part":
                content = json.dumps(agents.mock_read_part(request))
            elif role == "extract":
                content = json.dumps(agents.mock_extract(request))
            else:
                content = "A synthetic draft of Example Fabrikam Holdings."
            return GenResult(content=content, model="scripted", usage=usage)
        return answer


@pytest.fixture
def client():
    with TestClient(genai.app) as c:
        yield c


def _long(chars: int = 20_000) -> dict:
    return {**GEN_BODY, "grounding_docs": [{
        "doctype_code": "annual_report", "label": "Contoso report",
        "text": ("Contoso sales were steady. " * 2000)[:chars]}]}


@pytest.mark.parametrize("route, body", [
    ("/api/genai/generate", None),
    ("/api/genai/extract", {"section_prompt": "x"}),
    ("/api/genai/edit", {"current_content": "c", "instruction": "use the file"}),
    ("/api/genai/read-part", "read"),
])
def test_prompt_truncated_details_carry_the_output_tokens_the_provider_billed(
        monkeypatch, client, service_headers, route, body):
    monkeypatch.setattr(genai, "_provider", Scripted(cut=lambda role, n: True))
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    if body is None:
        body = _long()
    elif body == "read":
        body = {"doctype_code": "annual_report", "label": "Contoso report", "part": 1,
                "parts": 2, "text": ("Contoso sales were 12 crore. " * 1000)[:20_000],
                "sections": [{"code": "fin", "name": "Financial Analysis", "focus": "sales"}]}
    else:
        body = {**body, "grounding_docs": _long()["grounding_docs"]}
    r = client.post(route, json=body, headers=service_headers)
    assert r.status_code == 413, r.text
    error = r.json()["error"]
    assert error["code"] == "prompt_truncated"
    assert error["details"]["tokens_counted"] == CUT
    assert error["details"]["output_tokens"] == OUT
    assert error["details"]["chars_sent"] >= 20_000


def test_no_output_count_is_invented_when_the_provider_gave_none(monkeypatch, client,
                                                                service_headers):
    monkeypatch.setattr(genai, "_provider", Scripted(cut=lambda role, n: True, out=None))
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    r = client.post("/api/genai/generate", json=_long(), headers=service_headers)
    assert r.status_code == 413
    assert sorted(r.json()["error"]["details"]) == ["chars_sent", "tokens_counted"]


def _through_genai(monkeypatch, client, headers, rec, route: str, agent: str):
    def call(payload):
        rec.calls.append((agent, payload))
        resp = client.post(route, json=payload, headers=headers)
        raise_for_error(resp, agent)
        return resp.json()
    return call


def test_the_worker_counts_the_output_tokens_of_a_truncated_call(monkeypatch, recorded,
                                                                client, analyst_headers,
                                                                service_headers):
    """End to end: the first drafting call and the first reading call are read
    only in part. Each is billed with its output tokens, and the step, the job
    and the run count them."""
    text, page_map = report(100, 3_000, facts={50: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    spec = next(s for s in SECTION_SPECS if s[0] == "financial_analysis")
    recorded["template"] = template([section(spec[0], spec[1], spec[2], ["annual_report"],
                                             1)])
    rec = recorded["rec"]
    monkeypatch.setattr(genai, "_provider", Scripted(
        cut=lambda role, n: role in ("generate", "read_part") and n == 1))
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    for name, route, agent in (("genai_generate", "/api/genai/generate", "generate"),
                               ("genai_read_part", "/api/genai/read-part", "read")):
        monkeypatch.setattr(resolver, name,
                            _through_genai(monkeypatch, client, service_headers, rec,
                                           route, agent))
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        assert job.status == "complete", job.error
        rejected = [t for t in job.agent_trace if t["agent"] == "prompt_rejected"]
        assert rejected and rejected[0]["error"] == "prompt_truncated"
        assert rejected[0]["tokens_in"] == CUT and rejected[0]["tokens_out"] == OUT
        assert rejected[0]["token_method"] == "provider"
        assert job.tokens_out == sum(t.get("tokens_out") or 0 for t in job.agent_trace)
        cut = [t for j in jobs_of(run["id"], "reading") for t in j.agent_trace
               if t.get("error") == "prompt_truncated"]
        assert cut and cut[0]["tokens_in"] == CUT and cut[0]["tokens_out"] == OUT
        usage = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()["usage"]
        readings = sum(t.get("tokens_out") or 0 for j in jobs_of(run["id"], "reading")
                       for t in j.agent_trace)
        assert usage["tokens_out"] >= job.tokens_out + readings >= 2 * OUT
