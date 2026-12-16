"""What the worker records about each model call (ADR-0043, ADR-0006): genai's
per-call record nested in the agent trace and the section's token usage, a failed
section's partial trace, and failure details that carry codes and never the
provider's own words — in the job row, the trail or a log line."""
from __future__ import annotations

import copy
import json
import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.common.config import Settings
from cam.common.errors import ApiError
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import SectionJob
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import (FAKE_FACTS, RESOLVED_TEMPLATE,  # noqa: F401
                                      _create_run, wired)

# the real summarisation call, taken before any fixture replaces it
REAL_GENERATE = resolver.genai_generate
UPSTREAM = "UPSTREAM TEXT THAT MUST NOT LEAK"


def CALL(tag: str) -> dict:
    return {"attempts": 2, "request_id": f"req-{tag}", "reported_model": "served-x",
            "requested_model": "asked-x"}


def _jobs(run_id: str) -> list[SectionJob]:
    with orch.SessionLocal() as db:
        return list(db.scalars(select(SectionJob).where(SectionJob.run_id == run_id)
                               .order_by(SectionJob.order_no)).all())


def _template(scope: str, policy_section: bool = False) -> dict:
    tmpl = copy.deepcopy(RESOLVED_TEMPLATE)
    tmpl["settings"] = {"tagging_confidence_threshold": 0.55, "consistency_scope": scope}
    if policy_section:
        tmpl["sections"].append({
            "order": 4, "section_code": worker.POLICY_SECTION_CODE, "mandatory": True,
            "include_if_doctype": None, "length_guidance": "", "fixed_format": True,
            "depends_on": ["exec_summary", "financial_analysis"],
            "prompt": {"key": worker.POLICY_SECTION_CODE, "version": 1, "payload": {
                "section_code": worker.POLICY_SECTION_CODE,
                "section_name": "Policy Exceptions", "prompt_text": "Rendered.",
                "source_doc_types": ["audited_financials"], "uses_industry_kpis": False}}})
    return tmpl


def _with_checklist(monkeypatch) -> None:
    monkeypatch.setattr(resolver, "fetch_checklist", lambda country, products, industry: {
        "policy_items": [{"code": "kyc", "requirement": "KYC must be complete",
                          "severity": "breach", "source": "generic", "source_key": "generic",
                          "policy_name": "Group policy", "guidance": "Get the pack",
                          "category": "onboarding", "evidence_doc_types": []}],
        "master_versions": {"policy": {"generic": 2}}, "empty": False})


def _live_calls(monkeypatch, wired) -> None:
    """Agent doubles that answer as a LIVE genai does: each reply carries its
    call record. The two summarisation records differ, so a re-draft is told
    apart from a first draft."""
    def extract(payload):
        return {"facts": FAKE_FACTS, "parse_ok": True, "model": "served-x",
                "usage": {"input_tokens": 40, "output_tokens": 20}, "call": CALL("extract")}

    def generate(payload):
        wired["genai"].append(payload)
        return {"content": "Draft — Rs. 4,210 Cr.", "model": "served-x",
                "usage": {"input_tokens": 10, "output_tokens": 5}, "untraceable_numbers": [],
                "call": CALL("revise" if payload.get("feedback") else "generate")}

    def materiality(payload):
        return {"passed": True, "omissions": [], "flags": [], "notes": "covered",
                "model": "served-x", "usage": {}, "call": CALL("materiality")}

    def reconcile(payload):
        return {"sections": [{"section_code": s["section_code"],
                              "consistent": s["section_code"] != "financial_analysis",
                              "issues": ["revenue differs"], "guidance": "Align revenue."}
                             for s in payload["sections"]],
                "parse_ok": True, "notes": "", "model": "served-x", "usage": {},
                "call": CALL("reconcile")}

    def deviations(payload):
        return {"findings": [{"ref": "policy:generic:kyc", "status": "compliant",
                              "observed": "", "rationale": "pack on file"}],
                "notes": "", "model": "served-x", "usage": {"input_tokens": 3,
                                                            "output_tokens": 2},
                "call": CALL("deviations")}

    monkeypatch.setattr(resolver, "genai_extract", extract)
    monkeypatch.setattr(resolver, "genai_generate", generate)
    monkeypatch.setattr(resolver, "genai_materiality", materiality)
    monkeypatch.setattr(resolver, "genai_reconcile", reconcile)
    monkeypatch.setattr(resolver, "genai_deviations", deviations)


# ------------------------------------------------- the record reaches the trace

def test_live_call_record_reaches_agent_trace(wired, analyst_headers, monkeypatch):
    """All five places a trace entry is built: the pipeline's `record`, the
    reconcile re-draft, the reconcile job, the policy job and the annexure."""
    _live_calls(monkeypatch, wired)
    _with_checklist(monkeypatch)
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template("post_generation"))
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    jobs = {j.section_code: j for j in _jobs(run["id"])}
    for code in ("exec_summary", "financial_analysis"):
        steps = {t["agent"]: t for t in jobs[code].agent_trace}
        assert steps["extraction"]["call"] == CALL("extract")
        assert steps["summarisation"]["call"] == CALL("generate")
        assert steps["materiality"]["call"] == CALL("materiality")
    # nested, so genai's attempts cannot be read as the job's own, which counts claims
    assert "attempts" not in steps["extraction"] and jobs["exec_summary"].attempts == 1
    redraft = next(t for t in jobs["financial_analysis"].agent_trace
                   if t["agent"] == "summarisation:reconcile")
    assert redraft["call"] == CALL("revise")
    assert jobs["_reconcile"].agent_trace[0]["call"] == CALL("reconcile")
    assert jobs[worker.DEVIATION_SECTION_CODE].agent_trace[0]["call"] == CALL("deviations")

    # the policy section's own job builds the fifth
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template("per_section", policy_section=True))
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    jobs = {j.section_code: j for j in _jobs(run["id"])}
    assert jobs[worker.POLICY_SECTION_CODE].kind == "policy"
    assert jobs[worker.POLICY_SECTION_CODE].agent_trace[0]["call"] == CALL("deviations")


def test_mock_trace_keys_unchanged(wired, analyst_headers, monkeypatch):
    """An offline reply carries no call record, so every trace entry keeps
    exactly the keys it had, and the ones D-19 adds: what each step that sends
    facts sent, and the extraction step's grounding."""
    common = {"agent", "model", "tokens_in", "tokens_out", "ms"}
    sent = {"facts_sent", "knowledge_chars"}
    golden = {
        "extraction": common | sent | {"token_method", "facts", "parse_ok", "budget_chars",
                                       "facts_from_reading", "query_words", "grounding"},
        "summarisation": common | sent | {"token_method"},
        "materiality": common | sent | {"passed", "omissions"},
        "consistency": common | sent | {"passed", "inconsistencies"},
    }
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    seen: dict[str, set[frozenset]] = {}
    for job in _jobs(run["id"]):
        for step in job.agent_trace:
            seen.setdefault(step["agent"], set()).add(frozenset(step))
    assert seen == {agent: {frozenset(keys)} for agent, keys in golden.items()}

    _with_checklist(monkeypatch)
    monkeypatch.setattr(resolver, "genai_deviations", lambda p: {
        "findings": [], "notes": "", "model": "mock", "usage": {}})
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template("post_generation"))
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    jobs = {j.kind: j for j in _jobs(run["id"])}
    assert set(jobs["reconcile"].agent_trace[0]) == {"agent", "model", "ms", "tokens_in",
                                                     "tokens_out", "flagged", "revised"}
    deviation = set(jobs["deviation"].agent_trace[0])
    assert "call" not in deviation
    assert {"agent", "model", "ms", "tokens_in", "tokens_out", "items"} <= deviation


def test_token_usage_carries_attempts_when_known(wired, analyst_headers, monkeypatch,
                                                 captured_audit):
    monkeypatch.setattr(resolver, "genai_extract", lambda payload: {
        "facts": FAKE_FACTS, "parse_ok": True, "model": "served-x",
        "usage": {"input_tokens": 40, "output_tokens": 20}, "call": CALL("extract")})
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        worker.drain()
    completed = [e for e in captured_audit if e["action"] == "run.section_completed"]
    assert completed
    for event in completed:
        usage = {u["agent"]: u for u in event["detail"]["token_usage"]}
        assert usage["extraction"]["call"] == CALL("extract")
        # where genai recorded no call there is none: never a guessed "1 attempt"
        assert "call" not in usage["summarisation"]


# ------------------------------------------------------ a failed section

def test_a_failed_section_keeps_its_partial_trace(wired, analyst_headers, monkeypatch):
    """The calls a section made before it failed were made and billed, so they
    stay on its trace and count in the run's agent calls (ADR-0006)."""
    monkeypatch.setattr(resolver, "genai_extract", lambda payload: {
        "facts": FAKE_FACTS, "parse_ok": True, "model": "served-x",
        "usage": {"input_tokens": 40, "output_tokens": 20}, "call": CALL("extract")})

    def failing(payload):
        if payload["layers"]["section_prompt"].startswith("Analyse"):
            raise RuntimeError("model endpoint unavailable")
        return {"content": "ok content", "model": "mock", "usage": {},
                "untraceable_numbers": []}

    monkeypatch.setattr(resolver, "genai_generate", failing)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        state = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
    fin = next(s for s in state["sections"] if s["section_code"] == "financial_analysis")
    assert fin["status"] == "failed" and "unavailable" in fin["error"]
    assert [t["agent"] for t in fin["agent_trace"]] == ["extraction"]
    assert fin["agent_trace"][0]["call"] == CALL("extract")
    assert (fin["tokens_in"], fin["tokens_out"]) == (40, 20)
    assert state["usage"]["agent_calls"] == sum(len(s["agent_trace"])
                                                for s in state["sections"])
    assert state["usage"]["tokens_in"] >= 40


def test_failure_fields_carry_codes_only():
    from cam.common.failures import failure_fields
    job = SimpleNamespace(id="job-1", kind="initial", attempts=2)
    details = {"attempts": 4, "reason": "status", "status": 529, "code": "overloaded_error",
               "request_id": "req-1", "message": UPSTREAM}
    exc = ApiError(502, "genai_upstream_error",
                   f"model endpoint returned 529 (overloaded_error) after 4 attempts {UPSTREAM}",
                   details)
    fields = failure_fields(exc, job=job, cause="exception")
    assert fields == {"job_id": "job-1", "kind": "initial", "cause": "exception", "claims": 2,
                      "error_type": "ApiError",
                      "upstream": {"reason": "status", "status": 529,
                                   "code": "overloaded_error", "attempts": 4,
                                   "request_id": "req-1"}}
    # details that arrive from another service are checked, never trusted
    junk = ApiError(502, "genai_upstream_error", "x", {
        "attempts": 3, "reason": "timeout", "status": "529", "code": UPSTREAM,
        "request_id": UPSTREAM})
    assert failure_fields(junk, cause="exception")["upstream"] == {
        "reason": "timeout", "status": None, "code": None, "attempts": 3, "request_id": None}
    # an error with no call details has no upstream block at all
    assert "upstream" not in failure_fields(ApiError(404, "not_found", "x"), cause="exception")
    assert "upstream" not in failure_fields(ApiError(502, "x", "y", {"reason": UPSTREAM,
                                                                      "attempts": 1}),
                                            cause="exception")
    assert failure_fields(RuntimeError(UPSTREAM), cause="exception") == {
        "cause": "exception", "error_type": "RuntimeError"}
    # the reaper's case: no exception, and a row rather than an object
    assert failure_fields(job={"id": "job-2", "kind": "policy", "attempts": 3},
                          cause="lease_expired") == {
        "job_id": "job-2", "kind": "policy", "cause": "lease_expired", "claims": 3}
    for result in (fields, failure_fields(RuntimeError(UPSTREAM), job=job, cause="exception")):
        assert UPSTREAM not in json.dumps(result)


# --------------------------------------- the real path, from provider to trail

class _ToGenai:
    """A gateway client that delivers the worker's /api/genai/* calls to the
    genai app in-process. Nothing else is routed: any other use fails, and the
    callers that make one fail open."""

    def __init__(self, settings, timeout: float = 120.0):
        from cam.services.genai import main as genai_main
        self._client = TestClient(genai_main.app)

    def __enter__(self):
        self._client.__enter__()
        return self

    def __exit__(self, *exc):
        return self._client.__exit__(*exc)

    def post(self, path, **kw):
        return self._client.post(path, **kw)


@pytest.fixture
def live_genai(wired, monkeypatch):
    """The summarisation call goes the whole real way: resolver, gateway
    envelope, genai app, retry point, provider. The provider's endpoint is the
    scripted handler a test installs."""
    from cam.services.genai import main as genai_main
    from cam.services.genai import providers
    monkeypatch.setattr(resolver, "genai_generate", REAL_GENERATE)
    monkeypatch.setattr(resolver, "gateway_client", _ToGenai)
    monkeypatch.setattr(genai_main, "_load_overrides", lambda: {})

    def install(handler, kind: str = "openai"):
        if kind == "anthropic":
            anthropic = pytest.importorskip("anthropic")
            import anthropic._base_client as base
            http = getattr(base, "httpx2", None) or getattr(base, "httpx")
            monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
            prov = providers.AnthropicProvider(Settings(service_name="genai",
                                                        llm_provider="anthropic",
                                                        genai_model="m1"))
            from tests.test_genai_reliability import as_stream  # replies are streamed (D-23)
            prov.client = prov.client.with_options(
                api_key="test-key", base_url="http://anthropic.invalid",
                http_client=http.Client(transport=http.MockTransport(
                    lambda request: as_stream(handler(request)))))
            assert isinstance(prov.client, anthropic.Anthropic)
        else:
            monkeypatch.setenv("TEST_WORKER_LLM_KEY", "k")
            prov = providers.OpenAICompatibleProvider(Settings(
                service_name="genai", llm_provider="openai",
                genai_base_url="https://llm.example/v1", genai_model="m1",
                genai_api_key_env="TEST_WORKER_LLM_KEY"))
            prov.client = httpx.Client(transport=httpx.MockTransport(handler),
                                       headers=prov.client.headers)
        monkeypatch.setattr(genai_main, "_provider", prov)

    return install


def _overloaded(request):
    return httpx.Response(529, headers={"x-request-id": "req-up"}, json={
        "error": {"code": "overloaded_error", "message": UPSTREAM}})


def test_failed_call_records_codes_not_text(live_genai, analyst_headers, captured_audit):
    live_genai(_overloaded)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    failed = [j for j in _jobs(run["id"]) if j.status == "failed"]
    assert failed
    for job in failed:
        assert job.error == ("genai generate (summarisation agent): model endpoint "
                             "returned 529 (overloaded_error) after 4 attempts")
    events = [e for e in captured_audit if e["action"] == "run.section_failed"]
    assert len(events) == len(failed)
    for event in events:
        assert event["detail"]["upstream"] == {"reason": "status", "status": 529,
                                               "code": "overloaded_error", "attempts": 4,
                                               "request_id": "req-up"}
        assert event["detail"]["error"].endswith("after 4 attempts")
    assert UPSTREAM not in json.dumps(captured_audit, default=str)


@pytest.mark.parametrize("kind", ["openai", "anthropic"])
def test_no_provider_text_reaches_a_log_line(live_genai, analyst_headers, captured_audit,
                                             caplog, kind):
    """D-9 covers logs too. The provider's words are in the error body and in the
    transport's exception, and appear in no record the platform writes: not the
    response, the job row, the trail, or any log line, tracebacks included."""
    if kind == "anthropic":
        import anthropic._base_client as base
        http = getattr(base, "httpx2", None) or getattr(base, "httpx")

        def handler(request):
            return http.Response(529, headers={"request-id": "req-up"}, json={
                "type": "error", "error": {"type": "overloaded_error", "message": UPSTREAM}})
    else:
        calls = []

        def handler(request):
            calls.append(request)
            if len(calls) % 2:
                raise httpx.ConnectError(UPSTREAM, request=request)
            return _overloaded(request)

    live_genai(handler, kind)
    for name in ("cam", "anthropic", "httpx", "httpx2", "uvicorn", "fastapi"):
        caplog.set_level(logging.DEBUG, logger=name)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    jobs = _jobs(run["id"])
    assert any(j.status == "failed" for j in jobs)
    assert any("retrying" in r.getMessage() for r in caplog.records)
    formatter = logging.Formatter("%(name)s %(message)s")
    for record in caplog.records:
        assert UPSTREAM not in formatter.format(record), record.name
    assert UPSTREAM not in json.dumps([j.error for j in jobs])
    assert UPSTREAM not in json.dumps(captured_audit, default=str)
