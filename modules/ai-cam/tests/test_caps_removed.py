"""No platform cap on a model call (D-23): a reply runs to the model's own
maximum, a call's documents fill the model's own window, a call may run 30
minutes, and a reply cut at a length limit is never passed on as complete."""
from __future__ import annotations

import json

import httpx
import pytest

from cam.common import grounding as G
from cam.common import limits
from cam.common.config import Settings
from cam.services.genai import assembly, providers, reliability
from tests.test_genai_reliability import _message, anthropic_provider, openai


def _fails(fn):
    with pytest.raises(Exception) as err:
        fn()
    return err.value


def test_a_claude_call_asks_for_the_models_own_maximum_and_is_streamed(monkeypatch):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return _message()

    prov = anthropic_provider(monkeypatch, handler)
    # what the models endpoint reported for this model
    prov._limits["m1"] = {"context_window_tokens": 1_000_000, "max_output_tokens": 128_000}
    prov.generate({}, "s", "u")
    assert seen[0]["max_tokens"] == 128_000 and seen[0]["stream"] is True


def test_a_claude_call_without_a_reported_maximum_asks_for_the_fallback(monkeypatch):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return _message()

    anthropic_provider(monkeypatch, handler).generate({}, "s", "u")
    assert seen[0]["max_tokens"] == providers.FALLBACK_MAX_OUTPUT_TOKENS


def test_an_old_ceiling_in_the_settings_is_not_read(monkeypatch):
    """CAM_GENAI_MAX_TOKENS=2000 copied from an old example brings no cap back."""
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return _message()

    prov = anthropic_provider(monkeypatch, handler, genai_max_tokens=2000)
    prov._limits["m1"] = {"max_output_tokens": 128_000}
    prov.generate({}, "s", "u")
    assert seen[0]["max_tokens"] == 128_000
    # a prompt that sets its own is still obeyed
    prov.generate({"model_overrides": {"max_tokens": 900}}, "s", "u")
    assert seen[1]["max_tokens"] == 900


@pytest.mark.parametrize("stop", ["max_tokens", "model_context_window_exceeded"])
def test_a_claude_reply_cut_at_a_limit_is_refused_and_not_retried(monkeypatch, stop):
    seen = []

    def handler(request):
        seen.append(request)
        return _message(stop=stop)

    err = _fails(lambda: anthropic_provider(monkeypatch, handler).generate({}, "s", "u"))
    assert len(seen) == 1
    assert err.code == reliability.CUT_OFF_CODE and err.details["reason"] == "cut_off"


def test_an_openai_compatible_call_sends_no_ceiling_and_refuses_a_cut_reply(monkeypatch):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        finish = "length" if len(bodies) > 1 else "stop"
        return httpx.Response(200, json={
            "model": "m1", "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            "choices": [{"message": {"content": "x"}, "finish_reason": finish}]})

    prov = openai(monkeypatch, handler, genai_max_tokens=2000)
    prov.generate({}, "s", "u")
    assert "max_tokens" not in bodies[0]
    err = _fails(lambda: prov.generate({}, "s", "u"))
    assert err.code == reliability.CUT_OFF_CODE


def test_a_vllm_server_reports_its_window(monkeypatch):
    def handler(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "m1", "max_model_len": 131072}]})
        return httpx.Response(404)

    prov = openai(monkeypatch, handler)
    assert prov.model_limits() == {"context_window_tokens": 131072}


def test_a_runs_document_text_is_the_models_window():
    # 1M tokens, less the reserve, at three characters a token
    assert G.window_budget_chars(1_000_000) == (1_000_000 - G.WINDOW_RESERVE_TOKENS) * 3
    # the knowledge-base block comes out of it
    assert G.window_budget_chars(1_000_000, 100_000) == G.window_budget_chars(1_000_000) - 100_000
    # never below the smallest part a reading cuts
    assert G.window_budget_chars(10_000) == G.MIN_PART_CHARS
    # and the table holds it: a 1M-token window is inside the row
    assert limits.MASTER["grounding_budget_chars"].hi >= G.window_budget_chars(1_000_000)


def test_the_longest_document_has_a_cache_point_of_its_own():
    """Sections whose documents include the annual report share it from the
    cache even when their other documents differ (D-23)."""
    report = {"doctype_code": "annual_report", "label": "AR", "text": "r" * 5000}
    rating = {"doctype_code": "rating_report", "label": "RR", "text": "x" * 100}
    text, cuts = assembly.documents_block([rating, report])
    assert text.index('label="AR"') < text.index('label="RR"')
    first_cut = text[:cuts[0]]
    assert first_cut.endswith("</document>") and 'label="RR"' not in first_cut
    # a section with the report alone sends the same bytes up to that point
    alone, alone_cuts = assembly.documents_block([report])
    assert alone[:alone_cuts[0]] == first_cut


def test_a_model_call_may_run_thirty_minutes():
    s = Settings(service_name="genai")
    assert s.genai_deadline_seconds == 1800.0
    assert limits.SETTINGS["genai_deadline_seconds"].hi == 1800
    assert s.genai_deadline_seconds + limits.DEADLINE_SLACK_SECONDS \
        <= limits.MODEL_PROXY_TIMEOUT_SECONDS
    # every other hop keeps the gateway's 180 s
    assert limits.PROXY_TIMEOUT_SECONDS == 180.0


def test_a_reading_call_is_sized_to_the_models_longest_reply(monkeypatch):
    from cam.services.orchestration import resolver, worker
    monkeypatch.setattr(resolver, "fetch_genai_config", lambda: {"max_output_tokens": 128_000})
    assert worker._reading_output_cap() == 128_000
    # a provider that does not say: the fallback genai asks Claude for
    monkeypatch.setattr(resolver, "fetch_genai_config", lambda: {})
    assert worker._reading_output_cap() == providers.FALLBACK_MAX_OUTPUT_TOKENS
    # a part's twelve sections then go in one call, where 8,192 tokens took three
    assert G.sections_per_call(worker._reading_output_cap(), 12) >= 12
