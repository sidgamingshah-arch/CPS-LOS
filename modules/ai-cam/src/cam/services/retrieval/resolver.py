"""The retrieval service's calls to the rest of the platform, and nothing else.

Every one goes through the gateway with this service's own token (NFR-04).
Nothing here reaches outside the platform: that is the fetcher's job alone,
and the static guard in tests/test_retrieval_fetcher.py lets this module and
the fetcher, and no other in the package, open a client. Isolated as small
functions so the engine can be handed them, and a test can hand it fakes that
count what was called.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from urllib.parse import quote

from cam.common.config import get_settings
from cam.common.http import gateway_client, gateway_headers, genai_headers, raise_for_error

settings = get_settings("retrieval")
log = logging.getLogger("cam.retrieval")

# Every id the platform issues (uuid4, and the fixtures' slugs) fits this. The
# routes refuse anything else; it is checked again here because these calls
# carry the SERVICE's token, and an id that is not one is a path walked under
# it: "../../api/audit/events#" as a case id was a service-token POST to the
# audit trail.
ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
_ID = re.compile(ID_PATTERN)


def _segment(value: str) -> str:
    """`value` as ONE path segment. Refused, not repaired, when it is not an
    id: quoting alone leaves ".." a dot-segment the URL parser resolves."""
    text = str(value or "")
    if not _ID.fullmatch(text):
        raise ValueError(f"{text[:80]!r} is not an id")
    return quote(text, safe="")


def _get(path: str, what: str, timeout: float = 30.0):
    with gateway_client(settings, timeout=timeout) as client:
        resp = client.get(path, headers=gateway_headers(settings))
        raise_for_error(resp, what)
        return resp.json()


def fetch_case(case_id: str) -> dict:
    """The case, as the document service holds it. Its 404 propagates, so a
    lookup on a case that does not exist is refused rather than run."""
    return _get(f"/api/cases/{_segment(case_id)}", "case lookup")


def fetch_industry(code: str) -> dict | None:
    """The published industry `code` as the master holds it:
    {sector_code, sector_name, industry_code, industry_name}, or None when no
    published industry has that code. An outage raises: the industry lookup is
    refused rather than run on a slug, which no search or topic check can use.

    Two levels (D-24): a case filed under an Industry with no Sub-industry
    carries the sector's code, so a sector code is answered too, as the
    Industry itself (its code and name on both levels)."""
    rows = _get("/api/masters/published/industries", "industries")
    rows = rows if isinstance(rows, list) else (rows or {}).get("items", [])
    rows = [r for r in rows if isinstance(r, dict)]
    found = next((dict(r) for r in rows if r.get("industry_code") == code), None)
    if found is not None or not code:
        return found
    sector = next((r for r in rows if r.get("sector_code") == code), None)
    if sector is None:
        return None
    name = str(sector.get("sector_name") or code)
    return {"sector_code": code, "sector_name": name, "industry_code": code,
            "industry_name": name}


def fetch_case_document_ids(case_id: str) -> set[str] | None:
    """Ids of the documents currently on the case, or None when they cannot
    be read. None is "unknown", never "none": a caller deciding whether a
    document is still there must not read an outage as "it was deleted"."""
    try:
        documents = _get(f"/api/cases/{_segment(case_id)}/documents", "case documents")
    except Exception:  # the network, or an id that is not one: unknown either way
        log.warning("could not list the documents of case %r", str(case_id)[:80])
        return None
    return {d["id"] for d in documents or [] if isinstance(d, dict) and d.get("id")}


def file_document(case_id: str, *, filename: str, content: bytes, content_type: str,
                  meta: dict) -> dict:
    """File one retrieved document into a case through the document service's
    internal route, which runs the same validation and AV scan as an upload
    and stamps the document `retrieved`. Returns the Document dict; an upstream
    refusal raises ApiError for the engine to record against the kinds."""
    path = f"/api/cases/{_segment(case_id)}/documents/retrieved"
    timeout = max(120.0, float(settings.retrieval_timeout_seconds) * 3)
    with gateway_client(settings, timeout=timeout) as client:
        resp = client.post(path,
                           files={"file": (filename, content, content_type or
                                           "application/octet-stream")},
                           data={"meta": json.dumps(meta)},
                           headers=gateway_headers(settings))
        raise_for_error(resp, "filing a retrieved document")
        return resp.json()


def read_terms(text: str, site: str) -> dict | None:
    """The genai service's reading of one site's terms of use, or None when
    there is no reading to have.

    Fail-OPEN to None, and that is the safe direction here as it is not for
    most fail-opens: "no model reading" leaves the deterministic reading
    standing, and the model can only ever lift a soft "unclear" — so an outage
    costs a fallback, never a permission."""
    try:
        # 50 s told to genai, inside this client's own 60 s
        with gateway_client(settings, timeout=60.0) as client:
            resp = client.post("/api/genai/read-terms", json={"text": text, "site": site},
                               headers=genai_headers(settings, 50))
        if resp.status_code >= 300:
            log.warning("read-terms answered %s for %s; the deterministic reading stands",
                        resp.status_code, site)
            return None
        return resp.json()
    except Exception:  # pragma: no cover - network failure path
        log.warning("read-terms unavailable for %s; the deterministic reading stands", site)
        return None


def fetch_legal_holds() -> dict:
    """The document service's legal-hold list: `{case_ids, holds}`. NOT
    fail-open, for the reason `cam.common.retention.HoldsUnavailable` gives:
    a receipt for a case a court asked the bank to keep is evidence."""
    return _get("/api/cases/holds", "legal holds")


def fetch_validity_rule(doctype_code: str) -> dict | None:
    """The published document-validity rule for `doctype_code` (ADR-0041), or
    None when none is published. RAISES when the master cannot be read: a
    stale mark is stored, so the caller marks nothing stale and nothing valid
    again on that read rather than act on a guess, and the lookup's year floor
    falls back to `retrieval_industry_max_age_years`. Read as "no rule", an
    outage would apply the setting and stale what the bank's rule keeps.
    The row is returned as published; the library reads it through
    `industry.read_validity_rule`, which takes a row it cannot parse for
    that same outage, never for "no rule" (V2-5). So is a 200 whose body is
    not a list of rows, as the document service reads it (X5): read as "no
    rule" (`rows or []`), a wrapped or empty body let the age setting stale
    the list, approve a held report straight to active and file what the
    bank's rule had expired, while the same case's documents said their
    validity could not be checked. So too is a list holding a row that is
    not a dict, or a row with no doctype, as the document service reads one
    (`_published_rules`): skipped, it left no `industry_report` row to find,
    and the same "no rule" followed. An empty list is "no rule" in both.
    A 3-second timeout, not the house 30: the library list waits on it."""
    rows = _get("/api/masters/published/validities", "document validity", timeout=3.0)
    if not isinstance(rows, list):
        log.warning("the published document validity rules are not a list of rows, so the "
                    "document validity master is read as one that could not be read")
        raise ValueError(f"the published document validity read is {type(rows).__name__}, "
                         "not a list of rows")
    for row in rows:
        code = row.get("doctype_code") if isinstance(row, dict) else None
        if isinstance(code, str) and code.strip():
            continue
        # logged in the document service's own words for the same row
        version = row.get("version") if isinstance(row, dict) else None
        log.warning("the published document validity rule (no doctype) v%s cannot be parsed, so "
                    "the document validity master is read as one that could not be read",
                    version if isinstance(version, int) and not isinstance(version, bool)
                    else "?")
        raise ValueError("the published document validity read holds a row that is no rule "
                         f"({type(row).__name__} with no doctype)")
    return next((dict(r) for r in rows if r.get("doctype_code") == doctype_code), None)


class SwitchUnreadable(Exception):
    """The master switch for documents from the internet could not be read.
    Every caller reads it as off (ADR-0042): fail closed."""


# One read of the switch answers for this long, success and failure alike: an
# EDINET lookup alone sends up to 400 requests, each one asked about first, and
# a down master is not asked 400 times either. It is also how long switching it
# off takes to stop a lookup already running.
INTERNET_DOCUMENTS_TTL_SECONDS = 10.0
_clock = time.monotonic
_switch_lock = threading.Lock()
_switch_read: tuple[float, bool | None] | None = None   # (when, on; None: unreadable)


def fetch_internet_documents_enabled() -> bool:
    """The master switch for documents from the internet (ADR-0042): True
    only for `{"enabled": true}`, False only for `{"enabled": false}`. RAISES
    SwitchUnreadable on an outage, an error or any other body, which the
    caller reads as off. From master-config's own route for the switch, which
    serves the stored row alone; the settings GET waits on the genai gateway
    for up to five seconds, and this has three. Cached for
    INTERNET_DOCUMENTS_TTL_SECONDS."""
    global _switch_read
    now = _clock()
    with _switch_lock:
        read = _switch_read
    if read is None or now - read[0] >= INTERNET_DOCUMENTS_TTL_SECONDS:
        try:
            body = _get("/api/masters/settings/internet-documents",
                        "the internet documents setting", timeout=3.0)
            enabled = body.get("enabled") if isinstance(body, dict) else None
        except Exception:  # the network, or master-config's own refusal: unknown
            enabled = None
        read = (now, enabled if isinstance(enabled, bool) else None)
        if read[1] is None:
            log.warning("the internet documents setting could not be read, so it is read as "
                        "off: nothing is fetched, stored or filed")
        with _switch_lock:
            _switch_read = read
    if read[1] is None:
        raise SwitchUnreadable("the setting for fetching documents from the internet could not "
                               "be read")
    return read[1]


def reset_internet_documents_cache() -> None:
    """Forget the cached read of the switch (tests)."""
    global _switch_read
    with _switch_lock:
        _switch_read = None
