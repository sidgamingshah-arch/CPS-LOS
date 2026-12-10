"""audit service — immutable, hash-chained audit trail + lineage composition
(FR-F01..F05, AC-4).

Ingest is service-mediated AND service-gated: the common audit client is the only
legitimate caller and `require_service` is what enforces it. Reads are RBAC-scoped
— an analyst sees their own actions and cases, a reviewer every case-scoped event,
a business admin everything bar the `user.*` domain, an auditor and a service
everything. Export is a capability of its own (`audit:export`), held only by the
auditor.
"""
from __future__ import annotations

import csv
import io
import json
import random
import threading

from fastapi import Depends, Response
from pydantic import BaseModel
from datetime import datetime, time, timedelta

from sqlalchemy import String, false, func, or_, select
from typing import Any

from cam.common.app_factory import create_app
from cam.common.config import get_settings
from cam.common.correlation import get_correlation_id
from cam.common.db import (ensure_columns, iso, make_engine,
                           make_session_factory, new_id, utcnow, widen_columns)
from cam.common import audit as audit_client
from cam.common.errors import ApiError
from cam.common.rbac import is_own_scoped
from cam.common.security import Principal, make_auth_dependencies

from .models import AuditEvent, Base

settings = get_settings("audit")
engine = make_engine(settings.resolved_db_url())
SessionLocal = make_session_factory(engine)
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

app = create_app(settings, "CAM audit service")
_write_lock = threading.Lock()  # single-writer chain integrity within a process


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(engine)
    # The searchable label index on an existing trail (ADR-0029). Rows written
    # before it exists get an empty one and stay findable by every other means —
    # nothing is rewritten, because this table has no UPDATE path anywhere in the
    # platform and adding one to backfill a search index would be the first.
    ensure_columns(engine, "audit_events", {"entity_label": "VARCHAR(200)"})
    # A trail created when `entity_id` held 64 characters refuses every longer
    # one (ADR-0045). Raised, not logged: a service that started on the narrow
    # column would go on losing those events in silence.
    widen_columns(engine, "audit_events",
                  {"entity_id": AuditEvent.__table__.c.entity_id.type.length})


class EventIn(BaseModel):
    action: str
    entity_type: str
    entity_id: str
    case_id: str | None = None
    run_id: str | None = None
    cam_id: str | None = None
    detail: dict[str, Any] = {}
    # Trusted only from service tokens (services emit on behalf of the acting user)
    actor: str | None = None
    actor_roles: list[str] | None = None
    correlation_id: str | None = None


# The hash scheme lives in the common audit module, so a reader that re-hashes
# an event it was served uses the one definition ingest uses. Kept under this
# name for the code and tests that import it from here.
_canonical = audit_client.canonical


@app.post("/api/audit/events", status_code=201)
def ingest(body: EventIn, principal: Principal = Depends(require_service)):
    """Append one event. SERVICE TOKENS ONLY (NFR-10).

    The trail is the platform's account of itself: hash-chained, append-only, and
    the evidence an auditor and MRM read. Every legitimate write comes from
    `cam.common.audit.emit`, which always presents a service token.

    This used to accept any authenticated principal, with a branch that stopped a
    user spoofing another ACTOR — which was the wrong thing to defend. An end user
    could not forge someone else's name, but could append events attributed to
    themselves with any action, entity, case, run, cam and detail they liked:
    fabricate a `cam.finalised` against another case, or bury a real event under
    noise. Every one of those rows then hashes into the chain and verifies as
    intact, because the chain proves nothing was altered AFTER the fact, not that
    what went in was true.

    An actor is still never inferred from the token alone — a service emits on a
    user's behalf and says whose behalf in the body — but only a service may say
    it.
    """
    actor = body.actor or principal.username
    roles = body.actor_roles if body.actor_roles is not None else ["service"]
    with _write_lock, SessionLocal() as db:
        prev = db.scalar(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1))
        event = AuditEvent(
            # id/ts set eagerly: the hash below covers them, so they must exist
            # before flush (column defaults only apply at INSERT time)
            id=new_id(), ts=utcnow(),
            actor=actor, actor_roles=roles, action=body.action,
            entity_type=body.entity_type, entity_id=body.entity_id,
            case_id=body.case_id, run_id=body.run_id, cam_id=body.cam_id,
            correlation_id=body.correlation_id or get_correlation_id(),
            detail=body.detail, prev_hash=prev.hash if prev else "",
            # Mirrored from the hash-protected copy, never taken from a separate
            # field on the request: an index that can be set independently of the
            # record it indexes is a second, unprotected record (ADR-0029).
            entity_label=str((body.detail or {}).get(
                audit_client.ENTITY_LABEL_KEY, ""))[:audit_client.MAX_LABEL],
        )
        event.hash = audit_client.event_hash(event.prev_hash, event.core_fields())
        db.add(event)
        db.commit()
        return {"id": event.id, "seq": event.seq}


# Audit-read scoping mirrors the roles matrix (contracts.md): analyst = own
# cases, reviewer = case-level, business_admin = everything except the user
# domain, auditor/service = all. "own cases" is derived from the audit stream
# itself — the case.created events the analyst emitted — so the audit service
# needs no cross-service call.
#
# A business admin used to see the masters domain only, which meant the run they
# had just watched was absent from the trail. They now see the whole trail bar
# one prefix: `user.*`. That exclusion is not tidiness. A business admin is a
# maker-checker participant — masters:submit AND masters:approve, with the
# checker required to differ from the maker — and `user.updated` carries the
# before/after role sets while `user.login` carries sign-in times. Letting a
# maker read who holds approver rights and when they are at their desk is
# precisely what that control exists to prevent, and user administration is
# it_admin's domain, which a business admin holds no capability for.
_WITHHELD_FROM_BUSINESS_ADMIN = "user.%"
# The mirror image, and the reason the exclusion above was not the whole story:
# the events it withholds were readable by NOBODY who administers users, because
# `it_admin` held no `audit:read` at all. So "user administration is it_admin's
# domain" pointed at a reader who could not read. An it_admin now sees exactly
# that domain and nothing else — no case, no memo, no master.
_VISIBLE_TO_AUDIT_USERS = "user.%"

# "May read the trail" is a disjunction: the whole trail (`audit:read`), or the
# user-administration domain alone (`audit:users`, held by it_admin).
READ_CAPABILITIES = ("audit:read", "audit:users")


def _owned_case_ids(db, username: str) -> set[str]:
    rows = db.scalars(
        select(AuditEvent.case_id).where(
            AuditEvent.action == "case.created",
            AuditEvent.actor == username,
            AuditEvent.case_id.is_not(None),
        ).distinct()
    ).all()
    return {r for r in rows if r}


def _visible(db, principal: Principal):
    """Base query returning only the events this principal may read, per matrix.
    Multi-role principals get the union (most permissive) of their roles' scopes."""
    q = select(AuditEvent)
    roles = set(principal.roles)
    if principal.is_service or "auditor" in roles:
        return q  # full visibility
    if "business_admin" in roles:
        # the whole trail except user administration — see the note above
        return q.where(~AuditEvent.action.like(_WITHHELD_FROM_BUSINESS_ADMIN))
    clauses = []
    if principal.can("audit:users"):  # that domain, and only it
        clauses.append(AuditEvent.action.like(_VISIBLE_TO_AUDIT_USERS))
    if is_own_scoped(principal.roles):  # analyst -> own cases + own actions
        owned = _owned_case_ids(db, principal.username)
        own = AuditEvent.actor == principal.username
        clauses.append(own | AuditEvent.case_id.in_(owned) if owned else own)
    if "reviewer" in roles:  # case-level: any case-scoped event
        clauses.append(AuditEvent.case_id.is_not(None))
    if not clauses:  # audit:read holder with no recognised scope -> deny by default
        return q.where(false())
    return q.where(or_(*clauses))


def _authorize_case_view(db, principal: Principal, case_ids: set[str]) -> None:
    """Case-level authorization for the lineage view (which needs the full
    cross-actor timeline, so it is gated per case rather than per event)."""
    roles = set(principal.roles)
    if principal.is_service or "auditor" in roles or "reviewer" in roles:
        return
    # A business admin reads the whole event stream, so withholding the lineage
    # view would leave the trail's own CAM links 403ing on a page that renders
    # them unconditionally — a full trail with a broken pane in it.
    if "business_admin" in roles:
        return
    # An `audit:users` holder reads `user.*` and nothing case-scoped, so a
    # memo's lineage is outside its domain by construction.
    if principal.can("audit:users") and not principal.can("audit:read"):
        raise ApiError.forbidden("user administration has no memo lineage")
    if is_own_scoped(principal.roles):  # analyst: only their own cases
        owned = _owned_case_ids(db, principal.username)
        if case_ids and case_ids <= owned:
            return
        raise ApiError.forbidden("this CAM's lineage is outside your own cases")
    raise ApiError.forbidden("audit lineage is outside your audit scope")


# WHAT THE TRAIL IS ABOUT, in two families, held here and nowhere else.
#
# The trail was one undifferentiated stream, and that is why nobody could use it.
# Reviewing what a maker-checker participant changed in the bank's configuration
# and reconstructing what happened on one transaction are different jobs, done by
# different people, at different times — and interleaved, a hundred generation and
# tagging events bury the one prompt approval a reviewer came to check.
#
# `configuration` is what the BANK changed about how memos are written: masters
# under maker-checker, and the global settings. `case` is what happened on a
# TRANSACTION. Every action belongs to exactly one, except `user.*` and `prefs.*`,
# which are neither and appear only in the unscoped view.
CONFIGURATION_PREFIXES = ("master.", "settings.", "template.")
# `retention.` is case-family: a purge destroys a TRANSACTION's data and now
# carries that transaction's case_id and the borrower's name, so it belongs
# where a person looks for what happened to a file. It matched neither family,
# which under ADR-0021's own rule ("an action in neither is an event no screen
# shows") meant a borrower-name search, a case_id filter and `scope=case` all
# returned nothing for the most consequential event the platform emits.
#
# `retrieval.` is case-family for the same reason: a lookup, a filing, a
# fallback and a site review each arise from one case's lookup and carry that
# case_id. In neither family, the record of how a public filing reached a credit
# file — the question spec §8 says a borrower or regulator will ask — would be
# missing from the one screen a person opens to answer it. A COUNTRY decision is
# not about any transaction; it is emitted as `settings.retrieval_country_updated`
# and lands in `configuration` through `settings.`, beside every other change to
# how the platform behaves.
CASE_PREFIXES = ("case.", "document.", "tag.", "run.", "cam.", "retention.",
                 "retrieval.")
# Replacing, retiring or re-mapping the bank's CAM template is a change to how
# every memo after it is presented — `configuration` by any reading of the split
# above. They were emitted as `cam.house_template_*`, so the prefix filed them
# under `case`, where they carry no case_id and could never match the case
# screen's query: the highest-impact presentation change the platform allows was
# invisible on the one governance surface a business admin owns. Renamed to
# `template.*`; these are the names already written to the trail, kept readable
# in the family they belong to.
LEGACY_CONFIGURATION_ACTIONS = ("cam.house_template_uploaded",
                                "cam.house_template_retired",
                                "cam.house_template_mapping_updated")
# A third family, added when it_admin was given a way to review its own domain.
# `prefs.` is still in neither: a person's own output preferences are not an
# administration record, and they appear only in the unscoped view.
USER_PREFIXES = ("user.",)
AUDIT_SCOPES = ("all", "configuration", "case", "users")


def _scoped(q, scope: str | None):
    """Narrow to one family of actions. Unknown or absent scope narrows nothing,
    so a caller that predates this parameter keeps reading the whole trail."""
    if scope == "configuration":
        return q.where(or_(*[AuditEvent.action.like(f"{p}%")
                             for p in CONFIGURATION_PREFIXES],
                           AuditEvent.action.in_(LEGACY_CONFIGURATION_ACTIONS)))
    if scope == "case":
        return q.where(or_(*[AuditEvent.action.like(f"{p}%") for p in CASE_PREFIXES]),
                       AuditEvent.action.not_in(LEGACY_CONFIGURATION_ACTIONS))
    if scope == "users":
        return q.where(or_(*[AuditEvent.action.like(f"{p}%") for p in USER_PREFIXES]))
    return q


def _parse_ts(value: str | None, field: str) -> datetime | None:
    """A date or a datetime, or a 400 naming the field.

    Accepts a bare date because an auditor works in days: `2026-01-14` means the
    whole of that day at the `from` end. The `to` end widens to the day's last
    moment in `_apply_filters` — a range typed as one day that returned only
    events at midnight would look like an empty day.
    """
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ApiError.validation(
            f"{field} must be an ISO date or datetime (e.g. 2026-01-14 "
            f"or 2026-01-14T09:00:00)")


def _searchable(term: str):
    """Where a typed term is looked for.

    The NAME first, because that is what a person has. Then every identifier —
    including the case, run and CAM a row REFERENCES rather than is about, so a
    run id pasted from a log finds that run's own sections and not just the one
    row whose subject it happens to be. Then the detail text, which is how a
    document hash or a rejected revision's reason is found: a LIKE over
    serialised JSON, slower, and the only way to reach a value nobody indexed.

    `entity_label` is a PERFORMANCE index here, not the only route to the name:
    the authoritative copy lives in `detail`, which the last clause also
    searches, so a name is findable either way — one is a column lookup and the
    other a table scan.

    Both sides are lowered. SQLite's LIKE is already case-insensitive for ASCII,
    so the dev suite cannot tell the difference; PostgreSQL's is not, and a
    deployment there would be case-SENSITIVE without this. Kept for the database
    the bank actually runs, not the one the tests do.
    """
    like = f"%{term.lower()}%"
    return or_(
        func.lower(AuditEvent.entity_label).like(like),
        func.lower(AuditEvent.entity_id).like(like),
        func.lower(AuditEvent.actor).like(like),
        func.lower(AuditEvent.action).like(like),
        func.lower(AuditEvent.correlation_id).like(like),
        func.lower(func.coalesce(AuditEvent.case_id, "")).like(like),
        func.lower(func.coalesce(AuditEvent.run_id, "")).like(like),
        func.lower(func.coalesce(AuditEvent.cam_id, "")).like(like),
        func.lower(func.cast(AuditEvent.detail, String)).like(like),
    )


def _apply_filters(q, entity_type=None, entity_id=None, case_id=None, run_id=None,
                   cam_id=None, action=None, actor=None, scope=None,
                   search=None, from_ts=None, to_ts=None):
    if search and search.strip():
        q = q.where(_searchable(search.strip()))
    if from_ts:
        q = q.where(AuditEvent.ts >= from_ts)
    if to_ts:
        # A `to` given as a bare date means the END of that day. Read literally it
        # is that day's midnight, so a one-day range would return nothing but the
        # first instant of it and read as an empty day.
        end = to_ts if to_ts.time() != time(0, 0) else to_ts + timedelta(days=1)
        q = q.where(AuditEvent.ts < end)
    if entity_type:
        q = q.where(AuditEvent.entity_type == entity_type)
    if entity_id:
        q = q.where(AuditEvent.entity_id == entity_id)
    if case_id:
        q = q.where(AuditEvent.case_id == case_id)
    if run_id:
        q = q.where(AuditEvent.run_id == run_id)
    if cam_id:
        q = q.where(AuditEvent.cam_id == cam_id)
    if action:
        q = q.where(AuditEvent.action == action)
    if actor:
        q = q.where(AuditEvent.actor == actor)
    return _scoped(q, scope)


@app.get("/api/audit/events")
def list_events(entity_type: str | None = None, entity_id: str | None = None,
                case_id: str | None = None, run_id: str | None = None,
                cam_id: str | None = None, action: str | None = None,
                actor: str | None = None, scope: str | None = None,
                search: str | None = None,
                from_ts: str | None = None, to_ts: str | None = None,
                limit: int = 50, offset: int = 0,
                principal: Principal = Depends(require_any(*READ_CAPABILITIES))):
    """The trail, newest first, scoped to what this principal may read.

    `scope` narrows to one family of actions — `configuration` (the masters and
    the settings) or `case` (a transaction's own history). Absent, the whole trail
    is returned, because a caller written before the split asked for everything
    and should still get it.

    `search` is the one filter a person can use without knowing the platform's
    vocabulary: it matches the subject's NAME, any identifier, the actor, the
    action and the detail text. `from_ts`/`to_ts` take a date or a datetime,
    because an auditor works in periods (ADR-0029).
    """
    if scope is not None and scope not in AUDIT_SCOPES:
        raise ApiError.validation(f"scope must be one of {', '.join(AUDIT_SCOPES)}")
    limit = max(1, min(limit, 500))
    since, until = _parse_ts(from_ts, "from_ts"), _parse_ts(to_ts, "to_ts")
    with SessionLocal() as db:
        q = _apply_filters(_visible(db, principal), entity_type, entity_id, case_id,
                           run_id, cam_id, action, actor, scope,
                           search=search, from_ts=since, to_ts=until)
        total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = db.scalars(q.order_by(AuditEvent.seq.desc()).limit(limit).offset(offset)).all()
        return {"events": [e.to_dict() for e in rows], "total": total}


# How many distinct entities one search resolves to. A term like "acme" across a
# bank's whole trail can match hundreds; the list exists to be CHOSEN FROM, and a
# list nobody can read is a list nobody picks from. The total is reported so the
# reader knows to narrow rather than assuming they have seen everything.
MAX_ENTITIES = 40


@app.get("/api/audit/entities")
def find_entities(q: str | None = None, entity_type: str | None = None,
                  scope: str | None = None, limit: int = MAX_ENTITIES,
                  principal: Principal = Depends(require_any(*READ_CAPABILITIES))):
    """The SUBJECTS a search term matches, not the events.

    This is what makes the trail searchable by a person. Every filter the trail
    had took an exact value out of the platform's own vocabulary — an
    `entity_type`, an `action`, or a UUID — and nobody knows a UUID. Typing what
    you call the thing ("Acme Steel", a document's filename, a master's key) and
    getting back the case, the run, the memo and the documents it matched, each
    with how many events it has and when it was last touched, is the step that
    was missing.

    Built from the trail itself, over the SCOPED query, so an analyst resolving a
    name sees only their own cases and cannot use the resolver to enumerate
    entities they may not read — the same rule the event list follows, applied at
    the same place, because a read filter enforced in one query is not enforced.
    """
    term = (q or "").strip()
    limit = max(1, min(limit, MAX_ENTITIES))
    if scope is not None and scope not in AUDIT_SCOPES:
        raise ApiError.validation(f"scope must be one of {', '.join(AUDIT_SCOPES)}")

    with SessionLocal() as db:
        base = _scoped(_visible(db, principal), scope)
        if term:
            base = base.where(_searchable(term))
        if entity_type:
            base = base.where(AuditEvent.entity_type == entity_type)
        inner = base.subquery()
        rows = db.execute(
            select(
                inner.c.entity_type, inner.c.entity_id,
                # The most recent non-empty label wins. A subject can be recorded
                # under more than one name — a case renamed, a document
                # reattributed — and the LATEST is the one a person searching now
                # will type. Every event still carries its own label, so the
                # earlier name is not lost, only not the heading.
                func.max(inner.c.entity_label).label("label"),
                func.count().label("events"),
                func.min(inner.c.ts).label("first_seen"),
                func.max(inner.c.ts).label("last_seen"),
                func.max(inner.c.case_id).label("case_id"),
            )
            # BOTH, not the id alone: ids are not unique across types. Two master
            # types can share a key — a `prompts` master and a `templates` master
            # both called `exec_summary` — and grouping by id would merge them
            # into one subject wearing whichever type sorted last.
            .group_by(inner.c.entity_type, inner.c.entity_id)
            .order_by(func.max(inner.c.ts).desc())
        ).all()

    return {
        "entities": [
            {"entity_type": r.entity_type, "entity_id": r.entity_id,
             # Empty where nothing recorded a name — the reader falls back to the
             # id rather than being shown a blank heading. Not invented here: a
             # label this service made up is not a label the trail recorded.
             "label": r.label or "",
             "events": r.events, "case_id": r.case_id,
             "first_seen": iso(r.first_seen), "last_seen": iso(r.last_seen)}
            for r in rows[:limit]
        ],
        "total": len(rows),
        # so the reader is told to narrow rather than believing the list is whole
        "truncated": len(rows) > limit,
    }


@app.get("/api/audit/lineage/cam/{cam_id}")
def lineage(cam_id: str, principal: Principal = Depends(require_any(*READ_CAPABILITIES))):
    """AC-4: reconstruct a CAM's full lineage from the event stream alone."""
    with SessionLocal() as db:
        cam_events = db.scalars(
            select(AuditEvent).where(AuditEvent.cam_id == cam_id).order_by(AuditEvent.seq)
        ).all()
        if not cam_events:
            raise ApiError.not_found("cam lineage")
        run_ids = {e.run_id for e in cam_events if e.run_id}
        case_ids = {e.case_id for e in cam_events if e.case_id}
        # own-scoping: an analyst may only reconstruct lineage for their own cases
        # (reviewers/auditors are case-level/all; a business admin reads the stream
        # bar `user.*`).
        _authorize_case_view(db, principal, case_ids)
        rel_conds = []
        if run_ids:
            rel_conds.append(AuditEvent.run_id.in_(run_ids))
        if case_ids:
            rel_conds.append(AuditEvent.case_id.in_(case_ids))
        # Built on `_visible`, not on a bare select. A read filter enforced in one
        # query is not enforced: any event this caller may not read must not reach
        # them through a second door, and the withheld `user.*` domain is only as
        # withheld as its least careful query.
        related = db.scalars(
            _visible(db, principal).where(or_(*rel_conds)).order_by(AuditEvent.seq)
        ).all() if rel_conds else []

        seen: set[int] = set()
        timeline = []
        for e in sorted([*related, *cam_events], key=lambda r: r.seq):
            if e.seq not in seen:
                seen.add(e.seq)
                timeline.append(e.to_dict())

        def first_detail(action: str) -> dict | None:
            return next((e["detail"] for e in timeline if e["action"] == action), None)

        return {
            "cam_id": cam_id,
            "run_record": first_detail("run.completed") or first_detail("run.started"),
            "document_hashes": [e["detail"] for e in timeline
                                if e["action"] in ("document.uploaded", "document.pulled")],
            "edits": [e for e in timeline if e["action"].startswith(("cam.", "run.section"))],
            "events": timeline,
        }


@app.get("/api/audit/export")
def export(format: str = "json", case_id: str | None = None, cam_id: str | None = None,
           scope: str | None = None, entity_type: str | None = None,
           entity_id: str | None = None, run_id: str | None = None,
           action: str | None = None, actor: str | None = None,
           search: str | None = None,
           from_ts: str | None = None, to_ts: str | None = None,
           principal: Principal = Depends(require("audit:export"))):
    """The same scoping AND the same filters as the events feed.

    Every filter, not a subset: an export that does not match the screen it was
    taken from is a file nobody can reconcile against what they saw. This took
    only `case_id` and `cam_id`, so an auditor who had narrowed to one borrower
    and one week exported the whole trail and had to narrow it again by hand.
    """
    if scope is not None and scope not in AUDIT_SCOPES:
        raise ApiError.validation(f"scope must be one of {', '.join(AUDIT_SCOPES)}")
    since, until = _parse_ts(from_ts, "from_ts"), _parse_ts(to_ts, "to_ts")
    with SessionLocal() as db:
        q = _apply_filters(_visible(db, principal), entity_type=entity_type,
                           entity_id=entity_id, case_id=case_id, run_id=run_id,
                           cam_id=cam_id, action=action, actor=actor, scope=scope,
                           search=search, from_ts=since, to_ts=until)
        rows = [e.to_dict() for e in db.scalars(q.order_by(AuditEvent.seq)).all()]
    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        # `subject` is the recorded NAME, given its own column: a spreadsheet of
        # UUIDs is the same problem the screen had, moved into Excel.
        #
        # `id`, `actor_roles` and `prev_hash` are here because the hash covers
        # them: the preimage is `prev_hash + canonical(core_fields)`, and without
        # those three a recipient holding this file could not recompute a single
        # hash in it. The JSON export always could; the CSV is the format named
        # first in the UI and the one ADR-0029 redesigned for the external
        # examiner, and it carried a `hash` column that was unverifiable.
        writer.writerow(["seq", "id", "ts", "actor", "actor_roles", "action",
                         "entity_type", "subject", "entity_id", "case_id", "run_id",
                         "cam_id", "correlation_id", "detail", "prev_hash", "hash"])
        for r in rows:
            writer.writerow([r["seq"], r["id"], r["ts"], r["actor"],
                             # the same separator the roles use everywhere else
                             "|".join(r.get("actor_roles") or []),
                             r["action"], r["entity_type"],
                             (r["detail"] or {}).get(audit_client.ENTITY_LABEL_KEY, ""),
                             r["entity_id"], r["case_id"], r["run_id"], r["cam_id"],
                             r["correlation_id"],
                             # CANONICAL, not `json.dumps` defaults: the hash is
                             # computed over this exact byte sequence, so a
                             # recipient re-serialising a pretty-printed detail
                             # gets a different digest and concludes the trail is
                             # broken.
                             _canonical(r["detail"] or {}),
                             r["prev_hash"], r["hash"]])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=audit_export.csv"})
    return Response(json.dumps(rows, indent=2), media_type="application/json",
                    headers={"Content-Disposition": "attachment; filename=audit_export.json"})


@app.get("/api/audit/verify-chain")
def verify_chain(principal: Principal = Depends(require_any(*READ_CAPABILITIES))):
    """Verify the hash chain END TO END, for every caller.

    A chain cannot be verified over a subset — each link covers its predecessor's
    hash — so the scan is deliberately unscoped. The COUNT is not returned to a
    caller who cannot read every event: the difference between it and their own
    scoped total is an exact, pollable measure of how much is being withheld from
    them, which is a side channel on the read filter rather than an integrity
    answer. `intact` and `first_break_seq` are the integrity answer, and both are
    given to everyone.
    """
    full_reader = principal.is_service or "auditor" in set(principal.roles)
    with SessionLocal() as db:
        prev_hash = ""
        checked = 0
        for event in db.scalars(select(AuditEvent).order_by(AuditEvent.seq)).all():
            expected = audit_client.event_hash(prev_hash, event.core_fields())
            if event.prev_hash != prev_hash or event.hash != expected:
                return {"intact": False, "checked": checked if full_reader else None,
                        "first_break_seq": event.seq, "counted_over_full_trail": full_reader}
            prev_hash = event.hash
            checked += 1
        return {"intact": True, "checked": checked if full_reader else None,
                "first_break_seq": None, "counted_over_full_trail": full_reader}


@app.get("/api/audit/mrm/sample")
def mrm_sample(n: int = 5, principal: Principal = Depends(require_any(*READ_CAPABILITIES))):
    """FR-F05: random sample of completed runs for periodic output-quality review.
    Restricted to auditor/business_admin (model-risk-management function)."""
    if not (principal.is_service or {"auditor", "business_admin"} & set(principal.roles)):
        raise ApiError.forbidden("MRM sampling is limited to auditor/business_admin")
    with SessionLocal() as db:
        run_ids = [r for r in db.scalars(
            select(AuditEvent.run_id).where(AuditEvent.action == "run.completed").distinct()
        ).all() if r]
    return {"runs": random.sample(run_ids, min(n, len(run_ids))), "population": len(run_ids)}
