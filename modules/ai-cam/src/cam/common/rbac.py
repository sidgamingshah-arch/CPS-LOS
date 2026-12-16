"""Role → capability matrix, transcribed from BRD §4 (see docs/contracts.md).

This is deliberately data, not code: auditors and MRM can review the exact
authorisation model, and services all enforce the same matrix.
"""
from __future__ import annotations

# `analytics:read` is deliberately NARROWER than `case:read`, and it is not a
# no-names capability. The dashboard's aggregates are counts, timings and
# outcome mixes; its FINDINGS name the borrower and the staff member behind each
# one, because a finding whose records cannot be opened is a rumour (ADR-0020).
# What this capability buys is that ONE endpoint, not the nine record-level ones
# `case:read` opens — a document's extracted text, the corpus-wide retrieval the
# assistant uses, every memo's sections. A maker-checker participant in master
# configuration has no need-to-know for a borrower's financials; being told that
# a memo they govern was signed on an incomplete pack, and by whom, is the point
# of the screen. Read scope still narrows per role inside the endpoint: an
# analyst sees their own runs.
#
# Public-document retrieval splits the same way, into four.
#
# `retrieval:run` fetches an entity's published reports into a case, and
# resolves the analyst fallback when a site cannot be fetched automatically.
# Case scoping still applies per lookup: an analyst runs lookups on their own
# cases. A reviewer holds it WITHOUT `docs:manage`, so this is the one way a
# reviewer adds a document to a case — and it is narrower than an upload on
# purpose: what arrives is a public filing the service fetched under a receipt,
# from a source the gate let through, never a file of the reviewer's choosing.
#
# `retrieval:read` opens the link register and the flagged-site review queue.
# Both are RECORD-level. Every row names a company the bank is examining, its
# country and the date someone last looked — a list of who the bank is lending
# to, readable without opening a single case. So it goes to the two roles that
# already read every case (reviewer, auditor), and NOT to business_admin, which
# reads no case identity by design (ADR-0016) — nor to it_admin, which holds no
# read over credit at all.
#
# `retrieval:review` decides a flagged site: allowed, manual or not the entity.
# The verdict persists in the register and every later lookup on that site
# reuses it without asking anyone again (spec §6 layer 2), so a wrong "allowed"
# is a permission decision repeated silently for every entity on that host. The
# reviewer holds it as a DEFAULT: spec §10 says a person names the owner of the
# queue, and this is the grant to move when they do.
#
# `retrieval:countries` records the per-country decisions spec §10 leaves to
# people — clearance after legal sign-off, a group change, a feed confirmed, the
# six classification answers — and reads the per-country counts that make the
# licence case (§6 layer 3). Held by business_admin because these are
# deployment-wide configuration, like `masters:settings`, and the counts are
# aggregates like `analytics:read`: a country and a number, never an entity. It
# does NOT open the register those numbers summarise. The decision itself is
# legal's; the endpoint demands the sign-off reference, so what this capability
# records is that one was given, not a judgement of its own.
#
# The sector knowledge base (ADR-0048) splits in two. `knowledge:read` reads the
# guides, which hold no borrower name (D-13), so every role that reads or
# governs memos may see what its memos are drafted with. `knowledge:manage`
# uploads, accepts, edits and rolls back, and is the business admin's alone:
# there is no maker-checker on the knowledge base (D-12). The service identity
# holds neither; the one route a service calls, the block, is `require_service`.
ROLE_CAPABILITIES: dict[str, set[str]] = {
    "business_admin": {
        "masters:read", "masters:draft", "masters:submit", "masters:approve",
        "masters:settings", "org_defaults:set", "audit:read", "analytics:read",
        "retrieval:countries", "knowledge:read", "knowledge:manage", "prefs:own",
    },
    # `audit:users` reaches the `user.*` events and nothing else. The events
    # recording user administration were readable by no administrator at all —
    # withheld from business_admin because they are it_admin's domain, and
    # unreachable by it_admin for want of any audit capability. The mirror image
    # of the business_admin exclusion, which ADR-0016 argues and does not notice
    # the other half of.
    #
    # NOT `audit:read`: that capability is also one of the three that open every
    # memo-read route in the output service (`VIEW_CAPABILITIES`), so granting
    # it here would hand the platform administrator every borrower's credit
    # memo — the precise thing it holds no capability over.
    "it_admin": {"users:admin", "env:config", "audit:users", "prefs:own"},
    "analyst": {
        "masters:read", "case:create", "case:read", "docs:manage",
        "generate:run", "cam:edit", "cam:converse", "cam:finalise",
        "cam:download", "audit:read", "analytics:read", "retrieval:run",
        "knowledge:read", "prefs:own",
    },
    # `case:hold` places and lifts a legal/litigation hold, which exempts a
    # transaction and its memos from retention. Held by the two roles that
    # already read every case: a reviewer, who knows a file is in dispute, and
    # an auditor, the closest thing this product has to a compliance function.
    # A dedicated records role is the natural next step and needs a case surface
    # of its own; a business admin reads no case identity by design (ADR-0016),
    # so it cannot name the transaction to hold.
    "reviewer": {
        "masters:read", "case:read", "case:hold", "generate:run", "cam:edit",
        "cam:converse", "cam:finalise", "cam:download", "audit:read",
        "analytics:read", "retrieval:run", "retrieval:read", "retrieval:review",
        "knowledge:read", "prefs:own",
    },
    # An auditor reads the register and the queue — how each document reached a
    # file is exactly what they come to check — but decides nothing in them.
    "auditor": {"masters:read", "case:read", "case:hold", "audit:read",
                "audit:export", "analytics:read", "retrieval:read", "knowledge:read",
                "prefs:own"},
    # Internal service-to-service identity (typ=service tokens only).
    "service": {"masters:read", "case:read", "internal:write", "genai:call",
                "audit:read", "analytics:read"},
}

# Roles whose case/audit visibility is restricted to their own records.
OWN_SCOPED_ROLES = {"analyst"}

# Roles a PERSON may hold. `service` is the internal service-to-service identity
# and is never assignable to a user: it is minted by `create_service_token`, so a
# user holding it would carry `internal:write` and `case:read` without ever
# having been granted them. Derived from the matrix above so a new role cannot be
# added to one and forgotten in the other. Both the local user admin and the OIDC
# role mapper validate against this.
ASSIGNABLE_ROLES = frozenset(ROLE_CAPABILITIES) - {"service"}


def capabilities_for(roles: list[str]) -> set[str]:
    caps: set[str] = set()
    for r in roles:
        caps |= ROLE_CAPABILITIES.get(r, set())
    return caps


def has_capability(roles: list[str], capability: str) -> bool:
    return capability in capabilities_for(roles)


def is_own_scoped(roles: list[str]) -> bool:
    """True when the principal only sees records they own (analyst)."""
    return bool(set(roles) & OWN_SCOPED_ROLES) and not (set(roles) - OWN_SCOPED_ROLES)
