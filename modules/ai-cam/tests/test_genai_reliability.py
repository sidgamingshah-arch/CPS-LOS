"""genai's one retry point for model calls (ADR-0043): what is retried, how long
it waits, how long each attempt may take, what a failure says, and what every live
call records. Offline throughout: every provider is a scripted double, and the
monotonic clock, the wall clock, the sleep and the jitter are injected."""
from __future__ import annotations

import ast
import email.utils
import inspect
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import cam
import cam.services.genai.main as genai_main
from cam.common.config import Settings
from cam.common.errors import ApiError
from cam.services.genai import providers, reliability

REFUSAL = "the model declined this request; section flagged for manual drafting"
UPSTREAM = "UPSTREAM TEXT THAT MUST NOT LEAK"

GEN_BODY = {"mode": "section",
            "layers": {"section_prompt": "Analyse the financial performance."},
            "placeholders": {"borrower_name": "Acme Steel Ltd"},
            "grounding_docs": [{"doctype_code": "audited_financials", "label": "FY2025",
                                "text": "Revenue was 4,210 in FY2025."}]}


class FakeClock:
    """The monotonic clock, the wall clock and sleep together. Sleeping, or a
    scripted attempt that hangs, moves both clocks."""

    def __init__(self, now: float = 1_000.0, wall: float = 1_800_000_000.0):
        self.now, self.wall = now, wall
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.wall

    def advance(self, seconds: float) -> None:
        self.now += seconds
        self.wall += seconds

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.advance(seconds)


@pytest.fixture
def clock(monkeypatch):
    c = FakeClock()
    monkeypatch.setattr(reliability, "_clock", c.monotonic)
    monkeypatch.setattr(reliability, "_wall", c.time)
    monkeypatch.setattr(reliability, "_sleep", c.sleep)
    # the top of the jitter range unless a test says otherwise, so a delay is exact
    monkeypatch.setattr(reliability, "_rng", lambda: 1.0)
    return c


class Script:
    """A scripted endpoint: one step per request, the last one repeated. A step is
    a response, an exception to raise, or a callable taking the request. Each
    request is kept, with the timeout httpx was handed for it."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests: list = []

    @property
    def timeouts(self) -> list[dict]:
        return [r.extensions.get("timeout") for r in self.requests]

    def __call__(self, request):
        self.requests.append(request)
        step = self.steps[min(len(self.requests), len(self.steps)) - 1]
        if callable(step):
            step = step(request)
        if isinstance(step, Exception):
            raise step
        return step


def hang(clock: FakeClock):
    """An attempt that waits out its whole timeout and then times out."""
    def step(request):
        clock.advance(sum(request.extensions["timeout"].values()))
        return httpx.ReadTimeout("timed out", request=request)
    return step


def ok(content: str = "ok", *, model: str | None = "m1-served", headers=None,
       body_id: str | None = None, finish: str = "stop") -> httpx.Response:
    body: dict = {"choices": [{"index": 0, "finish_reason": finish,
                               "message": {"role": "assistant", "content": content}}],
                  "usage": {"prompt_tokens": 7, "completion_tokens": 3}}
    if model is not None:
        body["model"] = model
    if body_id:
        body["id"] = body_id
    return httpx.Response(200, json=body, headers=headers or {})


def status(code: int, *, error_code: str | None = None, headers=None) -> httpx.Response:
    error = {"message": UPSTREAM}
    if error_code:
        error["code"] = error_code
    return httpx.Response(code, json={"error": error}, headers=headers or {})


def _settings(**kw) -> Settings:
    base = dict(service_name="genai", llm_provider="openai",
                genai_base_url="https://llm.example/v1", genai_model="m1",
                genai_api_key_env="TEST_RELIABILITY_KEY", genai_timeout_seconds=120.0,
                genai_deadline_seconds=150.0, genai_max_attempts=4)
    base.update(kw)
    return Settings(**base)


def openai(monkeypatch, handler, **kw):
    monkeypatch.setenv("TEST_RELIABILITY_KEY", "secret-key")
    prov = providers.OpenAICompatibleProvider(_settings(**kw))
    prov.client = httpx.Client(transport=httpx.MockTransport(handler),
                               headers=prov.client.headers)
    return prov


def azure(monkeypatch, handler, **kw):
    monkeypatch.setenv("TEST_RELIABILITY_KEY", "az-key")
    prov = providers.AzureOpenAIProvider(_settings(
        llm_provider="azure", azure_openai_endpoint="https://res.example",
        genai_model="deployment-a", azure_openai_api_key_env="TEST_RELIABILITY_KEY", **kw))
    prov.client = httpx.Client(transport=httpx.MockTransport(handler),
                               headers=prov.client.headers)
    return prov


def embedder(monkeypatch, handler, **kw):
    monkeypatch.setenv("TEST_RELIABILITY_KEY", "emb-key")
    emb = providers.OpenAIEmbedder(_settings(
        genai_embed_provider="openai", genai_embed_model="embed-model",
        genai_embed_base_url="https://llm.example/v1",
        genai_embed_api_key_env="TEST_RELIABILITY_KEY", **kw))
    emb.client = httpx.Client(transport=httpx.MockTransport(handler),
                              headers=emb.client.headers)
    return emb


def _fails(call) -> ApiError:
    with pytest.raises(ApiError) as ei:
        call()
    return ei.value


# ------------------------------------------------------------ what is retried

@pytest.mark.parametrize("code", [429, 500, 502, 503, 504, 529])
def test_retryable_statuses_are_retried(monkeypatch, clock, code):
    script = Script(status(code), ok())
    result = openai(monkeypatch, script).generate({}, "s", "u")
    assert len(script.requests) == 2
    assert result.call["attempts"] == 2
    assert result.content == "ok"


@pytest.mark.parametrize("code", [400, 401, 403, 404, 413, 422])
def test_non_retryable_statuses_are_never_retried(monkeypatch, clock, code):
    script = Script(status(code), ok())
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 1 and clock.sleeps == []
    # a 413 says the prompt is longer than the model accepts (D-19): the caller
    # can split it, so it is answered with its own code, and never retried
    assert (err.status, err.code) == ((413, "prompt_too_long") if code == 413
                                      else (502, "genai_upstream_error"))
    assert err.details["attempts"] == 1 and err.details["status"] == code


def test_408_is_retried_and_409_is_not(monkeypatch, clock):
    script = Script(status(408), ok())
    assert openai(monkeypatch, script).generate({}, "s", "u").call["attempts"] == 2
    # a conflict will conflict again; the SDK used to retry it, this does not
    script = Script(status(409), ok())
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 1 and err.details["status"] == 409


def test_content_filter_refusal_and_unreadable_body_are_not_retried(monkeypatch, clock):
    # a content filter is the model's answer, not an outage
    script = Script(ok("", finish="content_filter"), ok())
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 1
    assert (err.code, err.message) == ("model_refusal", REFUSAL)
    # a 200 nobody can read would be read the same way the next time
    script = Script(httpx.Response(200, text="<html>a gateway page</html>"), ok())
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 1
    assert err.message == "model endpoint returned an unreadable response"
    # the provider says a retry cannot help
    script = Script(status(503, headers={"x-should-retry": "false"}), ok())
    _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 1
    # an embedding reply with the wrong number of vectors
    script = Script(httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]}))
    err = _fails(lambda: embedder(monkeypatch, script).embed(["a", "b"]))
    assert len(script.requests) == 1
    assert err.message == "embedding endpoint returned a mismatched vector count"
    assert clock.sleeps == []


def test_timeouts_and_connection_errors_are_retried_and_counted(monkeypatch, clock):
    script = Script(lambda r: httpx.ReadTimeout("slow", request=r),
                    lambda r: httpx.ConnectError("refused", request=r), ok())
    result = openai(monkeypatch, script).generate({}, "s", "u")
    assert len(script.requests) == 3 and result.call["attempts"] == 3
    # ...and when they never stop, the message says which, and how many attempts
    script = Script(lambda r: httpx.ConnectError("refused", request=r))
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert err.message == "model endpoint unreachable after 4 attempts"
    assert err.details["reason"] == "connection" and len(script.requests) == 4
    script = Script(lambda r: httpx.ReadTimeout("slow", request=r))
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert err.message == "model endpoint timed out after 4 attempts"
    assert err.details["reason"] == "timeout"


def test_attempt_cap_stops_and_message_counts_attempts(monkeypatch, clock):
    script = Script(status(503))
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 4
    assert err.message == "model endpoint returned 503 after 4 attempts"
    assert err.details["attempts"] == 4
    # the operator's way to switch retries off: one attempt
    script = Script(status(503), ok())
    err = _fails(lambda: openai(monkeypatch, script, genai_max_attempts=1)
                 .generate({}, "s", "u"))
    assert len(script.requests) == 1
    assert err.message == "model endpoint returned 503 after 1 attempt"


# ----------------------------------------------------- how long it waits

def test_backoff_is_jittered_exponential_and_capped(monkeypatch, clock):
    draws = iter([0.0, 1.0, 0.5, 1.0, 1.0, 1.0, 1.0])
    monkeypatch.setattr(reliability, "_rng", lambda: next(draws))
    script = Script(status(503))
    _fails(lambda: openai(monkeypatch, script, genai_max_attempts=8,
                          genai_deadline_seconds=160.0).generate({}, "s", "u"))
    assert len(script.requests) == 8
    # 1 s doubling, times a factor between a half and one, never above 20 s
    assert clock.sleeps == [0.5, 2.0, 3.0, 8.0, 16.0, 20.0, 20.0]


def test_retry_after_seconds_date_and_ms_are_honoured(monkeypatch, clock):
    cases = (
        ({"retry-after": email.utils.formatdate(clock.wall + 12, usegmt=True)}, 12.0),
        ({"retry-after": "7"}, 7.0),
        ({"retry-after-ms": "1500"}, 1.5),
        ({"retry-after-ms": "2500", "retry-after": "9"}, 2.5),   # ms is read first
        ({"retry-after": "0"}, 0.5),                             # never sooner than 0.5 s
    )
    for headers, expected in cases:
        clock.sleeps.clear()
        script = Script(status(429, headers=headers), ok())
        assert openai(monkeypatch, script).generate({}, "s", "u").call["attempts"] == 2
        assert clock.sleeps == [pytest.approx(expected)], headers


def test_retry_after_that_does_not_fit_fails_fast(monkeypatch, clock):
    for asked in ("31", "500"):
        script = Script(status(429, headers={"retry-after": asked}), ok())
        err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
        assert len(script.requests) == 1 and clock.sleeps == []
        assert err.details["status"] == 429
    # 20 s is honoured in general, but not with 25 s left: the shortest attempt
    # would not fit after it, and retrying sooner than asked is not an option

    def slow_429(request):
        clock.advance(125)
        return status(429, headers={"retry-after": "20"})

    script = Script(slow_429, ok())
    _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 1 and clock.sleeps == []


def test_retry_after_non_ascii_or_negative_is_ignored(monkeypatch, clock):
    now = clock.time()
    for value in ("²", "٣", "-5", "five", "1e3", "3.5.1",
                  email.utils.formatdate(now - 60, usegmt=True)):
        assert reliability.parse_retry_after({"retry-after": value}, now) is None, value
    assert reliability.parse_retry_after({"retry-after-ms": "٣٠"}, now) is None
    # through a provider: the header is ignored and the ordinary backoff applies
    for raw in ("²".encode(), b"-5"):
        clock.sleeps.clear()
        script = Script(httpx.Response(429, headers=[(b"retry-after", raw)],
                                       json={"error": {}}), ok())
        assert openai(monkeypatch, script).generate({}, "s", "u").call["attempts"] == 2
        assert clock.sleeps == [1.0]


# ---------------------------------------------- how long each attempt may take

def test_per_attempt_timeout_is_min_of_setting_and_remaining_budget(monkeypatch, clock):
    script = Script(hang(clock), ok())
    # the attempt cap as reliability.call applies it to a policy that has one
    # (the embedders'); model calls give an attempt the whole deadline (D-23)
    prov = openai(monkeypatch, script, genai_deadline_seconds=150.0)
    result = prov._call({}, "s", "u", policy=prov.policy)
    first, second = (sum(t.values()) for t in script.timeouts)
    # the attempt cap of 120 s first; then 150 s in all, less the 120 s spent
    # hanging and the 1 s backoff
    assert first == pytest.approx(120.0)
    assert second == pytest.approx(29.0)
    assert result.call["attempts"] == 2


def test_no_attempt_starts_below_the_floor(monkeypatch, clock):
    script = Script(hang(clock), ok())
    prov = openai(monkeypatch, script, genai_timeout_seconds=145.0,
                  genai_deadline_seconds=150.0)
    err = _fails(lambda: prov._call({}, "s", "u", policy=prov.policy))
    # 5 s left after the first attempt is less than the 10 s shortest attempt
    assert len(script.requests) == 1 and clock.sleeps == []
    assert err.message == "model endpoint timed out after 1 attempt"
    # with a 4 s attempt cap the shortest attempt is 4 s, not 10 s
    script = Script(hang(clock))
    prov = openai(monkeypatch, script, genai_timeout_seconds=4.0, genai_deadline_seconds=10.0)
    err = _fails(lambda: prov._call({}, "s", "u", policy=prov.policy))
    assert [sum(t.values()) for t in script.timeouts] == [pytest.approx(4.0)] * 2
    assert err.message == "model endpoint timed out after 2 attempts"


def test_attempt_phase_timeouts_sum_to_the_time_left(monkeypatch, clock):
    for total in (2.0, 5.0, 10.0, 20.0, 29.25, 50.0, 100.0, 120.0, 150.0):
        phases = reliability.phase_timeouts(total)
        assert set(phases) == {"connect", "read", "write", "pool"}
        assert phases["connect"] == pytest.approx(min(10.0, total / 4))
        assert phases["pool"] == pytest.approx(min(5.0, total / 8))
        assert phases["write"] == pytest.approx(min(10.0, total / 8))
        assert phases["read"] >= 1.0
        # each phase is timed separately, so only their sum bounds the attempt
        assert sum(phases.values()) == pytest.approx(total), total
    # below 2 s the read phase is floored at half the total, so the sum still fits
    assert reliability.phase_timeouts(1.0)["read"] == 0.5
    assert sum(reliability.phase_timeouts(1.0).values()) == pytest.approx(1.0)
    # ...and what the transport is handed is exactly that split
    script = Script(ok())
    prov = openai(monkeypatch, script, genai_timeout_seconds=60.0)
    prov._call({}, "s", "u", policy=prov.policy)
    assert script.timeouts[0] == {"connect": 10.0, "read": 37.5, "write": 7.5,
                                  "pool": 5.0}


def test_caller_timeout_header_shrinks_the_budget(monkeypatch, clock, service_headers):
    script = Script(ok())
    monkeypatch.setattr(genai_main, "_provider",
                        openai(monkeypatch, script, genai_deadline_seconds=150.0))
    monkeypatch.setattr(genai_main, "_load_overrides", lambda: {})
    monkeypatch.setattr(genai_main.settings, "genai_deadline_seconds", 150.0)
    with TestClient(genai_main.app) as c:
        r = c.post("/api/genai/generate", json=GEN_BODY,
                   headers={**service_headers, "X-CAM-Timeout-Seconds": "60"})
        assert r.status_code == 200, r.text
        assert c.post("/api/genai/generate", json=GEN_BODY,
                      headers=service_headers).status_code == 200
    # the caller waits 60 s; genai keeps 10 s of that back for its own reply
    assert sum(script.timeouts[0].values()) == pytest.approx(50.0)
    # no header: the whole 150 s deadline is the attempt's (D-23)
    assert sum(script.timeouts[1].values()) == pytest.approx(150.0)


def test_a_short_caller_timeout_keeps_a_proportional_margin(monkeypatch, clock,
                                                            service_headers):
    from cam.common.http import CALLER_TIMEOUT_HEADER, caller_margin
    assert CALLER_TIMEOUT_HEADER == "X-CAM-Timeout-Seconds"
    # a fifth of the caller's wait, between 1 and 10 s
    assert (caller_margin(25), caller_margin(110), caller_margin(2)) == (5.0, 10.0, 1.0)
    # tagging's 25 s leaves 20 s: room for a retry, where a fixed 10 s left one try
    assert reliability.call_budget(150.0, 25.0) == 20.0
    assert reliability.call_budget(150.0, 110.0) == 100.0
    assert reliability.call_budget(150.0, 600.0) == 150.0    # the setting still caps it
    assert reliability.call_budget(150.0, 1.0) == 1.0        # floored at a second
    assert reliability.call_budget(150.0, None) == 150.0
    # an unreadable header is no header
    for raw in (b"", b"abc", b"-5", b"0", b"nan", "٣٠".encode()):
        assert reliability.parse_caller_timeout(raw) is None, raw
    assert reliability.parse_caller_timeout(b"25") == 25.0
    # ...and end to end, through the header tagging sends
    script = Script(ok())
    monkeypatch.setattr(genai_main, "_provider", openai(monkeypatch, script))
    monkeypatch.setattr(genai_main, "_load_overrides", lambda: {})
    with TestClient(genai_main.app) as c:
        assert c.post("/api/genai/generate", json=GEN_BODY,
                      headers={**service_headers, CALLER_TIMEOUT_HEADER: "25"}
                      ).status_code == 200
    assert sum(script.timeouts[0].values()) == pytest.approx(20.0)


# --------------------------------------------------- what a failure says

def test_error_text_carries_status_and_code_never_upstream_text(monkeypatch, clock):
    script = Script(status(400, error_code="invalid_request_error"))
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert err.message == "model endpoint returned 400 (invalid_request_error) after 1 attempt"
    assert err.details == {"attempts": 1, "reason": "status", "status": 400,
                           "code": "invalid_request_error", "request_id": None}
    assert UPSTREAM not in err.message + json.dumps(err.details)
    # error.type stands in where there is no error.code
    script = Script(httpx.Response(400, json={"error": {"type": "invalid_request",
                                                        "message": UPSTREAM}}))
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert err.details["code"] == "invalid_request"
    # an HTML page has no code to report, so none is invented
    script = Script(httpx.Response(502, text=f"<html>{UPSTREAM}</html>"))
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert err.message == "model endpoint returned 502 after 4 attempts"
    assert err.details["code"] is None and UPSTREAM not in json.dumps(err.details)
    # a "code" that is really a sentence is dropped, not quoted
    script = Script(status(400, error_code=UPSTREAM))
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert err.message == "model endpoint returned 400 after 1 attempt"
    assert err.details["code"] is None
    # the embedding endpoint says so
    script = Script(status(400, error_code="bad_input"))
    err = _fails(lambda: embedder(monkeypatch, script).embed(["a"]))
    assert err.message == "embedding endpoint returned 400 (bad_input) after 1 attempt"


# ------------------------------------------------------ what a live call records

def test_request_id_and_reported_model_recorded_openai(monkeypatch, clock):
    script = Script(ok(model="m1-served-7", headers={"x-request-id": "req-abc123"},
                       body_id="chatcmpl-1"))
    result = openai(monkeypatch, script).generate({}, "s", "u")
    assert result.call == {"attempts": 1, "request_id": "req-abc123",
                           "reported_model": "m1-served-7", "requested_model": "m1"}
    assert result.model == "m1-served-7"     # unchanged: the body's model when it names one
    # no header: the body's own id
    result = openai(monkeypatch, Script(ok(body_id="chatcmpl-9"))).generate({}, "s", "u")
    assert result.call["request_id"] == "chatcmpl-9"
    # no model in the body: none is reported, and the result keeps the requested name
    result = openai(monkeypatch, Script(ok(model=None))).generate({}, "s", "u")
    assert "reported_model" not in result.call
    assert result.model == "m1" and result.call["requested_model"] == "m1"
    # an override is what was requested
    result = openai(monkeypatch, Script(ok())).generate(
        {"model_overrides": {"model": "m2"}}, "s", "u")
    assert result.call["requested_model"] == "m2"


def test_azure_reports_body_model_and_keeps_deployment_as_model(monkeypatch, clock):
    all_ids = {"apim-request-id": "apim-1", "x-request-id": "x-1", "x-ms-request-id": "ms-1"}
    result = azure(monkeypatch, Script(ok(model="underlying-x", headers=all_ids,
                                          body_id="body-1"))).generate({}, "s", "u")
    # the deployment stays the model of record, so run.model_identity is unchanged
    assert result.model == "deployment-a"
    assert result.call == {"attempts": 1, "request_id": "apim-1",
                           "reported_model": "underlying-x",
                           "requested_model": "deployment-a"}
    for headers, expected in (({"x-request-id": "x-1", "x-ms-request-id": "ms-1"}, "x-1"),
                              ({"x-ms-request-id": "ms-1"}, "ms-1"), ({}, "body-1")):
        result = azure(monkeypatch, Script(ok(headers=headers, body_id="body-1"))
                       ).generate({}, "s", "u")
        assert result.call["request_id"] == expected


def test_azure_content_filter_400_maps_to_model_refusal_and_is_not_retried(monkeypatch,
                                                                         clock):
    script = Script(status(400, error_code="content_filter"), ok())
    err = _fails(lambda: azure(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 1
    assert (err.status, err.code, err.message) == (502, "model_refusal", REFUSAL)
    assert err.details == {"attempts": 1, "reason": "refusal", "status": 400,
                           "code": "content_filter", "request_id": None}


def test_ids_and_model_names_are_sanitised(monkeypatch, clock):
    from cam.common.failures import safe_code, safe_id
    assert safe_id("req_01-AB.c:d/e@f+g") == "req_01-AB.c:d/e@f+g"
    assert safe_id("x" * 128) == "x" * 128
    for bad in ("", "-leading", "has space", "new\nline", "naïve", "x" * 129,
                None, 42, b"bytes"):
        assert safe_id(bad) is None, bad
    assert safe_code("overloaded_error") == "overloaded_error"
    for bad in ("", "has space", "a" * 65, "tab\t", "é", None, 3.5):
        assert safe_code(bad) is None, bad
    # through a provider: an id or a model name that fails the rule is dropped,
    # never cleaned up into something it was not
    script = Script(ok(model="served <b>model</b>", headers={"x-request-id": "id with spaces"}))
    result = openai(monkeypatch, script).generate({}, "s", "u")
    assert result.call == {"attempts": 1, "requested_model": "m1"}


def test_embeddings_retry_per_batch_under_one_deadline(monkeypatch, clock):
    seen = []

    def handler(request):
        seen.append(request)
        size = len(json.loads(request.content)["input"])
        if len(seen) == 1:
            clock.advance(100)          # the first batch is slow
        if len(seen) == 2:              # the second fails once
            return httpx.Response(503, json={"error": {"code": "overloaded"}})
        return httpx.Response(200, headers={"x-request-id": f"req-{len(seen)}"},
                              json={"model": "embed-served", "data": [
                                  {"index": i, "embedding": [1.0, 0.0]} for i in range(size)]})

    result = embedder(monkeypatch, handler).embed([f"t{i}" for i in range(200)])
    assert [len(json.loads(r.content)["input"]) for r in seen] == [96, 96, 96, 8]
    assert len(result.vectors) == 200
    # attempts added up across batches; the last request id kept
    assert result.call == {"attempts": 4, "request_id": "req-4",
                           "reported_model": "embed-served", "requested_model": "embed-model"}
    # ONE deadline for the call: the batches after the slow one get what is left
    totals = [sum(r.extensions["timeout"].values()) for r in seen]
    assert totals == [pytest.approx(120.0), pytest.approx(50.0),
                      pytest.approx(49.0), pytest.approx(49.0)]


# ------------------------------------------------------------- the Anthropic SDK

def _sdk():
    return pytest.importorskip("anthropic")


def _sdk_http():
    """The http library the INSTALLED SDK is built on, taken from the SDK itself:
    the venv's 1.x is built on httpx2, the locked 0.x on httpx."""
    import anthropic._base_client as base
    return getattr(base, "httpx2", None) or getattr(base, "httpx")


def as_stream(response):
    """A scripted Messages reply as the event stream the provider asks for
    (D-23). A reply that is not a JSON message passes as it is, so a test of an
    unreadable 200 still sends one."""
    http = _sdk_http()
    if response.status_code != 200:
        return response
    try:
        message = json.loads(response.content)
    except ValueError:
        return response
    if not isinstance(message, dict) or message.get("type") != "message":
        return response
    usage = dict(message.get("usage") or {})
    # what the message left out, the stream leaves out too: a reply without
    # content, or a text block without text, stays one
    start = {**message, "stop_reason": None, "stop_sequence": None, "usage": usage}
    if "content" in message:
        start["content"] = []
    events = [("message_start", {"type": "message_start", "message": start})]
    for index, block in enumerate(message.get("content") or []):
        if not isinstance(block, dict):
            continue
        whole = "text" in block
        events.append(("content_block_start", {"type": "content_block_start", "index": index,
                                               "content_block": {**block, **(
                                                   {"text": ""} if whole else {})}}))
        if whole:
            events.append(("content_block_delta", {
                "type": "content_block_delta", "index": index,
                "delta": {"type": "text_delta", "text": block["text"]}}))
        events.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
    events.append(("message_delta", {"type": "message_delta",
                                     "delta": {"stop_reason": message.get("stop_reason"),
                                               "stop_sequence": None},
                                     "usage": usage}))
    events.append(("message_stop", {"type": "message_stop"}))
    body = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)
    headers = {k: v for k, v in response.headers.items()
               if k.lower() not in ("content-type", "content-length")}
    return http.Response(200, headers={**headers, "content-type": "text/event-stream"},
                         content=body.encode())


def anthropic_provider(monkeypatch, handler, **kw):
    anthropic = _sdk()
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    prov = providers.AnthropicProvider(_settings(llm_provider="anthropic", **kw))
    http = _sdk_http()
    # the provider's own client, pointed at a scripted transport: its retry and
    # timeout configuration is the thing under test. Replies are streamed (D-23).
    prov.client = prov.client.with_options(
        api_key="test-key", base_url="http://anthropic.invalid",
        http_client=http.Client(transport=http.MockTransport(
            lambda request: as_stream(handler(request)))))
    assert isinstance(prov.client, anthropic.Anthropic)
    return prov


def _message(*, stop: str = "end_turn", model: str = "reported-x", request_id: str = "req_ok"):
    http = _sdk_http()
    return http.Response(200, headers={"request-id": request_id}, json={
        "id": "msg_1", "type": "message", "role": "assistant", "model": model,
        "stop_reason": stop, "stop_sequence": None,
        "content": [{"type": "text", "text": "drafted"}],
        "usage": {"input_tokens": 9, "output_tokens": 4}})


def test_anthropic_client_built_with_retries_off_and_timeout(monkeypatch):
    anthropic = _sdk()
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    prov = providers.AnthropicProvider(_settings(llm_provider="anthropic",
                                                 genai_timeout_seconds=60.0))
    assert prov.client.max_retries == 0
    timeout = prov.client.timeout
    assert isinstance(timeout, anthropic.Timeout)
    assert (timeout.connect, timeout.read, timeout.write, timeout.pool) == (10.0, 37.5,
                                                                            7.5, 5.0)


def test_installed_sdk_accepts_max_retries_and_timeout():
    anthropic = _sdk()
    assert {"max_retries", "timeout", "http_client"} <= set(
        inspect.signature(anthropic.Anthropic.__init__).parameters)
    client = anthropic.Anthropic(api_key="k", max_retries=0)
    assert "timeout" in inspect.signature(client.messages.create).parameters
    for name in ("APIStatusError", "APIConnectionError", "APITimeoutError", "Timeout"):
        assert hasattr(anthropic, name), name
    assert issubclass(anthropic.APITimeoutError, anthropic.APIConnectionError)


def test_anthropic_status_error_classified_without_its_message(monkeypatch, clock):
    http = _sdk_http()
    seen = []

    def handler(request):
        seen.append(request)
        return http.Response(529, headers={"request-id": "req_ovl"}, json={
            "type": "error", "error": {"type": "overloaded_error", "message": UPSTREAM}})

    err = _fails(lambda: anthropic_provider(monkeypatch, handler).generate({}, "s", "u"))
    # four attempts, all of them ours: the SDK made none of its own
    assert len(seen) == 4
    assert err.message == "model endpoint returned 529 (overloaded_error) after 4 attempts"
    assert err.details == {"attempts": 4, "reason": "status", "status": 529,
                           "code": "overloaded_error", "request_id": "req_ovl"}
    assert UPSTREAM not in err.message + json.dumps(err.details)


def test_anthropic_per_call_timeout_passed(monkeypatch, clock):
    seen = []

    def handler(request):
        seen.append(request)
        return _message()

    result = anthropic_provider(monkeypatch, handler,
                                genai_deadline_seconds=150.0).generate({}, "s", "u")
    # the whole deadline is the attempt's; on a stream the read timeout is the
    # longest silence between two chunks, the 120 s setting (D-23)
    assert seen[0].extensions["timeout"] == {"connect": 10.0, "read": 120.0,
                                             "write": 10.0, "pool": 5.0}
    assert result.model == "reported-x"
    assert result.call == {"attempts": 1, "request_id": "req_ok",
                           "reported_model": "reported-x", "requested_model": "m1"}


def test_anthropic_refusal_not_retried(monkeypatch, clock):
    seen = []

    def handler(request):
        seen.append(request)
        return _message(stop="refusal")

    err = _fails(lambda: anthropic_provider(monkeypatch, handler).generate({}, "s", "u"))
    assert len(seen) == 1
    assert (err.code, err.message) == ("model_refusal", REFUSAL)
    assert err.details["reason"] == "refusal" and err.details["request_id"] == "req_ok"


# --------------------------------------------------------- the seams for W4

def test_the_attempt_hooks_run_before_each_attempt(monkeypatch, clock):
    events = []

    def hook(**context):
        events.append(("hook", context["attempt"], context["endpoint"],
                       context["requested_model"]))

    script = Script(status(503), status(503), ok())

    def recording(request):
        events.append(("request",))
        return script(request)

    monkeypatch.setattr(reliability, "attempt_hooks", [hook])
    openai(monkeypatch, recording).generate({}, "s", "u")
    assert events == [("hook", 1, "model", "m1"), ("request",),
                      ("hook", 2, "model", "m1"), ("request",),
                      ("hook", 3, "model", "m1"), ("request",)]

    # the stop switch's seam: a hook that refuses ends the call before any
    # request is sent, and the refusal is never retried
    def stop(**context):
        raise reliability.UpstreamFailure("stopped", code=reliability.STOPPED_CODE)

    monkeypatch.setattr(reliability, "attempt_hooks", [stop])
    clock.sleeps.clear()
    script = Script(ok())
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert script.requests == [] and clock.sleeps == []
    assert err.code == "model_calls_stopped"
    assert err.details["attempts"] == 0 and err.details["code"] == "model_calls_stopped"
    # ...nor is the reserved code when it comes back from upstream
    monkeypatch.setattr(reliability, "attempt_hooks", [])
    script = Script(status(503, error_code="model_calls_stopped"), ok())
    _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 1


# ------------------------------------------------- deadlines across the hops

def test_call_budget_fits_gateway_and_worker_timeouts():
    from cam.gateway import main as gateway
    from cam.services.orchestration import resolver, worker
    deadline = Settings(service_name="genai").genai_deadline_seconds
    assert deadline == 1800.0
    assert gateway.client.timeout.read == gateway.PROXY_TIMEOUT_SECONDS
    # genai answers before the gateway cuts a model-plane hop, with room for its
    # own work (D-23)
    assert deadline + 15 <= gateway.MODEL_PROXY_TIMEOUT_SECONDS
    # the worker waits longer than the gateway does, so it always hears the answer
    assert resolver.GENAI_CLIENT_TIMEOUT_SECONDS >= gateway.MODEL_PROXY_TIMEOUT_SECONDS
    # ...and a call longer than the lease keeps it: the heartbeat renews it
    assert 0 < worker.JOB_HEARTBEAT_SECONDS < worker.JOB_LEASE_SECONDS


class _Recorder:
    """A gateway client double: records what each POST sent, answers 200."""

    def __init__(self, body: dict):
        self.body, self.sent = body, []

    def __call__(self, settings, timeout: float = 120.0):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, path, json=None, headers=None, **kw):
        self.sent.append((path, dict(headers or {})))
        return httpx.Response(200, json=self.body,
                              request=httpx.Request("POST", "http://gw" + path))


def _genai_posts(tree: ast.AST):
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "post"
                and node.args and isinstance(node.args[0], ast.Constant)
                and str(node.args[0].value).startswith("/api/genai/")):
            yield node.args[0].value, node


def test_every_genai_caller_sends_its_timeout(monkeypatch):
    from cam.common.http import CALLER_TIMEOUT_HEADER
    import cam.services.document.main as doc_main
    import cam.services.master_config.main as mc
    import cam.services.output.main as out_main
    import cam.services.tagging.main as tag_main
    from cam.services.document import embedding, vaf
    from cam.services.orchestration import resolver
    from cam.services.retrieval import resolver as retrieval_resolver

    def sent(module, call, body=None):
        recorder = _Recorder(body or {})
        monkeypatch.setattr(module, "gateway_client", recorder)
        call()
        (path, headers), = recorder.sent
        return path, headers.get(CALLER_TIMEOUT_HEADER)

    # the table in the build spec, R-W1-11: what each caller tells genai it waits
    assert sent(out_main, lambda: out_main.genai_edit({})) == ("/api/genai/edit", "110")
    assert sent(out_main, lambda: out_main._propose_headings([{"section_code": "a"}], ["H"])
                ) == ("/api/genai/map-headings", "50")
    assert sent(tag_main, lambda: tag_main.llm_classify("f.pdf", "t", [{"code": "x"}])
                ) == ("/api/genai/classify", "25")
    assert sent(retrieval_resolver, lambda: retrieval_resolver.read_terms("terms", "site")
                ) == ("/api/genai/read-terms", "50")
    assert sent(mc, lambda: mc.call_genai_generate({})) == ("/api/genai/generate", "110")
    assert sent(resolver, lambda: resolver.genai_rac_criteria({})
                ) == ("/api/genai/rac-criteria", "60")
    # the worker sends none: the deadline setting applies as it stands
    assert sent(resolver, lambda: resolver.genai_generate({})) == ("/api/genai/generate", None)
    embedded = {"embeddings": [[1.0]]}
    assert sent(embedding, lambda: embedding.embed_texts(["a"]), embedded
                ) == ("/api/genai/embed", "110")

    def query():
        with embedding.caller_timeout(embedding.QUERY_TIMEOUT_SECONDS):
            embedding.embed_texts(["a"])

    assert sent(embedding, query, embedded) == ("/api/genai/embed", "60")
    # the query embed and the intake embed each say which they are
    assert "caller_timeout(embedding.QUERY_TIMEOUT_SECONDS)" in inspect.getsource(doc_main.retrieve)
    assert "caller_timeout(embedding.INTAKE_TIMEOUT_SECONDS)" in inspect.getsource(
        vaf.index_document_chunks)

    # and no caller anywhere posts to a model route without saying how long it waits
    unsent = []
    for path in sorted(Path(cam.__file__).parent.rglob("*.py")):
        if "genai" in path.parts or "gateway" in path.parts:
            continue
        for route, node in _genai_posts(ast.parse(path.read_text())):
            if route == "/api/genai/reload":
                continue   # rebuilds the provider; no model is called
            headers = next((kw.value for kw in node.keywords if kw.arg == "headers"), None)
            func = getattr(headers, "func", None)
            if getattr(func, "id", getattr(func, "attr", "")) != "genai_headers":
                unsent.append(f"{path.name}: {route}")
    assert unsent == []
