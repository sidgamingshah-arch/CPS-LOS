"""Master-config writes take their bounds from the table of limits (ADR-0046).

The settings PUT refused an out-of-range value with a 422; the bundle import
stored whatever a bundle held. An agent revision limit of 99, a top-k of 0, a
threshold of "abc" and "no" for a switch were all restored and reported as
restored, and each then did something nobody chose: "no" is truthy, so the
materiality check stayed on. The import now checks each key exactly as the PUT
would store it, restores what passes, and names what it refused and why. The
LLM endpoint's timeout is refused above the call deadline, which no attempt
outlives, rather than accepted and silently cut short.

The settings database is the session's, shared with every other settings test,
so each test here leaves every row as it found it.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.master_config.main as mc
from cam.services.master_config.models import DEFAULT_SETTINGS, Setting
from tests.conftest import make_service_headers, make_user_headers

ADMIN = make_user_headers("limits-admin", ["business_admin"])
LLM_ROUTE = "/api/masters/llm-config"
NOTE = "imported versions are drafts; submit + approve to publish"


def _rows() -> dict:
    with mc.SessionLocal() as db:
        return {s.key: dict(s.value) for s in db.scalars(select(Setting)).all()}


def _stored(key: str):
    return _rows().get(key, {}).get("value", "absent")


@pytest.fixture
def c():
    with TestClient(mc.app) as client:      # its startup makes the tables
        before = _rows()
        yield client
        with mc.SessionLocal() as db:
            for row in db.scalars(select(Setting)).all():
                if row.key not in before:
                    db.delete(row)
                elif dict(row.value) != before[row.key]:
                    row.value = before[row.key]
            db.commit()


def _import(c, settings: dict):
    return c.post("/api/masters/import-bundle", json={"masters": [], "settings": settings},
                  headers=ADMIN)


def _import_raw(c, body: str):
    """A bundle as text, for the values JSON encoders refuse to write (NaN)."""
    return c.post("/api/masters/import-bundle", content=body,
                  headers={**ADMIN, "Content-Type": "application/json"})


# ------------------------------------------------------------ the bundle
def test_an_out_of_range_value_is_not_restored_and_is_named(c, captured_audit):
    kept = _stored("agent_revision_limit")
    r = _import(c, {"agent_revision_limit": 99, "rag_top_k": 7})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "agent_revision_limit" not in body["settings_restored"]
    assert body["settings_refused"] == [
        {"key": "agent_revision_limit", "code": "above_max", "allowed": "0 to 3"}]
    assert body["note"] == (NOTE + " (agent_revision_limit was above its maximum of 3, "
                                   "so it was not restored)")
    # the stored row is as it was, and the rest of the bundle still restores
    assert _stored("agent_revision_limit") == kept
    assert "rag_top_k" in body["settings_restored"] and _stored("rag_top_k") == 7
    # the trail says a key was refused, and which
    imported = [e for e in captured_audit if e["action"] == "master.bundle_imported"][-1]
    assert imported["detail"]["settings_refused"] == 1
    updated = [e for e in captured_audit if e["action"] == "settings.updated"][-1]
    assert updated["detail"]["refused_from_bundle"] == ["agent_revision_limit"]


@pytest.mark.parametrize("key, raw, code, sentence", [
    ("agent_revision_limit", '"abc"', "not_a_number", "was not a number"),
    ("agent_revision_limit", "null", "no_value", "had no value"),
    ("agent_revision_limit", "2.5", "not_a_whole_number", "was not a whole number"),
    ("agent_revision_limit", "NaN", "not_finite", "was not a finite number"),
    ("agent_revision_limit", "[1]", "not_a_number", "was not a number"),
    ("agent_revision_limit", "-1", "below_min", "was below its minimum of 0"),
    ("tagging_confidence_threshold", '"high"', "not_a_number", "was not a number"),
    ("tagging_confidence_threshold", "Infinity", "not_finite", "was not a finite number"),
    ("tagging_confidence_threshold", "5.0", "above_max", "was above its maximum of 1"),
    ("agents_materiality_enabled", '"maybe"', "not_true_or_false", "was not true or false"),
    ("consistency_scope", '"nonsense"', "not_allowed",
     "was not per_section or post_generation"),
    ("tagging_mode", "3", "not_allowed", "was not ai_first, keyword_first or keyword_only"),
])
def test_a_value_that_is_not_a_number_is_not_restored(c, key, raw, code, sentence):
    kept = _stored(key)
    r = _import_raw(c, '{"masters": [], "settings": {"%s": %s, "rag_top_k": 6}}' % (key, raw))
    assert r.status_code == 200, r.text
    body = r.json()
    assert key not in body["settings_restored"] and "rag_top_k" in body["settings_restored"]
    [refused] = body["settings_refused"]
    assert (refused["key"], refused["code"]) == (key, code)
    assert f" ({key} {sentence}, so it was not restored)" in body["note"]
    assert _stored(key) == kept


def test_the_internet_documents_sentence_is_unchanged(c):
    """The precedent the import followed for one key now covers every key; its
    own sentence reads as it did, whatever the value was."""
    for raw in ('"yes"', "1", "null"):
        r = _import_raw(c, '{"masters": [], "settings": '
                           '{"internet_documents_enabled": %s, "agent_revision_limit": 9}}' % raw)
        body = r.json()
        assert body["note"] == (
            NOTE + " (agent_revision_limit was above its maximum of 3, so it was not restored)"
            " (internet_documents_enabled was not true or false, so it was not restored)"), raw
        assert {"key": "internet_documents_enabled", "code": "not_true_or_false",
                "allowed": "true or false"} in body["settings_refused"]


# Values the settings PUT takes, as it stores them, and values it refuses.
PUT_AND_BUNDLE = [
    ("agent_revision_limit", True), ("agent_revision_limit", "3"), ("agent_revision_limit", 3.0),
    ("rag_top_k", " 7 "), ("worker_concurrency", 64), ("max_concurrent_runs", 1),
    ("tagging_confidence_threshold", "0.7"), ("tagging_confidence_threshold", 1),
    ("agents_materiality_enabled", "no"), ("agents_consistency_enabled", 0),
    ("consistency_scope", "per_section"), ("rag_mode", "keyword"),
    ("agent_revision_limit", 4), ("rag_top_k", 0), ("worker_concurrency", 65),
    ("tagging_confidence_threshold", 1.5), ("tagging_mode", "ai_only"),
    ("email_notifications", "sometimes"), ("internet_documents_enabled", "true"),
]


@pytest.mark.parametrize("key, value", PUT_AND_BUNDLE)
def test_the_bundle_restores_exactly_what_the_put_accepts(c, key, value):
    """One rule for one setting, whichever way it arrives: a value the PUT takes
    is restored exactly as the PUT would store it (JSON `true` is 1 for a whole
    number, "no" is False for a switch), and a value it refuses is refused."""
    kept = _rows().get(key)
    put = c.put("/api/masters/settings", json={key: value}, headers=ADMIN)
    assert put.status_code in (200, 422), put.text
    via_put = _stored(key)
    with mc.SessionLocal() as db:   # back to how it was before the bundle tries
        row = db.get(Setting, key)
        if kept is None and row is not None:
            db.delete(row)
        elif row is not None:
            row.value = kept
        db.commit()
    body = _import(c, {key: value}).json()
    if put.status_code == 200:
        assert body["settings_restored"] == [key] and body["settings_refused"] == []
        assert _stored(key) == via_put and type(_stored(key)) is type(via_put)
    else:
        assert body["settings_restored"] == []
        assert [r["key"] for r in body["settings_refused"]] == [key]
        assert _stored(key) == (kept or {}).get("value", "absent")


def test_llm_config_and_unknown_keys_are_reported_not_restored(c):
    llm_before = c.get(LLM_ROUTE, headers=ADMIN).json()
    r = _import(c, {"genai_temperature": 0.5, "made_up_key": 1, "rag_top_k": 6})
    body = r.json()
    assert body["settings_restored"] == ["rag_top_k"]
    assert body["settings_not_restored"] == [{"key": "genai_temperature", "why": "llm_config"},
                                             {"key": "made_up_key", "why": "unknown"}]
    assert body["settings_refused"] == []
    # the LLM endpoint is never set from a bundle, and an unknown key is never stored
    assert c.get(LLM_ROUTE, headers=ADMIN).json() == llm_before
    assert "made_up_key" not in _rows()


def test_an_export_round_trips_unchanged(c):
    """What an export holds is what the import restores: every key the export
    carried from DEFAULT_SETTINGS comes back, and nothing is refused."""
    bundle = c.get("/api/masters/export-bundle", headers=ADMIN).json()
    body = _import(c, bundle["settings"]).json()
    assert body["settings_refused"] == []
    assert body["settings_restored"] == [k for k in DEFAULT_SETTINGS if k in bundle["settings"]]
    assert {e["why"] for e in body["settings_not_restored"]} <= {"llm_config"}


# ------------------------------------------------------------ the LLM timeout
def test_the_llm_timeout_cannot_exceed_the_deadline(c, monkeypatch):
    """A model call never waits longer than its deadline (ADR-0043), so a
    timeout above it only ever promised a wait that could not happen."""
    monkeypatch.setattr(mc, "_reload_genai", lambda: None)
    # 30 minutes by default (D-23); a deployment that set 150 holds its saves to it
    assert mc.settings.genai_deadline_seconds == 1800.0
    monkeypatch.setattr(mc.settings, "genai_deadline_seconds", 150.0)
    r = c.put(LLM_ROUTE, json={"genai_timeout_seconds": 151}, headers=ADMIN)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "validation_error"
    assert r.json()["error"]["message"] == "the timeout cannot exceed the call deadline of 150 s"
    assert c.put(LLM_ROUTE, json={"genai_timeout_seconds": 150}, headers=ADMIN).status_code == 200
    # the deadline's own hard maximum is the form's ceiling, whatever this
    # deployment's deadline is
    r = c.put(LLM_ROUTE, json={"genai_timeout_seconds": 1801}, headers=ADMIN)
    assert r.status_code == 422 and "genai_timeout_seconds" in r.json()["error"]["message"]
    # the deployment's deadline is the one checked
    monkeypatch.setattr(mc.settings, "genai_deadline_seconds", 100.0)
    r = c.put(LLM_ROUTE, json={"genai_timeout_seconds": 120}, headers=ADMIN)
    assert r.json()["error"]["message"] == "the timeout cannot exceed the call deadline of 100 s"
    # a save that does not touch the timeout is not refused over one stored before
    assert c.put(LLM_ROUTE, json={"genai_temperature": 0.2}, headers=ADMIN).status_code == 200


def test_a_stored_timeout_above_the_deadline_still_works_where_it_is_used(monkeypatch):
    """Refused where it is written, never clamped there; where a value stored
    before the rule is used, an attempt is held to the deadline by design, and
    genai's own view says so."""
    from cam.services.genai import main as genai
    monkeypatch.setattr(genai, "_overrides", {"genai_timeout_seconds": 600.0})
    with TestClient(genai.app) as client:
        view = client.get("/api/genai/config", headers=make_service_headers()).json()
    assert view["timeout_seconds"] == 600.0
    assert view["attempt_timeout_seconds"] == view["deadline_seconds"] == 1800.0


def test_the_put_still_refuses_with_a_422(c):
    for body in ({"agent_revision_limit": 4}, {"tagging_confidence_threshold": 1.5},
                 {"rag_top_k": 51}, {"worker_concurrency": 0}):
        r = c.put("/api/masters/settings", json=body, headers=ADMIN)
        assert r.status_code == 422, body
        assert r.json()["error"]["code"] == "validation_error"
    r = c.put(LLM_ROUTE, data=json.dumps({"genai_temperature": 2.5}),
              headers={**ADMIN, "Content-Type": "application/json"})
    assert r.status_code == 422
