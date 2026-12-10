"""All cross-service calls used by orchestration, isolated behind small
functions so tests can monkeypatch them. Every call goes through the gateway
(NFR-04) with a service token; user-context calls forward the user's token.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import timedelta

import httpx

from cam.common import external_queries
from cam.common.config import get_settings
from cam.common.db import utcnow
from cam.common.correlation import CORRELATION_HEADER, get_correlation_id
from cam.common.errors import ApiError
from cam.common.http import gateway_client, gateway_headers, genai_headers, raise_for_error

settings = get_settings("orchestration")
_log = logging.getLogger(__name__)


def _get(path: str, what: str) -> dict:
    with gateway_client(settings) as client:
        resp = client.get(path, headers=gateway_headers(settings))
        raise_for_error(resp, what)
        return resp.json()


def fetch_resolved_template(template_key: str, industry: str = "",
                            products: list[str] | None = None,
                            subject_industries: list[str] | None = None) -> dict:
    """Resolve a template for a transaction. The industry and product codes pick
    the industry/product-specific section prompts the bank has authored; without
    them every section resolves to its base prompt. ``subject_industries`` are the
    other industries on the file — the parties that do not do what the transaction
    does — so a per-entity section can be drafted under each party's own wording."""
    from urllib.parse import urlencode
    query = urlencode({"industry": industry or "", "products": ",".join(products or []),
                       "subject_industries": ",".join(subject_industries or [])})
    return _get(f"/api/masters/resolve/template/{template_key}?{query}", "template resolution")


def fetch_kpi_set(industry_code: str) -> dict:
    return _get(f"/api/masters/resolve/kpi-set/{industry_code}", "KPI set resolution")


def fetch_knowledge_block(sectors: list[str], industries: list[str] | None = None) -> dict:
    """The bank's knowledge-base block for these sectors (ADR-0048), as the
    document service renders it: `{text, sha256, chars, est_tokens, guides,
    skipped}`. The general guide comes first whatever is asked.

    Raises on any failure; run creation decides what that means, and it starts
    the run without a block. On its own short timeout, because a person is
    waiting on run creation and a memo is not held back for a guide."""
    with gateway_client(settings, timeout=settings.knowledge_block_timeout_seconds) as client:
        params = {"sectors": ",".join(sectors)}
        if industries:  # the sub-industries' own guides (D-24)
            params["industries"] = ",".join(industries)
        resp = client.get("/api/knowledge/block", params=params,
                          headers=gateway_headers(settings))
        raise_for_error(resp, "knowledge block")
        return resp.json()


def fetch_codelist_codes(key: str) -> set[str]:
    """Active codes of a published code list, for validating a request field.

    Fails OPEN to an empty set: master-config being unreachable, or the list not
    yet defined by the bank, must not block generation. An empty set means "not
    enforced", which is the same warms-up rule the segment/relationship checks
    already follow at master save time.
    """
    import logging

    try:
        payload = _get(f"/api/masters/published/codelist/{key}", f"{key} code list")
    except Exception:  # pragma: no cover - network/unavailable path
        logging.getLogger("cam.orchestration").warning(
            "could not resolve the '%s' code list; skipping validation", key)
        return set()
    return {e.get("code") for e in (payload.get("entries") or []) if e.get("code")}


def fetch_codelist_labels(key: str) -> dict[str, str]:
    """`code -> label` of a published code list. Fails OPEN to an empty mapping,
    like `fetch_codelist_codes`: a caller then uses the code, which is what it
    had before this existed."""
    import logging

    try:
        payload = _get(f"/api/masters/published/codelist/{key}", f"{key} code list")
    except Exception:  # pragma: no cover - network/unavailable path
        logging.getLogger("cam.orchestration").warning(
            "could not resolve the '%s' code list labels", key)
        return {}
    return {e["code"]: e.get("label") or e["code"]
            for e in (payload.get("entries") or []) if e.get("code")}


def fetch_checklist(country: str, products: list[str], industry: str) -> dict:
    """The MASTER half of the deviation checklist — the credit policy (FR-D09).

    ``country`` may be a comma-separated list of the transaction's countries of
    exposure; master-config resolves each one's policy on top of the bank-wide one.

    Risk-acceptance criteria are no longer masters (ADR-0010); they come from the
    uploaded sheet via genai_rac_criteria. Fail-open: a masters outage must not
    block generation — the run simply carries no policy and the deviations section
    says so."""
    from urllib.parse import urlencode
    query = urlencode({"country": country or "", "products": ",".join(products or []),
                       "industry": industry or ""})
    try:
        return _get(f"/api/masters/resolve/checklist?{query}", "checklist resolution")
    except Exception:  # pragma: no cover - network/permission failure path
        return {"policy_items": [], "rac_criteria": [], "master_versions": {},
                "empty": True, "unavailable": True}


def fetch_case(case_id: str) -> dict:
    return _get(f"/api/cases/{case_id}", "case lookup")


def fetch_case_documents(case_id: str) -> list[dict]:
    return _get(f"/api/cases/{case_id}/documents", "case documents")


def fetch_document_text(doc_id: str) -> str:
    return _get(f"/api/documents/{doc_id}/text", "document text").get("text", "")


def fetch_document_extract(doc_id: str) -> dict:
    """A document's stored text with what the document service records about
    it, in ONE read of the text route (D-19): the page map that indexes this
    extract, its length, the cuts made at intake, its image-only pages, the
    sha256 of the extract and, for a file nothing could be read from, why.

    Read together so a page map, a cut or an image page can never be paired
    with another extract, or lost to a failed listing. Raises as
    `fetch_document_text` does: a section is not drafted on a document the
    service did not return."""
    body = _get(f"/api/documents/{doc_id}/text", "document text")
    text = body.get("text") or ""
    chars = body.get("text_chars")
    file = body.get("file") if isinstance(body.get("file"), dict) else {}
    return {"text": text,
            "page_map": list(body.get("page_map") or []),
            "text_chars": chars if isinstance(chars, int) and not isinstance(chars, bool)
            else len(text),
            "extract_cuts": list(body.get("extract_cuts") or []),
            "empty_pages": list(body.get("empty_pages") or []),
            "sha256": body.get("sha256") or None,
            "no_text_reason": body.get("no_text_reason") or None,
            # the uploaded file's type, size, hash and pages (D-25); {} from a
            # document service older than them, and no file is then offered
            "file": {k: file.get(k) for k in ("media_type", "size_bytes", "sha256", "pages")
                     if k in file}}


def fetch_document_page_maps(case_id: str) -> dict[str, list]:
    """`doc_id -> page map` for the case's documents, from the case listing:
    where in each file the extracted text came from.

    The worker no longer reads it (D-19): each document's page map comes with
    its text from `fetch_document_extract`, so a map can never be paired with
    another extract. Kept for callers outside the run.

    Fails OPEN to an empty mapping, like `fetch_codelist_codes`: a caller then
    names passages instead of the pages behind them, which is a weaker claim
    about the same evidence and never a wrong one.
    """
    try:
        documents = fetch_case_documents(case_id)
    except Exception:  # pragma: no cover - network/unavailable path
        _log.warning("could not resolve page maps for case %s; sections will cite "
                     "chunks rather than pages", case_id)
        return {}
    return {d["id"]: list(d.get("page_map") or [])
            for d in documents if isinstance(d, dict) and d.get("id")}


def retrieve_chunks(doc_ids: list[str], query: str, top_k: int,
                    mode: str = "embedding") -> dict:
    """The embedding half of the hybrid passage ranking (D-19, A2):
    POST /api/documents/retrieve for the indexed chunks of each document most
    like the query, ``top_k`` at most. Asked only when the run's passage
    ranking is the hybrid one and a real embedding model is set up. The hits
    are merged with the built-in lexical ranking, and only pick which pages of
    a long document are sent in full beside the facts its reading took; a
    document is still sent whole, or read in full in parts. ``mode`` is
    'embedding' (semantic) or 'keyword' (lexical). Fail-open: returns ``{}`` on
    any error, and the built-in ranking is used alone (monkeypatched in tests).
    A longer timeout, because the query may be embedded server-side."""
    try:
        with gateway_client(settings, timeout=120.0) as client:
            resp = client.post("/api/documents/retrieve",
                               json={"doc_ids": list(doc_ids), "query": query,
                                     "top_k": top_k, "mode": mode},
                               headers=gateway_headers(settings))
            if resp.status_code >= 400:
                return {}
            return resp.json()
    except Exception:
        return {}


# external grounding connectors (client-provided, integrated) --------------
# Built from the shared prefix so the citation boundary in the genai gateway and
# the fetcher here cannot disagree about what counts as external (ADR-0026).
_CONNECTOR_DOCTYPES = {
    "news": f"{external_queries.EXTERNAL_DOCTYPE_PREFIX}news",
    "search": f"{external_queries.EXTERNAL_DOCTYPE_PREFIX}web",
}


# Why nothing was searched, in the words the memo will carry. Passed in rather
# than assumed, because "no endpoint URL" and "no vendor API key" are different
# things for an operator to fix and the stand-in is the only place either is said.
# The `source` of a stand-in item, which becomes the visible part of its document
# label and is what the disclosure trailer keys on. It says what HAPPENED, not how
# the item was built: `MOCK-WEB` was accurate in a dev stack and read as demo
# scaffolding leaking into a real memo when a production run's search plan expired
# — nothing was mocked there, a search failed.
NOT_PERFORMED = "NOT-PERFORMED"

NO_ENDPOINT = "no endpoint is configured"
NO_VENDOR_KEY = "no API key is configured for its search provider"
SEARCH_FAILED = "its search provider could not be reached or refused the request"
OVER_BUDGET = ("this run had already reached its configured limit on external "
               "searches (connector_max_queries_per_run)")


def _mock_connector_items(kind: str, borrower: str, industry: str,
                          query: str = "", reason: str = NO_ENDPOINT) -> list[dict]:
    """Deterministic stand-in used when a connector is enabled but has nothing
    configured to reach — no endpoint URL, or a vendor with no key. It lets the
    'with connectors' path run and be tested offline.

    IT MUST NOT CLEAR THE OBLIGOR. The earlier stand-in stated that "no adverse
    regulatory action or default events" were identified and that "no contradicting
    public disclosures" were found. Those are the two findings a negative-news
    screen exists to produce, and it produced them having searched nothing. The
    `MOCK-NEWS` label travelled in the source field, where the analyst never saw
    it and the model can restate the clearance in prose without it.

    A screen that ran no search has one honest result: it did not run. The text
    says so, in the words a reviewer needs to see, and the no-fabrication rules
    stop a section inventing the clearance from a statement of absence.

    The section's own QUERY is named in the item where it has one, so the stand-in
    discloses which question went unanswered rather than a generic one — and so
    per-section routing is provable offline, without a vendor key.
    """
    subject = borrower or "the obligor"
    asked = f' The question not asked was: "{query}".' if query else ""
    if kind == "news":
        return [{"title": f"{subject} negative-news screen — NOT PERFORMED",
                 "source": NOT_PERFORMED, "date": "n/a",
                 "text": (f"NO NEGATIVE-NEWS SEARCH WAS PERFORMED for {subject}. The news "
                          f"connector is enabled but {reason}, so no media "
                          "source was consulted. This is an absence of evidence and must "
                          "not be reported as a clean screen: state that the screen is "
                          f"outstanding.{asked}")}]
    return [{"title": f"{industry or 'sector'} market context — NOT RETRIEVED",
             "source": NOT_PERFORMED, "date": "n/a",
             "text": (f"NO PUBLIC-SOURCE SEARCH WAS PERFORMED for {subject}. The search "
                      f"connector is enabled but {reason}, so no public "
                      "source was consulted. Do not treat this as corroboration of the "
                      f"case file, and do not infer market or peer data from it.{asked}")}]


# The search vendors a connector kind can be pointed at. `endpoint` is the bank's
# own URL and remains the default, so an existing deployment is untouched.
CONNECTOR_PROVIDERS = ("endpoint", "serpapi")


def _serpapi_window(recency_days: int | None) -> str:
    """SerpAPI/Google's `tbs` filter for "no older than N days".

    A CUSTOM DATE RANGE (`cdr`), not one of the `qdr:d|w|m|y` buckets. The
    buckets are coarser than the declared window in both directions, and both
    directions are wrong here: a section asking for 730 days would fall off the
    end of `qdr:y` and get NO filter at all — silently widening a two-year
    question to all of recorded time — while one asking for 45 days would be
    rounded to `qdr:m` and never see the result it asked for. The declared
    number is a governed value on an approved prompt master; honouring it
    exactly is the only reading that keeps disclosure true.
    """
    if not recency_days or recency_days <= 0:
        return ""
    since = utcnow() - timedelta(days=int(recency_days))
    # Google wants M/D/YYYY, unpadded.
    return f"cdr:1,cd_min:{since.month}/{since.day}/{since.year}"


def _serpapi_domain(item: dict) -> str:
    """Who published it, for the document label.

    News results carry `source` ("Reuters"); organic ones do not, so the host is
    the honest answer for those. The full URL deliberately does NOT go in the
    label: the label reaches the memo's disclosure trailer, and a credit
    committee's annexure listing raw query strings is worse to read and no more
    verifiable than the publisher's name.
    """
    source = str(item.get("source") or "").strip()
    if source:
        return source
    link = str(item.get("link") or item.get("displayed_link") or "")
    host = re.sub(r"^https?://", "", link).split("/")[0]
    return host.removeprefix("www.") or "web"


def _result_set(kind: str, resp, log) -> dict | None:
    """A response body as a result set, or ``None`` when it is not one.

    An HTML page from a corporate proxy, a plaintext error, a JSON array — none
    of those is an outage, and logging them as "unreachable" sends an operator
    hunting for a network problem when the URL or the egress path is wrong.
    Separate from the outer failure handler for exactly that reason.
    """
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        log.warning("connector %s returned a body that is not a result set; "
                    "disclosing that no search was performed", kind)
        return None
    return body


def _serpapi_items_from(kind: str, body: dict) -> list[dict]:
    """A SerpAPI response body, normalised into connector items.

    Separated from the call so the shape reading is testable without a transport,
    and because the two are different kinds of thing to get wrong: the call is
    about auth, timeouts and windows, this is about which key holds the results.
    News and organic hits live under DIFFERENT keys — reading only one of them
    yields an empty screen that looks exactly like a screen with no hits.
    """
    results = body.get("news_results" if kind == "news" else "organic_results")
    items = []
    for hit in (results if isinstance(results, list) else []):
        if not isinstance(hit, dict):
            continue
        title = str(hit.get("title") or "").strip()
        snippet = str(hit.get("snippet") or hit.get("description") or "").strip()
        if not (title or snippet):
            # Nothing to ground on. Kept out rather than let through as an empty
            # document: the disclosure trailer would then list it as intelligence
            # consulted, which is a claim about something that says nothing.
            continue
        # Title AND snippet. A snippet alone is a fragment mid-sentence; the
        # title is what makes the paragraph legible to a reader and to a model.
        items.append({"title": title,
                      "source": _serpapi_domain(hit),
                      "date": str(hit.get("date") or "").strip(),
                      "text": ". ".join(part for part in (title, snippet) if part)})
    return items


def _serpapi_items(kind: str, query: str, recency_days: int | None,
                   cap: int, key: str, log) -> list[dict] | None:
    """One SerpAPI call, normalised into the connector item shape.

    Returns ``None`` for "COULD NOT SEARCH" — not configured, refused, timed out,
    plan exhausted — which the caller turns into the honest stand-in. ``[]`` means
    the search RAN and matched nothing, which is a real result.

    Keeping those two apart is the whole contract. A rate-limited vendor is not an
    edge case on a real search plan, and returning ``[]`` for it made the memo
    read as a screen that found nothing adverse: no findings, no disclosure, no
    line in the trailer saying the screen is outstanding. That is the one thing
    this connector must never produce.

    Whether the vendor is configured at all is the CALLER's question, not this
    function's — the caller is where the reason has to be named, and asking twice
    leaves one of the two answers unreachable and the other free to drift. This
    performs the search it is given.

    The key is read from the env var NAMED by `connector_serpapi_key_env` and
    never stored on Settings, echoed in a response, or logged (NFR-06). It is
    passed as a request PARAMETER because that is the vendor's only auth
    mechanism, which is why nothing here ever logs a URL.
    """
    params = {"api_key": key, "q": query, "num": cap,
              "engine": settings.connector_serpapi_engine or "google"}
    # news vs organic web results, off the same engine
    if kind == "news":
        params["tbm"] = "nws"
    window = _serpapi_window(recency_days)
    if window:
        params["tbs"] = window
    if settings.connector_serpapi_country:
        params["gl"] = settings.connector_serpapi_country
    if settings.connector_serpapi_language:
        params["hl"] = settings.connector_serpapi_language

    # A plain client with no platform credential: SerpAPI is a third-party host
    # outside the gateway, and the internal service token must never reach it
    # (NFR-06). No correlation header either — it would leak the bank's run
    # identifiers to a search vendor for no benefit to anyone but the vendor.
    with httpx.Client(timeout=settings.connector_timeout_seconds) as client:
        resp = client.get(settings.connector_serpapi_url, params=params)
    if resp.status_code >= 400:
        # The STATUS only, never the URL — the URL carries the key. Distinguished
        # from the outer "unreachable" handler because a refusal and an outage are
        # different things for an operator to fix.
        log.warning("serpapi %s returned %s; disclosing that no search was performed",
                    kind, resp.status_code)
        return None
    body = _result_set(kind, resp, log)
    if body is None:
        return None
    if body.get("error"):
        # SerpAPI reports a bad query or an exhausted plan as 200 + {"error": ...}.
        # Read as a result set that is simply empty, an exhausted plan would put a
        # clean screen in a credit memo. Logged as a message, not a body dump, so
        # nothing echoes a request back.
        log.warning("serpapi %s reported an error; disclosing that no search "
                    "was performed", kind)
        return None

    return _serpapi_items_from(kind, body)


def _clean_label_part(value: object) -> str:
    """External connector fields are untrusted: strip anything that could break
    out of the <document label="..."> fence (NFR-09)."""
    return re.sub(r"[<>\r\n\"]+", " ", str(value)).strip()


def fetch_connector_context(kind: str, borrower: str, industry: str,
                            max_items: int | None = None, query: str = "",
                            recency_days: int | None = None) -> list[dict]:
    """Return external-intelligence grounding docs for one connector kind
    ('news'|'search'). ALWAYS fail-open — it never raises and never blocks a run:

      * provider 'serpapi'       -> GET the vendor with the section's own query;
      * provider 'endpoint' with a URL -> POST it through a short timeout.

    Two outcomes, and they are not the same outcome:

      * THE SEARCH RAN. Its documents, possibly none — zero hits is a real
        result, and a screen that found nothing adverse is a finding.
      * THE SEARCH DID NOT RUN — nothing configured, refused, timed out, plan
        exhausted. A deterministic stand-in document that SAYS SO, naming the
        reason, so the memo can disclose the screen as outstanding.

    Collapsing the second into the first is what a plain `return []` did, and it
    puts a clean screen in a credit memo on the strength of a rate-limit
    response. An absence of evidence is not evidence of absence, and on a real
    search plan the absence is a Tuesday.

    The connector is a THIRD-PARTY, out-of-gateway host, so it is called with a
    plain client carrying ONLY its own X-Connector-Key — never the internal
    service token (which would hand a valid platform credential to a vendor,
    NFR-06). Item source/date are sanitised into the label and the text is
    injection-sanitised downstream by the genai gateway.
    """
    import logging
    import os

    log = logging.getLogger("cam.orchestration")
    url = getattr(settings, f"connector_{kind}_url", "") or ""
    provider = getattr(settings, f"connector_{kind}_provider", "endpoint") or "endpoint"
    # A section's own ask, held under the platform's ceiling (ADR-0046): a
    # prompt may ask for fewer results than the deployment allows, never more.
    cap = min(max_items, settings.connector_max_items) if max_items \
        else settings.connector_max_items
    doctype = _CONNECTOR_DOCTYPES.get(
        kind, f"{external_queries.EXTERNAL_DOCTYPE_PREFIX}{kind}")
    # The declared question where the section asked one, and otherwise the
    # borrower-and-industry screen the run-level default has always been. A
    # vendor needs SOME query string; an endpoint adapter gets the fields
    # separately and decides for itself.
    asked = query or " ".join(part for part in (borrower, industry) if part)
    # Why no search happened, where none did. None = the search ran.
    unsearched: str | None = None
    try:
        if provider == "serpapi":
            vendor_key = os.environ.get(settings.connector_serpapi_key_env, "")
            if not settings.connector_serpapi_url:
                log.warning("connector %s is set to serpapi but its URL is blank; "
                            "disclosing that no search was performed", kind)
                items, unsearched = None, NO_ENDPOINT
            elif not vendor_key:
                log.warning("connector %s is set to serpapi but no API key is "
                            "configured; disclosing that no search was performed", kind)
                items, unsearched = None, NO_VENDOR_KEY
            else:
                items = _serpapi_items(kind, asked, recency_days, cap, vendor_key, log)
                if items is None:
                    unsearched = SEARCH_FAILED
        elif url:
            headers = {"Content-Type": "application/json"}
            cid = get_correlation_id()
            if cid:
                headers[CORRELATION_HEADER] = cid
            key = os.environ.get(settings.connector_api_key_env, "")
            if key:
                headers["X-Connector-Key"] = key
            with httpx.Client(timeout=settings.connector_timeout_seconds) as client:
                # `query`/`recency_days` are added ONLY when the caller has one,
                # so the run-level default sends the byte-identical body it always
                # did and a bank's existing adapter is untouched. An adapter that
                # ignores the new fields degrades to what it does today: a
                # borrower/industry screen rather than the section's own question.
                body_out = {"borrower": borrower, "industry": industry,
                            "max_items": cap}
                if query:
                    body_out["query"] = query
                if recency_days:
                    body_out["recency_days"] = recency_days
                resp = client.post(url, json=body_out, headers=headers)
            if resp.status_code >= 400:
                log.warning("connector %s returned %s; disclosing that no search "
                            "was performed", kind, resp.status_code)
                items, unsearched = None, SEARCH_FAILED
            else:
                body = _result_set(kind, resp, log)
                items = body.get("items") if body is not None else None
                if items is not None and not isinstance(items, list):
                    items = None
                if items is None:
                    # A 200 whose body is not a LIST of items tells us NOTHING
                    # about what the adapter found. Read as zero hits it becomes a
                    # clean screen; it is an unread answer, and it discloses.
                    # (_result_set has already logged where it was the cause.)
                    unsearched = SEARCH_FAILED
        else:
            # Enabled with nothing to reach. The stand-in DISCLOSES that no search
            # ran rather than no-opping: silently contributing nothing would leave
            # the memo unable to say the screen is outstanding, and a run whose gap
            # trailer lists the connector as "consulted" would be wrong either way.
            log.warning("connector %s is enabled but has no endpoint configured; "
                        "disclosing that no search was performed", kind)
            items, unsearched = None, NO_ENDPOINT
    except Exception:
        # Never raises: a search vendor being down does not fail a credit memo.
        # It does not silently shrink one either — the stand-in goes in.
        log.warning("connector %s unreachable; disclosing that no search was "
                    "performed", kind)
        items, unsearched = None, SEARCH_FAILED

    if items is None:
        return unsearched_context(kind, borrower, industry, query,
                                  unsearched or SEARCH_FAILED)
    return _documents(kind, doctype, items, cap)


def _documents(kind: str, doctype: str, items: list, cap: int) -> list[dict]:
    """Connector items as grounding documents, capped and label-sanitised."""
    docs = []
    for it in items[:cap]:
        if not isinstance(it, dict):
            continue
        src = _clean_label_part(it.get("source", kind))
        date = _clean_label_part(it.get("date", ""))
        label = f"{kind.upper()}:{src}{(' ' + date) if date else ''}"
        text = str(it.get("text") or it.get("summary") or "").strip()
        if text:
            docs.append({"doctype_code": doctype, "label": label, "text": text})
    return docs


def unsearched_context(kind: str, borrower: str, industry: str, query: str,
                       reason: str) -> list[dict]:
    """The grounding document for a search that DID NOT HAPPEN, naming why.

    Public because not every reason is discovered inside the fetch: a query the
    run's configured query budget refused never reaches it at all
    (`connector_max_queries_per_run`), and that has to disclose identically to a
    refused request or a missing key. One path from "no search" to "a document
    that says so", so a new reason cannot arrive without the disclosure.
    """
    doctype = _CONNECTOR_DOCTYPES.get(
        kind, f"{external_queries.EXTERNAL_DOCTYPE_PREFIX}{kind}")
    items = _mock_connector_items(kind, borrower, industry, query, reason=reason)
    return _documents(kind, doctype, items, settings.connector_max_items)


def fetch_user_preferences(user_auth_header: str) -> dict:
    """Run creation resolves the creator's preference profile with THEIR token
    (falls back to the org default inside the auth service)."""
    headers = {"Authorization": user_auth_header}
    cid = get_correlation_id()
    if cid:
        headers[CORRELATION_HEADER] = cid
    with gateway_client(settings) as client:
        resp = client.get("/api/auth/preferences", headers=headers)
        raise_for_error(resp, "preference lookup")
        return resp.json()


# How long the worker waits on a genai call. Longer than the gateway's own
# cut-off, so the worker always hears genai's answer, or the gateway's 502,
# rather than giving up first.
GENAI_CLIENT_TIMEOUT_SECONDS = 1900.0

# RAC extraction runs inside POST /api/runs, which a person is waiting on
# through the gateway's 180 s, beside the other steps of creating a run. So it
# tells genai it waits 60 s, and genai stops retrying in time to answer inside
# them (ADR-0043). The worker's own calls send nothing: the deadline setting
# applies to them as it stands.
RAC_EXTRACTION_TIMEOUT_SECONDS = 60.0


def _genai(path: str, payload: dict, what: str, timeout: float | None = None) -> dict:
    with gateway_client(settings, timeout=GENAI_CLIENT_TIMEOUT_SECONDS) as client:
        resp = client.post(path, json=payload, headers=genai_headers(settings, timeout))
        raise_for_error(resp, what)
        return resp.json()


def genai_generate(payload: dict) -> dict:
    return _genai("/api/genai/generate", payload, "genai generate (summarisation agent)")


def genai_extract(payload: dict) -> dict:
    return _genai("/api/genai/extract", payload, "genai extract (extraction agent)")


def genai_materiality(payload: dict) -> dict:
    return _genai("/api/genai/materiality", payload, "genai materiality (check agent)")


def genai_consistency(payload: dict) -> dict:
    return _genai("/api/genai/consistency", payload, "genai consistency (check agent)")


def genai_reconcile(payload: dict) -> dict:
    return _genai("/api/genai/reconcile", payload, "genai reconcile (cross-section agent)")


def genai_deviations(payload: dict) -> dict:
    return _genai("/api/genai/deviations", payload, "genai deviations (policy/RAC agent)")


def genai_rac_criteria(payload: dict) -> dict:
    return _genai("/api/genai/rac-criteria", payload, "genai rac criteria (RAC extraction agent)",
                  timeout=RAC_EXTRACTION_TIMEOUT_SECONDS)


def genai_read_part(payload: dict) -> dict:
    """One call of the reading pass: one part of a long document, read for the
    memo sections listed (D-19)."""
    return _genai("/api/genai/read-part", payload, "genai read part (reading agent)")


_genai_config_cache: dict = {"value": None, "at": 0.0}
_GENAI_CONFIG_TTL_SECONDS = 60.0


def fetch_genai_config() -> dict:
    """genai's non-secret view of the model it calls: `provider`, `model`,
    `embed_provider` and `reading_prompt_version`, as the admin's overrides make
    them. Read to tell whether a stored reading was made by the same model and
    the same reading prompt (A7) and whether an embedding model is set up (A5).
    Cached for a minute. Fail-open to {}: a caller then reads the document again
    rather than reuse a reading it cannot match."""
    now = time.monotonic()
    cached = _genai_config_cache["value"]
    if cached is not None and now - _genai_config_cache["at"] < _GENAI_CONFIG_TTL_SECONDS:
        return cached
    try:
        with gateway_client(settings, timeout=5.0) as client:
            resp = client.get("/api/genai/config", headers=gateway_headers(settings))
            raise_for_error(resp, "genai config")
            body = resp.json()
        value = {k: body.get(k) for k in ("provider", "model", "embed_provider",
                                          "reading_prompt_version")
                 if isinstance(body.get(k), str)}
        # the model's own limits, where its provider reports them (D-23)
        value.update({k: body[k] for k in ("context_window_tokens", "max_output_tokens")
                      if isinstance(body.get(k), int) and not isinstance(body.get(k), bool)
                      and body[k] > 0})
        # whether a PDF may go as the file itself, and the limits (D-25)
        objects = _document_objects(body.get("document_objects"))
        if objects:
            value["document_objects"] = objects
    except Exception:  # pragma: no cover - network/unavailable path
        return {}
    _genai_config_cache.update({"value": value, "at": now})
    return value


_OBJECT_LIMITS = ("page_tokens", "max_pages", "max_request_bytes", "max_files")


def _document_objects(block: object) -> dict:
    """genai's word on PDFs sent as the file itself (D-25), kept only in its
    shape: `{"enabled": True, <the four limits>}` with every limit a whole
    number above 0, or `{"enabled": False, "reason"}`. Anything else is {}:
    the plan then sends text, as it always did."""
    if not isinstance(block, dict) or not isinstance(block.get("enabled"), bool):
        return {}
    if not block["enabled"]:
        reason = block.get("reason")
        return {"enabled": False, "reason": reason if isinstance(reason, str) else ""}
    limits = {k: block.get(k) for k in _OBJECT_LIMITS}
    if not all(isinstance(v, int) and not isinstance(v, bool) and v > 0
               for v in limits.values()):
        return {}
    return {"enabled": True, **limits}


def fetch_settings() -> dict:
    """Live master settings (for runtime operating levers like worker
    concurrency). Fail-open to {} so the worker falls back to its env defaults
    if master-config is briefly unreachable. Monkeypatched in tests."""
    try:
        with gateway_client(settings, timeout=5.0) as client:
            resp = client.get("/api/masters/settings", headers=gateway_headers(settings))
            if resp.status_code >= 400:
                return {}
            return resp.json()
    except Exception:
        return {}


def fetch_user_contact(username: str) -> dict:
    """Look up a user's contact details (display name + email) service-to-service,
    e.g. to email a run's creator. Fail-open to {} so a briefly-unreachable auth
    service never breaks run finalisation. Monkeypatched in tests."""
    import logging
    try:
        with gateway_client(settings, timeout=5.0) as client:
            resp = client.get(f"/api/auth/users/by-username/{username}/contact",
                              headers=gateway_headers(settings))
            if resp.status_code >= 400:
                return {}
            return resp.json()
    except Exception:
        logging.getLogger("cam.orchestration").warning(
            "contact lookup unreachable for user %s", username)
        return {}


# Delays BETWEEN hand-off attempts, so four attempts over ~13 seconds.
CAM_HANDOFF_BACKOFF = (1.0, 3.0, 9.0)


def fetch_peer_candidates(industry_code: str, sector_code: str,
                          industry_codes: list[str] | None = None) -> list[dict]:
    """The portfolio peers of an industry and its sector, from the output service
    (ADR-0050): one row per obligor of each borrower's latest signed memo.
    `industry_codes` are the industries the sector holds now: rows are found by
    them, so a mapping changed since a memo was read moves it. Raises when the
    output service cannot say; the run then records the peers as unavailable and
    goes on."""
    with gateway_client(settings, timeout=60.0) as client:
        resp = client.post("/api/cams/peer-candidates",
                           json={"industry_code": industry_code, "sector_code": sector_code,
                                 "industry_codes": list(industry_codes or [])},
                           headers=gateway_headers(settings))
        raise_for_error(resp, "portfolio peers")
        return list((resp.json() or {}).get("candidates") or [])


def fetch_published_industries() -> list[dict]:
    """Every published industry, each with its sector: which industries a sector
    holds when a run's portfolio peers are chosen (ADR-0050). Raises when
    master-config cannot say; the run then records the peers as unavailable."""
    with gateway_client(settings, timeout=30.0) as client:
        resp = client.get("/api/masters/published/industries",
                          headers=gateway_headers(settings))
        raise_for_error(resp, "published industries")
        body = resp.json() or []
        return [i for i in body if isinstance(i, dict)] if isinstance(body, list) else []


def create_cam(payload: dict) -> dict:
    """Hand the finished memo to the output service.

    The one cross-service call that is retried, because it is the one a run
    cannot afford to lose: by the time it runs every section has been drafted
    and billed, and the run has no way back in. A rejected payload (4xx) will
    be rejected again, so only transport failures and 5xx are retried.
    """
    def attempt() -> dict:
        with gateway_client(settings) as client:
            resp = client.post("/api/cams", json=payload, headers=gateway_headers(settings))
            raise_for_error(resp, "cam creation")
            return resp.json()

    for delay in CAM_HANDOFF_BACKOFF:
        try:
            return attempt()
        except ApiError as exc:
            if exc.status < 500:
                raise
        except httpx.HTTPError:
            pass
        _log.warning("CAM hand-off failed for run %s; retrying in %ss",
                     payload.get("run_id"), delay)
        time.sleep(delay)
    return attempt()


def fetch_legal_holds() -> dict:
    """The document service's legal-hold list: `{case_ids, holds}`.

    Read once per retention sweep. Unlike every other call in this module it is
    NOT fail-open — see `cam.common.retention.HoldsUnavailable`: the cost of
    guessing here is destroying a file the bank was required to keep.
    """
    return _get("/api/cases/holds", "legal holds")


def fetch_cam(cam_id: str) -> dict:
    return _get(f"/api/cams/{cam_id}", "cam lookup")


def push_section_version(cam_id: str, section_id: str, content: str) -> dict:
    with gateway_client(settings) as client:
        resp = client.post(f"/api/cams/{cam_id}/sections/{section_id}/versions",
                           json={"content": content, "source": "regeneration"},
                           headers=gateway_headers(settings))
        raise_for_error(resp, "section version push")
        return resp.json()


def create_cam_section(cam_id: str, payload: dict) -> dict:
    """Late-arrival join: a retried section completes AFTER its CAM exists."""
    with gateway_client(settings) as client:
        resp = client.post(f"/api/cams/{cam_id}/sections", json=payload,
                           headers=gateway_headers(settings))
        raise_for_error(resp, "cam section add")
        return resp.json()


def update_case_status(case_id: str, status: str) -> None:
    """Advisory case-lifecycle notification — fail-open by design: a broken
    status update never blocks or fails a generation run."""
    import logging

    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.patch(f"/api/cases/{case_id}/status", json={"status": status},
                                headers=gateway_headers(settings))
            if resp.status_code >= 400:
                logging.getLogger("cam.orchestration").warning(
                    "case status update failed (%s) for case %s", resp.status_code, case_id)
    except Exception:
        logging.getLogger("cam.orchestration").warning(
            "case status update unreachable for case %s", case_id)
