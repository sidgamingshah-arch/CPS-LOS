"""Enterprise SSO (OpenID Connect) adapter + auth endpoints.

Covers the authorization-code/PKCE dance, id_token verification against a
mocked JWKS, IdP-group -> CAM-role mapping, and the /api/auth/oidc/callback
endpoint that JIT-provisions the user and mints the SAME internal JWT as
password login (NFR-05). All IdP HTTP (discovery, token, JWKS) is mocked; the
signing key is a throwaway RSA pair whose public half is served as a JWK.
"""
from __future__ import annotations

import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import cam.services.auth.main as auth
from cam.services.auth import oidc

_RealClient = httpx.Client

ISSUER = "https://idp.test"
CLIENT_ID = "cam-client"
DISCOVERY = {
    "issuer": ISSUER,
    "authorization_endpoint": f"{ISSUER}/authorize",
    "token_endpoint": f"{ISSUER}/token",
    "jwks_uri": f"{ISSUER}/jwks",
}

# One throwaway RSA keypair for the mock IdP: id_tokens are signed with the
# private key; the public half is published as a JWK on the mock JWKS endpoint.
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PRIV_PEM = _KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption())
_JWK = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(_KEY.public_key()))
_JWK.update({"kid": "test-1", "alg": "RS256", "use": "sig"})


def _make_id_token(*, nonce, groups=("cam-analysts",), sub="u-42",
                   username="jsmith", name="Jordan Smith",
                   email="jsmith@bank.example", iss=ISSUER, aud=CLIENT_ID,
                   exp_delta=300):
    now = int(time.time())
    claims = {"iss": iss, "aud": aud, "sub": sub, "iat": now, "exp": now + exp_delta,
              "nonce": nonce, "preferred_username": username, "name": name,
              "email": email, "groups": list(groups)}
    return jwt.encode(claims, _PRIV_PEM, algorithm="RS256", headers={"kid": "test-1"})


def _install_mock_idp(monkeypatch, box):
    """Route every httpx.Client the oidc adapter opens to a mock IdP. `box` holds
    the id_token the token endpoint should return (set by each test)."""
    def handler(request):
        path = urlparse(str(request.url)).path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json=DISCOVERY)
        if path == "/token":
            return httpx.Response(200, json={"id_token": box.get("id_token", ""),
                                             "access_token": "at", "token_type": "Bearer"})
        if path == "/jwks":
            return httpx.Response(200, json={"keys": [_JWK]})
        return httpx.Response(404, json={"error": "not_found"})

    def fake_client(*args, **kwargs):
        return _RealClient(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(httpx, "Client", fake_client)


def _configure(monkeypatch, *, oidc_enabled=True, password_enabled=True,
               role_map='{"cam-analysts": ["analyst"], "cam-reviewers": ["reviewer"]}',
               default_roles=""):
    # oidc.settings and auth.main.settings are the same lru_cached "auth" object.
    s = oidc.settings
    monkeypatch.setattr(s, "auth_oidc_enabled", oidc_enabled)
    monkeypatch.setattr(s, "auth_password_enabled", password_enabled)
    monkeypatch.setattr(s, "oidc_issuer", ISSUER)
    monkeypatch.setattr(s, "oidc_client_id", CLIENT_ID)
    monkeypatch.setattr(s, "oidc_redirect_uri", "https://cam.test/api/auth/oidc/callback")
    monkeypatch.setattr(s, "oidc_role_map", role_map)
    monkeypatch.setattr(s, "oidc_default_roles", default_roles)
    monkeypatch.setattr(s, "app_base_url", "https://cam.test")
    monkeypatch.setattr(s, "oidc_post_login_redirect", "")
    return s


@pytest.fixture(autouse=True)
def _reset_oidc_state():
    oidc._discovery_cache = None
    oidc._states.clear()
    yield
    oidc._discovery_cache = None
    oidc._states.clear()


# ---- adapter unit tests ---------------------------------------------------

def test_begin_login_builds_pkce_authorize_url(monkeypatch):
    _configure(monkeypatch)
    _install_mock_idp(monkeypatch, {})
    url = oidc.begin_login()
    assert url.startswith(f"{ISSUER}/authorize?")
    q = parse_qs(urlparse(url).query)
    assert q["response_type"] == ["code"]
    assert q["client_id"] == [CLIENT_ID]
    assert q["code_challenge_method"] == ["S256"]
    assert q["code_challenge"][0] and q["nonce"][0]
    assert q["state"][0] in oidc._states  # retained server-side for the callback


def test_finish_login_maps_groups_to_roles(monkeypatch):
    _configure(monkeypatch)
    box = {}
    _install_mock_idp(monkeypatch, box)
    q = parse_qs(urlparse(oidc.begin_login()).query)
    box["id_token"] = _make_id_token(nonce=q["nonce"][0], groups=["cam-analysts"])
    identity = oidc.finish_login("code-xyz", q["state"][0])
    assert identity["username"] == "jsmith"
    assert identity["display_name"] == "Jordan Smith"
    assert identity["email"] == "jsmith@bank.example"
    assert identity["roles"] == ["analyst"]


def test_finish_login_unknown_state_rejected(monkeypatch):
    _configure(monkeypatch)
    _install_mock_idp(monkeypatch, {})
    with pytest.raises(oidc.OIDCError):
        oidc.finish_login("code", "no-such-state")


def test_finish_login_nonce_mismatch_rejected(monkeypatch):
    _configure(monkeypatch)
    box = {}
    _install_mock_idp(monkeypatch, box)
    q = parse_qs(urlparse(oidc.begin_login()).query)
    box["id_token"] = _make_id_token(nonce="attacker-picked")  # not the issued nonce
    with pytest.raises(oidc.OIDCError):
        oidc.finish_login("code", q["state"][0])


def test_finish_login_wrong_audience_rejected(monkeypatch):
    _configure(monkeypatch)
    box = {}
    _install_mock_idp(monkeypatch, box)
    q = parse_qs(urlparse(oidc.begin_login()).query)
    box["id_token"] = _make_id_token(nonce=q["nonce"][0], aud="a-different-client")
    with pytest.raises(oidc.OIDCError):
        oidc.finish_login("code", q["state"][0])


def test_finish_login_expired_token_rejected(monkeypatch):
    _configure(monkeypatch)
    box = {}
    _install_mock_idp(monkeypatch, box)
    q = parse_qs(urlparse(oidc.begin_login()).query)
    box["id_token"] = _make_id_token(nonce=q["nonce"][0], exp_delta=-10)  # already expired
    with pytest.raises(oidc.OIDCError):
        oidc.finish_login("code", q["state"][0])


def test_finish_login_falls_back_to_default_roles(monkeypatch):
    _configure(monkeypatch, role_map="{}", default_roles="analyst")
    box = {}
    _install_mock_idp(monkeypatch, box)
    q = parse_qs(urlparse(oidc.begin_login()).query)
    box["id_token"] = _make_id_token(nonce=q["nonce"][0], groups=["unmapped-group"])
    identity = oidc.finish_login("code", q["state"][0])
    assert identity["roles"] == ["analyst"]


def test_finish_login_state_is_single_use(monkeypatch):
    _configure(monkeypatch)
    box = {}
    _install_mock_idp(monkeypatch, box)
    q = parse_qs(urlparse(oidc.begin_login()).query)
    box["id_token"] = _make_id_token(nonce=q["nonce"][0])
    oidc.finish_login("code", q["state"][0])
    with pytest.raises(oidc.OIDCError):  # replay of the same state is rejected
        oidc.finish_login("code", q["state"][0])


# ---- endpoint / integration tests -----------------------------------------

def test_config_endpoint_reflects_enabled_sso(monkeypatch):
    _configure(monkeypatch)
    with TestClient(auth.app) as c:
        cfg = c.get("/api/auth/config").json()
    assert cfg["oidc_enabled"] is True
    assert cfg["password_enabled"] is True
    assert cfg["oidc_login_url"] == "/api/auth/oidc/login"


def test_config_endpoint_password_only_by_default(monkeypatch):
    monkeypatch.setattr(oidc.settings, "auth_oidc_enabled", False)
    with TestClient(auth.app) as c:
        cfg = c.get("/api/auth/config").json()
    assert cfg["oidc_enabled"] is False
    assert cfg["oidc_login_url"] is None
    assert cfg["password_enabled"] is True


def test_password_login_disabled_returns_403(monkeypatch):
    _configure(monkeypatch, password_enabled=False)
    with TestClient(auth.app) as c:
        r = c.post("/api/auth/token", json={"username": "analyst1", "password": "Demo#2026"})
    assert r.status_code == 403


def test_oidc_login_404_when_disabled(monkeypatch):
    monkeypatch.setattr(oidc.settings, "auth_oidc_enabled", False)
    with TestClient(auth.app) as c:
        r = c.get("/api/auth/oidc/login", follow_redirects=False)
    assert r.status_code == 404


def test_oidc_callback_provisions_user_and_mints_working_token(monkeypatch):
    _configure(monkeypatch)
    box = {}
    _install_mock_idp(monkeypatch, box)
    with TestClient(auth.app) as c:
        login = c.get("/api/auth/oidc/login", follow_redirects=False)
        assert login.status_code == 302
        q = parse_qs(urlparse(login.headers["location"]).query)
        box["id_token"] = _make_id_token(nonce=q["nonce"][0], username="newhire",
                                         name="New Hire", email="newhire@bank.example",
                                         groups=["cam-reviewers"])
        cb = c.get(f"/api/auth/oidc/callback?code=abc&state={q['state'][0]}",
                   follow_redirects=False)
        assert cb.status_code == 302
        loc = cb.headers["location"]
        assert loc.startswith("https://cam.test/auth/callback#")
        frag = parse_qs(urlparse(loc).fragment)
        token = frag["access_token"][0]
        assert int(frag["expires_in"][0]) > 0
        # the minted internal token is a normal CAM token: it works everywhere.
        me = c.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        body = me.json()
        assert body["username"] == "newhire"
        assert body["display_name"] == "New Hire"
        assert body["roles"] == ["reviewer"]


def test_oidc_callback_error_param_redirects_to_login(monkeypatch):
    _configure(monkeypatch)
    _install_mock_idp(monkeypatch, {})
    with TestClient(auth.app) as c:
        cb = c.get("/api/auth/oidc/callback?error=access_denied"
                   "&error_description=user%20cancelled", follow_redirects=False)
    assert cb.status_code == 302
    loc = cb.headers["location"]
    assert loc.startswith("https://cam.test/login?sso_error=")
    assert "cancelled" in parse_qs(urlparse(loc).query)["sso_error"][0]


def test_oidc_callback_bad_state_redirects_with_error(monkeypatch):
    _configure(monkeypatch)
    _install_mock_idp(monkeypatch, {})
    with TestClient(auth.app) as c:
        cb = c.get("/api/auth/oidc/callback?code=abc&state=forged", follow_redirects=False)
    assert cb.status_code == 302
    assert "/login?sso_error=" in cb.headers["location"]


def test_oidc_callback_blocks_deactivated_user(monkeypatch):
    _configure(monkeypatch)
    box = {}
    _install_mock_idp(monkeypatch, box)
    from cam.services.auth.models import User
    with TestClient(auth.app) as c:
        with auth.SessionLocal() as db:
            db.add(User(username="ghost", display_name="Ghost", email="ghost@bank.example",
                        roles=["analyst"], password_hash=auth.hash_password("x"), active=False))
            db.commit()
        login = c.get("/api/auth/oidc/login", follow_redirects=False)
        q = parse_qs(urlparse(login.headers["location"]).query)
        box["id_token"] = _make_id_token(nonce=q["nonce"][0], username="ghost",
                                         groups=["cam-analysts"])
        cb = c.get(f"/api/auth/oidc/callback?code=abc&state={q['state'][0]}",
                   follow_redirects=False)
    assert cb.status_code == 302
    loc = cb.headers["location"]
    assert "/login?sso_error=" in loc
    assert "deactivated" in parse_qs(urlparse(loc).query)["sso_error"][0]
