"""A number that is not finite is refused with a 422, never a 500 (ADR-0046).

Python's JSON reads NaN, Infinity and -Infinity, and reads 1e400 as infinite.
The settings save refuses such a number in its model, and the 422 handed the
refused input back in `details`, where the renderer, which writes no NaN,
failed on it: every such request answered 500. Before the table of limits the
threshold's own check refused the same request as out of range, and it says
so again, in the words it used then.
"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

import cam.services.master_config.main as mc
from cam.common.db import make_engine, make_session_factory
from cam.common.errors import _serialisable
from cam.services.master_config.models import Base
from tests.conftest import make_user_headers

ADMIN = make_user_headers("admin1", ["business_admin"])
# as they arrive in a hand-made request body; the screen cannot send them
NOT_FINITE = ("NaN", "Infinity", "-Infinity", "1e400")


@pytest.fixture
def client(tmp_path, monkeypatch):
    eng = make_engine(f"sqlite:///{tmp_path}/mc.db")
    Base.metadata.create_all(eng)
    monkeypatch.setattr(mc, "engine", eng)
    monkeypatch.setattr(mc, "SessionLocal", make_session_factory(eng))
    monkeypatch.setattr(mc, "_llm_info", lambda: {})
    with TestClient(mc.app, raise_server_exceptions=False) as c:
        yield c


def _put(c, path: str, body: str):
    return c.put(path, content=body, headers={**ADMIN, "Content-Type": "application/json"})


@pytest.mark.parametrize("raw", [*NOT_FINITE, '"nan"', '"Infinity"'])
def test_a_threshold_that_is_not_finite_is_refused_as_out_of_range(client, raw):
    r = _put(client, "/api/masters/settings", '{"tagging_confidence_threshold": %s}' % raw)
    assert r.status_code == 422, (raw, r.status_code, r.text[:200])
    error = r.json()["error"]
    assert error["code"] == "validation_error"
    assert error["message"] == "tagging_confidence_threshold must be within [0, 1]"
    # nothing was stored
    stored = client.get("/api/masters/settings", headers=ADMIN).json()
    assert stored["tagging_confidence_threshold"] == 0.55


@pytest.mark.parametrize("raw", NOT_FINITE)
def test_a_whole_number_that_is_not_finite_is_refused(client, raw):
    r = _put(client, "/api/masters/settings", '{"agent_revision_limit": %s}' % raw)
    assert r.status_code == 422, (raw, r.status_code, r.text[:200])
    error = r.json()["error"]
    assert error["code"] == "validation_error"
    assert error["message"].startswith("agent_revision_limit: "), error["message"]


@pytest.mark.parametrize("raw", NOT_FINITE)
def test_the_llm_endpoint_refuses_one_the_same_way(client, raw):
    r = _put(client, "/api/masters/llm-config", '{"genai_temperature": %s}' % raw)
    assert r.status_code == 422, (raw, r.status_code, r.text[:200])
    assert r.json()["error"]["code"] == "validation_error"


def test_a_refused_number_that_is_not_finite_is_rendered_as_its_name():
    report = [{"type": "finite_number", "input": math.nan,
               "ctx": {"bounds": [math.inf, -math.inf, 0.5]}}]
    assert _serialisable(report) == [{"type": "finite_number", "input": "nan",
                                      "ctx": {"bounds": ["inf", "-inf", 0.5]}}]
    # and every finite value is left as it was
    assert _serialisable({"n": 1.5, "i": 3, "b": True, "s": "x", "z": None}) == {
        "n": 1.5, "i": 3, "b": True, "s": "x", "z": None}
