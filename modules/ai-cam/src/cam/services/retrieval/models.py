"""What the retrieval service remembers: the countries table of human decisions,
each lookup and how it ended, the analyst's fallback pile, the flagged-site
queue, the link register, the permission receipts (spec §8) and the barriers
that stopped an entity (§5).

THREE OF THESE ARE EVIDENCE, AND ARE WRITTEN THAT WAY.

  A RECEIPT is what the bank shows a borrower or a regulator who asks how a
  document reached a credit file. So it holds, in full and never as a pointer
  to a page that has since changed, the robots file as read that day and the
  terms as last read within spec §8's re-read window — with the date of that
  reading, `terms_read_at`, because a register visit inside the window reuses
  a reading months old and a receipt that only said "fetched today" claimed a
  reading nobody made. EVERY automated download writes one, filed or not, and
  `outcome` says which; nothing in this service updates one after it is written.

  A COUNTRY row is a legal decision. The seed inserts a missing row and never
  overwrites one, and the demo overlay is applied when a row is READ
  (`to_dict(demo=...)`), never written: a deployment that turns the overlay
  off is back on its recorded sign-offs at once, with no fifty fabricated ones
  left behind to be mistaken for real.

  A REGISTER entry is a verdict every later lookup reuses without asking
  anyone again (spec §6 layer 2), so it records who gave it and on which
  reading of the site's terms. A reviewer's "allowed" covers the terms the
  reviewer saw (`reviewer_terms_sha256`); when those change, the verdict no
  longer speaks for them, and when the reviewer saw none it is None and covers
  none. It never covers terms that forbid robots (§6: a reviewer does not
  lower the permission bar). An AUTOMATED verdict is the tool's own last
  reading: a revisit that reads the terms as forbidding robots turns it to
  "manual", and the next reading that permits them turns it back.

THE INDUSTRY LIBRARY (rulings R3, R8) adds four tables. A LIBRARY ENTRY is one
industry report held ONCE — its bytes in the service's own storage, named by
their sha256 — with the receipt of the download that brought it in. A LIBRARY
LINK is one filing of an entry into one case: each case holds its own copy,
filed through the document service, so each copy is under that case's
retention and legal hold, and the link is how "which cases hold this report"
is answered. An INDUSTRY LOOKUP is one case's request for its industry's
reports. Its downloads write ordinary receipts, route "industry_library". A
PAYWALL RECORD is a wall an industry lookup met in front of a report, kept so
the next lookup that finds only the report's file is refused it too — and kept
apart from the barrier records, because a paywall is a judgement on a page's
wording about one report and the entity path reads every barrier record as
the site's refusal of every request.

`group` is a reserved word in SQL, so the column behind every `group` attribute
here is `country_group`. Every column is SQLite- and PostgreSQL-compatible
(NFR-03); additions on an existing database go through `ensure_columns`, and
the one constraint a release relaxed (receipts.document_id, now nullable) through
`main._relax_receipt_document_id`.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cam.common.db import Base, iso, new_id, utcnow

# Spec §7, verbatim: the six questions that classify a country. Stored as the
# answers q1..q6 on each country row, so the reviewer reads the question beside
# the answer that was recorded against it.
CLASSIFICATION_QUESTIONS: dict[str, str] = {
    "q1": "Is there an official free feed built for software?",
    "q2": "Do the exchange's and registry's terms allow automated access?",
    "q3": "Must listed companies post their reports on their own websites?",
    "q4": "How does the country's data-protection law treat directors' names in published reports?",
    "q5": "Is there any unauthorised-access (cyber) law that affects automated fetching?",
    "q6": "Is there any sanctions issue?",
}

LOOKUP_STATUSES = ("running", "complete", "partial", "fallback", "blocked", "on_hold", "failed")
ROUTES = ("register", "feed", "company_site", "none")
# A receipt's route for a download made by an industry lookup (ruling R8).
ROUTE_INDUSTRY = "industry_library"
INDUSTRY_LOOKUP_STATUSES = ("running", "complete", "partial", "none_found", "blocked", "failed")
# "withdrawn": a later lookup met a paywall for the report (ruling R1 check 4):
# it was a paid study filed as a free release, and no new case is filed it.
# "held": nothing showed the publisher releasing it free, or something tied it
# to a sale without being a clear wall (round 4: a report is filed only on
# positive evidence of a free release). It is filed into no case, and its
# bytes are kept apart, until a reviewer approves or retires it.
LIBRARY_STATUSES = ("active", "stale", "retired", "superseded", "withdrawn", "held")
# Why a report is held for an analyst (`LibraryEntry.held_reason`), strongest
# first: a selling page that links it among other files, or prints its title;
# a doubt signal on a page in front of it; a licence marker beside an open
# line on its own pages; a file that says it is a sample of a paid report; a
# landing check that could not be made; and no positive evidence at all.
HELD_REASONS = ("selling_page_links_it", "selling_page_names_it", "doubt_on_page",
                "licence_conflict", "sample_of_paid", "unchecked_paywall", "no_free_release")
VERDICTS = ("allowed", "manual", "not_entity")
# Why the master switch for documents from the internet (ADR-0042) stopped a
# lookup, in the words its rows and receipts give and its note keeps ("the
# lookup stopped: <why>"), and which read that was: "off", or "unreadable", a
# read that failed and stopped it as off does. The note is what every lookup
# the switch stopped stores of the stop, rows or none, so `stopped_by_switch`
# is read back from it. A filing the document service refused says which read
# refused it; one that does not say keeps the words that hedge, told as off.
# An unreadable read is never said to be "read as off", as its words first
# had it, nor "switched off"; a lookup stored with those first words still
# says which read it was.
SWITCHED_OFF = ("fetching documents from the internet is switched off (Masters > Settings), so "
                "nothing more was sent, stored or filed")
SWITCH_UNREADABLE = ("whether fetching documents from the internet is switched on could not be "
                     "read, so the lookup stopped as it does when the switch is off: nothing more "
                     "was sent, stored or filed")
_SWITCH_UNREADABLE_BEFORE = ("whether fetching documents from the internet is switched on could "
                             "not be read, so it was read as off: nothing more was sent, stored "
                             "or filed")
FILING_SWITCHED_OFF = ("the document service refused the filing because fetching documents from "
                       "the internet is switched off there, or could not be read: nothing more "
                       "was sent, stored or filed")
FILING_SWITCH_UNREADABLE = ("the document service refused the filing because whether fetching "
                            "documents from the internet is switched on could not be read there: "
                            "nothing more was sent, stored or filed")
SWITCH_STATES = {SWITCHED_OFF: "off", SWITCH_UNREADABLE: "unreadable",
                 _SWITCH_UNREADABLE_BEFORE: "unreadable",
                 FILING_SWITCHED_OFF: "off", FILING_SWITCH_UNREADABLE: "unreadable"}
SWITCH_STOPPED = "the lookup stopped: "


def stopped_by_switch(notes: list | None) -> str | None:
    """"off" or "unreadable": which read of the switch stopped the lookup these
    notes are of; None when the switch did not stop it."""
    for note in notes or []:
        if isinstance(note, str) and note.startswith(SWITCH_STOPPED):
            state = SWITCH_STATES.get(note[len(SWITCH_STOPPED):])
            if state is not None:
                return state
    return None


class Country(Base):
    __tablename__ = "countries"

    iso2: Mapped[str] = mapped_column(String(2), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    group: Mapped[str] = mapped_column("country_group", String(32))
    feed: Mapped[str | None] = mapped_column(String(32), nullable=True)
    feed_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    cleared: Mapped[bool] = mapped_column(Boolean, default=False)
    signoff_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    cleared_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    classification: Mapped[dict] = mapped_column(JSON, default=dict)
    # Every change, oldest first: who, when, under which sign-off, from what to
    # what. The audit trail holds the same, but a reviewer asking "who cleared
    # India, and on whose word" should not need audit:read to be answered.
    history: Mapped[list] = mapped_column(JSON, default=list)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def clearance(self, demo: bool) -> str:
        """Why the country counts as cleared: a recorded sign-off, the demo
        overlay, or not at all. A sign-off wins over the overlay so a receipt
        never says "demo_default" for a country somebody actually cleared."""
        if self.cleared:
            return "signoff"
        return "demo_default" if demo else "none"

    def to_dict(self, demo: bool = False) -> dict:
        return {"iso2": self.iso2, "name": self.name, "group": self.group,
                "feed": self.feed, "feed_confirmed": bool(self.feed_confirmed),
                "cleared": bool(self.cleared),
                "effective_cleared": bool(self.cleared) or bool(demo),
                "clearance": self.clearance(demo),
                "signoff_ref": self.signoff_ref, "cleared_by": self.cleared_by,
                "cleared_at": iso(self.cleared_at),
                "classification": dict(self.classification or {}),
                "history": list(self.history or []),
                "updated_by": self.updated_by, "updated_at": iso(self.updated_at)}


class Lookup(Base):
    """One entity, one run of the spec §3 flow."""

    __tablename__ = "lookups"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    party_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    requested_by: Mapped[str] = mapped_column(String(64))
    # The case's creator, copied at request time. Scoping is by CASE owner, as
    # the document service scopes (an analyst sees their own cases), and copying
    # it lets a list be scoped without one cross-service call per row.
    case_owner: Mapped[str] = mapped_column(String(64), index=True, default="")
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    request: Mapped[dict] = mapped_column(JSON, default=dict)
    kinds: Mapped[list] = mapped_column(JSON, default=list)
    entity: Mapped[dict] = mapped_column(JSON, default=dict)
    entity_key: Mapped[str] = mapped_column(String(160), default="")
    country: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    route: Mapped[str] = mapped_column(String(16), default="none")
    clearance: Mapped[str | None] = mapped_column(String(16), nullable=True)
    outcomes: Mapped[list] = mapped_column(JSON, default=list)
    notes: Mapped[list] = mapped_column(JSON, default=list)
    correlation_id: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {"id": self.id, "case_id": self.case_id, "party_id": self.party_id,
                "requested_by": self.requested_by, "created_at": iso(self.created_at),
                "finished_at": iso(self.finished_at), "status": self.status,
                "kinds": list(self.kinds or []), "entity": dict(self.entity or {}),
                "country": dict(self.country) if self.country else None,
                "route": self.route, "clearance": self.clearance,
                "outcomes": list(self.outcomes or []), "notes": list(self.notes or []),
                "stopped_by_switch": stopped_by_switch(self.notes)}


class Fallback(Base):
    """One kind of document handed to a person to fetch by hand."""

    __tablename__ = "fallbacks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lookup_id: Mapped[str] = mapped_column(String(36), index=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    case_owner: Mapped[str] = mapped_column(String(64), index=True, default="")
    country: Mapped[str] = mapped_column(String(2), default="")
    kind: Mapped[str] = mapped_column(String(32))
    reason_code: Mapped[str] = mapped_column(String(32), index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    # Links the market lookup FOUND. Nothing was fetched from most of them; they
    # are where a person starts, and the reason says why the tool did not.
    candidate_urls: Mapped[list] = mapped_column(JSON, default=list)
    site_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    resolved_document_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict:
        return {"id": self.id, "lookup_id": self.lookup_id, "case_id": self.case_id,
                "kind": self.kind, "reason_code": self.reason_code, "reason": self.reason,
                "candidate_urls": list(self.candidate_urls or []), "site_url": self.site_url,
                "status": self.status, "resolved_document_id": self.resolved_document_id,
                "resolved_by": self.resolved_by, "resolved_at": iso(self.resolved_at),
                "note": self.note, "created_at": iso(self.created_at)}


class ReviewItem(Base):
    """A site the gate could not clear, for a reviewer (spec §6 layer 2)."""

    __tablename__ = "review_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lookup_id: Mapped[str] = mapped_column(String(36), index=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    entity: Mapped[dict] = mapped_column(JSON, default=dict)
    entity_key: Mapped[str] = mapped_column(String(160), default="", index=True)
    country: Mapped[str] = mapped_column(String(2), default="")
    site_url: Mapped[str] = mapped_column(String(2048), default="")
    site_host: Mapped[str] = mapped_column(String(253), default="", index=True)
    reason_code: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text, default="")
    checks: Mapped[dict] = mapped_column(JSON, default=dict)
    # What was read when the site was flagged: the terms (url, text, hash,
    # verdict) and the robots hash. An "allowed" verdict is recorded against
    # THESE terms, so the register can tell later whether they changed.
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    allowed_hosts: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict:
        evidence = self.evidence or {}
        return {"id": self.id, "lookup_id": self.lookup_id, "case_id": self.case_id,
                "entity": dict(self.entity or {}), "country": self.country,
                "site_url": self.site_url, "site_host": self.site_host,
                "reason_code": self.reason_code, "reason": self.reason,
                "checks": dict(self.checks or {}), "status": self.status,
                "verdict": self.verdict, "allowed_hosts": list(self.allowed_hosts or []),
                "terms_url": evidence.get("terms_url") or None,
                "terms_verdict": evidence.get("terms_verdict") or None,
                "note": self.note, "decided_by": self.decided_by,
                "decided_at": iso(self.decided_at), "created_at": iso(self.created_at)}


class RegisterEntry(Base):
    """The link register, per entity (spec §8).

    `verdict` is the entity's route: "feed" when an official feed serves it,
    else the verdict on its own site. An entity in a feed country can ALSO have
    a site, for the kinds the feed does not carry (amendment B), and that site's
    verdict is `site_verdict`; for every other entity the two are the same.
    """

    __tablename__ = "register_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    entity_key: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    lei: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    legal_name: Mapped[str] = mapped_column(String(300), default="")
    country: Mapped[str] = mapped_column(String(2), default="", index=True)
    registration_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stock_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Normalised forms the register is searched by, so a second lookup that
    # names the entity by its registration number finds the entry a first
    # lookup keyed by the LEI GLEIF returned (AC5 holds whichever the analyst
    # types).
    regno_key: Mapped[str] = mapped_column(String(64), default="", index=True)
    stock_key: Mapped[str] = mapped_column(String(32), default="", index=True)
    name_key: Mapped[str] = mapped_column(String(300), default="", index=True)
    group: Mapped[str] = mapped_column("country_group", String(32), default="")
    site_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    site_host: Mapped[str | None] = mapped_column(String(253), nullable=True, index=True)
    allowed_hosts: Mapped[list] = mapped_column(JSON, default=list)
    # Hosts a reviewer said are NOT this entity's. Kept apart from `site_host`
    # so that verifying another site later does not forget them, and the next
    # lookup does not walk straight back onto the lookalike.
    not_entity_hosts: Mapped[list] = mapped_column(JSON, default=list)
    verdict: Mapped[str] = mapped_column(String(16))
    verdict_source: Mapped[str] = mapped_column(String(16), default="automated")
    site_verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    site_verdict_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    feed: Mapped[str | None] = mapped_column(String(32), nullable=True)
    terms_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    terms_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    terms_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    terms_verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    terms_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    terms_read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reviewer_terms_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    robots_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The verified page each kind was found from, and the document it was. A
    # register hit downloads from these and searches for nothing (AC5).
    pages: Mapped[dict] = mapped_column(JSON, default=dict)
    documents: Mapped[dict] = mapped_column(JSON, default=dict)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    def to_dict(self) -> dict:
        return {"id": self.id, "entity_key": self.entity_key, "lei": self.lei,
                "legal_name": self.legal_name, "country": self.country,
                "registration_number": self.registration_number,
                "stock_code": self.stock_code, "group": self.group,
                "site_url": self.site_url, "site_host": self.site_host,
                "allowed_hosts": list(self.allowed_hosts or []),
                "not_entity_hosts": list(self.not_entity_hosts or []), "verdict": self.verdict,
                "verdict_source": self.verdict_source, "site_verdict": self.site_verdict,
                "site_verdict_source": self.site_verdict_source, "feed": self.feed,
                "terms_url": self.terms_url, "terms_sha256": self.terms_sha256,
                "terms_verdict": self.terms_verdict, "terms_read_at": iso(self.terms_read_at),
                "robots_sha256": self.robots_sha256, "pages": dict(self.pages or {}),
                "confirmed_at": iso(self.confirmed_at), "confirmed_by": self.confirmed_by,
                "created_at": iso(self.created_at), "updated_at": iso(self.updated_at)}


# "held": an industry report downloaded and kept for an analyst's review,
# filed into no case (round 4).
RECEIPT_OUTCOMES = ("filed", "unconfirmed", "quarantined", "refused", "infected", "held")


class Receipt(Base):
    """The permission in force the day one document was downloaded (spec §8).

    One per DOWNLOAD (AC6), not per filing: a download confirm rejected, the
    document service quarantined or refused, or the AV scan stopped is still a
    request the tool made of somebody's site, and the permission it rested on
    is still owed. `outcome` is one of RECEIPT_OUTCOMES; `document_id` names
    the filed document and is None for every outcome but "filed"."""

    __tablename__ = "receipts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lookup_id: Mapped[str] = mapped_column(String(36), index=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    case_owner: Mapped[str] = mapped_column(String(64), index=True, default="")
    document_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # None only on a row written before the column existed, and every such row
    # was a filed download: only filed downloads were then recorded.
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="")
    kind: Mapped[str] = mapped_column(String(32))
    kinds: Mapped[list] = mapped_column(JSON, default=list)
    route: Mapped[str] = mapped_column(String(16))
    feed: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_url: Mapped[str] = mapped_column(String(2048))
    final_url: Mapped[str] = mapped_column(String(2048), default="")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    original_sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    filed_as: Mapped[str] = mapped_column(String(16), default="original")
    terms_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    terms_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    terms_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    terms_verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    terms_read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    robots_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    robots_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    robots_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    robots_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    policy_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    checks: Mapped[dict] = mapped_column(JSON, default=dict)
    clearance: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # An industry report's receipt names the publisher whose site the report
    # came from, and quotes the licence clauses of its terms (ruling R6: record,
    # don't block). Empty on an entity's receipt, whose terms were never read
    # for them.
    publisher_host: Mapped[str | None] = mapped_column(String(253), nullable=True)
    licence_notes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict:
        return {"id": self.id, "lookup_id": self.lookup_id, "case_id": self.case_id,
                "document_id": self.document_id or None, "outcome": self.outcome,
                "country": self.country, "kind": self.kind,
                "kinds": list(self.kinds or []), "route": self.route, "feed": self.feed,
                "source_url": self.source_url, "final_url": self.final_url,
                "sha256": self.sha256, "original_sha256": self.original_sha256,
                "size_bytes": self.size_bytes, "filed_as": self.filed_as,
                "terms_url": self.terms_url, "terms_text": self.terms_text,
                "terms_sha256": self.terms_sha256, "terms_verdict": self.terms_verdict,
                "terms_read_at": iso(self.terms_read_at),
                "robots_url": self.robots_url, "robots_text": self.robots_text,
                "robots_sha256": self.robots_sha256, "robots_status": self.robots_status,
                "policy_text": self.policy_text, "checks": dict(self.checks or {}),
                "clearance": self.clearance, "publisher_host": self.publisher_host,
                "licence_notes": list(self.licence_notes or []),
                "fetched_at": iso(self.fetched_at)}


class BarrierRecord(Base):
    """A barrier that stopped an entity (spec §5): where it was met, what it
    was, when, and in which lookup.

    Kept beyond the lookup because the refusal outlives it. While the review
    item the barrier opened (`review_item_id`) is OPEN, no later lookup
    contacts `host` or `site_host` at all — kept for one lookup only, the
    analyst pressing the button again sent the same requests to the site that
    had just refused them, which is a retry by another name. Once a reviewer
    decides the item, automated fetching may resume, and a barrier met again is
    a new record on a new item. Either host is matched on its registrable
    domain too, so www.<domain> and <domain> are one site that refused us.

    A barrier met with no site — GLEIF, a feed, the market-lookup vendor —
    opens no item, so nothing a reviewer decides could ever lift it. It is kept
    for a COOL-DOWN instead (`cool_until`): until then nothing is sent to that
    host's domain, for any entity. Forgotten at once, the next lookup asked the
    feed that had just rate-limited us again straight away; kept until a person
    lifted it, a feed's one 429 would end automation for every entity in its
    country. None on a record that has an item, whose end is the decision.

    `host` is where the barrier was met (a redirect target or a CDN's
    robots.txt as well as the site itself); `site_host` is the site the visit
    was to, the review item's host. Both as the fetcher contacts them."""

    __tablename__ = "barrier_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    host: Mapped[str] = mapped_column(String(253), default="", index=True)
    site_host: Mapped[str] = mapped_column(String(253), default="", index=True)
    kind: Mapped[str] = mapped_column(String(16))
    reason_code: Mapped[str] = mapped_column(String(32))
    url: Mapped[str] = mapped_column(String(2048), default="")
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    lookup_id: Mapped[str] = mapped_column(String(36), index=True)
    case_id: Mapped[str] = mapped_column(String(36), default="")
    entity_key: Mapped[str] = mapped_column(String(160), default="")
    review_item_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    met_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    cool_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # What the cool-down was set from, for the reason an analyst reads: the
    # host's own Retry-After, or the default for the barrier's kind.
    cool_basis: Mapped[str | None] = mapped_column(String(80), nullable=True)

    def to_dict(self) -> dict:
        return {"id": self.id, "host": self.host, "site_host": self.site_host, "kind": self.kind,
                "reason_code": self.reason_code, "url": self.url, "status": self.status,
                "detail": self.detail, "lookup_id": self.lookup_id, "case_id": self.case_id,
                "entity_key": self.entity_key, "review_item_id": self.review_item_id,
                "met_at": iso(self.met_at), "cool_until": iso(self.cool_until),
                "cool_basis": self.cool_basis}


class CountryStat(Base):
    """How lookups in one country ended (spec §6 layer 3): the numbers that
    make, or do not make, the case for a licence or an at-source feed.

    Counters incremented as each lookup finishes rather than a count over the
    lookups table, so the figures survive whatever retention a bank later
    applies to lookups, and so reading them never scans a table that names
    the companies (business_admin reads these and must not read those)."""

    __tablename__ = "country_stats"

    iso2: Mapped[str] = mapped_column(String(2), primary_key=True)
    lookups: Mapped[int] = mapped_column(Integer, default=0)
    automated: Mapped[int] = mapped_column(Integer, default=0)
    partial: Mapped[int] = mapped_column(Integer, default=0)
    fallback: Mapped[int] = mapped_column(Integer, default=0)
    blocked: Mapped[int] = mapped_column(Integer, default=0)
    # Fallback ITEMS, one per kind handed to a person: the pile itself, which a
    # lookup-level count understates tenfold when a lookup asks for every kind.
    fallback_items: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class IndustryLookup(Base):
    """One case's request for its industry's reports (rulings R3-R5).

    `filed` and `skipped` are what the lookup did, in the contract's shapes:
    every report it filed into the case, from the library or fetched, and every
    candidate it did not file, with why and the receipt where a download
    happened. `from_library` counts the reports filed without a request to
    anyone; `fetched`, every report file downloaded on this lookup — filed,
    held, refused or not confirmed alike (round 5: counted only for a report
    filed, a lookup that downloaded a report and held it said it fetched
    nothing from the web)."""

    __tablename__ = "industry_lookups"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    # The case's creator, copied at request time: scoped as entity lookups are.
    case_owner: Mapped[str] = mapped_column(String(64), index=True, default="")
    industry_code: Mapped[str] = mapped_column(String(64), index=True)
    industry_name: Mapped[str] = mapped_column(String(200), default="")
    # The ISO code the lookup is gated on (R4); "" when none could be found.
    country: Mapped[str] = mapped_column(String(2), default="")
    requested_by: Mapped[str] = mapped_column(String(64))
    request: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    clearance: Mapped[str | None] = mapped_column(String(16), nullable=True)
    from_library: Mapped[int] = mapped_column(Integer, default=0)
    fetched: Mapped[int] = mapped_column(Integer, default=0)
    filed: Mapped[list] = mapped_column(JSON, default=list)
    skipped: Mapped[list] = mapped_column(JSON, default=list)
    notes: Mapped[list] = mapped_column(JSON, default=list)
    # The library entries this lookup held for an analyst's review, each once:
    # neither filed nor skipped, and none of them in the case. None on a row
    # written before the column existed.
    held: Mapped[list | None] = mapped_column(JSON, nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def is_global(self) -> bool:
        """Asked for global reports alone ("Global"): gated on `country`, the
        case's first country of exposure, and filed only global reports."""
        return (self.request or {}).get("scope") == "global"

    def to_dict(self) -> dict:
        return {"id": self.id, "case_id": self.case_id, "industry_code": self.industry_code,
                "industry_name": self.industry_name,
                # what was asked for, "global" or the ISO code; `gate_country`
                # is the country the lookup was gated on (R4), which for a
                # global lookup is the case's first country of exposure
                "country": "global" if self.is_global else self.country,
                "gate_country": self.country,
                "requested_by": self.requested_by, "created_at": iso(self.created_at),
                "finished_at": iso(self.finished_at), "status": self.status,
                "clearance": self.clearance, "from_library": int(self.from_library or 0),
                "fetched": int(self.fetched or 0), "filed": list(self.filed or []),
                "skipped": list(self.skipped or []), "notes": list(self.notes or []),
                "held": list(self.held or []), "stopped_by_switch": stopped_by_switch(self.notes)}


class LibraryEntry(Base):
    """One industry report, held once for every case of its industry (R3).

    The report's scope is `countries`, the markets its title and opening name
    (one to three ISO codes), and `country` is "" for a GLOBAL report — one
    that names none, names four or more, or says global or world in its
    title — else the first of them. A row written before `countries` existed
    has it None and its one `country`. `status` is one of LIBRARY_STATUSES,
    and only an "active" entry is filed into a new case: "stale" when past the
    published industry_report document validity rule (ADR-0041), or past
    `retrieval_industry_max_age_years` where none is published, and active
    again when a longer rule makes it valid (held instead where nothing shows
    its free release), "superseded" when a newer edition — or a same-year
    reissue — from the same publisher with the same title stem arrived
    (`superseded_by`), "retired" when a reviewer took it out (`note`,
    `retired_by`), "withdrawn" when a later lookup met a paywall for it
    (`note`), "held" when a lookup found no positive evidence that the
    publisher releases it free, or a doubt short of a wall (`held_reason`,
    `held_detail`, and the lookup and case that held it). A
    held entry is filed into no case and supersedes nothing until a reviewer
    approves it (`approved_by`), when it is "active"; retired, its bytes go.
    A held entry retired is a reviewer's REJECTION (`rejected`): its bytes,
    by sha256 and by address, are filed and held by no lookup of any
    industry again."""

    __tablename__ = "library_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    industry_code: Mapped[str] = mapped_column(String(64), index=True)
    country: Mapped[str] = mapped_column(String(2), default="", index=True)
    countries: Mapped[list | None] = mapped_column(JSON, nullable=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    # The title with its years and numbers removed: what tells a newer edition
    # of one report from another report by the same publisher.
    title_stem: Mapped[str] = mapped_column(String(300), default="", index=True)
    # EVERY title stem the report is known by (K-H4): its title line's, its
    # other cover lines', its file's own /Title, its addresses'. A withdrawal
    # checks a wall against all of them. None on an entry an earlier build
    # wrote, which is then known by its title stem and its addresses' stems.
    stems: Mapped[list | None] = mapped_column(JSON, nullable=True)
    publisher_host: Mapped[str] = mapped_column(String(253), default="", index=True)
    source_url: Mapped[str] = mapped_column(String(2048), default="")
    final_url: Mapped[str] = mapped_column(String(2048), default="")
    # The landing page the report was found through, "" when the search linked
    # the file itself: a later search that finds the same page is answered by
    # the library without asking the publisher, unless the analyst refreshes.
    page_url: Mapped[str] = mapped_column(String(2048), default="")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    filename: Mapped[str] = mapped_column(String(160), default="")
    content_type: Mapped[str] = mapped_column(String(128), default="application/pdf")
    period_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # When in its year it was published, as far as the report says: "2026-10-01"
    # from the file's own creation date, "2026-10" from its publication line,
    # "" when it says only the year. What orders a same-year reissue.
    published_on: Mapped[str] = mapped_column(String(10), default="")
    pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    licence_notes: Mapped[list] = mapped_column(JSON, default=list)
    receipt_id: Mapped[str] = mapped_column(String(36), default="")
    lookup_id: Mapped[str] = mapped_column(String(36), default="")
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    superseded_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    retired_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Why it was held (one of HELD_REASONS), the receipt's free_release detail,
    # and the lookup and case that held it; who approved it, and when. Kept
    # once it is approved or withdrawn, for the record; served while held.
    held_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    held_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    held_case_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    held_lookup_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The status it had when a reviewer retired it (round 5): "held" is the
    # reviewer's rejection, which no lookup of any industry files or holds
    # again. None on an entry retired before the column existed (`rejected`).
    retired_from: Mapped[str | None] = mapped_column(String(16), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    @property
    def rejected(self) -> bool:
        """Retired while it was held: a reviewer's rejection (round 5). On an
        entry retired before `retired_from` was kept, a held reason never
        answered by an approval says so — the retire route is the only way
        out of "held" that keeps no approval."""
        if self.status != "retired":
            return False
        if self.retired_from is not None:
            return self.retired_from == "held"
        return bool(self.held_reason) and not self.approved_by

    def to_dict(self, cases_filed: int = 0, has_file: bool | None = None,
                bytes_refused: bool | None = None) -> dict:
        """`has_file`: whether the library still keeps the entry's bytes, as
        the route that serves the dict found them (None, not looked: False).
        `bytes_deleted`: a rejected entry whose held copy is gone — told
        apart from one whose bytes another entry still rests on.
        `bytes_refused`: whether a stored wall records the entry's bytes,
        whatever its time (`industry.walled_bytes`), as the route found them
        (None, not looked: False). Such bytes are refused for good: never
        filed, opened or approved. Told only `has_file` false, a held entry
        of them read as one whose file was missing, and was offered an
        approval that is refused every time."""
        held = ({"reason": self.held_reason or "", "detail": self.held_detail or "",
                 "case_id": self.held_case_id or None, "lookup_id": self.held_lookup_id or None}
                if self.status == "held" else None)
        return {"id": self.id, "industry_code": self.industry_code, "country": self.country,
                "countries": self.scope_countries, "title": self.title,
                "publisher_host": self.publisher_host,
                "source_url": self.source_url, "sha256": self.sha256,
                "size_bytes": self.size_bytes, "period": self.period,
                "pages": self.pages, "licence_notes": list(self.licence_notes or []),
                "receipt_id": self.receipt_id or None, "status": self.status,
                "superseded_by": self.superseded_by, "fetched_at": iso(self.fetched_at),
                "cases_filed": int(cases_filed), "note": self.note, "held": held,
                "approved_by": self.approved_by or None, "approved_at": iso(self.approved_at),
                "has_file": bool(has_file),
                "bytes_deleted": self.rejected and has_file is False,
                "bytes_refused": bool(bytes_refused)}

    @property
    def period(self) -> str:
        """The report's period as a label, as it is tagged on the case's copy."""
        return str(self.period_year) if self.period_year else ""

    @property
    def scope_countries(self) -> list[str]:
        """The markets the report is scoped to; [] for a global report."""
        if not self.country:
            return []
        return list(self.countries or []) or [self.country]

    def covers(self, iso: str, *, global_only: bool = False) -> bool:
        """Is this report filed into a case looking for `iso`'s reports? A
        global report is filed into every case; a country's only into that
        country's; a global lookup is filed global reports only."""
        if not self.country:
            return True
        return not global_only and bool(iso) and iso in self.scope_countries


class PaywallRecord(Base):
    """A paywall an industry lookup met in front of a report (ruling R1 check
    4): on a page that sells it, a page answering a request for its file, an
    HTTP 402, or a licensed-copy marker on the report's own first pages.

    Read by industry lookups only. NOT a barrier record: a paywall is a
    judgement on wording about one report, and written as a login barrier an
    industry visit to a company's shop page kept that company's own entity
    lookup off its site for a day. It covers only the reports that page SELLS,
    on the publisher's registrable domain `site_key`: `urls`, the addresses
    walled themselves (the page, a file request it answered); `stems`, the
    page's own title and heading, which name the report it sells; `sold`, the
    one report file it links when it links only one, a host's root's
    included, whatever the years; `files`, every report file it links, which
    holds (never refuses) a report linked among two or more on a page that is
    not the root; `years`, the years its title or heading
    names, and `period`, the one plain year among them, outside which a
    report it covers by name alone is not covered (a sold 2026 edition does
    not wall the free 2025 one); and for a licensed copy, `sha256`, its own
    bytes and nothing else. Read more widely, a shop on a host's root
    refused and withdrew the free reports the root linked. `refused_sha256`,
    the bytes a lookup downloaded and refused under this wall, whatever its
    kind (round 5): a report is its bytes, so the same file at any other
    address is covered too. Kept until
    `until` (one terms re-read window): the wording is read again as a
    publisher's terms are."""

    __tablename__ = "industry_paywalls"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    site_key: Mapped[str] = mapped_column(String(253), index=True)
    url: Mapped[str] = mapped_column(String(2048), default="")
    quote: Mapped[str] = mapped_column(String(200), default="")
    urls: Mapped[list] = mapped_column(JSON, default=list)
    stems: Mapped[list] = mapped_column(JSON, default=list)
    # None on a row an earlier build wrote: no file sold alone, every period
    sold: Mapped[list | None] = mapped_column(JSON, nullable=True)
    years: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # The ONE plain year the page's title or heading names, the only year a
    # wall is narrowed by, and then for the reports it names alone, never the
    # file it sells. None — a range, a horizon, a forecast, no year, or a row
    # written before this column — covers every period, which fails closed.
    period: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # EVERY report file the page links (round 4, rule (c)): a selling page
    # that is not the host's root and links a report's exact address among
    # two or more files holds that report for an analyst. None on a row an
    # earlier build wrote, which then holds nothing by this rule.
    files: Mapped[list | None] = mapped_column(JSON, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # EVERY sha256 a lookup refused under this wall (round 5, N-M6), of any
    # kind: covered by its bytes wherever they are, a file refused at one
    # address stayed active at another, and was approvable. None on a row
    # written before the column existed, which then covers no bytes so.
    refused_sha256: Mapped[list | None] = mapped_column(JSON, nullable=True)
    lookup_id: Mapped[str] = mapped_column(String(36), default="")
    met_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {"id": self.id, "site_key": self.site_key, "url": self.url, "quote": self.quote,
                "urls": list(self.urls or []), "stems": list(self.stems or []),
                "sold": list(self.sold or []), "years": list(self.years or []),
                "period": self.period, "files": list(self.files or []),
                "sha256": self.sha256 or "",
                "refused_sha256": list(self.refused_sha256 or []),
                "lookup_id": self.lookup_id, "met_at": iso(self.met_at),
                "until": iso(self.until)}


class LibraryLink(Base):
    """One filing of a library entry into one case (R3): (entry, case_id,
    document_id, filed_at). The sha256 is copied so "does this case already hold
    these bytes" is one query, and the case owner so a receipt reached through
    the link is scoped as the case is."""

    __tablename__ = "library_links"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    entry_id: Mapped[str] = mapped_column(String(36), index=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    case_owner: Mapped[str] = mapped_column(String(64), index=True, default="")
    document_id: Mapped[str] = mapped_column(String(36), index=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    lookup_id: Mapped[str] = mapped_column(String(36), default="")
    filed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict:
        return {"id": self.id, "entry_id": self.entry_id, "case_id": self.case_id,
                "document_id": self.document_id, "lookup_id": self.lookup_id,
                "filed_at": iso(self.filed_at)}
