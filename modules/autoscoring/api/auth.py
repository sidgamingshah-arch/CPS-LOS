"""Authentication and roles.

Replaces the `X-Actor` header, which was never authentication and was documented
as not being any. The change matters for one specific reason beyond the obvious:
the four-eyes rule on overrides is a comparison between the requester and the
approver, and while the actor was a client-asserted string that rule was
*procedural* -- it stopped an accident, not a person. With the actor derived from
a session the server issued, the same comparison becomes enforced.

DESIGN NOTES, each of which is a decision rather than a default.

Passwords are hashed with scrypt from the standard library, with a per-user salt
and the cost parameters stored alongside the hash, so raising the cost later does
not invalidate existing passwords.

Only the SHA-256 of a session token is stored. A stolen database yields no usable
sessions, and nothing in the system can print a live token back out.

Login is deliberately uninformative: an unknown username and a wrong password
return the same error, and an unknown username still pays for one hash, so
response time does not disclose which accounts exist.

CSRF is a double-submit token, not just SameSite. SameSite=Strict already blocks
the cross-site POST, but it is one browser-side control with a history of edge
cases, and the mutating surface here writes to an append-only audit trail that
cannot be tidied up afterwards.

Cookies are NOT marked Secure, because this app is served over http on
localhost and a Secure cookie would simply never be sent. That is a property of
the deployment, not a judgement that it is safe over the network; behind TLS the
flag has to go on.
"""
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from . import db, repo
from .service import ServiceError, canonical_actor

# ── roles ────────────────────────────────────────────────────────────────────
ANALYST = "analyst"
APPROVER = "approver"
ADMIN = "admin"
ROLES = (ANALYST, APPROVER, ADMIN)

SESSION_COOKIE = "workbench_session"
CSRF_COOKIE = "workbench_csrf"
CSRF_HEADER = "X-CSRF-Token"
SESSION_HOURS = 12

# scrypt parameters. Stored with each hash so these can be raised later.
SCRYPT_N = 1 << 14
SCRYPT_R = 8
SCRYPT_P = 1
DKLEN = 32

# Blunts credential stuffing without a dependency. Per-process, so it is a
# speed bump rather than a control, and is described as one.
MAX_FAILURES = 8
FAILURE_WINDOW_SECONDS = 300
_failures: Dict[str, List[float]] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# ── passwords ────────────────────────────────────────────────────────────────
def hash_password(password: str, salt: Optional[bytes] = None):
    if not isinstance(password, str) or len(password) < 12:
        raise ServiceError(
            400, "weak_password",
            "A password must be at least 12 characters. Length is the only "
            "requirement enforced here; composition rules push people towards "
            "predictable substitutions without adding entropy.")
    if len(password) > 1024:
        raise ServiceError(400, "password_too_long",
                           "Passwords are limited to 1024 characters.")
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N,
                             r=SCRYPT_R, p=SCRYPT_P, dklen=DKLEN,
                             maxmem=64 * 1024 * 1024)
    return derived.hex(), salt.hex(), "scrypt$%d$%d$%d" % (SCRYPT_N, SCRYPT_R,
                                                           SCRYPT_P)


def _verify(password: str, stored_hash: str, salt_hex: str, kdf: str) -> bool:
    try:
        name, n, r, p = kdf.split("$")
        if name != "scrypt":
            return False
        derived = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
            n=int(n), r=int(r), p=int(p), dklen=len(stored_hash) // 2,
            maxmem=64 * 1024 * 1024)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(derived.hex(), stored_hash)


# ── users ────────────────────────────────────────────────────────────────────
def create_user(conn, username: str, password: str, roles: Sequence[str],
                display_name: str = "", created_by: str = "system",
                now: Optional[str] = None) -> dict:
    canonical = canonical_actor(username)
    if not canonical or len(canonical) > 64:
        raise ServiceError(400, "bad_username",
                           "A username must be 1-64 characters.")
    unknown = sorted(set(roles) - set(ROLES))
    if unknown:
        raise ServiceError(400, "unknown_role",
                           "Unknown role(s): %s. Known roles are %s."
                           % (", ".join(unknown), ", ".join(ROLES)))
    if not roles:
        raise ServiceError(400, "no_roles",
                           "A user with no roles could sign in and do nothing. "
                           "Assign at least one.")
    digest, salt, kdf = hash_password(password)
    at = now or _iso(_now())
    try:
        user_id = db.insert(conn, "app_user", {
            "username": canonical, "display_name": display_name or username,
            "password_hash": digest, "password_salt": salt, "kdf": kdf,
            "roles_json": db.as_json(sorted(set(roles))), "active": 1,
            "created_at": at, "created_by": canonical_actor(created_by),
            "password_changed_at": at,
        })
    except Exception:
        raise ServiceError(409, "username_taken",
                           "That username already exists.")
    repo.record_audit(conn, None, created_by, "user.created", "user",
                      str(user_id), after={"username": canonical,
                                           "roles": sorted(set(roles))}, at=at)
    return get_user(conn, user_id)


def get_user(conn, user_id: int) -> Optional[dict]:
    row = db.one(conn, "SELECT * FROM app_user WHERE id = ?", (user_id,))
    return None if row is None else _public(row)


def by_username(conn, username: str) -> Optional[dict]:
    return db.one(conn, "SELECT * FROM app_user WHERE username = ?",
                  (canonical_actor(username),))


def list_users(conn) -> List[dict]:
    return [_public(r) for r in
            db.rows(conn, "SELECT * FROM app_user ORDER BY username")]


def _public(row: dict) -> dict:
    """Never includes the hash or the salt."""
    return {
        "id": row["id"], "username": row["username"],
        "display_name": row["display_name"],
        "roles": json.loads(row["roles_json"]),
        "active": bool(row["active"]), "created_at": row["created_at"],
    }


def set_active(conn, user_id: int, active: bool, actor: str,
               now: Optional[str] = None) -> dict:
    user = get_user(conn, user_id)
    if user is None:
        raise ServiceError(404, "no_user", "No such user.")
    at = now or _iso(_now())
    with db.tx(conn):
        conn.execute("UPDATE app_user SET active = ? WHERE id = ?",
                     (1 if active else 0, user_id))
        # Deactivating without killing live sessions would leave the account
        # working until its token expired.
        if not active:
            conn.execute("""
                UPDATE user_session SET revoked_at = ?
                WHERE user_id = ? AND revoked_at IS NULL
            """, (at, user_id))
        repo.record_audit(conn, None, actor,
                          "user.activated" if active else "user.deactivated",
                          "user", str(user_id), at=at)
    return get_user(conn, user_id)


def set_password(conn, user_id: int, password: str, actor: str,
                 now: Optional[str] = None) -> None:
    user = get_user(conn, user_id)
    if user is None:
        raise ServiceError(404, "no_user", "No such user.")
    digest, salt, kdf = hash_password(password)
    at = now or _iso(_now())
    with db.tx(conn):
        conn.execute("""
            UPDATE app_user SET password_hash = ?, password_salt = ?, kdf = ?,
                                password_changed_at = ? WHERE id = ?
        """, (digest, salt, kdf, at, user_id))
        # Every other session belonged to whoever knew the old password.
        conn.execute("""
            UPDATE user_session SET revoked_at = ?
            WHERE user_id = ? AND revoked_at IS NULL
        """, (at, user_id))
        repo.record_audit(conn, None, actor, "user.password_changed", "user",
                          str(user_id), at=at)


# ── sessions ─────────────────────────────────────────────────────────────────
def _throttled(username: str) -> bool:
    import time
    cutoff = time.time() - FAILURE_WINDOW_SECONDS
    recent = [t for t in _failures.get(username, []) if t > cutoff]
    _failures[username] = recent
    return len(recent) >= MAX_FAILURES


def _record_failure(username: str) -> None:
    import time
    _failures.setdefault(username, []).append(time.time())


def reset_throttle() -> None:
    """For tests. Never called by the server."""
    _failures.clear()


BAD_CREDENTIALS = ("Those credentials are not valid. The same message is "
                   "returned for an unknown username and a wrong password, so "
                   "this response does not disclose which accounts exist.")


def login(conn, username: str, password: str, now: Optional[str] = None) -> dict:
    canonical = canonical_actor(username)
    if _throttled(canonical):
        raise ServiceError(
            429, "too_many_attempts",
            "Too many failed attempts for this username. Wait a few minutes.")

    row = by_username(conn, canonical)
    if row is None:
        # Pay for one hash anyway, so an unknown username is not faster than a
        # wrong password.
        hashlib.scrypt(b"timing", salt=b"0123456789abcdef", n=SCRYPT_N,
                       r=SCRYPT_R, p=SCRYPT_P, dklen=DKLEN,
                       maxmem=64 * 1024 * 1024)
        _record_failure(canonical)
        raise ServiceError(401, "bad_credentials", BAD_CREDENTIALS)

    if not _verify(password, row["password_hash"], row["password_salt"],
                   row["kdf"]):
        _record_failure(canonical)
        raise ServiceError(401, "bad_credentials", BAD_CREDENTIALS)

    if not row["active"]:
        raise ServiceError(403, "account_inactive",
                           "This account has been deactivated.")

    _failures.pop(canonical, None)
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    started = _now()
    at = now or _iso(started)
    with db.tx(conn):
        db.insert(conn, "user_session", {
            "token_hash": _digest(token), "csrf_hash": _digest(csrf),
            "user_id": row["id"], "created_at": at,
            "expires_at": _iso(started + timedelta(hours=SESSION_HOURS)),
        })
        repo.record_audit(conn, None, row["username"], "auth.login", "user",
                          str(row["id"]), at=at)
    return {"token": token, "csrf": csrf, "user": _public(row),
            "expires_in": SESSION_HOURS * 3600}


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def resolve(conn, token: Optional[str]) -> Optional[dict]:
    """The session behind a token, or None. Expiry is evaluated here rather than
    swept, so a lapsed session stops working immediately."""
    if not token:
        return None
    row = db.one(conn, """
        SELECT s.id AS session_id, s.csrf_hash, s.expires_at, u.*
        FROM user_session s JOIN app_user u ON u.id = s.user_id
        WHERE s.token_hash = ? AND s.revoked_at IS NULL
    """, (_digest(token),))
    if row is None or not row["active"]:
        return None
    if row["expires_at"] <= _iso(_now()):
        return None
    return {"session_id": row["session_id"], "csrf_hash": row["csrf_hash"],
            "user": _public(row)}


def logout(conn, token: Optional[str], now: Optional[str] = None) -> dict:
    session = resolve(conn, token)
    if session is None:
        # Idempotent: signing out of a session that is already gone is success.
        return {"signed_out": True}
    at = now or _iso(_now())
    with db.tx(conn):
        conn.execute("UPDATE user_session SET revoked_at = ? WHERE id = ?",
                     (at, session["session_id"]))
        repo.record_audit(conn, None, session["user"]["username"],
                          "auth.logout", "user",
                          str(session["user"]["id"]), at=at)
    return {"signed_out": True}


def revoke_all(conn, user_id: int, now: Optional[str] = None) -> int:
    at = now or _iso(_now())
    cur = conn.execute("""
        UPDATE user_session SET revoked_at = ?
        WHERE user_id = ? AND revoked_at IS NULL
    """, (at, user_id))
    return cur.rowcount


# ── authorisation ────────────────────────────────────────────────────────────
def require_roles(user: Optional[dict], roles: Sequence[str]) -> None:
    """A role check, applied in the router so a route cannot forget it."""
    if user is None:
        raise ServiceError(401, "not_authenticated",
                           "Sign in to perform this action.")
    if not roles:
        return
    held = set(user["roles"])
    if ADMIN in held or held & set(roles):
        return
    raise ServiceError(
        403, "forbidden",
        "This action requires the %s role. You hold %s."
        % (" or ".join(roles), ", ".join(sorted(held)) or "no roles"))
