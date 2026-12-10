"""Credential and contact lifecycle, and the session that used to end in a wall.

Two halves of one gap. An `it_admin` could set roles and active and nothing
else, so there was no password reset at all — while the product's own refusal of
a seeded account says "an administrator must reset it" and `DEPLOYMENT.md`
repeats it, and the only actual remedy was `UPDATE users.password_hash` by hand.
Deactivate-and-recreate is not a remedy either: every own-scoped read keys on
the username, so the re-created analyst can see none of their own prior cases,
runs or memos.

And the token TTL was absolute with no refresh: `create_user_token` was called
at exactly two sites, password login and SSO provisioning, so an analyst mid-memo
hit a 60-minute cliff whose only warning was a 401.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

import cam.services.auth.main as auth
from cam.common.security import decode_token
from tests.conftest import make_user_headers

ITADMIN = make_user_headers("itadmin", ["it_admin"])
ANALYST = make_user_headers("analyst1", ["analyst"])
STRONG = "Correct-Horse-9"


def _user(client, username: str) -> dict:
    users = client.get("/api/auth/users", headers=ITADMIN).json()
    return next(u for u in users if u["username"] == username)


def _create(client, username: str, password: str = STRONG) -> dict:
    r = client.post("/api/auth/users", headers=ITADMIN, json={
        "username": username, "display_name": "Test Person",
        "email": f"{username}@bank.example", "password": password,
        "roles": ["analyst"]})
    assert r.status_code == 201, r.text
    return r.json()


# ---- the administrator's reset ---------------------------------------------

def test_an_administrator_can_reset_a_password_without_recreating_the_account():
    with TestClient(auth.app) as c:
        user = _create(c, "reset_me")
        # the account works on its original password
        assert c.post("/api/auth/token", json={"username": "reset_me",
                                               "password": STRONG}).status_code == 200
        r = c.patch(f"/api/auth/users/{user['id']}", headers=ITADMIN,
                    json={"password": "Brand-New-Pass-1"})
        assert r.status_code == 200, r.text
        # the old one stops working and the new one starts, on the SAME account —
        # so every own-scoped read still finds this person's prior work
        assert c.post("/api/auth/token", json={"username": "reset_me",
                                               "password": STRONG}).status_code == 401
        ok = c.post("/api/auth/token", json={"username": "reset_me",
                                             "password": "Brand-New-Pass-1"})
        assert ok.status_code == 200
        assert ok.json()["user"]["id"] == user["id"]


def test_a_reset_is_recorded_as_its_own_action_and_never_carries_the_value(captured_audit):
    """"Somebody's password was changed" is a different security fact from
    "somebody's roles were changed", and an auditor filters on it."""
    with TestClient(auth.app) as c:
        user = _create(c, "audited_reset")
        captured_audit.clear()
        c.patch(f"/api/auth/users/{user['id']}", headers=ITADMIN,
                json={"password": "Another-Good-One-2"})
    resets = [e for e in captured_audit if e["action"] == "user.password_reset"]
    assert len(resets) == 1
    # `entity_label` travels inside `detail` on the wire (ADR-0029)
    assert resets[0]["detail"]["by_administrator"] is True
    assert resets[0]["entity_label"] == "audited_reset"
    # the value appears nowhere in any event this emitted
    assert "Another-Good-One-2" not in str(captured_audit)


def test_a_typo_in_the_email_run_completion_mail_goes_to_is_correctable():
    """It was settable only at creation, so it was permanently wrong."""
    with TestClient(auth.app) as c:
        user = _create(c, "typo_person")
        r = c.patch(f"/api/auth/users/{user['id']}", headers=ITADMIN,
                    json={"email": "right.address@bank.example",
                          "display_name": "Corrected Name"})
        assert r.status_code == 200
        assert r.json()["email"] == "right.address@bank.example"
        assert _user(c, "typo_person")["display_name"] == "Corrected Name"


def test_a_password_the_sign_in_path_would_refuse_is_not_written():
    """Accepting the published development password outside dev mode would
    create an account that cannot sign in and report success — `login` refuses
    it explicitly."""
    with TestClient(auth.app) as c:
        short = c.post("/api/auth/users", headers=ITADMIN, json={
            "username": "too_short", "display_name": "x", "email": "x@b.example",
            "password": "abc", "roles": ["analyst"]})
        assert short.status_code == 422
        assert "10 characters" in short.text


# ---- the holder's own change ------------------------------------------------

def test_a_person_can_change_their_own_password_and_must_know_the_current_one():
    with TestClient(auth.app) as c:
        _create(c, "self_serve")
        token = c.post("/api/auth/token", json={"username": "self_serve",
                                                "password": STRONG}).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        wrong = c.post("/api/auth/password", headers=headers,
                       json={"current_password": "not-it-at-all",
                             "new_password": "Something-Else-3"})
        assert wrong.status_code == 401
        ok = c.post("/api/auth/password", headers=headers,
                    json={"current_password": STRONG, "new_password": "Something-Else-3"})
        assert ok.status_code == 200
        assert c.post("/api/auth/token", json={"username": "self_serve",
                                               "password": "Something-Else-3"}).status_code == 200


def test_every_role_can_change_its_own_password_including_the_it_administrator():
    """It holds `prefs:own` like everyone else — and could not reset its own
    password either, since `UserPatch` carried roles and active only."""
    from cam.common.rbac import ROLE_CAPABILITIES
    for role, caps in ROLE_CAPABILITIES.items():
        if role == "service":
            continue
        assert "prefs:own" in caps, role


# ---- the session cliff ------------------------------------------------------

def test_a_signed_in_caller_can_renew_before_the_wall():
    with TestClient(auth.app) as c:
        _create(c, "renewer")
        first = c.post("/api/auth/token", json={"username": "renewer",
                                                "password": STRONG}).json()
        headers = {"Authorization": f"Bearer {first['access_token']}"}
        r = c.post("/api/auth/refresh", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["expires_in"] == first["expires_in"]
        assert body["user"]["username"] == "renewer"
        # a fresh token, usable in its own right
        assert c.get("/api/auth/me",
                     headers={"Authorization": f"Bearer {body['access_token']}"}
                     ).status_code == 200


def test_renewal_reads_the_roles_from_the_database_not_from_the_token():
    """Otherwise a withdrawn role could be renewed forever off the token that
    still carries it."""
    with TestClient(auth.app) as c:
        user = _create(c, "demoted")
        token = c.post("/api/auth/token", json={"username": "demoted",
                                                "password": STRONG}).json()["access_token"]
        c.patch(f"/api/auth/users/{user['id']}", headers=ITADMIN, json={"roles": ["auditor"]})
        body = c.post("/api/auth/refresh",
                      headers={"Authorization": f"Bearer {token}"}).json()
        assert body["user"]["roles"] == ["auditor"]
        assert decode_token(auth.settings, body["access_token"]).roles == ["auditor"]


def test_a_deactivated_account_cannot_renew_its_way_past_deactivation():
    with TestClient(auth.app) as c:
        user = _create(c, "switched_off")
        token = c.post("/api/auth/token", json={"username": "switched_off",
                                                "password": STRONG}).json()["access_token"]
        c.patch(f"/api/auth/users/{user['id']}", headers=ITADMIN, json={"active": False})
        r = c.post("/api/auth/refresh", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401


def test_a_service_token_is_not_renewable():
    """Services mint their own per call; renewing one would be a long-lived
    internal credential nobody asked for."""
    from tests.conftest import make_service_headers
    with TestClient(auth.app) as c:
        assert c.post("/api/auth/refresh",
                      headers=make_service_headers()).status_code == 403
