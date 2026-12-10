"""document service — cases, VAF document intake, tags, completeness
(FR-C01..C07, contracts.md §3).

Binaries and text extracts live on disk (blob-store stand-in), never in the
DB (NFR-03). Cross-service calls (tagging classify, master-config resolve) go
through the gateway and are wrapped in small module-level functions so tests
can monkeypatch them.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, File, Form, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy import func, inspect, or_, select, text
from sqlalchemy.orm import Session

from cam.common import audit
from cam.common import validity as V
from cam.common.app_factory import create_app
from cam.common.config import get_settings
from cam.common.db import (drop_columns, ensure_columns, iso, make_engine,
                           make_session_factory, utcnow)
from cam.common.errors import ApiError
from cam.common.http import gateway_client, gateway_headers, raise_for_error
from cam.common.rbac import is_own_scoped
from cam.common.security import Principal, make_auth_dependencies

from cam.common.retention import install_periodic_sweep

from . import azure_search, embedding, resolver, retention, retrieval, storage, vaf
from .models import (Base, Case, Document, DocumentChunk, DocumentTag, PARTY_BORROWER,
                     PARTY_GUARANTOR, PARTY_INSURER, PARTY_KINDS, Party)

settings = get_settings("document")
log = logging.getLogger("cam.document")
engine = make_engine(settings.resolved_db_url())
SessionLocal = make_session_factory(engine)
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

app = create_app(settings, "CAM document service")
# Data retention: periodically purge cases (and their documents/blobs/extracts)
# past the retention window. No-op unless CAM_RETENTION_ENABLED (NFR-08).
install_periodic_sweep(app, settings, lambda: retention.sweep(settings, SessionLocal),
                       name="document")


def _adopt_retired_primary_country() -> None:
    """Move a legacy primary country into `exposure_countries` before it is dropped.

    Only relevant on a database created before the country field became a list:
    there `booking_country` was the sole store, and the list column that
    `ensure_columns` has just added is NULL. One statement, guarded on the list
    being empty, so a row that already states its countries is never touched and
    re-running this is a no-op.

    Raw SQL rather than the ORM, because the model deliberately no longer maps the
    column being read.
    """
    inspector = inspect(engine)
    if "cases" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("cases")}
    if not {"booking_country", "exposure_countries"} <= columns:
        return  # already migrated, or a fresh database that never had the column
    try:
        with engine.begin() as conn:
            adopted = conn.execute(text(
                "UPDATE cases SET exposure_countries = '[\"' || booking_country || '\"]' "
                "WHERE booking_country IS NOT NULL AND booking_country <> '' "
                "AND (exposure_countries IS NULL OR exposure_countries IN ('', '[]', 'null'))"
            )).rowcount
    except Exception:  # pragma: no cover - refused by the engine
        log.exception("could not adopt the retired primary country into "
                      "exposure_countries; NOT dropping the column")
        raise
    if adopted:
        log.info("schema: adopted the retired primary country into "
                 "exposure_countries on %d case(s)", adopted)


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(engine)
    # additive columns for databases created before the transaction-level inputs
    # and per-borrower document attribution existed (create_all never alters)
    ensure_columns(engine, "cases", {"exposure_countries": "JSON",
                                     "group_proposal": "BOOLEAN",
                                     "products": "JSON",
                                     "structured_transaction": "BOOLEAN",
                                     "has_guarantor": "BOOLEAN",
                                     "has_insurance": "BOOLEAN",
                                     "guarantor_count": "INTEGER",
                                     "insurer_count": "INTEGER",
                                     "repayment_support_dependent": "BOOLEAN",
                                     "review_type": "VARCHAR(32)",
                                     "legal_hold": "BOOLEAN",
                                     "legal_hold_reason": "TEXT",
                                     "legal_hold_by": "VARCHAR(64)",
                                     "legal_hold_at": "TIMESTAMP"})
    # RETIRED: the derived primary country. Two steps, in this order, and the
    # order is the whole point.
    #
    # Left in place the column stays NOT NULL with no server default, so every
    # case insert fails on a database created before the field was removed —
    # while a fresh test database passes, which is exactly how this shipped once
    # already. So it has to go.
    #
    # But on a database old enough to predate `exposure_countries`, that column
    # was the ONLY place the transaction's country of exposure was stored, and
    # `ensure_columns` above adds the list as NULL. Dropping without reading it
    # first would destroy a governed credit fact — silently, and with no way back.
    _adopt_retired_primary_country()
    drop_columns(engine, "cases", ["booking_country"])
    # `page_map` on a document uploaded before page citation existed is NULL,
    # which reads as "this format has no pages" — so its sections cite the whole
    # document, exactly as they did before, rather than failing to export.
    ensure_columns(engine, "documents", {"borrower_id": "VARCHAR(36)",
                                         "page_map": "JSON",
                                         # whether the party was inferred, not chosen
                                         "party_inferred": "BOOLEAN",
                                         # what the extract records about itself
                                         # (D-19); the listing fills in old rows
                                         "text_chars": "INTEGER",
                                         "extract_cuts": "JSON",
                                         "empty_pages": "JSON",
                                         "extract_sha256": "VARCHAR(64)",
                                         "no_text_reason": "VARCHAR(32)"})
    # parties of three kinds share the (historically named) borrowers table; a
    # row written before this column existed is a borrower
    ensure_columns(engine, "borrowers", {"kind": "VARCHAR(16)",
                                        "industry_code": "VARCHAR(64)",
                                        "customer_ref": "VARCHAR(64)"})


def fetch_resolved_template(template_key: str) -> dict:
    """GET /api/masters/resolve/template/{key} via the gateway (monkeypatched
    in tests). Upstream errors (404/not_published) propagate to the caller."""
    with gateway_client(settings, timeout=15.0) as client:
        resp = client.get(f"/api/masters/resolve/template/{template_key}",
                          headers=gateway_headers(settings))
        raise_for_error(resp, "resolve template")
        return resp.json()


def fetch_industry_codes() -> set[str]:
    """Published industry codes of both levels (a sub-industry's and its
    industry's), for validating a transaction's or a party's stated industry.

    Fails OPEN to an empty set — masters unreachable, or the taxonomy not yet
    defined, must not block intake. An empty set means "not enforced", the same
    warm-up rule the code-list checks below follow.
    """
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.get("/api/masters/published/industries",
                              headers=gateway_headers(settings))
        if resp.status_code >= 400:
            return set()
        # either level (D-24): a sub-industry, or its industry when none is chosen
        rows = resp.json() or []
        return ({i.get("industry_code") for i in rows if i.get("industry_code")}
                | {i.get("sector_code") for i in rows if i.get("sector_code")})
    except Exception:  # pragma: no cover - network failure path (fail-open)
        return set()


def fetch_codelist(key: str) -> dict[str, str]:
    """A published code list as {code: parent_code}, for validating intake.

    Returns the parent as well as the code because a DEPENDENT list carries the
    relationship the check needs: `product` is a child of `segment`, so a product
    is only offerable under the segment its entry names.

    Fails OPEN to an empty mapping on the same rule as the industry taxonomy:
    masters unreachable, or the list not yet published, must not block intake.
    """
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.get(f"/api/masters/published/codelist/{key}",
                              headers=gateway_headers(settings))
        if resp.status_code >= 400:
            return {}
        entries = (resp.json() or {}).get("entries") or []
        return {e["code"]: (e.get("parent_code") or "")
                for e in entries if e.get("code")}
    except Exception:  # pragma: no cover - network failure path (fail-open)
        return {}


def _known(field: str, value: str, codes: dict[str, str], list_key: str) -> None:
    """Refuse a code the bank has not published.

    Intake is the only place these can be caught. Downstream, an unknown value
    does not fail — it resolves to nothing: an unpublished segment matches no CAM
    template, an unknown exposure country applies no country credit policy, and
    the memo is drafted as though the bank had no rule for either. That is a
    silent wrong answer on a credit file, which is worse than a 422 at intake.
    """
    if not value or not codes:                 # nothing stated, or not enforced yet
        return
    if value not in codes:
        raise ApiError.validation(
            f"{field}: '{value}' is not in the published '{list_key}' code list")


def fetch_doctype_constraints(doctype_code: str) -> dict | None:
    """file_constraints of a published doctype, via master-config (fail-open:
    a masters outage or an unconstrained doctype yields None -> no enforcement)."""
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.get("/api/masters/published/doctypes",
                              headers=gateway_headers(settings))
        if resp.status_code >= 400:
            return None
        for dt in resp.json() or []:
            if dt.get("code") == doctype_code:
                return dt.get("file_constraints") or None
    except Exception:  # pragma: no cover - network failure path (fail-open)
        return None
    return None


def _enforce_file_constraints(db: Session, doc: Document, doctype_code: str,
                              *, exclude_tag_id: str | None = None) -> None:
    """FR-C02: enforce a doctype's file_constraints (formats/max_mb/max_count)
    when it is assigned — the point at which the doctype is finally known (it is
    unknown at upload). Fail-open when no constraints are configured/reachable."""
    fc = fetch_doctype_constraints(doctype_code)
    if not fc:
        return
    formats = [f.lstrip(".").lower() for f in (fc.get("formats") or [])]
    if formats:
        ext = Path(doc.filename).suffix.lstrip(".").lower()
        if ext not in formats:
            raise ApiError.validation(
                f"'{doc.filename}' is a .{ext} file, but doctype '{doctype_code}' "
                f"accepts only: {', '.join(sorted(formats))}")
    max_mb = fc.get("max_mb")
    if max_mb and doc.size_bytes and doc.size_bytes > int(max_mb) * 1024 * 1024:
        raise ApiError.validation(
            f"'{doc.filename}' exceeds doctype '{doctype_code}' size limit of {max_mb} MB")
    max_count = fc.get("max_count")
    if max_count:
        q = (select(func.count()).select_from(DocumentTag)
             .join(Document, DocumentTag.document_id == Document.id)
             .where(Document.case_id == doc.case_id, DocumentTag.doctype_code == doctype_code))
        if exclude_tag_id:
            q = q.where(DocumentTag.id != exclude_tag_id)
        if (db.scalar(q) or 0) >= int(max_count):
            raise ApiError.validation(
                f"doctype '{doctype_code}' allows at most {max_count} document(s) per case "
                f"(this case already has that many)")


# ---------------------------------------------------------------- scoping

def _scoped_case(db: Session, case_id: str, principal: Principal) -> Case:
    """404 for unknown case; 403 when an own-scoped analyst hits someone
    else's case; reviewers/auditors/services see all."""
    case = db.get(Case, case_id)
    if not case:
        raise ApiError.not_found("case")
    if (not principal.is_service and is_own_scoped(principal.roles)
            and case.created_by != principal.username):
        raise ApiError.forbidden("analysts can only access their own cases")
    return case


def _scoped_document(db: Session, document_id: str, principal: Principal) -> Document:
    doc = db.get(Document, document_id)
    if not doc:
        raise ApiError.not_found("document")
    _scoped_case(db, doc.case_id, principal)
    return doc


# ------------------------------------------------------------------ cases

# Fields this endpoint used to accept and no longer does. Pydantic ignores
# unknown keys, so a caller written against the previous release would otherwise
# get a 201 with its declared country silently discarded — indistinguishable from
# stating no country, which is also valid, so nothing would surface the loss. The
# transaction would then resolve NO country credit policy and every prompt would
# be told "none stated". A 4xx naming the replacement is the only honest answer.
RETIRED_CASE_FIELDS = {
    "booking_country": "the transaction's countries of exposure are stated as "
                       "'exposure_countries', a list with the primary first",
}

# The one caller that sends a retired field is a browser running an OLD SPA bundle
# against a current API — `frontend/dist` is gitignored and nothing rebuilt it, so
# the page still posts the field this release removed. Refusing is right; refusing
# without saying THAT is not, because the operator sees a form that will not submit
# and no path from the message to the cause. Reported from the UI exactly so.
STALE_CLIENT_HINT = ("this usually means the browser is running a previously built "
                     "SPA bundle against a newer API — rebuild the front end "
                     "(cd frontend && npm install && npm run build) and reload")


class CaseCreate(BaseModel):
    """Transaction intake. ``borrower_name`` is the primary borrower;
    ``borrowers`` adds the further entities of a group proposal (the primary is
    always included, so a single-borrower transaction can omit it)."""

    @model_validator(mode="before")
    @classmethod
    def _refuse_retired_fields(cls, data):
        if not isinstance(data, dict):
            return data
        sent = [f for f in RETIRED_CASE_FIELDS if f in data]
        if sent:
            raise ValueError(
                "; ".join(f"'{f}' is no longer accepted — {RETIRED_CASE_FIELDS[f]}"
                          for f in sent)
                + f". {STALE_CLIENT_HINT}")
        return data

    borrower_name: str
    segment: str
    relationship: str
    # The kind of application: `review_type` code list. Optional so a caller
    # written before it existed keeps working; the prompts that branch on it
    # then read an empty value, which is what they read before.
    review_type: str = ""
    industry_code: str
    # WHERE THE TRANSACTION IS EXPOSED — one field, up to MAX_EXPOSURE_COUNTRIES.
    exposure_countries: list[str] = []
    # Single-country shorthand, retained so a caller written before the field
    # became a list keeps working; it seeds `exposure_countries` when that is
    # empty and is otherwise ignored. There is no second country input.
    group_proposal: bool = False
    products: list[str] = []
    borrowers: list[str] = []
    # structure and third-party support (FR-C01a)
    structured_transaction: bool = False
    has_guarantor: bool = False
    guarantor_count: int = 0
    guarantors: list[str] = []
    has_insurance: bool = False
    insurer_count: int = 0
    insurers: list[str] = []
    repayment_support_dependent: bool = False
    # WHAT EACH NAMED PARTY DOES, keyed by the party's name: {name: industry_code}.
    # A map rather than parallel arrays because names are already unique across the
    # transaction (documents are segregated by matching them), and because it stays
    # additive — a caller that states no party industries behaves exactly as before,
    # with every party assessed under the transaction's own industry.
    party_industries: dict[str, str] = {}
    # THE BANK'S CUSTOMER IDENTIFIER of each named party, keyed by its name, as
    # `party_industries` is: {name: customer_ref}. Optional; a party with none is
    # told from others by its name (ADR-0050).
    party_refs: dict[str, str] = {}


#: A customer identifier as banks write them: letters, digits and the separators
#: `-`, `/`, `.` and space, at most 64 characters.
_CUSTOMER_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ./\-]{0,63}")


def _customer_ref(value: str | None) -> str:
    """A party's customer identifier, trimmed, or a validation error."""
    ref = " ".join((value or "").split())
    if ref and not _CUSTOMER_REF.fullmatch(ref):
        raise ApiError.validation("customer_ref must be at most 64 letters, digits, spaces, "
                                  "dots, dashes or slashes")
    return ref


def _support_parties(flag: bool, count: int, names: list[str], noun: str) -> tuple[int, list[str]]:
    """Validate one support leg (guarantors or insurers) and return (count, names).

    The declared count and the named parties are allowed to differ — an analyst
    may know there are three guarantors and be able to name two — but only in one
    direction. Naming MORE parties than were declared is not incomplete
    information, it is a contradiction, so it is rejected rather than silently
    raising the count.
    """
    cleaned = [n.strip() for n in names if n.strip()]
    if len(set(cleaned)) != len(cleaned):
        raise ApiError.validation(f"{noun} names must be unique")
    if not flag:
        if cleaned or count:
            raise ApiError.validation(
                f"{noun}s were supplied but the transaction is not marked as having a {noun}")
        return 0, []
    declared = int(count or 0) or len(cleaned)
    if declared < 1:
        raise ApiError.validation(f"a transaction with a {noun} needs at least one {noun}")
    if len(cleaned) > declared:
        raise ApiError.validation(
            f"{len(cleaned)} {noun}s were named but only {declared} declared")
    return declared, cleaned


# How many countries of risk a memo can carry. Three is the bank's own limit on
# the intake form; the server enforces it too, because a cap the client owns is
# not a cap.
MAX_EXPOSURE_COUNTRIES = 3


def _exposure_countries(codes: list[str]) -> list[str]:
    """Clean and cap the transaction's countries of exposure.

    This is the ONLY country input the platform has. There is no primary field,
    derived or entered: the first entry is the primary because the analyst put it
    first, and nothing else stores it separately, so there is nothing for it to
    disagree with.

    Order is preserved and duplicates dropped rather than rejected: picking the
    same country twice is a slip, not a contradiction, and there is one obvious
    correct reading of it. Exceeding the cap IS rejected — silently dropping the
    fourth country would lose a declared credit fact.
    """
    def _split(values: list[str]) -> list[str]:
        """One code per entry, whatever the caller sent.

        A comma inside a single entry defeated the cap outright:
        `["in,sg,ae,gb"]` was one entry, so the length check passed — and the
        checklist resolver joins the list with commas and splits on them, so all
        four countries then applied while `{{exposure_countries}}` printed
        `IN,SG,AE,GB` as if it were one code. Splitting here is the only place that
        can see the difference between one code and four.
        """
        out: list[str] = []
        for value in values or []:
            for part in str(value).replace(";", ",").split(","):
                # \s covers the zero-width joiners a paste can carry, which
                # otherwise made two spellings of one country look like two
                # countries to the de-duplication below
                code = re.sub(r"[\s\u200b-\u200f\ufeff]+", "", part).lower()
                if code:
                    out.append(code)
        return out

    cleaned = list(dict.fromkeys(_split(codes)))
    if len(cleaned) > MAX_EXPOSURE_COUNTRIES:
        raise ApiError.validation(
            f"at most {MAX_EXPOSURE_COUNTRIES} exposure countries may be stated "
            f"({len(cleaned)} given)")
    return cleaned


def _party_industries(body: "CaseCreate", borrowers: list[str], guarantors: list[str],
                      insurers: list[str]) -> dict[str, str]:
    """Validate ``party_industries`` and return it cleaned.

    Two rejections, both because the alternative is a silent wrong answer:
    naming a party that is not on the transaction (a typo that would leave the
    real party on the transaction's industry), and an industry outside the
    published taxonomy (which would resolve to no KPI set and no variant).
    """
    stated = {k.strip(): (v or "").strip()
              for k, v in (body.party_industries or {}).items() if k and k.strip()}
    if not stated:
        return {}
    known_parties = set(borrowers) | set(guarantors) | set(insurers)
    unknown = sorted(name for name in stated if name not in known_parties)
    if unknown:
        raise ApiError.validation(
            "party_industries names a party that is not on this transaction: "
            + ", ".join(f"'{n}'" for n in unknown))
    codes = fetch_industry_codes()
    if codes:
        bad = sorted({code for code in stated.values() if code and code not in codes})
        if bad:
            raise ApiError.validation(
                "party_industries: unknown industry code(s) " + ", ".join(f"'{c}'" for c in bad))
    return {name: code for name, code in stated.items() if code}


def _validate_codes(body: "CaseCreate", exposure: list[str]) -> None:
    """Every code the transaction states must be one the bank has published.

    This was missing entirely: the API accepted any string for segment,
    relationship, industry, product and exposure country, and only the front end
    constrained them — so the UI was the control, and the UI is not the boundary.

    Each list is fetched separately and each check is skipped when its list comes
    back empty, so publishing the taxonomy in stages never blocks intake and a
    masters outage degrades to today's behaviour rather than to a closed door.
    """
    segments = fetch_codelist("segment")
    _known("segment", body.segment, segments, "segment")
    _known("relationship", body.relationship,
           fetch_codelist("relationship"), "relationship")
    if body.review_type:
        _known("review_type", body.review_type,
               fetch_codelist("review_type"), "review_type")
    countries = fetch_codelist("exposure_country")
    for code in exposure:
        _known("exposure_countries", code, countries, "exposure_country")

    codes = fetch_industry_codes()
    if codes and body.industry_code and body.industry_code not in codes:
        # the transaction's own industry, on the same rule already applied to each
        # party's — validating the parties but not the transaction they hang off
        # was an inconsistency, not a narrower scope
        raise ApiError.validation(
            f"industry_code: '{body.industry_code}' is not a published industry")

    products = fetch_codelist("product")
    for code in body.products:
        _known("products", code, products, "product")
    # `product` is a CHILD of `segment`, so membership is not enough: a product
    # whose entry names a different segment is one the bank does not offer on this
    # transaction, and the dependent dropdown already refuses it. An entry with no
    # parent is valid under every segment.
    if products and segments and body.segment:
        wrong = sorted(c for c in body.products
                       if products.get(c) and products[c] != body.segment)
        if wrong:
            raise ApiError.validation(
                "products: " + ", ".join(f"'{c}'" for c in wrong)
                + f" {'is' if len(wrong) == 1 else 'are'} not offered under the "
                f"'{body.segment}' segment")


@app.post("/api/cases", status_code=201)
def create_case(body: CaseCreate, principal: Principal = Depends(require("case:create"))):
    if not body.borrower_name.strip():
        raise ApiError.validation("borrower_name must not be empty")
    extra = [n.strip() for n in body.borrowers if n.strip() and n.strip() != body.borrower_name.strip()]
    if body.group_proposal and not extra:
        raise ApiError.validation("a group proposal needs at least one further borrower "
                                  "beyond the primary")
    if not body.group_proposal and extra:
        raise ApiError.validation("multiple borrowers require group_proposal=true")
    if len(set(extra)) != len(extra):
        raise ApiError.validation("borrower names must be unique")
    g_count, guarantors = _support_parties(body.has_guarantor, body.guarantor_count,
                                           body.guarantors, "guarantor")
    i_count, insurers = _support_parties(body.has_insurance, body.insurer_count,
                                         body.insurers, "insurer")
    # repayment cannot be wholly dependent on support that the transaction does
    # not have — this is the flag that changes what the memo tests, so a
    # contradiction here would mis-state the credit
    if body.repayment_support_dependent and not (body.has_guarantor or body.has_insurance):
        raise ApiError.validation("repayment cannot be dependent on a guarantor or insurer "
                                  "when the transaction has neither")
    # Full support dependence is a feature of a STRUCTURED transaction: it is the
    # ring-fence that makes the provider, rather than the obligor, the source of
    # repayment. On an ordinary bilateral facility a guarantee is a secondary
    # mitigant, so the question does not arise.
    if body.repayment_support_dependent and not body.structured_transaction:
        raise ApiError.validation("full dependence on a guarantor or insurer applies only to a "
                                  "structured transaction")
    # Each named party may state its own industry; unnamed ones inherit the
    # transaction's. Validated against the published taxonomy so a typo is
    # refused rather than quietly leaving that party on the transaction's
    # industry — a silent fallback here reads as a deliberate choice downstream.
    industries = _party_industries(body, [body.borrower_name.strip(), *extra],
                                  guarantors, insurers)
    named = {body.borrower_name.strip(), *extra, *guarantors, *insurers}
    unknown = sorted(name for name in body.party_refs if name not in named)
    if unknown:
        raise ApiError.validation(f"party_refs names no party of this transaction: "
                                  f"{', '.join(unknown)}")
    refs = {name: _customer_ref(ref) for name, ref in body.party_refs.items()}
    exposure = _exposure_countries(body.exposure_countries)
    _validate_codes(body, exposure)
    with SessionLocal() as db:
        case = Case(borrower_name=body.borrower_name.strip(), segment=body.segment,
                    relationship=body.relationship, review_type=body.review_type,
                    industry_code=body.industry_code,
                    exposure_countries=exposure,
                    # derived, never separately entered: the primary country of
                    # exposure is the credit-policy master's key dimension
                    group_proposal=bool(body.group_proposal),
                    products=list(dict.fromkeys(body.products)),
                    structured_transaction=bool(body.structured_transaction),
                    has_guarantor=bool(body.has_guarantor),
                    has_insurance=bool(body.has_insurance),
                    guarantor_count=g_count, insurer_count=i_count,
                    repayment_support_dependent=bool(body.repayment_support_dependent),
                    created_by=principal.username)
        # Every named entity is a Party row — obligors, guarantors and insurers
        # alike — so a document can be attributed to any of them uniformly and
        # analysis of one never reads another's numbers.
        case.parties.append(Party(name=case.borrower_name, kind=PARTY_BORROWER,
                                  is_primary=True,
                                  industry_code=industries.get(case.borrower_name, ""),
                                  customer_ref=refs.get(case.borrower_name, "")))
        for name in extra:
            case.parties.append(Party(name=name, kind=PARTY_BORROWER, is_primary=False,
                                      industry_code=industries.get(name, ""),
                                      customer_ref=refs.get(name, "")))
        for name in guarantors:
            case.parties.append(Party(name=name, kind=PARTY_GUARANTOR,
                                      industry_code=industries.get(name, ""),
                                      customer_ref=refs.get(name, "")))
        for name in insurers:
            case.parties.append(Party(name=name, kind=PARTY_INSURER,
                                      industry_code=industries.get(name, ""),
                                      customer_ref=refs.get(name, "")))
        db.add(case)
        db.commit()
        # The borrower's name as the searchable label for this case (ADR-0029).
        # It needs to be on ONE of the case's events for the case to be findable
        # by name — the resolver groups by entity and takes the latest label, and
        # clicking through then reaches the whole history by `case_id`.
        audit.emit(settings, action="case.created", entity_type="case", entity_id=case.id,
                   entity_label=case.borrower_name,
                   principal=principal, case_id=case.id,
                   detail={"borrower_name": case.borrower_name, "segment": case.segment,
                           "relationship": case.relationship,
                           "industry_code": case.industry_code,
                           "exposure_countries": exposure,
                           "group_proposal": case.group_proposal,
                           "products": list(case.products or []),
                           "structured_transaction": case.structured_transaction,
                           "has_guarantor": case.has_guarantor,
                           "guarantor_count": case.guarantor_count,
                           "guarantors": guarantors,
                           "has_insurance": case.has_insurance,
                           "insurer_count": case.insurer_count,
                           "insurers": insurers,
                           "repayment_support_dependent": case.repayment_support_dependent,
                           "parties": [(p.kind, p.name, p.industry_code or "")
                                       for p in case.parties],
                           # only where one was given: an event of a case with none
                           # reads as it always did
                           **({"party_refs": {p.name: p.customer_ref for p in case.parties
                                              if p.customer_ref}}
                              if any(p.customer_ref for p in case.parties) else {})})
        return case.to_dict()


# --------------------------------------------------------------- parties
# Obligors, guarantors and insurers are all parties of the transaction. The
# /borrowers routes remain as the borrower-only view of the same rows.

class PartyCreate(BaseModel):
    name: str
    kind: str = PARTY_BORROWER
    # what this party does; blank inherits the transaction's industry
    industry_code: str = ""
    # the bank's customer identifier; optional (ADR-0050)
    customer_ref: str = ""


def _add_party(db, case: Case, name: str, kind: str, principal: Principal,
               industry_code: str = "", customer_ref: str = "") -> Party:
    if kind not in PARTY_KINDS:
        raise ApiError.validation(f"kind must be one of: {', '.join(PARTY_KINDS)}")
    if not name:
        raise ApiError.validation("name must not be empty")
    industry_code = (industry_code or "").strip()
    if industry_code:
        codes = fetch_industry_codes()
        if codes and industry_code not in codes:
            raise ApiError.validation(f"unknown industry code '{industry_code}'")
    # Case-wide, not per-kind: documents are segregated by matching the party's
    # NAME, so two parties sharing one would be mutually unattributable.
    if any(p.name == name for p in case.parties):
        raise ApiError.conflict(f"'{name}' is already a party to this transaction")
    customer_ref = _customer_ref(customer_ref)
    party = Party(case_id=case.id, name=name, kind=kind, is_primary=False,
                  industry_code=industry_code, customer_ref=customer_ref)
    db.add(party)
    if kind == PARTY_BORROWER:
        case.group_proposal = True  # a second obligor makes this a group proposal
    elif kind == PARTY_GUARANTOR:
        # naming a party asserts it exists, so the declared count is a floor
        case.has_guarantor = True
        case.guarantor_count = max(int(case.guarantor_count or 0),
                                   len(case.parties_of(PARTY_GUARANTOR)) + 1)
    elif kind == PARTY_INSURER:
        case.has_insurance = True
        case.insurer_count = max(int(case.insurer_count or 0),
                                 len(case.parties_of(PARTY_INSURER)) + 1)
    db.commit()
    audit.emit(settings, action="case.party_added", entity_type="case",
               entity_id=case.id, entity_label=case.borrower_name,
               principal=principal, case_id=case.id,
               detail={"party": name, "kind": kind, "industry_code": industry_code,
                       **({"customer_ref": customer_ref} if customer_ref else {})})
    return party


def _remove_party(db, case: Case, party_id: str, principal: Principal,
                  expect_kind: str | None = None) -> None:
    party = next((p for p in case.parties if p.id == party_id), None)
    if not party or (expect_kind and (party.kind or PARTY_BORROWER) != expect_kind):
        raise ApiError.not_found(expect_kind or "party")
    kind = party.kind or PARTY_BORROWER
    if party.is_primary:
        raise ApiError.validation("the primary borrower cannot be removed")
    attributed = db.scalar(select(func.count()).select_from(Document)
                           .where(Document.party_id == party_id)) or 0
    if attributed:
        raise ApiError.conflict(f"{attributed} document(s) are attributed to this party; "
                               "re-attribute or delete them first")
    name = party.name
    db.delete(party)
    if kind == PARTY_BORROWER and len(case.parties_of(PARTY_BORROWER)) <= 2:
        case.group_proposal = False
    # the DECLARED count is not reduced: un-naming a party that was declared
    # leaves a shortfall, which the memo discloses rather than forgets
    db.commit()
    audit.emit(settings, action="case.party_removed", entity_type="case",
               entity_id=case.id, principal=principal, case_id=case.id,
               detail={"party": name, "kind": kind})


@app.get("/api/cases/{case_id}/parties")
def list_parties(case_id: str, kind: str | None = None,
                 principal: Principal = Depends(require("case:read"))):
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        parties = case.parties_of(kind) if kind else case.parties
        return [p.to_dict() for p in parties]


@app.post("/api/cases/{case_id}/parties", status_code=201)
def add_party(case_id: str, body: PartyCreate,
              principal: Principal = Depends(require("case:create"))):
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        return _add_party(db, case, body.name.strip(), body.kind, principal,
                          body.industry_code, body.customer_ref).to_dict()


class PartyPatch(BaseModel):
    """What may change on a party after intake: its customer identifier. A
    party's name is what its documents are matched by, so it is never edited."""
    customer_ref: str = Field(max_length=64)


@app.patch("/api/cases/{case_id}/parties/{party_id}")
def update_party(case_id: str, party_id: str, body: PartyPatch,
                 principal: Principal = Depends(require("case:create"))):
    """Set or clear a party's customer identifier (ADR-0050): a case opened before
    the field existed, or one where it was not to hand, gets it later."""
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        party = next((p for p in case.parties if p.id == party_id), None)
        if party is None:
            raise ApiError.not_found("party")
        before, after = party.customer_ref or "", _customer_ref(body.customer_ref)
        if before != after:
            party.customer_ref = after
            db.commit()
            audit.emit(settings, action="case.party_updated", entity_type="case",
                       entity_id=case.id, entity_label=case.borrower_name,
                       principal=principal, case_id=case.id,
                       detail={"party": party.name, "kind": party.kind or PARTY_BORROWER,
                               "customer_ref": {"from": before, "to": after}})
        return party.to_dict()


@app.delete("/api/cases/{case_id}/parties/{party_id}", status_code=204)
def remove_party(case_id: str, party_id: str,
                 principal: Principal = Depends(require("case:create"))):
    with SessionLocal() as db:
        _remove_party(db, _scoped_case(db, case_id, principal), party_id, principal)


class BorrowerCreate(BaseModel):
    name: str
    industry_code: str = ""
    customer_ref: str = ""


@app.get("/api/cases/{case_id}/borrowers")
def list_borrowers(case_id: str, principal: Principal = Depends(require("case:read"))):
    with SessionLocal() as db:
        return [b.to_dict() for b in _scoped_case(db, case_id, principal).borrowers]


@app.post("/api/cases/{case_id}/borrowers", status_code=201)
def add_borrower(case_id: str, body: BorrowerCreate,
                 principal: Principal = Depends(require("case:create"))):
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        return _add_party(db, case, body.name.strip(), PARTY_BORROWER, principal,
                          body.industry_code, body.customer_ref).to_dict()


@app.delete("/api/cases/{case_id}/borrowers/{borrower_id}", status_code=204)
def remove_borrower(case_id: str, borrower_id: str,
                    principal: Principal = Depends(require("case:create"))):
    with SessionLocal() as db:
        _remove_party(db, _scoped_case(db, case_id, principal), borrower_id, principal,
                      expect_kind=PARTY_BORROWER)


# An unbounded list is a list nobody can use. The default is generous enough
# that a pilot never notices it and small enough that a bank's hundredth memo
# does not load the whole book into a browser.
CASE_PAGE_DEFAULT = 100
CASE_PAGE_MAX = 500


@app.get("/api/cases")
def list_cases(q: str | None = None, status: str | None = None,
               limit: int = CASE_PAGE_DEFAULT, offset: int = 0,
               principal: Principal = Depends(require("case:read"))):
    """The transactions this caller may see, newest first.

    `q` matches the borrower's name or a party's name, case-insensitively —
    which is the one thing a person arriving at this screen is holding. It used
    to return every visible case with no filter, limit or offset, and the screen
    above it had no search box, so finding a memo meant scrolling. ADR-0029
    argues exactly the opposite principle for the audit trail, and built the
    search there.
    """
    limit = max(1, min(int(limit), CASE_PAGE_MAX))
    offset = max(0, int(offset))
    with SessionLocal() as db:
        stmt = select(Case)
        if not principal.is_service and is_own_scoped(principal.roles):
            stmt = stmt.where(Case.created_by == principal.username)
        if status:
            stmt = stmt.where(Case.status.in_([s for s in status.split(",") if s]))
        else:
            # A withdrawn transaction is out of the working list unless it is
            # asked for by name: it is a record of a decision not to proceed,
            # not a thing anybody is working on.
            stmt = stmt.where(Case.status != "withdrawn")
        needle = (q or "").strip()
        if needle:
            like = f"%{needle.lower()}%"
            # a party's name as well as the case's own: on a group proposal the
            # name a person arrives with is often a subsidiary's, not the
            # primary borrower's
            party_hit = select(Party.case_id).where(
                func.lower(Party.name).like(like))
            stmt = stmt.where(or_(func.lower(Case.borrower_name).like(like),
                                  Case.id.in_(party_hit)))
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(stmt.order_by(Case.created_at.desc())
                          .limit(limit).offset(offset)).all()
        return {"items": [c.to_dict() for c in rows], "total": total,
                "limit": limit, "offset": offset}


class CasePatch(BaseModel):
    """The intake facts a transaction can be corrected on.

    Not the primary borrower's name (it titles every memo already drawn) and not
    the case status (service-owned). Everything here is a CREDIT FACT that
    changes which documents the file needs, what the memo must assess and which
    policy checks apply — so a mis-keyed one used to be permanent for the life of
    the transaction, and the prescribed workaround was a re-run, which produced a
    second indistinguishable memo.

    Finalised memos are unaffected: every run snapshots these onto its own
    resolution, so amending the case changes what the NEXT memo is written
    against and nothing about one already signed.
    """
    segment: str | None = None
    relationship: str | None = None
    review_type: str | None = None
    industry_code: str | None = None
    exposure_countries: list[str] | None = None
    products: list[str] | None = None
    structured_transaction: bool | None = None
    has_guarantor: bool | None = None
    has_insurance: bool | None = None
    guarantor_count: int | None = None
    insurer_count: int | None = None
    repayment_support_dependent: bool | None = None


@app.patch("/api/cases/{case_id}")
def patch_case(case_id: str, body: CasePatch,
               principal: Principal = Depends(require("docs:manage"))):
    """Correct a transaction's credit facts after intake."""
    fields = body.model_dump(exclude_unset=True, exclude_none=True)
    if not fields:
        raise ApiError.validation("nothing to change")
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        if case.status == "finalised":
            raise ApiError.conflict("this transaction's memo is signed; amend the "
                                    "facts on a new transaction instead")
        # Every code still has to be one the bank published — the same check
        # intake runs, so the PATCH cannot be the way round it.
        merged = CaseCreate(
            borrower_name=case.borrower_name,
            segment=fields.get("segment", case.segment),
            relationship=fields.get("relationship", case.relationship),
            review_type=fields.get("review_type", case.review_type or ""),
            industry_code=fields.get("industry_code", case.industry_code),
            exposure_countries=list(fields.get("exposure_countries",
                                               case.exposure_countries or [])),
            products=list(fields.get("products", case.products or [])))
        _validate_codes(merged, merged.exposure_countries)

        before = {k: getattr(case, k) for k in fields}
        for key, value in fields.items():
            setattr(case, key, list(value) if isinstance(value, list) else value)
        # The declared count is a floor under the names already on the file, the
        # same rule `_add_party` applies — lowering it below them would leave the
        # memo asserting a shortfall that is not real.
        case.guarantor_count = max(int(case.guarantor_count or 0),
                                   len(case.parties_of(PARTY_GUARANTOR)))
        case.insurer_count = max(int(case.insurer_count or 0),
                                 len(case.parties_of(PARTY_INSURER)))
        db.commit()
        after = {k: getattr(case, k) for k in fields}
        result = case.to_dict()
    audit.emit(settings, action="case.updated", entity_type="case", entity_id=case_id,
               entity_label=result["borrower_name"], principal=principal, case_id=case_id,
               detail={"before": before, "after": after})
    return result


class LegalHoldPatch(BaseModel):
    hold: bool
    # Required to place one and ignored to lift one: "why is this file exempt
    # from the bank's own retention policy" is the question a records officer
    # will be asked, and an unexplained hold is indistinguishable from a bug.
    reason: str = ""


@app.patch("/api/cases/{case_id}/legal-hold")
def patch_legal_hold(case_id: str, body: LegalHoldPatch,
                     principal: Principal = Depends(require("case:hold"))):
    """Place or lift a legal hold, exempting this transaction, its documents, its
    runs and its memos from retention.

    One flag, read by all three services' sweeps, because a hold that covers the
    memo and not the documents grounding it is not a hold. Before this the only
    lever was `retention_enabled`, which is bank-wide.
    """
    reason = body.reason.strip()
    if body.hold and not reason:
        raise ApiError.validation("a legal hold needs a reason")
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        before = bool(case.legal_hold)
        case.legal_hold = body.hold
        case.legal_hold_reason = reason if body.hold else ""
        case.legal_hold_by = principal.username if body.hold else ""
        case.legal_hold_at = utcnow() if body.hold else None
        db.commit()
        result = case.to_dict()
    if before != bool(body.hold):
        audit.emit(settings,
                   action="case.legal_hold_set" if body.hold else "case.legal_hold_cleared",
                   entity_type="case", entity_id=case_id, entity_label=result["borrower_name"],
                   principal=principal, case_id=case_id,
                   detail={"reason": reason} if body.hold else {})
    return result


@app.get("/api/cases/holds")
def legal_holds(principal: Principal = Depends(require_any("case:hold", service=True))):
    """The case ids under legal hold.

    Read by the orchestration and output retention sweeps, which own no case row
    and must not destroy a held transaction's runs or memos. One call per sweep,
    and a sweep that cannot reach it does not delete — see the note in each
    sweep: a hold that fails silently is worse than a sweep that does not run.
    """
    with SessionLocal() as db:
        rows = db.execute(
            select(Case.id, Case.borrower_name, Case.legal_hold_reason,
                   Case.legal_hold_by, Case.legal_hold_at)
            .where(Case.legal_hold.is_(True))).all()
    return {"case_ids": [r[0] for r in rows],
            "holds": [{"case_id": r[0], "borrower_name": r[1], "reason": r[2] or "",
                       "by": r[3] or "", "at": iso(r[4]) if r[4] else None}
                      for r in rows]}


class CaseStatusPatch(BaseModel):
    status: Literal["open", "generating", "drafted", "finalised", "withdrawn"]


@app.patch("/api/cases/{case_id}/withdraw")
def withdraw_case(case_id: str, principal: Principal = Depends(require("docs:manage"))):
    """Abandon a half-finished transaction.

    There was no way to: no DELETE for a case, the status route is service-only
    and its Literal had no withdrawn state, so dead intakes sat in the list
    forever with their borrower documents retained. Retention was the only
    removal mechanism, off by default with a seven-year window.

    Withdrawing does not destroy anything — the documents and the trail stay,
    because what a bank looked at and decided not to proceed on is itself a
    record. It takes the transaction out of the working list.
    """
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        if case.status == "finalised":
            raise ApiError.conflict("this transaction's memo is signed; it cannot "
                                    "be withdrawn")
        if case.status == "withdrawn":
            return case.to_dict()
        before = case.status
        case.status = "withdrawn"
        db.commit()
        result = case.to_dict()
    audit.emit(settings, action="case.withdrawn", entity_type="case", entity_id=case_id,
               entity_label=result["borrower_name"], principal=principal, case_id=case_id,
               detail={"before": before})
    return result


@app.patch("/api/cases/{case_id}/status")
def patch_case_status(case_id: str, body: CaseStatusPatch,
                      principal: Principal = Depends(require_service)):
    """Case lifecycle notifications from orchestration (generating/drafted)
    and output (finalised). Service-internal; advisory state for the UI."""
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        if not case:
            raise ApiError.not_found("case")
        before = case.status
        case.status = body.status
        db.commit()
        audit.emit(settings, action="case.status_changed", entity_type="case",
                   entity_id=case.id, principal=principal, case_id=case.id,
                   detail={"before": before, "after": body.status})
        return case.to_dict()


@app.get("/api/cases/{case_id}")
def get_case(case_id: str, principal: Principal = Depends(require("case:read"))):
    with SessionLocal() as db:
        return _scoped_case(db, case_id, principal).to_dict()


# -------------------------------------------------------------- documents

@app.post("/api/cases/{case_id}/documents", status_code=201)
def upload_document(case_id: str,
                    file: list[UploadFile] = File(...),
                    origin: str = Form("upload"),
                    period_label: str | None = Form(None),
                    party_id: str | None = Form(None),
                    principal: Principal = Depends(require("docs:manage"))):
    # FR-C02/NFR-07: strictly one file per request — the FE fans a
    # multi-select out into sequential single-file uploads.
    if len(file) != 1:
        raise ApiError.validation("exactly one file per request; "
                                  "multi-select must fan out to sequential uploads")
    if origin == "retrieved":
        # A real origin, and not one a person may claim. `retrieved` tells every
        # later reader that a permission receipt stands behind the file; stamped
        # on an upload it would say that of a file nobody fetched under one.
        raise ApiError.validation("origin 'retrieved' is set only by the retrieval "
                                  "service, through its own filing route")
    if origin not in ("upload", "chat", "repository"):
        raise ApiError.validation("origin must be one of: upload, chat, repository")
    upload = file[0]
    content = upload.file.read()
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        attributed_to = _validated_party_id(case, party_id)
        doc = vaf.process_file(db, case=case, filename=upload.filename or "upload.bin",
                               content=content, content_type=upload.content_type,
                               origin=origin, period_label=period_label,
                               principal=principal, action="document.uploaded",
                               party_id=attributed_to)
        return doc.to_dict()


class PullRequest(BaseModel):
    source: Literal["repository"]
    external_ref: str


@app.post("/api/cases/{case_id}/pull", status_code=201)
def pull_document(case_id: str, body: PullRequest,
                  principal: Principal = Depends(require("docs:manage"))):
    """Repository pull (FR-C03), against a LOCAL DROP DIRECTORY.

    This is the integration point for a bank document repository, and it is not
    yet connected to one: `external_ref` is resolved as a path under
    ``<data_dir>/repository/`` and the file goes through the same VAF + tagging
    pipeline as an upload. It is a real capability with a local backing store, not
    a live integration, and the UI must say which — it advertised a `repo://` URI
    scheme this endpoint has never implemented, so the one hint an analyst had
    about what to type was wrong.
    """
    repo_dir = (Path(settings.data_dir) / "repository").resolve()
    target = (repo_dir / body.external_ref).resolve()
    if not str(target).startswith(str(repo_dir) + os.sep) or not target.is_file():
        raise ApiError.not_found("repository document")
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        doc = vaf.process_file(db, case=case, filename=target.name,
                               content=target.read_bytes(), content_type=None,
                               origin="repository", period_label=None,
                               principal=principal, action="document.pulled",
                               extra_detail={"external_ref": body.external_ref})
        return doc.to_dict()


class RetrievedMeta(BaseModel):
    """What the retrieval service knows about a file it is filing.

    `kind` is checked for shape and NOT against the retrieval service's own list
    of kinds. Holding that list here as well would mean a kind added there is
    refused here until both services ship together, and a refusal at this point
    turns a permitted, receipted download into an analyst fallback. What decides
    how the file is counted is `doctype_code`, which IS checked, below.

    Keys outside these are ignored rather than refused, for the same reason: the
    filing is the last step of a lookup that has already fetched the file.
    """
    party_id: str | None = None
    doctype_code: str | None = Field(None, max_length=64)
    # the tag's own column width; longer fails on PostgreSQL after the blob is written
    period_label: str | None = Field(None, max_length=64)
    source_url: str = Field(..., max_length=2048)
    lookup_id: str = Field(..., min_length=1, max_length=64)
    kind: str = Field(..., pattern=r"^[a-z][a-z0-9_]{0,63}$")
    # An industry report's licence clauses, quoted from its publisher's terms
    # (retrieval ruling R6: record, don't block). Kept in the document's
    # provenance record, where "on what terms did this reach the file" is
    # answered; never a reason to refuse the filing.
    licence_notes: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("licence_notes")
    @classmethod
    def _quotes(cls, value: list[str]) -> list[str]:
        out = []
        for note in value:
            note = " ".join(str(note or "").split())
            if len(note) > 600:
                raise ValueError("a licence note is a quote of at most 600 characters")
            if note:
                out.append(note)
        return out

    @field_validator("source_url")
    @classmethod
    def _a_source_address(cls, value: str) -> str:
        # The audit row and the receipt both point here, and they are how a
        # borrower's or a regulator's "where did this come from" is answered.
        # A value that is not a fetchable address answers it with nothing.
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be the http(s) address the file was fetched from")
        return value.strip()

    @field_validator("party_id", "doctype_code", "period_label", mode="before")
    @classmethod
    def _blank_is_absent(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value


def _retrieved_meta(raw: str) -> RetrievedMeta:
    try:
        data = json.loads(raw)
    except ValueError:
        raise ApiError.validation("meta must be a JSON object")
    if not isinstance(data, dict):
        raise ApiError.validation("meta must be a JSON object")
    try:
        return RetrievedMeta.model_validate(data)
    except ValidationError as exc:
        problems = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
                    for e in exc.errors()]
        raise ApiError.validation("meta: " + "; ".join(problems), details=problems)


def fetch_validity_rules() -> dict[str, V.Rule] | None:
    """The published document-validity rules by doctype (ADR-0041), or None
    when the master cannot be read (monkeypatched in tests).

    None is "unknown", never "no rules": a caller must not report an outage as
    "nothing expires". So is a published read this service cannot parse
    (`_published_rules`). A 3-second timeout, not the house 10: this is on
    every case page's read path, and a hung master would hold the page for
    ten."""
    try:
        with gateway_client(settings, timeout=3.0) as client:
            resp = client.get("/api/masters/published/validities",
                              headers=gateway_headers(settings))
        if resp.status_code >= 400:
            return None
        return _published_rules(resp.json())
    except Exception:  # pragma: no cover - network failure path (fail-open)
        return None


def _published_rules(rows) -> dict[str, V.Rule] | None:
    """The published read as rules by doctype, or None — the master's outage —
    when it is not a list of rows, or holds a row the pure module cannot
    parse: an unknown unit or basis, a length out of range, a field of the
    wrong type, no doctype. Dropped (`V.rules_by_doctype` is tolerant), such a
    row read as "no rule" for its type, so the case page dated nothing of
    that type and readiness said nothing, where an outage is told to the
    analyst as one (`validity_assessed` false, its warning). Read whole, as
    the retrieval service reads its own rule row (V2-5): what the master
    publishes cannot be known in part. The first such row's code and version
    are logged, once per read."""
    if not isinstance(rows, list):
        log.warning("the published document validity rules are not a list of rows, so the "
                    "document validity master is read as one that could not be read")
        return None
    for row in rows:
        if V.Rule.from_payload(row) is not None:
            continue
        code = row.get("doctype_code") if isinstance(row, dict) else None
        version = row.get("version") if isinstance(row, dict) else None
        log.warning("the published document validity rule %s v%s cannot be parsed, so the "
                    "document validity master is read as one that could not be read",
                    code if isinstance(code, str) and code.strip() else "(no doctype)",
                    version if isinstance(version, int) and not isinstance(version, bool)
                    else "?")
        return None
    return V.rules_by_doctype(rows)


def _today():
    """Today as a UTC calendar day (Decided D16), as every stored date here is
    (monkeypatched in tests)."""
    return utcnow().date()


def _with_validity(docs: list[dict]) -> bool:
    """Write each tag's computed validity (ADR-0041) into these document dicts,
    in place, and return whether the document validity master was read (True
    when nothing needed it).

    Takes DICTS and is called after the database session has closed: it makes
    one gateway call, and a hung master must not hold a connection from the pool
    while it waits. Computed now, from the published rule and today; never
    stored, so publishing a new rule re-dates every document on the next read."""
    if not any(d.get("tags") for d in docs):
        return True
    rules = fetch_validity_rules()
    today = _today()
    window = max(0, int(settings.document_validity_warning_days))
    for d in docs:
        for tag in d.get("tags") or []:
            if d.get("status") == "quarantined":
                tag["validity"] = None          # nothing stored; nothing to date
            elif rules is None:
                tag["validity"] = V.unassessed()
            else:
                tag["validity"] = V.assess(rules.get(tag.get("doctype_code")),
                                           period_label=tag.get("period_label"),
                                           received=d.get("uploaded_at"), today=today,
                                           warning_days=window)
    return rules is not None


# The retrieval kind of an industry report (retrieval/confirm.INDUSTRY_KIND),
# spelt here because a service does not import another service's modules.
INDUSTRY_REPORT_KIND = "industry_report"


def fetch_published_doctype_codes() -> set[str] | None:
    """The codes of the published doctypes, or None when they cannot be read
    (monkeypatched in tests)."""
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.get("/api/masters/published/doctypes",
                              headers=gateway_headers(settings))
        if resp.status_code >= 400:
            return None
        return {d.get("code") for d in resp.json() or [] if d.get("code")}
    except Exception:  # pragma: no cover - network failure path (fail-open)
        return None


@app.post("/api/cases/{case_id}/documents/retrieved", status_code=201)
def file_retrieved_document(case_id: str,
                            file: list[UploadFile] = File(...),
                            meta: str = Form(...),
                            principal: Principal = Depends(require_service)):
    """A public filing the retrieval service fetched, filed into a case.

    Service identity only. `retrieved` is the provenance that says a permission
    receipt stands behind the file, so a person who could post here could put
    that claim on any file they chose. The gateway refuses a user token on this
    path as well; this is the half that holds when a call does not come through
    the gateway.

    The same VAF pipeline as an upload, with nothing waived: a file the platform
    fetched itself came from a website nobody here controls, so it is validated
    and scanned exactly as a person's would be, and an infected one is
    quarantined, recorded and never stored. Held to `retrieval_max_document_mb`
    rather than the upload limit — the fetcher's ceiling, and the two must agree
    or a file it accepted is quarantined here for its size alone.

    Refused (409 `internet_documents_off`) while the master switch for
    documents from the internet is off or cannot be read (ADR-0042), read here
    before anything else and before a session opens, whatever the retrieval
    service read: its read is cached, and this end holds while that one lags.
    `details.switch` says which read refused it, "off" or "unreadable", so the
    lookup it stops never tells a read that failed as switched off.
    """
    switch = resolver.fetch_internet_documents_enabled()
    if switch is not True:
        raise ApiError(409, "internet_documents_off", (
            "Fetching documents from the internet is switched off, so nothing fetched from "
            "it is filed into a case. A business admin can switch it on under Masters > "
            "Settings." if switch is False else
            "Whether fetching documents from the internet is switched on could not be read, "
            "so nothing fetched from it is filed into a case."),
            {"switch": "off" if switch is False else "unreadable"})
    if len(file) != 1:
        raise ApiError.validation("exactly one file per request")
    info = _retrieved_meta(meta)
    upload = file[0]
    content = upload.file.read()
    with SessionLocal() as db:
        case = _scoped_case(db, case_id, principal)
        party_id = _validated_party_id(case, info.party_id)

        # A code the bank has not published is NOT applied. Tagged anyway, the
        # file would be counted under a type no section reads and the
        # completeness panel does not list, and nobody would be told; untagged
        # by the lookup, it takes the classifier's guess exactly as an upload
        # does. The list being unreadable enforces nothing, as for the code
        # lists above.
        known = None
        if info.doctype_code:
            published = fetch_published_doctype_codes()
            if not published or info.doctype_code in published:
                known = info.doctype_code
        detail = {"source_url": info.source_url, "lookup_id": info.lookup_id,
                  "kind": info.kind}
        if info.licence_notes:
            detail["licence_notes"] = list(info.licence_notes)
        if info.doctype_code and known is None:
            detail["doctype_not_published"] = info.doctype_code

        # An industry report has no party, ever (retrieval ruling R3): it is the
        # transaction's market, not an obligor's. Inferred from the obligor it
        # names on its first pages, it was filed as that obligor's, left every
        # other obligor's blocks of the per-entity sections, and its market
        # figures read as one company's facts. Read from `kind`, the narrower
        # of the two signals: a filing with no party of any OTHER kind is an
        # entity's document still being attributed, as it always was.
        industry = info.kind == INDUSTRY_REPORT_KIND
        doc = vaf.process_file(db, case=case, filename=upload.filename or "retrieved.bin",
                               content=content, content_type=upload.content_type,
                               origin="retrieved", period_label=info.period_label,
                               principal=principal, action="document.retrieved",
                               party_id=None if industry else party_id, extra_detail=detail,
                               known_doctype=known,
                               max_mb=settings.retrieval_max_document_mb,
                               infer_party=not industry)
        return doc.to_dict()


@app.get("/api/cases/{case_id}/documents")
def list_documents(case_id: str, principal: Principal = Depends(require("case:read"))):
    with SessionLocal() as db:
        _scoped_case(db, case_id, principal)
        rows = db.scalars(select(Document).where(Document.case_id == case_id)
                          .order_by(Document.uploaded_at.asc())).all()
        # A document stored before its extract recorded its length, hash and
        # cuts gets them now, once, from the stored extract (D-19).
        if [row for row in rows if vaf.backfill_extract_meta(row)]:
            db.commit()
        docs = [d.to_dict() for d in rows]
    # each tag's validity (ADR-0041), dated once the session is closed
    _with_validity(docs)
    return docs


@app.get("/api/documents/{document_id}")
def get_document(document_id: str, principal: Principal = Depends(require("case:read"))):
    with SessionLocal() as db:
        doc = _scoped_document(db, document_id, principal).to_dict()
    _with_validity([doc])
    return doc


@app.get("/api/documents/{document_id}/file")
def get_document_file(document_id: str, case_id: str | None = None,
                      principal: Principal = Depends(require("case:read"))):
    """The document as it was uploaded.

    The one thing an analyst needs to confirm a machine tag, and a reviewer to
    check a quoted figure against its source. A quarantined file is never
    served — it failed the anti-virus scan, and handing it back is the one thing
    this platform must not do with it.

    `case_id` pins the read to one transaction, as on the text route: genai
    reads a PDF it sends to the model as the file itself with it (D-25), so
    a document id can only ever reach the case the plan named.
    """
    with SessionLocal() as db:
        doc = _scoped_document(db, document_id, principal)
        if case_id and doc.case_id != case_id:
            raise ApiError.forbidden("document belongs to a different transaction")
        if doc.status == "quarantined":
            raise ApiError.conflict("this document failed the malware scan and is "
                                    "not served", code="quarantined")
        from pathlib import Path as _Path
        filename, content_type = doc.filename, doc.content_type
        ext = _Path(doc.filename).suffix.lower()   # as `remove_stored_files` does
    content = storage.read_blob(document_id, ext)
    if content is None:
        raise ApiError.not_found("document file")
    safe = filename.replace('"', "").replace("\n", " ")
    return Response(
        content=content,
        media_type=content_type or "application/octet-stream",
        # `inline`, so a PDF opens in the browser's own viewer rather than
        # downloading — the point is to look at it beside the tag being confirmed
        headers={"Content-Disposition": f'inline; filename="{safe}"'})


@app.get("/api/documents/{document_id}/text")
def get_document_text(document_id: str, case_id: str | None = None,
                      principal: Principal = Depends(require("case:read"))):
    """Extracted text for grounding — service tokens (orchestration/output)
    or any user with access to the case.

    `case_id` PINS the read to one transaction, and a caller acting on behalf of a
    user must supply it. Own-scoping is deliberately waived for service principals
    (`_scoped_case`), because the pipeline reads documents across cases — so a
    service token carries no case boundary of its own, and any endpoint that
    forwards a user-supplied document id under that token is as wide as the whole
    corpus. The CAM chat forwarded `attached_document_ids` verbatim, so a
    hand-crafted request named another borrower's document and read its extracted
    text back through the model's reply. The caller knows which transaction it is
    acting on; stating it here is what makes the boundary enforceable by the
    service that owns the data rather than by the discipline of every caller.
    """
    with SessionLocal() as db:
        doc = _scoped_document(db, document_id, principal)
        if case_id and doc.case_id != case_id:
            # Deliberately not 404: the caller proved access to `case_id`, so the
            # honest answer is that this document is not part of it.
            raise ApiError.forbidden(
                "document belongs to a different transaction")
    if doc.status == "quarantined":
        raise ApiError.conflict("document is quarantined and unusable", code="quarantined")
    text = storage.read_extract(doc.id)
    if doc.text_chars is None:
        # stored before the extract recorded its length, hash and cuts (D-19)
        with SessionLocal() as db:
            row = db.get(Document, doc.id)
            if row is not None and vaf.backfill_extract_meta(row):
                db.commit()
                doc = row
    # The map, the cuts and the hash describe THIS extract, so they travel with
    # it: a caller that read the text here and the map from a separate document
    # read could pair a map with text re-extracted under a different cap, and
    # cite the wrong pages.
    return {"text": text, "page_map": list(doc.page_map or []),
            "text_chars": doc.text_chars if doc.text_chars is not None else len(text or ""),
            "extract_cuts": list(doc.extract_cuts or []),
            "empty_pages": list(doc.empty_pages or []),
            "sha256": doc.extract_sha256, "no_text_reason": doc.no_text_reason,
            # the file itself, for a plan that may send a PDF as the file (D-25):
            # its type, size, hash and pages, never its bytes
            "file": _file_facts(doc)}


def _file_facts(doc: Document) -> dict:
    """What a plan needs to know of the uploaded file to send a PDF as the file
    itself (D-25): its media type, size, sha256 and, for a PDF, its pages. The
    pages are the page map's, or the last page intake found no text on,
    whichever is more: a scanned PDF has no text, but every page is in
    `empty_pages`."""
    pdf = (doc.content_type or "").split(";")[0].strip().lower() == "application/pdf" \
        or (doc.filename or "").lower().endswith(".pdf")
    pages = None
    if pdf:
        empty = [p["page"] for p in (doc.empty_pages or [])
                 if isinstance(p, dict) and isinstance(p.get("page"), int)
                 and not isinstance(p.get("page"), bool)]
        pages = max([len(doc.page_map or [])] + empty)
    return {"media_type": "application/pdf" if pdf else (doc.content_type or ""),
            "size_bytes": int(doc.size_bytes or 0), "sha256": doc.sha256 or "",
            "pages": pages}


class RetrieveRequest(BaseModel):
    doc_ids: list[str] = Field(min_length=1, max_length=100)
    query: str = ""
    top_k: int = Field(default=6, ge=1, le=50)
    mode: Literal["embedding", "keyword"] = "embedding"


@app.post("/api/documents/retrieve")
def retrieve(body: RetrieveRequest, principal: Principal = Depends(require("case:read"))):
    """The ranking of each document's indexed passages for a query: the top-K
    chunks, with their character spans (ADR-0049). A document that fits a call
    goes whole and is never ranked; for a longer one, read in full in parts,
    orchestration merges this embedding ranking with its built-in keyword
    ranking (the hybrid ranking) to pick which pages are sent in full.
    ``mode`` is 'embedding' (semantic, needs a query vector) or 'keyword'
    (lexical, no embedding model). Service tokens (orchestration) or any user
    with access to the case. Fail-open: if the query cannot be embedded or a
    document has no matching chunks, that document returns no chunks and a
    reason, and the caller uses the built-in ranking for it."""
    qv = None
    if body.mode == "embedding":
        with embedding.caller_timeout(embedding.QUERY_TIMEOUT_SECONDS):
            query_vecs = embedding.embed_texts([body.query])
        qv = query_vecs[0] if query_vecs else None
    results: list[dict] = []
    with SessionLocal() as db:
        for doc_id in body.doc_ids:
            doc = db.get(Document, doc_id)
            if not doc:
                results.append({"doc_id": doc_id, "chunks": [], "reason": "not_found"})
                continue
            _scoped_case(db, doc.case_id, principal)  # RBAC (raises 403 if unauthorised)
            if doc.status == "quarantined":
                results.append({"doc_id": doc_id, "chunks": [], "reason": "quarantined"})
                continue
            if body.mode == "embedding" and qv is None:
                results.append({"doc_id": doc_id, "chunks": [], "reason": "query_not_embedded"})
                continue
            if azure_search.enabled():
                hits = azure_search.search_one(doc_id, body.query, qv, body.top_k, body.mode)
            else:
                chunks = db.scalars(select(DocumentChunk)
                                    .where(DocumentChunk.document_id == doc_id)).all()
                if body.mode == "keyword":
                    hits = retrieval.rank_keyword(body.query, chunks, body.top_k)
                else:
                    hits = retrieval.rank(qv, chunks, body.top_k)
            empty_reason = "no_match" if body.mode == "keyword" else "not_embedded"
            results.append({"doc_id": doc_id, "chunks": hits,
                            "reason": "" if hits else empty_reason})
    return {"results": results, "query_embedded": qv is not None, "mode": body.mode}


@app.post("/api/documents/{document_id}/reindex")
def reindex_document(document_id: str,
                     principal: Principal = Depends(require("docs:manage"))):
    """(Re)chunk and index a document on demand — for documents uploaded while
    the passage ranking indexed nothing, or to refresh after an
    embedding/config change. Uses the
    current retrieval mode (falls back to 'embedding' if retrieval is off).
    Idempotent (existing chunks are replaced)."""
    mode = vaf.fetch_rag_mode()
    if mode == "off":
        mode = "embedding"
    with SessionLocal() as db:
        doc = _scoped_document(db, document_id, principal)
        if doc.status != "ready":
            raise ApiError.conflict("document has no extractable text to index",
                                    code="no_text")
        text = storage.read_extract(doc.id)
        n = vaf.index_document_chunks(db, doc, text, mode)
        case_id = doc.case_id
    if n:
        audit.emit(settings, action="document.indexed", entity_type="document",
                   entity_id=document_id, principal=principal, case_id=case_id,
                   detail={"chunks": n, "mode": mode, "chars": len(text), "reindex": True})
    return {"document_id": document_id, "chunks": n, "mode": mode,
            "indexed": bool(n), "embedded": bool(n) and mode == "embedding"}


@app.delete("/api/documents/{document_id}", status_code=204)
def delete_document(document_id: str,
                    principal: Principal = Depends(require("docs:manage"))):
    with SessionLocal() as db:
        doc = _scoped_document(db, document_id, principal)
        vaf.remove_stored_files(doc)
        case_id, detail = doc.case_id, {"filename": doc.filename, "sha256": doc.sha256}
        db.delete(doc)  # cascades to tags (and local chunks)
        db.commit()
    if azure_search.enabled():
        azure_search.delete_document(document_id)  # fail-open
    audit.emit(settings, action="document.deleted", entity_type="document",
               entity_id=document_id, principal=principal, case_id=case_id, detail=detail)


def _validated_party_id(case: Case, party_id: str | None) -> str | None:
    """A document may be attributed to any PARTY of the transaction — an obligor,
    a guarantor or an insurer — or to none, meaning the transaction as a whole."""
    if not party_id:
        return None
    if not any(p.id == party_id for p in case.parties):
        raise ApiError.validation("party_id is not a party to this transaction")
    return party_id


class DocumentPatch(BaseModel):
    """Re-attribute a document to a borrower (or clear it with an empty string)."""
    party_id: str | None = None


@app.patch("/api/documents/{document_id}")
def patch_document(document_id: str, body: DocumentPatch,
                   principal: Principal = Depends(require("docs:manage"))):
    with SessionLocal() as db:
        doc = _scoped_document(db, document_id, principal)
        case = _scoped_case(db, doc.case_id, principal)
        if "party_id" in body.model_fields_set:
            before = doc.party_id
            doc.party_id = _validated_party_id(case, (body.party_id or "").strip() or None)
            # the analyst's own word now, and never taken back by a tag
            doc.party_inferred = False
            db.commit()
            audit.emit(settings, action="document.reattributed", entity_type="document",
                       entity_id=doc.id, principal=principal, case_id=doc.case_id,
                       detail={"before": before, "after": doc.party_id})
        return doc.to_dict()


# ------------------------------------------------------------------- tags

class TagCreate(BaseModel):
    doctype_code: str
    period_label: str | None = None
    seq_order: int | None = None
    page_range: str | None = None


class TagPatch(BaseModel):
    doctype_code: str | None = None
    period_label: str | None = None
    seq_order: int | None = None
    confirmed: bool | None = None


@app.post("/api/documents/{document_id}/tags", status_code=201)
def add_tag(document_id: str, body: TagCreate,
            principal: Principal = Depends(require("docs:manage"))):
    if not body.doctype_code.strip():
        raise ApiError.validation("doctype_code must not be empty")
    with SessionLocal() as db:
        doc = _scoped_document(db, document_id, principal)
        _enforce_file_constraints(db, doc, body.doctype_code.strip())
        tag = DocumentTag(document_id=doc.id, doctype_code=body.doctype_code.strip(),
                          confidence=None, source="user", needs_review=False,
                          period_label=body.period_label, seq_order=body.seq_order,
                          page_range=body.page_range)
        db.add(tag)
        db.commit()
        vaf.untie_inferred_party(db, doc, tag.doctype_code, principal)
        audit.emit(settings, action="tag.added", entity_type="tag", entity_id=tag.id,
                   principal=principal, case_id=doc.case_id,
                   detail={"document_id": doc.id, "before": None, "after": tag.to_dict()})
        return tag.to_dict()


def _scoped_tag(db: Session, doc: Document, tag_id: str) -> DocumentTag:
    tag = db.get(DocumentTag, tag_id)
    if not tag or tag.document_id != doc.id:
        raise ApiError.not_found("tag")
    return tag


@app.patch("/api/documents/{document_id}/tags/{tag_id}")
def patch_tag(document_id: str, tag_id: str, body: TagPatch,
              principal: Principal = Depends(require("docs:manage"))):
    with SessionLocal() as db:
        doc = _scoped_document(db, document_id, principal)
        tag = _scoped_tag(db, doc, tag_id)
        before = tag.to_dict()
        provided = body.model_fields_set
        if body.doctype_code is not None:
            if not body.doctype_code.strip():
                raise ApiError.validation("doctype_code must not be empty")
            if body.doctype_code.strip() != tag.doctype_code:
                _enforce_file_constraints(db, doc, body.doctype_code.strip(), exclude_tag_id=tag.id)
            tag.doctype_code = body.doctype_code.strip()
        if "period_label" in provided:
            tag.period_label = body.period_label
        if "seq_order" in provided:
            tag.seq_order = body.seq_order
        if body.confirmed:
            tag.needs_review = False  # human confirmed; source stays as-is
        db.commit()
        vaf.untie_inferred_party(db, doc, tag.doctype_code, principal)
        audit.emit(settings, action="tag.changed", entity_type="tag", entity_id=tag.id,
                   principal=principal, case_id=doc.case_id,
                   detail={"document_id": doc.id, "before": before, "after": tag.to_dict()})
        return tag.to_dict()


@app.delete("/api/documents/{document_id}/tags/{tag_id}", status_code=204)
def delete_tag(document_id: str, tag_id: str,
               principal: Principal = Depends(require("docs:manage"))):
    with SessionLocal() as db:
        doc = _scoped_document(db, document_id, principal)
        tag = _scoped_tag(db, doc, tag_id)
        before = tag.to_dict()
        db.delete(tag)
        db.commit()
        audit.emit(settings, action="tag.removed", entity_type="tag", entity_id=tag_id,
                   principal=principal, case_id=doc.case_id,
                   detail={"document_id": doc.id, "before": before, "after": None})


# ----------------------------------------------------------- completeness

@app.get("/api/cases/{case_id}/completeness")
def completeness(case_id: str, template_key: str,
                 principal: Principal = Depends(require("case:read"))):
    with SessionLocal() as db:
        _scoped_case(db, case_id, principal)
        rows = db.execute(
            select(DocumentTag.doctype_code, Document.status, Document.filename)
            .join(Document, DocumentTag.document_id == Document.id)
            .where(Document.case_id == case_id, Document.status != "quarantined")
        ).all()
        docs = [d.to_dict() for d in db.scalars(select(Document).where(
            Document.case_id == case_id, Document.status != "quarantined")
            .order_by(Document.uploaded_at.asc())).all()]
    resolved = fetch_resolved_template(template_key)
    required = list((resolved.get("template") or {}).get("required_doc_types") or [])
    # A document stored `no_text` was auto-tagged from its filename and holds no
    # text at all, so it satisfies nothing: counting it present is what let a
    # memo be drafted from an empty string under a green "Present" chip. It is
    # reported separately rather than simply dropped, because "we have it and
    # cannot read it" is the more actionable of the two answers and the one the
    # analyst can still do something about.
    present = sorted({code for code, status, _ in rows if status == "ready"})
    unreadable: dict[str, list[str]] = {}
    for code, status, filename in rows:
        if status == "no_text" and code not in present:
            names = unreadable.setdefault(code, [])
            if filename not in names:
                names.append(filename)
    missing = [code for code in required if code not in present]
    # Document validity (ADR-0041) joins as WARNINGS: an expired required
    # document is still present, and nothing here feeds `missing` or
    # `can_proceed`, so the memo can still be drafted. Every tagged document is
    # covered, required or not. `validity_assessed` is false only when the master
    # could not be read: "no rules published" is assessed, with nothing to say.
    assessed = _with_validity(docs)
    # v1: gaps warn but never block — the run carries a data-gap trailer
    # instead (FR-D05), so can_proceed is always true.
    return {"required": required, "present": present, "missing": missing,
            "unreadable": {k: v for k, v in unreadable.items() if k in required},
            "can_proceed": True, "validity_assessed": assessed,
            "warnings": V.readiness_warnings(docs, assessed=assessed)}


# The sector knowledge base (ADR-0048): its routes, its tables and its startup
# check, mounted here and kept in a package of its own.
from .knowledge import main as knowledge_main  # noqa: E402

knowledge_main.install(app, SessionLocal)
