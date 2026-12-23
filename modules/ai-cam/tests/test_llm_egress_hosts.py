"""The settings API refuses a model host that is not on the egress list (CPS U1, lane d).

PUT /api/masters/llm-config checked only the scheme of genai_base_url,
genai_embed_base_url and azure_openai_endpoint, so an administrator could point
the module's model calls at any host. A host must now be on
CAM_LLM_EGRESS_ALLOWED_HOSTS (exact hosts, comma-separated); unset, only
loopback is allowed. The refusal is a plain 422 beside the scheme checks, and
nothing is stored."""
from __future__ import annotations

import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from cam.services.master_config import main as mc_main
from cam.services.master_config.main import app as mc_app, engine as mc_engine
from cam.services.master_config.models import Base as McBase

McBase.metadata.create_all(mc_engine)
mc = TestClient(mc_app)
ROUTE = "/api/masters/llm-config"


def test_unset_means_loopback_only(monkeypatch):
    monkeypatch.delenv("CAM_LLM_EGRESS_ALLOWED_HOSTS", raising=False)
    assert mc_main.llm_egress_allowed_hosts() == {"localhost", "127.0.0.1", "::1"}


@pytest.mark.parametrize("field,url,extra", [
    ("genai_base_url", "https://llm.outside.example/v1", {"llm_provider": "openai"}),
    ("genai_embed_base_url", "https://embed.outside.example/v1", {}),
    ("azure_openai_endpoint", "https://res.outside.example", {"llm_provider": "azure", "genai_model": "d1"}),
])
def test_an_unlisted_host_is_refused_and_not_stored(admin_headers, monkeypatch, field, url, extra):
    monkeypatch.delenv("CAM_LLM_EGRESS_ALLOWED_HOSTS", raising=False)
    prior = mc.get(ROUTE, headers=admin_headers).json()
    before = prior.get(field)
    r = mc.put(ROUTE, headers=admin_headers, json={field: url, **extra})
    assert r.status_code == 422, r.text
    assert "CAM_LLM_EGRESS_ALLOWED_HOSTS" in r.text and "outside.example" in r.text
    after = mc.get(ROUTE, headers=admin_headers).json()
    assert after.get(field) == before
    # nothing of the refused update is stored, the provider included
    assert after.get("llm_provider") == prior.get("llm_provider")


def test_a_stored_unlisted_host_cannot_be_switched_on(admin_headers, monkeypatch):
    # A host saved while it was listed (or before the rule), then de-listed: an update naming only the provider would
    # make the module call it, so it is refused and the provider stays as it was.
    monkeypatch.setenv("CAM_LLM_EGRESS_ALLOWED_HOSTS", "127.0.0.1,old.outside.example")
    assert mc.put(ROUTE, headers=admin_headers, json={
        "llm_provider": "mock", "genai_base_url": "https://old.outside.example/v1"}).status_code == 200
    monkeypatch.delenv("CAM_LLM_EGRESS_ALLOWED_HOSTS", raising=False)
    r = mc.put(ROUTE, headers=admin_headers, json={"llm_provider": "openai"})
    assert r.status_code == 422, r.text
    assert "old.outside.example" in r.text
    assert mc.get(ROUTE, headers=admin_headers).json().get("llm_provider") == "mock"
    monkeypatch.setenv("CAM_LLM_EGRESS_ALLOWED_HOSTS", "127.0.0.1")
    mc.put(ROUTE, headers=admin_headers, json={"llm_provider": "mock", "genai_base_url": "http://127.0.0.1:9/v1"})


def test_a_loopback_host_is_accepted_by_default(admin_headers, monkeypatch):
    monkeypatch.delenv("CAM_LLM_EGRESS_ALLOWED_HOSTS", raising=False)
    r = mc.put(ROUTE, headers=admin_headers, json={
        "llm_provider": "openai", "genai_base_url": "http://127.0.0.1:9/v1"})
    assert r.status_code == 200, r.text
    mc.put(ROUTE, headers=admin_headers, json={"llm_provider": "mock"})


def test_a_listed_host_is_accepted_exactly(admin_headers, monkeypatch):
    monkeypatch.setenv("CAM_LLM_EGRESS_ALLOWED_HOSTS", "llm.bank.internal, 127.0.0.1")
    ok = mc.put(ROUTE, headers=admin_headers, json={
        "llm_provider": "openai", "genai_base_url": "https://LLM.bank.internal/v1"})
    assert ok.status_code == 200, ok.text
    # exact host: a subdomain or a look-alike is not on the list
    for url in ("https://x.llm.bank.internal/v1", "https://llm.bank.internal.evil.example/v1"):
        r = mc.put(ROUTE, headers=admin_headers, json={"genai_base_url": url})
        assert r.status_code == 422, (url, r.text)
    mc.put(ROUTE, headers=admin_headers, json={"llm_provider": "mock", "genai_base_url": "http://127.0.0.1:9/v1"})


def test_cps_run_passes_the_variable_with_a_loopback_default():
    text = (pathlib.Path(__file__).resolve().parents[1] / "cps-run.sh").read_text()
    live = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    assert any(re.fullmatch(r'\s*export CAM_LLM_EGRESS_ALLOWED_HOSTS="\$\{CAM_LLM_EGRESS_ALLOWED_HOSTS:-localhost,127\.0\.0\.1,::1\}"\s*', ln)
               for ln in live), "cps-run.sh must export the variable on a live (uncommented) line"
