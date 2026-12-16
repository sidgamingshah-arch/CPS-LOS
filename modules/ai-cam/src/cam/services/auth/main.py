"""auth-adapter — dev stand-in for bank IdP SSO (prod: OIDC/SAML, swap this
service only; NFR-05). Owns users/roles (IT-admin managed) and user output
preference profiles (FR-B01/B05).
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
from typing import Literal
from urllib.parse import quote, urlencode

from fastapi import Depends
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select

from cam.common import audit, embedded, rbac
from cam.common.app_factory import create_app
from cam.common.config import get_settings
from cam.common.db import make_engine, make_session_factory
from cam.common.errors import ApiError
from cam.common.security import Principal, create_user_token, make_auth_dependencies

from . import oidc
from .models import Base, PreferenceProfile, User

log = logging.getLogger("cam.auth")

settings = get_settings("auth")
engine = make_engine(settings.resolved_db_url())
SessionLocal = make_session_factory(engine)
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

app = create_app(settings, "CAM auth-adapter")

# ---------------------------------------------------------------- first boot
#
# An empty user table is a chicken-and-egg problem: somebody has to be able to
# sign in to create anybody else. There are three answers here and they are
# deliberately different in kind.
#
# 1. DEV MODE seeds the walkthrough accounts below, one per role, on a shared
#    password. Convenient and completely unacceptable in a deployment — which is
#    why it is gated on `dev_mode` rather than on the table being empty. It used
#    to run on ANY empty auth database, so a production first boot created seven
#    accounts with `@bank.example` addresses and a password published in the
#    source and in the README.
# 2. A BOOTSTRAP ADMIN, from CAM_BOOTSTRAP_USERNAME + CAM_BOOTSTRAP_PASSWORD. One
#    account, one role (it_admin), credentials the operator chose, nothing
#    shipped. This is how a password-login deployment gets started.
# 3. SSO, where the first sign-in JIT-provisions the user and none of this runs.
#
# With none of the three, the table stays empty and nobody can sign in — which is
# the correct outcome, and the startup log says so rather than leaving it to be
# discovered at the login screen.
DEV_PASSWORD = os.environ.get("CAM_DEV_PASSWORD", "Demo#2026")
DEV_USERS = [
    ("admin1", "Asha Iyer", ["business_admin"]),
    ("admin2", "Rohit Menon", ["business_admin"]),
    ("itadmin", "Priya Nair", ["it_admin"]),
    ("analyst1", "Kunal Verma", ["analyst"]),
    ("analyst2", "Sneha Rao", ["analyst"]),
    ("reviewer1", "Vikram Joshi", ["reviewer"]),
    ("auditor1", "Meera Krishnan", ["auditor"]),
]
BOOTSTRAP_ROLES = ["it_admin"]


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, _ = stored.split("$", 1)
    except ValueError:
        return False
    return secrets.compare_digest(hash_password(password, salt), stored)


def _seed_first_user(db) -> None:
    """Populate an empty user table by exactly one of the routes above."""
    if settings.dev_mode:
        for username, display, roles in DEV_USERS:
            db.add(User(username=username, display_name=display,
                        email=f"{username}@bank.example", roles=roles,
                        password_hash=hash_password(DEV_PASSWORD)))
        log.warning("dev mode: seeded %d walkthrough account(s) on a shared password. "
                    "Do not run with CAM_DEV_MODE set outside development.",
                    len(DEV_USERS))
        return

    username = (os.environ.get("CAM_BOOTSTRAP_USERNAME") or "").strip()
    password = os.environ.get("CAM_BOOTSTRAP_PASSWORD") or ""
    if username and password:
        db.add(User(username=username, display_name=username, email="",
                    roles=list(BOOTSTRAP_ROLES),
                    password_hash=hash_password(password)))
        log.info("bootstrapped the initial %s account '%s' from the environment",
                 "/".join(BOOTSTRAP_ROLES), username)
        return

    log.warning("no users exist and none were seeded. Sign-in requires either SSO "
                "(CAM_AUTH_OIDC_ENABLED), a bootstrap account "
                "(CAM_BOOTSTRAP_USERNAME + CAM_BOOTSTRAP_PASSWORD), or "
                "CAM_DEV_MODE=1 for the local walkthrough accounts.")


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if not db.scalar(select(User).limit(1)):
            _seed_first_user(db)
            db.add(PreferenceProfile(user_id=None, updated_by="system"))  # org default
            db.commit()


class LoginRequest(BaseModel):
    username: str
    password: str


class PreferenceInput(BaseModel):
    tonality: Literal["crisp", "narrative"]
    structure_bias: Literal["bullets", "paragraphs"]
    table_usage: Literal["auto", "prefer", "avoid"]
    length: Literal["concise", "standard", "detailed"]


class UserCreate(BaseModel):
    username: str
    display_name: str = ""
    email: str = ""
    roles: list[str]
    password: str


class UserPatch(BaseModel):
    roles: list[str] | None = None
    active: bool | None = None
    # Credential and contact lifecycle. An it_admin could set none of these
    # after creation, so there was no password reset at all — the product's own
    # refusal of a seeded account says "an administrator must reset it" and
    # DEPLOYMENT.md repeats it, and the only way to do it was UPDATE
    # users.password_hash by hand. Deactivating and re-creating is not a
    # remedy: every own-scoped read keys on the username, so the re-created
    # analyst can see none of their own prior cases, runs or memos.
    password: str | None = None
    display_name: str | None = None
    # A typo here sends every run-completion mail to the wrong address, and was
    # permanently uncorrectable.
    email: str | None = None


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


@app.get("/api/auth/config")
def auth_config():
    """Public: lets the SPA decide which sign-in affordances to show."""
    dev = bool(settings.dev_mode)
    return {"oidc_enabled": oidc.enabled(),
            "password_enabled": bool(settings.auth_password_enabled),
            # whether the walkthrough accounts exist to be offered. The SPA must
            # not decide this for itself: it used to list them whenever password
            # login was on, which is the shipped default.
            "dev_mode": dev,
            # ...and the accounts themselves come from HERE, not from a constant in
            # the SPA. A frontend constant is in the served bundle whatever the page
            # decides to render, so `Demo#2026` and six usernames were downloadable
            # from an unauthenticated /assets URL in every deployment.
            "dev_accounts": ([{"username": u, "roles": r} for u, _d, r in DEV_USERS]
                             if dev else []),
            "dev_password": DEV_PASSWORD if dev else "",
            "oidc_login_url": "/api/auth/oidc/login" if oidc.enabled() else None}


@app.post("/api/auth/token")
def login(body: LoginRequest):
    if not settings.auth_password_enabled:
        raise ApiError.forbidden("password login is disabled; sign in with SSO")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == body.username))
        if not user or not user.active or not verify_password(body.password, user.password_hash):
            raise ApiError.unauthorized("invalid credentials")
        # The walkthrough password is PUBLISHED — in this file, in the README and on
        # the dev sign-in page — so it is treated exactly like the built-in signing
        # key: never accepted outside developer mode. Gating only the SEEDING left
        # the accounts alive and logging in the moment a dev database was promoted,
        # which is how one of these installs would actually go wrong.
        if not settings.dev_mode and verify_password(DEV_PASSWORD, user.password_hash):
            log.error("refused sign-in for '%s': the account still carries the "
                      "published development password. Reset it, or delete the "
                      "account.", user.username)
            raise ApiError.unauthorized(
                "this account still uses the published development password and "
                "cannot be used outside developer mode; an administrator must reset it")
        token, ttl = create_user_token(settings, sub=user.id, username=user.username,
                                       display_name=user.display_name, roles=list(user.roles))
        audit.emit(settings, action="user.login", entity_type="user", entity_id=user.id,
                   principal=Principal(sub=user.id, username=user.username, roles=list(user.roles)))
        return {"access_token": token, "token_type": "bearer", "expires_in": ttl,
                "user": user.to_dict()}


def _sso_redirect(msg: str) -> RedirectResponse:
    base = (settings.oidc_post_login_redirect or settings.app_base_url).rstrip("/")
    return RedirectResponse(f"{base}/login?sso_error={quote(msg)}", status_code=302)


def _provision_and_token(db, identity: dict):
    """JIT-provision (or refresh) the SSO user and mint the internal JWT."""
    user = db.scalar(select(User).where(User.username == identity["username"]))
    if user is not None and not user.active:
        raise oidc.OIDCError("this account is deactivated")
    if user is None:
        user = User(username=identity["username"], display_name=identity["display_name"],
                    email=identity["email"], roles=identity["roles"],
                    password_hash=hash_password(secrets.token_urlsafe(32)))  # unusable password
        db.add(user)
        db.flush()
        audit.emit(settings, action="user.created", entity_type="user", entity_id=user.id,
                   principal=Principal(sub=user.id, username=user.username, roles=list(user.roles)),
                   detail={"username": user.username, "roles": list(user.roles), "source": "oidc"})
    else:
        # the IdP is authoritative for profile; update roles only when it mapped
        # some, so a missing groups claim never silently de-provisions a user.
        user.display_name = identity["display_name"] or user.display_name
        user.email = identity["email"] or user.email
        if identity["roles"]:
            user.roles = identity["roles"]
    token, ttl = create_user_token(settings, sub=user.id, username=user.username,
                                   display_name=user.display_name, roles=list(user.roles))
    audit.emit(settings, action="user.login", entity_type="user", entity_id=user.id,
               principal=Principal(sub=user.id, username=user.username, roles=list(user.roles)),
               detail={"method": "oidc"})
    db.commit()
    return token, ttl


@app.get("/api/auth/oidc/login")
def oidc_login():
    if not oidc.enabled():
        raise ApiError.not_found("oidc")
    try:
        return RedirectResponse(oidc.begin_login(), status_code=302)
    except oidc.OIDCError as exc:
        return _sso_redirect(str(exc))


@app.get("/api/auth/oidc/callback")
def oidc_callback(code: str = "", state: str = "", error: str = "", error_description: str = ""):
    if error:
        return _sso_redirect(error_description or error)
    try:
        if not oidc.enabled():
            raise oidc.OIDCError("SSO is not enabled")
        identity = oidc.finish_login(code, state)
        with SessionLocal() as db:
            token, ttl = _provision_and_token(db, identity)
    except oidc.OIDCError as exc:
        return _sso_redirect(str(exc))
    base = (settings.oidc_post_login_redirect or settings.app_base_url).rstrip("/")
    frag = urlencode({"access_token": token, "expires_in": ttl})
    return RedirectResponse(f"{base}/auth/callback#{frag}", status_code=302)


@app.get("/api/auth/me")
def me(principal: Principal = Depends(current_principal)):
    with SessionLocal() as db:
        user = db.get(User, principal.sub)
        if not user:
            # CPS embedded mode: a principal the gateway authenticated from
            # X-Actor has no local account, and is described from its token.
            if embedded.enabled() and embedded.is_cps_principal(principal):
                return embedded.profile(principal)
            raise ApiError.not_found("user")
        return user.to_dict()


@app.get("/api/auth/users")
def list_users(principal: Principal = Depends(require("users:admin"))):
    with SessionLocal() as db:
        return [u.to_dict() for u in db.scalars(select(User).order_by(User.username)).all()]


@app.get("/api/auth/users/by-username/{username}/contact")
def user_contact(username: str, principal: Principal = Depends(require_service)):
    """Service-to-service contact lookup (e.g. orchestration resolving where to
    email a run's creator). Never exposed to end users."""
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == username))
        if not user:
            raise ApiError.not_found("user")
        return {"username": user.username, "display_name": user.display_name,
                "email": user.email, "active": user.active}


def _check_roles(roles: list[str]) -> None:
    """Refuse a role no person may hold. Creation checked this and the PATCH did
    not, so an it_admin could edit a user into `roles: ["service"]` — the internal
    service identity, which carries `case:read` and `internal:write` and is meant
    to exist only in tokens the services mint for each other."""
    unknown = sorted(set(roles) - rbac.ASSIGNABLE_ROLES)
    if unknown:
        raise ApiError.validation(f"unknown roles: {unknown}")


MIN_PASSWORD_CHARS = 10


def _check_password(password: str) -> None:
    """Refuse a password that cannot be used.

    The floor is deliberately low — this product does not own the bank's
    password policy, and in a real deployment SSO does. What it will not do is
    write a credential the sign-in path then refuses: the published development
    password is rejected at login outside dev mode (see `login`), so accepting
    it here would create an account that cannot sign in and report success.
    """
    value = password or ""
    if len(value) < MIN_PASSWORD_CHARS:
        raise ApiError.validation(
            f"password must be at least {MIN_PASSWORD_CHARS} characters")
    if not settings.dev_mode and value == DEV_PASSWORD:
        raise ApiError.validation(
            "that is the published development password; it is refused at "
            "sign-in outside developer mode, so it cannot be set here")


@app.post("/api/auth/users", status_code=201)
def create_user(body: UserCreate, principal: Principal = Depends(require("users:admin"))):
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.username == body.username)):
            raise ApiError.conflict(f"username '{body.username}' already exists")
        _check_roles(body.roles)
        _check_password(body.password)
        user = User(username=body.username, display_name=body.display_name, email=body.email,
                    roles=body.roles, password_hash=hash_password(body.password))
        db.add(user)
        db.commit()
        audit.emit(settings, action="user.created", entity_type="user", entity_id=user.id,
                   principal=principal, detail={"username": user.username, "roles": body.roles})
        return user.to_dict()


@app.patch("/api/auth/users/{user_id}")
def patch_user(user_id: str, body: UserPatch,
               principal: Principal = Depends(require("users:admin"))):
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if not user:
            raise ApiError.not_found("user")
        before = {"roles": list(user.roles), "active": user.active,
                   "display_name": user.display_name, "email": user.email}
        if body.roles is not None:
            _check_roles(body.roles)
            user.roles = body.roles
        if body.active is not None:
            user.active = body.active
        if body.display_name is not None:
            user.display_name = body.display_name.strip()
        if body.email is not None:
            user.email = body.email.strip()
        reset = bool(body.password)
        if reset:
            _check_password(body.password)
            user.password_hash = hash_password(body.password)
        db.commit()
        after = {"roles": list(user.roles), "active": user.active,
                 "display_name": user.display_name, "email": user.email}
        audit.emit(settings, action="user.updated", entity_type="user", entity_id=user.id,
                   principal=principal, entity_label=user.username,
                   detail={"before": before, "after": after})
        if reset:
            # A separate action, because "somebody's password was changed" is a
            # different security fact from "somebody's roles were changed" and an
            # auditor filters on it. The value is never in the detail.
            audit.emit(settings, action="user.password_reset", entity_type="user",
                       entity_id=user.id, principal=principal, entity_label=user.username,
                       detail={"by_administrator": True})
        return user.to_dict()


@app.post("/api/auth/password")
def change_own_password(body: PasswordChange,
                        principal: Principal = Depends(require("prefs:own"))):
    """Change your own password.

    Every role holds `prefs:own`, including the it_admin — who could not reset
    their own password either, since `UserPatch` carried roles and active only.
    """
    if not settings.auth_password_enabled:
        raise ApiError.forbidden("password login is disabled; sign in with SSO")
    _check_password(body.new_password)
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == principal.username))
        if not user:
            raise ApiError.not_found("user")
        if not verify_password(body.current_password, user.password_hash):
            raise ApiError.unauthorized("current password is incorrect")
        user.password_hash = hash_password(body.new_password)
        db.commit()
        audit.emit(settings, action="user.password_reset", entity_type="user",
                   entity_id=user.id, principal=principal, entity_label=user.username,
                   detail={"by_administrator": False})
    return {"status": "changed"}


@app.post("/api/auth/refresh")
def refresh_token(principal: Principal = Depends(current_principal)):
    """A fresh token for a caller who already holds a valid one.

    The TTL is absolute and there was no way to extend it: `create_user_token`
    was called at exactly two sites, password login and SSO provisioning, so an
    analyst mid-memo hit a hard 60-minute wall. The roles come from the DATABASE,
    not from the presented token, so a withdrawn role cannot be renewed forever.
    """
    if principal.is_service:
        raise ApiError.forbidden("service tokens are minted per call")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == principal.username))
        if not user or not user.active:
            raise ApiError.unauthorized("account is not active")
        token, ttl = create_user_token(settings, sub=user.id, username=user.username,
                                       display_name=user.display_name,
                                       roles=list(user.roles))
        return {"access_token": token, "token_type": "bearer", "expires_in": ttl,
                "user": user.to_dict()}


def _org_default(db) -> PreferenceProfile:
    profile = db.scalar(select(PreferenceProfile).where(PreferenceProfile.user_id.is_(None)))
    if not profile:
        profile = PreferenceProfile(user_id=None, updated_by="system")
        db.add(profile)
        db.commit()
    return profile


@app.get("/api/auth/preferences")
def get_preferences(principal: Principal = Depends(require("prefs:own"))):
    with SessionLocal() as db:
        own = db.scalar(select(PreferenceProfile).where(PreferenceProfile.user_id == principal.sub))
        return (own or _org_default(db)).to_dict()


@app.put("/api/auth/preferences")
def put_preferences(body: PreferenceInput, principal: Principal = Depends(require("prefs:own"))):
    with SessionLocal() as db:
        own = db.scalar(select(PreferenceProfile).where(PreferenceProfile.user_id == principal.sub))
        if not own:
            own = PreferenceProfile(user_id=principal.sub)
            db.add(own)
        own.tonality, own.structure_bias = body.tonality, body.structure_bias
        own.table_usage, own.length = body.table_usage, body.length
        own.updated_by = principal.username
        db.commit()
        audit.emit(settings, action="prefs.updated", entity_type="preference_profile",
                   entity_id=own.id, principal=principal, detail=body.model_dump())
        return own.to_dict()


@app.get("/api/auth/preferences/org-default")
def get_org_default(principal: Principal = Depends(current_principal)):
    with SessionLocal() as db:
        return _org_default(db).to_dict()


@app.put("/api/auth/preferences/org-default")
def put_org_default(body: PreferenceInput,
                    principal: Principal = Depends(require("org_defaults:set"))):
    with SessionLocal() as db:
        profile = _org_default(db)
        profile.tonality, profile.structure_bias = body.tonality, body.structure_bias
        profile.table_usage, profile.length = body.table_usage, body.length
        profile.updated_by = principal.username
        db.commit()
        audit.emit(settings, action="prefs.updated", entity_type="preference_profile",
                   entity_id=profile.id, principal=principal,
                   detail={"scope": "org_default", **body.model_dump()})
        return profile.to_dict()
