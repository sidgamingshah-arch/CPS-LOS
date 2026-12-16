"""ADR-0054: CPS's figures of record as a structured run input (cps_input).

Every behaviour is inert without cps_input; with it, the figures are frozen on the
run, sent whole to every drafted section ahead of the documents, listed sections are
skipped with CPS's reason, and each drafted section records whether its kept draft
came from a model (the module's own record).
"""
from __future__ import annotations

import copy
import hashlib

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.services.orchestration import resolver, worker
from tests.test_orchestration import RESOLVED_TEMPLATE, _create_run, wired  # noqa: F401

CPS_TEXT = ("CPS figures of record for HLX-1 (Acme Steel Ltd).\n"
            "Revenue INR 6,840,000,000.\nEBITDA INR 1,340,000,000.\n")
PKG_SHA = "a" * 64


def _cps(text: str = CPS_TEXT, skip=None, **over) -> dict:
    body = {"source": "CPS decision-service", "reference": "HLX-1", "package_sha256": PKG_SHA,
            "text": text, "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "package": {"schema": "cps-figures-package/1"}, "skip": skip or []}
    body.update(over)
    return body


def test_a_run_without_cps_input_is_unchanged(wired, analyst_headers, captured_audit):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        assert "cps_input" not in run
        assert all("cps" not in s for s in run["sections"])
        assert worker.drain() == 2
        run = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        assert "cps_input" not in run and all("cps" not in s for s in run["sections"])
        started = next(e for e in captured_audit if e["action"] == "run.started")
        assert "cps_input" not in started["detail"]
        assert "cps" not in str(started["detail"]["master_versions"])


def test_wrong_text_sha_is_422(wired, analyst_headers):
    with TestClient(orch.app) as c:
        r = _create_run(c, analyst_headers, cps_input=_cps(text_sha256="b" * 64))
        assert r.status_code == 422, r.text
        assert "text_sha256" in r.text


def test_unknown_skip_code_is_422(wired, analyst_headers):
    with TestClient(orch.app) as c:
        r = _create_run(c, analyst_headers,
                        cps_input=_cps(skip=[{"section_code": "nope_section", "reason": "x"}]))
        assert r.status_code == 422, r.text
        assert "nope_section" in r.text


def test_oversize_text_is_422(wired, analyst_headers):
    with TestClient(orch.app) as c:
        big = "x" * (orch.CPS_INPUT_MAX_CHARS + 1)
        r = _create_run(c, analyst_headers, cps_input=_cps(text=big))
        assert r.status_code == 422, r.text


def test_listed_sections_are_skipped_with_cps_reason_and_run_completes(
        wired, analyst_headers, captured_audit, monkeypatch):
    tmpl = copy.deepcopy(RESOLVED_TEMPLATE)
    # financial_analysis depends on exec_summary; skipping exec_summary must not
    # block its dependent
    tmpl["sections"][1]["depends_on"] = ["exec_summary"]
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_a: tmpl)
    reason = "rendered by CPS from its figures of record (deterministic); no model drafts this section"
    with TestClient(orch.app) as c:
        r = _create_run(c, analyst_headers, cps_input=_cps(
            skip=[{"section_code": "exec_summary", "reason": reason},
                  {"section_code": "exec_summary", "reason": "second reason loses"}]))
        assert r.status_code == 202, r.text
        run = r.json()
        by = {s["section_code"]: s for s in run["sections"]}
        assert by["exec_summary"]["status"] == "skipped"
        assert by["exec_summary"]["skip_reason"] == reason
        # the acknowledgement CPS checks
        ack = run["cps_input"]
        assert ack["package_sha256"] == PKG_SHA
        assert ack["text_sha256"] == hashlib.sha256(CPS_TEXT.encode()).hexdigest()
        assert ack["skipped"] == ["exec_summary"] and ack["chars"] == len(CPS_TEXT)
        assert worker.drain() == 1  # the skipped section is never claimed
        run = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        assert run["status"] == "complete"
        by = {s["section_code"]: s for s in run["sections"]}
        assert by["financial_analysis"]["status"] == "complete"
        started = next(e for e in captured_audit if e["action"] == "run.started")
        assert started["detail"]["cps_input"]["package_sha256"] == PKG_SHA
        assert started["detail"]["cps_input"]["skipped"] == ["exec_summary"]


def test_cps_text_is_the_first_grounding_doc_of_every_drafted_section(wired, analyst_headers):
    with TestClient(orch.app) as c:
        assert _create_run(c, analyst_headers, cps_input=_cps()).status_code == 202
        assert worker.drain() == 2
    drafted = [p for p in wired["genai"] if p.get("grounding_docs")]
    assert drafted
    for p in drafted:
        first = p["grounding_docs"][0]
        assert first["doctype_code"] == worker.CPS_DOCTYPE
        assert first["text"] == CPS_TEXT


@pytest.mark.parametrize("offline", [True, False])
def test_each_drafted_section_records_the_modules_own_model_use(
        wired, analyst_headers, monkeypatch, offline):
    base = resolver.genai_generate

    def gen(payload):
        out = dict(base(payload))
        out["offline"] = offline
        return out

    monkeypatch.setattr(resolver, "genai_generate", gen)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers, cps_input=_cps()).json()
        assert worker.drain() == 2
        run = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        drafted = [s for s in run["sections"] if s["status"] == "complete" and s["kind"] == "initial"]
        assert drafted
        for s in drafted:
            assert s["cps"]["drafted_offline"] is offline
