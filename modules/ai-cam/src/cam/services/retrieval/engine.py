"""One entity lookup, end to end: spec §3's seven steps, wired to the pieces the
rest of this package provides, and the records it leaves behind.

    1  register    a verified page already saved -> step 6
    2  identify    GLEIF, for the exact legal name, country and number
    3  route       the country's group decides; a feed country uses its feed
    4  find        the market lookup, only where the group permits fetching
    5  prove+gate  the proof test and the four checks (§4)
    6  download    and confirm the year, the full document and the entity
    7  save        the register entry and a permission receipt per download

WHAT THIS MODULE DECIDES, AND WHAT IT ONLY WIRES. Whether a site's terms forbid
robots, whether robots.txt shuts the investor section, whether a page proves
the entity and whether a document is the full report are each decided by the
module that owns the question (terms, robots, proof, confirm), and this module
never second-guesses an answer. What it decides is ORDER and STOPPING: which
check runs first, what is skipped on a register hit, and that the first
barrier ends the entity. Those are where a lookup goes wrong without any one
piece being wrong, so they are the parts written out here at length.

ITS COLLABORATORS ARE HANDED TO IT. The fetcher factory, the feeds, GLEIF, the
market lookup, the terms model, the document filer and the audit sink all
arrive in `Collaborators`, so the acceptance tests can count exactly which
outside calls a lookup made — "no market lookup", "no GLEIF call", "zero
requests" are claims about calls, and only a count proves them.

THE FETCHER IS MADE ON FIRST USE, ONE PER LOOKUP. A lookup stopped at the
country gate never builds one, so "no network at all" (AC8) is structural
rather than a promise each early return has to keep. One per lookup because
the fetcher remembers every host that put up a barrier and refuses to ask it
again; shared, it would carry one entity's barrier into another's search.

A BARRIER IS RAISED, NOT RETURNED. `_Halt` unwinds every loop at once, so no
code path can forget to check a flag and send one more request to a site that
has just said no (§5). Documents already downloaded and confirmed before the
barrier are still filed: the barrier ends what the tool asks of the outside
world, and filing goes to the platform's own document service.

AND IT IS REMEMBERED. A barrier is recorded (`BarrierRecord`) against the
review item it opens, and while that item is open no later lookup contacts the
site — the host, or any host on its registrable domain: it stops where it would
have sent the first request, as it stopped when the barrier was met, without
the request. Once a reviewer decides the item, fetching may resume; the barrier
met again stops it again and re-opens review. A barrier from a host that opens
no item (GLEIF, a feed, the market-lookup vendor) is kept for a cool-down
instead (`cool_down`), and the check is on every request the lookup's fetcher
sends, whoever sends it (`_Guarded`).
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Callable
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

import idna
from sqlalchemy import or_, select, update

from cam.common.correlation import set_correlation_id
from cam.common.db import utcnow
from cam.common.security import Principal

from . import countries as C
from . import gleif, lookup
from .confirm import confirm_document, html_to_text
from .feeds import FeedUnavailable, settings_like_from
from .feeds import feed_for as _feed_for
from .feeds.base import ANNUAL_KINDS, KINDS, MARKUP_ARCHIVE, name_key, unpack_markup_archive
from .fetcher import (DOCUMENT_EXTENSIONS, Barrier, FetchError, Fetched, PoliteFetcher,
                      decode_text, is_page, mask_secrets)
from .lookup import Candidate, LookupUnavailable
from .models import (FILING_SWITCH_UNREADABLE, FILING_SWITCHED_OFF, SWITCH_STATES, SWITCH_STOPPED,
                     SWITCH_UNREADABLE, SWITCHED_OFF, BarrierRecord, CountryStat, Country,
                     Fallback, LibraryEntry, Lookup, Receipt, RegisterEntry, ReviewItem)
from .proof import normalise_identifier, page_proves_entity
from .robots import RobotsResult, read_robots, robots_allows, robots_url
from .terms import FORBIDDEN, PERMITTED, UNCLEAR, combine, find_terms_links, model_reading, \
    read_terms_deterministic

log = logging.getLogger("cam.retrieval")

# Kind -> the doctype the document is filed as (contract amendment B). The two
# annual kinds share one: a single statutory filing answers both and is filed
# once, so it must not arrive in the case as two types that disagree.
KIND_DOCTYPE: dict[str, str] = {
    "annual_report": "annual_report", "audited_financials": "annual_report",
    "interim_report": "interim_report", "results_announcement": "results_announcement",
    "investor_presentation": "investor_presentation", "earnings_call": "earnings_call",
    "esg_report": "esg_report", "governance_report": "governance_report",
    "credit_rating": "credit_rating", "prospectus": "prospectus",
}

# A fallback's reasons. `internet_documents_off` is an outcome's only, never a fallback's (ADR-0042).
REASON_CODES = frozenset({
    "country_not_cleared", "on_hold", "country_unclassified", "country_unknown",
    "feed_unavailable", "feed_missing_document", "feed_not_found", "lookup_unavailable",
    "no_candidate", "proof_failed", "terms_forbidden", "terms_unclear", "robots_disallowed",
    "robots_unavailable", "not_own_site", "barrier_login", "barrier_human_check",
    "barrier_blocked", "barrier_rate_limited", "document_unconfirmed", "reviewer_manual",
    "fetch_failed", "infected"})

# Bounds on what one kind may cost a site that is not ours. The market lookup
# returns ten links; a lookalike can hold most of them, and walking all ten at
# one request a second is a crawl of somebody else's server for one document.
MAX_SITES_PER_KIND = 3
MAX_DOCUMENTS_PER_KIND = 3
# The read-terms endpoint refuses longer text rather than cutting it, so the
# model is not asked; a soft "unclear" then stays unclear, the safe direction.
MODEL_TEXT_LIMIT = 60_000
# Enough of a PDF's text for every check confirm makes: its floors are at most
# 60,000 characters, and the year and entity are on the cover.
CONFIRM_TEXT_CHARS = 2_000_000

# How long a host that opened no review item — GLEIF, a feed, the market-lookup
# vendor — is left alone after its barrier (`cool_down`). Its own Retry-After
# when it sent one, but never more than a day: a feed that answers "come back
# next month" would otherwise end automation for every entity in its country
# on one header. Else an hour for a rate limit, which is the host asking us to
# slow down, and a day for a block, a human check or a login, which are the
# host saying no.
COOL_DOWN_CAP = timedelta(hours=24)
COOL_DOWN_RATE_LIMITED = timedelta(hours=1)
COOL_DOWN_OTHERWISE = timedelta(hours=24)

# The fetcher's own list: a listing whose captcha widget is a form is one that
# links such a file, and these are the files a listing's links are taken as.
_DOCUMENT_EXTENSIONS = DOCUMENT_EXTENSIONS
_MARKUP_TYPES = frozenset({"text/html", "application/xhtml+xml", "text/xml", "application/xml"})

# Words a link to each kind carries in its text or its address. Used only to
# pick links off a page the gate has already cleared; they decide nothing about
# the document, which confirm reads in full.
_LINK_WORDS: dict[str, re.Pattern[str]] = {k: re.compile(p, re.I) for k, p in {
    "annual_report": r"annual[\s_-]*report|integrated[\s_-]*report|report[\s_-]*(?:and|&)"
                     r"[\s_-]*accounts|\b10-?k\b|\b20-?f\b|gesch[äa]ftsbericht|rapport[\s_-]*annuel"
                     r"|informe[\s_-]*anual|jaarverslag|有価証券報告書|年度报告|年度報告|사업보고서",
    "audited_financials": r"financial[\s_-]*statements|annual[\s_-]*accounts|audited"
                          r"|jahresabschluss|comptes[\s_-]*annuels|cuentas[\s_-]*anuales",
    "interim_report": r"interim|half[\s_-]*year|quarterly|\bq[1-4]\b|\b10-?q\b|semestr",
    "results_announcement": r"results|earnings[\s_-]*release|press[\s_-]*release",
    "investor_presentation": r"presentation|investor[\s_-]*day|capital[\s_-]*markets[\s_-]*day"
                             r"|slides|deck",
    "earnings_call": r"transcript|earnings[\s_-]*call|conference[\s_-]*call",
    "esg_report": r"sustainab|\besg\b|responsib|impact[\s_-]*report|climate",
    "governance_report": r"governance|proxy",
    "credit_rating": r"rating",
    "prospectus": r"prospectus|offering[\s_-]*(?:circular|memorandum)",
}.items()}

_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


class _Halt(Exception):
    """The entity stops here. Raised, so nothing after it can send a request."""


class _Unsupported(Exception):
    """A downloaded file the platform cannot read or file."""


class _HopRefused(FetchError):
    """A hop the site screen refused before it was sent: the check it failed,
    as the check-3 or check-2 failure it is, not as "could not be fetched".

    `check` names the receipt check ("own_site" or "investor_section_open"),
    `passed` is that check's verdict (False, or None for an unreadable
    robots.txt) and `code` the reason code the kind falls back with."""

    def __init__(self, error: FetchError, *, code: str, check: str, passed: bool | None,
                 reason: str):
        super().__init__(error.kind, error.url, error.status, error.detail)
        self.code, self.check, self.passed, self.reason = code, check, passed, reason


class _NotTheDocument(_HopRefused):
    """A document request whose redirect lands on a URL this lookup has
    already read as a page, without a barrier: typically a stale report link
    sent back to the investor page. That page is a page whatever link leads to
    it — this lookup read it, proved the entity on it and took its links — so
    the link is "not the document", and the kind goes on to its next
    candidate. Reached as a document instead, the page's newsletter captcha was
    a human check: the entity stopped, the real report was never asked for,
    and the barrier memory kept the site off until a reviewer decided.

    Refused before that hop is sent: the page is not asked for twice. Neither a
    barrier nor a failed check, so nothing is flagged or remembered."""

    def __init__(self, error: FetchError, *, reason: str, **_why):
        super().__init__(error, code="document_unconfirmed", check="", passed=None,
                         reason=reason)


def _page_key(url: str) -> str:
    """A URL as `_NotTheDocument` compares it: scheme, host as the fetcher
    contacts it, path and query, no fragment."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.scheme.lower()}://{_wire_host(url)}{parts.path or '/'}{query}"


class _Screened:
    """The lookup's fetcher with a site screen on every hop, for `read_robots`,
    which takes a fetcher and calls only its `get`. robots.txt is fetched from
    the site it governs; a redirect from it to an exchange or to somebody
    else's host is refused like any other hop, and reads as unavailable."""

    def __init__(self, fetcher: PoliteFetcher, screen: Callable[[str], str | None]):
        self._fetcher, self._screen = fetcher, screen

    def get(self, url: str, **kw) -> Fetched:
        return self._fetcher.get(url, screen=self._screen, **kw)


class _RememberedBarrier(Barrier):
    """A host the barrier memory keeps the tool away from, met on a hop before
    anything was sent to it. A Barrier, so that GLEIF, the feeds and the market
    lookup — which pass a Barrier on and turn nothing else into one — hand it
    back to the engine as they would the host's own refusal; `halt` then
    stops on the record without counting it as a barrier met again (GLEIF's
    stops nothing: the lookup goes on without GLEIF, `_without_gleif`)."""

    def __init__(self, record: dict, url: str):
        super().__init__(record["kind"], url, None,
                         f"not sent: {record['host'] or record['site_host']} put up this "
                         f"barrier for lookup {record['lookup_id']}")
        self.record = record

    def __reduce__(self):
        # Barrier's own __reduce__ would rebuild this with Barrier's arguments.
        return (Barrier, (self.kind, self.url, self.status, self.detail))


class _Guarded:
    """The lookup's fetcher with the barrier memory asked on every hop of every
    request, whoever makes it. GLEIF, the feeds and the market lookup call the
    fetcher themselves, so a check in the engine's own `get` never saw them,
    and the next lookup asked a feed that had just rate-limited us again at
    once. `check(hop)` raises _RememberedBarrier from inside the screen, which
    the fetcher passes on as the Barrier it is before the hop is sent.

    The caller's own screen is asked first. The site screen already refuses a
    remembered host as the failed check it is, and inside a robots.txt read
    that refusal is "could not be read"; raised as a Barrier there instead,
    read_robots would turn it into a barrier the SITE put up, and record and
    flag one that nobody met.

    `before()` is asked before each request is sent at all — the master switch
    for documents from the internet (ADR-0042) — and raises `_Halt` to stop
    the lookup. Outside the screen: raised from a screen, the fetcher turns it
    into a refused URL (`PoliteFetcher._ask`), which robots.txt reads as
    "could not be read" and flags the site for review.

    Asked again before every redirect hop after the first, each a request of
    its own: asked once per request, up to five hops went on the wire with
    nobody asking. That question is asked in the screen, and so is the
    robots.txt of a redirect hop's host, read through this same fetcher, so
    the switch can read off INSIDE a screen, where its `_Halt` leaves the
    fetcher as a refused URL. `halted()` says whether the switch has read off:
    a FetchError from a request during which it read off is the switch's
    halt, raised again as `_Halt`. While the switch reads on, every FetchError
    is raised exactly as the fetcher raised it."""

    def __init__(self, fetcher: PoliteFetcher, check: Callable[[str], None],
                 before: Callable[[], None] | None = None,
                 halted: Callable[[], bool] | None = None):
        self._fetcher, self._check, self._before = fetcher, check, before
        self._halted = halted

    def get(self, url: str, *, screen: Callable[[str], str | None] | None = None,
            **kw) -> Fetched:
        if self._before is not None:
            self._before()
        hops = 0

        def guarded(hop: str) -> str | None:
            nonlocal hops
            if hops and self._before is not None:
                self._before()       # every redirect hop is a request of its own
            hops += 1
            reason = screen(hop) if screen is not None else None
            if reason is None:
                self._check(hop)
            return reason
        try:
            return self._fetcher.get(url, screen=guarded, **kw)
        except FetchError:
            # `before()` passed above, so the switch had not read off when
            # this request began: read off since, it was read off in a screen
            if self._halted is not None and self._halted():
                raise _Halt() from None
            raise

    def __getattr__(self, name: str):
        # product_token, requests, barred_hosts, close: the fetcher's own.
        return getattr(self._fetcher, name)


# ------------------------------------------------------------ collaborators

@dataclass
class Collaborators:
    """Everything a lookup reaches outside its own database.

    `market_lookup(fetcher, *, legal_name, identifier, kind, country)` returns
    candidates or raises LookupUnavailable; `terms_model(text, site)` returns a
    read-terms payload or None; `file_document(case_id, *, filename, content,
    content_type, meta)` returns the Document dict; `audit(**kwargs)` takes
    cam.common.audit.emit's keywords less `settings`.

    `industry_search(fetcher, *, query, country)` is the industry library's
    open search (industry.py); None means the SerpApi one the settings
    configure (`industry.default_industry_search`). An entity lookup never
    calls it.

    `validity_rule(doctype_code)` is the published document-validity rule
    (ADR-0041) the industry library's staleness and year floor follow, or
    None when none is published; it RAISES when the master cannot be read.
    None as the collaborator itself means no master to ask, so
    `retrieval_industry_max_age_years` applies, exactly as before the master
    existed: every test fake built without it keeps that path.

    `internet_documents()` is the master switch for documents from the
    internet (ADR-0042): True when on, False when off, and it RAISES when the
    master cannot be read, which a lookup reads as off. None as the
    collaborator itself means no switch to ask, as for `validity_rule`: a test
    fake built without it is not gated. The routes read the switch too, through
    this collaborator when it is set and the resolver's own read otherwise.
    """
    fetcher_factory: Callable[[], PoliteFetcher]
    feed_for: Callable[[str], object]
    gleif: Callable[..., object]
    market_lookup: Callable[..., list[Candidate]]
    terms_model: Callable[[str, str], dict | None]
    file_document: Callable[..., dict]
    case_document_ids: Callable[[str], set[str] | None]
    audit: Callable[..., None]
    scan: Callable[[bytes, str], str | None]
    now: Callable[[], datetime] = utcnow
    industry_search: Callable[..., list[Candidate]] | None = None
    # last, so a caller that passes the fields by position is not shifted
    validity_rule: Callable[[str], dict | None] | None = None
    internet_documents: Callable[[], bool] | None = None


# The engine's words when no contact is configured, which the SPA reads to show
# an operator's setup step rather than a site's refusal: change them together.
CONTACT_NOT_SET = ("retrieval_contact is not set; the tool sends no request that does not "
                   "name its operator")

# The master switch for documents from the internet (ADR-0042): the reason code
# a lookup it stops gives every kind and every skipped report. Its words, and
# which read each is, are the lookup's record (models.py).
INTERNET_DOCUMENTS_OFF = "internet_documents_off"


def switch_refused(error: Exception) -> bool:
    """Is this the document service refusing a filing for the switch (its own
    read, ADR-0042), rather than refusing the document?"""
    return getattr(error, "code", None) == INTERNET_DOCUMENTS_OFF


def filing_switch_reason(error: Exception) -> str:
    """Why a filing the document service refused for the switch stopped the
    lookup: its refusal says which read it was (`details.switch`), so a read
    that failed there is not told as switched off."""
    details = getattr(error, "details", None)
    if isinstance(details, dict) and details.get("switch") == "unreadable":
        return FILING_SWITCH_UNREADABLE
    return FILING_SWITCHED_OFF


def user_agent(settings) -> str:
    """The product token, and the operator contact when one is configured:
    "CAM-Retrieval/1.0 (+ops@bank.example)". SEC EDGAR refuses to send a
    request unless the contact appears here verbatim."""
    product = (settings.retrieval_user_agent_product or "CAM-Retrieval/1.0").strip()
    contact = (settings.retrieval_contact or "").strip()
    return f"{product} (+{contact})" if contact else product


def default_fetcher_factory(settings) -> Callable[[], PoliteFetcher]:
    def make() -> PoliteFetcher:
        # The engine checks this before it asks for a fetcher; checked again
        # here so that no other caller can build one that sends anonymously.
        if not (settings.retrieval_contact or "").strip():
            raise ValueError(CONTACT_NOT_SET)
        return PoliteFetcher(user_agent=user_agent(settings),
                             timeout=float(settings.retrieval_timeout_seconds),
                             max_bytes=int(settings.retrieval_max_document_mb) * 1024 * 1024,
                             min_interval=float(settings.retrieval_min_host_interval_seconds))
    return make


# Google's country parameter is the ccTLD, not ISO 3166: the United Kingdom is
# "uk". Everything else in scope is its ISO code lower-cased.
_GOOGLE_COUNTRY = {"GB": "uk"}


def serpapi_config(settings, country: str) -> dict:
    """The SerpApi call's settings, for the market lookup and the industry
    library alike (ruling R5: one client, configured once): `api_url`,
    `api_key`, `engine`, `gl`, `hl`. LookupUnavailable when the provider is
    switched off or is not SerpApi. The key is read from the environment
    variable the settings NAME at the moment of the call, and is returned to
    the caller that sends it, never kept."""
    provider = (settings.retrieval_lookup_provider or "").strip().lower()
    if not provider:
        raise LookupUnavailable("market lookup is switched off (retrieval_lookup_provider "
                                "is empty), so no candidate link was searched for")
    if provider != "serpapi":
        raise LookupUnavailable(f"market lookup provider {provider!r} is not one this build "
                                "has; only 'serpapi' is")
    name = str(settings.connector_serpapi_key_env or "")
    key = os.environ.get(name, "").strip() if re.fullmatch(r"[A-Za-z_]\w*", name) else ""
    gl = (settings.connector_serpapi_country or "").strip() or _GOOGLE_COUNTRY.get(
        country, (country or "").lower())
    return {"api_url": settings.connector_serpapi_url, "api_key": key,
            "engine": settings.connector_serpapi_engine, "gl": gl,
            "hl": (settings.connector_serpapi_language or "").strip()}


def default_market_lookup(settings) -> Callable[..., list[Candidate]]:
    """The SerpApi market lookup, configured from the connector_serpapi_*
    settings. The key goes no further than `lookup.market_lookup`."""
    def run(fetcher: PoliteFetcher, *, legal_name: str, identifier: str, kind: str,
            country: str) -> list[Candidate]:
        return lookup.market_lookup(fetcher, legal_name=legal_name, identifier=identifier,
                                    kind=kind, **serpapi_config(settings, country))
    return run


def default_collaborators(settings) -> Collaborators:
    from cam.common import audit as audit_client
    from cam.services.document import av

    from . import resolver

    def emit(**kwargs) -> None:
        audit_client.emit(settings, **kwargs)

    return Collaborators(
        fetcher_factory=default_fetcher_factory(settings),
        feed_for=lambda name: _feed_for(name, settings_like=settings_like_from(settings)),
        gleif=lambda fetcher, **kw: gleif.lookup_lei(fetcher, **kw),
        market_lookup=default_market_lookup(settings),
        terms_model=resolver.read_terms,
        file_document=resolver.file_document,
        case_document_ids=resolver.fetch_case_document_ids,
        audit=emit,
        scan=av.scan,
        validity_rule=resolver.fetch_validity_rule,
        internet_documents=resolver.fetch_internet_documents_enabled,
    )


# ------------------------------------------------------------ pure helpers

def _aware(dt: datetime | None) -> datetime | None:
    # SQLite hands datetimes back naive and utcnow() is aware; both are UTC.
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _parse_iso(value) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


_IDNA_DOTS = re.compile("[\u3002\uff0e\uff61]")


def _bare_host(host: str) -> str:
    """A host with a leading "www." removed: www.<site> and <site> serve one
    site, and are one host wherever the engine asks whose terms these are."""
    return host[4:] if host.startswith("www.") else host


def _wire_host(value: str) -> str:
    """A host, or a URL's host, as the fetcher contacts it: lower-case, the
    IDNA full stops folded, IDNA-encoded. A barrier's URL is recorded as httpx
    sent it and a site's host as a page spelled it; compared any other way, an
    international host that refused us would not be recognised next time."""
    raw = str(value or "")
    host = _IDNA_DOTS.sub(".", _host(raw) if "://" in raw else raw.strip().lower()).rstrip(".")
    if host.isascii():
        return host
    try:
        return idna.encode(host).decode("ascii")
    except (idna.IDNAError, UnicodeError):
        return host


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _minute(dt: datetime | None) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if dt else "an earlier lookup"


# The fetcher does not act on Retry-After; it writes it into the barrier's
# detail (fetcher._refusal_detail), and this reads it back from there. A
# change of that wording fails the cool-down tests, which send a real 429
# through the fetcher, rather than quietly falling back to the defaults.
_RETRY_AFTER = re.compile(r"Retry-After (.+?), which the fetcher does not act on")
# RFC 9110's delay-seconds is 1*DIGIT, and DIGIT is ASCII 0-9 (RFC 5234).
_DELAY_SECONDS = re.compile(r"[0-9]+")


def _retry_after(value: str, met: datetime) -> timedelta | None:
    """RFC 9110 §10.2.3: delay-seconds or an HTTP-date. None when it is
    neither, so the kind's default applies; a date already past is no wait.

    ASCII only, both forms. Python's digit tests are Unicode's: "²" passed
    str.isdigit(), int() then raised inside _finish, and the lookup was lost
    with everything it had filed; "٣٠" passes str.isdecimal() as well, and
    int() reads it as 30 seconds. A header no HTTP server sends is no value,
    and the parser below would read such digits inside a date the same way."""
    value = value.strip()
    if not value.isascii():
        return None
    if _DELAY_SECONDS.fullmatch(value):
        # bounded before timedelta sees it: forty digits of seconds overflow it
        return timedelta(seconds=min(int(value), int(COOL_DOWN_CAP.total_seconds()) + 1))
    try:
        when = parsedate_to_datetime(value)
    except Exception:
        # The text is whatever a host that is refusing us chose to send, and
        # the parser's failures differ across Python versions (TypeError,
        # ValueError, IndexError so far). Whatever it is, it is no date.
        return None
    if when is None:
        return None
    return max(_aware(when) - met, timedelta(0))


def cool_down(barrier: Barrier, met: datetime) -> tuple[datetime, str]:
    """Until when a host that opened no review item is sent nothing after
    `barrier`, met at `met`, and what that was set from, in words."""
    found = _RETRY_AFTER.search(barrier.detail or "")
    asked = _retry_after(found.group(1), met) if found else None
    if asked is not None:
        said = f"its Retry-After of {found.group(1).strip()}"
        if asked > COOL_DOWN_CAP:
            return met + COOL_DOWN_CAP, f"{said}, capped at a day"
        return met + asked, said
    if barrier.kind == "rate_limited":
        if found:
            return met + COOL_DOWN_RATE_LIMITED, "an hour, for a rate limit whose Retry-After " \
                                                 "is no value"
        return met + COOL_DOWN_RATE_LIMITED, "an hour, for a rate limit that named no Retry-After"
    return met + COOL_DOWN_OTHERWISE, f"a day, for a {barrier.kind.replace('_', ' ')} barrier"


def _text_sha(text: str) -> str:
    """The hash a terms reading is remembered by: of the text with its
    whitespace collapsed. Of the raw page it would change with every render's
    session token, and a reviewer's verdict on the terms would lapse daily."""
    return _sha(" ".join((text or "").split()).encode("utf-8")) if text else ""


def normalise_country(value: str | None) -> str:
    """The ISO code for what an analyst typed ("uk" -> "GB"), or the input
    upper-cased when it is not a country in scope."""
    row = C.country(value or "")
    return row["iso2"] if row else str(value or "").strip().upper()


def _same_identified(a: dict, b: dict) -> bool:
    """Whether two entity records share an identifier (LEI, registration
    number or stock code) and no identifier they both carry disagrees. A name
    alone never makes two records one entity."""
    shared = False
    for field_name in ("lei", "registration_number", "stock_code"):
        x = normalise_identifier(str(a.get(field_name) or ""))
        y = normalise_identifier(str(b.get(field_name) or ""))
        if x and y:
            if x != y:
                return False
            shared = True
    return shared


def entity_keys(entity: dict) -> list[str]:
    """Every register key this entity can be found under, strongest first.

    The contract's key is the LEI, else "<ISO2>:<registration number>". A
    stock code and, last, the name are added because an entity a feed found by
    ticker or by name has neither, and every verified entity gets an entry
    (AC6). A name key is only ever written for an entity served by a feed: a
    site is never verified without an identifier, which the proof test needs."""
    keys = []
    lei = str(entity.get("lei") or "").strip().upper()
    iso = str(entity.get("country") or "").strip().upper()
    if lei:
        keys.append(lei)
    if iso:
        regno = normalise_identifier(entity.get("registration_number") or "")
        stock = normalise_identifier(entity.get("stock_code") or "")
        name = name_key(entity.get("legal_name") or "")
        if regno:
            keys.append(f"{iso}:{regno}")
        if stock:
            keys.append(f"{iso}:stock:{stock}")
        if name:
            keys.append(f"{iso}:name:{name}"[:160])
    return keys


def identifiers(entity: dict) -> list[str]:
    """What the proof test may match on: the registration number, the stock
    code and the LEI. Any one proves a page when it is there (§3)."""
    return [str(v) for v in (entity.get("registration_number"), entity.get("stock_code"),
                             entity.get("lei")) if v]


@dataclass
class Gate:
    ok: bool
    route: str = "none"              # "feed" | "company_site" | "none"
    reason_code: str = ""
    reason: str = ""
    clearance: str | None = None     # "signoff" | "demo_default" when ok


def country_gate(row: Country | None, demo: bool, iso2: str = "") -> Gate:
    """Spec §7 and AC8: what the country's group and clearance let a lookup do.

    The overlay (amendment A) waives the legal sign-off and nothing else, so
    under it the two groups that never fetch route through the four checks
    like any company-site country. It is applied here, at read time, from the
    `demo` argument: the row's stored `cleared` is never written by it."""
    if row is None:
        return Gate(False, reason_code="country_unknown",
                    reason=(f"{iso2 or 'the country'} is not one of the fifty countries in "
                            f"scope ({C.COUNTRY_LIST_EDITION}), so nothing is fetched"
                            if iso2 else "the entity's country could not be established, so "
                            "nothing is fetched"))
    clearance = row.clearance(demo)
    if row.group == C.GROUP_ON_HOLD and not demo:
        return Gate(False, reason_code="on_hold",
                    reason=f"{row.name} is on hold (sanctions): nothing runs until sanctions "
                           "counsel clears it and compliance moves it to another group (§7)")
    if row.group == C.GROUP_UNCLASSIFIED and not demo:
        return Gate(False, reason_code="country_unclassified",
                    reason=f"{row.name} is not yet classified by the six questions of §7, so "
                           "nothing is fetched there")
    if clearance == "none":
        return Gate(False, reason_code="country_not_cleared",
                    reason=f"{row.name} has no recorded legal sign-off (§10), so nothing is "
                           "fetched there")
    if row.group == C.GROUP_FEED:
        return Gate(True, route="feed", clearance=clearance)
    return Gate(True, route="company_site", clearance=clearance)


_ANNUAL_LIKE = frozenset({"annual_report", "audited_financials", "esg_report",
                          "governance_report"})


def min_year(kind: str, now: datetime) -> int:
    """The earliest reporting year a document may be for and still be "the most
    recent" (§2). Judgement values, written down here so they can be argued
    with: an annual document for last year is current from July (most annual
    reports in scope are out by then), and before July the year before still
    is; a dated document — results, a call, a rating action, an interim report
    — must be from this year or last; a prospectus lives as long as the
    securities it offers, so three years."""
    if kind in _ANNUAL_LIKE:
        return now.year - 1 if now.month >= 7 else now.year - 2
    if kind == "prospectus":
        return now.year - 3
    return now.year - 1


class _Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.base: str | None = None
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "base" and attrs.get("href") and self.base is None:
            self.base = attrs["href"]
        elif tag == "a":
            self._close()
            self._href = attrs.get("href")
            self._text = [attrs.get("title") or "", attrs.get("aria-label") or ""]

    def handle_endtag(self, tag):
        if tag == "a":
            self._close()

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def _close(self):
        if self._href is not None:
            self.links.append((self._href, " ".join(" ".join(self._text).split())))
        self._href, self._text = None, []


def _has_document_extension(url: str) -> bool:
    try:
        path = unquote(urlsplit(url).path).lower()
    except ValueError:
        return False
    return path.endswith(_DOCUMENT_EXTENSIONS)


# DOWNLOAD-SHAPED ADDRESSES. A HEURISTIC, not a finding: the words a path
# segment (or a word inside one) or a query key uses, in the languages in
# scope, when the address may hand out a file — /investors/download/geschaefts-
# bericht-2025, /GetFile.aspx?id=4711, /report?file=ar-2025 — and also when it
# is an investor page named like a download section: /investors/downloads/,
# /investitori/download/. Decided by the extension alone, such a link was asked
# for as a PAGE, where a captcha widget on a long page is a signup form
# (fetcher D1): the site's themed download gate passed as a listing, and the
# engine fetched and filed the same site's next URL — the gate engineered
# around (round-four s3).
#
# So such an address is asked for as a "listing" (fix list T3): read like a
# page, except that a captcha widget on it is a form only when the page links a
# document file. A listing names its documents and a download gate does not,
# so the gate is the human check it is, and the investor page at
# /investors/downloads/ is still read as a page, as the page the proof is read
# on, as a listing whose links are followed, and on a register visit. Asked
# for as a document instead (R5-2), that page's e-mail-alert captcha stopped
# the entity, and the page was dropped as a proof page, so the site's root was
# fetched in its place (round-five t1, t1b, t1c). An address with an explicit
# document extension is still a strict document request.
#
# WHAT IT COSTS. The lists err long, and a page they take is asked for under
# the listing rule: a lean investor page that names its reports only in a
# script, or not at all, with a captcha on its signup form, costs an analyst's
# look. A listing that answers with the file itself is that document. When the
# only address on the site that is not a document file hands out a file, the
# proof is read on the site's root instead, a request the extension rule would
# not have sent. It picks no NEW link off a page (`document_links` takes
# document files only), which would be the other direction: more requests on a
# guess.
_DOWNLOAD_WORDS = frozenset({
    "download", "downloads", "herunterladen", "telecharger", "telechargement",
    "telechargements", "descargar", "descargas", "scarica", "scaricare", "baixar", "pobierz",
    "getfile", "viewfile", "file", "files", "attachment", "attachments", "dl"})
_DOWNLOAD_KEYS = frozenset({"file", "files", "filename", "download", "attachment",
                            "attachments", "dl"})
# Word boundaries inside a segment: GetFile, ViewFile, IRDownloads.
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NOT_A_LETTER = re.compile(r"[^a-z0-9]+")


def _words(text: str) -> list[str]:
    # Accents folded, so télécharger is telecharger whether or not it was
    # percent-encoded on the way.
    folded = "".join(ch for ch in unicodedata.normalize("NFKD", text)
                     if not unicodedata.combining(ch))
    return [w for w in _NOT_A_LETTER.split(_CAMEL.sub(" ", folded).lower()) if w]


def _download_shaped(url: str) -> bool:
    try:
        parts = urlsplit(url)
        path, query = unquote(parts.path), parts.query
    except ValueError:
        return False
    if any(w in _DOWNLOAD_WORDS for w in _words(path)):
        return True
    return any(w in _DOWNLOAD_KEYS for key, _value in parse_qsl(query, keep_blank_values=True)
               for w in _words(key))


def _is_document_url(url: str) -> bool:
    """Whether `url` is asked for as a DOCUMENT: a document file's extension,
    or a download-shaped address whatever its extension (above)."""
    return _has_document_extension(url) or _download_shaped(url)


def document_links(html: str, base_url: str, kind: str) -> list[str]:
    """Links on a page to documents of `kind`, most recent year first.

    Only links to a document file (a PDF and the formats the platform files),
    never to another page: following page links is a crawl, and the register
    path promises no new finding (AC5)."""
    parser = _Anchors()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # malformed markup: use what was parsed
        pass
    parser._close()
    base = urljoin(base_url, parser.base) if parser.base else base_url
    words = _LINK_WORDS[kind]
    scored: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for index, (href, text) in enumerate(parser.links):
        href = (href or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        absolute = urljoin(base, href).split("#", 1)[0]
        if absolute in seen or urlsplit(absolute).scheme not in ("http", "https"):
            continue
        # A document FILE, not a download-shaped address: picking links off a
        # page on that guess would send requests the extension never sent.
        if not _has_document_extension(absolute):
            continue
        label = f"{text} {unquote(urlsplit(absolute).path)}"
        if not words.search(label):
            continue
        seen.add(absolute)
        years = [int(y) for y in _YEAR.findall(label)]
        scored.append((-(max(years) if years else 0), index, absolute))
    return [url for _y, _i, url in sorted(scored)]


@dataclass
class Rendering:
    text: str
    page_count: int | None
    filed_as: str          # "original" | "text_rendering"
    filename: str
    content: bytes
    content_type: str


def _safe_filename(name: str, default: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", unquote(name or "")).strip("._") or default
    return stem[-120:]


def render(content: bytes, content_type: str, filename: str) -> Rendering:
    """What confirm reads and what the document service is handed.

    A PDF, a Word file or a workbook is filed as it came. Markup — a 10-K, a
    DART filing, an iXBRL rendering — is filed as its TEXT, because VAF files
    only .pdf .docx .xlsx .csv .txt; the receipt keeps the original's hash and
    address, so the rendering can always be checked against the source."""
    ctype = (content_type or "").split(";")[0].strip().lower()
    name = _safe_filename(PurePosixPath(filename or "").name, "document")
    stem, _dot, ext = name.rpartition(".")
    stem, ext = (stem, f".{ext.lower()}") if _dot else (name, "")
    head = content[:1024].lstrip()
    if head.startswith(b"%PDF-") or ctype == "application/pdf":
        from pypdf import PdfReader

        from cam.services.document.extraction import extract_with_pages
        try:
            pages = len(PdfReader(io.BytesIO(content)).pages)
        except Exception as exc:
            raise _Unsupported(f"the PDF could not be read ({type(exc).__name__})") from None
        text, _map = extract_with_pages(content, ".pdf", max_chars=CONFIRM_TEXT_CHARS)
        return Rendering(text or "", pages, "original", f"{stem}.pdf", content, "application/pdf")
    if ctype == MARKUP_ARCHIVE:
        try:
            members = unpack_markup_archive(content)
        except ValueError as exc:
            raise _Unsupported(f"the filing archive could not be read: {exc}") from None
        text = "\n\n".join(html_to_text(body) for _member, body in members)
        return Rendering(text, None, "text_rendering", f"{stem}.txt", text.encode("utf-8"),
                         "text/plain")
    if ctype in _MARKUP_TYPES or ext in (".htm", ".html", ".xhtml", ".xml") or \
            head.lower().startswith((b"<!doctype html", b"<html", b"<?xml")):
        text = html_to_text(decode_text(content, content_type))
        return Rendering(text, None, "text_rendering", f"{stem}.txt", text.encode("utf-8"),
                         "text/plain")
    if ext in (".docx", ".xlsx") or ctype in (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"):
        from cam.services.document.extraction import extract_with_pages
        ext = ext if ext in (".docx", ".xlsx") else (
            ".docx" if "wordprocessing" in ctype else ".xlsx")
        text, _map = extract_with_pages(content, ext, max_chars=CONFIRM_TEXT_CHARS)
        if text is None:
            raise _Unsupported(f"the {ext} file could not be read")
        return Rendering(text, None, "original", f"{stem}{ext}", content, ctype or "")
    if ctype.startswith("text/") or ext in (".txt", ".csv"):
        ext = ext if ext in (".txt", ".csv") else ".txt"
        return Rendering(decode_text(content, content_type), None, "original", f"{stem}{ext}",
                         content, "text/plain" if ext == ".txt" else "text/csv")
    raise _Unsupported(f"a {ctype or 'file of unknown type'} is not a format the platform files")


# ------------------------------------------------------------ lookup state

@dataclass
class _Terms:
    url: str
    text: str
    sha256: str
    verdict: str
    reason: str
    read_at: datetime
    reused: bool = False


@dataclass
class _Site:
    key: str                       # registrable domain
    host: str
    page_url: str
    allowed: set[str] = field(default_factory=set)
    ok: bool = False
    proven: bool = False
    reason_code: str = ""
    reason: str = ""
    checks: dict = field(default_factory=dict)
    page: Fetched | None = None
    page_html: str = ""
    terms: _Terms | None = None
    robots: RobotsResult | None = None
    memory: dict | None = None
    # Not asked for its page: another entity's reading of the site's terms
    # forbids robots (`_held_reading`), and nothing shows the site is this
    # entity's own. The kind goes on to its next candidate site (fix list T6).
    skipped: bool = False

    def fail(self, code: str, reason: str) -> "_Site":
        self.ok, self.reason_code, self.reason = False, code, reason
        return self


@dataclass
class _Unread:
    """Terms that could not be read at one link, and why. `empty`: fetched,
    and nothing in them, so the next link down may be read in their place;
    anything else leaves that link's terms unclear (§4)."""
    reason: str
    empty: bool = False
    # 404 / 410: the terms are no longer at that address. Only this (and
    # `empty`) makes a remembered terms page stale; any other failure leaves
    # whatever it says possibly in force (N4).
    gone: bool = False


# forbidden > unclear > permitted: of two readings, the one kept (fix list T1).
_STRICTNESS = {PERMITTED: 0, UNCLEAR: 1, FORBIDDEN: 2}


@dataclass
class _Download:
    url: str
    final_url: str
    content: bytes
    content_type: str
    filename: str
    route: str
    fetched_at: datetime
    feed: str | None = None
    policy_text: str | None = None
    page_count: int | None = None
    page_url: str = ""
    terms: _Terms | None = None
    robots: RobotsResult | None = None
    checks: dict = field(default_factory=dict)
    kinds: list[str] = field(default_factory=list)
    years: dict = field(default_factory=dict)
    rendering: Rendering | None = None
    infected: str | None = None
    unsupported: str = ""
    # every kind it was confirmed against, satisfied or not, so the receipt of
    # a download that answered none still says what it was fetched as
    tried: list[str] = field(default_factory=list)


def _check(passed: bool | None, detail: str) -> dict:
    return {"pass": passed, "detail": detail}


def _entry_snapshot(entry: RegisterEntry) -> dict:
    """A register row as a plain dict, safe to keep after its session closes."""
    out = entry.to_dict()
    out.update({"terms_text": entry.terms_text or "", "terms_reason": entry.terms_reason or "",
                "terms_read_at_dt": _aware(entry.terms_read_at),
                "reviewer_terms_sha256": entry.reviewer_terms_sha256,
                "documents": dict(entry.documents or {})})
    return out


# ------------------------------------------------------------ the engine

class Engine:
    def __init__(self, settings, session_factory, collaborators: Collaborators):
        self.settings = settings
        self.sessions = session_factory
        self.c = collaborators

    def demo(self) -> bool:
        return bool(self.settings.resolved_retrieval_demo_clear_all())

    def run(self, lookup_id: str) -> None:
        """Run one lookup to its end. Never raises: a lookup that breaks is
        recorded as `failed` with its kinds handed to an analyst, because a
        lookup left `running` forever is a request nobody will ever answer."""
        _Run(self, lookup_id).execute()

    def start(self, lookup_id: str) -> None:
        """Inline when configured (tests), else on a thread of its own: a
        lookup can take minutes at one request a second per host."""
        if self.settings.retrieval_run_inline:
            self.run(lookup_id)
            return
        threading.Thread(target=self.run, args=(lookup_id,), name=f"lookup-{lookup_id[:8]}",
                         daemon=True).start()


class _Run:
    """The state of one lookup while it runs.

    The industry library's run (industry._IndustryRun) is a subclass: it loads
    its own record and keeps the site checks, the fetcher, the barrier memory
    and the terms reading below exactly as they are, which is why the state is
    set up by `_fresh_state` rather than inline here."""

    # The record a lookup writes, and corrects when its barrier record cannot be
    # kept (`_keep_barriers`).
    LOOKUP_MODEL = Lookup

    def __init__(self, engine: Engine, lookup_id: str):
        self.e = engine
        self.c = engine.c
        self.s = engine.settings
        self.lookup_id = lookup_id
        self.now = _aware(self.c.now())
        with engine.sessions() as db:
            row = db.get(Lookup, lookup_id)
            self.case_id = row.case_id
            self.case_owner = row.case_owner
            self.party_id = row.party_id
            self.requested_by = row.requested_by
            self.request = dict(row.request or {})
            self.kinds = [k for k in (row.kinds or KINDS) if k in KINDS] or list(KINDS)
            correlation = row.correlation_id
        if correlation:
            # A background thread starts with no correlation id; without this
            # the lookup's own audit events could not be joined to the request
            # that started it (NFR-11).
            set_correlation_id(correlation)
        self.principal = Principal(sub=self.request.get("requested_sub") or self.requested_by,
                                   username=self.requested_by,
                                   roles=list(self.request.get("requested_roles") or []))
        self.entity = {"legal_name": str(self.request.get("legal_name") or "").strip(),
                       "lei": (str(self.request.get("lei") or "").strip().upper() or None),
                       "country": (normalise_country(self.request.get("country")) or None),
                       "registration_number":
                           (str(self.request.get("registration_number") or "").strip() or None),
                       "stock_code": (str(self.request.get("stock_code") or "").strip() or None),
                       "source": "analyst"}
        self._fresh_state()

    def _fresh_state(self) -> None:
        """Everything a lookup accumulates while it runs, empty."""
        self.demo = self.e.demo()
        self.pending: list[str] = list(self.kinds)
        self.miss_by_kind: dict[str, tuple[str, str]] = {}
        self.candidates: dict[str, list[str]] = {}
        self.site_for_kind: dict[str, str] = {}
        self.notes: list[str] = []
        self.flags: "OrderedDict[str, dict]" = OrderedDict()
        self.downloads: list[_Download] = []
        self.by_url: dict[str, _Download] = {}
        self.sites: dict[str, _Site] = {}
        self.robots: dict[str, RobotsResult] = {}
        self.excluded_sites: set[str] = set()
        self.country_row: dict | None = None
        self.gate: Gate | None = None
        self.route = "none"
        self.barrier: Barrier | None = None
        # The site whose visit met the barrier (its review item's host).
        self.barrier_site_host: str | None = None
        self._barrier_item_id: str | None = None
        # A barrier an earlier lookup met — its review item still open, or its
        # cool-down not over — that this lookup stopped on rather than contact
        # its host again.
        self.remembered: dict | None = None
        self._memory: dict[str, dict] | None = None
        # The market-lookup vendor's barrier: it ends the entity without being
        # `self.barrier` (the kinds read "could not search", not a site's
        # block), and is kept for a cool-down like any host with no item.
        self.vendor_barrier: Barrier | None = None
        # GLEIF's barrier: the lookup goes on without GLEIF (`_without_gleif`),
        # and GLEIF is kept for a cool-down like any host with no item.
        self.gleif_barrier: Barrier | None = None
        self.gleif_barrier_at: datetime | None = None
        # When each was met: a cool-down runs from the refusal, and a lookup
        # can be minutes old by then at one request a second.
        self.barrier_at: datetime | None = None
        self.vendor_barrier_at: datetime | None = None
        self.stopped_at_gate = False
        # Nothing was sent because no operator contact is configured (G4).
        self.unsent_no_contact = False
        # Why the master switch for documents from the internet stopped this
        # lookup (ADR-0042), once it was read off or could not be read: from
        # then on nothing more is sent, stored or filed.
        self.switched_off: str | None = None
        self.failed = False
        self.feed_verified: str | None = None
        self.verified_site: _Site | None = None
        self.register_entry: dict | None = None
        self.found_on: dict[str, tuple[str, str]] = {}   # kind -> (page url, document url)
        # Per lookup, every URL asked for once: a listing page answers every
        # kind from one fetch, and a URL that failed is not asked again for
        # the next kind — five kinds were five requests to a 503.
        self.listings: dict[str, Fetched | FetchError] = {}
        # Not `failed`: that name is the internal-error flag above, and sharing
        # it made one stale link read as a broken lookup — status "failed", a
        # filed report and a barrier both counted by layer 3 as fallbacks.
        self.failed_urls: dict[str, FetchError] = {}
        # Why the site screen refused a hop, by the hop's (masked) URL, read
        # back when the fetcher's refusal surfaces from `get`.
        self._refused: dict[str, dict] = {}
        # Sites whose terms this lookup READ, rather than reused (`_reading_on`).
        self.read_afresh: set[str] = set()
        # Every terms URL this lookup read, with its reading: an open "terms
        # forbid" item closes only on a reading of its OWN terms URL
        # (`_close_withdrawn_prohibitions`).
        self.terms_read: dict[str, _Terms] = {}
        # Every terms page read afresh on this lookup, whether or not its
        # reading stood; and the reading that stood, per host (N5, N6).
        self.fresh_terms: dict[str, _Terms] = {}
        self.standing_terms: dict[str, _Terms] = {}
        # Terms URLs this lookup found gone (404 / 410).
        self.terms_gone: set[str] = set()
        # Every URL this lookup asked for and read as a page, as `_page_key`
        # has it: a document link that redirects onto one is not the document
        # (`_NotTheDocument`).
        self.read_as_page: set[str] = set()
        self._fetcher: PoliteFetcher | None = None
        self._guarded: _Guarded | None = None

    # ---------------------------------------------------------- plumbing

    @property
    def fetcher(self) -> _Guarded:
        """The lookup's one fetcher, made on first use, behind the barrier
        memory (`_Guarded`)."""
        if self._fetcher is None:
            # No request leaves without the operator named in the User-Agent:
            # an anonymous client is one a site cannot ask to stop. Checked
            # where the first request would be built, so a lookup that sends
            # nothing (the gate, a manual verdict) is not failed for it — and
            # nothing at all is sent, GLEIF included.
            if not (self.s.retrieval_contact or "").strip():
                self.unsent_no_contact = True
                self.miss_all(self.pending, "fetch_failed", CONTACT_NOT_SET, force=True)
                self.note("nothing was sent: retrieval_contact (CAM_RETRIEVAL_CONTACT) is not "
                          "set, and every request names the tool's operator")
                raise _Halt()
            self._fetcher = self.c.fetcher_factory()
            self._guarded = _Guarded(self._fetcher, self._refuse_if_remembered,
                                     before=self._before_send,
                                     halted=lambda: self.switched_off is not None)
        return self._guarded

    def internet_documents_on(self) -> bool:
        """The master switch for documents from the internet (ADR-0042), asked
        before every request is sent and before anything is stored or filed.
        Read off, or unreadable — read as off — once, and it stays off for the
        rest of the lookup, which says why in a note. No switch to ask (a test
        fake built without one) is not gated. Never read with a session open:
        the read can wait out its timeout."""
        if self.switched_off is not None:
            return False
        ask = self.c.internet_documents
        if ask is None:
            return True
        try:
            if ask() is True:
                return True
            why = SWITCHED_OFF
        except Exception:
            log.warning("lookup %s: the internet documents setting could not be read",
                        self.lookup_id)
            why = SWITCH_UNREADABLE
        self._switch_off(why)
        return False

    def _switch_off(self, why: str) -> None:
        self.switched_off = why
        self.note(f"{SWITCH_STOPPED}{why}")

    @property
    def switch_state(self) -> str | None:
        """Which read of the switch stopped the lookup, "off" or "unreadable",
        as each row it stopped and each receipt's check say it: a read that
        failed is never told as switched off. None until the switch stops it."""
        return SWITCH_STATES.get(self.switched_off or "")

    def _switch_check(self) -> dict:
        """The `internet_documents` check of a download the switch kept out,
        failed, naming the switch and which read stopped it (`state`)."""
        return {**_check(False, self.switched_off), "state": self.switch_state}

    def _before_send(self) -> None:
        """`_Guarded`'s question before each request. The switch off, the
        lookup stops as it stops for a missing contact: every kind still open
        given the switch's reason, and `_Halt`. Never a FetchError or a
        Barrier: a FetchError reads as robots.txt unavailable and opens a
        review item, and a Barrier writes a barrier record and a cool-down."""
        if not self.internet_documents_on():
            self.miss_all(self.pending, INTERNET_DOCUMENTS_OFF, self.switched_off, force=True)
            raise _Halt()

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def miss(self, kind: str, code: str, reason: str, *, force: bool = False) -> None:
        """Why `kind` was not retrieved, as far as the lookup has got. A
        specific reason found later replaces a generic one, and a barrier
        replaces anything."""
        if kind not in self.pending:
            return
        current = self.miss_by_kind.get(kind)
        if force or current is None or current[0] in ("no_candidate", "lookup_unavailable"):
            self.miss_by_kind[kind] = (code, reason)

    def miss_all(self, kinds, code: str, reason: str, *, force: bool = False) -> None:
        for kind in list(kinds):
            self.miss(kind, code, reason, force=force)

    def flag(self, site_url: str, host: str, code: str, reason: str, checks: dict,
             evidence: dict | None = None, *, force: bool = False) -> None:
        """Add a site to the review queue (spec §3 step 5, §6 layer 2)."""
        if host in self.flags and not force:
            return
        self.flags[host] = {"site_url": site_url, "host": host, "reason_code": code,
                            "reason": reason, "checks": dict(checks),
                            "evidence": dict(evidence or {})}

    def halt(self, barrier: Barrier, *, site: _Site | None = None) -> _Halt:
        """A barrier: every kind still open is blocked, the site is flagged,
        and the lookup sends nothing more (spec §5)."""
        if isinstance(barrier, _RememberedBarrier):
            # Refused before sending (`_Guarded`): the record that is kept
            # already, not a new barrier to record, flag or start a cool-down on.
            return self._remembered_halt(barrier.record)
        self.barrier = barrier
        self.barrier_at = _aware(self.c.now())
        self.barrier_site_host = site.host if site is not None else None
        reason = (f"the source put up a {barrier.kind.replace('_', ' ')} barrier, so the tool "
                  f"stopped without trying to get past it: {barrier}")
        self.miss_all(self.pending, barrier.reason_code, reason, force=True)
        if site is not None:
            checks = dict(site.checks)
            checks["no_barrier"] = _check(False, str(barrier))
            self.flag(site.page_url, site.host, barrier.reason_code, reason, checks,
                      self._evidence(site), force=True)
        self.note(f"stopped at a barrier: {barrier}")
        return _Halt()

    def get(self, url: str, site: _Site | None = None, **kw) -> Fetched:
        """GET through the lookup's fetcher. On a site, with the site screen on
        every hop (`_site_screen`), and a hop it refused comes back as the
        _HopRefused it is.

        `expect="page"` is passed only for HTML read as a page — the investor
        or listing page, the site root, the terms. Only then may a captcha
        widget stand on a long page (a signup form on a readable page); asked
        for a document, an HTML answer carrying one is the download gate it
        is, and the fetcher's default is that strict reading, so a call that
        does not say is fail-closed. Whoever asks for it as a page, an address
        with a document file's extension is a document request, and a
        download-shaped one without (`_download_shaped`) a "listing": a page
        whose captcha widget is a form only when it links a document file
        (fix list T3), so neither a register entry saved before the download
        heuristic nor a terms link to /files/... lets a download gate through
        as a readable page."""
        if kw.get("expect") == "page" and _is_document_url(url):
            kw["expect"] = "document" if _has_document_extension(url) else "listing"
        as_page = kw.get("expect") in ("page", "listing")
        screen = None
        if site is not None:
            self._stop_if_remembered(url)
            screen = self._site_screen(site)
            if kw.get("expect", "document") in ("document", "listing"):
                screen = self._not_a_page_again(screen)
        try:
            fetched = self.fetcher.get(url, screen=screen, **kw)
        except Barrier as barrier:
            raise self.halt(barrier, site=site) from None
        except FetchError as error:
            why = self._refused.pop(error.url, None) if error.kind == "refused_url" else None
            if why is not None and why.get("remembered"):
                raise self._remembered_halt(why["remembered"]) from None
            if why is not None and why.get("not_document"):
                raise _NotTheDocument(error, **why) from None
            if why is not None:
                raise _HopRefused(error, **why) from None
            raise
        if as_page and is_page(fetched):
            # Only an answer that IS a page: a listing that handed out the file
            # itself is the document, and a document link redirected onto it
            # must still be fetched as one, not passed over as the page.
            self.read_as_page.update(_page_key(u) for u in (url, fetched.url, fetched.final_url))
        return fetched

    def _not_a_page_again(self, screen: Callable[[str], str | None]) -> Callable[[str], str | None]:
        """A document or listing request's screen: the site screen first (a
        hop it refuses is the failed check it is), then a hop onto a URL this
        lookup has already read as a page is refused as not the document
        (`_NotTheDocument`), before it is sent. A listing that leads back to
        the page just read holds the links already in hand."""
        def not_again(hop: str) -> str | None:
            reason = screen(hop)
            if reason is not None:
                return reason
            shown = mask_secrets(hop)
            if _page_key(shown) not in self.read_as_page:
                return None
            reason = (f"not the document: the link leads to {shown}, which this lookup has "
                      "already read as a page")
            self._refused[shown] = {"not_document": True, "reason": reason}
            return reason
        return not_again

    def _read_robots(self, url: str, site: _Site | None) -> RobotsResult:
        """robots.txt for `url`'s origin, read once per lookup — once per VISIT,
        which is what §8 asks — through the site's own-site screen."""
        key = robots_url(url)
        if key not in self.robots:
            fetcher = (_Screened(self.fetcher, self._site_screen(site, robots=False))
                       if site is not None else self.fetcher)
            self.robots[key] = read_robots(fetcher, url)
        return self.robots[key]

    def robots_for(self, url: str, site: _Site | None = None) -> RobotsResult:
        """robots.txt for `url`'s origin. A barrier on the way to it is a barrier,
        and a host that put one up for an earlier lookup is not asked at all."""
        if site is not None:
            self._stop_if_remembered(url)
        result = self._read_robots(url, site)
        if result.barrier:
            raise self.halt(Barrier(result.barrier, result.url, None, result.detail), site=site)
        return result

    def robots_permit(self, url: str, site: _Site | None = None) -> bool | None:
        result = self.robots_for(url, site)
        return robots_allows(result, self.fetcher.product_token, url)

    def _remembered_barriers(self) -> dict[str, dict]:
        """Every host an earlier lookup met a barrier on that the tool still
        keeps away from — its review item is open, or, with no item, its
        cool-down has not ended — keyed by the host AND its registrable domain,
        with that record (the latest, where several match). Read once per
        lookup.

        The registrable domain because www.<domain> and <domain> are one site:
        keyed on the host alone, a 429 on www.<domain> left its item open and
        the next lookup fetched and filed the report from <domain>. It is the
        tenant on shared hosting (countries.registrable_domain), so one
        tenant's refusal is not taken for another company's."""
        if self._memory is None:
            with self.e.sessions() as db:
                reviewed = db.scalars(
                    select(BarrierRecord)
                    .join(ReviewItem, ReviewItem.id == BarrierRecord.review_item_id)
                    .where(ReviewItem.status == "open")).all()
                # Bounded on met_at with room to spare for a database clock in
                # another zone; the cool-down itself is compared below, aware.
                cooling = db.scalars(
                    select(BarrierRecord)
                    .where(BarrierRecord.review_item_id.is_(None),
                           BarrierRecord.cool_until.is_not(None),
                           BarrierRecord.met_at >= self.now - COOL_DOWN_CAP - timedelta(days=2))
                ).all()
                rows = list(reviewed) + [r for r in cooling if _aware(r.cool_until) > self.now]
                found: dict[str, dict] = {}
                for row in sorted(rows, key=lambda r: _aware(r.met_at)):
                    record = row.to_dict()
                    record["met_at_dt"] = _aware(row.met_at)
                    record["cool_until_dt"] = (_aware(row.cool_until)
                                               if row.review_item_id is None else None)
                    for host in {row.host, row.site_host} - {"", None}:
                        for key in {host, C.registrable_domain(host)} - {""}:
                            found[key] = record
            self._memory = found
        return self._memory

    def _remembered_for(self, url: str) -> dict | None:
        host = _wire_host(url) if url else ""
        if not host:
            return None
        memory = self._remembered_barriers()
        return memory.get(host) or memory.get(C.registrable_domain(host))

    @staticmethod
    def _remembered_reason(record: dict) -> str:
        where = record["host"] or record["site_host"]
        if record["site_host"] and record["site_host"] != where:
            where = f"{where} (on the way from {record['site_host']})"
        met = record.get("met_at_dt")
        what = record["kind"].replace("_", " ")
        until = record.get("cool_until_dt")
        if until is not None:
            return (f"{where} put up a {what} barrier at {_minute(met)} (lookup "
                    f"{record['lookup_id']}), and the tool sends it nothing until "
                    f"{_minute(until)} — {record.get('cool_basis') or 'its cool-down'} (§5); "
                    "this kind is the analyst's to fetch by hand")
        day = met.date().isoformat() if met else "an earlier lookup"
        return (f"{where} put up a {what} barrier on {day} (lookup "
                f"{record['lookup_id']}), and the site is awaiting a reviewer: until one decides "
                "it, the tool does not contact that host again (§5) — this kind is the "
                "analyst's to fetch by hand")

    def _stop_if_remembered(self, url: str) -> None:
        """Before anything is sent to a site: stop if its host put up a barrier
        for an earlier lookup that a reviewer has not yet decided (§5)."""
        record = self._remembered_for(url)
        if record is not None:
            raise self._remembered_halt(record)

    def _refuse_if_remembered(self, hop: str) -> None:
        """`_Guarded`'s check, on every hop of every request: GLEIF's, a feed's
        and the market lookup's as well as the engine's own."""
        record = self._remembered_for(hop)
        if record is not None:
            raise _RememberedBarrier(record, mask_secrets(hop))

    def _remembered_halt(self, record: dict) -> _Halt:
        """Stop the entity on a barrier an earlier lookup met, exactly where it
        would have contacted that host. Not a new barrier: nothing was sent,
        nothing new is recorded, and what lifts it — the open review item a
        reviewer answers, or the end of the cool-down — is already set."""
        self.remembered = record
        self.miss_all(self.pending, record["reason_code"], self._remembered_reason(record),
                      force=True)
        why = ("its cool-down has not ended" if record.get("cool_until_dt") is not None
               else "its review item is still open")
        self.note(f"not sent: {record['host'] or record['site_host']} put up a {record['kind']} "
                  f"barrier for lookup {record['lookup_id']}, and {why}")
        return _Halt()

    def _site_screen(self, site: _Site, *, robots: bool = True) -> Callable[[str], str | None]:
        """The fetcher's `screen` for a fetch on `site`: asked about EVERY hop —
        the URL and each redirect target, as httpx will send it — before it is
        sent. Checked on the requested URL alone, a company's own link that
        redirected into HKEXnews was fetched and filed with a receipt saying it
        came from the company's own site; a redirect into a path robots.txt
        shuts, or onto a third party's host whose robots.txt nobody read, the
        same. So each hop must be:

          check 3  on no exchange, regulator, registry, feed or aggregator host,
                   and on the site's own registrable domain or a host a
                   reviewer allowed for it;
          check 2  positively allowed by robots.txt — for a hop to another
                   (allowed) host, THAT host's robots.txt, read now, through
                   this same fetcher and screen.

        `robots=False` is the screen for fetching robots.txt itself, which
        cannot ask robots.txt. The hop's URL is unmasked (the fetcher must judge
        what it sends), so only its masked form is ever kept. A Barrier met
        reading the target's robots.txt is raised: the fetcher passes it on and
        the entity stops on it."""
        def screen(hop: str) -> str | None:
            why = self._judge_hop(hop, site, robots=robots)
            if why is None:
                return None
            self._refused[mask_secrets(hop)] = why
            return why["reason"]
        return screen

    def _judge_hop(self, hop: str, site: _Site, *, robots: bool) -> dict | None:
        shown = mask_secrets(hop)
        remembered = self._remembered_for(hop)
        if remembered is not None:
            # A redirect onto a host that refused an earlier lookup: refused
            # before sending, and `get` stops the entity on it as on the host
            # itself. (Inside a robots.txt read it reads as "could not be
            # read", which fails check 2 and sends nothing either.)
            return {"code": remembered["reason_code"], "check": "no_barrier", "passed": False,
                    "reason": self._remembered_reason(remembered), "remembered": remembered}
        host = _host(hop)
        elsewhere = C.not_own_site_host(host)
        if elsewhere:
            return {"code": "not_own_site", "check": "own_site", "passed": False,
                    "reason": f"{shown} is not on the entity's own site: {elsewhere}"}
        if C.registrable_domain(host) not in site.allowed and host not in site.allowed:
            return {"code": "not_own_site", "check": "own_site", "passed": False,
                    "reason": f"{shown} is on {host}, which is not the entity's own site "
                              f"({site.key}) nor a host allowed for it"}
        if not robots:
            return None
        result = self._read_robots(hop, site)
        if result.barrier:
            raise Barrier(result.barrier, result.url, None, result.detail)
        allowed = robots_allows(result, self.fetcher.product_token, hop)
        if allowed is True:
            return None
        if allowed is False:
            return {"code": "robots_disallowed", "check": "investor_section_open",
                    "passed": False,
                    "reason": f"robots.txt places {shown} off-limits to automated tools"}
        return {"code": "robots_unavailable", "check": "investor_section_open", "passed": None,
                "reason": f"robots.txt for {shown} could not be read ({result.status}); "
                          "unknown is a fail (§4)"}

    def _hop_refused(self, site: _Site, refused: _HopRefused, *, fail: bool = False) -> None:
        """A refused hop is a failed check: shown on the site's checks and put
        to a reviewer, who may widen check 3 by allowed_hosts — never robots.

        Except `_NotTheDocument`, which is neither: a page request at a
        download-shaped address is a document request (`get`), so a saved
        listing such as /investors/downloads/ that redirects to the page just
        read refuses as one. Put through here, it opened a review item with a
        check named "" that no reviewer could answer, on a site nothing was
        wrong with."""
        if isinstance(refused, _NotTheDocument):
            if fail:
                site.fail(refused.code, refused.reason)
            return
        checks = dict(site.checks)
        checks[refused.check] = _check(refused.passed, refused.reason)
        if fail:
            site.checks = checks
            site.fail(refused.code, refused.reason)
        self.flag(site.page_url, site.host, refused.code, refused.reason, checks,
                  self._evidence(site))

    def _evidence(self, site: _Site) -> dict:
        terms = site.terms
        # `terms_read_at` only for terms that were READ: a reading that found
        # nothing is a verdict ("unclear") about no text, and a reviewer
        # deciding on it saw no terms to be bound to.
        return {"terms_url": terms.url if terms else "", "terms_text": terms.text if terms else "",
                "terms_sha256": terms.sha256 if terms else "",
                "terms_verdict": terms.verdict if terms else "",
                "terms_reason": terms.reason if terms else "",
                "terms_read_at": terms.read_at.isoformat() if terms and terms.text else "",
                "robots_sha256": site.robots.sha256 if site.robots else "",
                "page_url": site.page_url}

    # ---------------------------------------------------------- the flow

    def execute(self) -> None:
        try:
            self._flow()
        except _Halt:
            pass
        except Exception:
            log.exception("lookup %s failed", self.lookup_id)
            self.failed = True
            self.miss_all(self.pending, "fetch_failed",
                          "an internal error stopped the lookup; nothing was retried",
                          force=True)
            self.note("the lookup stopped on an internal error")
        finally:
            if self._fetcher is not None:
                self._fetcher.close()
        try:
            self._finish()
        except Exception:  # pragma: no cover - the database itself failed
            log.exception("lookup %s could not be recorded", self.lookup_id)
            self._mark_failed()

    def _flow(self) -> None:
        if not self.entity["legal_name"]:
            raise ValueError("a lookup needs the entity's legal name")

        # Step 3's gate, applied BEFORE step 1 when the analyst gave the
        # country: an uncleared country must not reach even the register, let
        # alone GLEIF (AC8). Nothing here builds a fetcher.
        iso = self.entity["country"]
        if iso and not self._country_gate(iso):
            return

        # Step 1: the register.
        entry = self._find_register()
        if entry is not None and entry["verdict"] != "not_entity":
            self._from_register(entry)
            return

        # Step 2: identify.
        self._identify()
        entry = self._find_register()
        if entry is not None and entry["verdict"] != "not_entity":
            self._from_register(entry)
            return

        # Step 3: route. The gate again, on the country GLEIF established.
        iso = self.entity["country"]
        if not iso:
            self._stop_at_gate(country_gate(None, self.demo))
            return
        if not self._country_gate(iso):
            return
        self._route_live()

    def _country_gate(self, iso: str) -> bool:
        with self.e.sessions() as db:
            row = db.get(Country, iso)
            gate = country_gate(row, self.demo, iso)
            if row is not None:
                self.country_row = {"iso2": row.iso2, "name": row.name, "group": row.group,
                                    "feed": row.feed, "feed_confirmed": bool(row.feed_confirmed),
                                    "cleared": bool(row.cleared),
                                    "effective_cleared": bool(row.cleared) or self.demo}
        self.gate = gate
        if not gate.ok:
            self._stop_at_gate(gate)
            return False
        if gate.clearance == "demo_default":
            self.note(f"{self.country_row['name']} is cleared by the demo default, not by a "
                      "recorded sign-off")
        return True

    def _stop_at_gate(self, gate: Gate) -> None:
        self.gate = gate
        self.stopped_at_gate = True
        self.miss_all(self.pending, gate.reason_code, gate.reason, force=True)
        self.note("stopped at the country gate before any request was sent"
                  if self._fetcher is None else
                  "stopped at the country gate after identification; no document was sought")

    def _identify(self) -> None:
        """Step 2. GLEIF's answer replaces the analyst's typing, because the
        proof test demands the EXACT legal name and GLEIF holds it.

        With no country typed, identification comes BEFORE the gate (spec §3:
        identify, then route), so it is the one request a lookup for an
        uncleared country can make. It is held to exactly one: the strongest
        identifier given, LEI before registration number before name. Asked
        everything, GLEIF was asked a number and then a name, two requests
        about an entity in a country nobody had cleared; a number it does not
        know now ends identification, and the gate stops on no country."""
        lei, regno, name = (self.entity["lei"], self.entity["registration_number"],
                            self.entity["legal_name"])
        if not self.entity["country"]:
            if lei:
                regno = name = None
            elif regno:
                name = None
        try:
            record = self.c.gleif(self.fetcher, lei=lei, legal_name=name,
                                  registration_number=regno, country=self.entity["country"])
        except Barrier as barrier:
            self._without_gleif(barrier)
            return
        except FetchError as error:
            self.note(f"GLEIF could not be asked ({error.kind}); carrying on with the name and "
                      "number the analyst gave")
            return
        if record is None:
            self.note("GLEIF holds no record that is certainly this entity; carrying on with "
                      "the name and number the analyst gave")
            return
        given = self.entity["country"]
        if given and record.country and record.country != given:
            self.note(f"GLEIF places the entity in {record.country}, not {given}; GLEIF's "
                      "country is used and gated")
        self.entity.update({
            "legal_name": record.legal_name, "lei": record.lei,
            "country": record.country or given,
            "registration_number": self.entity["registration_number"]
            or record.registration_number or None,
            "source": "gleif"})
        if record.other_names:
            self.entity["other_names"] = list(record.other_names)[:5]

    def _without_gleif(self, barrier: Barrier) -> None:
        """GLEIF IS IDENTIFICATION, NOT A GATE (ruling R5-6). A barrier from
        it, or its cool-down still running, makes the lookup go on without
        GLEIF, on the analyst's own name and identifiers, exactly as a GLEIF
        that could not be asked (a 500) always has. Halting here, one GLEIF 403
        and its day-long cool-down stopped every lookup that missed the
        register, in every country, while a 500 stopped none. The barrier is
        still GLEIF saying no, so it is still kept for a cool-down
        (`_barrier_rows`), and nothing is sent to GLEIF until it ends; the
        entity's own site is a different host, judged on its own."""
        carry_on = "carrying on with the name and number the analyst gave"
        if isinstance(barrier, _RememberedBarrier):
            record = barrier.record
            until = record.get("cool_until_dt")
            when = (f"it is sent nothing until {_minute(until)}" if until is not None
                    else "its review item is still open")
            what = record["kind"].replace("_", " ")
            self.note(f"GLEIF was not asked: {record['host'] or record['site_host']} put up a "
                      f"{what} barrier at {_minute(record.get('met_at_dt'))} (lookup "
                      f"{record['lookup_id']}) and {when}; {carry_on}")
            return
        self.gleif_barrier, self.gleif_barrier_at = barrier, _aware(self.c.now())
        self.note(f"GLEIF refused the request ({barrier.kind.replace('_', ' ')}): "
                  f"{barrier.detail or barrier}; {carry_on}")

    # ---------------------------------------------------------- register

    def _find_register(self) -> dict | None:
        keys = entity_keys(self.entity)
        if not keys:
            return None
        lei = self.entity.get("lei")
        iso = self.entity.get("country") or ""
        regno = normalise_identifier(self.entity.get("registration_number") or "")
        stock = normalise_identifier(self.entity.get("stock_code") or "")
        name = name_key(self.entity.get("legal_name") or "")[:300]
        by_name_alone = bool(iso and name and not (lei or regno or stock))
        with self.e.sessions() as db:
            clauses = [RegisterEntry.entity_key.in_(keys)]
            if lei:
                clauses.append(RegisterEntry.lei == lei)
            if iso and regno:
                clauses.append((RegisterEntry.country == iso) & (RegisterEntry.regno_key == regno))
            if iso and stock:
                clauses.append((RegisterEntry.country == iso) & (RegisterEntry.stock_key == stock))
            if by_name_alone:
                # AC5 whatever the analyst types: a second lookup giving only
                # the legal name and the country found nothing, searched and
                # identified again and re-queued the verified site. The
                # trade-off: a legal name is unique within its registry in the
                # jurisdictions in scope, but not always within a country (a
                # German name is unique per court register), and two entities
                # of one name would share one entry — so a name that matches
                # more than one entry is no match at all (below).
                clauses.append((RegisterEntry.country == iso) & (RegisterEntry.name_key == name))
            rows = db.scalars(select(RegisterEntry).where(or_(*clauses))).all()
            rows = [r for r in rows if self._same_entity(r)]
            if by_name_alone and len({r.id for r in rows}) > 1:
                rows = []
            for row in rows:
                for host in row.not_entity_hosts or []:
                    self.excluded_sites.add(C.registrable_domain(host))
                if "not_entity" in (row.verdict, row.site_verdict) and row.site_host:
                    self.excluded_sites.add(C.registrable_domain(row.site_host))
            if not rows:
                return None
            best = sorted(rows, key=lambda r: (keys.index(r.entity_key)
                                               if r.entity_key in keys else len(keys)))[0]
            return _entry_snapshot(best)

    def _same_entity(self, row: RegisterEntry) -> bool:
        """Two records sharing one identifier, with no other identifier that
        disagrees. A name key alone never overrides a different number."""
        mine = self.entity
        if mine.get("lei") and row.lei and mine["lei"] != row.lei:
            return False
        for field_name, key in (("registration_number", row.regno_key),
                                ("stock_code", row.stock_key)):
            value = normalise_identifier(mine.get(field_name) or "")
            if value and key and value != key:
                return False
        return True

    def _from_register(self, entry: dict) -> None:
        """Step 1 -> step 6: the saved verdict, no new finding and no new
        checking (AC5) — no GLEIF call, no market lookup, no proof test."""
        self.register_entry = entry
        self.entity.update({"legal_name": entry["legal_name"] or self.entity["legal_name"],
                            "lei": entry["lei"] or self.entity["lei"],
                            "country": entry["country"] or self.entity["country"],
                            "registration_number": entry["registration_number"]
                            or self.entity["registration_number"],
                            "stock_code": entry["stock_code"] or self.entity["stock_code"],
                            "source": "register"})
        self.route = "register"
        self.note(f"found in the link register ({entry['entity_key']}); verdict "
                  f"{entry['verdict']}, confirmed {entry['confirmed_at'] or 'never'}")
        # The register knows the country, so it is gated here before anything
        # is sent: a register hit is not a way round AC8.
        if not self._country_gate(entry["country"]):
            return
        if entry["verdict"] == "manual" and entry.get("verdict_source") == "reviewer":
            self.miss_all(self.pending, "reviewer_manual",
                          "a reviewer decided this entity's documents are fetched by hand",
                          force=True)
            return
        # In a feed country the feed is the only route for the kinds it
        # carries (§7), whatever the register holds. Keyed on the verdict
        # alone, an entry written for a kind the feed does not carry
        # (amendment B) — or a reviewer's "allowed" on the entity's site —
        # fetched the feed's own kinds from the company site and never asked
        # the feed.
        if (entry["verdict"] == "feed" and entry["feed"]) or self.gate.route == "feed":
            self._via_feed()
        # A kind the feed carries and could not supply already has its reason
        # and is an analyst's; only the kinds no feed carries go on (AC1).
        remaining = [k for k in self.pending if k not in self.miss_by_kind]
        if not remaining:
            return
        site_verdict = entry.get("site_verdict")
        # "manual" from the AUTOMATED checks is the tool's own last reading of
        # the site's terms (they forbade robots), not a person's decision: the
        # site is visited as §8 says, and fails on that reading until the
        # re-read rule finds terms that permit it.
        automated_manual = site_verdict == "manual" and \
            entry.get("site_verdict_source") != "reviewer"
        if (site_verdict == "allowed" or automated_manual) and entry.get("site_url"):
            self._saved_site(entry, remaining)
        elif site_verdict == "manual":
            self.miss_all(remaining, "reviewer_manual",
                          f"a reviewer decided documents on {entry.get('site_host')} are "
                          "fetched by hand", force=True)
        elif entry["verdict"] == "feed":
            # A feed entity whose remaining kinds have no saved site: amendment
            # B's company-site route for those kinds alone, as on a first
            # lookup. Nothing saved is being re-checked; there is nothing saved.
            self.note("the register holds no verified site for the kinds the feed does not "
                      "carry, so those are looked for as on a first lookup")
            self._company_site(remaining)

    # ---------------------------------------------------------- live route

    def _route_live(self) -> None:
        if self.gate.route == "feed":
            self.route = "feed"
            self._via_feed()
            if self.pending:
                # Amendment B: a kind the feed does not carry goes to the
                # company-site route, for that kind alone. A kind the feed
                # carries and could not supply does NOT: it is an analyst's, so
                # a feed-country lookup for the feed's own kinds never runs a
                # market lookup (AC1).
                self._company_site([k for k in self.pending
                                    if k not in self.miss_by_kind])
            return
        self.route = "company_site"
        self._company_site(list(self.pending))

    def _via_feed(self) -> None:
        row = self.country_row or {}
        name = row.get("feed") or (self.register_entry or {}).get("feed")
        try:
            feed = self.c.feed_for(name)
        except FeedUnavailable as exc:
            self.miss_all(self.pending, "feed_unavailable", exc.reason)
            return
        carried = [k for k in self.pending if k in feed.carries]
        if not carried:
            return
        if not feed.confirmed or not row.get("feed_confirmed"):
            self.miss_all(carried, "feed_unavailable",
                          f"the {name} feed is a candidate, not a confirmed feed (spec §10), "
                          "so nothing is fetched from it")
            return
        entity = {k: self.entity.get(k) for k in ("legal_name", "lei", "country",
                                                  "registration_number", "stock_code")}
        unavailable = ""
        barrier = None
        try:
            documents = feed.fetch(self.fetcher, entity, carried)
        except Barrier as met:
            # What the feed delivered before the barrier was fetched under its
            # policy, and is confirmed and filed; nothing more is asked.
            documents, barrier = list(getattr(met, "documents", None) or []), met
        except FeedUnavailable as exc:
            documents, unavailable = list(exc.documents), exc.reason
        if documents:
            self.feed_verified = feed.name
        covered: set[str] = set()
        for document in documents:
            kinds = [k for k in document.kinds if k in carried]
            covered.update(kinds)
            download = _Download(
                url=document.url, final_url=document.final_url or document.url,
                content=document.content, content_type=document.content_type,
                filename=document.filename, route="feed", fetched_at=_aware(utcnow()),
                feed=feed.name, policy_text=feed.policy, page_count=document.page_count,
                checks=self._feed_checks(feed))
            self.downloads.append(download)
            self._confirm(download, kinds)
        if barrier is not None:
            raise self.halt(barrier)
        for kind in carried:
            if unavailable and kind not in covered:
                self.miss(kind, "feed_unavailable", unavailable)
            elif not documents and not unavailable:
                self.miss(kind, "feed_not_found",
                          f"the {feed.name} feed holds no filing for this entity")
            elif kind not in covered:
                self.miss(kind, "feed_missing_document",
                          f"the {feed.name} feed holds this entity but no filing of this kind")
        if unavailable:
            self.note(f"the {feed.name} feed could not be used: {unavailable}")

    @staticmethod
    def _feed_checks(feed) -> dict:
        # The four checks are the company-site gate (§4). An official feed is
        # the regulator's own service built for software (§2), and its
        # documented policy — in the receipt's policy_text — is the permission.
        return {
            "bots_permitted": _check(True, "an official feed built for software; its documented "
                                           "access policy permits automated access"),
            "investor_section_open": _check(True, "an API published for automated access, "
                                                  "governed by that policy rather than a "
                                                  "robots file"),
            "own_site": _check(True, f"the {feed.name} feed itself: the route spec §7 sets for "
                                     "this country, not a company site"),
            "no_barrier": _check(True, "no login, human check or block was met"),
        }

    # ---------------------------------------------------------- company site

    def _company_site(self, kinds: list[str]) -> None:
        """Steps 4 and 5 for each kind: find candidate links, then prove and
        gate the site they are on. The market lookup is only reached through
        the country gate above, so it only ever runs where the group permits
        fetching and the country is cleared (AC4)."""
        identifier = (self.entity.get("registration_number")
                      or self.entity.get("stock_code") or "")
        for kind in kinds:
            if kind not in self.pending:
                continue
            try:
                found = self.c.market_lookup(self.fetcher, legal_name=self.entity["legal_name"],
                                             identifier=identifier, kind=kind,
                                             country=self.entity.get("country") or "")
            except LookupUnavailable as exc:
                # Configuration or the vendor, not this kind: the same answer
                # for every kind left, and no point asking again per kind.
                self.miss_all([k for k in kinds if k in self.pending], "lookup_unavailable",
                              exc.reason)
                return
            except Barrier as barrier:
                # The search vendor declined (a bad key, a spent plan, a rate
                # limit), not the company's site, so the kinds read as "could
                # not search" rather than as a site's block. It is still a
                # barrier, and the entity still stops on it — and the vendor
                # opens no review item, so it is kept for a cool-down
                # (`_barrier_rows`): not kept, every lookup asked it again.
                if isinstance(barrier, _RememberedBarrier):
                    reason = self._remembered_reason(barrier.record)
                    self.miss_all(self.pending, "lookup_unavailable",
                                  f"the search vendor is not asked: {reason}", force=True)
                    self.note(f"the market lookup was not sent: {barrier.detail}")
                    raise _Halt() from None
                self.vendor_barrier, self.vendor_barrier_at = barrier, _aware(self.c.now())
                self.miss_all(self.pending, "lookup_unavailable",
                              f"the search vendor refused the request ({barrier.kind}): "
                              f"{barrier.detail}", force=True)
                self.note(f"the market lookup was refused: {barrier}")
                raise _Halt() from None
            self.candidates[kind] = [c.url for c in found]
            if not found:
                self.miss(kind, "no_candidate", "the market lookup found no candidate link")
                continue
            self._kind_from_candidates(kind, found)

    def _kind_from_candidates(self, kind: str, found: list[Candidate]) -> None:
        sites: "OrderedDict[str, list[Candidate]]" = OrderedDict()
        elsewhere: list[str] = []
        for candidate in found:
            reason = C.not_own_site_host(candidate.host)
            if reason:
                elsewhere.append(reason)
                continue
            key = C.registrable_domain(candidate.host)
            if key in self.excluded_sites:
                continue
            sites.setdefault(key, []).append(candidate)
        if not sites:
            if elsewhere:
                self.miss(kind, "not_own_site", "every candidate is on a host that is not the "
                          f"company's own site: {elsewhere[0]}")
            else:
                self.miss(kind, "no_candidate", "no candidate link is on a site that could be "
                          "the entity's own")
            return
        for key, on_site in list(sites.items())[:MAX_SITES_PER_KIND]:
            site = self._verify_site(key, on_site)
            if site.skipped:
                # Another company's "no", and nothing shows the site is this
                # entity's: the next candidate is tried, and the site is named
                # nowhere as this entity's own. The reason is the generic "no
                # candidate", so whatever the next site says replaces it, and
                # it is the kind's reason only if no site is usable at all.
                self.miss(kind, "no_candidate", site.reason)
                continue
            self.site_for_kind.setdefault(kind, site.page_url)
            if not site.ok:
                self.miss(kind, site.reason_code, site.reason)
                if site.proven or site.reason_code == "reviewer_manual":
                    # The entity's OWN site said no. Another domain that also
                    # passes proof is the same company saying the same thing.
                    return
                continue
            self.site_for_kind[kind] = site.page_url
            if self._from_site(kind, site, on_site):
                return

    def _site_memory(self, key: str) -> dict | None:
        """The register's latest word on this site, whichever entity it was
        recorded for. A reviewer's verdict is about a SITE, and spec §6 layer 2
        says every later lookup of an entity on it reuses it."""
        with self.e.sessions() as db:
            rows = db.scalars(select(RegisterEntry).where(
                RegisterEntry.site_host.like(f"%{key}"),
                RegisterEntry.site_verdict.in_(("allowed", "manual")))
                .order_by(RegisterEntry.updated_at.desc())).all()
            for row in rows:
                if C.registrable_domain(row.site_host or "") == key:
                    return _entry_snapshot(row)
        return None

    def _verify_site(self, key: str, on_site: list[Candidate]) -> _Site:
        """Step 5 for one site, once per lookup: robots for the page, the page,
        the proof test, then the terms. Ordered so that a site that refuses
        machines is asked as little as possible: robots.txt before the page,
        the page (which the proof needs anyway) before its terms, and no page
        at all when a "no" the site gave this entity still stands
        (`_held_reading`)."""
        if key in self.sites:
            return self.sites[key]
        first = on_site[0]
        # The page the proof is read on: a candidate that is no document file.
        # A download-shaped one is asked for as a listing (`get`), and is the
        # page only when the site has no ordinary page among the candidates:
        # an investor page at /investors/downloads/ proves the entity as well
        # as any, while an address such as /static-files/0a1b2c3d hands out the
        # report itself. That fetch is made before the site's four checks are
        # answered, so it WITHHOLDS a file (`_proof_page`): the report's body
        # is not read then, and is requested only after the checks pass. Kept
        # instead, the report was downloaded before its site's terms were read,
        # from a site whose terms forbid automated access (closing review,
        # round six, N2; §4: the checks pass "before any automated download").
        pages = [c for c in on_site if not c.is_pdf and not _has_document_extension(c.url)]
        page_candidate = next((c for c in pages if not _download_shaped(c.url)), None) or \
            next(iter(pages), None)
        if page_candidate is not None:
            page_url = page_candidate.url
        else:
            parts = urlsplit(first.url)
            page_url = f"{parts.scheme}://{parts.netloc}/"
        site = _Site(key=key, host=_host(page_url) or first.host, page_url=page_url,
                     allowed={key})
        self.sites[key] = site
        memory = self._site_memory(key)
        site.memory = memory
        if memory:
            site.allowed |= set(memory.get("allowed_hosts") or [])
            if memory.get("site_verdict") == "manual" and \
                    memory.get("site_verdict_source") == "reviewer":
                return site.fail("reviewer_manual", f"a reviewer decided documents on {site.host} "
                                 "are fetched by hand")

        allowed = self.robots_permit(page_url, site)
        site.robots = self.robots[robots_url(page_url)]
        if allowed is not True:
            return self._robots_failed(site, page_url, allowed)
        site.checks["investor_section_open"] = _check(True, f"robots.txt allows {page_url}")

        # A "no" this entity's site has already given, still standing under
        # §8's re-read rule, settles check 1 here, before the page is asked
        # for. A site whose terms said no on the FIRST visit is never
        # verified, so it has no register entry and the register visit's early
        # return (`_saved_site`) never reached it: every later lookup sent
        # robots.txt, the page and the terms page again, while the open review
        # item held that very reading. A prohibition settles it for every
        # entity on the site, whichever entity's item holds it: a group's
        # subsidiary was sent the page and the terms again to hear the
        # parent's no.
        held = self._held_reading(site, memory)
        if held is not None and not self._clears_check_1(held[0], memory):
            terms, mine = held
            read_on = terms.read_at.date().isoformat()
            if mine:
                # The reading was made after the page proved this entity (the
                # terms are read only then), so the site is the entity's own
                # and its "no" ends the kind, as it did then: a lookalike
                # further down the search is not visited in its place.
                site.proven = True
                site.checks["own_site"] = _check(True, f"{site.host}, whose page proved the "
                                                       f"entity when its terms were read on "
                                                       f"{read_on}")
                self._terms_check(site, memory, terms)
                return site
            # Another entity's reading of the site's prohibition (fix list
            # T6). The page was not read, so nothing says the site is THIS
            # entity's: it is skipped, sent nothing beyond robots.txt, and the
            # kind goes on to its next candidate. Ending the kind here, a
            # company whose search listed another company's forbidding site
            # first never had its own site asked, and its analyst was told
            # "the terms forbid robots" of a site that was not its own. No
            # item is opened either: the other entity's item asks the question.
            site.skipped = True
            site.fail("no_candidate",
                      f"no candidate site could be used: {site.host} was not asked for its page, "
                      f"because its terms, read on {read_on} for another entity on that site, "
                      "forbid automated access and nothing shows it is this entity's own site")
            self.note(f"{site.host} skipped: its terms, read on {read_on} for another entity on "
                      "the site, forbid automated access")
            return site

        page = self._proof_page(site, page_url)
        if page is None:
            return site
        parts = urlsplit(page_url)
        root = f"{parts.scheme}://{parts.netloc}/"
        if not is_page(page) and page_url != root:
            # The address handed out a file, not a page. Its body was withheld,
            # so nothing of the report has arrived; the document step asks for
            # it again once the four checks have passed, and the proof is read
            # on the site's root.
            allowed = self.robots_permit(root, site)
            if allowed is not True:
                return self._robots_failed(site, root, allowed)
            site.page_url = root
            site.checks["investor_section_open"] = _check(True, f"robots.txt allows {root}")
            page = self._proof_page(site, root)
            if page is None:
                return site
            page_url = root
        if not is_page(page):
            site.fail("proof_failed", f"{site.host} answered its page with a file, so no page "
                                      "could be read to prove the entity")
            self.flag(page_url, site.host, "proof_failed", site.reason, site.checks,
                      self._evidence(site))
            return site
        site.page = page
        site.page_html = page.text
        text = html_to_text(page.text) if "html" in page.content_type or "xml" in \
            page.content_type else page.text
        proof = page_proves_entity(text, legal_name=self.entity["legal_name"],
                                   identifiers=identifiers(self.entity))
        site.checks["proof"] = _check(proof.ok, proof.reason)
        if not proof.ok:
            site.fail("proof_failed", f"{site.host} does not prove it is the entity's own site: "
                                      f"{proof.reason}")
            self.flag(page_url, site.host, "proof_failed", site.reason, site.checks,
                      self._evidence(site))
            return site
        site.proven = True
        site.checks["own_site"] = _check(True, f"{site.host} is not an exchange, regulator, "
                                               "registry or aggregator host, and its page "
                                               "proves the entity")
        if not self._terms_check(site, memory):
            return site
        site.checks["no_barrier"] = _check(True, "no login, human check or block was met")
        site.ok = True
        if self.verified_site is None:
            self.verified_site = site
        self.note(f"{site.host} proved the entity and passed the four checks")
        return site

    def _proof_page(self, site: _Site, page_url: str) -> Fetched | None:
        """The page the proof is read on, or None with the site failed (and
        flagged where §4 says the tool cannot tell). A file answering it is
        withheld, not read: this is the one request made before the site's
        four checks are answered (N2)."""
        try:
            # a page, so a signup form's captcha on it is a form, not a gate
            # (`get`); at a download-shaped address, a listing
            return self.get(page_url, site, expect="page", withhold_files=True)
        except _HopRefused as refused:
            self._hop_refused(site, refused, fail=True)
            return None
        except FetchError as error:
            site.fail("fetch_failed", f"the site's page could not be fetched: {error}")
            if error.kind in ("server_error", "network"):
                # §4: "or the tool cannot tell" — the site is flagged. A page
                # that is not there (404) says nothing about the site; one that
                # could not be read leaves its four checks unanswered.
                self.flag(page_url, site.host, "fetch_failed", site.reason, site.checks,
                          self._evidence(site))
            return None

    def _robots_failed(self, site: _Site, url: str, allowed: bool | None) -> _Site:
        result = self.robots.get(robots_url(url))
        status = result.status if result else "unread"
        if allowed is False:
            site.checks["investor_section_open"] = _check(False, f"robots.txt disallows {url}")
            site.fail("robots_disallowed", f"{site.host}'s robots.txt places {url} off-limits to "
                                           "automated tools")
        else:
            site.checks["investor_section_open"] = _check(None, f"robots.txt could not be read "
                                                                f"({status})")
            site.fail("robots_unavailable", f"{site.host}'s robots.txt could not be read "
                                            f"({status}); unknown is a fail (§4)")
        self.flag(site.page_url, site.host, site.reason_code, site.reason, site.checks,
                  self._evidence(site))
        return site

    def _terms_check(self, site: _Site, memory: dict | None,
                     terms: _Terms | None = None) -> bool:
        """Check 1. A reviewer's "allowed" satisfies it, but only for the
        terms the reviewer saw: a reviewer cleared what they read, not
        whatever the site writes next — and not terms nobody read, whose hash
        is None (an earlier build stored ""; that covers nothing either).

        Never a reading that FORBIDS robots. A reviewer may settle what the
        tool could not read with confidence; over a prohibition, "allowed"
        would lower the permission bar, which §6 forbids. So a forbidden
        reading falls back and opens a review item whatever the register says.

        `terms` is a reading already in hand (a reused one: a register visit's,
        or the one `_held_reading` found); otherwise the site's terms are found
        as §8 says (`_terms_for`)."""
        terms = terms or self._terms_for(site, memory)
        site.terms = terms
        if terms.reused:
            # Said where the reading is used, not where it was looked up: a
            # stored reading the page no longer links is looked up and then
            # not used (`_terms_for`), and the note would say it was.
            self.note(f"terms of {site.host} reused from the reading of "
                      f"{terms.read_at.date().isoformat()} (re-read every "
                      f"{self.s.retrieval_terms_reread_days} days, when robots.txt changes, or "
                      "when the page links other terms)")
        if terms.verdict == PERMITTED:
            site.checks["bots_permitted"] = _check(True, terms.reason)
            return True
        if self._clears_check_1(terms, memory):
            site.checks["bots_permitted"] = _check(
                True, f"a reviewer allowed {site.host} on these terms ({terms.reason})")
            return True
        code = "terms_forbidden" if terms.verdict == FORBIDDEN else "terms_unclear"
        site.checks["bots_permitted"] = _check(False if terms.verdict == FORBIDDEN else None,
                                               terms.reason)
        site.fail(code, f"{site.host}: {terms.reason}")
        self.flag(site.page_url, site.host, code, site.reason, site.checks, self._evidence(site))
        return False

    @staticmethod
    def _clears_check_1(terms: _Terms, memory: dict | None) -> bool:
        """Whether `terms` pass check 1: they permit robots, or a reviewer
        allowed the site on exactly these terms — never over a prohibition."""
        if terms.verdict == PERMITTED:
            return True
        approved = (memory or {}).get("reviewer_terms_sha256")
        return bool(memory and memory.get("site_verdict") == "allowed"
                    and memory.get("site_verdict_source") == "reviewer"
                    and terms.verdict != FORBIDDEN
                    and approved and approved == terms.sha256)

    def _held_reading(self, site: _Site, memory: dict | None) -> tuple[_Terms, bool] | None:
        """The newest reading of this site's terms that answers for this
        entity and that §8 says still stands (`_reused_terms`), with whether it
        was made for THIS entity; or None.

        Held by the register's word on the site (`memory`) and by the open
        review items on it: a site whose terms said no on the first visit is
        never verified, and its item is the only record of the reading. Whose
        reading answers:

          this entity's, whatever it says. It was made after the page proved
            this entity, so the site is known to be the entity's own.
          another entity's only when it FORBIDS robots. A prohibition is the
            site's, whoever was being looked up (a group's companies share
            one site), and no verdict lifts it, so asking the page and the
            terms again on another entity's behalf only hears the same no.
            "Unclear" is settled item by item by a reviewer, and the other
            entity's own first visit reads the page and the proof as before.

        The newest reading of all comes first: one that permits robots means
        an older no, anybody's, is past."""
        keys = set(entity_keys(self.entity))
        readings: list[tuple[dict, bool]] = []
        if memory:
            readings.append((memory, memory.get("entity_key") in keys
                             or _same_identified(self.entity, memory)))
        with self.e.sessions() as db:
            items = db.scalars(select(ReviewItem).where(
                ReviewItem.status == "open", ReviewItem.site_host.like(f"%{site.key}"))).all()
            for item in items:
                if C.registrable_domain(item.site_host or "") != site.key:
                    continue
                evidence = dict(item.evidence or {})
                # This entity's item when it shares an identifier with this
                # lookup, whichever key it was filed under: an entity looked up
                # once with its LEI and again without it (GLEIF in a cool-down)
                # had its OWN site's "no" taken for another company's, the site
                # skipped, and a second site's copy of its report filed
                # (closing review, round six, N3).
                readings.append(({**evidence, "terms_read_at_dt": _aware(_parse_iso(
                    evidence.get("terms_read_at")))},
                    item.entity_key in keys or _same_identified(self.entity, item.entity or {})))
        readings = [(r, mine) for r, mine in readings if r.get("terms_read_at_dt") is not None]
        if not readings:
            return None
        newest, _mine = max(readings, key=lambda rm: rm[0]["terms_read_at_dt"])
        if newest.get("terms_verdict") == PERMITTED:
            return None             # a later reading said yes: the older "no" is past
        answering = [(r, mine) for r, mine in readings
                     if mine or r.get("terms_verdict") == FORBIDDEN]
        if not answering:
            return None
        held, mine = max(answering, key=lambda rm: rm[0]["terms_read_at_dt"])
        terms = self._reused_terms(site, held)
        return (terms, mine) if terms is not None else None

    def _reused_terms(self, site: _Site, memory: dict | None) -> _Terms | None:
        """The stored reading, when spec §8 says it still stands: inside
        retrieval_terms_reread_days, and robots.txt (read on this visit, so
        `site.robots` must be set) unchanged — a changed robots.txt is taken to
        show the site has changed. None when the terms must be read again."""
        read_at = memory.get("terms_read_at_dt") if memory else None
        window = timedelta(days=int(self.s.retrieval_terms_reread_days))
        robots_same = bool(memory and site.robots
                           and (memory.get("robots_sha256") or "") == site.robots.sha256)
        # Only a reading of actual text is reused. An earlier build stored "no
        # terms could be read" as a reading, and every visit for a year reused
        # it without asking the site again.
        if not (memory and memory.get("terms_verdict") and memory.get("terms_text") and read_at
                and self.now - read_at < window and robots_same):
            return None
        return _Terms(url=memory.get("terms_url") or "", text=memory.get("terms_text") or "",
                      sha256=memory.get("terms_sha256") or "", verdict=memory["terms_verdict"],
                      reason=memory.get("terms_reason") or "the terms as last read",
                      read_at=read_at, reused=True)

    def _terms_for(self, site: _Site, memory: dict | None) -> _Terms:
        """`_terms_reading`, and the reading that STANDS recorded for the
        items it may close (`_close_withdrawn_prohibitions`). Every fresh read
        was recorded once, including one the stricter reading overruled: an
        item on an old terms page that permits again was closed "the terms now
        permit" on a lookup whose standing reading was unclear (closing review,
        round six, N5)."""
        standing = self._terms_reading(site, memory)
        fresh = self.fresh_terms.get(standing.url) if standing.url else None
        if fresh is not None and fresh.sha256 == standing.sha256 \
                and fresh.verdict == standing.verdict:
            self.terms_read[standing.url] = standing
            self.standing_terms[_bare_host(_wire_host(site.host))] = standing
        return standing

    def _terms_reading(self, site: _Site, memory: dict | None) -> _Terms:
        """The terms a download on `site` rests on: THE TERMS ITS VISITED PAGE
        ITSELF LINKS (fix list T1), re-read only when spec §8 says to.

        The page's own best terms link is read first. Unclear means no (§4):
        when that link cannot be read — an error, or robots.txt shuts it — the
        terms are unclear, and no lower link and no remembered address is read
        in their place (G3). Going on, a site whose real terms forbid robots
        and answered 500 that day had its "Legal disclaimer" read as the
        terms, found permissive, and its report downloaded. A lower link is
        read only when the better one was fetched and turned out empty.

        The address this HOST's terms were last read at (`memory`) is read as
        the terms only when the page links none. When the page links others,
        it is read as well and the stricter reading stands (forbidden >
        unclear > permitted); an old address that no longer answers is stale
        and does not count. Read first and kept when it answered, as it was, a
        site that moved its terms to a page that forbids robots was read
        through its old page, which still permitted, and its report filed
        (round-five t7c).

        Never another host's. The register's word on a site is about its
        registrable domain, and a group's hosts keep terms of their own:
        ir.<group>, visited after www.<group> was verified for another
        company, was read through www's remembered terms URL — or, its
        robots.txt alike, had www's reading reused for it — and its report was
        filed under terms that were not its own (t7, t7b). A host's terms are
        what its own page links; a terms page the PAGE links on another host
        of the site is that page's terms, and is read as such.

        A stored reading is reused (`_reused_terms`) only when it is this
        host's and of the terms the page links: a page that now links other
        terms is a site that has changed, as a changed robots.txt is."""
        here = self._remembered_here(site, memory)
        own = self._own_terms_links(site)
        reused = self._reused_terms(site, memory) if here else None
        if reused is not None and (not own or own[0] == reused.url):
            return reused
        # The terms addresses earlier readings recorded for THIS host: the
        # register's, and those its open "terms forbid" items rest on. A site
        # whose terms forbade robots on its FIRST visit was never verified, so
        # it has no register entry, and the forbidding page was never read
        # again: a site that moved to permitting terms at a new address and
        # dropped the old page left its item open with no verdict that could
        # clear it (closing review, round six, N6), and a site that moved but
        # kept the old forbidding page up would have been read through its new
        # page alone. Each is read beside the page's own link; the stricter
        # reading stands, and one that is gone is stale.
        recorded = ([str(memory.get("terms_url"))] if here and memory.get("terms_url") else [])
        for url in self._open_item_terms_urls(site):
            if url not in recorded:
                recorded.append(url)
        remembered = recorded[0] if recorded else ""
        if not own:
            if not remembered:
                return self._unread("no terms of use could be found on the site")
            got = self._read_terms(site, remembered)
            if isinstance(got, _Terms):
                return got
            return self._unread(f"the page links no terms of use, and those last read for "
                                f"{site.host} could not be read: {got.reason}")
        page_terms = None
        for link in own[:2]:
            got = self._read_terms(site, link)
            if isinstance(got, _Terms):
                page_terms = got
                break
            if not got.empty:
                return self._unread(got.reason)
        if page_terms is None:
            return self._unread("no terms of use could be found on the site")
        standing = page_terms
        for earlier in recorded:
            if earlier == page_terms.url or standing.verdict == FORBIDDEN:
                continue        # nothing read could be stricter than forbidden
            older = self._read_terms(site, earlier)
            if isinstance(older, _Unread):
                if older.gone or older.empty:
                    continue    # stale: the site has taken those terms down
                # An error or a robots.txt that shuts them is not "gone": those
                # terms may still be in force, and stricter than the page's
                # (§4, unclear means no). Counted as stale, a site whose old,
                # forbidding terms answered 503 that day was read through its
                # new page alone (closing review, round six, N4).
                return self._unread(
                    f"the terms the page links ({page_terms.url}) read {page_terms.verdict}, "
                    f"but those last read for {site.host} at {earlier}, which may still be in "
                    f"force, could not be read: {older.reason}")
            if _STRICTNESS[older.verdict] > _STRICTNESS[standing.verdict]:
                standing = replace(older, reason=(
                    f"{older.reason} — read at {older.url}, where {site.host}'s terms were last "
                    "read, which the page no longer links but which still answers; the terms "
                    f"the page links ({page_terms.url}) read {page_terms.verdict}, and the "
                    "stricter reading stands"))
        return standing

    def _open_item_terms_urls(self, site: _Site) -> list[str]:
        """The terms addresses open "terms forbid" items on THIS host rest on,
        newest first. www.<site> and <site> are one host here (N7)."""
        here = _bare_host(_wire_host(site.host))
        with self.e.sessions() as db:
            items = db.scalars(select(ReviewItem).where(
                ReviewItem.status == "open", ReviewItem.reason_code == "terms_forbidden",
                ReviewItem.site_host.like(f"%{site.key}"))).all()
            found = [(item.created_at, str((item.evidence or {}).get("terms_url") or ""))
                     for item in items
                     if _bare_host(_wire_host(item.site_host or "")) == here]
        urls: list[str] = []
        oldest = datetime.min.replace(tzinfo=timezone.utc)
        for _when, url in sorted(found, key=lambda pair: _aware(pair[0]) or oldest,
                                 reverse=True):
            if url and url not in urls:
                urls.append(url)
        return urls

    def _own_terms_links(self, site: _Site) -> list[str]:
        """The terms links the visited page carries, best first, on the site's
        own domain or a host allowed for it. None before the page is read."""
        if site.page is None:
            return []
        return [u for u in find_terms_links(site.page_html, site.page.final_url or site.page_url)
                if C.registrable_domain(_host(u)) in site.allowed]

    @staticmethod
    def _remembered_here(site: _Site, memory: dict | None) -> bool:
        """Whether `memory`'s terms were read for THIS host's page. The
        register's word on a site may be another host's of the same domain
        (`_site_memory`), whose terms are not this host's."""
        memory = memory or {}
        host = memory.get("site_host") or _host(memory.get("site_url") or "")
        # www.<site> and <site> are one host here, as they are one site for
        # the barrier memory (D2): kept apart, an entity found on www had no
        # terms where the bare domain's were read, and fell back unclear
        # (closing review, round six, N7). ir.<site> stays its own host.
        return bool(host) and _bare_host(_wire_host(host)) == _bare_host(_wire_host(site.host))

    def _unread(self, reason: str) -> _Terms:
        return _Terms(url="", text="", sha256="", verdict=UNCLEAR,
                      reason=f"{reason}; unclear means no (§4)", read_at=self.now)

    def _read_terms(self, site: _Site, link: str) -> _Terms | _Unread:
        """One terms link, read; or why it could not be. Every reading is kept
        by its URL (`terms_read`), which is what an open item closes on."""
        if self.robots_permit(link, site) is not True:
            return _Unread(f"robots.txt places the terms of use ({link}) off-limits, so they "
                           "could not be read")
        try:
            # the terms are a page the tool reads, whatever form it carries
            fetched = self.get(link, site, expect="page")
        except FetchError as error:
            if error.kind == "not_found":
                self.terms_gone.add(link)
            return _Unread(f"the terms of use could not be fetched ({error})",
                           gone=error.kind == "not_found")
        text = html_to_text(fetched.text) if "html" in fetched.content_type else fetched.text
        if not text.strip():
            return _Unread(f"the terms of use at {link} are empty", empty=True)
        reading = self._reading(text, site.host)
        self.read_afresh.add(site.host)
        terms = _Terms(url=link, text=text, sha256=_text_sha(text), verdict=reading.verdict,
                       reason=reading.reason, read_at=self.now)
        self.fresh_terms[link] = terms
        return terms

    def _reading(self, text: str, site: str):
        det = read_terms_deterministic(text)
        model = None
        # The model can only lift a SOFT unclear or make a reading stricter,
        # so it is not asked about a hard reading or a prohibition: nothing it
        # says could change either (terms.combine).
        if (self.s.retrieval_use_terms_model and not det.hard and det.verdict != FORBIDDEN
                and len(text) <= MODEL_TEXT_LIMIT):
            model = model_reading(self.c.terms_model(text, site))
        return combine(det, model, floor=float(self.s.retrieval_terms_model_floor))

    def _from_site(self, kind: str, site: _Site, on_site: list[Candidate]) -> bool:
        """Step 6 on a site the gate cleared: the documents the search found
        there, then the documents its page links to, then a listing's.

        A download-shaped address the search found (fix list T4) is tried
        among the documents, asked for as a listing (`_try_document`): the file
        it hands out is the document, and a page it answers with is a listing
        whose document links join the kind's list. It may also be the kind's
        listing below; the one fetch serves both (`listings`). A page this
        lookup has already read — the proof page at /investors/downloads/ —
        is neither: its links are among the page's own."""
        urls: list[tuple[str, str]] = [
            (c.url, "") for c in on_site
            if (c.is_pdf or _is_document_url(c.url)) and _page_key(c.url) not in self.read_as_page]
        urls += [(u, site.page_url) for u in document_links(
            site.page_html, site.page.final_url if site.page else site.page_url, kind)]
        listing = next((c for c in on_site if not c.is_pdf and not _has_document_extension(c.url)
                        and c.url != site.page_url
                        and _page_key(c.url) not in self.read_as_page), None)
        if listing is not None and len(urls) < MAX_DOCUMENTS_PER_KIND:
            urls += self._links_from_page(kind, site, listing.url)
        return self._try_documents(kind, site, urls)

    def _links_from_page(self, kind: str, site: _Site, url: str) -> list[tuple[str, str]]:
        if C.registrable_domain(_host(url)) not in site.allowed:
            return []
        if self.robots_permit(url, site) is not True:
            return []
        if url not in self.listings:
            # Fetched once per lookup, whichever kind asks first: the links for
            # every kind are on the one page, and a page that failed for one
            # kind would fail for the next — five kinds were five requests to
            # a listing that answered 503 to the first.
            try:
                # a listing is a page read for its links (`get`)
                self.listings[url] = self.get(url, site, expect="page")
            except _HopRefused as refused:
                self._hop_refused(site, refused)
                self.listings[url] = refused
            except FetchError as error:
                self.listings[url] = error
        page = self.listings[url]
        # Not the document: the listing led back to a page this lookup read,
        # whose links are already among the kind's candidates. Nothing missed.
        if isinstance(page, _HopRefused) and not isinstance(page, _NotTheDocument):
            self.miss(kind, page.code, page.reason)
        if isinstance(page, FetchError) or not is_page(page):
            # A file is no listing; at a download-shaped address it is the
            # document, which `_try_document` takes from this same fetch.
            return []
        return [(u, url) for u in document_links(page.text, page.final_url, kind)]

    def _try_documents(self, kind: str, site: _Site, urls: list[tuple[str, str]]) -> bool:
        # A queue, not a list: a download-shaped address that answers with a
        # listing adds that listing's document links behind the rest. Each
        # request counts, the listing's own too, so the bound on what one kind
        # may cost the site holds.
        queue = list(urls)
        seen: set[str] = set()
        tried = index = 0
        while index < len(queue):
            url, page = queue[index]
            index += 1
            if url in seen or tried >= MAX_DOCUMENTS_PER_KIND:
                continue
            seen.add(url)
            tried += 1
            if self._try_document(kind, site, url, page, more=queue):
                return True
        if kind in self.pending:
            self.miss(kind, "no_candidate", f"no document of this kind was found on {site.host}")
        return False

    def _try_document(self, kind: str, site: _Site, url: str, page: str,
                      more: list[tuple[str, str]] | None = None) -> bool:
        if url in self.by_url:
            self._confirm(self.by_url[url], [kind])
            return kind not in self.pending
        if url in self.failed_urls:
            # Asked once per lookup: what failed for one kind is not asked
            # again for the next.
            error = self.failed_urls[url]
            if isinstance(error, _HopRefused):
                self.miss(kind, error.code, error.reason)
            else:
                self.miss(kind, "fetch_failed", f"the document could not be fetched: {error}")
            return False
        host = _host(url)
        elsewhere = C.not_own_site_host(host)
        if elsewhere:
            # An exchange's or a regulator's copy. Not flagged: no reviewer can
            # make an exchange the company's own site (main.Decision refuses it).
            self.miss(kind, "not_own_site", f"{url} is not on the entity's own site: {elsewhere}")
            return False
        if C.registrable_domain(host) not in site.allowed and host not in site.allowed:
            # A host the entity's verified page links to but the gate cannot place
            # — typically a CDN serving the company's own files. A reviewer CAN
            # vouch for that, through allowed_hosts, so the site is flagged.
            reason = (f"{url} is linked from {site.host} but sits on {host}, which is not the "
                      f"entity's own site ({site.key})")
            checks = dict(site.checks)
            checks["own_site"] = _check(False, reason)
            self.miss(kind, "not_own_site", reason)
            self.flag(site.page_url, site.host, "not_own_site", reason, checks,
                      self._evidence(site))
            return False
        allowed = self.robots_permit(url, site)
        robots = self.robots[robots_url(url)]
        if allowed is not True:
            code = "robots_disallowed" if allowed is False else "robots_unavailable"
            reason = (f"robots.txt places {url} off-limits to automated tools" if allowed is False
                      else f"robots.txt for {url} could not be read ({robots.status})")
            checks = dict(site.checks)
            checks["investor_section_open"] = _check(allowed, reason)
            self.miss(kind, code, reason)
            self.flag(site.page_url, site.host, code, reason, checks, self._evidence(site))
            return False
        # An address with no document extension that is download-shaped is
        # asked for as a LISTING, never as a document (fix list T3, T4): the
        # file it hands out is the document, and a page that links documents
        # is a listing even with a captcha on its signup form. Asked for as a
        # document, the investor page at /investors/downloads/ was a human
        # check, and the entity stopped on a page anyone may read.
        listing = not _has_document_extension(url) and _download_shaped(url)
        try:
            if listing and url in self.listings:
                # Fetched already, as the kind's listing or as a proof page
                # that handed out a file: not asked for twice.
                fetched = self.listings[url]
                if isinstance(fetched, FetchError):
                    raise fetched
            else:
                try:
                    fetched = self.get(url, site, **({"expect": "listing"} if listing else {}))
                except FetchError as error:
                    if listing:
                        # and as the kind's listing, for the next kind: a
                        # listing that failed once is not asked again
                        self.listings[url] = error
                    raise
                if listing:
                    self.listings[url] = fetched
        except _NotTheDocument as stale:
            # Not a failed check and nothing for a reviewer: the kind's next
            # candidate is tried.
            self.failed_urls[url] = stale
            self.miss(kind, stale.code, stale.reason)
            return False
        except _HopRefused as refused:
            # A redirect the site screen refused: the check it failed, for the
            # kind and for a reviewer, exactly as for a direct link there.
            self.failed_urls[url] = refused
            self.miss(kind, refused.code, refused.reason)
            self._hop_refused(site, refused)
            return False
        except FetchError as error:
            self.failed_urls[url] = error
            self.miss(kind, "fetch_failed", f"the document could not be fetched: {error}")
            return False
        if listing and is_page(fetched):
            # A listing, not the document: no receipt for a page, and its
            # document links are tried after the kind's other candidates.
            # Taken as the document, a download-named investor page with no
            # captcha on it was rendered, refused by confirm and given a
            # receipt "unconfirmed" (round-five t1d).
            if more is not None:
                more.extend((u, url) for u in document_links(fetched.text, fetched.final_url, kind))
            return False
        # What the receipt says is about the URL the file was SERVED from: the
        # screen judged every hop, and the final one is the file's address.
        final = fetched.final_url or fetched.url
        final_host = _host(final)
        via = f" (redirected from {url})" if final != fetched.url else ""
        robots = self.robots.get(robots_url(final)) or robots
        checks = dict(site.checks)
        checks.pop("proof", None)
        checks["investor_section_open"] = _check(True, f"robots.txt allows {final}{via}")
        whose = ("the entity's own site" if C.registrable_domain(final_host) == site.key
                 else "a host allowed for the entity's own site")
        checks["own_site"] = _check(True, f"{final} is on {final_host}, {whose} ({site.key}){via}")
        checks.setdefault("no_barrier", _check(True, "no login, human check or block was met"))
        download = _Download(url=fetched.url, final_url=fetched.final_url, content=fetched.content,
                             content_type=fetched.content_type,
                             filename=PurePosixPath(urlsplit(url).path).name or f"{kind}.pdf",
                             route="company_site", fetched_at=_aware(utcnow()),
                             page_url=page or site.page_url, terms=site.terms, robots=robots,
                             checks=checks)
        self.by_url[url] = download
        self.downloads.append(download)
        # One download may answer both annual kinds (amendment B) and is then
        # filed once. Only those two: a 300-page annual report clears the ESG
        # report's floor too, and filing it as one would be filing a mislabel.
        kinds = [kind] + [k for k in ANNUAL_KINDS if kind in ANNUAL_KINDS and k != kind]
        self._confirm(download, kinds)
        if kind not in self.pending:
            self.found_on[kind] = (download.page_url, url)
            for other in kinds[1:]:
                if other in download.kinds:
                    self.found_on[other] = (download.page_url, url)
            return True
        return False

    # ---------------------------------------------------------- saved site

    def _saved_site(self, entry: dict, kinds: list[str]) -> None:
        """A register hit on a site verdict of "allowed" (or the automated
        checks' own "manual", which fails on its stored reading until a re-read
        permits): straight to the download on the saved page.

        AC5 says a second lookup "performs no new finding or checking"; §8
        says robots.txt "is re-read on every visit". The two only agree if
        reading robots.txt is part of VISITING a site rather than of checking
        it — so it is read here, every time, and nothing else is re-checked:
        no GLEIF, no market lookup, no proof test, and the terms only when
        §8's own refresh rule says so. A reviewer's verdict cannot satisfy
        robots or a barrier: both are the site's own live instruction, read
        fresh on this visit, and only the site can change them."""
        host = entry["site_host"] or _host(entry["site_url"])
        key = C.registrable_domain(host)
        site = _Site(key=key, host=host, page_url=entry["site_url"],
                     allowed={key} | set(entry.get("allowed_hosts") or []), proven=True,
                     memory=entry)
        self.sites[key] = site
        allowed = self.robots_permit(site.page_url, site)
        site.robots = self.robots[robots_url(site.page_url)]
        if allowed is not True:
            # Enforced before the reviewer's verdict is even consulted. There
            # is no override path here, by construction.
            self._robots_failed(site, site.page_url, allowed)
            self.miss_all(kinds, site.reason_code, site.reason, force=True)
            return
        site.checks["investor_section_open"] = _check(True, f"robots.txt allows {site.page_url}")
        site.checks["own_site"] = _check(True, f"{host}, verified for this entity on "
                                               f"{entry['confirmed_at'] or 'an earlier lookup'}")
        # Inside §8's window, with robots.txt unchanged, the stored reading IS
        # this visit's reading, and the page cannot change it. When it already
        # fails check 1 — the terms forbid robots, or are unclear and no
        # reviewer covers them — the kinds fall back here, with nothing more
        # asked of the site: it was sent the page, and a GET per link on it,
        # on every visit, to be told no again. robots.txt was read above: it
        # is how a changed site is noticed, and reading it is what it is for.
        reused = self._reused_terms(site, entry)
        if reused is not None and not self._terms_check(site, entry, reused):
            self.miss_all(kinds, site.reason_code, site.reason, force=True)
            return
        try:
            # the verified page, read for its links: a page (`get`)
            page = self.get(site.page_url, site, expect="page")
        except _HopRefused as refused:
            self._hop_refused(site, refused, fail=True)
            self.miss_all(kinds, refused.code, refused.reason, force=True)
            return
        except FetchError as error:
            self.miss_all(kinds, "fetch_failed", f"the verified page could not be fetched: {error}")
            return
        site.page, site.page_html = page, page.text
        # The stored reading stands for this visit only while the page still
        # links the terms it was read from (T1): a page that now links other
        # terms is read afresh, its own first (`_terms_for`). Reused whatever
        # the page linked, a site that moved its terms to a page that forbids
        # robots, robots.txt unchanged, had its report filed under the old
        # page's permission for the rest of the window.
        own = self._own_terms_links(site)
        if reused is not None and own and own[0] != reused.url:
            reused = None
        if not self._terms_check(site, entry, reused):
            self.miss_all(kinds, site.reason_code, site.reason, force=True)
            return
        site.checks["no_barrier"] = _check(True, "no login, human check or block was met")
        site.ok = True
        self.verified_site = site
        pages = entry.get("pages") or {}
        documents = entry.get("documents") or {}
        for kind in kinds:
            if kind not in self.pending:
                continue
            self.site_for_kind[kind] = site.page_url
            urls: list[tuple[str, str]] = []
            saved_page = pages.get(kind)
            if saved_page and saved_page != site.page_url:
                urls += self._links_from_page(kind, site, saved_page)
            urls += [(u, site.page_url) for u in document_links(page.text, page.final_url, kind)]
            if documents.get(kind):
                urls.append((documents[kind], saved_page or site.page_url))
            if not urls:
                self.miss(kind, "no_candidate",
                          "no document of this kind is linked from the verified page, and a "
                          "register hit searches for nothing new (AC5)")
                continue
            self._try_documents(kind, site, urls)

    # ---------------------------------------------------------- confirm

    def _confirm(self, download: _Download, kinds: list[str]) -> None:
        """Step 6's confirmation, kind by kind. The bytes are scanned before
        anything parses them, because a parser is the first thing a hostile
        file is aimed at."""
        for kind in kinds:
            if kind not in download.tried:
                download.tried.append(kind)
        if download.infected is None:
            download.infected = self.c.scan(download.content, download.filename) or ""
        if download.infected:
            self.miss_all(kinds, "infected", f"the file failed the AV scan: {download.infected}",
                          force=True)
            return
        if download.rendering is None and not download.unsupported:
            try:
                download.rendering = render(download.content, download.content_type,
                                            download.filename)
            except _Unsupported as exc:
                download.unsupported = str(exc)
        if download.unsupported:
            self.miss_all(kinds, "fetch_failed", download.unsupported)
            return
        text = download.rendering.text
        pages = download.page_count or download.rendering.page_count
        for kind in kinds:
            if kind not in self.pending:
                continue
            result = confirm_document(text, kind=kind, legal_name=self.entity["legal_name"],
                                      identifiers=identifiers(self.entity),
                                      min_year=min_year(kind, self.now), page_count=pages)
            if result.ok:
                download.kinds.append(kind)
                download.years[kind] = result.year
                self.pending.remove(kind)
                self.miss_by_kind.pop(kind, None)
            else:
                self.miss(kind, "document_unconfirmed",
                          f"{download.filename} was not confirmed: " + "; ".join(result.reasons),
                          force=True)

    # ---------------------------------------------------------- finish

    def _finish(self) -> None:
        outcomes: dict[str, dict] = {}
        receipts: list[Receipt] = []
        # kind -> the receipt of the latest download of it that filed nothing.
        # Such a receipt names no document, so the documents list cannot reach
        # it: the kind's outcome is the only way to it, and with `receipt_id`
        # left null the record of that request could never be opened.
        unfiled: dict[str, str] = {}
        if any(download.kinds for download in self.downloads):
            # the switch, before anything is filed and before the session opens
            self.internet_documents_on()
        with self.e.sessions() as db:
            lookup_row = db.get(Lookup, self.lookup_id)
            for download in self.downloads:
                if download.kinds:
                    self._file(db, download, outcomes, receipts, unfiled)
                else:
                    # Downloaded and not filed: confirm refused it, the scan
                    # stopped it, or it is no format the platform files. It is
                    # still a request made of somebody's site under a reading of
                    # its permission, and AC6 asks a receipt of EVERY download.
                    receipt = self._receipt(
                        db, download, None, "infected" if download.infected else "unconfirmed")
                    receipts.append(receipt)
                    unfiled.update({kind: receipt.id for kind in download.tried})
            fallbacks = self._fallbacks(db, outcomes, unfiled)
            # Before the queue is written: a flag raised on such a site this
            # time is then a question of its own, not merged into the item
            # closed here.
            withdrawn = self._close_withdrawn_prohibitions(db)
            reviews = self._reviews(db)
            # Worked out here, so the notes can say what is kept, and written
            # only once all of the above is committed (`_keep_barriers`).
            barriers = self._barrier_rows()
            self._write_register(db)
            status = self._status(outcomes)
            lookup_row.status = status
            lookup_row.entity = dict(self.entity)
            lookup_row.entity_key = (entity_keys(self.entity) or [""])[0]
            lookup_row.country = dict(self.country_row) if self.country_row else None
            lookup_row.route = self.route
            lookup_row.clearance = self.gate.clearance if self.gate and self.gate.ok else None
            lookup_row.outcomes = [outcomes[k] for k in self.kinds if k in outcomes]
            lookup_row.notes = list(self.notes)
            lookup_row.finished_at = utcnow()
            db.commit()
            iso = (self.country_row or {}).get("iso2") or ""
            # Layer 3 reads the fallback pile as the case for a licence or a
            # feed. A lookup the country gate stopped asked nothing of anyone,
            # and a missing sign-off is not something a licence fixes, so it
            # counts as "blocked" and adds nothing to the pile. Nor is a
            # missing operator contact: that lookup sent nothing either, and
            # counted as a fallback with every kind in the pile, the licence
            # case inflated by one line of configuration. The lookup's own
            # status still says what became of its kinds. So for the master
            # switch for documents from the internet (ADR-0042): an admin's
            # setting, and the lookup it stopped opened no fallback.
            switched = self.switched_off is not None
            unasked = self.stopped_at_gate or self.unsent_no_contact or switched
            increment_stats(db, iso, "blocked" if self.unsent_no_contact or switched else status,
                            0 if unasked else len(fallbacks))
            result = lookup_row.to_dict()
        self._keep_barriers(barriers)
        label = self.entity.get("legal_name") or ""
        for item in fallbacks:
            self.c.audit(action="retrieval.fallback_created", entity_type="retrieval_fallback",
                         entity_id=item["id"], principal=self.principal, case_id=self.case_id,
                         entity_label=label,
                         detail={"lookup_id": self.lookup_id, "kind": item["kind"],
                                 "reason_code": item["reason_code"]})
        for item in withdrawn:
            # The service closed it, not a person: no principal, so the trail's
            # actor is the service itself.
            self.c.audit(action="retrieval.site_reviewed", entity_type="retrieval_review_item",
                         entity_id=item["id"], principal=None, case_id=item["case_id"],
                         entity_label=(item["entity"] or {}).get("legal_name") or item["site_host"],
                         detail={"site_host": item["site_host"], "verdict": None,
                                 "closed_by": "automated", "note": item["note"],
                                 "lookup_id": self.lookup_id})
        for item in reviews:
            self.c.audit(action="retrieval.site_flagged", entity_type="retrieval_review_item",
                         entity_id=item["id"], principal=self.principal, case_id=self.case_id,
                         entity_label=label,
                         detail={"lookup_id": self.lookup_id, "site_host": item["site_host"],
                                 "reason_code": item["reason_code"]})
        self.c.audit(action="retrieval.lookup_completed", entity_type="retrieval_lookup",
                     entity_id=self.lookup_id, principal=self.principal, case_id=self.case_id,
                     entity_label=label,
                     detail={"status": result["status"], "route": result["route"],
                             "country": iso, "clearance": result["clearance"],
                             "retrieved": sorted(k for k, o in outcomes.items()
                                                 if o["status"] == "retrieved"),
                             "receipts": [r.id for r in receipts],
                             "fallbacks": len(fallbacks), "flagged_sites": len(reviews)})

    def _status(self, outcomes: dict[str, dict]) -> str:
        if self.stopped_at_gate:
            return "on_hold"
        if self.failed:
            return "failed"
        if self.barrier is not None or self.remembered is not None:
            return "blocked"
        retrieved = sum(1 for o in outcomes.values() if o["status"] == "retrieved")
        if retrieved == len(self.kinds):
            return "complete"
        if self.switched_off is not None:
            return "partial" if retrieved else "blocked"
        return "partial" if retrieved else "fallback"

    def _file(self, db, download: _Download, outcomes: dict, receipts: list,
              unfiled: dict[str, str]) -> None:
        """File one document once, whatever number of kinds it answers, and
        write its receipt — "filed", or "refused" / "quarantined" when the
        document service did not take it."""
        primary = download.kinds[0]
        rendering = download.rendering
        year = download.years.get(primary)
        filed_sha = _sha(rendering.content)
        document_id = self._already_filed(db, filed_sha)
        if document_id is None:
            if self.switched_off is not None:
                # The switch (ADR-0042), read before this session opened: not
                # filed, and not handed back to an analyst either.
                self._unfiled_by_switch(db, download, receipts, unfiled)
                return
            meta = {"party_id": self.party_id, "doctype_code": KIND_DOCTYPE[primary],
                    "period_label": f"FY{year}" if year else None,
                    "source_url": download.final_url or download.url,
                    "lookup_id": self.lookup_id, "kind": primary}
            try:
                document = self.c.file_document(self.case_id, filename=rendering.filename,
                                                content=rendering.content,
                                                content_type=rendering.content_type, meta=meta)
            except Exception as exc:
                log.warning("filing %s for lookup %s failed: %s", rendering.filename,
                            self.lookup_id, exc)
                if switch_refused(exc):
                    # the document service's own read of the switch (ADR-0042)
                    self._switch_off(filing_switch_reason(exc))
                    self._unfiled_by_switch(db, download, receipts, unfiled)
                    return
                for kind in download.kinds:
                    self.pending.append(kind)
                    self.miss(kind, "fetch_failed", f"the document was fetched and confirmed but "
                              f"could not be filed into the case ({type(exc).__name__})",
                              force=True)
                receipt = self._receipt(db, download, None, "refused")
                receipts.append(receipt)
                unfiled.update({kind: receipt.id for kind in download.kinds})
                return
            if document.get("status") == "quarantined":
                why = document.get("quarantine_reason") or "quarantined at intake"
                code = "infected" if re.search(r"malware|virus|\bAV\b", why, re.I) else \
                    "fetch_failed"
                for kind in download.kinds:
                    self.pending.append(kind)
                    self.miss(kind, code, f"the document service quarantined the file: {why}",
                              force=True)
                receipt = self._receipt(db, download, None, "quarantined")
                receipts.append(receipt)
                unfiled.update({kind: receipt.id for kind in download.kinds})
                return
            document_id = document["id"]
        receipt = self._receipt(db, download, document_id, "filed")
        receipts.append(receipt)
        for kind in download.kinds:
            outcomes[kind] = {"kind": kind, "status": "retrieved", "document_id": document_id,
                              "receipt_id": receipt.id, "fallback_id": None,
                              "reason_code": None,
                              "reason": f"filed from {download.final_url or download.url}"}

    def _unfiled_by_switch(self, db, download: _Download, receipts: list,
                           unfiled: dict[str, str]) -> None:
        """A download the master switch keeps out of the case (ADR-0042). The
        request was made, so it has its receipt — "refused", its
        `internet_documents` check naming the switch — and its kinds read the
        switch's reason in `_fallbacks`, with no fallback opened."""
        download.checks = {**download.checks, "internet_documents": self._switch_check()}
        receipt = self._receipt(db, download, None, "refused")
        receipts.append(receipt)
        unfiled.update({kind: receipt.id for kind in download.kinds})

    def _receipt(self, db, download: _Download, document_id: str | None,
                 outcome: str) -> Receipt:
        """The receipt for one download, whatever became of it. `document_id`
        is the filed document, and None for every other outcome: a receipt
        never names a document that is not on the case."""
        rendering = download.rendering
        content = rendering.content if rendering is not None else download.content
        robots = download.robots
        terms = download.terms
        receipt = Receipt(
            lookup_id=self.lookup_id, case_id=self.case_id, case_owner=self.case_owner,
            document_id=document_id, outcome=outcome,
            country=(self.country_row or {}).get("iso2") or "",
            kind=(download.kinds or download.tried or [""])[0], kinds=list(download.kinds),
            route=download.route, feed=download.feed, source_url=download.url,
            final_url=download.final_url or download.url, sha256=_sha(content),
            original_sha256=_sha(download.content), size_bytes=len(content),
            filed_as=rendering.filed_as if rendering is not None else "original",
            terms_url=terms.url if terms else None, terms_text=terms.text if terms else None,
            terms_sha256=terms.sha256 if terms else None,
            terms_verdict=terms.verdict if terms else None,
            # when the terms were READ: a register visit inside §8's window
            # reuses a reading, and the receipt must not pass it off as today's
            terms_read_at=terms.read_at if terms else None,
            robots_url=robots.url if robots else None, robots_text=robots.text if robots else None,
            robots_sha256=robots.sha256 if robots else None,
            robots_status=robots.status if robots else None,
            policy_text=download.policy_text, checks=dict(download.checks),
            clearance=self.gate.clearance if self.gate else None,
            fetched_at=download.fetched_at)
        db.add(receipt)
        db.flush()
        return receipt

    def _already_filed(self, db, filed_sha: str) -> str | None:
        """The case's existing copy of exactly these bytes, filed by an earlier
        lookup and still on the case. A second lookup of an entity in the
        register re-downloads the same annual report; filing it again would put
        two copies in the case for the memo to cite."""
        earlier = db.scalars(select(Receipt).where(Receipt.case_id == self.case_id,
                                                   Receipt.sha256 == filed_sha,
                                                   Receipt.document_id.is_not(None),
                                                   Receipt.document_id != "")
                             .order_by(Receipt.created_at.desc())).first()
        if earlier is None:
            return None
        present = self.c.case_document_ids(self.case_id)
        if present is None or earlier.document_id not in present:
            return None
        self.note(f"the same file is already on the case ({earlier.document_id}); not filed "
                  "again, and a receipt is written for this download")
        return earlier.document_id

    def _fallbacks(self, db, outcomes: dict, unfiled: dict[str, str]) -> list[dict]:
        created = []
        iso = (self.country_row or {}).get("iso2") or ""
        for kind in self.kinds:
            if kind in outcomes:
                continue
            if self.switched_off is not None:
                # The master switch stopped the lookup (ADR-0042): every kind
                # not retrieved says so, and none is an analyst's fallback — an
                # admin's setting is nothing to fetch by hand, and it adds
                # nothing to the pile layer 3 reads as the case for a licence.
                outcomes[kind] = {"kind": kind, "status": "blocked", "document_id": None,
                                  "receipt_id": unfiled.get(kind), "fallback_id": None,
                                  "reason_code": INTERNET_DOCUMENTS_OFF,
                                  "reason": self.switched_off, "switch": self.switch_state}
                continue
            code, reason = self.miss_by_kind.get(kind, ("no_candidate",
                                                        "no document of this kind was found"))
            item = Fallback(lookup_id=self.lookup_id, case_id=self.case_id,
                            case_owner=self.case_owner, country=iso, kind=kind,
                            reason_code=code, reason=reason,
                            candidate_urls=list(self.candidates.get(kind, []))[:20],
                            site_url=self.site_for_kind.get(kind))
            db.add(item)
            db.flush()
            created.append(item.to_dict())
            outcomes[kind] = {"kind": kind,
                              "status": "blocked" if code.startswith("barrier_") else "fallback",
                              "document_id": None, "receipt_id": unfiled.get(kind),
                              "fallback_id": item.id, "reason_code": code, "reason": reason}
        return created

    def _reviews(self, db) -> list[dict]:
        """A review item per flagged site, unless one is already open for the
        same entity and host: the queue is where reviewers' time goes (§6
        layer 2), and the same site twice is one decision, not two."""
        created = []
        key = (entity_keys(self.entity) or [""])[0]
        iso = (self.country_row or {}).get("iso2") or ""
        for flag in self.flags.values():
            # The flag the barrier raised: its item is what the barrier record
            # waits on, so a later lookup leaves the host alone until it is
            # decided.
            barred = self.barrier is not None and flag["host"] == self.barrier_site_host
            open_already = db.scalars(select(ReviewItem).where(
                ReviewItem.status == "open", ReviewItem.site_host == flag["host"],
                ReviewItem.entity_key == key)).first()
            if open_already is not None:
                if barred:
                    self._barrier_on(open_already, flag)
                    self._barrier_item_id = open_already.id
                elif flag["host"] in self.read_afresh and flag["evidence"].get("terms_text"):
                    self._reading_on(open_already, flag)
                self.note(f"{flag['host']} is already in the review queue for this entity")
                continue
            item = ReviewItem(lookup_id=self.lookup_id, case_id=self.case_id,
                              entity=dict(self.entity), entity_key=key, country=iso,
                              site_url=flag["site_url"], site_host=flag["host"],
                              reason_code=flag["reason_code"], reason=flag["reason"],
                              checks=flag["checks"], evidence=flag["evidence"])
            db.add(item)
            db.flush()
            if barred:
                self._barrier_item_id = item.id
            created.append(item.to_dict())
        return created

    def _close_withdrawn_prohibitions(self, db) -> list[dict]:
        """RULING R5-7, as corrected (fix list T2): an open "terms forbid"
        review item closes when THE URL ITS OWN EVIDENCE NAMES was read afresh
        on this lookup and now permits robots — every entity's item on that
        URL (a group's companies share one site), status decided, with a note
        saying why. Left open, such an item had no right verdict: "allowed" is
        refused over a prohibition (main.decide), and "manual" turned the site
        that now permits robots to fetch-by-hand for good — the queue held an
        item no verdict could clear.

        Exactly that URL, never a sibling's. Matched on the site's registrable
        domain, www.<group>'s permitting terms closed the item on ir.<group>,
        whose own terms still forbade robots and were never read again; the
        closure lifted the item's short-circuit, and the next visit to ir was
        read through www's terms and filed ir's report (round-five t5, t7).

        Only a FRESH reading (`terms_read`, never one reused from an earlier
        visit) and only items still asking the terms question: an item a
        barrier has since been put on asks about the barrier, which only a
        reviewer answers."""
        permitted = {url: terms for url, terms in self.terms_read.items()
                     if terms.verdict == PERMITTED and terms.text}
        if not permitted and not self.terms_gone:
            return []
        keys = {site.key for site in self.sites.values()} | \
            {C.registrable_domain(_host(url)) for url in (*permitted, *self.terms_gone)}
        closed: list[dict] = []
        now = utcnow()
        for key in sorted(keys - {""}):
            items = db.scalars(select(ReviewItem).where(
                ReviewItem.status == "open", ReviewItem.reason_code == "terms_forbidden",
                ReviewItem.site_host.like(f"%{key}"))).all()
            for item in items:
                if item.status != "open" or C.registrable_domain(item.site_host or "") != key:
                    continue
                own_url = str((item.evidence or {}).get("terms_url") or "")
                terms = permitted.get(own_url)
                if terms is None and own_url in self.terms_gone:
                    # The site took the forbidding page down and its host's
                    # page now links terms that permit, which is the reading
                    # that stood. Left open, the item had no verdict that could
                    # clear it while the report was being filed (N6).
                    standing = self.standing_terms.get(_bare_host(_wire_host(item.site_host or "")))
                    if standing is not None and standing.verdict == PERMITTED and standing.text:
                        terms = standing
                if terms is None:
                    continue
                item.status, item.verdict = "decided", None
                item.decided_by, item.decided_at = "automated", now
                item.note = ("the site's terms now permit automated access (re-read "
                             f"{terms.read_at.date().isoformat()})")
                closed.append(item.to_dict())
                self.note(f"closed review item {item.id} on {item.site_host}: its terms "
                          f"({terms.url}) now permit automated access")
        db.flush()
        return closed

    @staticmethod
    def _reading_on(item: ReviewItem, flag: dict) -> None:
        """A terms reading made afresh — robots.txt changed, or §8's window
        passed — on a site already waiting in the queue goes on that item.
        The item is the record later visits consult (`_held_reading`), and
        a reviewer's "allowed" covers the terms the item holds: left with the
        first reading, its robots hash never matched again, and every visit
        until a reviewer came read the page and the terms afresh. When both
        are the terms question, the item says what the terms now say."""
        fresh = {k: v for k, v in flag["evidence"].items() if k.startswith(("terms_", "robots_"))}
        item.evidence = {**dict(item.evidence or {}), **fresh}
        terms_codes = ("terms_forbidden", "terms_unclear")
        if item.reason_code in terms_codes and flag["reason_code"] in terms_codes:
            item.reason_code, item.reason = flag["reason_code"], flag["reason"]
            item.checks = dict(flag["checks"])

    def _barrier_on(self, item: ReviewItem, flag: dict) -> None:
        """A barrier met on a site already waiting in the queue on another
        question goes on that item, which then says so: the queue holds one
        question per entity and site, and a reviewer must see that the site
        has since refused us. Its terms evidence is kept — it is what a
        reviewer's "allowed" would cover."""
        earlier = item.reason or item.reason_code
        item.reason_code = flag["reason_code"]
        item.reason = f"{flag['reason']} (in the queue before that for: {earlier})"
        item.checks = {**dict(item.checks or {}), "no_barrier": flag["checks"].get("no_barrier")}

    def _barrier_rows(self) -> list[tuple[dict, str | None]]:
        """The barrier that stopped this entity, to be kept beyond the lookup
        (§5): while the review item it opened stays open, no later lookup
        contacts its site (`_remembered_barriers`). One that opened no item —
        GLEIF, a feed, the market-lookup vendor — has nothing a reviewer could
        decide, so it is kept until its cool-down ends (`cool_down`). The
        entity that met it has gone to an analyst already; this is for the
        next one.

        Each as (the BarrierRecord's columns, the note that says what is kept),
        worked out record by record and best-effort. The record serves the NEXT
        lookup; nothing this lookup filed, received or handed to an analyst
        depends on it. Worked out inside the lookup's own transaction, a
        Retry-After of "²" made int() raise there after the feed's 10-K had
        been filed: everything rolled back, the lookup was "failed" with no
        outcome, the case held a document no receipt named, and every press of
        the button filed it again."""
        rows: list[tuple[dict, str | None]] = []
        for barrier, met, site_host, item in (
                (self.barrier, self.barrier_at, self.barrier_site_host, self._barrier_item_id),
                (self.vendor_barrier, self.vendor_barrier_at, None, None),
                (self.gleif_barrier, self.gleif_barrier_at, None, None)):
            if barrier is None:
                continue
            try:
                met = met or self.now
                site_host = _wire_host(site_host or "")
                until, basis = cool_down(barrier, met) if item is None else (None, None)
                host = _wire_host(barrier.url) or site_host
                row = _fitted(BarrierRecord, dict(
                    host=host, site_host=site_host, kind=barrier.kind,
                    reason_code=barrier.reason_code, url=barrier.url or "",
                    status=barrier.status, detail=barrier.detail or str(barrier),
                    lookup_id=self.lookup_id, case_id=self.case_id or "",
                    entity_key=(entity_keys(self.entity) or [""])[0],
                    review_item_id=item, met_at=met, cool_until=until, cool_basis=basis))
            except Exception:
                log.exception("lookup %s: the %s barrier could not be worked out for keeping",
                              self.lookup_id, barrier.kind)
                self.note(self._unkept(barrier.kind, _wire_host(barrier.url)))
                continue
            note = (f"{host or 'the host'} is sent nothing until {_minute(until)} ({basis})"
                    if until is not None else None)
            if note:
                self.note(note)
            rows.append((row, note))
        return rows

    @staticmethod
    def _unkept(kind: str, host: str) -> str:
        return (f"the {kind.replace('_', ' ')} barrier at {host or 'the host'} could not be kept, "
                "so a later lookup may ask that host again")

    def _keep_barriers(self, rows: list[tuple[dict, str | None]]) -> None:
        """Write the records `_barrier_rows` worked out, in a transaction of
        their own once the lookup is committed, so the database refusing one
        can roll back nothing else. On failure the lookup's notes stop
        promising a cool-down that is not kept, and say so instead."""
        if not rows:
            return
        try:
            with self.e.sessions() as db:
                for row, _note in rows:
                    db.add(BarrierRecord(**row))
                db.commit()
            return
        except Exception:
            log.exception("lookup %s: its barrier record could not be written", self.lookup_id)
        promised = {note for _row, note in rows if note}
        unkept = [self._unkept(row["kind"], row["host"]) for row, _note in rows]
        try:
            with self.e.sessions() as db:
                lookup_row = db.get(self.LOOKUP_MODEL, self.lookup_id)
                lookup_row.notes = [n for n in (lookup_row.notes or []) if n not in promised] + \
                    [n for n in unkept if n not in (lookup_row.notes or [])]
                db.commit()
        except Exception:  # pragma: no cover - the database is failing altogether
            log.exception("lookup %s: its notes could not be corrected", self.lookup_id)

    def _write_register(self, db) -> None:
        """Step 7. Every entity verified by this lookup gets an entry (AC6): a
        feed that holds it, or a site that proved it and passed the gate."""
        site = self.verified_site
        if not self.feed_verified and site is None and self.register_entry is None:
            return
        keys = entity_keys(self.entity)
        if not keys:
            self.note("no register entry: the entity has no LEI, registration number, stock "
                      "code or country to be found by")
            return
        entry = None
        if self.register_entry is not None:
            entry = db.get(RegisterEntry, self.register_entry["id"])
        if entry is None:
            entry = db.scalars(select(RegisterEntry).where(
                RegisterEntry.entity_key.in_(keys))).first()
        now = utcnow()
        if entry is None:
            if not self.feed_verified and site is None:
                return
            entry = RegisterEntry(entity_key=keys[0], verdict="feed" if self.feed_verified
                                  else "allowed", verdict_source="automated", created_at=now)
            db.add(entry)
        entry.lei = self.entity.get("lei") or entry.lei
        entry.legal_name = self.entity.get("legal_name") or entry.legal_name
        entry.country = self.entity.get("country") or entry.country or ""
        entry.registration_number = self.entity.get("registration_number") or \
            entry.registration_number
        entry.stock_code = self.entity.get("stock_code") or entry.stock_code
        entry.regno_key = normalise_identifier(entry.registration_number or "")
        entry.stock_key = normalise_identifier(entry.stock_code or "")
        entry.name_key = name_key(entry.legal_name or "")[:300]
        entry.group = (self.country_row or {}).get("group") or entry.group or ""
        if self.feed_verified:
            entry.verdict, entry.feed = "feed", self.feed_verified
            entry.verdict_source = "automated"
            entry.confirmed_at, entry.confirmed_by = now, "automated"
        if site is not None and site.terms is not None:
            # Visited and verified (or re-verified, on a register hit).
            same_site = entry.site_host and C.registrable_domain(entry.site_host) == site.key
            reviewer = same_site and entry.site_verdict_source == "reviewer"
            entry.site_url, entry.site_host = site.page_url, site.host
            if not same_site:
                entry.allowed_hosts = []
            entry.site_verdict = "allowed"
            entry.site_verdict_source = "reviewer" if reviewer else "automated"
            if entry.verdict != "feed":
                entry.verdict = "allowed"
                entry.verdict_source = entry.site_verdict_source
            self._store_terms(entry, site)
            pages = dict(entry.pages or {}) if same_site else {}
            documents = dict(entry.documents or {}) if same_site else {}
            for kind, (page, url) in self.found_on.items():
                if page:
                    pages[kind] = page
                documents[kind] = url
            entry.pages, entry.documents = pages, documents
            entry.confirmed_at = now
            entry.confirmed_by = entry.confirmed_by if reviewer else "automated"
        elif self.register_entry is not None:
            # A register visit that did not pass: what was READ is still kept,
            # so the stored reading is the current one and the next visit within
            # the window fails on it without asking the site again.
            visited = self.sites.get(C.registrable_domain(self.register_entry.get("site_host")
                                                          or ""))
            if visited is not None:
                self._store_terms(entry, visited)
                read = visited.terms
                if read is not None and read.verdict == FORBIDDEN and \
                        entry.site_verdict_source != "reviewer":
                    # The terms now forbid robots, and the automated verdict
                    # still said "allowed" — what the register tab showed, and
                    # what a reader trusted. A reviewer's own verdict stays the
                    # record of that decision (and never covers a prohibition).
                    entry.site_verdict, entry.site_verdict_source = "manual", "automated"
                    if entry.verdict != "feed":
                        entry.verdict, entry.verdict_source = "manual", "automated"
        entry.updated_at = now
        db.flush()

    def _store_terms(self, entry: RegisterEntry, site: _Site) -> None:
        """Keep a NEW reading, and the robots.txt it was read against.

        Nothing is stored when nothing new was read. A reading that read no
        text ("unclear: could not be fetched") stored over the real one was
        reused for the whole window; and a robots hash stored without a terms
        reading disarmed §8's trigger — robots.txt changed, the visit failed
        before the terms, and the next visit saw robots "unchanged" and reused
        terms read before the change."""
        terms = site.terms
        if terms is None or terms.reused or not terms.text:
            return
        if site.robots is not None and site.robots.status in ("found", "absent"):
            entry.robots_sha256 = site.robots.sha256
        entry.terms_url, entry.terms_text = terms.url or None, terms.text or None
        entry.terms_sha256, entry.terms_verdict = terms.sha256, terms.verdict
        entry.terms_reason, entry.terms_read_at = terms.reason, terms.read_at

    def _mark_failed(self) -> None:
        try:
            with self.e.sessions() as db:
                row = db.get(self.LOOKUP_MODEL, self.lookup_id)
                if row is not None and row.status == "running":
                    row.status, row.finished_at = "failed", utcnow()
                    row.notes = list(row.notes or []) + ["the lookup could not be recorded"]
                    db.commit()
        except Exception:  # pragma: no cover
            log.exception("lookup %s could not be marked failed", self.lookup_id)


# ------------------------------------------------------------ records

def _fitted(model, row: dict) -> dict:
    """`row` with every string cut to its column's length (fix list T7).
    SQLite never enforces a VARCHAR's length and PostgreSQL refuses the row:
    a barrier met at a 3,000-character URL — a challenge path with a long
    return query — failed the record's write there, and the next lookup asked
    the site again while its item was open. Cut from the end, so the scheme,
    the host and the start of the path survive, and marked as cut. The memory
    is keyed on the hosts, which a host name's own limit keeps inside theirs."""
    out = dict(row)
    for name, value in row.items():
        column = model.__table__.columns.get(name)
        limit = getattr(column.type, "length", None) if column is not None else None
        if limit and isinstance(value, str) and len(value) > limit:
            out[name] = value[:limit - 1] + "…"
    return out


# "on_hold" is a lookup the country gate stopped: blocked, not a fallback the
# licence case is made of (see _finish).
_STATUS_COLUMN = {"complete": "automated", "partial": "partial", "blocked": "blocked",
                  "fallback": "fallback", "on_hold": "blocked", "failed": "fallback"}


def increment_stats(db, iso2: str, status: str, fallback_items: int) -> None:
    """Layer 3's counters, one lookup at a time. An UPDATE of the counter
    itself, not a read-then-write, so two lookups finishing together on their
    own threads cannot both write "lookups = 7"."""
    column = _STATUS_COLUMN.get(status, "fallback")
    values = {"lookups": CountryStat.lookups + 1,
              column: getattr(CountryStat, column) + 1,
              "fallback_items": CountryStat.fallback_items + int(fallback_items),
              "updated_at": utcnow()}
    result = db.execute(update(CountryStat).where(CountryStat.iso2 == iso2).values(**values))
    if result.rowcount == 0:
        db.add(CountryStat(iso2=iso2, lookups=1, automated=0, partial=0, fallback=0, blocked=0,
                           fallback_items=int(fallback_items), updated_at=utcnow()))
        db.flush()
        db.execute(update(CountryStat).where(CountryStat.iso2 == iso2).values(
            **{column: getattr(CountryStat, column) + 1}))
    db.commit()


def seed_countries(session_factory, *, feed_confirmed: Callable[[str], bool]) -> int:
    """Insert the countries the table is missing, and only those.

    A row that exists is a record of human decisions — a clearance, a group
    change, a feed confirmed — and a restart that overwrote it from the code's
    starting classification would undo legal sign-offs without anyone
    deciding to. Returns how many rows were added."""
    added = 0
    with session_factory() as db:
        existing = set(db.scalars(select(Country.iso2)).all())
        for row in C.COUNTRIES:
            if row["iso2"] in existing:
                continue
            db.add(Country(iso2=row["iso2"], name=row["name"], group=row["group"],
                           feed=row["feed"],
                           feed_confirmed=bool(row["feed"]) and feed_confirmed(row["feed"]),
                           cleared=False, classification={}, history=[]))
            added += 1
        stats = set(db.scalars(select(CountryStat.iso2)).all())
        for iso2 in [row["iso2"] for row in C.COUNTRIES] + [""]:
            if iso2 not in stats:
                db.add(CountryStat(iso2=iso2, lookups=0, automated=0, partial=0, fallback=0,
                                   blocked=0, fallback_items=0))
        db.commit()
    return added


def module_confirmed(feed_name: str) -> bool:
    """Whether the feed's own module calls it confirmed: the starting value of
    `feed_confirmed`, so Brazil's candidate feed is seeded unconfirmed."""
    try:
        return bool(_feed_for(feed_name, settings_like={}).confirmed)
    except FeedUnavailable:
        return False


def sweep_receipts(settings, session_factory, fetch_holds) -> dict:
    """Receipt retention (spec §10: a human decision). 0 keeps every receipt,
    which is the default, because a receipt is the evidence of the permission
    in force the day a document reached a file (§8). A receipt for a case
    under legal hold is kept whatever its age, and nothing is deleted when the
    hold list cannot be read.

    A receipt an industry library entry rests on is kept while the entry
    exists, whatever its age and whoever's case it was written for: it is the
    permission every case's copy of that report rests on, not only the
    fetching case's. Swept with that case's other receipts, it was destroyed
    while a held case's copy rested on it, and the entry pointed at nothing —
    a hold a sibling case's purge can defeat is not a hold (ADR-0040)."""
    from cam.common import retention as R

    days = int(settings.retrieval_receipt_retention_days or 0)
    if days <= 0:
        return {"enabled": False, "reason": "retrieval_receipt_retention_days is 0: keep"}
    dry = R.dry_run(settings)
    try:
        held = R.held_case_ids(fetch_holds)
    except R.HoldsUnavailable as exc:
        log.warning("receipt retention skipped: %s", exc)
        return {"enabled": True, "dry_run": dry, "skipped": "holds_unavailable"}
    cutoff = utcnow() - timedelta(days=days)
    with session_factory() as db:
        expired = db.scalars(select(Receipt).where(Receipt.created_at < cutoff)).all()
        library = set(db.scalars(select(LibraryEntry.receipt_id).where(
            LibraryEntry.receipt_id.is_not(None), LibraryEntry.receipt_id != "")).all())
        kept_for_library = [r for r in expired if r.id in library]
        doomed = [r for r in expired if r.case_id not in held and r.id not in library]
        summary = {"enabled": True, "dry_run": dry, "cutoff": cutoff.isoformat(),
                   "receipts": len(doomed),
                   # kept by a legal hold; one kept only because a library entry
                   # rests on it is counted under "library" alone
                   "held": sum(1 for r in expired if r.case_id in held),
                   # of those kept, how many because a library entry rests on them
                   "library": len(kept_for_library)}
        # Captured before the rows go: what was destroyed, by its own id.
        destroyed = [{"receipt_id": r.id, "case_id": r.case_id, "lookup_id": r.lookup_id,
                      "document_id": r.document_id, "kind": r.kind, "outcome": r.outcome,
                      "source_url": r.source_url, "fetched_at": _iso_or_none(r.fetched_at)}
                     for r in doomed]
        if not dry:
            for receipt in doomed:
                db.delete(receipt)
            db.commit()
    if destroyed:
        _emit_purge(settings, summary, destroyed, dry, days)
    return summary


def _iso_or_none(value: datetime | None) -> str | None:
    value = _aware(value)
    return value.isoformat() if value else None


def _emit_purge(settings, summary: dict, destroyed: list[dict], dry: bool, days: int) -> None:
    """The summary, then one event per receipt destroyed (ADR-0035 decision
    4), as document/retention._emit_purge does for cases. The summary alone
    carried entity_id "*" and counts, so "when was this receipt destroyed, and
    under what policy" had no answer for the receipt a case pointed to."""
    from cam.common import audit

    action = "retention.scan" if dry else "retention.purged"
    audit.emit(settings, action=action, entity_type="retrieval_receipt", entity_id="*",
               detail={"service": "retrieval", **summary})
    if dry:
        return  # a scan destroyed nothing; there is no per-receipt fact to record
    for row in destroyed:
        audit.emit(settings, action=action, entity_type="retrieval_receipt",
                   entity_id=row["receipt_id"], case_id=row["case_id"],
                   detail={"service": "retrieval", "retention_days": days,
                           "cutoff": summary["cutoff"], **row})
