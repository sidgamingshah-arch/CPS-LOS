"""retrieval service — the HTTP surface (port 8110, gateway prefix /api/retrieval).

An analyst asks for one entity's published documents; `engine` runs the lookup
and this module is everything around it: who may ask, whose cases they may
see, the reviewer's queue, the register, the receipts, the countries table of
human decisions and the per-country counts.

WHO SEES WHAT, and why it is not one capability:

    retrieval:run        start a lookup, resolve a fallback      analyst, reviewer
    retrieval:read       the register and the review queue       reviewer, auditor
    retrieval:review     decide a flagged site                   reviewer
    retrieval:countries  the countries table and the counts      business_admin

THE INDUSTRY LIBRARY (rulings R1-R9, industry.py) adds an industry lookup per
case, scoped as an entity lookup is, and the library itself. A library entry
is a published report and its publisher, and names no company the bank is
examining, so retrieval:run reads it as retrieval:read does; taking a report
out of it changes what every later case of that industry is filed, so it is a
reviewer's decision (retrieval:review) and an audited configuration change. So
is the held queue's: a report a lookup HELD, because nothing showed it released
free, is filed into no case until a reviewer approves it, and retiring it
rejects it and deletes the bytes kept for that review. The reviewer reads the
held copy itself through the library's file route, which is audited.

Lookups, fallbacks and receipts are CASE records and are scoped the way the
document service scopes cases: an analyst sees their own cases' and nobody
else's, and a reviewer or an auditor sees every case. The register and the
queue name the companies the bank is examining, across every case, so they
are readable only by the roles that already read every case (ADR-0016). The
counts are a country and a number, and are business_admin's.

A COUNTRY CHANGE IS A RECORDED LEGAL DECISION. PATCH /countries refuses any
change without the sign-off reference it rests on, and records who made it and
when on the row and in the audit trail. The demo overlay is reported beside the
table and folded into each row's `effective_cleared` when it is READ; it is
never written to a row (amendment A).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime

from fastapi import Depends, Path, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import inspect, select, text

from cam.common import audit
from cam.common import validity as V
from cam.common.app_factory import create_app
from cam.common.config import get_settings
from cam.common.correlation import get_correlation_id
from cam.common.db import ensure_columns, iso, make_engine, make_session_factory, utcnow
from cam.common.errors import ApiError
from cam.common.rbac import is_own_scoped
from cam.common.retention import install_periodic_sweep
from cam.common.security import Principal, make_auth_dependencies

from . import countries as C
from . import engine as E
from . import industry as I
from . import resolver
from .feeds.base import KINDS
from .gleif import valid_lei
from .models import (CLASSIFICATION_QUESTIONS, LIBRARY_STATUSES, ROUTE_INDUSTRY, VERDICTS,
                     Base, Country, CountryStat, Fallback, IndustryLookup, LibraryEntry,
                     LibraryLink, Lookup, Receipt, RegisterEntry, ReviewItem)
from .proof import normalise_identifier

settings = get_settings("retrieval")
log = logging.getLogger("cam.retrieval")
db_engine = make_engine(settings.resolved_db_url())
SessionLocal = make_session_factory(db_engine)
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

app = create_app(settings, "CAM retrieval service")
install_periodic_sweep(app, settings,
                       lambda: E.sweep_receipts(settings, SessionLocal, resolver.fetch_legal_holds),
                       name="retrieval")

# The engine's outside world. None means the real one (`engine.default_collaborators`);
# tests set fakes here that count every call a lookup makes.
COLLABORATORS: E.Collaborators | None = None

LIST_LIMIT = 500

# Every id a route takes. Ids go on into gateway paths that this service calls
# under its own token (resolver), so one that is not an id is refused here,
# before anything is asked of anyone.
ID = resolver.ID_PATTERN


def get_engine() -> E.Engine:
    return E.Engine(settings, SessionLocal, COLLABORATORS or E.default_collaborators(settings))


def get_industry_engine() -> I.IndustryEngine:
    return I.IndustryEngine(settings, SessionLocal,
                            COLLABORATORS or E.default_collaborators(settings))


def demo_overlay() -> bool:
    return bool(settings.resolved_retrieval_demo_clear_all())


# THE MASTER SWITCH FOR DOCUMENTS FROM THE INTERNET (ADR-0042), as the routes say
# it. A business admin turns it on under Masters > Settings. Until then a lookup
# is refused before anything is written, and the library's stored copies are
# kept, but neither opened nor approved nor rejected. Unreadable is refused as
# off is (fail closed), as an outage.
OFF_MESSAGE = ("Fetching documents from the internet is switched off. A business admin can "
               "switch it on under Masters > Settings.")
UNREADABLE_MESSAGE = ("Whether fetching documents from the internet is switched on could not be "
                      "read")


def internet_documents() -> str:
    """The switch, "on", "off" or "unreadable": through the engine's
    collaborator when a test has set one, else the resolver's own read, so
    production is always gated. Read with no session open: the read can wait
    out its timeout."""
    ask = getattr(COLLABORATORS, "internet_documents", None) or \
        resolver.fetch_internet_documents_enabled
    try:
        return "on" if ask() is True else "off"
    except Exception:
        log.warning("the internet documents setting could not be read; read as off")
        return "unreadable"


def _refuse_unless_on(state: str, unreadable: str) -> None:
    """409 `internet_documents_off` while the switch is off; 503 while it
    cannot be read, with `unreadable` saying what was not done."""
    if state == "off":
        raise ApiError(409, E.INTERNET_DOCUMENTS_OFF, OFF_MESSAGE)
    if state != "on":
        raise ApiError(503, "upstream_unavailable", f"{UNREADABLE_MESSAGE}, so {unreadable}.")


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(db_engine)
    ensure_columns(db_engine, "register_entries", {"not_entity_hosts": "JSON"})
    ensure_columns(db_engine, "receipts", {"outcome": "VARCHAR(16)",
                                           "terms_read_at": "TIMESTAMP",
                                           # an industry report's (R6, R8)
                                           "publisher_host": "VARCHAR(253)",
                                           "licence_notes": "JSON"})
    # Without these on a database an earlier build made, the barrier memory
    # cannot be read: every request is refused unsent and every lookup falls
    # back to an analyst with nothing tried.
    ensure_columns(db_engine, "barrier_records", {"cool_until": "TIMESTAMP",
                                                  "cool_basis": "VARCHAR(80)"})
    # A library a first build made: its entries read as scoped to their one
    # `country` and dated by year alone until a lookup reads them again.
    ensure_columns(db_engine, "library_entries", {"countries": "JSON",
                                                  "published_on": "VARCHAR(10)",
                                                  # known by its title stem and
                                                  # its addresses' until then
                                                  "stems": "JSON",
                                                  # round 4: the held queue; an
                                                  # earlier library holds none
                                                  "held_reason": "VARCHAR(32)",
                                                  "held_detail": "TEXT",
                                                  "held_case_id": "VARCHAR(36)",
                                                  "held_lookup_id": "VARCHAR(36)",
                                                  "approved_by": "VARCHAR(64)",
                                                  "approved_at": "TIMESTAMP",
                                                  # round 5: "held" is a
                                                  # reviewer's rejection; an
                                                  # entry retired earlier is
                                                  # read by its held reason
                                                  "retired_from": "VARCHAR(16)"})
    ensure_columns(db_engine, "industry_lookups", {"held": "JSON"})
    # A paywall an earlier build kept reads as covering every period and no
    # file sold alone, which fails closed until it runs out.
    ensure_columns(db_engine, "industry_paywalls", {"sold": "JSON", "years": "JSON",
                                                    "sha256": "VARCHAR(64)",
                                                    "period": "INTEGER",
                                                    # holds nothing by rule (c)
                                                    "files": "JSON",
                                                    # round 5: covers no bytes
                                                    # by their sha256
                                                    "refused_sha256": "JSON"})
    _relax_receipt_document_id(db_engine)
    _hold_unevidenced_entries()
    added = E.seed_countries(SessionLocal, feed_confirmed=E.module_confirmed)
    if added:
        log.info("seeded %d countries from %s", added, C.COUNTRY_LIST_EDITION)
    _abandon_interrupted_lookups()
    # The overlay clears every country for live fetching. Following dev mode it
    # is expected; switched on by hand in a deployment it is a choice that must
    # be visible in the log of the one service it affects, not discovered later
    # in a receipt stamped "demo_default".
    if settings.retrieval_demo_clear_all and not settings.dev_mode:
        log.warning("CAM_RETRIEVAL_DEMO_CLEAR_ALL is on outside dev mode: every "
                    "country is treated as cleared without a recorded sign-off")
    # No default contact is shipped — one copied from an example names somebody
    # else — and without one the engine sends nothing at all. Said here, so the
    # operator reads it at start, not in every lookup's fallback reason.
    if not (settings.retrieval_contact or "").strip():
        log.warning("CAM_RETRIEVAL_CONTACT is not set: the retrieval service sends no "
                    "request until it names its operator (a mailbox or URL for the "
                    "User-Agent); every lookup falls back to an analyst until then")


def _relax_receipt_document_id(engine) -> None:
    """receipts.document_id became nullable when every download, filed or not,
    began to write a receipt (AC6). `create_all` never alters a table, so on a
    database an earlier build made the column is still NOT NULL, and the first
    unfiled download's receipt would fail to write and take the lookup's record
    with it. Idempotent: it acts only while the constraint is still there.

    PostgreSQL drops the constraint in place. SQLite cannot, so the table is
    rebuilt from the model inside one transaction: indexes dropped, the old
    table renamed aside, the new one created with its indexes, every row copied
    across, the old one dropped. Nothing is retyped and no row is lost."""
    inspector = inspect(engine)
    if "receipts" not in inspector.get_table_names():
        return
    columns = {c["name"]: c for c in inspector.get_columns("receipts")}
    if columns.get("document_id", {}).get("nullable", True):
        return
    if engine.dialect.name != "sqlite":
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE receipts ALTER COLUMN document_id DROP NOT NULL"))
        log.info("schema: receipts.document_id is now nullable")
        return
    shared = [name for name in Receipt.__table__.columns.keys() if name in columns]
    names = ", ".join(shared)
    with engine.begin() as conn:
        for index in inspector.get_indexes("receipts"):
            conn.execute(text(f'DROP INDEX IF EXISTS "{index["name"]}"'))
        conn.execute(text("ALTER TABLE receipts RENAME TO receipts_before_nullable"))
        Receipt.__table__.create(conn)
        conn.execute(text(f"INSERT INTO receipts ({names}) "
                          f"SELECT {names} FROM receipts_before_nullable"))
        conn.execute(text("DROP TABLE receipts_before_nullable"))
    log.info("schema: rebuilt receipts with document_id nullable (%d columns kept)", len(shared))


def _hold_unevidenced_entries() -> None:
    """The library's entries filed ACTIVE before a report needed evidence of a
    free release (round 4) are held for a reviewer, here, at every start, and
    never by a migration script someone has to remember to run: left active,
    each was filed into every new case of its industry on the "no sale found"
    a deny-list gave it. And every active or held entry's bytes are read by
    today's licence reading (round 6, P-O6): a licensed copy is withdrawn and
    its bytes walled, a licence conflict held as one; a stale or superseded
    entry's for a licensed copy alone (round 7, Q-O6). Idempotent
    (`industry.hold_unevidenced`)."""
    with SessionLocal() as db:
        # with the settings, the library's own copies are read again
        changed = I.hold_unevidenced(db, now=utcnow(), settings=settings)
        if changed:
            withdrawn = sum(1 for entry_id in changed
                            if db.get(LibraryEntry, entry_id).status == "withdrawn")
            held = len(changed) - withdrawn
            db.commit()
            if withdrawn:
                log.info("withdrew %d industry library entr%s whose own first pages say it is a "
                         "licensed copy, and walled the bytes", withdrawn,
                         "y" if withdrawn == 1 else "ies")
            if held:
                log.info("held %d active industry library entr%s filed without free-release "
                         "evidence for a reviewer", held, "y" if held == 1 else "ies")


def _abandon_interrupted_lookups() -> None:
    """A lookup still `running` at startup was running on a thread that no
    longer exists. Left as it is, the case card would show it running for
    ever; it is marked failed so the analyst knows to ask again."""
    with SessionLocal() as db:
        stale = db.scalars(select(Lookup).where(Lookup.status == "running")).all()
        stale += db.scalars(select(IndustryLookup).where(IndustryLookup.status == "running")).all()
        for row in stale:
            row.status, row.finished_at = "failed", utcnow()
            row.notes = list(row.notes or []) + [
                "the service restarted while this lookup ran; nothing was retried — run it again"]
        if stale:
            db.commit()
            log.warning("marked %d interrupted lookup(s) failed", len(stale))


# ------------------------------------------------------------ scoping

def _own(principal: Principal) -> bool:
    return not principal.is_service and is_own_scoped(principal.roles)


def _scoped_case(case_id: str, principal: Principal) -> dict:
    """The case, refused the way the document service refuses it: 404 when
    it does not exist, 403 when an analyst asks for someone else's."""
    case = resolver.fetch_case(case_id)
    if _own(principal) and case.get("created_by") != principal.username:
        raise ApiError.forbidden("analysts can only access their own cases")
    return case


def _check_owner(case_owner: str, principal: Principal) -> None:
    if _own(principal) and case_owner != principal.username:
        raise ApiError.forbidden("analysts can only access their own cases")


# ------------------------------------------------------------ lookups

class LookupCreate(BaseModel):
    case_id: str = Field(..., pattern=ID)
    party_id: str | None = Field(None, pattern=ID)
    legal_name: str = Field(..., min_length=1, max_length=300)
    lei: str | None = Field(None, max_length=32)
    country: str | None = Field(None, max_length=8)
    registration_number: str | None = Field(None, max_length=64)
    stock_code: str | None = Field(None, max_length=32)
    kinds: list[str] | None = None

    @field_validator("party_id", "lei", "country", "registration_number", "stock_code",
                     mode="before")
    @classmethod
    def _blank_is_absent(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("legal_name")
    @classmethod
    def _a_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("the entity's legal name is required")
        return value

    @field_validator("lei")
    @classmethod
    def _an_lei(cls, value: str | None) -> str | None:
        # Refused here rather than looked up: GLEIF's 404 for a mistyped LEI
        # reads exactly like "this entity has no LEI", and the lookup would go
        # on to search by name for an entity the analyst had already named.
        if value is not None and not valid_lei(value):
            raise ValueError("is not a valid LEI (ISO 17442: 20 characters, check digits)")
        return value.upper() if value else value

    @field_validator("kinds")
    @classmethod
    def _known_kinds(cls, value: list[str] | None) -> list[str] | None:
        if not value:
            return None
        unknown = sorted(set(value) - set(KINDS))
        if unknown:
            raise ValueError(f"unknown kind(s) {unknown}; expected some of {list(KINDS)}")
        return list(dict.fromkeys(value))


@app.post("/api/retrieval/lookups", status_code=202)
def create_lookup(body: LookupCreate, principal: Principal = Depends(require("retrieval:run"))):
    """Start one entity's lookup. 202 with the lookup `running`; it runs on a
    thread of its own (inline when `retrieval_run_inline`), because one
    lookup can take minutes at one request a second per host. Refused before
    anything else while the master switch is off (ADR-0042): no row, no event,
    no fallback, and no count for the country."""
    _refuse_unless_on(internet_documents(), "nothing was fetched")
    case = _scoped_case(body.case_id, principal)
    if body.party_id and body.party_id not in {p.get("id") for p in case.get("parties") or []}:
        raise ApiError.validation("party_id is not a party of this case")
    kinds = body.kinds or list(KINDS)
    request = body.model_dump()
    request.update({"requested_roles": list(principal.roles), "requested_sub": principal.sub})
    with SessionLocal() as db:
        row = Lookup(case_id=body.case_id, party_id=body.party_id,
                     requested_by=principal.username,
                     case_owner=str(case.get("created_by") or ""), request=request,
                     kinds=kinds, status="running",
                     entity={"legal_name": body.legal_name, "lei": body.lei,
                             "country": body.country, "registration_number":
                                 body.registration_number,
                             "stock_code": body.stock_code, "source": "analyst"},
                     correlation_id=get_correlation_id())
        db.add(row)
        db.commit()
        lookup_id = row.id
    audit.emit(settings, action="retrieval.lookup_started", entity_type="retrieval_lookup",
               entity_id=lookup_id, principal=principal, case_id=body.case_id,
               entity_label=body.legal_name,
               detail={"kinds": kinds, "country": body.country or "",
                       "party_id": body.party_id or ""})
    get_engine().start(lookup_id)
    with SessionLocal() as db:
        return db.get(Lookup, lookup_id).to_dict()


@app.get("/api/retrieval/lookups")
def list_lookups(case_id: str | None = Query(None, pattern=ID),
                 limit: int = Query(100, ge=1, le=LIST_LIMIT),
                 principal: Principal = Depends(require_any("retrieval:run", "retrieval:read"))):
    with SessionLocal() as db:
        q = select(Lookup)
        if case_id:
            if _own(principal):
                _scoped_case(case_id, principal)
            q = q.where(Lookup.case_id == case_id)
        elif _own(principal):
            q = q.where(Lookup.case_owner == principal.username)
        rows = db.scalars(q.order_by(Lookup.created_at.desc()).limit(limit)).all()
        return {"items": [r.to_dict() for r in rows]}


@app.get("/api/retrieval/lookups/{lookup_id}")
def get_lookup(lookup_id: str = Path(..., pattern=ID),
               principal: Principal = Depends(require_any("retrieval:run", "retrieval:read"))):
    with SessionLocal() as db:
        row = db.get(Lookup, lookup_id)
        if row is None:
            raise ApiError.not_found("lookup")
        _check_owner(row.case_owner, principal)
        return row.to_dict()


# ------------------------------------------------------------ fallbacks

@app.get("/api/retrieval/fallbacks")
def list_fallbacks(case_id: str | None = Query(None, pattern=ID),
                   status: str | None = Query(None, pattern="^(open|resolved|dismissed)$"),
                   limit: int = Query(200, ge=1, le=LIST_LIMIT),
                   principal: Principal = Depends(require_any("retrieval:run", "retrieval:read"))):
    with SessionLocal() as db:
        q = select(Fallback)
        if case_id:
            if _own(principal):
                _scoped_case(case_id, principal)
            q = q.where(Fallback.case_id == case_id)
        elif _own(principal):
            q = q.where(Fallback.case_owner == principal.username)
        if status:
            q = q.where(Fallback.status == status)
        rows = db.scalars(q.order_by(Fallback.created_at.desc()).limit(limit)).all()
        return {"items": [r.to_dict() for r in rows]}


class FallbackResolve(BaseModel):
    document_id: str | None = Field(None, pattern=ID)
    dismiss: bool = False
    note: str | None = Field(None, max_length=2000)


@app.post("/api/retrieval/fallbacks/{fallback_id}/resolve")
def resolve_fallback(body: FallbackResolve, fallback_id: str = Path(..., pattern=ID),
                     principal: Principal = Depends(require("retrieval:run"))):
    """The analyst fetched the document by hand and added it to the case, or
    decided it is not needed. Resolving names the document, which must be on
    the case: a fallback closed against nothing would read as "done" in a
    file that still lacks the report."""
    if bool(body.document_id) == bool(body.dismiss):
        raise ApiError.validation("give either document_id or dismiss: true")
    with SessionLocal() as db:
        item = db.get(Fallback, fallback_id)
        if item is None:
            raise ApiError.not_found("fallback")
        _check_owner(item.case_owner, principal)
        if item.status != "open":
            raise ApiError.conflict(f"this fallback is already {item.status}")
        if body.document_id:
            present = resolver.fetch_case_document_ids(item.case_id)
            if present is None:
                raise ApiError(502, "upstream_unavailable", "the case's documents could not be "
                               "read, so the document cannot be checked")
            if body.document_id not in present:
                raise ApiError.validation("document_id is not a document of this case")
            item.status, item.resolved_document_id = "resolved", body.document_id
        else:
            item.status = "dismissed"
        item.resolved_by, item.resolved_at, item.note = principal.username, utcnow(), body.note
        db.commit()
        out = item.to_dict()
    action = "retrieval.fallback_resolved" if out["status"] == "resolved" \
        else "retrieval.fallback_dismissed"
    audit.emit(settings, action=action, entity_type="retrieval_fallback", entity_id=fallback_id,
               principal=principal, case_id=out["case_id"],
               detail={"kind": out["kind"], "reason_code": out["reason_code"],
                       "document_id": out["resolved_document_id"] or "",
                       "lookup_id": out["lookup_id"]})
    return out


# ------------------------------------------------------------ review queue

@app.get("/api/retrieval/review-queue")
def review_queue(status: str = Query("open", pattern="^(open|decided|all)$"),
                 limit: int = Query(200, ge=1, le=LIST_LIMIT),
                 principal: Principal = Depends(require("retrieval:read"))):
    with SessionLocal() as db:
        q = select(ReviewItem)
        if status != "all":
            q = q.where(ReviewItem.status == status)
        rows = db.scalars(q.order_by(ReviewItem.created_at.desc()).limit(limit)).all()
        return {"items": [r.to_dict() for r in rows]}


_HOST = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$")


class Decision(BaseModel):
    id: str = Field(..., pattern=ID)
    verdict: str
    allowed_hosts: list[str] = Field(default_factory=list, max_length=20)
    note: str | None = Field(None, max_length=2000)

    @field_validator("verdict")
    @classmethod
    def _a_verdict(cls, value: str) -> str:
        if value not in VERDICTS:
            raise ValueError(f"must be one of {list(VERDICTS)}")
        return value

    @field_validator("allowed_hosts")
    @classmethod
    def _hosts(cls, value: list[str]) -> list[str]:
        hosts = []
        for raw in value:
            host = str(raw or "").strip().lower().rstrip(".")
            if not _HOST.match(host):
                raise ValueError(f"{raw!r} is not a host name")
            # Check 3 is that the file sits on the ENTITY's own site. A reviewer
            # may say a CDN serves the company's own files; a reviewer may not
            # make an exchange or a regulator the company's site, because §7
            # says the exchange's rules decide whether the exchange is used.
            reason = C.not_own_site_host(host)
            if reason:
                raise ValueError(f"{host} cannot be allowed as the entity's own site: {reason}")
            hosts.append(host)
        return list(dict.fromkeys(hosts))


class DecideRequest(BaseModel):
    decisions: list[Decision] = Field(..., min_length=1, max_length=100)


@app.post("/api/retrieval/review-queue/decide")
def decide(body: DecideRequest, principal: Principal = Depends(require("retrieval:review"))):
    """Record a reviewer's verdict on flagged sites, in the register, where
    every later lookup reuses it (spec §6 layer 2).

    "allowed" stands in for check 1 (the terms, as the reviewer read them) and
    widens check 3 by `allowed_hosts`. It does not stand in for check 2 or
    check 4 — robots.txt and a barrier are re-read on every visit and only the
    site itself can change them (see engine._saved_site) — and it is refused
    on an item whose terms forbid robots, which no verdict covers (G7)."""
    ids = [d.id for d in body.decisions]
    if len(set(ids)) != len(ids):
        raise ApiError.validation("each review item may be decided once per request")
    decided: list[dict] = []
    with SessionLocal() as db:
        items = []
        for decision in body.decisions:
            item = db.get(ReviewItem, decision.id)
            if item is None:
                raise ApiError.not_found(f"review item {decision.id}")
            if item.status != "open":
                raise ApiError.conflict(f"review item {decision.id} is already decided")
            if decision.verdict == "allowed" and _terms_forbid(item):
                # G7: "allowed" never covers terms that forbid robots — a
                # reviewer does not lower the permission bar (§6). Accepted,
                # it changed nothing the engine does: the next lookup ended
                # terms_forbidden, the item came back, and the queue the
                # reviewer cleared never stayed clear. Refused before anything
                # in the batch is recorded.
                raise ApiError.validation(
                    f"review item {decision.id}: the terms of use of {item.site_host}, as read, "
                    "forbid automated access, and a reviewer cannot lower that bar (spec §6); "
                    "decide it 'manual' (fetch by hand) or 'not_entity'")
            items.append((item, decision))
        now = utcnow()
        for item, decision in items:
            _apply_decision(db, item, decision, principal, now)
            siblings = db.scalars(select(ReviewItem).where(
                ReviewItem.status == "open", ReviewItem.site_host == item.site_host,
                ReviewItem.entity_key == item.entity_key, ReviewItem.id != item.id)).all()
            for sibling in siblings:
                # The same site for the same entity, flagged by another lookup
                # before this decision: one question, so one answer.
                sibling.status, sibling.verdict = "decided", decision.verdict
                sibling.allowed_hosts = list(decision.allowed_hosts)
                sibling.decided_by, sibling.decided_at = principal.username, now
                sibling.note = f"decided with review item {item.id}"
            decided.append(item)
        db.commit()
        out = [item.to_dict() for item in decided]
    for item in out:
        audit.emit(settings, action="retrieval.site_reviewed", entity_type="retrieval_review_item",
                   entity_id=item["id"], principal=principal, case_id=item["case_id"],
                   entity_label=(item["entity"] or {}).get("legal_name") or item["site_host"],
                   detail={"site_host": item["site_host"], "verdict": item["verdict"],
                           "allowed_hosts": item["allowed_hosts"],
                           "lookup_id": item["lookup_id"]})
    return {"items": out}


def _terms_forbid(item: ReviewItem) -> bool:
    """Whether the reading the item was flagged on forbids robots."""
    return item.reason_code == "terms_forbidden" or \
        (item.evidence or {}).get("terms_verdict") == "forbidden"


def _apply_decision(db, item: ReviewItem, decision: Decision, principal: Principal,
                    now: datetime) -> None:
    item.status, item.verdict = "decided", decision.verdict
    item.allowed_hosts = list(decision.allowed_hosts)
    item.note, item.decided_by, item.decided_at = decision.note, principal.username, now
    entity = dict(item.entity or {})
    key = item.entity_key or (E.entity_keys(entity) or [""])[0]
    if not key:
        return
    entry = db.scalars(select(RegisterEntry).where(RegisterEntry.entity_key == key)).first()
    if entry is None:
        entry = RegisterEntry(entity_key=key, verdict=decision.verdict, verdict_source="reviewer",
                              created_at=now)
        db.add(entry)
    entry.lei = entity.get("lei") or entry.lei
    entry.legal_name = entity.get("legal_name") or entry.legal_name or ""
    entry.country = entity.get("country") or item.country or entry.country or ""
    entry.registration_number = entity.get("registration_number") or entry.registration_number
    entry.stock_code = entity.get("stock_code") or entry.stock_code
    entry.regno_key = normalise_identifier(entry.registration_number or "")
    entry.stock_key = normalise_identifier(entry.stock_code or "")
    entry.name_key = E.name_key(entry.legal_name or "")[:300]
    if not entry.group:
        row = db.get(Country, entry.country) if entry.country else None
        entry.group = row.group if row else ""
    is_feed = entry.verdict == "feed"
    if decision.verdict == "not_entity":
        entry.not_entity_hosts = sorted(set(entry.not_entity_hosts or []) | {item.site_host})
        if entry.site_host == item.site_host or not entry.site_host:
            entry.site_url, entry.site_host = item.site_url, item.site_host
            entry.site_verdict, entry.site_verdict_source = "not_entity", "reviewer"
            entry.allowed_hosts, entry.pages, entry.documents = [], {}, {}
            if not is_feed:
                entry.verdict, entry.verdict_source = "not_entity", "reviewer"
    else:
        evidence = dict(item.evidence or {})
        if entry.site_host != item.site_host:
            entry.pages, entry.documents = {}, {}
        entry.site_url, entry.site_host = item.site_url, item.site_host
        entry.allowed_hosts = list(decision.allowed_hosts)
        entry.site_verdict, entry.site_verdict_source = decision.verdict, "reviewer"
        if not is_feed:
            entry.verdict, entry.verdict_source = decision.verdict, "reviewer"
        # The verdict covers the terms as they stood when the site was flagged,
        # and no others: if the terms then change, check 1 is asked again. When
        # no terms were read — the proof failed first, or nothing could be
        # fetched — the reviewer saw none, so the verdict covers none. Stored as
        # "", it matched the "" of every later reading that also read nothing,
        # and a reviewer who judged the entity stood in for terms nobody read.
        read = bool(evidence.get("terms_read_at") and evidence.get("terms_text"))
        entry.reviewer_terms_sha256 = (evidence.get("terms_sha256") or None) if read else None
        if read:
            entry.terms_url = evidence.get("terms_url") or None
            entry.terms_text = evidence.get("terms_text") or None
            entry.terms_sha256 = evidence.get("terms_sha256") or ""
            entry.terms_verdict = evidence.get("terms_verdict") or None
            entry.terms_reason = evidence.get("terms_reason") or None
            entry.terms_read_at = _parse_iso(evidence["terms_read_at"])
        if evidence.get("robots_sha256"):
            entry.robots_sha256 = evidence["robots_sha256"]
    entry.confirmed_at, entry.confirmed_by = now, principal.username
    entry.updated_at = now


def _parse_iso(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


@app.get("/api/retrieval/register")
def register(limit: int = Query(LIST_LIMIT, ge=1, le=2000),
             principal: Principal = Depends(require("retrieval:read"))):
    with SessionLocal() as db:
        rows = db.scalars(select(RegisterEntry).order_by(RegisterEntry.updated_at.desc())
                          .limit(limit)).all()
        return {"items": [r.to_dict() for r in rows]}


# ------------------------------------------------------------ receipts

@app.get("/api/retrieval/receipts")
def list_receipts(document_id: str | None = Query(None, pattern=ID),
                  case_id: str | None = Query(None, pattern=ID),
                  limit: int = Query(200, ge=1, le=LIST_LIMIT),
                  principal: Principal = Depends(require_any("retrieval:run", "retrieval:read"))):
    if not document_id and not case_id:
        raise ApiError.validation("give document_id or case_id")
    with SessionLocal() as db:
        q = select(Receipt)
        if document_id:
            q = q.where(Receipt.document_id == document_id)
        if case_id:
            q = q.where(Receipt.case_id == case_id)
        if _own(principal):
            q = q.where(Receipt.case_owner == principal.username)
        rows = db.scalars(q.order_by(Receipt.created_at.desc()).limit(limit)).all()
        items = [r.to_dict() for r in rows]
        if document_id and not items:
            # A case's copy filed from the industry library was not downloaded
            # for that case: its receipt is the download that brought the
            # report into the library, reached through the case's link to it.
            link = db.scalars(select(LibraryLink).where(
                LibraryLink.document_id == document_id)).first()
            visible = link is not None and (not case_id or link.case_id == case_id) and \
                not (_own(principal) and link.case_owner != principal.username)
            if visible:
                entry = db.get(LibraryEntry, link.entry_id)
                receipt = db.get(Receipt, entry.receipt_id) if entry and entry.receipt_id \
                    else None
                if receipt is not None:
                    items = [_receipt_view(db, receipt, principal)]
        return {"items": items}


@app.get("/api/retrieval/receipts/{receipt_id}")
def get_receipt(receipt_id: str = Path(..., pattern=ID),
                principal: Principal = Depends(require_any("retrieval:run", "retrieval:read"))):
    with SessionLocal() as db:
        row = db.get(Receipt, receipt_id)
        if row is None:
            raise ApiError.not_found("receipt")
        return _receipt_view(db, row, principal)


def _receipt_view(db, row: Receipt, principal: Principal) -> dict:
    """A receipt as this reader may see it. The case it was written for is the
    owner's. An industry report's receipt is ALSO every case's that the
    library filed the report into (R3): it is the permission that copy rests
    on, and the analyst of a later case must be able to open it. That analyst
    is shown the download and its permission, and not the case, the lookup or
    the document of the case that happened to fetch it, which are another
    analyst's."""
    out = row.to_dict()
    if not _own(principal) or row.case_owner == principal.username:
        return out
    if row.route == ROUTE_INDUSTRY:
        linked = db.scalars(select(LibraryLink.id).join(
            LibraryEntry, LibraryEntry.id == LibraryLink.entry_id).where(
            LibraryEntry.receipt_id == row.id,
            LibraryLink.case_owner == principal.username).limit(1)).first()
        if linked is not None:
            out.update({"case_id": None, "lookup_id": None, "document_id": None})
            return out
    raise ApiError.forbidden("analysts can only access their own cases")


# ------------------------------------------------------------ industry library

class IndustryLookupCreate(BaseModel):
    case_id: str = Field(..., pattern=ID)
    industry_code: str | None = Field(None, pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    country: str | None = Field(None, max_length=8)
    refresh: bool = False
    max_reports: int | None = Field(None, ge=1, le=20)

    @field_validator("industry_code", "country", mode="before")
    @classmethod
    def _blank_is_absent(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value


@app.post("/api/retrieval/industry-lookups", status_code=202)
def create_industry_lookup(body: IndustryLookupCreate,
                           principal: Principal = Depends(require("retrieval:run"))):
    """Ask for the case's industry's reports (rulings R3-R5). 202 with the
    lookup `running`; it runs on a thread of its own (inline when
    `retrieval_run_inline`), as an entity lookup does.

    The industry is the case's own unless one is named, and its NAME comes from
    the published industry master, because the search and the topic check
    read the name and a slug finds nothing. The country is the case's first
    country of exposure unless one is named, and a named one must be one of
    the case's countries of exposure: any cleared country could be named, so
    a case exposed only to an uncleared market was filed another country's
    reports under that country's clearance. "global" asks for global reports
    alone — country-free searches, global reports filed — and is gated on
    the case's first country of exposure. The gate itself runs in the
    lookup (R4). Refused before anything else while the master switch is off
    (ADR-0042), even when the library alone would answer it: filing a
    library copy into a case is serving it, and the switch covers that."""
    _refuse_unless_on(internet_documents(), "nothing was fetched")
    case = _scoped_case(body.case_id, principal)
    code = body.industry_code or str(case.get("industry_code") or "").strip()
    if not code:
        raise ApiError.validation("the case has no industry; give industry_code")
    try:
        found = resolver.fetch_industry(code)
    except Exception:
        log.warning("the industry master could not be read for %s", code)
        raise ApiError(502, "upstream_unavailable", "the industry master could not be read, "
                       "so the industry's name is not known and nothing is searched")
    if found is None:
        raise ApiError.validation(f"'{code}' is not a published industry")
    exposure = [E.normalise_country(str(c)) for c in case.get("exposure_countries") or []
                if str(c or "").strip()]
    scope_global = (body.country or "").strip().lower() == "global"
    if scope_global or not body.country:
        country = exposure[0] if exposure else ""
    else:
        country = E.normalise_country(body.country)
        if not re.fullmatch(r"[A-Z]{2}", country):
            # Gated as given, a name would read as "no country" and the lookup
            # would stop for a reason the analyst did not cause.
            raise ApiError.validation("country is a two-letter ISO code, such as AE, or "
                                      "'global'")
        if country not in exposure:
            raise ApiError.validation(
                f"{country} is not one of this case's countries of exposure "
                f"({', '.join(exposure) or 'none recorded'}); name one of them, or 'global'")
    request = {"sector_code": found.get("sector_code") or "",
               "sector_name": found.get("sector_name") or "",
               "refresh": body.refresh, "max_reports": body.max_reports,
               "country_given": body.country or "",
               "scope": "global" if scope_global else "country",
               "requested_roles": list(principal.roles), "requested_sub": principal.sub}
    with SessionLocal() as db:
        row = IndustryLookup(case_id=body.case_id, case_owner=str(case.get("created_by") or ""),
                             industry_code=code,
                             industry_name=str(found.get("industry_name") or code)[:200],
                             country=country if re.fullmatch(r"[A-Z]{2}", country) else "",
                             requested_by=principal.username, request=request,
                             status="running", correlation_id=get_correlation_id())
        db.add(row)
        db.commit()
        lookup_id = row.id
    audit.emit(settings, action="retrieval.industry_lookup",
               entity_type="retrieval_industry_lookup", entity_id=lookup_id,
               principal=principal, case_id=body.case_id,
               entity_label=f"{found.get('industry_name') or code} industry reports",
               detail={"phase": "requested", "industry_code": code,
                       "country": "global" if scope_global else country,
                       "gate_country": country,
                       "refresh": body.refresh, "max_reports": body.max_reports})
    get_industry_engine().start(lookup_id)
    with SessionLocal() as db:
        return db.get(IndustryLookup, lookup_id).to_dict()


@app.get("/api/retrieval/industry-lookups")
def list_industry_lookups(case_id: str | None = Query(None, pattern=ID),
                          limit: int = Query(100, ge=1, le=LIST_LIMIT),
                          principal: Principal = Depends(require_any("retrieval:run",
                                                                     "retrieval:read"))):
    with SessionLocal() as db:
        q = select(IndustryLookup)
        if case_id:
            if _own(principal):
                _scoped_case(case_id, principal)
            q = q.where(IndustryLookup.case_id == case_id)
        elif _own(principal):
            q = q.where(IndustryLookup.case_owner == principal.username)
        rows = db.scalars(q.order_by(IndustryLookup.created_at.desc()).limit(limit)).all()
        return {"items": [r.to_dict() for r in rows]}


@app.get("/api/retrieval/industry-lookups/{lookup_id}")
def get_industry_lookup(lookup_id: str = Path(..., pattern=ID),
                        principal: Principal = Depends(require_any("retrieval:run",
                                                                   "retrieval:read"))):
    with SessionLocal() as db:
        row = db.get(IndustryLookup, lookup_id)
        if row is None:
            raise ApiError.not_found("industry lookup")
        _check_owner(row.case_owner, principal)
        return row.to_dict()


@app.get("/api/retrieval/library")
def list_library(industry_code: str | None = Query(None, pattern=r"^[A-Za-z0-9_.-]{1,64}$"),
                 country: str | None = Query(None, max_length=8),
                 status: str | None = Query(None, pattern=f"^({'|'.join(LIBRARY_STATUSES)})$"),
                 limit: int = Query(LIST_LIMIT, ge=1, le=2000),
                 principal: Principal = Depends(require_any("retrieval:read", "retrieval:run"))):
    """The shared library (R3). `country` is the scope: the reports that name
    that country among their markets and the global ones, which is what a case
    in that country is filed; `country=global` the global ones alone.
    Staleness is a fact of the calendar, so it is brought up to date before
    the library is read, by the published `industry_report` document
    validity rule (ADR-0041), which also revives what it finds valid again
    (`industry.revive_valid`), and by `retrieval_industry_max_age_years`
    where none is published. What the rule changes — staled, revived, held,
    withdrawn, or superseded by a revived edition — is logged in one line and
    audited as one `settings.retrieval_library_validity_applied` event, since
    a list can withdraw a report and write a wall. A published rule row that
    cannot be parsed is read as the master's outage (V2-5): nothing is marked.
    A report names up to three markets, which a
    column query cannot match portably on SQLite and PostgreSQL alike, so the
    scope is matched here (the library is a shelf of reports, not a ledger).

    While the master switch for documents from the internet is off, or cannot
    be read (ADR-0042), the library is listed, as metadata, and the hook does
    not run: it stales, revives, holds and withdraws, and a lookup re-applies
    it before it files anything once the switch is on. `internet_documents`
    says which, "on", "off" or "unreadable", for the SPA's banner."""
    # Both read once, BEFORE the session opens: a hung master would hold a
    # connection for its whole timeout. The validity master unreadable,
    # nothing is marked either way on this read — a stale mark is stored, and
    # one made on a guess would outlive the outage — and the library is
    # listed as it stands.
    state = internet_documents()
    rule, readable = None, False
    if state == "on":
        try:
            # a published row that cannot be parsed is read as the outage (V2-5)
            rule, readable = I.read_validity_rule(resolver.fetch_validity_rule), True
        except Exception:
            log.warning("the document validity master could not be read; the industry library "
                        "is listed with nothing marked stale or valid again")
    changes: dict[str, list[str]] = {}
    with SessionLocal() as db:
        changed: list[str] = []
        if readable:
            now = utcnow()
            changed = I.mark_stale(db, now=now,
                                   max_age=int(settings.retrieval_industry_max_age_years),
                                   rule=rule)
            if rule is not None:
                superseded: list[str] = []
                revived = I.revive_valid(db, now=now, rule=rule, settings=settings,
                                         superseded=superseded)
                changes = I.validity_changes(db, changed, revived, superseded)
                changed += revived
        if changed:
            db.commit()
        q = select(LibraryEntry)
        if industry_code:
            q = q.where(LibraryEntry.industry_code == industry_code)
        if status:
            q = q.where(LibraryEntry.status == status)
        rows = db.scalars(q.order_by(LibraryEntry.fetched_at.desc())).all()
        if country:
            wanted = country.strip().lower()
            iso = "" if wanted == "global" else E.normalise_country(country)
            rows = [r for r in rows if r.covers(iso, global_only=wanted == "global")]
        rows = rows[:limit]
        counts = I.cases_filed(db, [r.id for r in rows])
        walled = I.walled_bytes(db)
        listed = {"items": [r.to_dict(cases_filed=counts.get(r.id, 0),
                                      has_file=I.has_file(settings, r, walled),
                                      bytes_refused=r.sha256 in walled) for r in rows],
                  "internet_documents": state}
    if any(changes.values()):
        # A GET that stales, revives, holds or withdraws under the rule — and
        # a withdrawal writes a wall (D1) — is said as every other withdrawal
        # is (V-4): one log line, and one event on the trail, after the
        # session closes. The library's, no case's.
        I.log_validity_applied("library list", rule, changes)
        audit.emit(settings, action="settings.retrieval_library_validity_applied",
                   entity_type="retrieval_library", entity_id=V.INDUSTRY_REPORT,
                   principal=principal, entity_label="Industry library",
                   detail=I.validity_audit_detail(rule, changes, via="library_list"))
    return listed


# What the file route says of a withdrawn entry (P-O7), for the SPA to show.
WITHDRAWN_FILE = "Withdrawn as a paid report; the library does not serve it."
# ... and of any other entry whose bytes a stored wall records, whatever its
# status: told "Withdrawn", the reviewer looked for a withdrawal of an entry
# held, active, stale, superseded or retired, which nothing had withdrawn.
REFUSED_FILE = "Refused as a paid report; the library does not serve it."


@app.get("/api/retrieval/library/{entry_id}/file")
def get_library_file(entry_id: str = Path(..., pattern=ID),
                     principal: Principal = Depends(require("retrieval:review"))):
    """A library entry's bytes, for the reviewer deciding a HELD report
    (round 5, N-L3): shown only its reason and its source address, a reviewer
    could not see what was held, and approving it was a guess. A reviewer's,
    as the approve and retire routes are. Served as an attachment the browser
    neither sniffs nor renders, and as its own type only when the library
    files that type: the bytes are a publisher's, not the platform's. 404
    once they are gone, as a rejected held entry's are. Audited, so who read a
    copy no case holds is on the trail; the document service's own file route
    audits nothing, so there was no convention to follow. 410 for a WITHDRAWN
    entry, a paid report the library does not serve (round 6, P-O7), and for
    any entry whose bytes a wall records, whatever its status (round 7,
    Q-O6): "Refused as a paid report" for every one of those but a
    withdrawn one, since nothing withdrew it. Refused, and the copy not
    opened, while the master switch is off (409) or cannot be read (503)
    (ADR-0042): the library keeps what it holds, and serves none of it."""
    _refuse_unless_on(internet_documents(), "the stored copy was not opened")
    with SessionLocal() as db:
        entry = db.get(LibraryEntry, entry_id)
        if entry is None:
            raise ApiError.not_found("library entry")
        walled = I.walled_bytes(db)
        if I.served_to_no_one(entry, walled):
            # A paid report (round 6, P-O7), withdrawn or retired since: the
            # library keeps its bytes for the copies cases already hold, and
            # serves them to no one. Served, the purchaser's copy a wall took
            # out stayed one click away — and, read by the status alone, a
            # copy retired before `retired_from` was kept, or a stale or
            # superseded entry of bytes a wall refused, still was (round 7).
            # "Withdrawn" for a withdrawn entry, and for a copy a wall took
            # out that no record names (a legacy withdrawal); "Refused" for
            # every other status once a wall records the bytes, as the
            # library tab says it beside the row
            refused = entry.status != "withdrawn" and entry.sha256 in walled
            raise ApiError(410, "gone", REFUSED_FILE if refused else WITHDRAWN_FILE)
        content = I.read_report(settings, entry.sha256, entry.filename)
        if content is None:
            raise ApiError.not_found("library file")
        out = entry.to_dict(has_file=True, bytes_refused=False)
        filename, content_type = entry.filename, entry.content_type
        held_case = entry.held_case_id if entry.status == "held" else None
        held_reason = entry.held_reason if entry.status == "held" else None
    audit.emit(settings, action="retrieval.library_file_downloaded",
               entity_type="retrieval_library_entry", entity_id=entry_id, principal=principal,
               case_id=held_case or None, entity_label=out["title"] or out["publisher_host"],
               detail={"status": out["status"], "held_reason": held_reason or "",
                       "industry_code": out["industry_code"],
                       "publisher_host": out["publisher_host"], "sha256": out["sha256"],
                       "size_bytes": len(content)})
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", filename or "").strip("._") or "industry-report"
    return Response(content=content, media_type=I.served_type(content_type),
                    headers={"Content-Disposition": f'attachment; filename="{safe}"',
                             "X-Content-Type-Options": "nosniff"})


class RetireRequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=2000)

    @field_validator("note")
    @classmethod
    def _a_note(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("say why the report is taken out of the library")
        return value


@app.post("/api/retrieval/library/{entry_id}/retire")
def retire_library_entry(body: RetireRequest, entry_id: str = Path(..., pattern=ID),
                         principal: Principal = Depends(require("retrieval:review"))):
    """Take a report out of the library (R3): it is filed into no new case.
    The cases that hold it keep their copies, each under its own retention and
    legal hold, and a later search that finds it again does not put it back.
    A configuration change, audited with no case: it changes what every later
    case of the industry is given, and belongs to none of them.

    While the master switch is off (409) or cannot be read (503) (ADR-0042),
    a HELD entry is not rejected: a rejection deletes the stored bytes, which
    the switch keeps, and the reviewer cannot open the copy to judge it. Any
    other entry is retired as ever: that only narrows what is filed, and keeps
    the bytes."""
    state = internet_documents()     # before the session: it can wait out its timeout
    with SessionLocal() as db:
        entry = db.get(LibraryEntry, entry_id)
        if entry is None:
            raise ApiError.not_found("library entry")
        if entry.status == "retired":
            raise ApiError.conflict("this report is already retired")
        if entry.status == "held":
            _refuse_unless_on(state, "the held report was not rejected")
        before = entry.status
        now = utcnow()
        # A note already there — why it was withdrawn, went stale or was
        # superseded — is kept, and the retirement follows it: replaced, a
        # withdrawn entry's record of being a paid report filed as a free
        # release was gone from the library.
        entry.status = "retired"
        # "held": the reviewer's REJECTION (round 5), which no lookup of any
        # industry files or holds again, by its bytes or its address
        entry.retired_from = before
        entry.note = f"{entry.note} | then retired: {body.note}" if entry.note else body.note
        entry.retired_by, entry.retired_at, entry.updated_at = principal.username, now, now
        db.commit()
        # Retiring a HELD report is the reviewer's rejection of it: its bytes,
        # kept only so a reviewer could read them, go, since no case was
        # filed a copy. The row, its sha256 and its addresses stay, so a later
        # search that finds the same report neither files nor holds it again.
        bytes_deleted = before == "held" and I.delete_held_report(db, settings, entry)
        walled = I.walled_bytes(db)
        out = entry.to_dict(cases_filed=I.cases_filed(db, [entry.id]).get(entry.id, 0),
                            has_file=I.has_file(settings, entry, walled),
                            bytes_refused=entry.sha256 in walled)
    audit.emit(settings, action="settings.retrieval_library_entry_retired",
               entity_type="retrieval_library_entry", entity_id=entry_id, principal=principal,
               entity_label=out["title"] or out["publisher_host"],
               detail={"note": body.note, "previous_status": before,
                       "industry_code": out["industry_code"], "country": out["country"],
                       "publisher_host": out["publisher_host"], "sha256": out["sha256"],
                       "cases_filed": out["cases_filed"], "bytes_deleted": bytes_deleted})
    return out


class ApproveRequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=2000)

    @field_validator("note")
    @classmethod
    def _a_note(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("say why the held report may be filed as a free release")
        return value


@app.post("/api/retrieval/library/{entry_id}/approve")
def approve_library_entry(body: ApproveRequest, entry_id: str = Path(..., pattern=ID),
                          principal: Principal = Depends(require("retrieval:review"))):
    """A reviewer's release of a report the lookup HELD (round 4): nothing
    showed the publisher releasing it free, or something tied it to a sale
    short of a clear wall, and a person has now looked. It becomes "active"
    and files nothing here: the case that held it gets it on its next
    industry lookup, through the library, as every case of the industry does.
    Refused while a stored paywall covers it, by the covers rule a lookup
    refuses a filing by: approved over a wall met since it was held, a sold
    report was filed into every later case on one person's word against what
    the publisher's own page says. Audited as a configuration change, with no
    case, as a retirement is: it changes what every later case is given.

    Round 5: refused too while the same bytes are withdrawn for any industry
    (a report is its bytes), and, round 6, while its own bytes read as a
    licensed copy by today's rules; round 10, while a wall records its
    bytes, whatever that record's time — bytes refused as sold are refused
    for good, as revival and the file route read them, so approve, the
    lookup and the file route agree (where no live wall covers them, the
    409 names the wall that refused them and the day it was met); and
    supersession is re-run as a lookup runs it —
    an older edition approved beside a newer active one is kept "superseded"
    (200, and the entry says so), and a newer one supersedes the older; a
    newer edition the library will not file (`industry.will_not_file`)
    supersedes nothing, so the approved one is not kept from every case for
    an edition no case is filed.

    The published document validity rule (ADR-0041) is read once, before the
    session opens, as the list reads it. An approval of a report the rule
    says has expired — or, with no rule published, the age setting, by
    `mark_stale`'s own arithmetic — leaves it "stale" (200), the approval
    kept, so a later, longer rule revives it on that approval; and while the
    master cannot be read, or answers with a rule row that cannot be parsed,
    nothing is approved (503). Approved straight to active, a report the
    rule had expired was filed by any lookup whose own master read then
    failed, since an outage marks nothing stale.

    Refused while the master switch is off (409) or cannot be read (503)
    (ADR-0042): the reviewer cannot open the held copy, so cannot judge it,
    and an approved report is filed into every later case."""
    _refuse_unless_on(internet_documents(), "the report was not approved")
    try:
        rule, readable = I.read_validity_rule(resolver.fetch_validity_rule), True
    except Exception:
        log.warning("the document validity master could not be read; a library approval is "
                    "refused until it can be")
        rule, readable = None, False
    with SessionLocal() as db:
        entry = db.get(LibraryEntry, entry_id)
        if entry is None:
            raise ApiError.not_found("library entry")
        if entry.status != "held":
            raise ApiError.conflict(f"this report is not held for review (it is {entry.status})")
        if not readable:
            raise ApiError(503, "upstream_unavailable", "the document validity master could not "
                           "be read, so whether this report is still valid is not known and it "
                           "is not approved; try again when the master can be read")
        # By the covers rule, and by its bytes alone whatever the wall
        # record's time (round 10, X1): read only while the record had not
        # run out, the held entry of bytes a wall refused was approved
        # straight to active while the file route refused them (410). Bytes
        # only a lapsed record holds are said as refused under that wall on
        # the day it was met: told "a paywall now covers this report", the
        # reviewer looked for a wall whose record had run out months before.
        wall = I.live_wall_covering(db, entry, now=utcnow())
        if wall is not None:
            raise ApiError.conflict(f"a paywall now covers this report: {wall.where} "
                                    f"('{wall.quote}'), so it is not approved as a free release")
        wall = I.walls_recording_bytes(db, now=utcnow()).get(entry.sha256)
        if wall is not None:
            raise ApiError.conflict(f"{I.refused_as_sold(wall)}, so it is not approved as a "
                                    "free release")
        # Its own bytes, read by today's rules (round 6, P-O6): held for want
        # of E2 on a stamp an earlier build read as open, a purchaser's copy
        # was approved and filed into every later case.
        marker = I.licensed_copy_now(settings, entry)
        if marker:
            raise ApiError.conflict(f"the report's own first pages say it is a licensed copy "
                                    f"('{marker}'), so it is not approved as a free release")
        # A report is its bytes (round 5): withdrawn by a wall for ANY
        # industry, these bytes are walled everywhere, and every lookup
        # refuses them — even once that wall's own record has run out.
        walled = db.scalars(select(LibraryEntry).where(
            LibraryEntry.sha256 == entry.sha256, LibraryEntry.id != entry.id,
            LibraryEntry.status == "withdrawn")).first()
        if walled is not None:
            raise ApiError.conflict(
                f"these bytes were withdrawn from the library as '{walled.title}' (the "
                f"{walled.industry_code} industry's entry) because a paywall covered them, so "
                "they are not approved as a free release")
        held_reason, held_case = entry.held_reason or "", entry.held_case_id or ""
        now = utcnow()
        # kept, as a retirement keeps it: why it was held is the record the
        # approval answers
        entry.status = "active"
        entry.note = (f"{entry.note} | approved: {body.note}" if entry.note
                      else f"approved: {body.note}")
        entry.approved_by, entry.approved_at, entry.updated_at = principal.username, now, now
        # With no rule published the setting decides, by `mark_stale`'s own
        # arithmetic (V2-3): approved straight to active, a report the
        # setting had expired was promised to the case that held it, and the
        # next list staled it.
        expired = (I.expired_by_rule(rule, entry, now=now) if rule is not None else
                   I.expired_by_setting(entry, now=now,
                                        max_age=int(settings.retrieval_industry_max_age_years)))
        newer, older = None, []
        if expired is not None:
            # past its validity under the published rule, or the setting
            # where none is published: stale, as `mark_stale` would mark it,
            # its approval kept for the rule that revives it; a stale entry
            # supersedes nothing
            entry.status = "stale"
            entry.note = f"{entry.note} | then {expired}"
        else:
            # Supersession re-run, by the lookup's own rule (round 5, N-L3): the
            # approval stands either way, and the entry says what became of it
            newer, older = I.supersede_on_approval(db, entry)
        newer_id = newer.id if newer is not None else ""
        db.commit()
        walled = I.walled_bytes(db)
        out = entry.to_dict(cases_filed=I.cases_filed(db, [entry.id]).get(entry.id, 0),
                            has_file=I.has_file(settings, entry, walled),
                            bytes_refused=entry.sha256 in walled)
    audit.emit(settings, action="settings.retrieval_library_entry_approved",
               entity_type="retrieval_library_entry", entity_id=entry_id, principal=principal,
               entity_label=out["title"] or out["publisher_host"],
               detail={"note": body.note, "held_reason": held_reason,
                       "industry_code": out["industry_code"], "country": out["country"],
                       "publisher_host": out["publisher_host"], "sha256": out["sha256"],
                       "case_id": held_case, "status": out["status"],
                       "superseded_by": newer_id,
                       "supersedes": list(older)})
    return out


# ------------------------------------------------------------ the master switch

@app.get("/api/retrieval/status")
def retrieval_status(principal: Principal = Depends(require_any("retrieval:run",
                                                                "retrieval:read"))):
    """Whether the master switch for documents from the internet is "on",
    "off" or "unreadable" (ADR-0042), for the case cards and the library tab
    to say before anyone asks for a lookup. The business admin who owns the
    switch reads it on the Settings tab instead."""
    return {"internet_documents": internet_documents()}


# ------------------------------------------------------------ countries

@app.get("/api/retrieval/countries")
def list_countries(principal: Principal = Depends(require_any("retrieval:run",
                                                              "retrieval:countries"))):
    demo = demo_overlay()
    order = {row["iso2"]: i for i, row in enumerate(C.COUNTRIES)}
    with SessionLocal() as db:
        rows = sorted(db.scalars(select(Country)).all(),
                      key=lambda r: order.get(r.iso2, len(order)))
        return {"edition": C.COUNTRY_LIST_EDITION, "demo_clear_all": demo,
                "questions": dict(CLASSIFICATION_QUESTIONS), "groups": list(C.GROUPS),
                "countries": [r.to_dict(demo) for r in rows]}


class CountryUpdate(BaseModel):
    group: str | None = None
    cleared: bool | None = None
    feed_confirmed: bool | None = None
    classification: dict[str, str] | None = None
    signoff_ref: str | None = Field(None, max_length=200)

    @field_validator("group")
    @classmethod
    def _a_group(cls, value: str | None) -> str | None:
        if value is not None and value not in C.GROUPS:
            raise ValueError(f"must be one of {list(C.GROUPS)}")
        return value

    @field_validator("classification")
    @classmethod
    def _answers(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is None:
            return None
        unknown = sorted(set(value) - set(CLASSIFICATION_QUESTIONS))
        if unknown:
            raise ValueError(f"unknown question(s) {unknown}; the six are q1..q6 (spec §7)")
        out = {}
        for key, answer in value.items():
            answer = str(answer or "").strip()
            if len(answer) > 4000:
                raise ValueError(f"the answer to {key} is over 4000 characters")
            out[key] = answer
        return out


@app.patch("/api/retrieval/countries/{iso2}")
def update_country(iso2: str, body: CountryUpdate,
                   principal: Principal = Depends(require("retrieval:countries"))):
    """Record a human decision on one country (spec §10): a clearance after
    legal sign-off, a group change after classification, a feed confirmed, the
    six answers. Every change names the sign-off it rests on; the service
    records that one was given, the decision itself is legal's."""
    signoff = " ".join((body.signoff_ref or "").split())
    if not signoff:
        raise ApiError.validation("signoff_ref is required for any change to a country: it is "
                                  "the reference of the legal sign-off the change rests on")
    code = E.normalise_country(iso2)
    with SessionLocal() as db:
        row = db.get(Country, code)
        if row is None:
            raise ApiError.not_found("country")
        changes: dict[str, list] = {}
        if body.group is not None and body.group != row.group:
            if body.group == C.GROUP_FEED and not row.feed:
                raise ApiError.validation(f"{row.name} has no official feed in this build, so it "
                                          "cannot be placed in the official-feed group")
            changes["group"] = [row.group, body.group]
            row.group = body.group
        if body.feed_confirmed is not None and body.feed_confirmed != bool(row.feed_confirmed):
            if not row.feed:
                raise ApiError.validation(f"{row.name} has no feed to confirm")
            changes["feed_confirmed"] = [bool(row.feed_confirmed), body.feed_confirmed]
            row.feed_confirmed = body.feed_confirmed
        if body.cleared is not None and body.cleared != bool(row.cleared):
            changes["cleared"] = [bool(row.cleared), body.cleared]
            row.cleared = body.cleared
            row.cleared_by, row.cleared_at = principal.username, utcnow()
        if body.classification is not None:
            merged = dict(row.classification or {})
            for key, answer in body.classification.items():
                if merged.get(key, "") != answer:
                    changes[f"classification.{key}"] = [merged.get(key, ""), answer]
                    merged[key] = answer
            row.classification = merged
        if not changes:
            raise ApiError.validation("nothing to change: every value given is already recorded")
        now = utcnow()
        row.signoff_ref = signoff
        row.updated_by, row.updated_at = principal.username, now
        row.history = list(row.history or []) + [
            {"at": iso(now), "by": principal.username, "signoff_ref": signoff,
             "changes": changes}]
        db.commit()
        out = row.to_dict(demo_overlay())
    audit.emit(settings, action="settings.retrieval_country_updated",
               entity_type="retrieval_country", entity_id=code, principal=principal,
               entity_label=out["name"], detail={"signoff_ref": signoff, "changes": changes})
    return out


# ------------------------------------------------------------ stats

@app.get("/api/retrieval/stats")
def stats(principal: Principal = Depends(require("retrieval:countries"))):
    """Per country, how lookups ended (spec §6 layer 3). `fallback_share` is
    the country's share of the whole analyst pile — fallback items, one per
    kind handed to a person — because "one market is a large share of the
    fallback pile" is the licence case the spec describes; `fallback_rate` is
    the share of that country's own lookups that did not finish automatically."""
    with SessionLocal() as db:
        countries = {r.iso2: r for r in db.scalars(select(Country)).all()}
        counters = {r.iso2: r for r in db.scalars(select(CountryStat)).all()}
    pile = sum(int(c.fallback_items or 0) for c in counters.values()) or 0

    def row_for(iso2: str, name: str, group: str) -> dict:
        c = counters.get(iso2)
        lookups = int(c.lookups or 0) if c else 0
        automated = int(c.automated or 0) if c else 0
        items = int(c.fallback_items or 0) if c else 0
        return {"iso2": iso2, "name": name, "group": group, "lookups": lookups,
                "automated": automated, "partial": int(c.partial or 0) if c else 0,
                "fallback": int(c.fallback or 0) if c else 0,
                "blocked": int(c.blocked or 0) if c else 0,
                "fallback_items": items,
                "fallback_share": round(items / pile, 4) if pile else 0.0,
                "fallback_rate": round((lookups - automated) / lookups, 4) if lookups else 0.0}

    by_country = [row_for(seed["iso2"], countries[seed["iso2"]].name if seed["iso2"] in countries
                          else seed["name"],
                          countries[seed["iso2"]].group if seed["iso2"] in countries
                          else seed["group"])
                  for seed in C.COUNTRIES]
    return {"edition": C.COUNTRY_LIST_EDITION, "by_country": by_country,
            "unknown_country": row_for("", "country not established", ""),
            "fallback_items": pile}
