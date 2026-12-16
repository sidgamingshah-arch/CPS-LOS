"""OpenID Connect authorization-code (PKCE) adapter for the auth service.

Turns a bank IdP login into the platform's internal identity: it drives the
OIDC dance, verifies the ID token against the issuer's JWKS, and maps IdP
claims/groups to a CAM user + roles. The caller (auth/main.py) then
JIT-provisions the user and mints the SAME internal JWT as password login, so
the gateway and every downstream service are unchanged (NFR-05).

All IdP HTTP (discovery, token exchange, JWKS) goes through httpx so it is
mockable; the client secret is read from the env var NAMED in settings and
never stored/logged (NFR-06).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from urllib.parse import urlencode

import httpx
import jwt

from cam.common.config import get_settings
from cam.common.rbac import ASSIGNABLE_ROLES

settings = get_settings("auth")

# The IdP is authoritative for a person's roles, but not for inventing one:
# a claim naming the internal `service` identity is dropped like any other
# unrecognised group.
KNOWN_ROLES = ASSIGNABLE_ROLES
_STATE_TTL = 600  # seconds a login attempt's state stays valid
# In-memory login-attempt store (state -> nonce/verifier). The auth service runs
# as a single process (run_stack / one systemd unit), so this is sufficient; a
# multi-worker deployment would need a shared store (e.g. the DB or a cache).
_states: dict[str, dict] = {}
_discovery_cache: dict | None = None


class OIDCError(Exception):
    """Any failure in the OIDC flow — surfaced to the user as a login error."""


def enabled() -> bool:
    return bool(settings.auth_oidc_enabled) and bool(settings.oidc_issuer) and bool(settings.oidc_client_id)


def _client_secret() -> str:
    return os.environ.get(settings.oidc_client_secret_env, "")


def _discovery() -> dict:
    global _discovery_cache
    if _discovery_cache is None:
        url = settings.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration"
        with httpx.Client(timeout=10.0) as c:
            resp = c.get(url)
            if resp.status_code >= 400:
                raise OIDCError(f"OIDC discovery failed ({resp.status_code})")
            _discovery_cache = resp.json()
    return _discovery_cache


def _prune() -> None:
    now = time.time()
    for k in [k for k, v in _states.items() if now - v["ts"] > _STATE_TTL]:
        _states.pop(k, None)


def begin_login() -> str:
    """Create a login attempt and return the IdP authorization URL to redirect to."""
    _prune()
    disc = _discovery()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    _states[state] = {"nonce": nonce, "verifier": verifier, "ts": time.time()}
    params = {
        "response_type": "code",
        "client_id": settings.oidc_client_id,
        "redirect_uri": settings.oidc_redirect_uri,
        "scope": settings.oidc_scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{disc['authorization_endpoint']}?{urlencode(params)}"


def _exchange_code(code: str, verifier: str) -> dict:
    disc = _discovery()
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.oidc_redirect_uri,
        "client_id": settings.oidc_client_id,
        "code_verifier": verifier,
    }
    secret = _client_secret()
    if secret:
        data["client_secret"] = secret
    with httpx.Client(timeout=10.0) as c:
        resp = c.post(disc["token_endpoint"], data=data,
                      headers={"Accept": "application/json"})
    if resp.status_code >= 400:
        raise OIDCError(f"OIDC token exchange failed ({resp.status_code})")
    tokens = resp.json()
    if "id_token" not in tokens:
        raise OIDCError("OIDC token response missing id_token")
    return tokens


def _signing_key(id_token: str):
    disc = _discovery()
    with httpx.Client(timeout=10.0) as c:
        resp = c.get(disc["jwks_uri"])
        if resp.status_code >= 400:
            raise OIDCError(f"OIDC JWKS fetch failed ({resp.status_code})")
        keys = (resp.json() or {}).get("keys") or []
    if not keys:
        raise OIDCError("OIDC JWKS empty")
    kid = jwt.get_unverified_header(id_token).get("kid")
    jwk = next((k for k in keys if k.get("kid") == kid), keys[0])
    kty = jwk.get("kty")
    if kty == "RSA":
        return jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk)), jwk.get("alg", "RS256")
    if kty == "EC":
        return jwt.algorithms.ECAlgorithm.from_jwk(json.dumps(jwk)), jwk.get("alg", "ES256")
    raise OIDCError(f"unsupported JWKS key type '{kty}'")


def _verify_id_token(id_token: str, nonce: str) -> dict:
    key, alg = _signing_key(id_token)
    try:
        claims = jwt.decode(
            id_token, key, algorithms=[alg], audience=settings.oidc_client_id,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iat", "aud", "iss"]})
    except jwt.PyJWTError as exc:
        raise OIDCError(f"ID token validation failed: {exc}") from exc
    if nonce and claims.get("nonce") != nonce:
        raise OIDCError("OIDC nonce mismatch")
    return claims


def _map_roles(claims: dict) -> list[str]:
    try:
        role_map = json.loads(settings.oidc_role_map or "{}")
    except json.JSONDecodeError:
        role_map = {}
    groups = claims.get(settings.oidc_groups_claim) or []
    if isinstance(groups, str):
        groups = [g.strip() for g in groups.split(",") if g.strip()]
    roles: list[str] = []
    for g in groups:
        for r in role_map.get(g, []):
            if r in KNOWN_ROLES and r not in roles:
                roles.append(r)
    if not roles:
        for r in (x.strip() for x in settings.oidc_default_roles.split(",")):
            if r in KNOWN_ROLES and r not in roles:
                roles.append(r)
    return roles


def finish_login(code: str, state: str) -> dict:
    """Validate the callback and return the resolved identity:
    {username, display_name, email, roles}. Raises OIDCError on any failure."""
    _prune()
    entry = _states.pop(state, None)
    if not entry:
        raise OIDCError("unknown or expired login state")
    tokens = _exchange_code(code, entry["verifier"])
    claims = _verify_id_token(tokens["id_token"], entry["nonce"])
    username = claims.get(settings.oidc_username_claim) or claims.get("sub")
    if not username:
        raise OIDCError("no username claim in ID token")
    return {
        "username": str(username),
        "display_name": str(claims.get(settings.oidc_name_claim) or username),
        "email": str(claims.get(settings.oidc_email_claim) or ""),
        "roles": _map_roles(claims),
    }
