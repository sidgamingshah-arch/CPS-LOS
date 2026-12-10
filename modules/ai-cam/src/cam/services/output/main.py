"""output service — CAM documents, section versioning/editing, conversational
AI suggestions (human-in-the-loop, FR-E05/E06), finalisation and DOCX/PDF
export (FR-E07/E08). Contract: docs/contracts.md §7 (`/api/cams`).
"""
from __future__ import annotations

import contextvars
import difflib
import hashlib
import logging
import re
import threading
from datetime import timedelta
from typing import Literal

from fastapi import Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from cam.common import audit, blockdiff, limits, rbac
from cam.common import grounding as G
from cam.common.app_factory import create_app
from cam.common.config import get_settings
from cam.common.db import (ensure_columns, iso, make_engine, make_session_factory,
                           utcnow)
from cam.common.errors import ApiError
from cam.common.http import gateway_client, gateway_headers, genai_headers, raise_for_error
from cam.common.security import Principal, make_auth_dependencies

from cam.common.retention import install_periodic_sweep

from . import exports, headingmap, house, lifecycle, retention
from . import peers as peer_store
from . import resolver as output_resolver
from .verify import (AMENDMENT_NAME, AMENDMENT_SOURCE, blocking_reason,
                     build_annexure_amendment, fetch_section_evidence,
                     sweep_blocking_reason, sweep_memo, verify_revision)
from .models import (Base, Cam, CamSection, ChatMessage, HouseTemplate,
                     SectionVersion, Suggestion)

settings = get_settings("output")
engine = make_engine(settings.resolved_db_url())
SessionLocal = make_session_factory(engine)
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

app = create_app(settings, "CAM output/editor service")
# Data retention: periodically purge CAMs (and their sections/versions/
# suggestions/chat) past the retention window. No-op unless CAM_RETENTION_ENABLED.
install_periodic_sweep(app, settings, lambda: retention.sweep(settings, SessionLocal),
                       name="output")

GAP_TRAILER_CODE = "_gaps"
DEVIATION_SECTION_CODE = "_deviations"
SOURCES_SECTION_CODE = "_sources"
# Auto-generated sections: their content is produced (and attributed) by the
# pipeline, so they are rendered and exported but never hand-edited.
GENERATED_SECTION_CODES = (GAP_TRAILER_CODE, DEVIATION_SECTION_CODE,
                           SOURCES_SECTION_CODE)
_UNEDITABLE_REASON = {
    GAP_TRAILER_CODE: "the data-gap trailer section is never editable",
    DEVIATION_SECTION_CODE: "the policy & RAC deviations section is generated from the "
                            "checklist and is never editable",
    SOURCES_SECTION_CODE: "the sources appendix is generated from the run's own record "
                          "of what each section was drafted from and is never editable",
}
# Roles that may READ cams: editors/downloaders (analyst, reviewer) plus
# auditors/business admins via audit:read; service tokens carry audit:read too.
# The rule is a disjunction, so it is stated ONCE here and applied as a
# dependency, which the framework runs before the handler. It used to be a call
# on the first line of each of the seven reading handlers — correct, but a line
# somebody had to remember to type, invisible in the route's signature, and
# inherited by nothing.
VIEW_CAPABILITIES = ("cam:edit", "cam:download", "audit:read")
require_view = require_any(*VIEW_CAPABILITIES)


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(engine)
    # additive column for the template-driven part grouping (existing CAMs keep
    # an empty part and render exactly as before)
    ensure_columns(engine, "house_templates", {"mapping": "TEXT",
                                               "mapping_meta": "TEXT"})
    ensure_columns(engine, "cam_sections", {"part": "VARCHAR(256)"})
    ensure_columns(engine, "cams", {"verification": "TEXT",
                                    "model_identity": "VARCHAR(128)",
                                    "supersedes": "VARCHAR(36)",
                                    "placeholders": "TEXT",
                                    "knowledge_block": "TEXT",
                                    "template_version": "INTEGER"})
    ensure_columns(engine, "section_versions", {"updated_at": "TIMESTAMP",
                                                "reason": "TEXT",
                                                "created_by_client": "VARCHAR(64)",
                                                "verification": "TEXT"})
    ensure_columns(engine, "suggestions", {
        "base_version_no": "INTEGER",
        "model_identity": "VARCHAR(128)",
        "standing_rules_version": "INTEGER",
        "copilot_rules_version": "INTEGER",
        "verification": "TEXT",
        "block_review": "TEXT"})
    # the portfolio peer rows' later columns (ADR-0050): a row read before them
    # holds no customer identifier, a December year-end assumed, and USD
    ensure_columns(engine, "peer_figures", {"customer_ref": "VARCHAR(64)",
                                            "year_end_month": "INTEGER",
                                            "year_end_basis": "VARCHAR(16)",
                                            "currency": "VARCHAR(8)"})


# ---------------------------------------------------------------------------
# Cross-service calls (gateway-mediated, NFR-04). Module-level functions so
# tests can monkeypatch them — other services are not running in unit tests.
# ---------------------------------------------------------------------------

def genai_edit(payload: dict) -> dict:
    """POST /api/genai/edit (contracts.md §6) with a service token. Tells genai
    it waits 110 s, so genai answers inside the 120 s this client gives it."""
    with gateway_client(settings) as client:
        resp = client.post("/api/genai/edit", json=payload,
                           headers=genai_headers(settings, 110))
        raise_for_error(resp, "genai edit")
        return resp.json()


log = logging.getLogger("cam.output")


def update_case_status(case_id: str, status: str) -> None:
    """Advisory case-lifecycle notification to the document service —
    fail-open: a broken status update must never block CAM operations."""
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.patch(f"/api/cases/{case_id}/status", json={"status": status},
                                headers=gateway_headers(settings))
            if resp.status_code >= 400:
                log.warning("case status update failed (%s): %s", resp.status_code, case_id)
    except Exception:
        log.warning("case status update unreachable for case %s", case_id)


def notify_knowledge_edits(cam_id: str) -> int:
    """Tell the knowledge base that a memo was finalised, so the changes its
    analysts made to the model's first draft can be read there (ADR-0048, spec
    "analysts' edits" §2.1). Only the memo's id travels: the document service
    reads the edits itself, from the service-only route below. The status code
    it answered with; raises when it could not be reached."""
    with gateway_client(settings, timeout=30.0) as client:
        resp = client.post("/api/knowledge/edits", json={"cam_id": cam_id},
                           headers=gateway_headers(settings))
    return resp.status_code


def _peers_captured(cam: Cam, result: dict) -> None:
    """One event per read of a signed memo for portfolio peers. Counts and reasons
    only: the names and figures stay in the memo and the peer rows."""
    audit.emit(settings, action="cam.peers_captured", entity_type="cam", entity_id=cam.id,
               case_id=cam.case_id, run_id=cam.run_id, cam_id=cam.id,
               detail={"status": result.get("status", ""), "reason": result.get("reason", ""),
                       "rows": int(result.get("rows") or 0),
                       "skipped": [s.get("reason", "") for s in result.get("skipped") or []]})


def _capture_peers(cam_id: str, sectors: dict[str, str] | None = None) -> None:
    """Read one signed memo for portfolio peers (ADR-0050). Best effort: never
    raises, so a lookup that is down never reaches the person signing; the memo is
    read again before the next request for peers."""
    try:
        with SessionLocal() as db:
            cam = db.get(Cam, cam_id)
            if cam is None or cam.status != "final":
                return
            result = peer_store.capture(
                db, cam, fetch_case=output_resolver.fetch_case,
                fetch_industry=output_resolver.fetch_industry,
                fetch_periods=output_resolver.fetch_section_periods, sectors=sectors)
            _peers_captured(cam, result)
    except Exception as exc:
        log.warning("portfolio peers: memo %s was not read (%s)", cam_id, type(exc).__name__)


#: Tests read a memo for peers before finalise returns. Everywhere else the read
#: runs on a thread: its two lookups can each wait 30 s on a slow service, and the
#: person signing must not. A read the process never finished is done before the
#: next request for peers (`peer_candidates`), as for a memo signed before this.
PEER_CAPTURE_INLINE = False


def _capture_after_signing(cam_id: str) -> None:
    """Start the read of a memo just signed, and never raise."""
    if PEER_CAPTURE_INLINE:
        _capture_peers(cam_id)
        return
    try:
        # in a copy of the request's context, so its lines carry the finalise
        # request's correlation id: a new thread starts with none
        context = contextvars.copy_context()
        threading.Thread(target=context.run, args=(_capture_peers, cam_id), daemon=True,
                         name=f"peers-{cam_id[:8]}").start()
    except Exception as exc:
        log.warning("portfolio peers: memo %s was not read (%s)", cam_id, type(exc).__name__)


class PeerQuery(BaseModel):
    industry_code: str = Field(default="", max_length=64)
    sector_code: str = Field(default="", max_length=64)
    # the industries that are in the sector NOW, as the caller read the master:
    # rows are found by these, so a mapping changed since a memo was read moves it
    industry_codes: list[str] = Field(default_factory=list, max_length=1000)


@app.post("/api/cams/peer-candidates")
def peer_candidates(body: PeerQuery, principal: Principal = Depends(require_service)):
    """The portfolio peers of an industry and its sector (ADR-0050). Service only:
    orchestration asks when a run starts, and freezes what it is given on the run.

    Before answering, up to `peers.BACKFILL_BATCH` signed memos not read yet are
    read, newest first, so memos signed before this existed join the store
    without a separate step."""
    with SessionLocal() as db:
        waiting = [cam.id for cam in peer_store.pending(db)]
    sectors: dict[str, str] = {}
    for cam_id in waiting:
        _capture_peers(cam_id, sectors)
    with SessionLocal() as db:
        return {"candidates": peer_store.candidates(
            db, body.industry_code.strip(), body.sector_code.strip(),
            industry_codes=[c.strip() for c in body.industry_codes if c and c.strip()])}


def _offer_edits(cam_id: str) -> None:
    """Best effort: never raises, and never makes finalise wait. Nothing is
    offered while the knowledge base or the automatic offer is switched off."""
    try:
        if not (settings.knowledge_block_enabled and settings.knowledge_edits_auto):
            return
        if settings.knowledge_run_inline:  # tests
            _offer_now(cam_id)
        else:
            # in a copy of the request's context, so the notice carries the
            # finalise request's correlation id: a new thread starts with none
            context = contextvars.copy_context()
            threading.Thread(target=context.run, args=(_offer_now, cam_id), daemon=True,
                             name=f"kb-edits-{cam_id[:8]}").start()
    except Exception as exc:
        log.warning("knowledge edits for memo %s were not offered (%s)", cam_id,
                    type(exc).__name__)


def _offer_now(cam_id: str) -> None:
    """One notice. When the knowledge side does not take it, one warning and
    one event say so, by the memo's id and a status code; the document service
    records everything after a notice it took."""
    try:
        try:
            status = notify_knowledge_edits(cam_id)
        except Exception:
            status = None  # not reached
        if status is not None and status < 400:
            return
        log.warning("knowledge edits for memo %s were not offered (status %s)", cam_id, status)
        audit.emit(settings, action="settings.knowledge_edits_skipped", entity_type="cam",
                   entity_id=cam_id,
                   detail={"source_cam_id": cam_id, "trigger": "finalise",
                           "reason": "knowledge_unavailable", "http_status": status})
    except Exception as exc:
        log.warning("knowledge edits for memo %s were not offered (%s)", cam_id,
                    type(exc).__name__)


# How long a resolved copy of the standing rules is reused before asking
# master-config again. The rules change under maker-checker — rarely, and never
# mid-conversation — so re-resolving on every keystroke-scale chat turn would be
# one gateway round trip per message for an answer that changes weekly. Sixty
# seconds means an approval is in force within a minute of being approved, which
# is well inside the time it takes a person to notice.
STANDING_RULES_TTL_SECONDS = 60
_rules_cache: dict = {"at": None, "value": None}


def _fill(text: str | None, placeholders: dict | None) -> str | None:
    """Substitute the deal's facts into a governed rule layer.

    An unknown token becomes `[not available]` — the shared substitution's rule,
    and the same vocabulary the memo itself uses for a fact the sources did not
    evidence. A memo created before the snapshot existed genuinely does not know
    its presentation currency, and "written up in [not available]" says so; an
    empty string would assert there is none, and a raw `{{token}}` would reach the
    model as noise it may well echo into the draft.
    """
    if not text:
        return text
    from cam.common.placeholders import resolve_placeholders

    filled, _missing = resolve_placeholders(text, placeholders or {})
    return filled


def fetch_standing_rules() -> dict:
    """The bank's standing rules and the co-pilot's own, from the prompt masters.

    The conversational assistant EDITS what generation drafted, so it has to be
    bound by exactly what bound the drafter. It was not: the chat call passed
    `global_rules: None`, so the maker-checker-approved standing rules — never
    invent an exchange rate, the annualisation doctrine, how third-party support is
    treated, exact rating notation — governed generation and not the assistant that
    rewrites generation's output. Tightening a rule after an incident changed one
    and left the other, with nothing on any screen saying so (ADR-0022).

    FAILS OPEN, and records that it did. An unreachable master-config must not stop
    an analyst editing a memo, so the assistant falls back to the hardcoded house
    rules — but the versions it returns are then None, and a suggestion made under
    that fallback says so rather than implying the bank's rules were applied.
    """
    now = utcnow()
    cached = _rules_cache["value"]
    if cached is not None and _rules_cache["at"] is not None:
        age = (now - _rules_cache["at"]).total_seconds()
        if age < STANDING_RULES_TTL_SECONDS:
            return cached
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.get("/api/masters/published/standing-rules?agent=copilot",
                              headers=gateway_headers(settings))
            raise_for_error(resp, "standing rules")
            payload = resp.json() or {}
    except Exception as exc:
        log.warning("standing rules unavailable (%s) — the assistant is running on "
                    "the built-in house rules only; suggestions made now record no "
                    "rules version", type(exc).__name__)
        payload = {}
    g, a = payload.get("global_rules"), payload.get("agent_rules")
    value = {
        "global_rules": (g or {}).get("prompt_text") or None,
        "agent_rules": (a or {}).get("prompt_text") or None,
        "global_rules_version": (g or {}).get("version"),
        "agent_rules_version": (a or {}).get("version"),
    }
    _rules_cache.update({"at": now, "value": value})
    return value


def fetch_document_text(doc_id: str, case_id: str) -> str:
    """GET /api/documents/{id}/text from the document service, PINNED to a case.

    `case_id` is required rather than optional, because the only reason this
    function exists is to read a document an END USER named. The service token it
    carries is exempt from analyst own-scoping in the document service, so an
    unpinned read is as wide as the whole corpus — a chat request naming another
    borrower's document id had its extracted text pulled into the prompt and
    returned in the reply. Making the parameter mandatory means the boundary
    cannot be forgotten at a call site; the document service enforces it.
    """
    with gateway_client(settings) as client:
        resp = client.get(f"/api/documents/{doc_id}/text",
                          params={"case_id": case_id},
                          headers=gateway_headers(settings))
        raise_for_error(resp, "document text fetch")
        return resp.json().get("text", "")


def fetch_document_extract(doc_id: str, case_id: str) -> dict:
    """The same pinned read as `fetch_document_text`, with what the text route
    returns beside the text: its page map, its length, the cuts made at intake,
    its image-only pages and the sha256 of the extract (D-19). Read together so
    a page map can never be paired with another extract."""
    with gateway_client(settings) as client:
        resp = client.get(f"/api/documents/{doc_id}/text",
                          params={"case_id": case_id},
                          headers=gateway_headers(settings))
        raise_for_error(resp, "document text fetch")
        body = resp.json()
    text = body.get("text") or ""
    chars = body.get("text_chars")
    return {"text": text, "page_map": list(body.get("page_map") or []),
            "text_chars": chars if isinstance(chars, int) and not isinstance(chars, bool)
            else len(text),
            "extract_cuts": list(body.get("extract_cuts") or []),
            "empty_pages": list(body.get("empty_pages") or []),
            "sha256": body.get("sha256") or None,
            "no_text_reason": body.get("no_text_reason") or None}


def fetch_run_readings(run_id: str, doc_ids: list[str],
                       section_code: str | None = None) -> dict | None:
    """The run's readings of these documents, with the settings the run reads
    them under, how the run labels each document and, for `section_code`, the
    order that section sends its documents in: GET /api/runs/{run_id}/readings
    (D-19). Fail-open to None: the chat then plans with no reading, at the
    deployment's fallback budget."""
    if not run_id or not doc_ids:
        return None
    try:
        params = [("doc_id", d) for d in doc_ids]
        if section_code:
            params.append(("section_code", section_code))
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.get(f"/api/runs/{run_id}/readings", params=params,
                              headers=gateway_headers(settings))
            raise_for_error(resp, "run readings")
            body = resp.json()
        return body if isinstance(body, dict) else None
    except Exception as exc:
        log.warning("run readings unavailable for run %s (%s); the chat plans without them",
                    run_id, type(exc).__name__)
        return None


def request_run_reading(run_id: str, doc_id: str, codes: list[str], focus: str,
                        extract: dict) -> dict | None:
    """Ask orchestration to read a long attached document in full, in parts:
    POST /api/runs/{run_id}/readings (D-19). Fail-open to None."""
    if not run_id:
        return None
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.post(f"/api/runs/{run_id}/readings",
                               json={"doc_id": doc_id, "section_codes": list(codes),
                                     "focus": (focus or "")[:600],
                                     "doc_sha256": extract.get("sha256"),
                                     "text_chars": int(extract.get("text_chars") or 0),
                                     "cause": "chat"},
                               headers=gateway_headers(settings))
            raise_for_error(resp, "run reading request")
            body = resp.json()
        return body if isinstance(body, dict) else None
    except Exception as exc:
        log.warning("could not ask run %s to read an attached document (%s)", run_id,
                    type(exc).__name__)
        return None


def _held(value, key: str, fallback: int) -> int:
    """A long-document number from orchestration, held to its table row."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    row = limits.MASTER[key]
    return min(int(row.hi), max(int(row.lo), number))


def _chat_view(jobs: list[dict], codes: list[str], extract: dict) -> G.ReadingView:
    """What the run's reading pass gave one attached document for this chat:
    the view for the first code that has one (the section scope's code, then
    `_chat`), or, for document scope, every code the reading names, with their
    facts and page scores merged."""
    text = extract.get("text") or ""
    views = [G.reading_view(jobs, section_code=code, sha256=extract.get("sha256"),
                            can_wait=False, text_len=len(text),
                            page_map=extract.get("page_map") or [], text=text)
             for code in codes]
    usable = [v for v in views if v.status in ("complete", "partial")]
    if not usable:
        return views[0] if views else G.NO_READING
    base = next((v for v in usable if v.status == "complete"), usable[0])
    facts = G.dedupe_facts([f for v in usable for f in v.facts], per_section=False)
    scores: dict = {}
    for v in usable:
        for page, score in (v.page_scores or {}).items():
            scores[page] = max(score, scores.get(page, 0.0))
    return G.ReadingView(status=base.status, set_id=base.set_id, parts=base.parts,
                         read=list(base.read), unread=list(base.unread), facts=facts,
                         page_scores=scores, offline=base.offline,
                         job_ids=sorted({j for v in usable for j in v.job_ids}),
                         reused_from=list(base.reused_from), part_chars=base.part_chars,
                         reused_parts=[dict(e) for e in base.reused_parts])


def _unread_label(it: G.Item, unread: list[dict]) -> str:
    """The pages not read, under one prefix (`pp. 6–7, 9–10`, VA-12)."""
    spans = [(u["start"], u["end"]) for u in unread or [] if "start" in u and "end" in u]
    return G.range_locator(it.text or "", it.page_map, spans) if spans else ""


def _chat_grounding(cam: Cam, section, message: str, doc_ids: list[str],
                    halved: bool = False) -> dict:
    """The attached documents of one chat message, planned as the memo's calls
    are (D-19, L7): whole when they fit the run's budget; otherwise the facts the
    run's reading took from every part, plus the passages most relevant to the
    message. A document with no reading is sent as its most relevant passages,
    and the reply says plainly which pages were not read."""
    extracts = {d: fetch_document_extract(d, cam.case_id) for d in doc_ids}
    readings = fetch_run_readings(cam.run_id, doc_ids,
                                  section.section_code if section is not None else None) or {}
    # Each file labelled and ordered as the run did (its doctype and
    # `doctype:period` label, the section's document order), so a chat on a
    # section's own documents sends the documents block its calls sent and
    # shares their cached prefix (A6, VA-04). A file orchestration cannot place
    # keeps the label it had.
    refs = {d.get("doc_id"): d for d in readings.get("documents") or [] if isinstance(d, dict)}
    order = [d for d in readings.get("section_doc_ids") or [] if d in extracts]
    doc_ids = list(dict.fromkeys(order + list(doc_ids)))
    budget = _held(readings.get("budget_chars"), "grounding_budget_chars",
                   int(getattr(settings, "grounding_budget_chars", 200_000)))
    if halved:
        budget = max(1, budget // 2)
    max_facts = _held(readings.get("max_facts"), "grounding_max_facts",
                      int(limits.RUN_SETTINGS["grounding_max_facts"]))
    heading = section.name if section is not None else (cam.title or "")
    query = G.chat_query(message, heading)
    jobs = [j for j in readings.get("jobs") or [] if isinstance(j, dict)]
    items: list[G.Item] = []
    for doc_id in doc_ids:
        mine = [j for j in jobs if j.get("doc_id") == doc_id]
        if section is not None:
            codes = [section.section_code, "_chat"]
        else:
            codes = list(dict.fromkeys(
                s.get("section_code") for j in mine
                for s in (j.get("grounding") or {}).get("sections") or []
                if isinstance(s, dict) and s.get("section_code"))) or ["_chat"]
        ex = extracts[doc_id]
        ref = refs.get(doc_id) or {}
        items.append(G.Item(key=doc_id, kind="document", label=ref.get("label") or doc_id,
                            doctype_code=ref.get("doctype_code") or "chat_attachment",
                            text=ex.get("text") or "",
                            page_map=list(ex.get("page_map") or []),
                            reading=_chat_view(mine, codes, ex)))
    plan = G.plan_call(items, budget=budget, max_facts=max_facts, query=query)
    whole: list[dict] = []
    others: list[dict] = []
    counts = {"whole": 0, "in_parts": 0, "not_read_in_full": 0}
    unread: list[tuple[str, G.ItemPlan, G.Item]] = []
    for it, ip in zip(items, plan.items):
        doc = {"doctype_code": it.doctype_code, "label": it.label, "text": G.item_text(it, ip)}
        if ip.mode == "whole":
            counts["whole"] += 1
        else:
            doc["reading"] = G.reading_note(it.text or "", it.page_map, ip, it.reading)
            counts["in_parts" if ip.mode == "parts" else "not_read_in_full"] += 1
            if ip.unread:
                unread.append((it.key, ip, it))
        (whole if ip.mode == "whole" else others).append(doc)
    # whole documents first, then passages, as the section's calls lay them out
    return {"docs": whole + others, "facts": plan.facts, "counts": counts, "unread": unread,
            "extracts": extracts, "query": query, "section": section,
            "filenames": {d: (refs.get(d) or {}).get("filename") or "" for d in doc_ids}}


def _not_read_lines(cam: Cam, planned: dict) -> list[str]:
    """What the reply says about the attached pages this answer did not read,
    and the reading it starts for a document no reading has covered yet."""
    lines: list[str] = []
    section = planned["section"]
    for doc_id, ip, it in planned["unread"]:
        pages = _unread_label(it, ip.unread) or "some pages"
        # the file by its name, as the run's listing gives it (VA-12)
        known = (planned.get("filenames") or {}).get(doc_id) or ""
        if ip.mode == "passages":
            asked = request_run_reading(
                cam.run_id, doc_id, [section.section_code] if section is not None else [],
                planned["query"].text(), planned["extracts"][doc_id])
            name = (((asked or {}).get("filename") or "").strip() or known.strip()
                    or "the attached file")
            if asked:
                lines.append(f"Not read for this answer: {pages} of {name}. The file is "
                             "longer than one model call holds and has not been read in full "
                             "yet. It is being read now. Ask again in a few minutes to use "
                             "all of it.")
            else:
                lines.append(f"Not read for this answer: {pages} of {name}. The file is "
                             "longer than one model call holds and has not been read in "
                             "full. Only the passages most relevant to your message were used.")
        else:
            words = "; ".join(dict.fromkeys(u.get("words", "") for u in ip.unread
                                             if u.get("words")))
            name = known.strip() or "the attached file"
            lines.append(f"Not read for this answer: {pages} of {name}: {words}.")
    return lines


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------

class SectionInput(BaseModel):
    section_code: str
    name: str
    order: int
    part: str = ""
    content: str = ""
    fixed_format: bool = False
    generated: bool = True


class CamCreate(BaseModel):
    case_id: str
    run_id: str
    title: str
    template_key: str
    created_by: str  # the analyst who launched the run — drives own-scoped RBAC
    # the model that wrote it, printed on every export. Optional so an older
    # orchestration build can still hand off.
    model_identity: str = ""
    # the deal's own facts as the run resolved them, so the assistant that edits
    # this memo substitutes the bank's standing rules against the same values
    # generation did. Optional: an older orchestration build sends none, and the
    # rules then reach the assistant with their {{tokens}} unresolved rather than
    # with invented values.
    placeholders: dict = Field(default_factory=dict)
    sections: list[SectionInput]
    # the knowledge-base block the run froze (ADR-0048), so the memo's chat
    # sends the same one. No length limit (D-15); empty when there was none.
    knowledge_block: str = ""
    # the version of the template the run resolved (CPS Theme A6), printed on
    # every export. Optional: an older orchestration build sends none.
    template_version: int | None = None


class SectionEdit(BaseModel):
    content: str
    version_name: str | None = None
    base_version_no: int  # FR-E09 optimistic locking
    # WHICH TAB is saving. Optional, so a caller written before this keeps
    # working; an editing session then extends on the author alone, as it did.
    client_id: str = ""
    # WHY the person made this edit (CPS Theme A3). Optional here, so the
    # module's own editor is unchanged; CPS sends one on every edit. An edit
    # with a reason always APPENDS a version (it never joins an editing session),
    # so each reason stays attached to exactly the text it explains.
    reason: str = Field(default="", max_length=2000)


class RegenerationInput(BaseModel):
    content: str
    source: Literal["regeneration"] = "regeneration"


class ChatInput(BaseModel):
    scope: Literal["document", "section"]
    section_id: str | None = None
    message: str
    attached_document_ids: list[str] = Field(default_factory=list)


class RejectInput(BaseModel):
    reason: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_cam(db, cam_id: str, principal: Principal) -> Cam:
    """Load a cam enforcing own-scoping: analysts only see cams they created
    (404, not 403 — no existence leak across analysts)."""
    cam = db.get(Cam, cam_id)
    if not cam:
        raise ApiError.not_found("cam")
    if rbac.is_own_scoped(principal.roles) and cam.created_by != principal.username:
        raise ApiError.not_found("cam")
    return cam


def _get_section(db, cam: Cam, section_id: str) -> CamSection:
    section = db.get(CamSection, section_id)
    if not section or section.cam_id != cam.id:
        raise ApiError.not_found("section")
    return section


def _sections(db, cam_id: str) -> list[CamSection]:
    return list(db.scalars(
        select(CamSection).where(CamSection.cam_id == cam_id).order_by(CamSection.order_no)
    ).all())


# How long an editing session stays open. Two failures bound the choice from
# either side, and neither is a matter of taste:
#
#   TOO LONG  is what shipped. An unbounded session meant an analyst who edited a
#             section on Monday and returned on Tuesday wrote into Monday's row
#             and destroyed it. Nothing warned them, and nothing in the history
#             recorded that there had been an earlier text at all.
#   TOO SHORT and a single sitting fragments into a version per pause for
#             thought, so the drawer fills with rows nobody chose and the one
#             version worth returning to is buried.
#
# Thirty minutes is a sitting. It comfortably spans reading a document, taking a
# call and coming back to the same paragraph, and it closes over lunch.
VERSION_SESSION_MINUTES = 30


def _session_is_open(head: SectionVersion | None, author: str,
                     version_name: str | None, client_id: str = "") -> bool:
    """Whether this save continues the editing session that wrote `head`.

    Five conditions, and each one is a way the session is somebody else's:

      the head is an UNNAMED MANUAL version  — a generated draft, a regeneration,
        an accepted suggestion or a version a person deliberately named is a
        milestone, and writing over a milestone is what the name was for;
      by THIS author                         — two analysts on one section get a
        version each, so the trail says who wrote what;
      from THIS CLIENT                       — and one analyst in two tabs gets a
        version each, for the same reason. The extend branch does not advance
        `current_version_no`, so both tabs passed the optimistic-lock check and
        the later save overwrote the earlier paragraph with no conflict and no
        version at all. Skipped when either side sends no client id, so a caller
        written before this behaves as it did;
      written RECENTLY                       — see VERSION_SESSION_MINUTES;
      and this save is not itself NAMED      — asking for a named version always
        appends, because the analyst is marking a point to come back to.

    Pure, so the boundary is tested by passing a stamp rather than by waiting.
    """
    if head is None or version_name is not None:
        return False
    if head.source != "manual" or head.name is not None:
        return False
    if head.created_by != author:
        return False
    written_by_client = getattr(head, "created_by_client", "") or ""
    if client_id and written_by_client and written_by_client != client_id:
        return False
    last = head.updated_at or head.created_at
    if last is None:  # pragma: no cover - defensive: a row with neither stamp
        return False
    # `utcnow()` is tz-aware and a stamp read back from the database is naive, so
    # both sides are flattened before subtracting. Comparing them as they arrive
    # raises TypeError — which, in a predicate that decides whether to append,
    # would have turned every save into a 500.
    elapsed = utcnow().replace(tzinfo=None) - last.replace(tzinfo=None)
    return elapsed <= timedelta(minutes=VERSION_SESSION_MINUTES)


def _head_version(db, section: CamSection) -> SectionVersion | None:
    return db.scalar(select(SectionVersion).where(
        SectionVersion.section_id == section.id,
        SectionVersion.version_no == section.current_version_no,
    ))


def _get_version(db, section_id: str, version_no: int) -> SectionVersion:
    version = db.scalar(select(SectionVersion).where(
        SectionVersion.section_id == section_id,
        SectionVersion.version_no == version_no,
    ))
    if not version:
        raise ApiError.not_found("section version")
    return version


def _cam_json(db, cam: Cam) -> dict:
    out = cam.to_dict()
    out["sections"] = []
    for section in _sections(db, cam.id):
        head = _head_version(db, section)
        out["sections"].append(
            section.to_dict(content=head.content if head else "", head=head))
    # THE MEMO'S VERSION (CPS Theme A6): 1 as drafted, and one more for every
    # version any section gained after its first, an edit, a restore or a
    # regeneration alike. Derived from the version rows, never stored, so it
    # cannot disagree with the history it counts; two exports carrying the same
    # number carry the same text.
    out["memo_version"] = 1 + sum(max(0, int(s.get("current_version_no") or 1) - 1)
                                  for s in out["sections"])
    return out


def _sweep(db, cam: Cam) -> dict:
    """Re-verify every section of this memo whose text no check has seen.

    The accept path (ADR-0024) checks what the MODEL proposes. It cannot check
    what a person TYPES — autosave fires 1.2 seconds after a keystroke stops, and
    a gateway hop per save is not on — so a total an analyst typed by hand reached
    a signed memo with nothing anywhere having looked at it. Sign-off is the one
    moment where a single pass over the whole memo is both cheap and exactly
    right: it happens once, the text is final, and the person doing it is the
    person accountable for what it says.

    Costs one evidence hop per SWEPT section and none for the rest, which is
    usually a handful: a memo's model-drafted sections were verified at generation
    and are skipped. A section drafted per party is still one hop — the evidence
    endpoint returns every block for a section code in one response, and
    `sweep_memo` pools their facts.
    """
    def evidence_for(code: str) -> dict | None:
        return fetch_section_evidence(settings, cam.run_id, code)

    sections = []
    for section in _sections(db, cam.id):
        head = _head_version(db, section)
        # the last text the platform wrote: what a hand-edited portfolio peer
        # comparison is held to (ADR-0050)
        platform = db.scalar(select(SectionVersion).where(
            SectionVersion.section_id == section.id,
            SectionVersion.source.in_(_MACHINE_DRAFTS))
            .order_by(SectionVersion.version_no.desc()).limit(1))
        sections.append({"section_code": section.section_code, "name": section.name,
                         "source": head.source if head else "",
                         "content": head.content if head else "",
                         "platform_content": platform.content if platform else ""})
    return sweep_memo(sections, evidence_for)


def _ensure_editable(cam: Cam) -> None:
    if cam.status == "final":
        raise ApiError.conflict("cam is finalised and can no longer be modified")


def _unified_diff(a: str, b: str, from_label: str, to_label: str) -> str:
    return "\n".join(difflib.unified_diff(
        (a or "").splitlines(), (b or "").splitlines(),
        fromfile=from_label, tofile=to_label, lineterm="",
    ))


def _append_version(db, section: CamSection, *, content: str, source: str,
                    created_by: str, name: str | None = None,
                    created_by_client: str = "") -> SectionVersion:
    now = utcnow()
    version = SectionVersion(
        section_id=section.id, version_no=section.current_version_no + 1,
        content=content, name=name, source=source, created_by=created_by,
        created_by_client=created_by_client,
        base_version_no=section.current_version_no,
        # a version written in one go has a zero-length span; autosave extends it
        created_at=now, updated_at=now,
    )
    db.add(version)
    section.current_version_no = version.version_no
    section.updated_at = now
    return version


# ---------------------------------------------------------------------------
# CAM lifecycle
# ---------------------------------------------------------------------------

@app.post("/api/cams", status_code=201)
def create_cam(body: CamCreate, principal: Principal = Depends(require_service)):
    with SessionLocal() as db:
        # The memo this one replaces: the newest SIGNED memo already on the case.
        # A correction re-run used to leave two rows both chipped `final` with
        # nothing to tell them apart, so "which memo did committee approve" had
        # no answer. A draft is not superseded by anything — it was never issued.
        superseded = db.scalars(
            select(Cam).where(Cam.case_id == body.case_id, Cam.status == "final")
            .order_by(Cam.finalised_at.desc(), Cam.created_at.desc()).limit(1)).first()
        cam = Cam(case_id=body.case_id, run_id=body.run_id, title=body.title,
                  template_key=body.template_key, created_by=body.created_by,
                  model_identity=body.model_identity,
                  supersedes=superseded.id if superseded else None,
                  placeholders=dict(body.placeholders or {}),
                  knowledge_block=body.knowledge_block or None,
                  template_version=body.template_version)
        db.add(cam)
        db.flush()  # populate cam.id before wiring sections
        for spec in body.sections:
            section = CamSection(cam_id=cam.id, section_code=spec.section_code,
                                 name=spec.name, order_no=spec.order, part=spec.part,
                                 fixed_format=spec.fixed_format, current_version_no=1)
            db.add(section)
            db.flush()  # populate section.id for its v1
            db.add(SectionVersion(
                section_id=section.id, version_no=1, content=spec.content,
                source="generated" if spec.generated else "manual",
                created_by=body.created_by, updated_at=utcnow(),
            ))
        db.commit()
        audit.emit(settings, action="cam.created", entity_type="cam", entity_id=cam.id,
                   # the borrower from the memo's own snapshotted placeholders,
                   # so the CAM is findable by the name on it (ADR-0029)
                   entity_label=(cam.placeholders or {}).get("borrower_name", ""),
                   principal=principal, case_id=cam.case_id, run_id=cam.run_id, cam_id=cam.id,
                   detail={"template_key": cam.template_key,
                           "section_codes": [s.section_code for s in body.sections]})
        return _cam_json(db, cam)


class SectionAdd(BaseModel):
    section_code: str
    name: str = ""
    order: int = 0
    content: str = ""
    fixed_format: bool = False


@app.post("/api/cams/{cam_id}/sections", status_code=201)
def add_section(cam_id: str, body: SectionAdd,
                principal: Principal = Depends(require_service)):
    """Late-arrival path: a section that failed during the original run and
    was retried to completion joins its CAM afterwards. If the section already
    exists, the fresh draft lands as a new version instead (idempotent for
    orchestration retries)."""
    with SessionLocal() as db:
        cam = db.get(Cam, cam_id)
        if not cam:
            raise ApiError.not_found("cam")
        _ensure_editable(cam)
        existing = db.scalar(select(CamSection).where(
            CamSection.cam_id == cam.id, CamSection.section_code == body.section_code))
        if existing:
            version = _append_version(db, existing, content=body.content,
                                      source="regeneration", created_by=principal.username)
            db.commit()
            audit.emit(settings, action="cam.section_edited", entity_type="cam_section",
                       entity_id=existing.id, principal=principal, case_id=cam.case_id,
                       run_id=cam.run_id, cam_id=cam.id,
                       detail={"section_code": body.section_code, "source": "regeneration",
                               "version_no": version.version_no})
            return {"section_id": existing.id, "version_no": version.version_no,
                    "created": False}
        section = CamSection(cam_id=cam.id, section_code=body.section_code,
                             name=body.name or body.section_code, order_no=body.order,
                             fixed_format=body.fixed_format, current_version_no=1)
        db.add(section)
        db.flush()
        db.add(SectionVersion(section_id=section.id, version_no=1, content=body.content,
                              source="generated", created_by=principal.username,
                              updated_at=utcnow()))
        db.commit()
        audit.emit(settings, action="cam.section_added", entity_type="cam_section",
                   entity_id=section.id, principal=principal, case_id=cam.case_id,
                   run_id=cam.run_id, cam_id=cam.id,
                   detail={"section_code": body.section_code, "order": body.order})
        return {"section_id": section.id, "version_no": 1, "created": True}


# NOTE ON ORDER: every literal /api/cams/<word> route below is declared BEFORE
# /api/cams/{cam_id}. FastAPI matches in declaration order, so a literal placed
# after the parameterised path is unreachable — the house-template routes sat
# further down the file at first and answered "cam not found", which is a 404
# that looks like a missing record rather than a shadowed route.
# ------------------------------------------------- the bank's own CAM template
#
# A bank-wide configuration artefact, so it is gated on `masters:settings` — the
# same capability that governs the platform's other configuration. Deliberately
# NOT `cam:download`: reading a memo and deciding what every memo looks like are
# different powers.

def _stored_mapping(row) -> tuple[dict, list[str]]:
    """The mapping kept on a template row, and which of it a model proposed.

    One reader for both export paths, so the dry run and the real export can
    never disagree about where a section lands — which would make the dry run
    worthless exactly when it mattered.
    """
    mapping = dict(getattr(row, "mapping", None) or {})
    meta = dict(getattr(row, "mapping_meta", None) or {})
    by_model = [e.get("section_code") for e in (meta.get("entries") or [])
                if e.get("source") == headingmap.AI and e.get("section_code")]
    return mapping, by_model


def _section_catalogue(template_key: str) -> tuple[list[dict], str]:
    """Every section the bank's published CAM format declares, with its purpose.

    The mapping is resolved against the TEMPLATE MASTER rather than against a
    memo, and that is deliberate. This endpoint cannot see a memo's sections —
    which sections a run produces depends on the variants it resolved and the
    conditional sections it skipped — but the template master declares the whole
    format, which is the stable superset and the thing the bank actually
    published. A mapping built against it covers every memo that format can
    produce.

    Resolved with NO industry or products, so every section lands on its base
    prompt. A mapping is a property of the template, not of one transaction, and
    an industry variant's wording would make it one.

    Fails OPEN with a reason: a template must still upload when master-config is
    unreachable. Without the catalogue there is nothing to map, so the mapping is
    empty and the export falls back to the deterministic ladder — exactly as it
    did before mappings existed.
    """
    try:
        with gateway_client(settings, timeout=15.0) as client:
            key = template_key
            if not key:
                resp = client.get("/api/masters/published/templates",
                                  headers=gateway_headers(settings))
                raise_for_error(resp, "published templates")
                published = resp.json() or []
                if not published:
                    return [], "the bank has published no CAM template to map against"
                key = (published[0] or {}).get("key") or ""
            resp = client.get(f"/api/masters/resolve/template/{key}",
                              headers=gateway_headers(settings))
            raise_for_error(resp, "template resolution")
            resolved = resp.json() or {}
    except Exception as exc:
        log.warning("section catalogue unavailable for the heading mapping",
                    exc_info=True)
        return [], f"the section catalogue could not be read ({type(exc).__name__})"

    out = []
    for section in resolved.get("sections") or []:
        code = section.get("section_code") or ""
        if not code:
            continue
        payload = (section.get("prompt") or {}).get("payload") or {}
        out.append({"section_code": code,
                    "name": section.get("name") or payload.get("section_name") or code,
                    "purpose": headingmap.purpose_of(payload)})
    return out, "" if out else "the published CAM template declares no sections"


def _propose_headings(sections: list[dict],
                      headings: list[str]) -> tuple[list[dict], str, str]:
    """Ask genai to place what text matching could not. `(proposals, model, why-not)`.

    Fails OPEN in every direction — no model configured, the service down, a
    reply that is not JSON — because a template upload that failed because a
    model was unavailable would be a worse product than one whose mapping is
    deterministic-only and says so.
    """
    try:
        # 50 s told to genai, inside this client's own 60 s
        with gateway_client(settings, timeout=60.0) as client:
            resp = client.post("/api/genai/map-headings",
                               json={"sections": sections, "headings": headings},
                               headers=genai_headers(settings, 50))
            raise_for_error(resp, "heading mapping")
            body = resp.json() or {}
    except Exception as exc:
        log.warning("the heading-mapping call was unavailable", exc_info=True)
        return [], "", f"the mapping model could not be reached ({type(exc).__name__})"

    if body.get("offline"):
        # The offline stand-in answers by word overlap and caps its own
        # confidence below the floor, so it places almost nothing. Say that,
        # rather than leaving an administrator to wonder why a mapping came back
        # thin on a platform with no model configured.
        return (body.get("mappings") or []), str(body.get("model") or ""), (
            "no model is configured, so only word overlap was available and "
            "little of it clears the confidence floor")
    return (body.get("mappings") or []), str(body.get("model") or ""), ""


def resolve_mapping(raw: bytes, template_key: str, *,
                    overrides: dict | None = None
                    ) -> tuple[list[str], headingmap.Resolution]:
    """The template's headings, and the mapping resolved against them.

    The ladder in one place, so an upload and a later re-run cannot drift:
    deterministic rungs, then the model on the residual only, then an
    administrator's overrides over everything.
    """
    # Section anchors only: the cover title is a heading but not a home.
    found = house.section_headings(raw)
    sections, catalogue_error = _section_catalogue(template_key)
    if not sections:
        return found, headingmap.Resolution(unclaimed=list(found),
                                            ai_skipped=catalogue_error)

    resolution = headingmap.deterministic(sections, found, key=house.match_key)
    open_sections, open_headings = headingmap.candidates(
        sections, found, resolution.mapping, key=house.match_key)
    if open_sections and open_headings:
        proposals, model, why_not = _propose_headings(open_sections, open_headings)
        resolution.ai_skipped = why_not
        headingmap.apply_ai(resolution, proposals, found, model_identity=model)
    elif not open_sections:
        resolution.ai_skipped = "every section matched a heading by text"
    else:
        resolution.ai_skipped = "the template had no unclaimed heading left to offer"

    if overrides:
        headingmap.apply_manual(resolution, overrides, found)
    return found, resolution


@app.post("/api/cams/house-template", status_code=201)
def upload_house_template(file: UploadFile = File(...),
                          template_key: str = Form(""),
                          principal: Principal = Depends(require("masters:settings"))):
    """Upload the bank's own CAM template (.docx).

    Answers with the headings it found — what the formatter will treat as an
    anchor — so that is visible before any memo is exported onto the template.
    Whether those headings cover a given memo's sections is a different question,
    answered against a real memo by the dry run below; it cannot be answered here,
    because which sections a memo has depends on the variants resolved for its run.

    Supersedes the previous template rather than overwriting it: a memo exported
    last quarter was produced by a particular file, and the export event's hash
    has to resolve to something.
    """
    raw = file.file.read()
    if not raw:
        raise ApiError.validation("the uploaded template is empty")
    if len(raw) > MAX_TEMPLATE_BYTES:
        raise ApiError.validation(
            f"template is {len(raw) // 1024} KB; the limit is "
            f"{MAX_TEMPLATE_BYTES // (1024 * 1024)} MB")
    if not (file.filename or "").lower().endswith(".docx"):
        raise ApiError.validation("the house template must be a .docx file")
    try:
        found = house.headings(raw)
    except Exception as exc:                     # not a readable docx at all
        raise ApiError.validation(f"could not read the .docx: {exc}")
    if not found:
        raise ApiError.validation(
            "no headings found in the template. Sections are matched to the "
            "template's headings, so a document with none has nowhere to put a memo")

    # Resolve the mapping NOW, once, and store it (ADR-0032). Every failure
    # inside this is open: the mapping degrades to deterministic-only, or to
    # empty, and says which — an upload never fails because a model or
    # master-config was unavailable.
    found, resolution = resolve_mapping(raw, template_key or "")

    digest = hashlib.sha256(raw).hexdigest()
    with SessionLocal() as db:
        for previous in db.scalars(select(HouseTemplate).where(
                HouseTemplate.active.is_(True),
                HouseTemplate.template_key == (template_key or ""))).all():
            previous.active = False
        row = HouseTemplate(template_key=template_key or "", filename=file.filename,
                            sha256=digest, size_bytes=len(raw), content=raw,
                            headings=found, uploaded_by=principal.username,
                            mapping=dict(resolution.mapping),
                            mapping_meta={**resolution.as_dict(),
                                          "resolved_at": iso(utcnow())})
        db.add(row)
        db.commit()
        out = row.to_dict()
    audit.emit(settings, action="template.uploaded", entity_type="house_template",
               entity_id=out["id"], principal=principal,
               detail={"filename": out["filename"], "sha256": digest,
                       "template_key": out["template_key"], "headings": len(found),
                       # The mapping is configuration that decides where credit
                       # content lands, so how it was arrived at belongs in the
                       # trail — including the identity of any model that
                       # proposed part of it (ADR-0032).
                       "mapping": resolution.by_source(),
                       "mapping_model": resolution.model_identity,
                       "mapping_unmapped": resolution.unmapped()})
    return out


class MappingOverrides(BaseModel):
    """An administrator's own answers: section_code -> heading, or -> "".

    The empty string is a first-class answer meaning "this template has no home
    for that section; append it". Honoured and remembered, so the platform stops
    proposing one on every re-resolve — which is the difference between a surface
    that can be corrected and one that argues back.
    """
    overrides: dict[str, str] = Field(default_factory=dict)
    # Re-run the whole ladder against the stored bytes before applying the
    # overrides. Used when the section catalogue has changed — a section added to
    # the format, a prompt renamed — or when the first resolve ran with no model
    # configured and one is configured now.
    rerun: bool = False


@app.patch("/api/cams/house-template/mapping")
def update_house_mapping(body: MappingOverrides,
                         template_key: str = "",
                         principal: Principal = Depends(require("masters:settings"))):
    """Correct the mapping, and optionally re-resolve it first.

    Gated on `masters:settings` like the upload: deciding where every memo's
    content lands in the bank's document is the same class of power as deciding
    what the document is.

    An override to a heading the template does not carry is IGNORED rather than
    rejected, for the same reason the model's are — the anchor has to exist — and
    the reply carries the resulting mapping so a caller sees exactly what stuck.
    """
    with SessionLocal() as db:
        row = _active_house(db, template_key)
        if row is None:
            raise ApiError.not_found("house template")
        raw = bytes(row.content)

        if body.rerun:
            found, resolution = resolve_mapping(raw, row.template_key or "",
                                                overrides=body.overrides)
        else:
            # Rebuild the stored resolution from its own record, then apply the
            # overrides on top. The stored entries ARE the previous answer; going
            # back to the ladder here would silently re-decide rows an
            # administrator had already accepted.
            found = list(row.headings or [])
            meta = dict(row.mapping_meta or {})
            resolution = headingmap.Resolution(
                mapping=dict(row.mapping or {}),
                entries=[headingmap.Entry(**{k: v for k, v in e.items()
                                             if k in ("section_code", "heading",
                                                      "source", "confidence", "reason")})
                         for e in (meta.get("entries") or [])],
                unclaimed=list(meta.get("unclaimed") or []),
                ai_skipped=str(meta.get("ai_skipped") or ""),
                model_identity=str(meta.get("model_identity") or ""))
            headingmap.apply_manual(resolution, body.overrides, found)

        row.mapping = dict(resolution.mapping)
        row.mapping_meta = {**resolution.as_dict(), "resolved_at": iso(utcnow())}
        db.commit()
        out = row.to_dict()

    audit.emit(settings, action="template.mapping_updated",
               entity_type="house_template", entity_id=out["id"], principal=principal,
               detail={"template_key": out["template_key"],
                       "rerun": bool(body.rerun),
                       "overrides": {k: v[:120] for k, v in (body.overrides or {}).items()},
                       "mapping": resolution.by_source()})
    return out


@app.get("/api/cams/house-template")
def get_house_template(template_key: str = "",
                       principal: Principal = Depends(require("masters:read"))):
    """The active template's metadata, or null. Never the bytes — see `to_dict`."""
    with SessionLocal() as db:
        row = _active_house(db, template_key)
        return row.to_dict() if row else None


@app.get("/api/cams/house-template/download")
def download_house_template(template_key: str = "",
                            principal: Principal = Depends(require("masters:settings"))):
    """The file itself, so an administrator can retrieve what is in force."""
    with SessionLocal() as db:
        row = _active_house(db, template_key)
        if not row:
            raise ApiError.not_found("house template")
        content, name = row.content, row.filename
    return Response(content=content, media_type=DOCX_MEDIA_TYPE,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.delete("/api/cams/house-template", status_code=200)
def retire_house_template(template_key: str = "",
                          principal: Principal = Depends(require("masters:settings"))):
    """Stop using the house template; exports fall back to the generic render.
    The row is deactivated, not deleted — an old export's hash must still resolve."""
    with SessionLocal() as db:
        row = _active_house(db, template_key)
        if not row:
            raise ApiError.not_found("house template")
        row.active = False
        db.commit()
        out = row.to_dict()
    audit.emit(settings, action="template.retired", entity_type="house_template",
               entity_id=out["id"], principal=principal,
               detail={"filename": out["filename"], "sha256": out["sha256"]})
    return out


@app.get("/api/cams/{cam_id}/house-template/check")
def check_house_template(cam_id: str, principal: Principal = Depends(require_view)):
    """A DRY RUN against a real memo: which sections the template anchors, which it
    has no heading for, which of its headings nothing claimed, and what would
    happen to every pre-drawn table. Nothing is written and no file is returned —
    this is the question "would exporting this be clean?" answered before it is."""
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        cam_json = _cam_json(db, cam)
        row = _active_house(db, cam.template_key)
        if not row:
            raise ApiError.not_found("house template")
        template, meta = row.content, row.to_dict()
    stored, by_model = _stored_mapping(row)
    _bytes, report = house.fill(template, cam_json, sha256=meta["sha256"],
                                stored=stored, by_model=by_model)
    return {"cam_id": cam_id, "template": meta, "report": report.as_dict()}


# --------------------------------------------- the review half of the lifecycle
#
# Gated on `analytics:read` or a service token — NOT on `require_view`. The
# payload is counts, ids and timestamps: no borrower name, no section content, no
# memo text. That makes it readable by the same audience as the portfolio
# dashboard, which is the point of building it. Actor usernames are included
# because every holder of `analytics:read` here also holds `audit:read` and can
# already read the actor on every event in the trail, so this discloses nothing
# new; the ids are what let orchestration join a run to the memo it produced.
require_lifecycle = require_any("analytics:read", service=True)


@app.get("/api/cams/lifecycle")
def cams_lifecycle(days: int = Query(90, ge=1, le=3650),
                   principal: Principal = Depends(require_lifecycle)):
    """What happened to each memo after it was drafted — counts only.

    Generation lives in the orchestration service and review lives here, so the
    portfolio dashboard could report a median draft time of eighteen seconds and
    nothing at all about the weeks a memo then spends on a desk. This is the half
    it was missing: who wrote the signed text, how long review took, which
    suggestions were refused, and which runs produced a memo that was actually
    finalised — a question orchestration cannot answer alone, because `Run` holds
    `cam_id` but no CAM status.

    Every query below names its columns. `SectionVersion.content` holds the whole
    memo corpus, so selecting the model would pull every draft of every section
    into memory to count four source labels; and the sections and versions are
    reached by JOINING the window rather than by an `IN` list of ids, which would
    grow past SQLite's variable limit on a real book.
    """
    own = rbac.is_own_scoped(principal.roles)
    cutoff = utcnow() - timedelta(days=days)
    with SessionLocal() as db:
        window = [Cam.created_at >= cutoff]
        if own:
            window.append(Cam.created_by == principal.username)

        cams = [{"id": r.id, "case_id": r.case_id, "run_id": r.run_id,
                 "status": r.status, "created_by": r.created_by,
                 "created_at": r.created_at, "finalised_by": r.finalised_by,
                 "finalised_at": r.finalised_at, "model_identity": r.model_identity}
                for r in db.execute(select(
                    Cam.id, Cam.case_id, Cam.run_id, Cam.status, Cam.created_by,
                    Cam.created_at, Cam.finalised_by, Cam.finalised_at,
                    Cam.model_identity).where(*window)).all()]

        sections = [{"cam_id": r.cam_id, "id": r.id, "section_code": r.section_code,
                     "fixed_format": bool(r.fixed_format),
                     "current_version_no": r.current_version_no,
                     "updated_at": r.updated_at}
                    for r in db.execute(select(
                        CamSection.cam_id, CamSection.id, CamSection.section_code,
                        CamSection.fixed_format, CamSection.current_version_no,
                        CamSection.updated_at)
                        .join(Cam, Cam.id == CamSection.cam_id)
                        .where(*window)).all()]

        # source, version_no, created_by, created_at — and NOT content
        versions = [{"section_id": r.section_id, "version_no": r.version_no,
                     "source": r.source, "created_by": r.created_by,
                     "created_at": r.created_at}
                    for r in db.execute(select(
                        SectionVersion.section_id, SectionVersion.version_no,
                        SectionVersion.source, SectionVersion.created_by,
                        SectionVersion.created_at)
                        .join(CamSection, CamSection.id == SectionVersion.section_id)
                        .join(Cam, Cam.id == CamSection.cam_id)
                        .where(*window)).all()]

        suggestions = [{"cam_id": r.cam_id, "status": r.status,
                        "reject_reason": r.reject_reason}
                       for r in db.execute(select(
                           Suggestion.cam_id, Suggestion.status, Suggestion.reject_reason)
                           .join(Cam, Cam.id == Suggestion.cam_id)
                           .where(*window)).all()]

    summary = lifecycle.summarise(cams, sections, versions, suggestions,
                                  scope="own" if own else "all")
    return {"generated_at": iso(utcnow()), "window_days": days, **summary}


@app.get("/api/cams/revision-instructions")
def cams_revision_instructions(days: int = Query(90, ge=1, le=3650),
                               principal: Principal = Depends(require_lifecycle)):
    """What analysts ASKED the assistant to change, per section code.

    The sibling of `/api/cams/lifecycle`, and the half of the same question it
    could not answer. That aggregate says a section is rewritten by hand on most
    memos, which establishes THAT its prompt is weak and nothing about how. This
    says what people asked for instead, in their own words.

    Joined to the section CODE, because that is the unit a prompt is published
    on and a `Suggestion` carries a section id. Rejected requests are served
    alongside accepted ones: an instruction the assistant could not satisfy is
    evidence about the prompt too, and often the better evidence.

    No memo text. `proposed_content`, `diff` and `block_review` are not selected
    — `block_review` least of all, since it holds every block's text and would
    pull the memo corpus into memory to count four status labels, which is the
    reasoning the lifecycle query's own column list follows. `verification` is
    loaded and reduced to counts before it leaves; the strings inside it quote
    the memo.
    """
    own = rbac.is_own_scoped(principal.roles)
    cutoff = utcnow() - timedelta(days=days)
    with SessionLocal() as db:
        window = [Cam.created_at >= cutoff]
        if own:
            window.append(Cam.created_by == principal.username)

        rows = [{"section_code": r.section_code, "fixed_format": r.fixed_format,
                 "status": r.status, "instruction": r.instruction,
                 "created_at": r.created_at, "decided_at": r.decided_at,
                 "verification": r.verification}
                for r in db.execute(select(
                    CamSection.section_code, CamSection.fixed_format,
                    Suggestion.status, Suggestion.instruction,
                    Suggestion.created_at, Suggestion.decided_at,
                    Suggestion.verification)
                    .join(CamSection, CamSection.id == Suggestion.section_id)
                    .join(Cam, Cam.id == Suggestion.cam_id)
                    .where(*window)
                    .order_by(Suggestion.created_at.desc())
                    .limit(lifecycle.MAX_INSTRUCTIONS)).all()]

    instructions = [lifecycle.instruction_row(r) for r in rows
                    if (r["instruction"] or "").strip()]
    return {"generated_at": iso(utcnow()), "window_days": days,
            "scope": "own" if own else "all",
            # Stated, so a consumer counting recurrences knows whether it is
            # counting all of them. The cap bites newest-first, so a truncated
            # corpus is the RECENT corpus rather than an arbitrary slice.
            "truncated": len(rows) >= lifecycle.MAX_INSTRUCTIONS,
            "instructions": instructions}


@app.get("/api/cams")
def list_cams(case_id: str | None = None,
              principal: Principal = Depends(require_view)):
    with SessionLocal() as db:
        stmt = select(Cam).order_by(Cam.created_at)
        if case_id:
            stmt = stmt.where(Cam.case_id == case_id)
        if rbac.is_own_scoped(principal.roles):
            stmt = stmt.where(Cam.created_by == principal.username)
        return [cam.to_dict() for cam in db.scalars(stmt).all()]


@app.get("/api/cams/case-ids")
def cams_case_ids(principal: Principal = Depends(require_service)):
    """Every case id this service still holds a memo for. Service-internal.

    Read by the document service's retention sweep, which must not destroy the
    documents a surviving memo cites: the two sweeps anchor on different
    timestamps (`Case.created_at` and `Cam.created_at`) and a case is always
    created first, so without this the sources went before the memo.
    """
    with SessionLocal() as db:
        rows = db.scalars(select(Cam.case_id).distinct()).all()
    return {"case_ids": [r for r in rows if r]}


@app.delete("/api/cams/{cam_id}", status_code=204)
def delete_cam(cam_id: str, principal: Principal = Depends(require("cam:edit"))):
    """Remove a DRAFT memo and everything hanging off it.

    An analyst who generated from the wrong template landed a permanent second
    CAM on the case with no way to remove it, and two memos titled the same way
    is how "which one did committee approve" stops having an answer. A signed
    memo is never removed: it was issued, and the trail records that it was.
    """
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        if cam.status != "draft":
            raise ApiError.conflict("a signed memo cannot be removed")
        sections = list(db.scalars(
            select(CamSection).where(CamSection.cam_id == cam.id)).all())
        section_ids = [x.id for x in sections]
        versions = (list(db.scalars(select(SectionVersion).where(
            SectionVersion.section_id.in_(section_ids))).all()) if section_ids else [])
        suggestions = list(db.scalars(
            select(Suggestion).where(Suggestion.cam_id == cam.id)).all())
        chats = list(db.scalars(
            select(ChatMessage).where(ChatMessage.cam_id == cam.id)).all())
        detail = {"title": cam.title, "sections": len(sections),
                  "versions": len(versions), "run_id": cam.run_id}
        case_id, run_id = cam.case_id, cam.run_id
        # A later memo recorded this one as the thing it replaced; that record
        # would now point at nothing.
        db.execute(update(Cam).where(Cam.supersedes == cam.id).values(supersedes=None))
        for row in (*versions, *suggestions, *chats, *sections, cam):
            db.delete(row)
        db.commit()
    audit.emit(settings, action="cam.deleted", entity_type="cam", entity_id=cam_id,
               entity_label=detail["title"], principal=principal, case_id=case_id,
               run_id=run_id, cam_id=cam_id, detail=detail)
    return Response(status_code=204)


@app.get("/api/cams/{cam_id}")
def get_cam(cam_id: str, principal: Principal = Depends(require_view)):
    with SessionLocal() as db:
        return _cam_json(db, _get_cam(db, cam_id, principal))


# The sources of a section's first draft: the model's, written once or again.
_MACHINE_DRAFTS = ("generated", "regeneration")


@app.get("/api/cams/{cam_id}/edits")
def get_cam_edits(cam_id: str, principal: Principal = Depends(require_service)):
    """What analysts changed in a finalised memo, for the knowledge base alone
    (ADR-0048, spec "analysts' edits" §1.2). Service tokens only.

    Each section a person changed, with two texts: its first draft, the
    model's earliest version of it, and its signed text, the head version of a
    memo that takes no edit any more. A section is left out when it has no
    first draft, when its signed text is not a person's version (a section the
    model wrote again after an analyst's edit holds none of the analyst's
    text), or when its signed text is its draft again. `human_versions` counts
    a person's versions after the first draft. No title, which names the
    borrower; no usernames; nothing of the chat. Versions are read by named
    columns, and only the two versions sent are read whole.
    """
    with SessionLocal() as db:
        cam = db.get(Cam, cam_id)
        if not cam:
            raise ApiError.not_found("cam")
        if cam.status != "final":
            # no draft text leaves the service
            raise ApiError.conflict("cam is not finalised")
        sections = [s for s in _sections(db, cam.id)
                    if s.section_code not in GENERATED_SECTION_CODES]
        versions: dict[str, list] = {}
        for row in db.execute(select(SectionVersion.section_id, SectionVersion.version_no,
                                     SectionVersion.source)
                              .join(CamSection, CamSection.id == SectionVersion.section_id)
                              .where(CamSection.cam_id == cam.id)).all():
            versions.setdefault(row.section_id, []).append(row)
        out = []
        for section in sections:
            rows = sorted(versions.get(section.id, []), key=lambda r: r.version_no)
            draft = next((r for r in rows if r.source in _MACHINE_DRAFTS), None)
            final = next((r for r in rows if r.version_no == section.current_version_no), None)
            if draft is None or final is None or final.source not in lifecycle.HUMAN_SOURCES \
                    or draft.version_no == final.version_no:
                continue
            human = sum(1 for r in rows if r.source in lifecycle.HUMAN_SOURCES
                        and r.version_no > draft.version_no)
            if not human:
                continue
            content = dict(db.execute(
                select(SectionVersion.version_no, SectionVersion.content).where(
                    SectionVersion.section_id == section.id,
                    SectionVersion.version_no.in_([draft.version_no, final.version_no]))).all())
            if (content.get(draft.version_no) or "") == (content.get(final.version_no) or ""):
                continue
            out.append({"section_code": section.section_code, "name": section.name,
                        "part": section.part or "", "order": section.order_no,
                        "fixed_format": bool(section.fixed_format), "human_versions": human,
                        "draft": {"version_no": draft.version_no, "source": draft.source,
                                  "content": content.get(draft.version_no) or ""},
                        "final": {"version_no": final.version_no, "source": final.source,
                                  "content": content.get(final.version_no) or ""}})
        return {"cam_id": cam.id, "case_id": cam.case_id, "template_key": cam.template_key,
                "status": cam.status, "finalised_at": iso(cam.finalised_at),
                "sections_total": len(sections), "sections": out}


# ---------------------------------------------------------------------------
# Section editing & version history (FR-E02/E03/E09)
# ---------------------------------------------------------------------------

@app.put("/api/cams/{cam_id}/sections/{section_id}")
def edit_section(cam_id: str, section_id: str, body: SectionEdit,
                 principal: Principal = Depends(require("cam:edit"))):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        section = _get_section(db, cam, section_id)
        _ensure_editable(cam)
        if section.section_code in GENERATED_SECTION_CODES:
            raise ApiError.validation(_UNEDITABLE_REASON[section.section_code])
        if body.base_version_no != section.current_version_no:
            raise ApiError.conflict(
                f"section was updated elsewhere (base v{body.base_version_no} "
                f"!= current v{section.current_version_no})")

        head = _head_version(db, section)
        reason = (body.reason or "").strip()
        if not reason and _session_is_open(head, principal.username, body.version_name,
                                           body.client_id):
            # Inside an editing session: extend it rather than mint a version per
            # keystroke-save. The session's own span grows; nothing before it is
            # touched.
            head.content = body.content
            head.updated_at = utcnow()
            section.updated_at = head.updated_at
            version = head
        else:
            version = _append_version(db, section, content=body.content, source="manual",
                                      created_by=principal.username, name=body.version_name,
                                      created_by_client=body.client_id)
            version.reason = reason
        db.commit()
        audit.emit(settings, action="cam.section_edited", entity_type="cam_section",
                   entity_id=section.id, principal=principal, case_id=cam.case_id,
                   run_id=cam.run_id, cam_id=cam.id,
                   detail={"section_code": section.section_code,
                           "version_no": version.version_no,
                           "named": body.version_name is not None,
                           **({"reason": reason} if reason else {})})
        return {**version.to_dict(), "content": version.content}


@app.get("/api/cams/{cam_id}/sections/{section_id}/versions")
def list_versions(cam_id: str, section_id: str,
                  principal: Principal = Depends(require_view)):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        section = _get_section(db, cam, section_id)
        versions = db.scalars(
            select(SectionVersion).where(SectionVersion.section_id == section.id)
            .order_by(SectionVersion.version_no.desc())
        ).all()
        return [v.to_dict() for v in versions]


@app.get("/api/cams/{cam_id}/sections/{section_id}/versions/{version_no}")
def get_version(cam_id: str, section_id: str, version_no: int,
                principal: Principal = Depends(require_view)):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        section = _get_section(db, cam, section_id)
        version = _get_version(db, section.id, version_no)
        return {**version.to_dict(), "content": version.content}


@app.get("/api/cams/{cam_id}/sections/{section_id}/diff")
def diff_versions(cam_id: str, section_id: str,
                  from_no: int = Query(alias="from"), to_no: int = Query(alias="to"),
                  principal: Principal = Depends(require_view)):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        section = _get_section(db, cam, section_id)
        v_from = _get_version(db, section.id, from_no)
        v_to = _get_version(db, section.id, to_no)
        return {"diff": _unified_diff(v_from.content, v_to.content,
                                      f"v{from_no}", f"v{to_no}")}


@app.post("/api/cams/{cam_id}/sections/{section_id}/versions/{version_no}/restore")
def restore_version(cam_id: str, section_id: str, version_no: int,
                    principal: Principal = Depends(require("cam:edit"))):
    """Bring an earlier version's text back as the current one.

    RESTORING APPENDS. It does not rewind: a new version is written carrying the
    old text, and the version being restored away from stays in the history with
    its author and its span intact. Rewinding would let an analyst delete a state
    a reviewer had already read, from a record the audit trail says is complete —
    and the trail would still show the edit that produced it, pointing at content
    no longer anywhere in the system.

    The restored version is NAMED, for two reasons. A reader of the history needs
    to see that v7 is v3 come back rather than a seventh independent draft; and a
    named version never joins an editing session, so the next keystroke appends
    instead of overwriting the thing just recovered.

    Refused on a finalised CAM by `_ensure_editable`, like every other edit path:
    a signed memo is immutable, and there is no reopen.
    """
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        section = _get_section(db, cam, section_id)
        _ensure_editable(cam)
        if section.section_code in GENERATED_SECTION_CODES:
            raise ApiError.validation(_UNEDITABLE_REASON[section.section_code])
        source = _get_version(db, section.id, version_no)
        if version_no == section.current_version_no:
            raise ApiError.validation(
                f"v{version_no} is already the current version of this section")
        version = _append_version(db, section, content=source.content, source="manual",
                                  created_by=principal.username,
                                  name=f"Restored from v{version_no}")
        db.commit()
        audit.emit(settings, action="cam.section_restored", entity_type="cam_section",
                   entity_id=section.id, principal=principal, case_id=cam.case_id,
                   run_id=cam.run_id, cam_id=cam.id,
                   detail={"section_code": section.section_code,
                           "restored_from": version_no,
                           "version_no": version.version_no})
        return {**version.to_dict(), "content": version.content}


@app.post("/api/cams/{cam_id}/sections/{section_id}/versions", status_code=201)
def regenerate_version(cam_id: str, section_id: str, body: RegenerationInput,
                       principal: Principal = Depends(require_service)):
    """Regeneration path: orchestration posts the newly generated content as a
    new version (contracts.md §5); orchestration emits the run.* audit event."""
    with SessionLocal() as db:
        cam = db.get(Cam, cam_id)
        if not cam:
            raise ApiError.not_found("cam")
        section = _get_section(db, cam, section_id)
        _ensure_editable(cam)
        version = _append_version(db, section, content=body.content,
                                  source="regeneration", created_by=principal.username)
        db.commit()
        audit.emit(settings, action="cam.section_edited", entity_type="cam_section",
                   entity_id=section.id, principal=principal, case_id=cam.case_id,
                   run_id=cam.run_id, cam_id=cam.id,
                   detail={"section_code": section.section_code,
                           "version_no": version.version_no, "source": "regeneration"})
        return version.to_dict()


# ---------------------------------------------------------------------------
# Conversational editing (FR-E05/E06)
# ---------------------------------------------------------------------------

def _document_content(db, cam: Cam) -> str:
    """Whole-document markdown used as grounding for document-scoped chat.

    Part headings are emitted on the first section of each part so the advisory
    chat sees the same structure the exports render.
    """
    parts: list[str] = []
    current_part = None
    for section in _sections(db, cam.id):
        head = _head_version(db, section)
        part = (section.part or "").strip()
        if part and part != current_part:
            parts.append(f"# {part}")
        current_part = part
        parts.append(f"## {section.name}\n\n{head.content if head else ''}")
    return "\n\n".join(parts)


@app.post("/api/cams/{cam_id}/chat")
def chat(cam_id: str, body: ChatInput,
         principal: Principal = Depends(require("cam:converse"))):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        _ensure_editable(cam)

        section = None
        if body.scope == "section":
            if not body.section_id:
                raise ApiError.validation("section_id is required for section-scoped chat")
            section = _get_section(db, cam, body.section_id)
            if section.section_code in GENERATED_SECTION_CODES:
                raise ApiError.validation(_UNEDITABLE_REASON[section.section_code])
            head = _head_version(db, section)
            current_content = head.content if head else ""
        else:
            current_content = _document_content(db, cam)

        rules = fetch_standing_rules()
        user_msg = ChatMessage(cam_id=cam.id, scope=body.scope,
                               section_id=section.id if section else None, role="user",
                               content=body.message,
                               attached_document_ids=body.attached_document_ids)
        db.add(user_msg)
        db.flush()  # populate user_msg.id for the suggestion linkage

        # The attached documents, read pinned to THIS memo's transaction (the ids
        # arrive from the client, and the token that reads them is a service
        # token), and planned as the memo's calls are (D-19): whole when they
        # fit, otherwise the run's reading facts and the passages most relevant
        # to the message. Never the opening part of a file.
        attached = list(dict.fromkeys(body.attached_document_ids))
        planned = _chat_grounding(cam, section, body.message, attached) if attached else None
        payload = {
            "current_content": current_content,
            "instruction": body.message,
            "scope": body.scope,
            "grounding_docs": planned["docs"] if planned else [],
            "preferences": None,
            # The two GOVERNED layers, so the assistant is bound by what bound the
            # drafter. Resolved here rather than in the genai gateway: the gateway
            # composes prompts and does not decide which masters apply. The
            # standing rules carry {{placeholders}} about the deal, substituted
            # from the memo's own snapshot — otherwise a rule reading "this
            # proposal is written up in {{presentation_currency}}" reaches the
            # model with the token still in it.
            "global_rules": _fill(rules["global_rules"], cam.placeholders),
            "agent_rules": _fill(rules["agent_rules"], cam.placeholders),
        }
        if (cam.knowledge_block or "").strip() and settings.knowledge_block_enabled:
            # the block the memo was drafted with, the same bytes its drafting
            # calls sent (D-15); the switch is read now, at chat time
            payload["knowledge_block"] = cam.knowledge_block
        if planned and planned["facts"]:
            # what the run's reading took from every part of a long attachment
            payload["facts"] = planned["facts"]
        try:
            reply = genai_edit(payload)
        except ApiError as exc:
            # A prompt the model rejects as too long, or reads only in part, is
            # planned again at half the budget, once (3.8); then the chat answers
            # with the error, as other model failures do.
            if not planned or exc.code not in ("prompt_too_long", "prompt_truncated"):
                raise
            planned = _chat_grounding(cam, section, body.message, attached, halved=True)
            payload["grounding_docs"] = planned["docs"]
            payload.pop("facts", None)
            if planned["facts"]:
                payload["facts"] = planned["facts"]
            reply = genai_edit(payload)
        not_read = _not_read_lines(cam, planned) if planned else []
        proposed = reply.get("proposed_content") or ""
        rationale = reply.get("rationale") or ""
        _u = reply.get("usage") or {}
        log.info("agent-tokens agent=conversational_copilot cam=%s scope=%s model=%s in=%d out=%d",
                 cam.id, body.scope, reply.get("model", "") or "unknown",
                 int(_u.get("input_tokens", 0)), int(_u.get("output_tokens", 0)))

        suggestion = None
        if body.scope == "section" and not proposed.strip():
            # An EMPTY proposal is not a revision, it is a failed call. Building a
            # suggestion out of it produced a full-deletion diff described to the
            # analyst as "Proposed revision attached as a tracked suggestion" —
            # one click from blanking a section of a credit memo. It also blocked
            # finalise until somebody decided on it.
            log.warning("empty proposal from the model for cam=%s section=%s; "
                        "no suggestion created", cam.id, section.section_code)
            assistant_content = (
                "The model returned no replacement text for this section, so there is "
                "nothing to propose. Nothing has been changed. Try a more specific "
                "instruction, or edit the section directly."
            )
        elif body.scope == "section":
            # FR-E06: AI proposals ALWAYS land as pending suggestions —
            # nothing touches the document except an explicit accept.
            # The DETERMINISTIC checks the drafter passed, run on the proposal
            # before the analyst decides (ADR-0024). Accepting used to run neither
            # the structural contract nor figure traceability, so the one path a
            # person actually uses to change a memo was the one path with no
            # arithmetic check on it. Computed here rather than only at accept, so
            # the card can say what the revision would break while there is still
            # a decision to make.
            verdict = verify_revision(
                current_content, proposed,
                fetch_section_evidence(settings, cam.run_id, section.section_code))
            suggestion = Suggestion(
                cam_id=cam.id, section_id=section.id, chat_message_id=user_msg.id,
                instruction=body.message, proposed_content=proposed,
                diff=_unified_diff(current_content, proposed, "current", "proposed"),
                # The same proposal as BLOCKS of the memo (ADR-0028). Computed
                # here beside the unified diff, not in the browser: it is
                # deterministic logic that decides what a reviewer is shown, so
                # it belongs where it can be tested exactly — and it is a
                # snapshot against `base_version_no` for the same reason `diff`
                # is, since the section moves on while the proposal waits.
                block_review=blockdiff.block_review(current_content, proposed),
                verification=verdict,
                # WHICH text this revises. Checked again at accept: the analyst may
                # have improved the section by hand while thinking about it.
                base_version_no=section.current_version_no,
                # ...and what governed it, so "under which method was this memo
                # edited" is answerable from the database a year later
                model_identity=reply.get("model") or "",
                standing_rules_version=rules["global_rules_version"],
                copilot_rules_version=rules["agent_rules_version"],
            )
            db.add(suggestion)
            assistant_content = rationale or "Proposed revision attached as a tracked suggestion."
        else:
            assistant_content = proposed or rationale
        if not_read:
            # said plainly, never silent: the pages of an attachment this answer
            # did not read, and whether a reading of them has started (L7)
            assistant_content = "\n\n".join([assistant_content, *not_read])

        assistant_msg = ChatMessage(cam_id=cam.id, scope=body.scope,
                                    section_id=section.id if section else None,
                                    role="assistant", content=assistant_content)
        db.add(assistant_msg)
        db.commit()

        audit.emit(settings, action="cam.chat_message", entity_type="chat_message",
                   entity_id=user_msg.id, principal=principal, case_id=cam.case_id,
                   run_id=cam.run_id, cam_id=cam.id,
                   detail={"scope": body.scope,
                           "attached_document_ids": body.attached_document_ids,
                           # how the attachments were read, counts only (D-19)
                           **({"grounding": planned["counts"]} if planned else {})})
        if suggestion:
            audit.emit(settings, action="cam.suggestion_created", entity_type="suggestion",
                       entity_id=suggestion.id, principal=principal, case_id=cam.case_id,
                       run_id=cam.run_id, cam_id=cam.id,
                       detail={"instruction": body.message[:120],
                               "section_code": section.section_code})
        return {"message": user_msg.to_dict(), "reply": assistant_msg.to_dict(),
                "suggestion": suggestion.to_dict() if suggestion else None}


@app.get("/api/cams/{cam_id}/chat")
def list_chat(cam_id: str, section_id: str | None = None,
              principal: Principal = Depends(require_view)):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        stmt = select(ChatMessage).where(ChatMessage.cam_id == cam.id)
        if section_id:
            stmt = stmt.where(ChatMessage.section_id == section_id)
        messages = db.scalars(stmt.order_by(ChatMessage.created_at, ChatMessage.id)).all()
        return [m.to_dict() for m in messages]


@app.get("/api/cams/{cam_id}/suggestions")
def list_suggestions(cam_id: str, status: str | None = None,
                     principal: Principal = Depends(require_view)):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        stmt = select(Suggestion).where(Suggestion.cam_id == cam.id)
        if status:
            stmt = stmt.where(Suggestion.status == status)
        return [s.to_dict() for s in db.scalars(stmt.order_by(Suggestion.created_at)).all()]


def _get_suggestion(db, cam: Cam, suggestion_id: str) -> Suggestion:
    suggestion = db.get(Suggestion, suggestion_id)
    if not suggestion or suggestion.cam_id != cam.id:
        raise ApiError.not_found("suggestion")
    return suggestion


@app.post("/api/cams/{cam_id}/suggestions/{suggestion_id}/accept")
def accept_suggestion(cam_id: str, suggestion_id: str,
                      principal: Principal = Depends(require("cam:edit"))):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        suggestion = _get_suggestion(db, cam, suggestion_id)
        _ensure_editable(cam)
        if suggestion.status != "pending":
            raise ApiError.conflict(f"suggestion already {suggestion.status}")
        section = _get_section(db, cam, suggestion.section_id)
        # FR-E09 optimistic locking, extended to this path. A suggestion is a
        # revision of a PARTICULAR text: accepting it blindly overwrote whatever
        # the section says now with the model's rewrite of what it said then, so an
        # analyst who improved the section by hand while thinking about the
        # proposal lost their own edit — silently, with no conflict — and the diff
        # the reviewer approved had been computed against a version that no longer
        # existed. A stale proposal has to be re-asked, not merged blind.
        if (suggestion.base_version_no is not None
                and suggestion.base_version_no != section.current_version_no):
            raise ApiError.conflict(
                f"this proposal revises v{suggestion.base_version_no} and the section "
                f"is now at v{section.current_version_no}. Ask again so the assistant "
                f"works from the current text, or reject this one.")
        if not (suggestion.proposed_content or "").strip():
            # defence in depth for rows written before the guard above existed
            raise ApiError.validation(
                "this proposal has no replacement text; reject it rather than "
                "accepting an empty section")
        # RE-CHECKED here, not trusted from the row (ADR-0024). The verdict stored
        # when the proposal was made described the text; this one describes the
        # text at the moment it enters the memo, against the contract and the
        # facts as they are now. They differ when a section was regenerated in
        # between, and the memo records what was true when it was signed.
        head = _head_version(db, section)
        verdict = verify_revision(
            head.content if head else "", suggestion.proposed_content,
            fetch_section_evidence(settings, cam.run_id, section.section_code))
        refuse = blocking_reason(verdict)
        if refuse:
            # ONLY arithmetic. A total that contradicts the constituents printed
            # beside it is false on the page — no reading of the contract makes it
            # right — so it must not become a version of a credit memo. Every other
            # finding is recorded and accepted: see verify.blocking_reason for why
            # refusing on a contract disagreement would be the platform overruling
            # the person accountable for the memo.
            raise ApiError.validation(refuse)
        version = _append_version(db, section, content=suggestion.proposed_content,
                                  source="chat_suggestion", created_by=principal.username)
        version.verification = verdict
        suggestion.verification = verdict
        suggestion.status = "accepted"
        suggestion.decided_by = principal.username
        suggestion.decided_at = utcnow()
        db.commit()
        audit.emit(settings, action="cam.suggestion_accepted", entity_type="suggestion",
                   entity_id=suggestion.id, principal=principal, case_id=cam.case_id,
                   run_id=cam.run_id, cam_id=cam.id,
                   detail={"section_code": section.section_code,
                           "version_no": version.version_no,
                           # WHAT was verified about the text now in the memo, in
                           # the trail as well as on the version: "was this
                           # revision checked, and did it pass" is a question an
                           # auditor asks about a memo, not about a row.
                           "verification_assessed": bool(verdict.get("assessed")),
                           "structure_passed": (verdict.get("structure") or {}).get("passed"),
                           "introduced_untraceable": verdict.get("introduced_untraceable")})
        return {"suggestion": suggestion.to_dict(), "new_version": version.to_dict()}


@app.post("/api/cams/{cam_id}/suggestions/{suggestion_id}/reject")
def reject_suggestion(cam_id: str, suggestion_id: str, body: RejectInput | None = None,
                      principal: Principal = Depends(require("cam:edit"))):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        suggestion = _get_suggestion(db, cam, suggestion_id)
        if suggestion.status != "pending":
            raise ApiError.conflict(f"suggestion already {suggestion.status}")
        suggestion.status = "rejected"
        suggestion.decided_by = principal.username
        suggestion.decided_at = utcnow()
        suggestion.reject_reason = body.reason if body else None
        db.commit()
        audit.emit(settings, action="cam.suggestion_rejected", entity_type="suggestion",
                   entity_id=suggestion.id, principal=principal, case_id=cam.case_id,
                   run_id=cam.run_id, cam_id=cam.id,
                   detail={"reason": suggestion.reject_reason})
        return {"suggestion": suggestion.to_dict()}


# ---------------------------------------------------------------------------
# Finalisation & export (FR-E07/E08)
# ---------------------------------------------------------------------------

@app.get("/api/cams/{cam_id}/pre-finalise")
def pre_finalise(cam_id: str, principal: Principal = Depends(require_view)):
    """What signing this memo would find, before signing it.

    A finding recorded on a version is not a finding the SIGNER sees. This is the
    same sweep `finalise` runs, offered as a read so the page can say what will
    block and what will merely be on the record — while there is still something
    to do about either.
    """
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        report = _sweep(db, cam)
        pending = db.scalars(select(Suggestion).where(
            Suggestion.cam_id == cam.id, Suggestion.status == "pending")).all()
        return {"cam_id": cam.id, "status": cam.status,
                "pending_suggestions": len(pending),
                "blocking_reason": sweep_blocking_reason(report),
                "report": report,
                # whether finalising will offer the analysts' edits to the
                # knowledge base, so the dialog can say so
                "knowledge_edits": bool(settings.knowledge_block_enabled
                                        and settings.knowledge_edits_auto)}


@app.post("/api/cams/{cam_id}/finalise")
def finalise(cam_id: str, principal: Principal = Depends(require("cam:finalise"))):
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        if cam.status == "final":
            raise ApiError.conflict("cam is already finalised")
        pending = db.scalar(select(Suggestion).where(
            Suggestion.cam_id == cam.id, Suggestion.status == "pending"))
        if pending:
            # Human-in-the-loop discipline: every AI proposal must be
            # explicitly accepted or rejected before sign-off.
            raise ApiError.conflict("pending AI suggestions must be accepted or "
                                    "rejected before finalising")
        # The whole memo, re-checked (ADR-0024). Covers what the accept path
        # cannot: text a person typed by hand.
        report = _sweep(db, cam)
        refuse = sweep_blocking_reason(report)
        if refuse:
            # Only arithmetic, exactly as at accept. A total that contradicts the
            # constituents printed beside it is false on the page — and a memo
            # about to be signed is the last place that can be allowed through.
            # A section that no longer matches its declared shape, or a figure
            # matching no extracted fact, is recorded and signed: a platform that
            # refuses to let a committee sign its own memo over either of those
            # has stopped being a tool.
            raise ApiError.conflict(refuse)
        # The Data Gaps annexure describes what the RUN did not have, and it is
        # never recomputed — so a memo could be signed asserting figures the same
        # memo said were unavailable. Not a wrong statement about the run: a
        # statement that had stopped describing the document it sits in, which
        # costs a reviewer their reason to trust any of it.
        #
        # APPENDED, never rewritten. The original text is the run's own honest
        # record and stays exactly as it was written; the amendment is a new
        # version of the section, so the history says when it was added and why.
        # Nothing is appended when the sweep found nothing to add.
        amendment = build_annexure_amendment(report)
        if amendment:
            gaps = next((s for s in _sections(db, cam.id)
                         if s.section_code == GAP_TRAILER_CODE), None)
            if gaps is not None:
                head = _head_version(db, gaps)
                _append_version(db, gaps, content=(head.content if head else "") + amendment,
                                source=AMENDMENT_SOURCE, created_by=principal.username,
                                name=AMENDMENT_NAME)
        cam.status = "final"
        cam.finalised_by = principal.username
        cam.finalised_at = utcnow()
        # Stored on the memo, not only returned: "was this checked when it was
        # signed, and what did it find" is a question asked of a signed memo long
        # after the response that carried the answer is gone.
        cam.verification = report
        db.commit()
        audit.emit(settings, action="cam.finalised", entity_type="cam", entity_id=cam.id,
                   principal=principal, case_id=cam.case_id, run_id=cam.run_id,
                   cam_id=cam.id,
                   detail={"sections_checked": len(report["checked"]),
                           "sections_unassessed": report["unassessed"],
                           # the annexure no longer describes only the run
                           "annexure_amended": bool(amendment),
                           "sections_with_findings": [r["section_code"]
                                                      for r in report["findings"]]})
        update_case_status(cam.case_id, "finalised")
        # after the commit, so the knowledge base reads the memo as signed;
        # best effort, so nothing about the memo depends on it
        _offer_edits(cam.id)
        # the same for the portfolio peers (ADR-0050): read once, now, on a
        # thread, so the next run in this memo's industry can set its obligors
        # beside others
        _capture_after_signing(cam.id)
        return _cam_json(db, cam)


DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


DOCX_UPLOAD_TYPES = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/octet-stream",     # what some browsers send for a .docx
)
MAX_TEMPLATE_BYTES = 10 * 1024 * 1024


def _active_house(db, template_key: str) -> HouseTemplate | None:
    """The house template for this CAM's format, or the one that serves every
    format. A key-specific template wins over the catch-all."""
    rows = list(db.scalars(select(HouseTemplate).where(HouseTemplate.active.is_(True))).all())
    return (next((r for r in rows if r.template_key == template_key), None)
            or next((r for r in rows if not r.template_key), None))


# Characters a filesystem, a mail client and a SharePoint library all accept.
_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _export_filename(cam, fmt: str) -> str:
    """`CAM_Acme_Steel_Ltd_20260924_1a2b3c4d.docx`.

    It was `CAM_<8 hex>.docx`, which is the one thing about a memo nobody can
    read — so two exports of one case, one signed and one a later draft, arrived
    in an inbox indistinguishable from each other. The id stays on the end
    because it is what makes the name unique and what an audit query takes.
    """
    borrower = _FILENAME_SAFE.sub("_", (cam.title or "CAM").replace("CAM — ", "")).strip("_")
    stamp = (cam.finalised_at or cam.created_at)
    day = stamp.strftime("%Y%m%d") if stamp else "undated"
    return f"CAM_{borrower or 'memo'}_{day}_{cam.id[:8]}.{fmt}"


def _export(cam_id: str, principal: Principal, fmt: str, *, use_house: bool = True) -> Response:
    with SessionLocal() as db:
        cam = _get_cam(db, cam_id, principal)
        cam_json = _cam_json(db, cam)
        template = _active_house(db, cam.template_key) if (use_house and fmt == "docx") else None
        template_bytes = template.content if template else None
        template_meta = template.to_dict() if template else None
        # Read inside the session: the row is detached once it closes, and the
        # mapping has to travel with the bytes it was resolved against.
        stored, by_model = _stored_mapping(template) if template else ({}, [])

    # Present on EVERY export event, so "which template produced this file" is
    # answerable for the ones that used none — including the PDF, which has no
    # house path at all. A key that appears only sometimes reads as missing data.
    detail: dict = {"format": fmt, "house_template": None}
    if template_bytes is not None:
        # The bank's own document, populated. WHICH template produced this file is
        # an audit question — a memo is read and signed long after the export, and
        # "why does the January pack look different" is answered by this hash.
        content, report = house.fill(template_bytes, cam_json,
                                     sha256=template_meta["sha256"],
                                     stored=stored, by_model=by_model)
        media_type = DOCX_MEDIA_TYPE
        detail["house_template"] = {"filename": template_meta["filename"],
                                    "sha256": template_meta["sha256"],
                                    **report.as_dict()}
    elif fmt == "docx":
        content, media_type = exports.render_docx(cam_json), DOCX_MEDIA_TYPE
    else:
        content, pdf_report = exports.render_pdf_reported(cam_json)
        media_type = "application/pdf"
        # What the PDF could not represent. Normally nothing; on a host with no
        # Unicode font it names the characters that reached the page as "?" —
        # which is the difference between this file and the DOCX of one memo.
        detail["pdf"] = pdf_report

    audit.emit(settings, action="cam.exported", entity_type="cam", entity_id=cam.id,
               principal=principal, case_id=cam.case_id, run_id=cam.run_id,
               cam_id=cam.id, detail=detail)
    filename = _export_filename(cam, fmt)
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/cams/{cam_id}/export.docx")
def export_docx(cam_id: str,
                house_template: bool = Query(True, alias="house"),
                principal: Principal = Depends(require("cam:download"))):
    """The bank's house template when one is configured, else built from scratch.
    `?house=false` forces the generic render — useful for comparing the two, and
    the audit event records which was used either way."""
    return _export(cam_id, principal, "docx", use_house=house_template)


@app.get("/api/cams/{cam_id}/export.pdf")
def export_pdf(cam_id: str, principal: Principal = Depends(require("cam:download"))):
    return _export(cam_id, principal, "pdf")
