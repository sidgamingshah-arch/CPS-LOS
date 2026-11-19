"""FinExtract as a built-in CPS service: who a CPS caller is, what the CPS copy ships, and the
summary-page shape CPS's demo filings print.

THE TRUST MODEL. CPS's Java services take the acting human from the ``X-Actor`` header; CPS's
gateway sets it from a verified token when one is presented, else passes it through. Embedded
(``CPS_EMBEDDED=1`` in the process environment — set by ``cps-run.sh`` and by nothing else), this
module does the same: a request carrying ``X-Actor`` is authenticated as that principal with no
session login, its role from ``X-CPS-Roles`` through ``[cps].role_map``, else ``[cps].default_role``.
The actor is the principal's username, so it owns what it uploads and is what the audit trail
records. Without the switch the header is ignored and authentication is exactly as before.
"""
from __future__ import annotations

import tomllib

import pytest

from app.core.models.geometry import BBox
from app.services.row_reconstruct import Word, _scan_row
from tests.fixtures.generate import make_native_pdf
from tests.run_pins import run_body


@pytest.fixture
def embedded(monkeypatch):
    monkeypatch.setenv("CPS_EMBEDDED", "1")


@pytest.fixture
def not_embedded(monkeypatch):
    monkeypatch.delenv("CPS_EMBEDDED", raising=False)


def _me(client, **headers):
    return client.get("/api/v1/me", headers=headers)


# --- the switch ------------------------------------------------------------------------------------

def test_x_actor_is_ignored_unless_the_process_is_embedded(anon_client, not_embedded):
    """The header is trusted only inside CPS. Outside it, asserting an actor — or CPS roles —
    authenticates nobody: normal auth applies, and an anonymous caller is still a 401."""
    assert _me(anon_client, **{"X-Actor": "analyst.user"}).status_code == 401
    assert _me(anon_client, **{"X-Actor": "admin.user", "X-CPS-Roles": "ADMIN"}).status_code == 401


def test_config_cannot_switch_embedded_mode_on(not_embedded):
    """Only the environment can: the [cps] table in config.toml configures roles, never the trust."""
    from app.config import cps_embedded, get_settings

    assert get_settings().cps.default_role == "analyst"
    assert cps_embedded() is False


def test_a_session_still_authenticates_when_not_embedded(anon_client, auth, not_embedded):
    me = _me(anon_client, **auth("analyst")).json()
    assert me["username"] == "analyst" and me["via"] == "session"


# --- the embedded principal ------------------------------------------------------------------------

def test_an_embedded_actor_is_the_principal_with_the_default_role(anon_client, embedded):
    r = _me(anon_client, **{"X-Actor": "analyst.user"})
    assert r.status_code == 200, r.text
    me = r.json()
    assert (me["username"], me["name"], me["via"], me["role"]) == (
        "analyst.user", "analyst.user", "cps-actor", "analyst")
    # The default role is one analyst-type work proceeds with: upload, run, edit.
    for perm in ("documents:manage", "pipeline:run", "extraction:edit", "extraction:view"):
        assert perm in me["permissions"]


@pytest.mark.parametrize("roles, expected", [
    ("CREDIT_OFFICER", "reviewer"),
    ("COMPLIANCE, CREDIT_OFFICER", "reviewer"),       # an unmapped role is skipped
    ("CREDIT_OPS,CREDIT_OFFICER", "analyst"),         # the FIRST role that maps decides
    ("rm", "analyst"),                                # case-insensitive
    ("ADMIN", "admin"),
    ("reviewer", "reviewer"),                         # a FinExtract role name is itself
])
def test_cps_roles_map_onto_finextract_roles(anon_client, embedded, roles, expected):
    me = _me(anon_client, **{"X-Actor": "someone", "X-CPS-Roles": roles}).json()
    assert me["role"] == expected and me["via"] == "cps-actor"


def test_a_roles_header_naming_no_mapped_role_is_refused_not_defaulted(anon_client, embedded):
    """CPS said who this is — a compliance officer — so handing them the default analyst role
    would grant what they do not hold."""
    r = _me(anon_client, **{"X-Actor": "compliance.officer", "X-CPS-Roles": "COMPLIANCE"})
    assert r.status_code == 403
    assert "X-CPS-Roles" in r.json()["detail"]


def test_a_blank_roles_header_takes_the_default(anon_client, embedded):
    me = _me(anon_client, **{"X-Actor": "analyst.user", "X-CPS-Roles": " "}).json()
    assert me["role"] == "analyst"


def test_a_finextract_session_outranks_x_actor(anon_client, auth, embedded):
    """A real session is authoritative, embedded or not — a header can never re-identify it."""
    me = _me(anon_client, **{**auth("reviewer"), "X-Actor": "analyst.user"}).json()
    assert (me["username"], me["via"], me["role"]) == ("reviewer", "session", "reviewer")


def test_a_bearer_token_that_is_no_finextract_session_falls_through_to_x_actor(anon_client,
                                                                               embedded):
    """CPS's gateway forwards ITS OWN bearer token beside the X-Actor it verified."""
    me = _me(anon_client, **{"Authorization": "Bearer cps.hmac.token",
                             "X-Actor": "analyst.user"}).json()
    assert (me["username"], me["via"]) == ("analyst.user", "cps-actor")


def test_an_oversized_actor_is_refused(anon_client, embedded):
    assert _me(anon_client, **{"X-Actor": "a" * 129}).status_code == 400


def test_the_reviewer_mapping_keeps_reviewer_limits(anon_client, embedded):
    r = anon_client.post("/api/v1/documents",
                         headers={"X-Actor": "credit.officer", "X-CPS-Roles": "CREDIT_OFFICER"},
                         files={"file": ("bs.pdf", make_native_pdf(), "application/pdf")})
    assert r.status_code == 403


# --- the actor on the record -----------------------------------------------------------------------

def test_the_actor_owns_its_upload_and_is_on_the_audit_trail(anon_client, embedded):
    from app.db.base import SessionLocal
    from app.db.models import Document, ExtractionRun

    mine = {"X-Actor": "cps.analyst.audit"}
    other = {"X-Actor": "cps.analyst.other"}
    up = anon_client.post("/api/v1/documents", headers=mine,
                          files={"file": ("bs.pdf", make_native_pdf(), "application/pdf")})
    assert up.status_code == 201, up.text
    doc_id = up.json()["id"]

    # Another CPS actor of the same role does not see it — ownership is per actor.
    assert anon_client.get(f"/api/v1/documents/{doc_id}/audit", headers=other).status_code == 404
    assert doc_id not in {d["id"] for d in
                          anon_client.get("/api/v1/documents", headers=other).json()["documents"]}

    started = anon_client.post(f"/api/v1/documents/{doc_id}/extractions", headers=mine,
                               json=run_body())
    assert started.status_code == 202, started.text
    run_id = started.json()["run_id"]

    trail = anon_client.get(f"/api/v1/documents/{doc_id}/audit", headers=mine).json()["entries"]
    entry = next(e for e in trail if e["run_id"] == run_id)
    assert entry["action"] == "extraction" and entry["actor"] == "cps.analyst.audit"

    with SessionLocal() as session:
        assert session.get(Document, doc_id).owner == "cps.analyst.audit"
        opts = session.get(ExtractionRun, run_id).options
        assert (opts["started_by"], opts["started_via"]) == ("cps.analyst.audit", "cps-actor")


def test_a_session_run_records_the_session_user(client):
    """Not only CPS: every extraction now names who started it."""
    doc_id = client.post("/api/v1/documents",
                         files={"file": ("bs.pdf", make_native_pdf("Statement of Financial "
                                                                   "Position"),
                                         "application/pdf")}).json()["id"]
    # `force`: the session's database is shared, and an earlier test's run of the same bytes would
    # otherwise be adopted rather than a new one started.
    run_id = client.post(f"/api/v1/documents/{doc_id}/extractions",
                         json=run_body({"force": True})).json()["run_id"]
    trail = client.get(f"/api/v1/documents/{doc_id}/audit").json()["entries"]
    assert next(e for e in trail if e["run_id"] == run_id)["actor"] == "admin"


# --- what the CPS copy ships -----------------------------------------------------------------------

def test_the_cps_copy_ships_no_model_and_verifies_tls():
    """The source repository shipped an internal gateway with TLS verification OFF. The CPS copy
    ships the offline stub, verifies TLS, and names no internal host — in the file AND in the
    built-in defaults, so a missing or partial config.toml cannot bring either back."""
    from app import config

    shipped = tomllib.loads(config._CONFIG_TOML.read_text(encoding="utf-8"))
    assert shipped["llm"]["provider"] == "stub"
    assert shipped["llm"]["disable_ssl_verify"] is False
    assert not shipped["llm"]["base_url"]
    assert shipped["ocr"]["engine"] == "stub"
    built = config.LlmSettings()
    assert (built.provider, built.disable_ssl_verify, built.base_url) == ("stub", False, "")
    assert config.OcrSettings().engine == "stub"


def test_the_cps_copy_names_a_default_template():
    from app import config

    shipped = tomllib.loads(config._CONFIG_TOML.read_text(encoding="utf-8"))
    assert shipped["extraction"]["default_template_key"] == "output_csv_indas_v1"
    # …and the code's own default keeps the upstream rule (no named default).
    assert config.ExtractionSettings().default_template_key == ""


def test_an_unknown_role_in_the_cps_config_fails_at_startup():
    from app.config import CpsSettings

    with pytest.raises(ValueError, match="default_role"):
        CpsSettings(default_role="superuser")
    with pytest.raises(ValueError, match="role_map"):
        CpsSettings(role_map={"CREDIT_OFFICER": "approver"})


def test_health_names_the_module(anon_client):
    body = anon_client.get("/health").json()
    assert body["status"] == "ok" and body["module"] == "finextract"


# --- "Caption: INR amount" -------------------------------------------------------------------------

H = 0.0107


def _w(text: str, x0: float, x1: float, y: float = 0.30) -> Word:
    return Word(text=text, bbox=BBox(x0=x0, y0=y, x1=x1, y1=y + H))


def test_a_caption_ending_in_a_colon_takes_the_currency_and_figure_after_it():
    """CPS's demo filing prints every figure as "Caption: INR amount" on one line, words set tight.
    Read as a RATE written into a sentence (the "of ₹ 1.50" rule), every line was caption only and
    the page produced no rows at all. A colon closes the caption: the figure is the row's value,
    and the currency word marks the figure, not the caption."""
    row = [_w("Revenue", 0.087, 0.161), _w("from", 0.166, 0.203), _w("operations:", 0.208, 0.299),
           _w("INR", 0.304, 0.336), _w("6,840,000,000", 0.341, 0.459)]
    label, _ref, values = _scan_row(row)
    assert [w.text for w in label] == ["Revenue", "from", "operations:"]
    assert [w.text for w in values] == ["6,840,000,000"]


def test_a_rate_in_a_sentence_stays_the_captions():
    """Unchanged: "of INR 1.50" tight after a word of the caption is a rate, not the figure."""
    row = [_w("Interim", 0.087, 0.140), _w("dividend", 0.145, 0.210), _w("of", 0.215, 0.230),
           _w("INR", 0.235, 0.265), _w("1.50", 0.270, 0.300), _w("273.60", 0.700, 0.760)]
    label, _ref, values = _scan_row(row)
    assert [w.text for w in label][-2:] == ["INR", "1.50"]
    assert [w.text for w in values] == ["273.60"]


def test_a_colon_inside_an_open_bracket_still_keeps_the_rate_in_the_caption():
    row = [_w("(previous", 0.087, 0.150), _w("year:", 0.155, 0.190), _w("INR", 0.195, 0.225),
           _w("3.00", 0.230, 0.260), _w("per", 0.265, 0.285), _w("share)", 0.290, 0.330),
           _w("364.80", 0.700, 0.760)]
    label, _ref, values = _scan_row(row)
    assert "3.00" in [w.text for w in label] and "INR" in [w.text for w in label]
    assert [w.text for w in values] == ["364.80"]
