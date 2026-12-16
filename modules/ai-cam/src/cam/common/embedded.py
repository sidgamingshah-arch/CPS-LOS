"""CPS embedded mode: AI CAM running as a built-in module of the CPS (Helix) platform.

Switched on ONLY by ``CPS_EMBEDDED=1`` (``modules/ai-cam/cps-run.sh`` sets it).
With it unset, nothing in this module is consulted and no behaviour changes:
the gateway demands a bearer token exactly as before.

Why it exists. CPS's services take the acting human from the ``X-Actor`` header
(CPS security mode ``none``), and CPS's own Spring Cloud Gateway routes
``/aicam/**`` to this platform's gateway. A CPS screen calling AI CAM has an
actor, not an AI CAM token, and there is no AI CAM password for that actor to
sign in with. So, in embedded mode, AI CAM's gateway authenticates a request
carrying ``X-Actor`` as that principal:

* the actor is canonicalised by the rule CPS applies at its own ingress
  (helix-common ``ActorIdentity``), so the name AI CAM's audit trail records is
  the name CPS's trail records for the same person;
* the roles come from the optional ``X-CPS-Roles`` header — CPS role names
  (``CREDIT_OFFICER``) or AI CAM role names (``reviewer``) — mapped through one
  fixed table, extendable by ``CAM_CPS_ROLE_MAP``; with no header the principal
  gets ``CAM_CPS_DEFAULT_ROLES`` (``analyst``). A header naming only roles that
  map to nothing is REFUSED rather than defaulted: a CPS role this table does
  not know is not evidence that its holder is an analyst;
* the gateway mints the same internal HS256 user token a password login mints,
  so every service downstream is unchanged and sees an ordinary user principal
  — the capability checks, own-record scoping and the audit actor all work from
  it as they do for a signed-in user;
* ``X-Actor`` is honoured only from a trusted client address
  (``CAM_CPS_TRUSTED_CLIENTS``, default loopback: CPS's gateway on the same
  host). From anywhere else it is refused, so binding the gateway to a wider
  interface by mistake does not turn the header into a skeleton key.

What it never does: admit a service identity (``service`` is not assignable and
a ``svc:`` actor is refused, so a header cannot forge an internal caller or the
model plane), or accept a signing secret that is published or short.
"""
from __future__ import annotations

import ipaddress
import json
import os
import unicodedata
from dataclasses import dataclass

from .config import DEV_JWT_SECRET
from .errors import ApiError
from .rbac import ASSIGNABLE_ROLES, capabilities_for
from .security import Principal

ENABLE_ENV = "CPS_EMBEDDED"
ACTOR_HEADER = "X-Actor"
ROLES_HEADER = "X-CPS-Roles"
# The token subject of a CPS principal. A namespace of its own, so a CPS actor
# can never collide with a local account's id (a generated identifier).
SUBJECT_PREFIX = "cps:"
# auth.users.username and audit_events.actor are both String(64).
MAX_ACTOR_CHARS = 64
# Every service token's username starts with this; an actor that did would read,
# in the audit trail, as one of the platform's own services.
_SERVICE_PREFIX = "svc:"

_TRUTHY = {"1", "true", "yes", "on"}

# A signing secret shorter than this is refused in embedded mode. cps-run.sh
# generates 64 URL-safe characters.
MIN_SECRET_CHARS = 32
# Values that are published somewhere — in this source tree, in .env.example, in
# the test configuration — and so sign nothing safely.
_PUBLISHED_SECRETS = {DEV_JWT_SECRET, "change-me", "changeme", "test-secret", "secret"}

# CPS role -> AI CAM roles. CPS's vocabulary is helix-common ProtectedAction plus
# its query-scope roles; AI CAM's is common/rbac.ROLE_CAPABILITIES. Grouped by
# what the person does with a credit memo:
_CPS_ROLE_MAP: dict[str, tuple[str, ...]] = {
    # first line: prepares the credit file and drafts the memo
    "ANALYST": ("analyst",), "CREDIT_ANALYST": ("analyst",),
    "RM": ("analyst",), "RM_HEAD": ("analyst",),
    "CREDIT_OPS": ("analyst",), "CAD_OPS": ("analyst",),
    # decides on it: reads every case, reviews and finalises memos
    "REVIEWER": ("reviewer",), "CREDIT_OFFICER": ("reviewer",),
    "CREDIT_HEAD": ("reviewer",), "CREDIT_COMMITTEE": ("reviewer",),
    "BOARD_COMMITTEE": ("reviewer",), "CRO": ("reviewer",),
    "RISK_OFFICER": ("reviewer",),
    # second and third line: read-only, the audit trail included
    "AUDITOR": ("auditor",), "INTERNAL_AUDIT": ("auditor",),
    "COMPLIANCE": ("auditor",),
    # configures the platform: masters under maker-checker
    "BUSINESS_ADMIN": ("business_admin",), "MASTER_MAKER": ("business_admin",),
    "MASTER_CHECKER": ("business_admin",),
    # administers AI CAM's own accounts and environment. Only by this exact
    # name: CPS's broad ADMIN is deliberately NOT mapped here.
    "IT_ADMIN": ("it_admin",),
}


class EmbeddedConfigError(RuntimeError):
    """Refusal to start on an embedded-mode configuration that cannot be applied."""


def enabled(environ=None) -> bool:
    env = os.environ if environ is None else environ
    return (env.get(ENABLE_ENV) or "").strip().lower() in _TRUTHY


def secret_problem(secret: str) -> str | None:
    """Why `secret` cannot sign tokens in embedded mode, or None when it can.

    Stricter than the guard every service applies (which refuses only the
    built-in key, and only outside dev mode): in embedded mode a header names the
    principal and the gateway mints its token, so the secret is the one thing
    between a forged token and every role. It is refused even in dev mode."""
    value = secret or ""
    if value in _PUBLISHED_SECRETS:
        return ("CAM_JWT_SECRET is a published value (the built-in key, the "
                ".env.example placeholder or the test secret)")
    if len(value) < MIN_SECRET_CHARS:
        return (f"CAM_JWT_SECRET is {len(value)} characters; embedded mode needs at "
                f"least {MIN_SECRET_CHARS}")
    return None


def _role_key(token: str) -> str:
    """One spelling per role: case, a Spring `ROLE_` prefix and `-` are not
    distinctions anyone means."""
    key = token.strip().upper().replace("-", "_")
    return key[5:] if key.startswith("ROLE_") else key


def _cam_roles(value, where: str) -> tuple[str, ...]:
    roles = [value] if isinstance(value, str) else value
    if not isinstance(roles, list) or not roles or not all(isinstance(r, str) for r in roles):
        raise EmbeddedConfigError(f"{where}: expected an AI CAM role or a list of them")
    out = tuple(r.strip().lower() for r in roles)
    unknown = sorted(set(out) - ASSIGNABLE_ROLES)
    if unknown:
        raise EmbeddedConfigError(
            f"{where}: {unknown} is not an assignable AI CAM role "
            f"(one of {sorted(ASSIGNABLE_ROLES)})")
    return out


@dataclass(frozen=True)
class EmbeddedConfig:
    role_map: dict[str, tuple[str, ...]]
    default_roles: tuple[str, ...]
    trusted_clients: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]


def load_config(environ=None) -> EmbeddedConfig:
    """The embedded-mode settings, checked once at gateway startup so a bad value
    stops the gateway with its name rather than failing a request later."""
    env = os.environ if environ is None else environ

    role_map = {r.upper(): (r,) for r in ASSIGNABLE_ROLES}
    role_map.update(_CPS_ROLE_MAP)
    raw_map = (env.get("CAM_CPS_ROLE_MAP") or "").strip()
    if raw_map:
        try:
            extra = json.loads(raw_map)
        except ValueError as exc:
            raise EmbeddedConfigError(f"CAM_CPS_ROLE_MAP is not JSON: {exc}") from None
        if not isinstance(extra, dict):
            raise EmbeddedConfigError('CAM_CPS_ROLE_MAP must be a JSON object, '
                                      'e.g. {"LEGAL": "auditor"}')
        for cps_role, cam in extra.items():
            role_map[_role_key(str(cps_role))] = _cam_roles(cam, f"CAM_CPS_ROLE_MAP[{cps_role}]")

    raw_default = env.get("CAM_CPS_DEFAULT_ROLES")
    default = [r for r in (raw_default if raw_default is not None else "analyst")
               .replace(";", ",").split(",") if r.strip()]
    if not default:
        raise EmbeddedConfigError("CAM_CPS_DEFAULT_ROLES is empty")
    default_roles = _cam_roles(default, "CAM_CPS_DEFAULT_ROLES")

    trusted = []
    for item in (env.get("CAM_CPS_TRUSTED_CLIENTS") or "127.0.0.1/32,::1/128").split(","):
        if not item.strip():
            continue
        try:
            trusted.append(ipaddress.ip_network(item.strip(), strict=False))
        except ValueError:
            raise EmbeddedConfigError(
                f"CAM_CPS_TRUSTED_CLIENTS: {item.strip()!r} is not an IP address "
                "or network") from None
    if not trusted:
        raise EmbeddedConfigError("CAM_CPS_TRUSTED_CLIENTS is empty")
    return EmbeddedConfig(role_map=role_map, default_roles=default_roles,
                          trusted_clients=tuple(trusted))


def canonical_actor(raw: str) -> str:
    """The CPS canonical form of an actor name (helix-common ActorIdentity).

    1. drop invisible characters (format, control, surrogate, private-use,
       unassigned) and every space other than U+0020, BEFORE normalising, so an
       interior no-break space cannot become a real word break;
    2. NFKC, folding full-width and other compatibility letterforms;
    3. strip, and collapse runs of spaces to one.
    Case is kept, as CPS keeps it. An all-invisible name canonicalises to "".
    """
    kept = []
    for ch in raw:
        cat = unicodedata.category(ch)
        if cat in ("Cf", "Cc", "Cs", "Co", "Cn"):
            continue
        if ch != " " and cat in ("Zs", "Zl", "Zp"):
            continue
        kept.append(ch)
    folded = unicodedata.normalize("NFKC", "".join(kept)).strip()
    while "  " in folded:
        folded = folded.replace("  ", " ")
    return folded


def map_roles(header: str | None, config: EmbeddedConfig) -> list[str]:
    """AI CAM roles for an X-CPS-Roles value: the default when it is absent or
    blank; otherwise every role it names that maps, in a stable order. Refused
    (403) when it names roles and none of them maps."""
    tokens = [t for t in (header or "").replace(";", ",").split(",") if t.strip()]
    if not tokens:
        return list(config.default_roles)
    mapped: set[str] = set()
    for token in tokens:
        mapped.update(config.role_map.get(_role_key(token), ()))
    if not mapped:
        raise ApiError.forbidden(
            f"none of the CPS roles {sorted(_role_key(t) for t in tokens)} maps to an "
            "AI CAM role")
    return sorted(mapped)


def client_trusted(host: str | None, config: EmbeddedConfig) -> bool:
    try:
        addr = ipaddress.ip_address((host or "").split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr in net for net in config.trusted_clients if addr.version == net.version)


def principal_for(actor_header: str | None, roles_header: str | None,
                  client_host: str | None, config: EmbeddedConfig) -> Principal | None:
    """The principal an X-Actor request is authenticated as, or None when the
    request names nobody (no header, or one that canonicalises to nothing) and
    normal authentication applies. Raises 403 for a request that names an actor
    it may not."""
    if actor_header is None:
        return None
    actor = canonical_actor(actor_header)
    if not actor:
        return None
    if not client_trusted(client_host, config):
        raise ApiError.forbidden(
            f"{ACTOR_HEADER} is accepted only from the CPS gateway "
            "(CAM_CPS_TRUSTED_CLIENTS)")
    if len(actor) > MAX_ACTOR_CHARS:
        raise ApiError.forbidden(
            f"{ACTOR_HEADER} is longer than {MAX_ACTOR_CHARS} characters")
    if actor.lower().startswith(_SERVICE_PREFIX):
        raise ApiError.forbidden(
            f"{ACTOR_HEADER} may not name a service identity")
    roles = map_roles(roles_header, config)
    return Principal(sub=f"{SUBJECT_PREFIX}{actor}", username=actor,
                     display_name=actor, roles=roles, typ="user")


def is_cps_principal(principal: Principal) -> bool:
    return not principal.is_service and principal.sub.startswith(SUBJECT_PREFIX)


def profile(principal: Principal) -> dict:
    """`/api/auth/me` for a CPS principal, which has no local account: the same
    shape a local user's record serves, from the token."""
    return {"id": principal.sub, "username": principal.username,
            "display_name": principal.display_name or principal.username,
            "email": "", "roles": list(principal.roles), "active": True,
            "capabilities": sorted(capabilities_for(principal.roles)),
            "source": "cps"}
