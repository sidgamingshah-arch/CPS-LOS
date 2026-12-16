"""Prompt-cache figures (ADR-0048; build spec 9.5). A memo's calls all start with
the same knowledge-base block, so a provider that caches it reports how much of
the prompt it read from its cache. Those figures reach the call record, and the
input count stays comparable with a call that read no cache. Offline: scripted
transports and doubles only."""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import cam.services.genai.main as genai
from cam.services.genai import reliability
from tests.test_genai import GEN_BODY
from tests.test_genai_reliability import _sdk_http, anthropic_provider, azure, openai

PLAIN_CALL = {"attempts": 1, "request_id": "req_cache", "reported_model": "reported-x",
              "requested_model": "m1"}


def _anthropic_reply(usage: dict):
    return _sdk_http().Response(200, headers={"request-id": "req_cache"}, json={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "reported-x",
        "stop_reason": "end_turn", "stop_sequence": None,
        "content": [{"type": "text", "text": "drafted"}], "usage": usage})


def _chat_reply(usage: dict) -> httpx.Response:
    return httpx.Response(200, headers={"x-request-id": "req_cache"}, json={
        "model": "m1-served", "usage": usage,
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": "drafted"}}]})


# ------------------------------------------------------------------- Anthropic

def test_anthropic_cache_reads_and_writes_count_as_input_and_reach_the_call_record(
        monkeypatch):
    usage = {"input_tokens": 9, "output_tokens": 4, "cache_read_input_tokens": 3100,
             "cache_creation_input_tokens": 250}
    result = anthropic_provider(monkeypatch, lambda r: _anthropic_reply(usage)).generate(
        {}, "s", "u")
    # Anthropic's own input count is only the uncached rest of the prompt
    assert result.usage == {"input_tokens": 9 + 3100 + 250, "output_tokens": 4,
                            "method": "provider"}
    assert result.call == {**PLAIN_CALL, "cache_read_input_tokens": 3100,
                           "cache_creation_input_tokens": 250}


@pytest.mark.parametrize("cache", [{}, {"cache_read_input_tokens": None,
                                        "cache_creation_input_tokens": None},
                                   {"cache_read_input_tokens": 0,
                                    "cache_creation_input_tokens": 0}],
                         ids=["absent", "null", "zero"])
def test_anthropic_without_cache_figures_is_as_before(monkeypatch, cache):
    usage = {"input_tokens": 9, "output_tokens": 4, **cache}
    result = anthropic_provider(monkeypatch, lambda r: _anthropic_reply(usage)).generate(
        {}, "s", "u")
    assert result.usage == {"input_tokens": 9, "output_tokens": 4, "method": "provider"}
    assert result.call == PLAIN_CALL


def test_anthropic_cache_figures_that_are_not_counts_count_for_nothing(monkeypatch):
    def create(**kwargs):
        return SimpleNamespace(
            stop_reason="end_turn", model="reported-x", id="msg_1", _request_id="req_cache",
            content=[SimpleNamespace(type="text", text="drafted")],
            usage=SimpleNamespace(input_tokens=9, output_tokens=4,
                                  cache_read_input_tokens=True,
                                  cache_creation_input_tokens="250"))

    prov = anthropic_provider(monkeypatch, lambda request: pytest.fail("no request is sent"))

    class _Stream:
        # the stream the provider reads (D-23): no events, then the message
        def __init__(self, **kwargs):
            self.message = create(**kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def __iter__(self):
            return iter(())

        def get_final_message(self):
            return self.message

    prov.client = SimpleNamespace(messages=SimpleNamespace(stream=_Stream))
    result = prov.generate({}, "s", "u")
    assert result.usage == {"input_tokens": 9, "output_tokens": 4, "method": "provider"}
    assert result.call == PLAIN_CALL


# ------------------------------------------------------ OpenAI-compatible, Azure

@pytest.mark.parametrize("make", [openai, azure], ids=["openai", "azure"])
def test_cached_prompt_tokens_reach_the_call_record_and_input_is_unchanged(monkeypatch,
                                                                           make):
    usage = {"prompt_tokens": 3200, "completion_tokens": 40,
             "prompt_tokens_details": {"cached_tokens": 3072}}
    result = make(monkeypatch, lambda request: _chat_reply(usage)).generate({}, "s", "u")
    # the endpoint's prompt count already includes what it read from its cache
    assert result.usage == {"input_tokens": 3200, "output_tokens": 40, "method": "provider"}
    assert result.call["cache_read_input_tokens"] == 3072
    assert "cache_creation_input_tokens" not in result.call


@pytest.mark.parametrize("details", [None, {}, {"cached_tokens": 0},
                                     {"cached_tokens": None}, {"cached_tokens": True},
                                     {"cached_tokens": "3072"}, {"cached_tokens": -5},
                                     ["cached_tokens", 3072], "3072"])
@pytest.mark.parametrize("make", [openai, azure], ids=["openai", "azure"])
def test_no_cached_prompt_tokens_means_no_cache_key(monkeypatch, make, details):
    usage = {"prompt_tokens": 3200, "completion_tokens": 40}
    if details is not None:
        usage["prompt_tokens_details"] = details
    result = make(monkeypatch, lambda request: _chat_reply(usage)).generate({}, "s", "u")
    assert result.usage == {"input_tokens": 3200, "output_tokens": 40, "method": "provider"}
    assert not {"cache_read_input_tokens", "cache_creation_input_tokens"} & set(result.call)


def test_the_cache_figure_reaches_the_routes_call_block(monkeypatch, service_headers):
    usage = {"prompt_tokens": 3200, "completion_tokens": 40,
             "prompt_tokens_details": {"cached_tokens": 3072}}
    monkeypatch.setattr(genai, "_provider", openai(monkeypatch, lambda r: _chat_reply(usage)))
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    with TestClient(genai.app) as c:
        r = c.post("/api/genai/generate", json=GEN_BODY, headers=service_headers)
    assert r.status_code == 200, r.text
    assert r.json()["call"] == {"attempts": 1, "request_id": "req_cache",
                                "reported_model": "m1-served", "requested_model": "m1",
                                "cache_read_input_tokens": 3072}
    assert r.json()["usage"] == {"input_tokens": 3200, "output_tokens": 40, "method": "provider"}


# ------------------------------------------------------------- the call record

def test_a_call_record_carries_cache_figures_only_when_they_are_counts_above_zero():
    assert reliability.call_record(1, cache_read_input_tokens=0,
                                   cache_creation_input_tokens=0) == {"attempts": 1}
    for odd in (None, True, False, -1, 2.5, "12", [12], {"n": 12}):
        assert reliability.call_record(2, cache_read_input_tokens=odd,
                                       cache_creation_input_tokens=odd) == {"attempts": 2}, odd
    assert reliability.call_record(1, request_id="req-1", cache_read_input_tokens=12,
                                   cache_creation_input_tokens=7) == {
        "attempts": 1, "request_id": "req-1", "cache_read_input_tokens": 12,
        "cache_creation_input_tokens": 7}
    # a call without caching keeps exactly the keys it always had
    assert reliability.call_record(1, request_id="req-1", reported_model="m1-served",
                                   requested_model="m1") == {
        "attempts": 1, "request_id": "req-1", "reported_model": "m1-served",
        "requested_model": "m1"}
    assert json.dumps(reliability.call_record(3)) == '{"attempts": 3}'
