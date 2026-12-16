"""orchestration service — resolves template → prompts → KPIs → documents,
snapshots every master version used, runs the async section queue, and hands
the finished CAM (plus its data-gap trailer) to the output service.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import threading
from datetime import timedelta
from decimal import Decimal, InvalidOperation

import httpx
from types import SimpleNamespace

from fastapi import Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import defer

from cam.common import audit
from cam.common import external_queries
from cam.common import grounding as G
from cam.common import limits
from cam.common import peers as peer_rules
from cam.common.app_factory import create_app
from cam.common.config import get_settings
from cam.common.correlation import get_correlation_id
from cam.common.db import (ensure_columns, iso, make_engine, make_session_factory,
                           utcnow)
from cam.common.errors import ApiError
from cam.common.http import gateway_client, gateway_headers
from cam.common.rbac import is_own_scoped
from cam.common.security import Principal, make_auth_dependencies
from cam.common.tokens import heuristic_count

from cam.common.retention import install_periodic_sweep

from . import (analytics, auditcheck, findings, promptdemand, resolver, retention, trail,
               worker)
from cam.common.citations import anchor_citations, citation_summary

from .models import Base, Notification, Run, SectionJob

settings = get_settings("orchestration")
log = logging.getLogger("cam.orchestration")
engine = make_engine(settings.resolved_db_url())
SessionLocal = make_session_factory(engine)
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

worker.SessionLocal = SessionLocal
worker.settings = settings

app = create_app(settings, "CAM orchestration service")
# Data retention: periodically purge runs/section-jobs/notifications past the
# retention window. No-op unless CAM_RETENTION_ENABLED (NFR-08).
install_periodic_sweep(app, settings, lambda: retention.sweep(settings, SessionLocal),
                       name="orchestration")

# A sector code a knowledge-base guide can be named by ("sector-<code>"), the
# only kind the block route takes (ADR-0048); the industry master holds new
# sector codes to it as well (master_config/schemas.py). "\Z", not "$", which
# would also take a final line break.
_GUIDE_SECTOR_CODE = re.compile(r"^[a-z0-9_]{1,64}\Z")

WORKER_ENABLED = os.environ.get("CAM_WORKER_ENABLED", "true").lower() != "false"
_stop_event: asyncio.Event | None = None
_worker_tasks: list[asyncio.Task] = []


@app.on_event("startup")
async def startup() -> None:
    Base.metadata.create_all(engine)
    ensure_columns(engine, "section_jobs", {"part": "VARCHAR(256)",
                                           "subject_id": "VARCHAR(36)",
                                           "subject_name": "VARCHAR(256)",
                                           "subject_kind": "VARCHAR(16)",
                                           "subject_industry": "VARCHAR(64)",
                                           "prompt_key": "VARCHAR(80)",
                                           "citations": "TEXT",
                                           "structure_contract": "TEXT",
                                           "grounding_empty": "BOOLEAN",
                                           "sources": "TEXT",
                                           "finished_at": "TIMESTAMP",
                                           "heartbeat_at": "TIMESTAMP",
                                           "grounding": "TEXT"})
    ensure_columns(engine, "runs", {"presentation_currency": "VARCHAR(16)",
                                   "exchange_rates": "TEXT",
                                   "started_at": "TIMESTAMP",
                                   "finished_at": "TIMESTAMP",
                                   "segment": "VARCHAR(32)",
                                   "industry_code": "VARCHAR(64)",
                                   "audit_contract": "INTEGER"})
    _backfill_portfolio_dimensions()
    if WORKER_ENABLED:
        global _stop_event
        _stop_event = asyncio.Event()
        # Spawn the pool at its ceiling; the live 'worker_concurrency' master
        # setting gates how many are ACTIVE at a time (see worker._active_concurrency),
        # so concurrency is tunable at runtime without a restart.
        pool = max(settings.worker_pool_size, settings.worker_concurrency, 1)
        worker._pool_size = pool
        for i in range(pool):
            _worker_tasks.append(asyncio.create_task(worker.worker_loop(_stop_event, i)))



def _backfill_portfolio_dimensions() -> None:
    """Give runs created before the columns existed their segment and industry.

    Both were always recorded — inside the run's own immutable `resolution` — so
    this reads them from there rather than from the case, which may since have
    changed. Bounded: it touches only rows still missing the value, so it is a
    no-op from the second start onwards and on a fresh database.
    """
    with SessionLocal() as db:
        stale = list(db.scalars(select(Run).where(
            or_(Run.segment == "", Run.segment.is_(None)))).all())
        if not stale:
            return
        for run in stale:
            case = (run.resolution or {}).get("case") or {}
            run.segment = case.get("segment") or ""
            # the resolution snapshots the industry NAME for prompts; the code is
            # on the KPI-set version map, which is keyed by it
            run.industry_code = _snapshot_industry_code(run)
        db.commit()
        log.info("backfilled portfolio dimensions on %d run(s)", len(stale))


def _snapshot_industry_code(run: Run) -> str:
    """The industry code a run was drafted under, from its own snapshot."""
    versions = (run.master_versions or {}).get("kpi_set")
    if isinstance(versions, dict) and versions:
        return next(iter(versions))
    resolution = run.resolution or {}
    names = resolution.get("industry_names") or {}
    for code, name in names.items():
        if name and name == resolution.get("industry_name"):
            return code
    return ""

@app.on_event("shutdown")
async def shutdown() -> None:
    if _stop_event:
        _stop_event.set()
        for task in _worker_tasks:
            try:
                await asyncio.wait_for(task, timeout=5)
            except asyncio.TimeoutError:
                task.cancel()


class RunCreate(BaseModel):
    case_id: str
    template_key: str
    preference_override: dict | None = None
    proceed_with_gaps: bool = False
    # Presentation basis (FR-D11), chosen per generation rather than configured on
    # the template: the same obligor is written up in AED for one committee and USD
    # for another. `exchange_rates` maps a SOURCE currency code to the number of
    # presentation-currency units per 1 unit of it, as a decimal string.
    presentation_currency: str = ""
    exchange_rates: dict[str, str] = {}
    # ADR-0054: CPS's figures of record as a STRUCTURED input (embedded in CPS).
    # Inert when absent: every existing run is unchanged.
    cps_input: "CpsInput | None" = None


CPS_INPUT_MAX_CHARS = 200_000
CPS_PACKAGE_MAX_CHARS = 400_000


class CpsSkip(BaseModel):
    section_code: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=240)


class CpsInput(BaseModel):
    """CPS's figures of record for the memo (ADR-0054). `text` is what every drafted
    section reads, sent whole ahead of the case documents; `skip` names the sections
    CPS renders itself (figure sections) or does not import, which are created
    'skipped' with the given reason so no model drafts them. `package_sha256` is
    CPS's own statement of its canonical package bytes; `text_sha256` is verified
    here."""
    source: str = Field(min_length=1, max_length=120)
    reference: str = Field(min_length=1, max_length=60)
    package_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    text: str = Field(min_length=1, max_length=CPS_INPUT_MAX_CHARS)
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    package: dict = {}
    skip: list[CpsSkip] = Field(default_factory=list, max_length=60)


RunCreate.model_rebuild()


def _cps_input(body: RunCreate, resolved: dict) -> dict | None:
    """Validate and freeze the CPS structured input (ADR-0054); None when absent."""
    cps = body.cps_input
    if cps is None:
        return None
    if hashlib.sha256(cps.text.encode("utf-8")).hexdigest() != cps.text_sha256:
        raise ApiError.validation("cps_input.text_sha256 does not match the text sent")
    codes = {s["section_code"] for s in resolved.get("sections") or []}
    unknown = sorted({s.section_code for s in cps.skip} - codes)
    if unknown:
        raise ApiError.validation(
            "cps_input.skip names section(s) not in the template: " + ", ".join(unknown))
    import json as _json
    if len(_json.dumps(cps.package)) > CPS_PACKAGE_MAX_CHARS:
        raise ApiError.validation(
            f"cps_input.package is larger than {CPS_PACKAGE_MAX_CHARS} characters")
    skip: dict[str, str] = {}
    for s in cps.skip:
        skip.setdefault(s.section_code, s.reason)  # first reason wins
    return {"source": cps.source, "reference": cps.reference,
            "package_sha256": cps.package_sha256, "text": cps.text,
            "text_sha256": cps.text_sha256, "package": cps.package, "skip": skip,
            "chars": len(cps.text)}


def cps_input_summary(cps: dict) -> dict:
    """The acknowledgement echoed on the run and recorded on run.started."""
    return {"source": cps.get("source"), "reference": cps.get("reference"),
            "package_sha256": cps.get("package_sha256"),
            "text_sha256": cps.get("text_sha256"), "chars": cps.get("chars"),
            "skipped": sorted((cps.get("skip") or {}).keys())}


def _presentation_basis(body: RunCreate) -> dict:
    """Validate and normalise the analyst's presentation choice (FR-D11).

    The currency is checked against the published ``currency`` code list, but only
    once that list exists — the same warms-up rule the segment/relationship checks
    use, so a bank that has not defined its currencies yet keeps working. Rates are
    validated as positive decimals here rather than downstream, because a bad rate
    would otherwise surface as a silently wrong figure in a credit memo.
    """
    currency = (body.presentation_currency or "").strip()
    codes = resolver.fetch_codelist_codes("currency")
    if currency and codes and currency not in codes:
        raise ApiError.validation(
            f"presentation_currency: '{currency}' is not in the 'currency' code list")

    rates: dict[str, str] = {}
    for src, raw in (body.exchange_rates or {}).items():
        src = (src or "").strip()
        if not src:
            continue
        if codes and src not in codes:
            raise ApiError.validation(
                f"exchange_rates: '{src}' is not in the 'currency' code list")
        if src == currency:
            raise ApiError.validation(
                f"exchange_rates: no rate is needed from '{src}' to itself")
        try:
            value = Decimal(str(raw).replace(",", "").strip())
        except (InvalidOperation, AttributeError):
            raise ApiError.validation(
                f"exchange_rates: rate for '{src}' is not a number") from None
        if value <= 0:
            raise ApiError.validation(
                f"exchange_rates: rate for '{src}' must be greater than zero")
        rates[src] = format(value.normalize(), "f")
    if rates and not currency:
        raise ApiError.validation(
            "exchange_rates: a presentation_currency is required before rates mean anything")
    return {"currency": currency, "rates": rates}


# A document in one of these states has no text to ground anything with, so it
# is not a usable input. `no_text` is the load-bearing one: a scanned PDF is
# stored no_text and then auto-tagged from its filename (fail-open, by design),
# and counting that tag as a present required document let a memo be drafted
# from an empty string and certified complete. OCR being a documented v1 gap is
# the reason the text is missing; it is not a reason to call the document read.
UNUSABLE_DOC_STATUSES = ("quarantined", "no_text")

# A PDF intake could not open, or one locked by a password: no model reads it
# either, as text or as the file.
_UNSENDABLE_PDF = ("password", "parse_error")


def _files_on() -> bool:
    """Whether genai may send a PDF as the file itself (D-25), as its config
    says. False when it does not answer: then nothing changes."""
    try:
        block = (resolver.fetch_genai_config() or {}).get("document_objects") or {}
    except Exception:  # noqa: BLE001 - genai unreadable: as before
        return False
    return isinstance(block, dict) and block.get("enabled") is True


def _scan_as_file(doc: dict) -> bool:
    """A PDF nothing could be read from as text, that the model may still read
    as the file (D-25): a scanned PDF, with the pages intake counted. Its
    figures cannot be checked against text the platform does not have, which
    its sources say."""
    if doc.get("status") != "no_text" or (doc.get("no_text_reason") or "") in _UNSENDABLE_PDF:
        return False
    pdf = ((doc.get("content_type") or "").split(";")[0].strip().lower() == "application/pdf"
           or (doc.get("filename") or "").lower().endswith(".pdf"))
    pages = len(doc.get("page_map") or []) or len(doc.get("empty_pages") or [])
    return pdf and pages > 0 and int(doc.get("size_bytes") or 0) > 0


def _unreadable_tags(documents: list[dict], *, scans: bool = False) -> dict[str, list[str]]:
    """doctype_code -> the filenames of PRESENT documents nothing could be read
    from. What makes a gap "we have it and cannot read it" rather than "we do
    not have it", which the trailer and the analyst's screen say differently.
    With `scans`, a scanned PDF the model may read as the file is not one."""
    out: dict[str, list[str]] = {}
    for doc in documents:
        if doc.get("status") != "no_text" or (scans and _scan_as_file(doc)):
            continue
        for tag in doc.get("tags", []):
            name = doc.get("filename") or doc["id"][:8]
            out.setdefault(tag["doctype_code"], [])
            if name not in out[tag["doctype_code"]]:
                out[tag["doctype_code"]].append(name)
    return out


def _unreadable_refs(documents: list[dict], *, scans: bool = False) -> dict[str, list[dict]]:
    """doctype_code -> the documents in UNUSABLE_DOC_STATUSES that carry it, as
    grounding refs with why nothing could be read from each: the mirror of
    `_case_tags` (D-19). A section is told about such a file in its sources, its
    trace and the memo's gap trailer, whether or not its doctype is required.
    With `scans`, a scanned PDF the model may read as the file is in
    `_case_tags` instead (D-25)."""
    out: dict[str, list[dict]] = {}
    for doc in documents:
        if doc.get("status") not in UNUSABLE_DOC_STATUSES or (scans and _scan_as_file(doc)):
            continue
        reason = (doc.get("no_text_reason")
                  or ("quarantined" if doc.get("status") == "quarantined" else "no_text"))
        for tag in doc.get("tags", []):
            code = tag["doctype_code"]
            label = tag.get("period_label") or doc.get("filename", "")
            refs = out.setdefault(code, [])
            if any(r["doc_id"] == doc["id"] for r in refs):
                continue
            refs.append({"doc_id": doc["id"], "doctype_code": code, "label": f"{code}:{label}",
                         "filename": doc.get("filename", "") or "",
                         "party_id": doc.get("party_id") or "", "reason": reason})
    return out


def _run_number(snapshot: dict, key: str) -> int:
    """A long-document setting from a settings snapshot, held to its bounds."""
    return worker._grounding_setting(SimpleNamespace(resolution={"settings": snapshot or {}}),
                                     key)


# The doctype the retrieval service's industry library files its reports as.
INDUSTRY_REPORT = "industry_report"


def _case_tags(documents: list[dict], *, scans: bool = False) -> dict[str, list[dict]]:
    """doctype_code -> usable documents carrying that tag, ordered for grounding
    (FR-C05 multiplicity with period labels). Duplicate content (same sha256)
    grounds a doctype once — dedupe warns-and-proceeds at intake, but generation
    must not double-weight the same document. With `scans`, a scanned PDF the
    model may read as the file is usable (D-25): a section's plan sends it as
    the file where its budget has room, and names it as not read where not."""
    by_type: dict[str, list[dict]] = {}
    seen_content: dict[str, set[str]] = {}
    for doc in documents:
        if doc.get("status") in UNUSABLE_DOC_STATUSES and not (scans and _scan_as_file(doc)):
            continue
        for tag in doc.get("tags", []):
            code = tag["doctype_code"]
            sha = doc.get("sha256") or doc["id"]
            if sha in seen_content.setdefault(code, set()):
                continue
            seen_content[code].add(sha)
            label = tag.get("period_label") or doc.get("filename", "")
            if code == INDUSTRY_REPORT and label and " " not in label.strip() and \
                    doc.get("filename"):
                # An industry report filed before its label named its publisher
                # and title carries the bare period ("2026"), and every report
                # of one year was then ONE source to the drafter and the figure
                # tracer. Its file's name tells them apart. A label the library
                # wrote ("2026 <publisher> <title>") already does.
                label = f"{label.strip()} {doc['filename']}"
            by_type.setdefault(code, []).append(
                {"doc_id": doc["id"], "doctype_code": code,
                 "label": f"{code}:{label}",
                 # The file's own name, carried separately because `label`
                 # prefers the period label and drops it: "audited_fs:FY2024"
                 # does not tell a reviewer which file to open at page 4, which
                 # is the whole point of citing a page (ADR-0038).
                 "filename": doc.get("filename", "") or "",
                 # which party the document was segregated to, so a per-entity
                 # section can be grounded on its own subject's papers only
                 "party_id": doc.get("party_id") or "",
                 "seq": (tag.get("seq_order") or 0, label)})
    for docs in by_type.values():
        docs.sort(key=lambda d: d.pop("seq"))
    return by_type


# The doctype a risk-acceptance sheet is uploaded as. One code, because the
# deviation phase has to know where to look; everything else about the document —
# party attribution, dedupe by sha256, AV quarantine, re-tagging — it gets from
# the document service for free.
RAC_DOCTYPE = "rac_criteria"


def _uploaded_rac_criteria(documents: list[dict], tags: dict[str, list[dict]],
                           parties: list[dict], agent_rules: dict,
                           knowledge_block: str = "",
                           budget: int = 200_000) -> tuple[list[dict], list[dict]]:
    """Read the risk-acceptance criteria out of the sheet(s) uploaded on this case.

    Returns the criteria and the SOURCES snapshot. Party attribution is the point:
    a sheet uploaded against one obligor governs that obligor, and a sheet with no
    party governs the transaction as a whole — the same rule the per-entity
    sections already apply to grounding, so an FI guarantor is never judged
    against the borrower's metal-spread parameters.

    Fail-open, deliberately and visibly. A genai outage yields no criteria and the
    deviations section says the RAC could not be read; it never yields an empty
    checklist that reads as "nothing to assess". The deterministic reader in
    cam.common.rac is the fallback rather than a silent skip, because a sheet that
    was uploaded and then ignored is the worst of the three outcomes.
    """
    refs = tags.get(RAC_DOCTYPE) or []
    if not refs:
        return [], []
    by_id = {d["id"]: d for d in documents}
    party_names = {p["id"]: p.get("name", "") for p in parties}
    criteria: list[dict] = []
    sources: list[dict] = []
    for ref in refs:
        doc = by_id.get(ref["doc_id"], {})
        try:
            text = resolver.fetch_document_text(ref["doc_id"])
        except Exception:
            text = ""
        read = []
        how, why = "model", None
        if text and len(text) > budget:
            # Longer than one model call holds: the rule-based reader reads the
            # whole sheet, and the memo says so (D-19). Never its first part.
            from cam.common.rac import parse_criteria
            read = parse_criteria(text, source=ref["label"])
            how, why = "rule_based", "too_long"
        elif text:
            payload = {"documents": [{"doctype_code": RAC_DOCTYPE, "label": ref["label"],
                                      "text": text}],
                       "agent_rules": (agent_rules.get("rac_extraction") or {}).get("prompt_text")}
            if (knowledge_block or "").strip():
                # the run's frozen block, as in every other call for this memo
                payload["knowledge_block"] = knowledge_block
            try:
                read = resolver.genai_rac_criteria(payload).get("criteria") or []
            except Exception as exc:
                # the agent is unavailable; read what can be read deterministically
                from cam.common.rac import parse_criteria
                read = parse_criteria(text, source=ref["label"])
                timed_out = worker._upstream_reason(exc) == "timeout"
                how, why = "rule_based", "timeout" if timed_out else "outage"
        party_id = ref.get("party_id") or ""
        party_name = party_names.get(party_id, "")
        for c in read:
            criteria.append({**c,
                             "source": f"document:{ref['label']}",
                             "source_key": ref["label"],
                             "rac_name": f"RAC — {party_name or 'transaction'}",
                             "document_id": ref["doc_id"],
                             "party_id": party_id,
                             "party_name": party_name})
        sources.append({"document_id": ref["doc_id"], "label": ref["label"],
                        "sha256": doc.get("sha256", ""), "party_id": party_id,
                        "party_name": party_name, "criteria": len(read),
                        # an uploaded sheet that yielded nothing is a finding, not
                        # a blank: it is reported in the deviations section
                        "unreadable": bool(text) and not read,
                        # a sheet the rule-based reader read says so, and why
                        # (D-19); a sheet the model read keeps the entry it had
                        **({"read": how, "reason": why} if text and how == "rule_based"
                           else {})})
    return criteria, sources


# A template dimension set to this serves every value of it — the same sentinel
# the prompt-variant ladder uses, and the same meaning an empty `products` list
# already carried.
TEMPLATE_ANY = "any"


def _assert_template_covers(template: dict, case: dict) -> None:
    """A transaction may only be generated with a template that serves its
    segment AND every product on it (a template with no products, or an `any`
    segment, serves them all). The front end offers only valid combinations; this
    is the server-side guarantee, so a memo is never drafted from the wrong
    template."""
    seg, case_seg = template.get("segment", ""), case.get("segment", "")
    if seg == TEMPLATE_ANY:
        seg = ""
    if seg and case_seg and seg != case_seg:
        raise ApiError(409, "conflict",
                       f"template serves the '{seg}' segment but this transaction is "
                       f"'{case_seg}'")
    served = template.get("products") or []
    products = case.get("products") or []
    if served and products:
        uncovered = [p for p in products if p not in served]
        if uncovered:
            raise ApiError(409, "conflict",
                           "no template coverage for product(s) "
                           f"{', '.join(uncovered)} — this template serves "
                           f"{', '.join(served)}")


# One vocabulary for turning a test into a sentence, shared by credit policy and
# risk-acceptance criteria. A limit means the same thing whether the bank set it in
# policy or negotiated it per obligor, so it must READ the same in the memo —
# otherwise the same breach is described two ways in one document.
_OPERATOR_WORDS = {"gte": "at least", "lte": "at most", "eq": "equal to",
                   "range": "within", "qualitative": ""}
# A threshold without a basis is ambiguous on interim accounts, and the wrong
# basis manufactures a deviation that is not real — a half-year cash flow over a
# full-year debt-service schedule turns a compliant 1.55x DSCR into 0.78x.
_BASIS_WORDS = {"as_reported": "tested as reported, without annualising",
                "annualised": "tested on an annualised basis",
                "ltm": "tested on a trailing-twelve-month basis",
                "forward_12m": "tested against the forward twelve-month schedule"}


def _test_phrase(item: dict) -> str:
    """`must be at most 5.0 x (tested on an annualised basis)`, or "" when the
    item states no measurable test."""
    operator = item.get("operator") or "qualitative"
    if operator == "qualitative":
        return ""
    threshold, unit = str(item.get("threshold", "")), str(item.get("unit", ""))
    # "1.25x" and "100%" are written closed up; "7 years" and "AED'M 50" are not
    value = f"{threshold}{unit}" if unit in ("x", "%") else \
        " ".join(x for x in [threshold, unit] if x)
    limit = " ".join(x for x in [_OPERATOR_WORDS.get(operator, ""), value] if x).strip()
    if not limit:
        return ""
    basis = _BASIS_WORDS.get(item.get("basis") or "", "")
    return f"must be {limit}" + (f" ({basis})" if basis else "")


def _checklist_items(checklist: dict) -> list[dict]:
    """Flatten the credit-policy items and the risk-acceptance criteria into one
    list of objective checks the deviation agent tests the transaction against.

    Each carries a stable ``ref`` the agent quotes back, so a finding is always
    attributable — to the policy master and item it came from, or to the uploaded
    sheet and the criterion within it. It also carries ``exception_family``, which
    is what lets the format's mandated three-row table be RENDERED from these
    verdicts rather than written a second time from the same documents
    (ADR-0011).
    """
    items: list[dict] = []
    for it in checklist.get("policy_items") or []:
        test = _test_phrase(it)
        statement = it.get("requirement", "")
        if test:
            # the measurable form leads, because that is what a verdict must
            # report an observed value against
            statement = f"{it.get('metric') or statement} {test}"
        items.append({
            "ref": f"policy:{it.get('source_key', 'generic')}:{it.get('code', '')}",
            "kind": "policy", "code": it.get("code", ""),
            "source": it.get("source", ""), "source_name": it.get("policy_name", ""),
            "severity": it.get("severity", "deviation"),
            "category": it.get("category", ""),
            "exception_family": it.get("exception_family") or "credit_policy",
            "statement": statement,
            "requirement": it.get("requirement", ""),
            "subject": it.get("metric") or it.get("requirement", ""),
            "guidance": it.get("guidance", ""),
            "metric": it.get("metric", ""), "operator": it.get("operator", ""),
            "threshold": str(it.get("threshold", "")), "unit": it.get("unit", ""),
            "basis": it.get("basis") or "",
            "evidence_doc_types": it.get("evidence_doc_types") or [],
        })
    for c in checklist.get("rac_criteria") or []:
        test = _test_phrase(c)
        items.append({
            # A criterion's governing authority is the DOCUMENT it was read from,
            # so the ref names that document rather than a master key. It stays
            # stable across a re-upload of the same sheet because the criterion
            # code comes from the sheet's own reference column.
            #
            # Scoped by party FIRST, because the document label alone is not
            # unique: two obligors each uploading a sheet called RAC.pdf with a
            # criterion GEAR-01 collapsed to one ref, and the memo then printed
            # one party's verdict under both parties' names.
            "ref": f"rac:{c.get('party_id') or 'all'}:{c.get('source_key', 'doc')}"
                   f":{c.get('code', '')}",
            "kind": "rac", "code": c.get("code", ""),
            "source": c.get("source", ""), "source_name": c.get("rac_name", ""),
            "severity": c.get("severity", "deviation"),
            "category": "risk-acceptance",
            # every risk-acceptance criterion reports under the format's TMRAC row
            "exception_family": "tmrac",
            # the sentence in the uploaded sheet that imposed this criterion
            "quote": c.get("quote", ""),
            "document_id": c.get("document_id", ""),
            "party_id": c.get("party_id", ""),
            "party_name": c.get("party_name", ""),
            "statement": " ".join(x for x in [c.get("metric", ""), test]
                                  if x).strip() or c.get("metric", ""),
            "subject": c.get("metric", ""),
            "guidance": c.get("guidance", ""),
            "metric": c.get("metric", ""), "operator": c.get("operator", ""),
            "threshold": str(c.get("threshold", "")), "unit": c.get("unit", ""),
            "basis": c.get("basis") or "",
        })
    return items



def _repayment_source(case: dict) -> list[dict]:
    """The parties the memo must actually assess, in the order it assesses them.

    Normally the obligors. Where repayment depends WHOLLY on a guarantor or
    insurer, those providers ARE the source of repayment and the obligor has no
    standing of its own — so they are assessed in the obligor's place, not
    alongside it. That is the whole point of the flag: a memo that keeps
    analysing the obligor's cash flow in that case has answered the wrong
    question.
    """
    parties = case.get("parties") or []
    if not parties:  # a transaction created before parties existed
        name = case.get("borrower_name") or ""
        return [{"id": "", "name": name, "kind": "borrower"}] if name else []
    obligors = [p for p in parties if (p.get("kind") or "borrower") == "borrower"]
    if not case.get("repayment_support_dependent"):
        return obligors
    providers = [p for p in parties if (p.get("kind") or "") in ("guarantor", "insurer")]
    return providers or obligors


def _party_industries(case: dict, case_industry: str) -> dict[str, str]:
    """``party_id -> industry_code`` for every party that STATED one.

    A party with no industry is deliberately absent rather than mapped to the
    transaction's: the two are different facts, and the fallback belongs at the
    point of use so a run record can still show which parties were assessed under
    a stated industry and which under the transaction's.
    """
    out: dict[str, str] = {}
    for party in case.get("parties") or []:
        code = (party.get("industry_code") or "").strip()
        if code and party.get("id"):
            out[party["id"]] = code
    return out


def _knowledge_codes(case: dict, case_industry: str) -> list[str]:
    """The memo's industry codes in the order its guides are read: the primary
    borrower's, then every other party's in case order, then the transaction's
    own; a party that stated none does what the transaction does."""
    parties = case.get("parties") or []
    # a party with no kind is a borrower, as `_repayment_source` reads it
    borrowers = [p for p in parties if (p.get("kind") or "borrower") == "borrower"]
    primary = next((p for p in borrowers if p.get("is_primary")),
                   borrowers[0] if borrowers else None)
    ordered = ([primary] if primary else []) + [p for p in parties if p is not primary]
    industries: list[str] = []
    for code in [(p.get("industry_code") or "").strip() or case_industry
                 for p in ordered] + [case_industry]:
        if code and code not in industries:
            industries.append(code)
    return industries


def _knowledge_sectors(case: dict, case_industry: str,
                       kpi_by_industry: dict) -> tuple[list[str], list[str]]:
    """The sectors whose knowledge-base guides this memo is drafted with, and
    the industries that map to none (ADR-0048).

    The primary borrower's industry comes first, then every other party's in
    case order, then the transaction's own; a party that stated none does what
    the transaction does. Each maps to its sector through the industry payload
    its KPI set already carries, so nothing more is read."""
    industries = _knowledge_codes(case, case_industry)
    sectors: list[str] = []
    unmapped: list[str] = []
    for code in industries:
        sector = ((kpi_by_industry.get(code) or {}).get("industry") or {}).get("sector_code")
        # a code no guide can be named by maps to none: the block route refuses
        # it, and that refusal would cost the memo every guide, the general one too
        if not isinstance(sector, str) or not _GUIDE_SECTOR_CODE.match(sector):
            unmapped.append(code)
        elif sector not in sectors:
            sectors.append(sector)
    return sectors, unmapped


def _knowledge_sub_industries(case: dict, case_industry: str, kpi_by_industry: dict) -> list[str]:
    """The sub-industries whose own guides the memo is drafted with too (D-24):
    each code of the memo's that is a sub-industry, not an industry filed at the
    first level, in the order `_knowledge_sectors` reads them."""
    out: list[str] = []
    for code in _knowledge_codes(case, case_industry):
        sector = ((kpi_by_industry.get(code) or {}).get("industry") or {}).get("sector_code")
        if (code and code not in out and isinstance(sector, str) and sector != code
                and _GUIDE_SECTOR_CODE.match(code) and _GUIDE_SECTOR_CODE.match(sector)):
            out.append(code)
    return out


def _knowledge_for_run(case: dict, case_industry: str, kpi_by_industry: dict) -> dict:
    """The knowledge-base block this run is drafted with, read ONCE here and
    frozen on the run (D-15). Every model call for the memo then sends it
    unchanged, so the provider can cache it.

    Fail-open, and said so: a guide that cannot be read never holds a memo
    back. The run starts without the block, its record says why in codes only,
    and the memo's trailer says it was drafted without the bank's guides."""
    sectors, unmapped = _knowledge_sectors(case, case_industry, kpi_by_industry)
    subs = _knowledge_sub_industries(case, case_industry, kpi_by_industry)
    record = {"status": "off", "text": "", "sha256": "", "chars": 0, "est_tokens": 0,
              "guides": [], "sectors": sectors, "unmapped_industries": unmapped}
    if subs:
        record["sub_industries"] = subs
    if not settings.knowledge_block_enabled:
        return record
    try:
        body = (resolver.fetch_knowledge_block(sectors, subs) if subs
                else resolver.fetch_knowledge_block(sectors))
        return _knowledge_outcome(record, body)
    except httpx.TimeoutException:
        reason, status = "timeout", None
    except httpx.TransportError:
        reason, status = "connection", None
    except ApiError as exc:
        reason, status = "http_error", exc.status
    except Exception:
        reason, status = "unreadable", None
    return _knowledge_unavailable(record, reason, status)


def _knowledge_outcome(record: dict, body) -> dict:
    """The run's record of the block the document service answered with."""
    guides = _block_guides(body)
    if guides is None:
        return _knowledge_unavailable(record, "unreadable")
    text, sha = body["text"], body["sha256"]
    if not text.strip():
        return {**record, "status": "empty"}
    if not guides:
        # text with no guide behind it could not be named in the memo
        return _knowledge_unavailable(record, "unreadable")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != sha:
        return _knowledge_unavailable(record, "sha_mismatch")
    return {**record, "status": "used", "text": text, "sha256": sha, "chars": len(text),
            "est_tokens": heuristic_count(text), "guides": guides}


def _block_guides(body) -> list[dict] | None:
    """`[{guide_id, name, version_no}]` from a block response, or None when the
    body is not one."""
    if not (isinstance(body, dict) and isinstance(body.get("text"), str)
            and isinstance(body.get("sha256"), str) and isinstance(body.get("guides"), list)):
        return None
    guides = [{"guide_id": g.get("guide_id"), "name": g.get("name"),
               "version_no": g.get("version_no")}
              for g in body["guides"] if isinstance(g, dict)]
    if len(guides) != len(body["guides"]) or not all(
            isinstance(g["guide_id"], str) and isinstance(g["name"], str)
            and type(g["version_no"]) is int for g in guides):
        return None
    return guides


def _knowledge_unavailable(record: dict, reason: str, http_status: int | None = None) -> dict:
    # codes only (D-9): never the words of the answer that failed
    log.warning("knowledge-base block not read (%s%s); the run starts without it",
                reason, f" {http_status}" if http_status else "")
    return {**record, "status": "unavailable", "reason": reason,
            **({"http_status": http_status} if http_status is not None else {})}


def _section_subjects(section: dict, case: dict) -> list[dict | None]:
    """One entry per job this configured section should produce.

    ``[None]`` means a single job with no named subject — the section is about the
    transaction, or covers its parties together in one commentary.
    """
    if section.get("commentary") != "per_entity":
        return [None]
    if section.get("subject") != "repayment_source":
        return [None]  # rejected at save time; belt and braces at runtime
    subjects = _repayment_source(case)
    # A single OBLIGOR needs no per-entity split: the memo is titled after that
    # borrower, so a heading repeating its name is noise above the section
    # heading. A single GUARANTOR or INSURER is the opposite case — the block is
    # about a different legal entity from the one the memo is titled after, so
    # collapsing it made the block silently claim to be the obligor's:
    #   "Assessment of Emirates Steel Industries PJSC (Steel)" over a block
    #   grounded on Emirates NBD PJSC's accounts.
    if len(subjects) == 1 and (subjects[0].get("kind") or "borrower") == "borrower":
        return [None]
    return list(subjects)


_PEER_ROW_KEYS = ("cam_id", "case_id", "party_name", "party_key", "party_kind",
                  "customer_ref", "industry_code", "sector_code", "basis", "column",
                  "fiscal_year", "year_end_month", "year_end_basis", "currency", "figures",
                  "signed_at")


def _peer_set(resolved: dict, case: dict, case_industry: str, kpi_by_industry: dict,
              settings_snapshot: dict, case_id: str, today) -> dict | None:
    """The portfolio peers each Financial Analysis block is compared with
    (ADR-0050), chosen ONCE and frozen on the run like the knowledge block: a
    retried, reconciled or regenerated block is compared with the same peers.

    None when the switch is off or the template has no Financial Analysis. When
    the output service cannot be read the set says so (`unavailable`), the run
    goes on, and each block prints one line saying the peers could not be read."""
    if settings_snapshot.get("peer_benchmark_enabled") is not True:
        return None
    section = next((s for s in resolved.get("sections") or []
                    if s.get("section_code") == peer_rules.SECTION_CODE), None)
    if section is None:
        return None
    # this transaction's own parties are never its peers: by the bank's customer
    # identifier where both carry one, else by name (cam.common.peers.same_borrower)
    exclude = [{"name": p.get("name") or "", "customer_ref": p.get("customer_ref") or ""}
               for p in case.get("parties") or []]
    if not any(peer_rules.party_key(p["name"]) ==
               peer_rules.party_key(case.get("borrower_name") or "") for p in exclude):
        exclude.append({"name": case.get("borrower_name") or "", "customer_ref": ""})
    exclude = [p for p in exclude if p["name"] or p["customer_ref"]]
    frozen = {"as_of": today.isoformat(), "window_months": peer_rules.WINDOW_MONTHS,
              "min_peers": peer_rules.MIN_PEERS, "max_listed": peer_rules.MAX_LISTED,
              "subjects": {}}
    fetched: dict[tuple[str, str], list[dict]] = {}
    try:
        # the sector each industry is in NOW, read once: a sector's peers are the
        # memos of the industries it holds today, whatever it held when they were read
        sector_of = {str(i.get("industry_code")): (i.get("sector_code") or "")
                     for i in resolver.fetch_published_industries()
                     if i.get("industry_code") and isinstance(i.get("sector_code") or "", str)}
        for subject in _section_subjects(section, case):
            key = (subject or {}).get("id") or ""
            industry = ((subject or {}).get("industry_code") or "").strip() or case_industry
            entry = (kpi_by_industry.get(industry) or {}).get("industry") or {}
            sector = sector_of.get(industry) or (
                entry.get("sector_code") if isinstance(entry.get("sector_code"), str) else "")
            # none published to read the mapping from: rows are found by the sector
            # recorded when each memo was read, as before
            in_sector = (sorted({code for code, s in sector_of.items() if sector and s == sector}
                                | ({industry} - {""})) if sector_of else [])
            pair = (industry, sector)
            if pair not in fetched:
                rows = ((resolver.fetch_peer_candidates(industry, sector, industry_codes=in_sector)
                         if in_sector else resolver.fetch_peer_candidates(industry, sector))
                        if industry or sector else [])
                # each row filed under its industry's sector as it stands today
                fetched[pair] = [{**row, "sector_code": sector_of.get(row.get("industry_code") or "",
                                                                      row.get("sector_code") or "")}
                                 for row in rows]
            group = peer_rules.peer_group(fetched[pair], industry_code=industry,
                                          sector_code=sector, case_id=case_id,
                                          exclude_keys=set(), exclude_parties=exclude,
                                          as_of=today)
            frozen["subjects"][key] = {
                "name": (subject or {}).get("name") or case.get("borrower_name", ""),
                "industry_code": industry, "industry_name": entry.get("industry_name") or "",
                "sector_code": sector, "sector_name": entry.get("sector_name") or "",
                "level": group["level"], "reason": group["reason"],
                "eligible": group["eligible"],
                "candidates": [{k: row.get(k) for k in _PEER_ROW_KEYS}
                               for row in group["candidates"]]}
    except Exception as exc:
        log.warning("portfolio peers could not be read for case %s (%s)", case_id,
                    type(exc).__name__)
        return {**frozen, "subjects": {}, "unavailable": True,
                "error_type": type(exc).__name__}
    return frozen


def _peers_detail(frozen: dict) -> dict:
    """`run.peers_selected`: which memos each block's peers came from. Counts and
    memo ids only: the names and figures are in the run's frozen set."""
    return {"unavailable": bool(frozen.get("unavailable")), "as_of": frozen.get("as_of"),
            "subjects": [{"subject_id": key, "level": entry.get("level", ""),
                          "industry_code": entry.get("industry_code", ""),
                          "sector_code": entry.get("sector_code", ""),
                          "candidates": len(entry.get("candidates") or []),
                          "cam_ids": sorted({r.get("cam_id") or "" for r in
                                             entry.get("candidates") or []})[:50]}
                         for key, entry in sorted((frozen.get("subjects") or {}).items())]}


def _external_query_specs(resolved: dict, case: dict) -> list[dict]:
    """Every query the resolved sections declare, fanned out per assessed party.

    A query naming ``{{subject_name}}`` is about THIS BLOCK's party, and a
    per-entity section drafts one block per party — so the guarantor's adverse
    media is screened against the guarantor, not against the obligor the memo is
    titled after. The parties are known here (``_section_subjects``), which is why
    the fan-out belongs at run creation rather than in the worker.

    Returns raw specs paired with the subject to resolve them against; the caller
    substitutes and de-duplicates.
    """
    out: list[dict] = []
    for section in resolved["sections"]:
        payload = section["prompt"]["payload"]
        if not payload.get("uses_external_context"):
            continue
        specs = payload.get("external_queries") or []
        if not specs:
            continue
        subjects = _section_subjects(section, case)
        for spec in specs:
            # A query that does not name the subject is collected ONCE for the
            # section, however many parties it is drafted for. This saves no
            # vendor call — the same words resolve to the same key for every
            # party, so de-duplication below would collapse them anyway. It is
            # here to say what the query IS: a question about the sector or the
            # transaction, asked once, not a question about a party that happens
            # to read the same for all of them.
            for subject in (subjects if external_queries.names_subject(spec) else [None]):
                out.append({"spec": spec, "subject": subject})
    return out


def _fetch_external_context(resolved: dict, case: dict, industry_name: str,
                            settings_snapshot: dict) -> dict[str, dict]:
    """Fetch each DISTINCT declared query once, and snapshot it keyed by query.

    Keyed by query rather than by connector kind, which is the whole change: a
    section then reads back only what IT asked for, instead of the pooled result
    of a borrower-and-industry screen that suited no section in particular.

    Still one fetch per distinct need, still snapshotted immutably onto the run.
    Sections that declare nothing keep the run-level default under a reserved
    ``default:`` key, so a bank that has not authored any queries yet sees no
    change at all.

    A per-run ceiling on DISTINCT queries is available and OFF by default
    (`connector_max_queries_per_run`, 0 = no cap). Where one is set, the
    questions taken are the first N in template order — deterministic and
    explainable, and stated here because "the earlier sections get their screens"
    is a real consequence an operator setting the cap should know about. A
    question the cap refuses is snapshotted with the stand-in that says no search
    was performed and why, exactly as a refused request or a missing key is: a
    budget that quietly shrinks a credit memo is worse than no budget (ADR-0027).
    """
    borrower = case.get("borrower_name", "")
    enabled = {"news": bool(settings_snapshot.get("connectors_news_enabled")),
               "search": bool(settings_snapshot.get("connectors_search_enabled"))}
    context: dict[str, dict] = {}
    # Read off the deployment settings, not the run's master-settings snapshot:
    # it is a spend ceiling on the platform's egress, which sits beside the item
    # cap and the timeout rather than with the business-admin levers.
    budget = max(0, int(getattr(settings, "connector_max_queries_per_run", 0) or 0))

    def within_budget() -> bool:
        return not budget or len(context) < budget

    declared = _external_query_specs(resolved, case)
    for item in declared:
        subject = item["subject"] or {}
        # Only the tokens a query may use (external_queries.QUERY_TOKENS), and the
        # subject's own industry where it stated one — the same rule the prompt
        # resolution follows, so an FI guarantor is screened as a bank.
        placeholders = {
            "borrower_name": borrower,
            "subject_name": subject.get("name") or borrower,
            "industry_name": subject.get("industry_name") or industry_name,
            "exposure_countries": worker.render_country_codes(
                case.get("exposure_countries") or []),
            # WHAT KIND of application this is, from the `review_type` code
            # list. It was bound to the coverage SEGMENT, which can only be
            # corporate/institutional/privileged — so the four shipped prompts
            # branching on "annual review", "renewal" or "NTB" tested a value
            # that could never hold any of them.
            "case_type": (case.get("review_type_label")
                          or case.get("review_type", "")),
            "relationship": case.get("relationship", ""),
            "presentation_currency": worker.display_currency(
                (resolved.get("presentation") or {}).get("currency")),
            "today": utcnow().strftime("%Y-%m-%d"),
        }
        for query in external_queries.resolve([item["spec"]], placeholders):
            if query["key"] in context or not enabled.get(query["kind"]):
                continue
            entry = {"kind": query["kind"], "query": query["query"],
                     "recency_days": query["recency_days"],
                     "max_items": query["max_items"]}
            if within_budget():
                entry["docs"] = resolver.fetch_connector_context(
                    query["kind"], borrower, industry_name,
                    max_items=query["max_items"], query=query["query"],
                    recency_days=query["recency_days"])
            else:
                # Refused by the run's query budget. Snapshotted anyway, with the
                # disclosure: a section that asked a question and got silence
                # would draft as though it had screened and found nothing.
                log.warning("run query budget of %d reached; not searching %r "
                            "(%s) and disclosing it", budget, query["query"],
                            query["kind"])
                entry["docs"] = resolver.unsearched_context(
                    query["kind"], borrower, industry_name, query["query"],
                    resolver.OVER_BUDGET)
                entry["over_budget"] = True
            context[query["key"]] = entry

    # The run-level default, for the sections that declared nothing of their own.
    # Skipped entirely when every opted-in section has its own queries: the
    # default exists for backward compatibility, not as a fifth search nobody
    # asked for.
    if any(s["prompt"]["payload"].get("uses_external_context")
           and not (s["prompt"]["payload"].get("external_queries") or [])
           for s in resolved["sections"]):
        for kind in ("news", "search"):
            if not enabled[kind]:
                continue
            entry = {"kind": kind, "query": "", "recency_days": None,
                     "max_items": None}
            if within_budget():
                entry["docs"] = resolver.fetch_connector_context(
                    kind, borrower, industry_name)
            else:
                log.warning("run query budget of %d reached; not performing the "
                            "run-level %s screen and disclosing it", budget, kind)
                entry["docs"] = resolver.unsearched_context(
                    kind, borrower, industry_name, "", resolver.OVER_BUDGET)
                entry["over_budget"] = True
            context[f"{external_queries.DEFAULT_KEY_PREFIX}{kind}"] = entry
    return context


@app.post("/api/runs", status_code=202)
def create_run(body: RunCreate, request: Request,
               principal: Principal = Depends(require("generate:run"))):
    case = resolver.fetch_case(body.case_id)
    if is_own_scoped(principal.roles) and case.get("created_by") != principal.username:
        raise ApiError.forbidden("not your case")

    # FR-D07: bursts are ACCEPTED and QUEUED, not rejected. The run is created
    # 'queued' and the worker's run-level admission promotes it to 'running' when a
    # concurrency slot frees (max_concurrent_runs, with a per-user fairness cap).
    # The transaction's own axes pick the section prompts: an industry- or
    # product-specific prompt where the bank has authored one, the base otherwise.
    # A party that does not do what the transaction does brings its own industry,
    # so the resolution also carries that party's wording for every section.
    case_industry = case.get("industry_code", "")
    party_industries = _party_industries(case, case_industry)
    resolved = resolver.fetch_resolved_template(
        body.template_key, case_industry, case.get("products") or [],
        sorted(set(party_industries.values()) - {case_industry}))
    cps = _cps_input(body, resolved)
    _assert_template_covers(resolved["template"], case)
    kpi = resolver.fetch_kpi_set(case_industry) if case_industry else {}
    # One KPI/industry resolution per DISTINCT industry on the file, not per party:
    # three guarantors in shipping cost one lookup. The transaction's own entry is
    # already resolved above.
    kpi_by_industry = {case_industry: kpi} if case_industry else {}
    for code in sorted(set(party_industries.values())):
        if code and code not in kpi_by_industry:
            kpi_by_industry[code] = resolver.fetch_kpi_set(code)
    # ADR-0048: the bank's knowledge-base guides for this memo's sectors, read
    # ONCE and frozen on the run, so every model call for the memo starts with
    # the same block (D-15). It never stops a run; the record says why.
    knowledge = _knowledge_for_run(case, case_industry, kpi_by_industry)
    # D-23: each call's document text is the model's own window, where its
    # provider reports one, not a platform setting. The settings' figure stays
    # only for a model that reports nothing (the offline one among them).
    window = resolver.fetch_genai_config().get("context_window_tokens")
    model_budget = (G.window_budget_chars(window, len(knowledge.get("text") or ""))
                    if window else None)
    # FR-D09: the deviation checklist this transaction is assessed against —
    # resolved ONCE and snapshotted, so the memo's deviations are reproducible
    # even after the credit-policy master moves on.
    # Every country of exposure, not just the primary: each one's country policy
    # applies, and resolving only the first would report its checks as the whole
    # checklist.
    checklist = resolver.fetch_checklist(
        ",".join(case.get("exposure_countries") or []),
        case.get("products") or [],
        case.get("industry_code", ""))
    documents = resolver.fetch_case_documents(body.case_id)
    # D-25: a scanned PDF counts as present when the model may read it as the file
    scans = _files_on()
    tags = _case_tags(documents, scans=scans)
    # ADR-0010: risk-acceptance criteria come from the sheet(s) uploaded against
    # this case, read once here and snapshotted, so the memo's deviations stay
    # reproducible even if the document is later replaced or retention-swept.
    rac_criteria, rac_sources = _uploaded_rac_criteria(
        documents, tags, case.get("parties") or [], resolved.get("agent_rules") or {},
        knowledge_block=knowledge["text"],
        budget=model_budget or _run_number(resolved.get("settings") or {},
                                           "grounding_budget_chars"))
    checklist["rac_criteria"] = rac_criteria

    # FR-C09/FR-D05: completeness against the template's required set
    missing = [code for code in resolved["template"].get("required_doc_types", [])
               if code not in tags]
    # A required doctype IS on the case, on a document nothing could be read
    # from. That is a different disclosure from an absent document — the
    # committee is entitled to know the audited financials were uploaded and
    # arrived as an image — so the two are told apart here and stay apart all
    # the way into the memo's gap trailer.
    unreadable = _unreadable_tags(documents, scans=scans)
    if missing and not body.proceed_with_gaps:
        # The refusal NAMES what is missing (CPS Theme A4), so a caller can ask for
        # each document rather than guess: `missing` the required types not on the
        # case, `unreadable` those present on a file nothing could be read from.
        raise ApiError(409, "conflict",
                       "required documents are missing; set proceed_with_gaps to continue",
                       {"missing": sorted(c for c in missing if c not in unreadable),
                        "unreadable": sorted(c for c in missing if c in unreadable)})
    gaps = [{"doctype_code": code,
             "kind": "unreadable" if code in unreadable else "missing",
             "reason": (f"present but unreadable — no text could be extracted from "
                        f"{', '.join(unreadable[code])} (OCR is off or unavailable)"
                        if code in unreadable
                        else "required by template, not present on case")}
            for code in missing]

    # applied preference profile (FR-B02): per-run override beats user profile
    if body.preference_override:
        prefs = {**body.preference_override, "source": "override"}
    else:
        profile = resolver.fetch_user_preferences(request.headers.get("Authorization", ""))
        prefs = {k: profile[k] for k in ("tonality", "structure_bias", "table_usage", "length")}
        prefs["source"] = "org_default" if profile.get("scope") == "org_default" else "user"

    master_versions = {
        "template": resolved["template_version"],
        "prompts": {s["section_code"]: s["prompt"]["version"] for s in resolved["sections"]},
        # WHICH prompt master each section used. A version number alone stopped
        # being an answer once a section can be served by its base prompt or by an
        # industry/product variant — "v3" does not say v3 of what.
        "prompt_keys": {s["section_code"]: s["prompt"].get("key", s["section_code"])
                        for s in resolved["sections"]},
        # ...and the prompts a PARTY's own industry brought in, where they differ
        # from the transaction's. Only differing sections appear, so this is empty
        # on a file whose parties all do what the transaction does.
        "prompts_by_industry": {
            code: {s["section_code"]: {"key": entry["key"], "version": entry["version"]}
                   for s in resolved["sections"]
                   for c, entry in (s.get("prompt_by_industry") or {}).items() if c == code}
            for code in sorted({c for s in resolved["sections"]
                                for c in (s.get("prompt_by_industry") or {})})},
        "global_rules": (resolved.get("global_rules") or {}).get("version"),
        "agent_rules": {role: entry["version"]
                        for role, entry in (resolved.get("agent_rules") or {}).items()},
        "doctypes": resolved.get("doctype_master_versions", {}),
        "kpi_set": kpi.get("kpi_set_version"),
        # The policy half is master VERSIONS; the RAC half is DOCUMENT IDENTITY,
        # because a document has no version number and a doc_id alone dangles
        # once the file is deleted. Hash plus party plus criterion count is what
        # lets an auditor say which sheet the memo was judged against.
        "checklist": {**checklist.get("master_versions", {}),
                      "rac_documents": rac_sources},
        # WHICH knowledge-base guides, at which versions, drafted this memo
        # (ADR-0048). The block's text is kept in the resolution alone.
        "knowledge": {k: v for k, v in knowledge.items() if k != "text"},
    }
    # External connectors are borrower/sector-scoped, so fetch each enabled one
    # ONCE per run (not once per section) and snapshot it into the immutable
    # resolution: this makes disclosure deterministic (independent of what the
    # model later writes) and avoids duplicate vendor calls across sections.
    #
    # The settings are held to the table of limits here, once, before anything
    # uses them (ADR-0046): a value an unchecked bundle import stored is run on
    # its bound or its default, never as stored, and the run records what it
    # was given in its place. A value inside is read as the save reads it, so a
    # stored "2" leaves as the 2 the save would have stored, with nothing
    # recorded; one the save would store as it is leaves the dict as it came.
    settings_snapshot, settings_clamped = limits.clamp_run_settings(
        resolved.get("settings", {}))
    if model_budget:
        settings_snapshot = {**settings_snapshot, "grounding_budget_chars": model_budget,
                             "grounding_budget_source": "model_window"}
    industry_name = (kpi.get("industry") or {}).get("industry_name", "")
    # The application kind as the bank WORDS it ("Annual Review — unchanged
    # basis"), not its code, because the prompts branch on prose. Resolved once
    # here and carried on `case` so the query builder and the snapshot agree.
    review_type_label = ""
    if case.get("review_type"):
        review_type_label = resolver.fetch_codelist_labels("review_type").get(
            case["review_type"], "")
    case["review_type_label"] = review_type_label
    connector_context: dict[str, dict] = {}
    if any(s["prompt"]["payload"].get("uses_external_context") for s in resolved["sections"]):
        connector_context = _fetch_external_context(resolved, case, industry_name,
                                                    settings_snapshot)

    presentation = _presentation_basis(body)
    # ADR-0050: the portfolio peers, read once and frozen with everything else
    peer_set = _peer_set(resolved, case, case_industry, kpi_by_industry, settings_snapshot,
                         body.case_id, utcnow().date())

    resolution = {
        "template": resolved["template"], "sections": resolved["sections"],
        "global_rules": resolved.get("global_rules"),
        "agent_rules": resolved.get("agent_rules", {}),
        "settings": settings_snapshot,
        "kpis": kpi.get("kpis", []),
        "industry_name": industry_name,
        # Per-industry KPI frameworks and names, so a per-entity block is written
        # under ITS OWN party's industry. The transaction's entry is included, so
        # a lookup needs no special case for the obligor.
        "kpis_by_industry": {code: (entry or {}).get("kpis") or []
                             for code, entry in kpi_by_industry.items()},
        "industry_names": {code: ((entry or {}).get("industry") or {}).get("industry_name", "")
                           for code, entry in kpi_by_industry.items()},
        "case": {"segment": case.get("segment", ""),
                 "relationship": case.get("relationship", ""),
                 # the KIND of application, which `{{case_type}}` resolves from.
                 # Snapshotted as the code AND the label: the prompts branch on
                 # prose ("an annual review or renewal", "NTB or a new-money
                 # proposal"), so the label is what they should read — the same
                 # rule `{{industry_name}}` already follows.
                 "review_type": case.get("review_type", ""),
                 "review_type_label": review_type_label,
                 "exposure_countries": list(case.get("exposure_countries") or []),
                 "products": case.get("products") or [],
                 "group_proposal": bool(case.get("group_proposal")),
                 "borrowers": [b.get("name") for b in (case.get("borrowers") or [])],
                 # structure and third-party support: snapshotted like everything
                 # else the memo is written against, so a later edit to the
                 # transaction cannot change what a finalised memo was assessing
                 "structured_transaction": bool(case.get("structured_transaction")),
                 "has_guarantor": bool(case.get("has_guarantor")),
                 "has_insurance": bool(case.get("has_insurance")),
                 "guarantor_count": int(case.get("guarantor_count") or 0),
                 "insurer_count": int(case.get("insurer_count") or 0),
                 "guarantors": list(case.get("guarantors") or []),
                 "insurers": list(case.get("insurers") or []),
                 "repayment_support_dependent": bool(case.get("repayment_support_dependent"))},
        "checklist": _checklist_items(checklist),
        # True when master-config was unreachable: an empty checklist then means
        # "not assessed", which the memo must disclose rather than pass over
        "checklist_unavailable": bool(checklist.get("unavailable")),
        "connector_context": connector_context,
        # the currency the memo is stated in and the rates used to reach it —
        # snapshotted so the memo stays reproducible when rates move
        "presentation": presentation,
        # the knowledge-base block, frozen for the memo's life: a regenerated or
        # retried section sends the same bytes as the first draft (D-15)
        "knowledge": knowledge,
    }
    if settings_clamped:
        # only where something was clamped, which the run's audit check reads
        resolution["settings_clamped"] = settings_clamped
    if peer_set is not None:
        resolution["peers"] = peer_set
    if cps is not None:
        # ADR-0054: frozen on the immutable resolution, like the knowledge block
        resolution["cps_input"] = cps
    rule_based = [{"label": src["label"], "reason": src["reason"]} for src in rac_sources
                  if src.get("read") == "rule_based"]
    if rule_based:
        # every risk-acceptance sheet the model did not read, for the trailer
        resolution["rac_rule_based"] = rule_based
    unreadable_refs = _unreadable_refs(documents, scans=scans)

    with SessionLocal() as db:
        run = Run(case_id=body.case_id, template_key=body.template_key,
                  created_by=principal.username, correlation_id=get_correlation_id(),
                  borrower_name=case.get("borrower_name", ""),
                  # the portfolio dimensions, snapshotted like every other credit
                  # fact: re-segmenting the case later cannot change what this
                  # memo was drafted under
                  segment=case.get("segment", "") or "",
                  industry_code=case.get("industry_code", "") or "",
                  applied_preferences=prefs, master_versions=master_versions,
                  resolution=resolution, gaps=gaps, proceed_with_gaps=body.proceed_with_gaps,
                  presentation_currency=presentation["currency"],
                  exchange_rates=presentation["rates"],
                  # the events this run writes for its audit check (ADR-0045)
                  audit_contract=auditcheck.AUDIT_CONTRACT)
        db.add(run)
        db.flush()  # populate run.id before the section rows reference it
        all_codes = [s["section_code"] for s in resolved["sections"]]
        sections = []
        cps_skip = (cps or {}).get("skip") or {}
        for s in resolved["sections"]:
            include_if = s.get("include_if_doctype")
            conditional_skip = (bool(include_if) and include_if not in tags
                                and not s.get("mandatory"))
            skipped = conditional_skip or s["section_code"] in cps_skip
            input_docs = []
            for code in s["prompt"]["payload"].get("source_doc_types", []):
                input_docs += tags.get(code, [])
            # section interlinking (FR-D08): depends_on_all -> every other section
            # (the exec-summary case); otherwise the explicit, valid depends_on set
            if s.get("depends_on_all"):
                deps = [c for c in all_codes if c != s["section_code"]]
            else:
                deps = [c for c in (s.get("depends_on") or [])
                        if c in all_codes and c != s["section_code"]]
            # ADR-0011: the format's Policy Exception / Breaches section is
            # RENDERED from the deviation verdicts, not drafted. It becomes a
            # `policy` job, and its EVIDENCE is the template's own declared
            # depends_on like any other section's (ADR-0013).
            #
            # It used to be computed here as "every other Part II section", which
            # is why no Part II section could consume its output: declaring that
            # edge made a cycle. Worse, the computed set bypassed the template
            # validator that rejects a cyclic graph, so a cycle deadlocked the run
            # in silence instead of failing the save.
            if s["section_code"] == worker.POLICY_SECTION_CODE:
                job = SectionJob(
                    run_id=run.id, section_code=s["section_code"], kind="policy",
                    name=s["prompt"]["payload"].get("section_name", s["section_code"]),
                    order_no=s["order"], prompt_version=s["prompt"]["version"],
                    prompt_key=s["prompt"].get("key") or s["section_code"],
                    fixed_format=True, part=s.get("part") or "",
                    length_guidance=s.get("length_guidance") or "",
                    input_docs=input_docs, depends_on=deps,
                    status="skipped" if s["section_code"] in cps_skip else "queued",
                    skip_reason=cps_skip.get(s["section_code"]))
                db.add(job)
                sections.append(job)
                continue

            # FR-D12: a section configured for per-entity commentary produces one
            # job per assessed party, each grounded on that party's own documents.
            for subject in _section_subjects(s, case):
                # the prompt THIS party's block is drafted from: its own industry's
                # wording where the bank has published one, the section's otherwise
                job_prompt = (s.get("prompt_by_industry") or {}).get(
                    (subject or {}).get("industry_code") or "") or s["prompt"]
                subject_docs = input_docs
                unread = [r for code in s["prompt"]["payload"].get("source_doc_types", [])
                          for r in unreadable_refs.get(code, [])]
                if subject:
                    # A party's block is written from that party's papers plus the
                    # ones filed against the transaction as a whole; another
                    # party's documents are withheld, which is the point.
                    sid = subject.get("id") or ""
                    subject_docs = [d for d in input_docs
                                    if not d.get("party_id") or d.get("party_id") == sid]
                    unread = [d for d in unread
                              if not d.get("party_id") or d.get("party_id") == sid]
                job = SectionJob(
                    run_id=run.id, section_code=s["section_code"],
                    name=s["prompt"]["payload"].get("section_name", s["section_code"]),
                    order_no=s["order"], prompt_version=job_prompt["version"],
                    prompt_key=job_prompt.get("key") or s["section_code"],
                    fixed_format=bool(s.get("fixed_format")),
                    part=s.get("part") or "",
                    subject_id=(subject or {}).get("id") or "",
                    subject_name=(subject or {}).get("name") or "",
                    subject_kind=(subject or {}).get("kind") or "",
                    # the industry this block is written under: the subject's own
                    # where it stated one, otherwise the transaction's
                    subject_industry=(subject or {}).get("industry_code") or "",
                    length_guidance=s.get("length_guidance") or "",
                    input_docs=subject_docs, depends_on=deps,
                    # files of this section's doctypes nothing could be read
                    # from, named in its sources and the gap trailer (D-19)
                    grounding={"unreadable": unread} if unread else {},
                    status="skipped" if skipped else "queued",
                    skip_reason=(cps_skip[s["section_code"]] if s["section_code"] in cps_skip
                                 else f"conditional section: no '{include_if}' document on the case"
                                 if skipped else None))
                db.add(job)
                sections.append(job)
        # Long documents (D-19): a reading set, made now, for each document that
        # does not fit the budget of a section that uses it, so the reading runs
        # while other sections draft. Planned on the listing's lengths alone.
        planned = _plan_run_readings(db, run, sections, documents)
        db.commit()
        run_dict = run.to_dict(sections)
        planned_events = [(detail, waiting) for detail, waiting in planned]

    started_detail = {"template_key": body.template_key, "master_versions": master_versions,
                      "applied_preferences": prefs, "gaps": gaps,
                      "sections": [s["section_code"] for s in run_dict["sections"]],
                      "audit_contract": auditcheck.AUDIT_CONTRACT}
    if cps is not None:
        started_detail["cps_input"] = cps_input_summary(cps)
    audit.emit(settings, action="run.started", entity_type="run", entity_id=run_dict["id"],
               # The borrower, so a search for the name finds the run and not
               # only the case (ADR-0029). One labelled event per entity is
               # enough for the resolver to name it.
               entity_label=case.get("borrower_name", ""),
               principal=principal, case_id=body.case_id, run_id=run_dict["id"],
               detail=started_detail)
    for detail, waiting in planned_events:
        worker.emit_reading_planned(run_dict["id"], body.case_id, detail, waiting)
    if peer_set is not None:
        # whose signed figures this memo will be set beside (ADR-0050)
        audit.emit(settings, action="run.peers_selected", entity_type="run",
                   entity_id=run_dict["id"], case_id=body.case_id, run_id=run_dict["id"],
                   detail=_peers_detail(peer_set))
    if settings_clamped:
        # Once, by the service, which chose the value the run was given: the
        # case's readers see that the run did not use what was stored. Rule R9
        # of the run's audit check expects exactly this one event.
        audit.emit(settings, action="run.limit_clamped", entity_type="run",
                   entity_id=run_dict["id"], case_id=body.case_id, run_id=run_dict["id"],
                   detail={"settings_clamped": settings_clamped})
    resolver.update_case_status(body.case_id, "generating")
    return run_dict


def _plan_run_readings(db, run: Run, jobs: list[SectionJob],
                       documents: list[dict]) -> list[tuple[dict, list[str]]]:
    """The run-start pre-plan (D-19, 3.1): for each drafted section, the lengths
    of its documents (from the listing's `text_chars`), its target-market block
    and its external material, against the run's budget. A document longer than
    its share for at least one section gets one reading set, targeted at every
    section that maps it; only the sections that need it now wait for it.
    Dependency outputs are left out: they are not written yet. A document the
    listing gives no length for is planned when its section is claimed."""
    by_id = {d.get("id"): d for d in documents if isinstance(d, dict)}
    resolution = run.resolution or {}
    budget = worker._grounding_setting(run, "grounding_budget_chars")
    max_facts = worker._grounding_setting(run, "grounding_max_facts")
    external = [len(d.get("text") or "") for _k, d in
                external_queries.snapshot_docs(resolution.get("connector_context") or {})]
    from cam.common.rac import render_parameters
    rac_items = [c for c in resolution.get("checklist") or [] if c.get("kind") == "rac"]
    sections = {s["section_code"]: s for s in resolution.get("sections") or []}
    # flushed first: a column default (kind "initial", grounding {}) is only set
    # when the row is written, and the jobs need their ids to wait on readings
    db.flush()
    drafted = [j for j in jobs if j.kind == "initial" and j.status != "skipped"]
    waiting: dict[str, list[SectionJob]] = {}
    for job in drafted:
        sizes = {}
        for ref in job.input_docs or []:
            chars = (by_id.get(ref.get("doc_id")) or {}).get("text_chars")
            if isinstance(chars, int) and not isinstance(chars, bool) and chars >= 0:
                sizes[ref["doc_id"]] = chars
        if not sizes:
            continue
        payload = ((sections.get(job.section_code) or {}).get("prompt") or {}).get(
            "payload") or {}
        others: list[int] = []
        if payload.get("uses_rac_parameters"):
            own = [c for c in rac_items if not job.subject_name or not c.get("party_name")
                   or c.get("party_name") == job.subject_name]
            others.append(len(render_parameters(own) or ""))
        if payload.get("uses_external_context"):
            others += external
        if (resolution.get("cps_input") or {}).get("text"):
            # ADR-0054: the CPS figures are sent whole to every drafted section
            others.append(len(resolution["cps_input"]["text"]))
        for doc_id in G.reading_needs(sizes, others, budget=budget, max_facts=max_facts):
            waiting.setdefault(doc_id, []).append(job)
    planned: list[tuple[dict, list[str]]] = []
    for doc_id, needing in waiting.items():
        doc = by_id.get(doc_id) or {}
        ref = next(r for j in needing for r in j.input_docs or [] if r.get("doc_id") == doc_id)
        targets: dict[str, dict] = {}
        for job in drafted:
            if job.section_code not in targets and any(
                    r.get("doc_id") == doc_id for r in job.input_docs or []):
                targets[job.section_code] = worker.section_focus(
                    resolution, job.section_code, job.subject_industry or "")
        set_jobs, detail = worker.create_reading_set(
            db, run, ref, sha256=doc.get("extract_sha256"), text_chars=doc.get("text_chars") or 0,
            part_chars=budget, cause="run_start", sections=list(targets.values()))
        ids = [j.id for j in set_jobs]
        for job in needing:
            g = dict(job.grounding or {})
            g["waits_for"] = list(dict.fromkeys(list(g.get("waits_for") or []) + ids))
            job.grounding = g
        jobs_needing = [j.id for j in needing]
        planned.append((detail, jobs_needing))
    return planned


def _load_run(db, run_id: str, principal: Principal) -> Run:
    run = db.get(Run, run_id)
    if not run:
        raise ApiError.not_found("run")
    if is_own_scoped(principal.roles) and run.created_by != principal.username \
            and not principal.is_service:
        raise ApiError.forbidden("not your run")
    return run


@app.get("/api/runs/usage/summary")
def usage_summary(principal: Principal = Depends(require("audit:read"))):
    # BRD FR-F06: business admins and auditors only
    if not (principal.can("masters:settings") or principal.can("audit:export")):
        raise ApiError.forbidden("usage summary is for business-admin/auditor roles")
    with SessionLocal() as db:
        runs = db.scalar(select(func.count()).select_from(Run)) or 0
        jobs = list(db.scalars(select(SectionJob)).all())
    # the memo-level reconcile phase and the reading pass are not sections; their
    # token cost is real and still counted, but they are excluded from the
    # section / failure tallies (D-19)
    section_jobs = [j for j in jobs if j.kind not in ("reconcile", worker.READING_KIND)]
    return {"runs": runs, "sections": len(section_jobs),
            "tokens_in": sum(j.tokens_in for j in jobs),
            "tokens_out": sum(j.tokens_out for j in jobs),
            # the claims a section spent waiting for a reading are not retries
            "retries": sum(max(0, j.attempts - 1 - int((j.grounding or {}).get("waits") or 0))
                           for j in jobs if j.kind == "initial"),
            "regenerations": sum(1 for j in jobs if j.kind == "regeneration"),
            "failed_sections": sum(1 for j in section_jobs if j.status == "failed")}


# ---- in-app notifications (run completion) --------------------------------

@app.get("/api/notifications")
def list_notifications(unread_only: bool = False, limit: int = 50,
                       principal: Principal = Depends(current_principal)):
    """The caller's own notifications, newest first, with the unread count."""
    with SessionLocal() as db:
        q = select(Notification).where(Notification.username == principal.username)
        if unread_only:
            q = q.where(Notification.read.is_(False))
        rows = list(db.scalars(
            q.order_by(Notification.created_at.desc()).limit(max(1, min(limit, 200)))).all())
        unread = db.scalar(select(func.count()).select_from(Notification).where(
            Notification.username == principal.username, Notification.read.is_(False))) or 0
    return {"notifications": [n.to_dict() for n in rows], "unread": unread}


@app.post("/api/notifications/read-all")
def mark_all_notifications_read(principal: Principal = Depends(current_principal)):
    with SessionLocal() as db:
        rows = list(db.scalars(select(Notification).where(
            Notification.username == principal.username,
            Notification.read.is_(False))).all())
        for n in rows:
            n.read = True
        db.commit()
    return {"status": "ok", "marked": len(rows)}


@app.post("/api/notifications/{notification_id}/read")
def mark_notification_read(notification_id: str,
                           principal: Principal = Depends(current_principal)):
    with SessionLocal() as db:
        n = db.get(Notification, notification_id)
        if not n or n.username != principal.username:
            raise ApiError.not_found("notification")
        n.read = True
        db.commit()
    return {"status": "ok"}


@app.get("/api/analytics/runs")
def runs_analytics(days: int = 90,
                   principal: Principal = Depends(require("analytics:read"))):
    """The portfolio view: what the bank has drafted, by segment and industry.

    Gated on `analytics:read`, not `case:read`. This returns segment x industry
    AGGREGATES and never a borrower name or a line of memo text, so a business
    administrator can read the bank's throughput without also acquiring the
    record-level surface — a document's extracted text, the retrieval corpus —
    that `case:read` carries and that a maker-checker participant in master
    configuration has no need-to-know for.

    Read-scoped the same way /api/runs is: an analyst sees their own runs, every
    other holder sees all of them, so the dashboard cannot become a way to count
    cases the caller could not otherwise reach. The scope is returned so the page
    can say whose numbers these are rather than implying they are the bank's.

    Loads only the columns the summary needs. A section's `content` is the memo
    itself; pulling it here to count how many sections there were would read the
    whole corpus into memory.
    """
    if days < 1 or days > 3650:
        raise ApiError(422, "invalid", "days must be between 1 and 3650")
    since = utcnow() - timedelta(days=days)
    with SessionLocal() as db:
        # nor the resolution, which holds the frozen knowledge-base block (D-15)
        q = select(Run).options(defer(Run.resolution)).where(Run.created_at >= since)
        own = is_own_scoped(principal.roles)
        if own:
            q = q.where(Run.created_by == principal.username)
        runs = list(db.scalars(q.order_by(Run.created_at.desc())).all())
        by_run: dict[str, list[dict]] = {r.id: [] for r in runs}
        if runs:
            columns = (SectionJob.run_id, SectionJob.status, SectionJob.kind,
                       SectionJob.tokens_in, SectionJob.tokens_out,
                       SectionJob.untraceable, SectionJob.checks, SectionJob.agent_trace)
            for row in db.execute(select(*columns).where(
                    SectionJob.run_id.in_(list(by_run)))).all():
                by_run[row.run_id].append({
                    "status": row.status, "kind": row.kind,
                    "tokens_in": row.tokens_in, "tokens_out": row.tokens_out,
                    "untraceable": row.untraceable, "checks": row.checks,
                    "agent_trace": row.agent_trace})
        facts = [analytics.run_facts(run, by_run[run.id]) for run in runs]

    summary = analytics.summarise(
        facts, scope="own" if own else "all",
        segment_labels=_codelist_labels("segment"),
        industry_labels=_industry_labels())
    return {"generated_at": iso(utcnow()), "window_days": days, **summary}


def fetch_memo_lifecycle(days: int, auth: str) -> tuple[dict | None, str]:
    """The output service's memo-lifecycle aggregate, or (None, reason).

    Review happens in the output service, so which memos were finalised, who
    edited them and how long it took are not facts this service holds. Fetched
    rather than duplicated.

    Returns the REASON on failure instead of an empty dict, because every rule
    that needs this moves to "could not be assessed" and has to say why. A
    dashboard that silently drops a rule when a service blinks reads exactly like
    a clean bill of health.

    The caller's own token is forwarded, so an analyst's request stays own-scoped
    on the far side too — the aggregate names who edited what.
    """
    try:
        with gateway_client(settings, timeout=15.0) as client:
            resp = client.get(f"/api/cams/lifecycle?days={days}",
                              headers={**gateway_headers(settings),
                                       **({"Authorization": auth} if auth else {})})
        if resp.status_code >= 400:
            return None, f"HTTP {resp.status_code}"
        return resp.json(), ""
    except Exception as exc:  # pragma: no cover - network failure path
        # Logged, not only returned. The panel degrades honestly either way, but a
        # reader seeing "the output service did not answer" cannot tell a service
        # that is down from a bug in this function — and the first version of this
        # call raised NameError on a missing import for exactly that reason.
        log.warning("memo lifecycle unavailable for the findings dashboard",
                    exc_info=True)
        return None, type(exc).__name__


@app.get("/api/analytics/findings")
def runs_findings(request: Request, days: int = 90,
                  principal: Principal = Depends(require("analytics:read"))):
    """What, in this window, somebody should do something about.

    The companion of `/api/analytics/runs` rather than a replacement for it: that
    endpoint answers "what has the bank drafted, by segment and industry", and this
    one answers "what needs attention". They are different questions and the old
    dashboard tried to serve the second with the first — run counts, token spend
    and a median draft time of eighteen seconds, none of which anyone acts on.

    Gated on `analytics:read` like its sibling, and own-scoped for an analyst. The
    findings name BORROWERS, which the aggregate endpoint deliberately does not —
    but a finding whose records cannot be opened is a rumour, and the same gate
    already lets an auditor read every event in the trail with its actor. An
    analyst sees only their own transactions either way.
    """
    if days < 1 or days > 3650:
        raise ApiError(422, "invalid", "days must be between 1 and 3650")
    since = utcnow() - timedelta(days=days)
    with SessionLocal() as db:
        # Named columns, plus `resolution` for its `case` snapshot — the six
        # intake facts the book needs live only in that blob. Parity with
        # /api/analytics/runs, which loads whole Run rows today; the improvement
        # available to both is denormalising those flags onto `runs` the way
        # `segment` and `industry_code` already are.
        cols = (Run.id, Run.status, Run.created_at, Run.created_by, Run.borrower_name,
                Run.segment, Run.industry_code, Run.gaps, Run.resolution)
        q = select(*cols).where(Run.created_at >= since)
        own = is_own_scoped(principal.roles)
        if own:
            q = q.where(Run.created_by == principal.username)
        rows = db.execute(q.order_by(Run.created_at.desc())).all()

        facts, names, section_names = [], {}, {}
        for r in rows:
            resolution = r.resolution or {}
            case = resolution.get("case") or {}
            names[r.id] = r.borrower_name or r.id[:8]
            # The section's own name, taken from the prompt version this run was
            # drafted against rather than from today's master: a section renamed
            # since should read on this screen the way it read when it was written.
            for sec in resolution.get("sections") or []:
                label = ((sec.get("prompt") or {}).get("payload") or {}).get("section_name")
                if sec.get("section_code") and label:
                    section_names.setdefault(sec["section_code"], label)
            facts.append({
                "run_id": r.id, "status": r.status, "segment": r.segment,
                "industry_code": r.industry_code, "gaps": r.gaps or [],
                "relationship": case.get("relationship") or "",
                "exposure_countries": list(case.get("exposure_countries") or []),
                "products": list(case.get("products") or []),
                "group_proposal": bool(case.get("group_proposal")),
                "structured_transaction": bool(case.get("structured_transaction")),
                "has_guarantor": bool(case.get("has_guarantor")),
                "has_insurance": bool(case.get("has_insurance")),
                "sections": [],
            })
        by_run = {f["run_id"]: f for f in facts}
        if facts:
            # section_code and error are needed here and are NOT loaded by the
            # aggregate endpoint: a finding has to name the section, and a failed
            # block has to carry its reason.
            scols = (SectionJob.run_id, SectionJob.section_code, SectionJob.status,
                     SectionJob.kind, SectionJob.error, SectionJob.untraceable,
                     SectionJob.checks)
            for row in db.execute(select(*scols).where(
                    SectionJob.run_id.in_(list(by_run)))).all():
                if row.kind in ("reconcile", worker.READING_KIND):
                    continue
                by_run[row.run_id]["sections"].append({
                    "section_code": row.section_code, "status": row.status,
                    "error": row.error, "untraceable": row.untraceable,
                    "checks": row.checks})

    lifecycle, why = fetch_memo_lifecycle(days, request.headers.get("Authorization", ""))
    summary = findings.summarise(
        facts, lifecycle=lifecycle, lifecycle_error=why, borrower_names=names,
        now_iso=iso(utcnow()), scope="own" if own else "all",
        labels=findings.Labels(
            sections=section_names, doctypes=_doctype_labels(),
            codes={"segment": _codelist_labels("segment"),
                   "industry": _industry_labels(),
                   "exposure_country": _codelist_labels("exposure_country"),
                   "product": _codelist_labels("product"),
                   "relationship": _codelist_labels("relationship")}))
    return {"generated_at": iso(utcnow()), "window_days": days, **summary}


def fetch_revision_instructions(days: int, auth: str) -> tuple[list | None, str]:
    """The output service's revision-request corpus, or (None, reason).

    What analysts told the assistant to change lives with the memo, not with the
    run, so this service does not hold it. Same shape as
    `fetch_memo_lifecycle`: the reason comes back on failure rather than an empty
    list, because the signal it feeds moves to "could not be assessed" and has to
    say why.

    The caller's own token is forwarded, so an analyst's request stays own-scoped
    on the far side — the corpus carries what people wrote about their own memos.
    """
    try:
        with gateway_client(settings, timeout=15.0) as client:
            resp = client.get(f"/api/cams/revision-instructions?days={days}",
                              headers={**gateway_headers(settings),
                                       **({"Authorization": auth} if auth else {})})
        if resp.status_code >= 400:
            return None, f"HTTP {resp.status_code}"
        return resp.json().get("instructions") or [], ""
    except Exception as exc:  # pragma: no cover - network failure path
        log.warning("the revision-request corpus was unavailable for prompt demand",
                    exc_info=True)
        return None, type(exc).__name__


def fetch_prompt_keys() -> tuple[set[str] | None, str]:
    """Every prompt master that exists today, or (None, reason).

    Read with this service's OWN token rather than the caller's: the question is
    whether the bank has authored a prompt, which is not scoped to a person, and
    `service` holds `masters:read` for exactly this class of lookup.

    Needed because demand is historical and authoring is not. A variant four runs
    wanted last month may have been written since, and a worklist that still
    lists it is a worklist an administrator learns to distrust.
    """
    try:
        # "prompts" is the URL SEGMENT, which is not the mtype: master-config
        # maps {"prompts": "prompt", ...} in `models.MTYPES`. Getting this wrong
        # 404s, and this call fails OPEN — so the mistake shows up as "the
        # catalogue could not be read" rather than as an error, which is why
        # `test_the_prompt_catalogue_is_fetched_from_a_segment_master_config_serves`
        # pins the segment against that map.
        items = resolver._get("/api/masters/prompts", "the prompt catalogue")
    except Exception as exc:  # pragma: no cover - network path
        log.warning("the prompt catalogue was unavailable for prompt demand",
                    exc_info=True)
        return None, type(exc).__name__
    return {i["key"] for i in items if isinstance(i, dict) and i.get("key")}, ""


@app.get("/api/analytics/prompt-demand")
def runs_prompt_demand(request: Request, days: int = 90,
                       principal: Principal = Depends(require("analytics:read"))):
    """Which section prompt somebody should write next, and the evidence for it.

    `/api/analytics/findings` reports that a section is rewritten by hand on most
    memos and stops there, which is where an administrator's trail goes cold: it
    names the failing prompt and says nothing about what the analysts who rewrote
    its output were reaching for. This endpoint is that next step, and it exists
    because two of the three signals it needs were already being recorded and
    read by nothing at all — the prompt-lookup ladder each run walked, and the
    instructions analysts gave the assistant.

    Gated like its sibling and own-scoped for an analyst the same way. Nothing
    here writes: the action a proposal carries is performed by the administrator
    in master-config, under the maker-checker the prompt masters already have.
    """
    if days < 1 or days > 3650:
        raise ApiError(422, "invalid", "days must be between 1 and 3650")
    since = utcnow() - timedelta(days=days)
    with SessionLocal() as db:
        # `gaps` joins to each section's DECLARED evidence to establish whether a
        # redraft there could have been about the wording at all (ADR-0031).
        q = select(Run.id, Run.resolution, Run.gaps).where(Run.created_at >= since)
        own = is_own_scoped(principal.roles)
        if own:
            q = q.where(Run.created_by == principal.username)
        rows = db.execute(q.order_by(Run.created_at.desc())).all()

        # Whether a REAL model drafted each section, or the offline stand-in did.
        # `findings.py` already excludes offline drafts from its structure
        # finding for this reason; the redraft rate never got the same treatment.
        offline_by_run: dict[str, dict[str, bool]] = {}
        if rows:
            for job in db.execute(select(
                    SectionJob.run_id, SectionJob.section_code, SectionJob.checks)
                    .where(SectionJob.run_id.in_([r.id for r in rows]))).all():
                verdict = (job.checks or {}).get("structure") or {}
                if verdict.get("drafted_offline"):
                    offline_by_run.setdefault(job.run_id, {})[job.section_code] = True

    runs, section_names = [], {}
    for r in rows:
        considered, evidence = [], {}
        for sec in (r.resolution or {}).get("sections") or []:
            code = sec.get("section_code") or ""
            # The section resolved for THIS transaction, and again for each
            # further industry on a multi-party file. Both are real lookups that
            # fell back, so both are demand; `variant_demand` counts a key once
            # per run, so a file with four parties is still one transaction.
            entries = [sec.get("prompt") or {}]
            entries += list((sec.get("prompt_by_industry") or {}).values())
            for entry in entries:
                payload = entry.get("payload") or {}
                label = payload.get("section_name")
                if code and label:
                    section_names.setdefault(code, label)
                # The doc types this section reads, from the prompt version that
                # actually served it — a snapshot, so a prompt whose sources were
                # widened since does not change what this run was drafted from.
                declared = payload.get("source_doc_types") or []
                if code and declared:
                    evidence.setdefault(code, set()).update(declared)
                ladder = (entry.get("selected") or {}).get("considered") or []
                if ladder:
                    considered.append({"section_code": code, "considered": ladder})
        runs.append({
            "run_id": r.id, "considered": considered,
            "gaps": [g.get("doctype_code") for g in (r.gaps or [])
                     if isinstance(g, dict) and g.get("doctype_code")],
            "evidence": {c: sorted(d) for c, d in evidence.items()},
            "offline": offline_by_run.get(r.id, {}),
        })

    auth = request.headers.get("Authorization", "")
    lifecycle, lifecycle_why = fetch_memo_lifecycle(days, auth)
    instructions, instructions_why = fetch_revision_instructions(days, auth)
    prompt_keys, keys_why = fetch_prompt_keys()

    summary = promptdemand.summarise(
        runs, lifecycle=lifecycle, lifecycle_error=lifecycle_why,
        instructions=instructions, instructions_error=instructions_why,
        prompt_keys=prompt_keys, prompt_keys_error=keys_why,
        scope="own" if own else "all",
        names={"section": section_names, "industry": _industry_labels(),
               "product": _codelist_labels("product")})
    return {"generated_at": iso(utcnow()), "window_days": days,
            "runs_in_window": len(runs), **summary}


def _codelist_labels(key: str) -> dict[str, str]:
    """Code -> label for a published code list. Fails OPEN to an empty map: a
    dashboard that cannot reach master-config should show codes, not an error."""
    try:
        payload = resolver._get(f"/api/masters/published/codelist/{key}", f"{key} code list")
    except Exception:  # pragma: no cover - network path
        log.warning("could not resolve the '%s' code list for the dashboard", key)
        return {}
    return {e["code"]: e.get("label") or e["code"]
            for e in (payload.get("entries") or []) if e.get("code")}


def _doctype_labels() -> dict[str, str]:
    """Doctype code -> name, so a finding says "Bank statements" and not
    `bank_statements`. Fails OPEN to an empty map, like its two siblings."""
    try:
        payload = resolver._get("/api/masters/published/doctypes", "doctypes")
    except Exception:  # pragma: no cover - network path
        log.warning("could not resolve the document types for the dashboard")
        return {}
    rows = payload if isinstance(payload, list) else payload.get("items", [])
    return {r["code"]: r.get("name") or r["code"] for r in rows if r.get("code")}


def _industry_labels() -> dict[str, str]:
    """Industry code -> name, with the sector it sits under, since a dashboard
    row reading `oilfield_services` is a slug and not an industry."""
    try:
        payload = resolver._get("/api/masters/published/industries", "industries")
    except Exception:  # pragma: no cover - network path
        log.warning("could not resolve the industry taxonomy for the dashboard")
        return {}
    rows = payload if isinstance(payload, list) else payload.get("items", [])
    # a case filed at the Industry level carries the sector's code (D-24)
    labels = {r["sector_code"]: r.get("sector_name") or r["sector_code"]
              for r in rows if r.get("sector_code")}
    labels.update({r["industry_code"]: r.get("industry_name") or r["industry_code"]
                   for r in rows if r.get("industry_code")})
    return labels


@app.get("/api/runs")
def list_runs(case_id: str | None = None,
              principal: Principal = Depends(require("case:read"))):
    with SessionLocal() as db:
        # `resolution` holds the frozen knowledge-base block, with no cap (D-15),
        # and nothing here shows it, so it is not read
        q = select(Run).options(defer(Run.resolution)).order_by(Run.created_at.desc())
        if case_id:
            q = q.where(Run.case_id == case_id)
        if is_own_scoped(principal.roles):
            q = q.where(Run.created_by == principal.username)
        runs = db.scalars(q.limit(100)).all()
        out = []
        for run in runs:
            sections = list(db.scalars(select(SectionJob).where(SectionJob.run_id == run.id)).all())
            out.append(run.to_dict(sections))
        return out


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, principal: Principal = Depends(require("case:read"))):
    """One run in full. Requires `case:read`, which is the capability the thing it
    describes is read under — a run is a transaction's generation record, and it
    carries the borrower's name, its gaps and every section's status.

    It used to require authentication only. That admitted an it_admin, which holds
    no read capability over credit at all, and it was the middle link in a chain
    that turned a run id from the MRM sample into a cam id and then into the memo.
    `_load_run` still narrows an analyst to their own runs.
    """
    with SessionLocal() as db:
        run = _load_run(db, run_id, principal)
        sections = list(db.scalars(select(SectionJob).where(SectionJob.run_id == run.id)).all())
        return run.to_dict(sections)


@app.get("/api/runs/{run_id}/audit-completeness")
def audit_completeness(run_id: str, response: Response,
                       principal: Principal = Depends(require("case:read", "audit:read"))):
    """Whether the trail holds every event this run's rows call for (ADR-0045).

    The rows say what happened and the trail says what was recorded, so the
    check is made here, where the rows are, from the run's own events read
    through the gateway. Both capabilities, because the answer is about a case
    and is read off the trail: an analyst on their own runs, a reviewer, an
    auditor and a service. A business admin reads the trail but no case, and an
    IT admin neither.

    Always 200 with a state, never a guess: a trail that cannot be read, or a
    run created before its events were recorded for this, is `not_assessable`.
    Writes nothing to the trail. Not served from a copy, because a copy would go
    on saying what the trail said when it was read. The run page asks when the
    run settles, again on the delay the answer gives while it is in progress or
    is incomplete with an event still awaited, and again when its poll sees the
    run's jobs change; it never asks from inside the poll.
    """
    with SessionLocal() as db:
        run = _load_run(db, run_id, principal)
        jobs = list(db.scalars(select(SectionJob).where(SectionJob.run_id == run.id)).all())
    events, reason = None, None
    if run.audit_contract is not None:  # an older run has nothing to read for
        try:
            events = trail.fetch_run_events(settings, run.id)
        except trail.TrailTooLarge:
            reason = "trail_too_large"
        except Exception as exc:
            log.warning("audit completeness: the trail for run %s could not be read (%s)",
                        run.id, type(exc).__name__)
            reason = "trail_unreadable"
    response.headers["Cache-Control"] = "no-store"
    return auditcheck.assess(run, jobs, events, now=utcnow(), reason=reason)


@app.get("/api/runs/{run_id}/sections/{section_code}/evidence")
def section_evidence(run_id: str, section_code: str,
                     principal: Principal = Depends(require("case:read"))):
    """The evidence behind one drafted section: every figure in it, and the facts
    the figure is quoted from or computed from.

    Read one section at a time rather than served on the run itself. The run view
    polls every 1.5 seconds while a run is live, and a section's fact set runs to
    kilobytes — putting the evidence there would multiply a live poll by the size
    of the memo to serve something a reviewer reads one section at a time.

    A per-entity section (FR-D12) returns one block per party, because each
    party's block was drafted from that party's own documents and its figures trace
    to those.
    """
    with SessionLocal() as db:
        run = _load_run(db, run_id, principal)
        jobs = [j for j in db.scalars(select(SectionJob).where(
            SectionJob.run_id == run.id, SectionJob.section_code == section_code)).all()
            if j.kind not in ("reconcile", worker.READING_KIND)]
        if not jobs:
            raise ApiError.not_found(f"section '{section_code}' of this run")
        # newest job per subject: a regeneration supersedes the original
        latest: dict[str, SectionJob] = {}
        for job in sorted(jobs, key=lambda j: j.updated_at):
            latest[job.subject_id or ""] = job
        return {
            "run_id": run.id, "section_code": section_code,
            "blocks": [{
                "subject_name": job.subject_name or "",
                "subject_kind": job.subject_kind or "",
                "prompt_key": job.prompt_key or section_code,
                # the facts the citations index INTO, in the order the citation
                # entries reference them
                "facts": job.facts or [],
                # The contract this block was drafted under, so a caller can
                # re-check a REVISION of it against the same one (ADR-0024). Empty
                # where the section declares no contract, and for jobs written
                # before it was pinned — a caller must report "not assessed" for
                # those rather than an unearned pass over an empty contract.
                "structure_contract": job.structure_contract or {},
                # each citation with the ANCHORS of the facts it rests on: the
                # document, page and paragraph its quote was located at when the
                # block was drafted (CPS Theme A2). Empty for a figure whose facts
                # were not located, and for blocks drafted before anchoring.
                "citations": anchor_citations(job.citations or [], job.facts or []),
                "summary": citation_summary(job.citations or []),
                "untraceable": job.untraceable or [],
                "input_documents": job.input_docs or [],
                # WHICH documents the block was drafted from and WHERE IN THEM,
                # beside what was merely MAPPED to it. Served on this route and
                # not on the run for the same reason the facts are: the workspace
                # reads provenance one section at a time. Always a list — a block
                # drafted before this was recorded carries an empty one, which a
                # caller must not read as "drafted from nothing".
                "sources": job.sources or [],
            } for job in sorted(latest.values(), key=lambda j: j.subject_name or "")],
        }


@app.get("/api/runs/{run_id}/readings")
def run_readings(run_id: str, doc_id: list[str] | None = Query(default=None),
                 section_code: str | None = Query(default=None, max_length=64),
                 principal: Principal = Depends(require_any("case:read", service=True))):
    """The run's reading jobs for the documents named (all when none is), with
    the settings the run reads them under (D-19). The caller applies
    `grounding.reading_view` to them, as the worker does. Ids, counts, pages,
    facts and reasons only; never a document's text.

    `documents` labels each named document as the run labelled it (its doctype
    and `doctype:period` label, from a section that uses it, else from the
    case listing as a run would), and `section_doc_ids` is the order the
    section named by `section_code` sends its documents in, so a chat on that
    section's own documents sends the same documents block (A6, VA-04)."""
    wanted = set(doc_id or [])
    with SessionLocal() as db:
        run = _load_run(db, run_id, principal)
        case_id = run.case_id
        rows = list(db.scalars(select(SectionJob).where(SectionJob.run_id == run.id)).all())
        jobs = [{"job_id": j.id, "doc_id": (j.grounding or {}).get("doc_id"),
                 "status": j.status, "updated_at": iso(j.updated_at) if j.updated_at else "",
                 "grounding": j.grounding or {}, "facts": j.facts or []}
                for j in rows if j.kind == worker.READING_KIND
                and (not wanted or (j.grounding or {}).get("doc_id") in wanted)]
        refs: dict[str, dict] = {}
        section_ids: list[str] = []
        content = sorted((j for j in rows
                          if j.kind in worker.CONTENT_KINDS + ("regeneration",)),
                         key=lambda j: (j.order_no or 0, j.subject_name or ""))
        for job in content:
            for ref in job.input_docs or []:
                did = (ref or {}).get("doc_id")
                if not did:
                    continue
                refs.setdefault(did, {k: ref.get(k, "") or "" for k in
                                      ("doc_id", "doctype_code", "label", "filename")})
                if section_code and job.section_code == section_code and did not in section_ids:
                    section_ids.append(did)
        settings_out = {
            "budget_chars": worker._grounding_setting(run, "grounding_budget_chars"),
            "max_facts": worker._grounding_setting(run, "grounding_max_facts"),
            "facts_per_section": worker._grounding_setting(run, "reading_facts_per_section")}
    missing = [d for d in wanted if d not in refs]
    if missing:
        try:
            listing = [d for d in resolver.fetch_case_documents(case_id) or []
                       if isinstance(d, dict)]
        except Exception:
            listing = []  # the chat then labels the file by its id, as before
        by_type = _case_tags(listing, scans=_files_on())
        for doc in listing:
            if doc.get("id") not in missing:
                continue
            for tag in doc.get("tags") or []:
                ref = next((r for r in by_type.get((tag or {}).get("doctype_code"), [])
                            if r["doc_id"] == doc["id"]), None)
                if ref is not None:
                    refs[doc["id"]] = {k: ref.get(k, "") or "" for k in
                                       ("doc_id", "doctype_code", "label", "filename")}
                    break
    return {**settings_out, "jobs": jobs,
            "documents": [refs[d] for d in (doc_id or refs) if d in refs],
            "section_doc_ids": section_ids}


class ReadingRequest(BaseModel):
    doc_id: str = Field(min_length=1, max_length=64)
    section_codes: list[str] = Field(default=[], max_length=60)
    focus: str = Field(default="", max_length=600)
    doc_sha256: str | None = Field(default=None, max_length=64)
    text_chars: int = Field(default=0, ge=0)
    cause: str = Field(default="chat", max_length=32)


@app.post("/api/runs/{run_id}/readings", status_code=202)
def request_reading(run_id: str, body: ReadingRequest,
                    principal: Principal = Depends(require_service)):
    """A reading of a document the chat attached (D-19, 5.2): made for the
    sections named, or for the one `_chat` pseudo-section when no memo section
    maps the document, so a chat file is not read once per section. A set for
    the document, with the same extract, naming those sections and still
    pending or complete is returned instead of a new one."""
    listing = resolver.fetch_case_documents
    with SessionLocal() as db:
        run = _load_run(db, run_id, principal)
        case_id = run.case_id
    documents = listing(case_id)
    doc = next((d for d in documents if isinstance(d, dict) and d.get("id") == body.doc_id), None)
    if doc is None:
        raise ApiError.forbidden("document belongs to a different transaction")
    codes = list(dict.fromkeys(c for c in body.section_codes if c))[:60]
    sha = body.doc_sha256 or doc.get("extract_sha256") or None
    filename = doc.get("filename", "") or ""
    with SessionLocal() as db:
        if not codes:
            # Document scope: the memo sections whose prompts take the
            # document's doctype, so the reading serves them all; when none
            # does, one `_chat` pseudo-section, so a chat file nobody mapped
            # is not read once per memo section.
            doctypes = {t.get("doctype_code") for t in doc.get("tags") or []
                        if isinstance(t, dict)}
            resolution = (db.get(Run, run_id).resolution or {})
            codes = [s["section_code"] for s in resolution.get("sections") or []
                     if doctypes & set(((s.get("prompt") or {}).get("payload") or {}).get(
                         "source_doc_types") or [])][:60]
        codes = codes or [worker.CHAT_SECTION_CODE]
        run = db.get(Run, run_id)
        rows = [j for j in db.scalars(select(SectionJob).where(
            SectionJob.run_id == run.id, SectionJob.kind == worker.READING_KIND)).all()
            if (j.grounding or {}).get("doc_id") == body.doc_id]
        sets: dict[str, list[SectionJob]] = {}
        for row in rows:
            sets.setdefault((row.grounding or {}).get("set_id") or "", []).append(row)
        for set_id, members in sets.items():
            g = members[0].grounding or {}
            named = {s.get("section_code") for s in g.get("sections") or []}
            same = not sha or not g.get("doc_sha256") or g.get("doc_sha256") == sha
            usable = all(m.status in ("queued", "running", "complete") for m in members)
            if same and usable and set(codes) <= named:
                return {"set_id": set_id, "job_ids": [m.id for m in members],
                        "parts": int(g.get("parts") or len(members)), "created": False,
                        "section_codes": codes, "filename": filename}
        resolution = run.resolution or {}
        sections = []
        for code in codes:
            if code == worker.CHAT_SECTION_CODE:
                sections.append({"section_code": code, "name": "Chat",
                                 "focus": body.focus[:600]})
            else:
                sections.append(worker.section_focus(resolution, code))
        tag = (doc.get("tags") or [{}])[0] or {}
        code = tag.get("doctype_code") or "chat_attachment"
        ref = {"doc_id": body.doc_id, "doctype_code": code,
               "label": f"{code}:{tag.get('period_label') or doc.get('filename', '')}",
               "filename": doc.get("filename", "") or "", "party_id": doc.get("party_id") or ""}
        chars = body.text_chars or int(doc.get("text_chars") or 0)
        jobs, detail = worker.create_reading_set(
            db, run, ref, sha256=sha, text_chars=chars,
            part_chars=worker._grounding_setting(run, "grounding_budget_chars"),
            cause=body.cause if body.cause in ("chat",) else "chat", sections=sections)
        db.commit()
        out = {"set_id": detail["set_id"], "job_ids": detail["job_ids"],
               "parts": detail["parts"], "created": True, "section_codes": codes,
               "filename": filename}
    worker.emit_reading_planned(run_id, case_id, detail, [])
    return out


@app.post("/api/runs/{run_id}/cancel", status_code=202)
def cancel_run(run_id: str, principal: Principal = Depends(require("generate:run"))):
    """Stop a run that should not finish.

    An analyst who picked the wrong template had no way out: they paid for ~28
    sections, held one of two concurrency slots while every one of them drafted,
    and landed a permanent second CAM on the case. Sections already drafted are
    left as they are — they were paid for and they are the record of what ran —
    and the run turns terminal with no CAM hand-off, which is what `cancelled`
    means here.
    """
    with SessionLocal() as db:
        run = _load_run(db, run_id, principal)
        if run.status not in ("queued", "running"):
            raise ApiError.conflict(f"run is already {run.status}")
        queued = list(db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id,
            SectionJob.status.in_(("queued", "running")))).all())
        for job in queued:
            # A RUNNING job is left to finish rather than abandoned mid-call: the
            # worker checks the run's status before claiming the next one, so
            # nothing further starts, and a job cut off here would leave a
            # half-written section with no error on it.
            if job.status == "queued":
                job.status = "skipped"
                job.skip_reason = "run cancelled"
        run.status = "cancelled"
        run.finished_at = run.finished_at or utcnow()
        case_id = run.case_id
        stopped = sum(1 for j in queued if j.status == "skipped")
        db.commit()
    audit.emit(settings, action="run.cancelled", entity_type="run", entity_id=run_id,
               principal=principal, run_id=run_id, case_id=case_id,
               detail={"sections_not_started": stopped})
    resolver.update_case_status(case_id, "open")
    return {"status": "cancelled", "sections_not_started": stopped}


@app.post("/api/runs/{run_id}/sections/{section_code}/retry", status_code=202)
def retry_section(run_id: str, section_code: str,
                  principal: Principal = Depends(require("generate:run"))):
    with SessionLocal() as db:
        run = _load_run(db, run_id, principal)
        jobs = list(db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.section_code == section_code,
            SectionJob.kind == "initial")).all())
        if not jobs:
            raise ApiError.not_found("section")
        # per-entity sections retry the parties that failed, leaving the ones that
        # succeeded alone — there is nothing to gain from redrafting those
        failed = [j for j in jobs if j.status == "failed"]
        if not failed:
            raise ApiError.conflict("only failed sections can be retried "
                                    f"(status={jobs[0].status})")
        for job in failed:
            job.status = "queued"
            job.error = None
            # The failed attempt's calls are on its `run.section_failed`, so the
            # re-queued row shows none of them as its own (ADR-0006).
            job.agent_trace = []
            job.tokens_in = job.tokens_out = 0
            # an analyst retry may read again the parts of a long document whose
            # reading had gaps that can pass, once (D-19). The calls a claim kept
            # while it waited belong to the failed attempt, like its trace.
            job.grounding = {**{k: v for k, v in (job.grounding or {}).items()
                                if k != "carried"}, "retried": True}
        if run.status in ("partial", "failed"):
            run.status = "running"
        db.commit()
    # The case, so a retry shows on the case's activity and to its reviewer, and
    # the jobs, because one retry re-queues every party that failed: the audit
    # check reads a job's settlements from its last retry on (ADR-0045). Each
    # job's claims at the retry let a settlement be placed after it by claims,
    # since the worker's event can reach the trail before this one.
    audit.emit(settings, action="run.section_retried", entity_type="run_section",
               entity_id=f"{run_id}:{section_code}", principal=principal, run_id=run_id,
               case_id=run.case_id,
               detail={"section": section_code, "job_ids": [j.id for j in failed],
                       "claims": {j.id: j.attempts for j in failed}})
    return {"status": "queued"}


@app.post("/api/runs/{run_id}/deliver", status_code=202)
def deliver_run(run_id: str, principal: Principal = Depends(require("generate:run"))):
    """Hand an already-drafted memo to the output service after a failed hand-off.

    Generates nothing and bills nothing — the sections are read from the run as
    they were drafted. The background sweep does this on its own; this is the
    button for an analyst who does not want to wait for it.
    """
    with SessionLocal() as db:
        run = _load_run(db, run_id, principal)
        if run.cam_id:
            raise ApiError.conflict("run already has a CAM")
        if run.status in ("queued", "running"):
            raise ApiError.conflict(f"run is still {run.status}")
        if run.status == "cancelled":
            raise ApiError.conflict("run was cancelled; generate the transaction again")
        drafted = db.scalar(select(SectionJob.id).where(
            SectionJob.run_id == run_id, SectionJob.kind.in_(worker.CONTENT_KINDS),
            SectionJob.status == "complete").limit(1))
        if not drafted:
            raise ApiError.conflict("run drafted no sections; there is nothing to deliver")
        case_id = run.case_id
    audit.emit(settings, action="run.delivery_retried", entity_type="run", entity_id=run_id,
               principal=principal, run_id=run_id, case_id=case_id, detail={})
    # off-thread: the hand-off retries with backoff and must not hold the request
    threading.Thread(target=worker._maybe_finalize, args=(run_id,),
                     name=f"cam-deliver-{run_id}", daemon=True).start()
    return {"status": "delivering"}


def _docs_for_job(job: SectionJob, tags: dict[str, list[dict]],
                  resolution: dict) -> list[dict]:
    """This job's grounding documents, resolved against the case AS IT IS NOW.

    The section's declared `source_doc_types` come from the run's SNAPSHOT — the
    prompt master this block was drafted from, which regeneration keeps (the
    prompt version is cloned with it). Only the documents are refreshed: that is
    the fix, because the original list was copied verbatim and a guarantor's
    late-arriving accounts were uploaded, tagged, and never read.

    A per-entity block keeps its own party's papers plus the transaction's,
    never a sibling's — the same rule run creation applies.
    """
    section = next((s for s in (resolution.get("sections") or [])
                    if s.get("section_code") == job.section_code), None)
    codes = (((section or {}).get("prompt") or {}).get("payload") or {}).get(
        "source_doc_types", [])
    docs: list[dict] = []
    for code in codes:
        docs += tags.get(code, [])
    if job.subject_id:
        docs = [d for d in docs
                if not d.get("party_id") or d.get("party_id") == job.subject_id]
    return docs


@app.post("/api/runs/{run_id}/sections/{section_code}/regenerate", status_code=202)
def regenerate_section(run_id: str, section_code: str,
                       principal: Principal = Depends(require("generate:run"))):
    """FR-D06: regenerate one section; the fresh draft lands in the output
    service as a NEW version of that section only."""
    with SessionLocal() as db:
        run = _load_run(db, run_id, principal)
        if not run.cam_id:
            raise ApiError.conflict("run has no CAM yet; deliver the run first")
        try:
            if resolver.fetch_cam(run.cam_id).get("status") == "final":
                raise ApiError.conflict("CAM is finalised; regeneration is closed")
        except ApiError as exc:
            if exc.code == "conflict":
                raise
            # CAM unreachable: fall through — the push itself is guarded too
        # A per-entity section (FR-D12) is several jobs under one code, and the
        # memo section is their merge — so regenerating it means regenerating
        # every party's block. Cloning one would leave the section half old and
        # half new, with no way for a reader to tell which half.
        # Its sibling `retry` refuses an in-flight section; this did not, and the
        # only guard was client-local and released itself after 120s while the
        # first job was still running. Two agent pipelines, two bills, two
        # `regeneration` versions, and the visible text is whichever finished
        # last — which is not a choice anybody made.
        in_flight = db.scalar(select(SectionJob.id).where(
            SectionJob.run_id == run_id, SectionJob.section_code == section_code,
            SectionJob.kind == "regeneration",
            SectionJob.status.in_(("queued", "running"))).limit(1))
        if in_flight:
            raise ApiError.conflict(
                f"'{section_code}' is already being regenerated; wait for it to finish")
        sources = list(db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.section_code == section_code,
            SectionJob.kind == "initial")).all())
        if not sources:
            # A RENDERED section has no `initial` job — the policy section is a
            # `policy` job (ADR-0011) — so this returned "section not found" for a
            # section plainly present in the memo, on a button the UI offered.
            # Refuse it for the real reason instead: re-drafting a table whose rows
            # and labels come from the format is exactly what rendering prevents.
            rendered = db.scalar(select(SectionJob).where(
                SectionJob.run_id == run_id, SectionJob.section_code == section_code,
                SectionJob.kind.in_(worker.CONTENT_KINDS)))
            if rendered:
                raise ApiError.conflict(
                    f"'{section_code}' is rendered from the policy assessment rather "
                    "than drafted, so there is nothing to regenerate. Its rows come "
                    "from the bank's format and its outcomes from the checklist; "
                    "generate the transaction again to re-assess.")
            raise ApiError.not_found("section")
        case_id = run.case_id
        cam_id = run.cam_id
        resolution = run.resolution or {}
    # RE-RESOLVED, not cloned. The original run's document list was copied
    # verbatim, and the worker grounds strictly on it — so a guarantor's
    # late-arriving accounts were uploaded, tagged, and silently never read,
    # with nothing on the run page or in the new version saying so. A document
    # DELETED since the run is likewise gone from the case and must not be
    # grounded on.
    #
    # Fail-open, like the rest of the resolution path: if the document service
    # cannot be reached the original list is used, which is the old behaviour,
    # and the run is not blocked on a re-draft of one section.
    refreshed: dict[str, list[dict]] | None = None
    unreadable: dict[str, list[dict]] | None = None
    try:
        listing = resolver.fetch_case_documents(case_id)
        scans = _files_on()
        refreshed = _case_tags(listing, scans=scans)
        unreadable = _unreadable_refs(listing, scans=scans)
    except Exception:
        log.warning("could not re-resolve documents for run %s section %s; "
                    "regenerating on the original set", run_id, section_code)

    with SessionLocal() as db:
        sources = list(db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.section_code == section_code,
            SectionJob.kind == "initial")).all())
        queued: list[SectionJob] = []
        for source in sources:
            docs = source.input_docs
            unread = list((source.grounding or {}).get("unreadable") or [])
            if refreshed is not None:
                docs = _docs_for_job(source, refreshed, resolution)
                unread = _docs_for_job(source, unreadable or {}, resolution)
            queued.append(SectionJob(
                run_id=run_id, section_code=source.section_code, name=source.name,
                order_no=source.order_no, kind="regeneration",
                prompt_version=source.prompt_version, prompt_key=source.prompt_key,
                fixed_format=source.fixed_format,
                part=source.part, length_guidance=source.length_guidance,
                subject_id=source.subject_id, subject_name=source.subject_name,
                subject_kind=source.subject_kind, subject_industry=source.subject_industry,
                input_docs=docs,
                # Section interlinking (FR-D08) must survive regeneration. Without this the
                # clone inherits the column default of [] and the worker appends no
                # section-output grounding at all, so a regenerated summary is drafted from
                # documents alone — a Credit Summary that silently stops summarising.
                depends_on=list(source.depends_on or []),
                grounding={"unreadable": unread} if unread else {}))
            db.add(queued[-1])
        db.commit()
    # The worker drafts the new version under the service's name, so this is the
    # one event that says who asked for it (ADR-0045).
    audit.emit(settings, action="run.regeneration_requested", entity_type="run_section",
               entity_id=f"{run_id}:{section_code}", principal=principal, case_id=case_id,
               run_id=run_id, cam_id=cam_id,
               detail={"section": section_code, "job_ids": [j.id for j in queued]})
    return {"status": "queued", "blocks": len(sources)}
