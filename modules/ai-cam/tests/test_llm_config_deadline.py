"""The LLM config read says this deployment's call deadline (ADR-0043).

The timeout field's hint, its maximum and the page's own range check each said
something different from the refusal the save gives, "the timeout cannot exceed
the call deadline of N s", because the screen could not read N. The read now
carries it as `call_deadline_seconds`. It is the deployment's, so it is read
only: sent back, the save ignores it and the deadline stays what it was.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.genai.main as genai
import cam.services.master_config.main as mc
from cam.common.db import make_engine, make_session_factory
from cam.services.master_config.models import Base, Setting
from tests.conftest import make_user_headers

ADMIN = make_user_headers("admin1", ["business_admin"])
ANALYST = make_user_headers("analyst1", ["analyst"])
ROUTE = "/api/masters/llm-config"


@pytest.fixture
def client(tmp_path, monkeypatch):
    eng = make_engine(f"sqlite:///{tmp_path}/mc.db")
    Base.metadata.create_all(eng)
    monkeypatch.setattr(mc, "engine", eng)
    monkeypatch.setattr(mc, "SessionLocal", make_session_factory(eng))
    monkeypatch.setattr(mc, "_reload_genai", lambda: None)
    with TestClient(mc.app) as c:
        yield c


def _stored() -> set[str]:
    with mc.SessionLocal() as db:
        return set(db.scalars(select(Setting.key)).all())


def test_the_read_carries_the_call_deadline(client):
    for headers in (ADMIN, ANALYST):
        cfg = client.get(ROUTE, headers=headers).json()
        assert cfg["call_deadline_seconds"] == float(mc.settings.genai_deadline_seconds) == 1800.0


def test_the_deadline_is_this_deployments_own(client, monkeypatch):
    monkeypatch.setattr(mc.settings, "genai_deadline_seconds", 100.0)
    assert client.get(ROUTE, headers=ADMIN).json()["call_deadline_seconds"] == 100.0
    # the save is held to the same number the read gives
    r = client.put(ROUTE, json={"genai_timeout_seconds": 120}, headers=ADMIN)
    assert r.status_code == 422
    assert r.json()["error"]["message"] == "the timeout cannot exceed the call deadline of 100 s"


def test_sending_the_deadline_back_changes_nothing(client, captured_audit, monkeypatch):
    r = client.put(ROUTE, json={"call_deadline_seconds": 10, "genai_temperature": 0.2},
                   headers=ADMIN)
    assert r.status_code == 200, r.text
    assert _stored() == {"genai_temperature"}
    cfg = client.get(ROUTE, headers=ADMIN).json()
    assert (cfg["call_deadline_seconds"], cfg["genai_temperature"]) == (1800.0, 0.2)
    # the save records only what it stored
    [saved] = [e for e in captured_audit if e["action"] == "settings.updated"]
    assert saved["detail"]["after"] == {"genai_temperature": 0.2}
    # and whatever is sent, the timeout is held to the deployment's deadline,
    # here one set below the 1,800 s default
    monkeypatch.setattr(mc.settings, "genai_deadline_seconds", 150.0)
    r = client.put(ROUTE, json={"call_deadline_seconds": 500, "genai_timeout_seconds": 155},
                   headers=ADMIN)
    assert r.status_code == 422
    assert r.json()["error"]["message"] == "the timeout cannot exceed the call deadline of 150 s"
    # genai, which reads this route for its overrides, never takes it for one
    assert "call_deadline_seconds" not in genai._LLM_OVERRIDE_FIELDS
