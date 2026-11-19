"""tagging service — auto-classification of intake documents (FR-C04).

Internal endpoint: callers are other services (document intake) via the
gateway; business_admins may also call it directly to test master doctype
configurations. Doctype masters and the confidence threshold come from
master-config and are cached briefly so a burst of uploads does not hammer it.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from fastapi import Depends
from pydantic import BaseModel

from cam.common import audit, limits
from cam.common.app_factory import create_app
from cam.common.config import get_settings
from cam.common.http import gateway_client, gateway_headers, genai_headers, raise_for_error
from cam.common.security import Principal, make_auth_dependencies

from .party_scorer import score_parties
from .scorer import classify

settings = get_settings("tagging")
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

# Master changes (doctypes, threshold) reach tagging within this window. Read
# before the app is made, so the startup check refuses a value out of range
# (ADR-0046).
_CACHE_TTL_SECONDS = limits.env_number("CAM_TAGGING_CACHE_TTL_SECONDS", 60.0)

app = create_app(settings, "CAM tagging service")

# Who may classify a document. The document service calls this on every upload,
# so it is an internal endpoint — and a business administrator may also call it
# by hand to check that a change to the doctype masters tags a sample file the
# way they intended. That disjunction was a condition inside the handler and is
# now the route's declared gate.
require_classify = require_any("masters:settings", service=True)

DEFAULT_THRESHOLD = 0.55
# key -> (fetched_at_monotonic, value)
_cache: dict[str, tuple[float, Any]] = {}


def fetch_published_doctypes() -> list[dict]:
    """All currently-published doctype payloads from master-config via the
    gateway (monkeypatched in tests)."""
    with gateway_client(settings, timeout=15.0) as client:
        resp = client.get("/api/masters/published/doctypes", headers=gateway_headers(settings))
        raise_for_error(resp, "published doctypes lookup")
        return resp.json()


def fetch_threshold() -> float:
    """tagging_confidence_threshold from master settings via the gateway,
    falling back to the platform default (monkeypatched in tests).

    Read as the settings save reads it and held to its row, 0 to 1 (ADR-0046):
    a stored 5.0 is applied as 1 and "abc" as the default, where 5.0 was used as
    stored and "abc" fell back unseen. A value read in place of the one stored
    is recorded once, as the worker records a live lever."""
    try:
        with gateway_client(settings, timeout=15.0) as client:
            resp = client.get("/api/masters/settings", headers=gateway_headers(settings))
            raise_for_error(resp, "master settings lookup")
            value = resp.json().get("tagging_confidence_threshold")
    except Exception:
        return DEFAULT_THRESHOLD
    if value is None:
        return DEFAULT_THRESHOLD
    row = limits.MASTER["tagging_confidence_threshold"]
    applied, reason = limits.clamp_stored(row, value, DEFAULT_THRESHOLD)
    if reason is not None:
        _record_clamp(limits.live_record(row, "tagging_confidence_threshold", value, applied,
                                         reason))
    return float(applied)


# A threshold read in place of its stored value is recorded once per process
# for each record, never on every read (ADR-0046).
_clamps_seen: set[tuple] = set()
_clamps_lock = threading.Lock()


def _record_clamp(record: dict) -> None:
    """Send one record of the threshold read in place of its stored value. Read
    while a document is classified, so nothing here may raise: a record that
    cannot be written never holds up intake."""
    seen = tuple(record.items())
    with _clamps_lock:
        if seen in _clamps_seen:
            return
        _clamps_seen.add(seen)
    try:
        audit.emit(settings, action="settings.limit_clamped", entity_type="settings",
                   entity_id="global", detail=record)
    except Exception as exc:
        logging.getLogger("cam.tagging").warning(
            "could not record the clamp of live setting %s (%s)", record["key"],
            type(exc).__name__)


DEFAULT_MODE = "ai_first"
VALID_MODES = {"ai_first", "keyword_first", "keyword_only"}


def fetch_mode() -> str:
    """tagging_mode from master settings (ai_first | keyword_first |
    keyword_only), defaulting to AI-based classification (monkeypatched in
    tests; fail-open to the default)."""
    try:
        with gateway_client(settings, timeout=15.0) as client:
            resp = client.get("/api/masters/settings", headers=gateway_headers(settings))
            raise_for_error(resp, "master settings lookup")
            mode = resp.json().get("tagging_mode")
            return mode if mode in VALID_MODES else DEFAULT_MODE
    except Exception:
        return DEFAULT_MODE


def _cached(key: str, loader: Callable[[], Any]) -> Any:
    now = time.monotonic()
    hit = _cache.get(key)
    if hit is not None and (now - hit[0]) < _CACHE_TTL_SECONDS:
        return hit[1]
    value = loader()
    _cache[key] = (now, value)
    return value


def llm_classify(filename: str, text: str, doctypes: list[dict]) -> dict | None:
    """FR-C04 fallback: semantic classification via the GenAI gateway when
    name/keyword matching reveals nothing usable. Fail-open — a broken or slow
    model endpoint must never block document intake (monkeypatched in tests)."""
    try:
        payload = {"filename": filename, "text": (text or "")[:6000],
                   "doctypes": [{"code": d.get("code", ""), "name": d.get("name", ""),
                                 "description": d.get("description", ""),
                                 "synonyms": d.get("synonyms") or [],
                                 "keywords": d.get("keywords") or []}
                                for d in doctypes if d.get("code")]}
        # 25 s told to genai: the document service waits 30 s for this whole
        # request, so a reply after that reaches nobody
        with gateway_client(settings, timeout=60.0) as client:
            resp = client.post("/api/genai/classify", json=payload,
                               headers=genai_headers(settings, 25))
            raise_for_error(resp, "genai classify")
            result = resp.json()
        usage = result.get("usage") or {}
        logging.getLogger("cam.tagging").info(
            "agent-tokens agent=auto_tagging model=%s in=%d out=%d file=%s",
            result.get("model", "") or "unknown", int(usage.get("input_tokens", 0)),
            int(usage.get("output_tokens", 0)), filename)
        return result
    except Exception:
        return None


class ClassifyRequest(BaseModel):
    filename: str = ""
    text: str = ""
    # the transaction's named entities, so the document can be segregated to the
    # obligor / guarantor / insurer it belongs to as well as to a doc type
    parties: list[dict] = []


@app.post("/api/tagging/classify")
def classify_document(body: ClassifyRequest,
                      principal: Principal = Depends(require_classify)):
    doctypes = _cached("doctypes", lambda: fetch_published_doctypes())
    threshold = float(_cached("threshold", lambda: fetch_threshold()))
    mode = str(_cached("mode", lambda: fetch_mode()))
    result = classify(body.filename, body.text, doctypes, threshold)
    result["llm_consulted"] = False
    result["mode"] = mode
    keyword_best = result["best"]

    def adopt_llm(llm: dict, *, corroborated: bool | None) -> None:
        confidence = round(float(llm.get("confidence", 0.0)), 3)
        needs_review = confidence < threshold or corroborated is False
        # `method` is stored provenance and it reaches the audit trail, so it must
        # name what actually classified the document. The offline provider is a
        # bag-of-words scorer, and recording its verdict as "llm" also made
        # `corroborated` meaningless: the corroborating keyword scorer is
        # bag-of-words too, so the two "independent" methods agreed by construction.
        method = "offline" if llm.get("offline") else "llm"
        result["best"] = {"doctype_code": llm["code"], "confidence": confidence,
                          "needs_review": needs_review, "method": method,
                          "rationale": llm.get("rationale", "")}
        others = [c for c in result["candidates"] if c["doctype_code"] != llm["code"]]
        result["candidates"] = [{"doctype_code": llm["code"],
                                 "confidence": confidence}, *others][:5]

    if mode == "ai_first":
        # AI classification is primary; the keyword scorer corroborates.
        # Disagreement between the two flags the tag for analyst review.
        llm = llm_classify(body.filename, body.text, doctypes)
        result["llm_consulted"] = llm is not None
        if llm and llm.get("code"):
            corroborated = (keyword_best is None or
                            keyword_best["doctype_code"] == llm["code"]) or None
            if keyword_best and keyword_best["doctype_code"] != llm["code"]:
                corroborated = False
            adopt_llm(llm, corroborated=corroborated)
        # LLM unavailable or abstained -> the keyword result (possibly None)
        # stands, exactly as in keyword mode
    elif mode == "keyword_first":
        # explainable first pass; LLM only when it finds nothing usable
        if keyword_best is None or keyword_best["confidence"] < threshold:
            llm = llm_classify(body.filename, body.text, doctypes)
            result["llm_consulted"] = llm is not None
            if llm and llm.get("code"):
                confidence = round(float(llm.get("confidence", 0.0)), 3)
                if keyword_best is None or confidence > keyword_best["confidence"]:
                    adopt_llm(llm, corroborated=None)
    # keyword_only: never consult the model

    # Party segregation (FR-C04a): which named entity of the transaction this
    # document belongs to. Always deterministic — an attribution that puts a
    # guarantor's accounts into the obligor's analysis must be explainable and
    # correctable, so no model is consulted and an ambiguous match yields
    # nothing rather than a guess.
    result["party"] = score_parties(body.filename, body.text, body.parties or [])
    return result
