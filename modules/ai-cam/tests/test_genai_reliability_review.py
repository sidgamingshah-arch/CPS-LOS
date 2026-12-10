"""genai's one retry point as the W1 review left it (ADR-0043): an embedding's
batches stop at their shared deadline, the attempt hooks' time is the attempt's
own, nothing is sent once the deadline has passed and an attempt's phases never
outlast it, an Anthropic 200 nobody can read is "unreadable", and the model name
an endpoint reports is kept only when it is a name. Offline throughout: every
endpoint is a scripted double, and the clocks, the sleep and the jitter are
injected where timing is the point."""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import cam.services.genai.main as genai_main
import cam.services.orchestration.main as orch
from cam.common.errors import ApiError
from cam.common.failures import failure_fields
from cam.common.http import raise_for_error
from cam.services.genai import reliability
from cam.services.orchestration import worker
from cam.services.orchestration.models import Run
from tests.test_genai_reliability import (GEN_BODY, UPSTREAM, Script, _fails,  # noqa: F401
                                          _message, _sdk_http, anthropic_provider, clock,
                                          embedder, ok, openai, status)
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import _create_run, wired  # noqa: F401
from tests.test_worker_call_record import _jobs, live_genai  # noqa: F401

TIMEOUT_DETAILS = {"reason": "timeout", "status": None, "code": None, "request_id": None}
UNREADABLE = "model endpoint returned an unreadable response"


def _vectors(request) -> httpx.Response:
    size = len(json.loads(request.content)["input"])
    return httpx.Response(200, json={"data": [{"index": i, "embedding": [1.0, 0.0]}
                                              for i in range(size)]})


def _strings(value):
    """Every string in a JSON-shaped value, keys included, as decoded text: a
    newline in a leaked name is a newline here, not the `\\n` of its encoding."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


# ------------------------------------------ an embedding stops at its deadline

def test_no_embedding_batch_after_the_first_starts_without_room_for_an_attempt(monkeypatch,
                                                                             clock):
    """The route's largest request, 4096 texts in 43 batches, against a transport
    that holds each request to its timeout. Every batch after the first needs the
    shortest attempt's 10 s before the shared deadline, as every retry does, so
    the call stops at the first batch that would not have them: a timeout that
    counts the attempts of every batch before it."""
    starts: list[tuple[float, float]] = []

    def endpoint(first_takes):
        def handler(request):
            budget = sum(request.extensions["timeout"].values())
            starts.append((clock.now, budget))
            took = first_takes if len(starts) == 1 else 0.5
            if took > budget:
                clock.advance(budget)
                raise httpx.ReadTimeout("timed out", request=request)
            clock.advance(took)
            return _vectors(request)
        return handler

    texts = [f"t{i}" for i in range(4096)]
    # the first batch is slow but inside its time, then the endpoint recovers
    deadline = clock.now + 20.0
    err = _fails(lambda: embedder(monkeypatch, endpoint(19.5),
                                  genai_deadline_seconds=20.0).embed(texts))
    assert len(starts) == 1
    assert clock.now <= deadline          # answered inside the deadline, not 20.5 s late
    assert (err.status, err.code) == (502, "genai_upstream_error")
    assert err.message == "embedding endpoint timed out after 1 attempt"
    assert err.details == {"attempts": 1, **TIMEOUT_DETAILS}

    # a quicker first batch: the batches run while 10 s are left, then the call stops
    starts.clear()
    deadline = clock.now + 20.0
    err = _fails(lambda: embedder(monkeypatch, endpoint(2.0),
                                  genai_deadline_seconds=20.0).embed(texts))
    assert len(starts) == 18
    assert all(deadline - began >= 10.0 for began, _ in starts[1:])
    assert all(began + budget <= deadline for began, budget in starts)
    assert clock.now <= deadline
    assert err.message == "embedding endpoint timed out after 18 attempts"
    assert err.details == {"attempts": 18, **TIMEOUT_DETAILS}


def test_the_embed_route_sends_nothing_past_the_callers_budget(monkeypatch, clock,
                                                              service_headers):
    """End to end, as a caller that waits 25 s: a 20 s budget. The endpoint fails
    the first request once and answers each batch in 8 s, so two batches have
    taken three attempts when the third would start with 3 s left. It is never
    sent; the route answers the 502 any timeout gets, counting all three."""
    sent: list[float] = []

    def handler(request):
        sent.append(clock.now)
        if len(sent) == 1:
            return httpx.Response(503, json={"error": {"code": "overloaded"}})
        clock.advance(8.0)
        return _vectors(request)

    monkeypatch.setattr(genai_main, "_embedder", embedder(monkeypatch, handler))
    monkeypatch.setattr(genai_main, "_load_overrides", lambda: {})
    start = clock.now
    with TestClient(genai_main.app) as c:
        r = c.post("/api/genai/embed", json={"texts": [f"t{i}" for i in range(960)]},
                   headers={**service_headers, "X-CAM-Timeout-Seconds": "25"})
    # nothing was sent after the budget, nor with less than the shortest attempt left
    assert sent == [start, start + 1.0, start + 9.0]
    assert all(start + 20.0 - began >= 10.0 for began in sent)
    assert r.status_code == 502, r.text
    error = r.json()["error"]
    assert error["code"] == "genai_upstream_error"
    assert error["message"] == "embedding endpoint timed out after 3 attempts"
    assert error["details"] == {"attempts": 3, **TIMEOUT_DETAILS}
    # ...and what a caller records of it is the timeout, with every attempt counted
    with pytest.raises(ApiError) as ei:
        raise_for_error(r, "genai embed")
    assert failure_fields(ei.value, cause="exception")["upstream"] == {
        "reason": "timeout", "status": None, "code": None, "attempts": 3, "request_id": None}


def test_the_first_embedding_batch_keeps_its_own_rule(monkeypatch, clock):
    """The floor holds for the batches after the first, as it holds for every
    retry. The first batch, like the first attempt of any call, runs with the
    time there is."""
    budgets: list[float] = []

    def handler(request):
        budgets.append(sum(request.extensions["timeout"].values()))
        clock.advance(1.0)
        return _vectors(request)

    result = embedder(monkeypatch, handler, genai_deadline_seconds=5.0).embed(["a"])
    assert budgets == [pytest.approx(5.0)] and result.call["attempts"] == 1
    # a second batch would start with 4 s left, less than the shortest attempt
    budgets.clear()
    err = _fails(lambda: embedder(monkeypatch, handler, genai_deadline_seconds=5.0)
                 .embed([f"t{i}" for i in range(97)]))
    assert budgets == [pytest.approx(5.0)]
    assert err.message == "embedding endpoint timed out after 1 attempt"


# -------------------------------------- the hooks' time is the attempt's own

def test_time_spent_in_the_attempt_hooks_comes_out_of_the_attempt(monkeypatch, clock):
    """A hook that takes 60 s, on a 150 s deadline. The hooks run first, so the
    time left is measured after them: the attempt is given only that, and the
    floor applies to it. (The stop switch W4 hangs here is read over the network,
    so a hook can be slow.)"""
    def slow(**_context):
        clock.advance(60.0)

    monkeypatch.setattr(reliability, "attempt_hooks", [slow])
    seen: list[tuple[float, float]] = []

    def recording(answer):
        def handler(request):
            seen.append((clock.now, sum(request.extensions["timeout"].values())))
            return answer()
        return handler

    start = clock.now
    openai(monkeypatch, recording(ok)).generate({}, "s", "u")
    (began, budget), = seen
    assert began == start + 60.0
    assert budget == pytest.approx(90.0)          # what is left, not the 120 s cap
    assert began + budget == pytest.approx(start + 150.0)

    # an endpoint that keeps failing: each retry's hook takes its 60 s first, and
    # the attempt that would follow the third, with no time left, is never sent
    seen.clear()
    start = clock.now
    err = _fails(lambda: openai(monkeypatch, recording(lambda: status(503)))
                 .generate({}, "s", "u"))
    assert [began - start for began, _ in seen] == [60.0, 121.0]
    for began, budget in seen:
        assert start + 150.0 - began >= 10.0
        assert began + budget <= start + 150.0 + 1e-9
    assert err.message == "model endpoint returned 503 after 2 attempts"

    # a hook that ends the call still ends it with the attempts made before it
    def stop_second(**context):
        if context["attempt"] == 2:
            raise reliability.UpstreamFailure("stopped", code=reliability.STOPPED_CODE)

    monkeypatch.setattr(reliability, "attempt_hooks", [stop_second])
    script = Script(status(503), ok())
    err = _fails(lambda: openai(monkeypatch, script).generate({}, "s", "u"))
    assert len(script.requests) == 1
    assert (err.status, err.code) == (503, "model_calls_stopped")
    assert err.message == "model calls are stopped after 1 attempt"
    assert err.details["attempts"] == 1


# ----------------------------- nothing after the deadline; phases fit an attempt

def test_nothing_is_sent_once_the_deadline_has_passed(monkeypatch, clock, service_headers):
    """The rules call and the prompt assembly come out of the request's budget,
    so the deadline can pass before the first attempt. Then nothing is sent: the
    call is a timeout with 0 attempts, and says so."""
    script = Script(ok())
    prov = openai(monkeypatch, script)
    err = _fails(lambda: reliability.call(
        lambda timeout: prov._attempt({"model": "m1", "messages": []}, timeout),
        prov.policy, deadline=clock.now - 3.0))
    assert script.requests == []
    assert (err.status, err.code) == (502, "genai_upstream_error")
    assert err.message == "model endpoint timed out before the first attempt"
    assert err.details == {"attempts": 0, **TIMEOUT_DETAILS}
    # what the worker records of it keeps the 0
    assert failure_fields(err, cause="exception")["upstream"] == {
        "reason": "timeout", "status": None, "code": None, "attempts": 0, "request_id": None}
    # the wording belongs to any timeout with no attempt, whichever endpoint
    failure = reliability.UpstreamFailure("timeout")
    assert (reliability.to_api_error(failure, 0, "embedding").message
            == "embedding endpoint timed out before the first attempt")
    assert (reliability.to_api_error(failure, 1).message
            == "model endpoint timed out after 1 attempt")

    # through the route: the rules took 23 s of a caller's 20 s budget
    real_compose = genai_main.compose_system

    def slow_rules(*args, **kwargs):
        clock.advance(23.0)
        return real_compose(*args, **kwargs)

    monkeypatch.setattr(genai_main, "compose_system", slow_rules)
    monkeypatch.setattr(genai_main, "_provider", prov)
    monkeypatch.setattr(genai_main, "_load_overrides", lambda: {})
    with TestClient(genai_main.app) as c:
        r = c.post("/api/genai/generate", json=GEN_BODY,
                   headers={**service_headers, "X-CAM-Timeout-Seconds": "25"})
    assert script.requests == []
    assert r.status_code == 502, r.text
    assert r.json()["error"]["message"] == "model endpoint timed out before the first attempt"
    assert r.json()["error"]["details"] == {"attempts": 0, **TIMEOUT_DETAILS}


def test_an_attempts_phases_never_outlast_it(monkeypatch, clock):
    """Each phase is timed on its own, so only their sum bounds an attempt. Below
    2 s the read phase is floored at half the total, not at a second, which had
    the four adding up to more than the attempt."""
    for total in (1.0, 1.5, 2.0, 10.0, 60.0, 150.0):
        phases = reliability.phase_timeouts(total)
        assert set(phases) == {"connect", "read", "write", "pool"}
        assert all(seconds > 0 for seconds in phases.values()), (total, phases)
        assert sum(phases.values()) <= total + 1e-9, (total, phases)
    assert reliability.phase_timeouts(1.0) == {"connect": 0.25, "read": 0.5, "write": 0.125,
                                               "pool": 0.125}
    # the shortest attempt handed out, a second, is a second at the transport too
    script = Script(ok())
    prov = openai(monkeypatch, script)
    reliability.call(lambda timeout: prov._attempt({"model": "m1", "messages": []}, timeout),
                     prov.policy, deadline=clock.now + 0.5)
    assert sum(script.timeouts[0].values()) == pytest.approx(1.0)


# ------------------------------- an Anthropic 200 nobody can read is unreadable

ANTHROPIC_UNREADABLE = {
    "html": lambda http: http.Response(200, headers={"content-type": "text/html"},
                                       text=f"<html>{UPSTREAM}</html>"),
    "bad json": lambda http: http.Response(200, headers={"content-type": "application/json"},
                                           content=f'{{"id": "msg_1", "content": [{UPSTREAM}'
                                           .encode()),
    "json list": lambda http: http.Response(200, json=[UPSTREAM]),
}


@pytest.mark.parametrize("shape", sorted(ANTHROPIC_UNREADABLE))
def test_an_unreadable_anthropic_200_is_unreadable_and_never_retried(monkeypatch, clock,
                                                                    service_headers, shape):
    """Through the real SDK, its transport scripted. The SDK hands back an HTML
    page as a str and a JSON list as a list, and raises JSONDecodeError for a
    body that is not JSON: each is the 502 the httpx paths give, after one
    attempt, with codes and no words of the body."""
    http = _sdk_http()
    seen = []

    def handler(request):
        seen.append(request)
        return ANTHROPIC_UNREADABLE[shape](http)

    monkeypatch.setattr(genai_main, "_provider", anthropic_provider(monkeypatch, handler))
    monkeypatch.setattr(genai_main, "_load_overrides", lambda: {})
    with TestClient(genai_main.app, raise_server_exceptions=False) as c:
        r = c.post("/api/genai/generate", json=GEN_BODY, headers=service_headers)
    assert r.status_code == 502, r.text
    error = r.json()["error"]
    assert (error["code"], error["message"]) == ("genai_upstream_error", UNREADABLE)
    assert error["details"] == {"attempts": 1, "reason": "unreadable", "status": 200,
                                "code": None, "request_id": None}
    assert len(seen) == 1 and clock.sleeps == []
    assert UPSTREAM not in r.text


_REPLY = {"id": "msg_1", "type": "message", "role": "assistant", "model": "reported-x",
          "stop_reason": "end_turn", "stop_sequence": None,
          "content": [{"type": "text", "text": "drafted"}],
          "usage": {"input_tokens": 9, "output_tokens": 4}}


@pytest.mark.parametrize("change", ["no content", "no stop_reason", "no usage",
                                    "counts that are not numbers", "a text block without text"])
def test_an_anthropic_reply_without_its_shape_is_unreadable(monkeypatch, clock, change):
    """A JSON object the SDK accepts but that is not a reply: the SDK leaves what
    the body left out as None, where the success path would have failed on it."""
    body = json.loads(json.dumps(_REPLY))
    if change.startswith("no "):
        del body[change[3:]]
    elif change == "counts that are not numbers":
        body["usage"]["input_tokens"] = "many"
    else:
        body["content"] = [{"type": "text"}]
    http = _sdk_http()
    seen = []

    def handler(request):
        seen.append(request)
        return http.Response(200, headers={"request-id": "req_shape"}, json=body)

    err = _fails(lambda: anthropic_provider(monkeypatch, handler).generate({}, "s", "u"))
    assert len(seen) == 1
    assert (err.status, err.code, err.message) == (502, "genai_upstream_error", UNREADABLE)
    assert err.details == {"attempts": 1, "reason": "unreadable", "status": 200,
                           "code": None, "request_id": "req_shape"}
    # what the reply needs, it has: a reply that is whole still reads
    assert anthropic_provider(monkeypatch, lambda request: _message()).generate(
        {}, "s", "u").content == "drafted"


def test_the_sdks_parse_error_is_never_read(monkeypatch, clock):
    """A body the SDK cannot parse surfaces as its JSONDecodeError, whose text
    quotes the body. It is classified by its type alone."""
    class Quoting(ValueError):
        def __str__(self):
            raise AssertionError("the exception's text was read")

        __repr__ = __str__

    def create(**kwargs):
        raise Quoting()

    prov = anthropic_provider(monkeypatch, lambda request: pytest.fail("no request is sent"))
    prov.client = SimpleNamespace(messages=SimpleNamespace(create=create))
    err = _fails(lambda: prov.generate({}, "s", "u"))
    assert (err.message, err.details["reason"], err.details["attempts"]) == (UNREADABLE,
                                                                            "unreadable", 1)


def test_an_unreadable_anthropic_reply_reaches_the_failure_event(live_genai, analyst_headers,
                                                                 captured_audit):
    """The whole way: provider, retry point, genai's envelope, the worker. The
    section fails with the unreadable text, and its failure event carries the
    call's codes as `upstream`."""
    http = _sdk_http()
    live_genai(lambda request: http.Response(200, headers={"content-type": "text/html"},
                                             text=f"<html>{UPSTREAM}</html>"), "anthropic")
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    failed = [j for j in _jobs(run["id"]) if j.status == "failed"]
    assert failed
    for job in failed:
        assert job.error == f"genai generate (summarisation agent): {UNREADABLE}"
    events = [e for e in captured_audit if e["action"] == "run.section_failed"]
    assert len(events) == len(failed)
    for event in events:
        assert event["detail"]["upstream"] == {"reason": "unreadable", "status": 200,
                                               "code": None, "attempts": 1,
                                               "request_id": None}
    assert UPSTREAM not in json.dumps(captured_audit, default=str)


# -------------------------- the endpoint's own model name, only when it is a name

NOT_NAMES = {"300 characters": "m" * 300,
             "spaces and newlines": "the model that\nanswered says\tso"}


def _answering(kind: str, served: str):
    """An endpoint whose every reply names `served` as its model."""
    if kind == "anthropic":
        return lambda request: _message(model=served)
    return lambda request: ok("Drafted.", model=served)


@pytest.mark.parametrize("kind", ["openai", "anthropic"])
@pytest.mark.parametrize("label", sorted(NOT_NAMES))
def test_a_reported_model_that_is_not_a_name_gives_way_to_the_requested_one(
        monkeypatch, clock, service_headers, kind, label):
    served = NOT_NAMES[label]
    make = anthropic_provider if kind == "anthropic" else openai
    result = make(monkeypatch, _answering(kind, served)).generate({}, "s", "u")
    assert result.model == "m1"
    assert result.call["requested_model"] == "m1" and "reported_model" not in result.call
    monkeypatch.setattr(genai_main, "_provider", make(monkeypatch, _answering(kind, served)))
    monkeypatch.setattr(genai_main, "_load_overrides", lambda: {})
    with TestClient(genai_main.app) as c:
        r = c.post("/api/genai/generate", json=GEN_BODY, headers=service_headers)
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "m1"
    assert not any(served in text for text in _strings(r.json()))
    # a name that is one is still the endpoint's own, as before
    named = make(monkeypatch, _answering(kind, "served-m1.2")).generate({}, "s", "u")
    assert named.model == "served-m1.2" and named.call["reported_model"] == "served-m1.2"


@pytest.mark.parametrize("kind", ["openai", "anthropic"])
@pytest.mark.parametrize("label", sorted(NOT_NAMES))
def test_the_run_records_the_requested_name_wherever_the_model_is_named(
        live_genai, analyst_headers, captured_audit, caplog, kind, label):
    """What the worker copies from genai's `model`: the trace, the section's
    token usage, the run's model identity and the agent-tokens INFO line. None
    of them carries the endpoint's text."""
    served = NOT_NAMES[label]
    live_genai(_answering(kind, served), kind)
    caplog.set_level(logging.INFO, logger="cam.orchestration.worker")
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    jobs = _jobs(run["id"])
    drafts = [t for j in jobs for t in j.agent_trace if t["agent"] == "summarisation"]
    assert drafts and {t["model"] for t in drafts} == {"m1"}
    assert all("reported_model" not in t["call"] for t in drafts)
    usage = [u for e in captured_audit if e["action"] == "run.section_completed"
             for u in e["detail"]["token_usage"] if u["agent"] == "summarisation"]
    assert usage and {u["model"] for u in usage} == {"m1"}
    with orch.SessionLocal() as db:
        assert db.get(Run, run["id"]).model_identity == "m1"
    lines = [r.getMessage() for r in caplog.records
             if r.getMessage().startswith("agent-tokens") and " agent=summarisation " in
             r.getMessage()]
    assert lines and all(" model=m1 " in line for line in lines)
    assert not any(served in text for text in _strings([j.agent_trace for j in jobs]))
    assert not any(served in text for text in _strings(captured_audit))
    assert not any(served in record.getMessage() for record in caplog.records)
