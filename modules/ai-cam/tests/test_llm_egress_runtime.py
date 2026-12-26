"""The model egress list is enforced where every model and embedding client is BUILT (CPS U4, lane f).

U1 lane d checked CAM_LLM_EGRESS_ALLOWED_HOSTS only where the settings API writes a host. Here make_provider /
make_embedder judge the hosts the effective configuration would call FIRST: an unlisted host is refused with
model_egress_refused before any client class is built, any SDK is imported or any socket opens, and a refused
provider never falls back to the offline mock.
"""
from __future__ import annotations

import socket
import sys
import types

import httpx
import pytest
from fastapi.testclient import TestClient

import cam.services.genai.main as genai
from cam.common import llm_egress
from cam.common.config import get_settings
from cam.common.errors import ApiError
from cam.services.genai import providers

LOOPBACK = "localhost,127.0.0.1,::1"


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.delenv(llm_egress.HOSTS_ENV, raising=False)
    monkeypatch.delenv(llm_egress.ANTHROPIC_BASE_URL_ENV, raising=False)
    genai._provider = None
    genai._embedder = None
    genai._overrides = None
    yield
    genai._provider = None
    genai._embedder = None
    genai._overrides = None


def _settings(monkeypatch, **kw):
    s = get_settings("tests").model_copy()
    base = {"llm_provider": "mock", "genai_embed_provider": "mock", "genai_base_url": "",
            "genai_embed_base_url": "", "azure_openai_endpoint": "", "genai_model": "m1",
            "genai_embed_model": "e1"}
    base.update(kw)
    return s.model_copy(update=base)


@pytest.fixture
def no_network(monkeypatch):
    """Fail the test if a client is constructed or a socket is opened."""
    def refuse_client(self, *a, **k):  # noqa: ARG001
        raise AssertionError("an httpx.Client was built for a refused host")

    def refuse_socket(*a, **k):  # noqa: ARG001
        raise AssertionError("a socket was opened for a refused host")

    monkeypatch.setattr(httpx.Client, "__init__", refuse_client)
    monkeypatch.setattr(socket, "create_connection", refuse_socket)


CASES = [
    # (id, kind, settings overrides, env, refused host)
    ("openai", "chat", {"llm_provider": "openai", "genai_base_url": "https://llm.outside.example/v1?k=v"}, {},
     "llm.outside.example"),
    ("azure", "chat", {"llm_provider": "azure", "azure_openai_endpoint": "https://res.outside.example"}, {},
     "res.outside.example"),
    ("anthropic-default", "chat", {"llm_provider": "anthropic"}, {}, "api.anthropic.com"),
    ("anthropic-base-url", "chat", {"llm_provider": "anthropic"},
     {"ANTHROPIC_BASE_URL": "https://gw.outside.example/anthropic"}, "gw.outside.example"),
    ("openai-embedder", "embed", {"genai_embed_provider": "openai",
                                  "genai_embed_base_url": "https://embed.outside.example/v1"}, {},
     "embed.outside.example"),
    ("openai-embedder-fallback-base", "embed", {"genai_embed_provider": "openai",
                                                "genai_base_url": "https://llm.outside.example/v1"}, {},
     "llm.outside.example"),
    ("azure-embedder", "embed", {"genai_embed_provider": "azure",
                                 "azure_openai_endpoint": "https://res.outside.example"}, {},
     "res.outside.example"),
]


def _build(kind, s):
    return providers.make_provider(s) if kind == "chat" else providers.make_embedder(s)


@pytest.mark.parametrize("cid,kind,over,env,host", CASES, ids=[c[0] for c in CASES])
def test_unlisted_host_is_refused_before_any_client_or_socket(monkeypatch, no_network, cid, kind, over, env, host):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    if cid.startswith("anthropic"):
        for name in [m for m in sys.modules if m == "anthropic" or m.startswith("anthropic.")]:
            monkeypatch.delitem(sys.modules, name)
    s = _settings(monkeypatch, **over)
    with pytest.raises(ApiError) as ei:
        _build(kind, s)
    e = ei.value
    assert e.status == 500 and e.code == "model_egress_refused"
    assert host in e.message and llm_egress.HOSTS_ENV in e.message
    # the refusal names the host and the variable, never the URL's path, query or port
    assert "/v1" not in e.message and "?k=v" not in e.message and "/anthropic" not in e.message
    if cid.startswith("anthropic"):
        # a refused anthropic never imports the optional SDK
        assert "anthropic" not in sys.modules


@pytest.mark.parametrize("cid,kind,over,env,host", CASES, ids=[c[0] for c in CASES])
def test_listed_host_builds_and_follows_no_redirect(monkeypatch, cid, kind, over, env, host):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(llm_egress.HOSTS_ENV, LOOPBACK + "," + host)
    if cid.startswith("anthropic"):
        # The optional SDK is stood in for (it is in the "anthropic" / "dev" extras only, so importorskip would
        # skip): the stand-in keeps the http_client it is given, so the redirect pin is asserted on every install.
        class FakeAnthropic:
            def __init__(self, **kw):
                self._client = kw.get("http_client")

        monkeypatch.setitem(sys.modules, "anthropic",
                            types.SimpleNamespace(Anthropic=FakeAnthropic, Timeout=lambda **kw: kw))
    built = _build(kind, _settings(monkeypatch, **over))
    assert not getattr(built, "offline", False), "a listed host builds the real client, never the mock"
    client = built.client
    inner = getattr(client, "_client", client)  # the anthropic SDK wraps an httpx client
    assert isinstance(inner, httpx.Client) and inner.follow_redirects is False


def test_mock_is_never_judged_and_unknown_names_keep_the_mock(monkeypatch, no_network):
    assert providers.make_provider(_settings(monkeypatch)).offline is True
    assert providers.make_provider(_settings(monkeypatch, llm_provider="something-else")).offline is True


def test_a_refusal_never_falls_back_to_the_mock(monkeypatch):
    s = _settings(monkeypatch, llm_provider="openai", genai_base_url="https://llm.outside.example/v1")
    with pytest.raises(ApiError) as ei:
        providers.make_provider(s)
    assert ei.value.code == "model_egress_refused"


def test_a_stored_override_naming_an_unlisted_host_is_refused_at_get_provider(monkeypatch, no_network):
    # an override saved before the rule (or written around the settings API) is judged where the client is built
    monkeypatch.setattr(genai, "_load_overrides", lambda: {
        "llm_provider": "openai", "genai_base_url": "https://stored.outside.example/v1", "genai_model": "m9"})
    with pytest.raises(ApiError) as ei:
        genai.get_provider()
    assert ei.value.code == "model_egress_refused" and "stored.outside.example" in ei.value.message
    assert genai._provider is None
    # refused again on the next call: nothing was cached, still no socket
    with pytest.raises(ApiError):
        genai.get_provider()


def test_a_stored_embedder_override_is_refused_at_get_embedder(monkeypatch, no_network):
    monkeypatch.setattr(genai, "_load_overrides", lambda: {
        "genai_embed_provider": "openai", "genai_embed_base_url": "https://embed.outside.example/v1",
        "genai_embed_model": "e9"})
    with pytest.raises(ApiError) as ei:
        genai.get_embedder()
    assert ei.value.code == "model_egress_refused"
    assert genai._embedder is None


def test_genai_config_states_the_refusal_without_building_a_client(monkeypatch, service_headers):
    monkeypatch.setattr(genai, "_load_overrides", lambda: {
        "llm_provider": "openai", "genai_base_url": "https://stored.outside.example/v1", "genai_model": "m9"})
    with TestClient(genai.app) as c:
        r = c.get("/api/genai/config", headers=service_headers)
    assert r.status_code == 200, r.text
    eg = r.json()["egress"]
    assert eg["chatHosts"] == ["stored.outside.example"] and eg["embedHosts"] == []
    assert eg["refusal"] and "stored.outside.example" in eg["refusal"] and llm_egress.HOSTS_ENV in eg["refusal"]


def test_genai_config_states_no_refusal_for_a_listed_host(monkeypatch, service_headers):
    monkeypatch.setenv(llm_egress.HOSTS_ENV, LOOPBACK)
    monkeypatch.setattr(genai, "_load_overrides", lambda: {
        "llm_provider": "openai", "genai_base_url": "http://127.0.0.1:9/v1", "genai_model": "m9"})
    with TestClient(genai.app) as c:
        eg = c.get("/api/genai/config", headers=service_headers).json()["egress"]
    assert eg == {"chatHosts": ["127.0.0.1"], "embedHosts": [], "refusal": None}


def test_an_endpoint_naming_no_host_is_refused(monkeypatch, no_network):
    s = _settings(monkeypatch, llm_provider="openai", genai_base_url="llm.outside.example/v1")
    with pytest.raises(ApiError) as ei:
        providers.make_provider(s)
    assert ei.value.code == "model_egress_refused" and "names no host" in ei.value.message


def test_master_config_keeps_its_names_over_the_one_rule(monkeypatch):
    from cam.services.master_config import main as mc
    monkeypatch.setenv(llm_egress.HOSTS_ENV, " A.example , [::1] ")
    assert mc.llm_egress_allowed_hosts() == llm_egress.allowed_hosts() == {"a.example", "::1"}
    assert mc.LLM_EGRESS_HOSTS_ENV == llm_egress.HOSTS_ENV
    assert mc.anthropic_base_url() == llm_egress.ANTHROPIC_DEFAULT_BASE_URL


EXACT_ALLOWED = "localhost,llm.example"


@pytest.mark.parametrize("url", ["http://localhost.evil.example/v1", "http://evil-llm.example/v1",
                                 "http://llm.example.evil.test/v1", "http://xllm.example/v1"])
def test_runtime_check_is_exact_host(monkeypatch, no_network, url):
    # the runtime rule is exact set membership: a suffix, prefix or substring of a listed host is not listed
    monkeypatch.setenv(llm_egress.HOSTS_ENV, EXACT_ALLOWED)
    with pytest.raises(ApiError) as ei:
        providers.make_provider(_settings(monkeypatch, llm_provider="openai", genai_base_url=url))
    assert ei.value.code == "model_egress_refused"


def test_runtime_check_builds_the_exact_listed_host(monkeypatch):
    # (no no_network here: that fixture refuses to build any httpx client)
    monkeypatch.setenv(llm_egress.HOSTS_ENV, EXACT_ALLOWED)
    built = providers.make_provider(_settings(monkeypatch, llm_provider="openai", genai_base_url="http://llm.example/v1"))
    assert not getattr(built, "offline", False)
