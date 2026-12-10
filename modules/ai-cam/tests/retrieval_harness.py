"""A small fake internet for the retrieval engine's tests, and fake collaborators
that count every call a lookup makes.

Nothing here touches a network: every request the engine sends goes through a
real PoliteFetcher whose transport is an httpx.MockTransport over `Web`, so the
boundary under test is the real one and only the far side is a fixture. The
GLEIF lookup, the market lookup and the feeds are the real modules too, wrapped
only to count; the terms model, the document filer and the audit sink are
fakes, because those are the platform's own services.

`Harness` builds an engine on a database of its own, seeded with the fifty
countries, so a test that asks "every country not cleared" means the fifty and
not whatever another module cleared in the shared service database.
"""
from __future__ import annotations

import hashlib
import json
import string
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy import select

from cam.common.config import Settings
from cam.common.db import make_engine, make_session_factory
from cam.services.document import av
from cam.services.retrieval import engine as E
from cam.services.retrieval import gleif as gleif_module
from cam.services.retrieval import lookup as lookup_module
from cam.services.retrieval.feeds import feed_for, settings_like_from
from cam.services.retrieval.fetcher import PoliteFetcher
from cam.services.retrieval.models import (Base, Country, Fallback, Lookup, Receipt,
                                           RegisterEntry, ReviewItem)

NOW = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
CONTACT = "ops@bank.example"
SERPAPI = "https://serpapi.com/search"
SERPAPI_KEY_ENV = "CAM_TEST_RETRIEVAL_SERPAPI_KEY"

# ------------------------------------------------------------------ the web


@dataclass
class Page:
    status: int = 200
    body: bytes = b""
    content_type: str = "text/html; charset=utf-8"
    headers: dict = field(default_factory=dict)


class Web:
    """Fake sites, keyed by scheme://host/path (query ignored unless a
    handler reads it). Anything not served is a 404, as on a real server."""

    def __init__(self):
        self.pages: dict[str, Page] = {}
        self.handlers: dict[str, callable] = {}
        self.sent: list[httpx.Request] = []

    def serve(self, url: str, body: bytes | str = b"", *, status: int = 200,
              content_type: str = "text/html; charset=utf-8", headers: dict | None = None):
        self.pages[_key(url)] = Page(status, body.encode("utf-8") if isinstance(body, str)
                                     else body, content_type, dict(headers or {}))

    def handle(self, url: str, fn):
        self.handlers[_key(url)] = fn

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request)
        key = _key(str(request.url))
        if key in self.handlers:
            return self.handlers[key](request)
        page = self.pages.get(key)
        if page is None:
            return httpx.Response(404, text="not found", headers={"content-type": "text/plain"})
        headers = {"content-type": page.content_type, **page.headers}
        return httpx.Response(page.status, content=page.body, headers=headers)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def count(self, url: str) -> int:
        """Requests sent to exactly this scheme://host/path."""
        want = _key(url)
        return sum(1 for r in self.sent if _key(str(r.url)) == want)

    def to_host(self, host: str) -> int:
        return sum(1 for r in self.sent if r.url.host == host)

    def hosts(self) -> set[str]:
        return {r.url.host for r in self.sent}


def _key(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{(parts.hostname or '').lower()}{parts.path or '/'}"


# ------------------------------------------------------------------ fixtures

def make_lei(prefix: str) -> str:
    """A checksum-valid LEI from an 18-character prefix (ISO 17442)."""
    base = (prefix.upper() + "0" * 18)[:18]
    numeric = int("".join(str(int(ch, 36)) for ch in base + "00"))
    return f"{base}{98 - numeric % 97:02d}"


def gleif_record(lei: str, name: str, country: str, regno: str) -> dict:
    return {"type": "lei-records", "id": lei, "attributes": {
        "lei": lei,
        "entity": {"legalName": {"name": name, "language": "en"}, "otherNames": [],
                   "transliteratedOtherNames": [],
                   "legalAddress": {"country": country}, "registeredAt": {"id": "RA000000"},
                   "registeredAs": regno, "jurisdiction": country, "status": "ACTIVE"},
        "registration": {"status": "ISSUED"}}}


_PDF_CACHE: dict[tuple, bytes] = {}

# The creation date a fixture carries when its test names none. fpdf2 otherwise
# stamps the wall clock into every PDF, and the industry library reads a PDF's
# own dates as its publication year: every fixture would have been published
# on the day the suite ran, whatever its cover says. Before 1990, so it reads
# as no date at all (the floor every year reader in confirm.py applies).
UNDATED = datetime(1980, 1, 1, tzinfo=timezone.utc)


def make_pdf(title_lines: list[str], body: str, pages: int, *,
             created: datetime | None = None) -> bytes:
    """A real PDF with a text layer, `pages` long, the title lines on page 1,
    and `created` as its metadata creation date (none that reads as one when
    not given)."""
    key = (tuple(title_lines), body, pages, created)
    if key in _PDF_CACHE:
        return _PDF_CACHE[key]
    from fpdf import FPDF
    pdf = FPDF()
    pdf.set_creation_date(created or UNDATED)
    pdf.set_font("helvetica", size=10)
    for n in range(pages):
        pdf.add_page()
        lines = title_lines if n == 0 else [f"Page {n + 1}"]
        for line in lines:
            pdf.cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
        pdf.multi_cell(0, 5, body)
    data = bytes(pdf.output())
    _PDF_CACHE[key] = data
    return data


def annual_report_pdf(name: str, regno: str, year: int = 2025, pages: int = 44) -> bytes:
    title = [name, f"Annual Report {year}", f"Registered number {regno}"]
    body = (f"{name} annual report for the year ended 31 December {year}. Independent "
            f"auditor's report to the members of {name}. Statement of financial position as at "
            f"31 December {year}. Revenue, operating profit and cash flows are set out in the "
            "consolidated financial statements and the notes that follow.")
    return make_pdf(title, body, pages)


def presentation_pdf(name: str, regno: str, year: int = 2026, pages: int = 18) -> bytes:
    title = [name, f"H1 {year} results investor presentation", f"Registered number {regno}"]
    body = (f"{name} investor presentation, 30 July {year}. Strategy, segment performance, "
            "capital allocation and outlook. Forward-looking statements disclaimer.")
    return make_pdf(title, body, pages)


TERMS_PERMITTED = (
    "Terms of Use. These terms of use govern your use of this website, which is operated by "
    "{name}. By accessing this website you agree to these terms. All content on this website, "
    "including text, images and documents, is protected by copyright and other intellectual "
    "property rights. You may view and download the materials for information. We make no "
    "warranty as to the accuracy of the information and accept no liability for any loss "
    "arising from its use. These terms are governed by German law and the courts of Stuttgart "
    "have exclusive jurisdiction. We may change these terms at any time by publishing a new "
    "version on this website.")
TERMS_FORBIDDEN = TERMS_PERMITTED + (
    " You may not use any robot, spider, scraper or other automated means to access this "
    "website.")
# German, so the deterministic reader cannot place it: a SOFT unclear.
TERMS_SOFT_UNCLEAR = (
    "Nutzungsbedingungen. Diese Website wird von der {name} betrieben. Alle Inhalte sind "
    "urheberrechtlich geschützt. Die Haftung für Inhalte ist ausgeschlossen. Es gilt deutsches "
    "Recht. Gerichtsstand ist Stuttgart. Wir behalten uns vor, diese Bedingungen jederzeit zu "
    "ändern, und veröffentlichen die geänderte Fassung auf dieser Seite.")


def html_page(title: str, *paragraphs: str, links: list[tuple[str, str]] = ()) -> str:
    anchors = "".join(f'<li><a href="{href}">{text}</a></li>' for href, text in links)
    paras = "".join(f"<p>{p}</p>" for p in paragraphs)
    return (f"<!doctype html><html><head><title>{title}</title></head><body><h1>{title}</h1>"
            f"{paras}<ul>{anchors}</ul></body></html>")


def serp_body(links: list[str]) -> dict:
    return {"search_metadata": {"status": "Success"},
            "organic_results": [{"position": i + 1, "title": f"result {i + 1}", "link": link}
                                for i, link in enumerate(links)]}


# ------------------------------------------------------------------ a site

@dataclass
class Site:
    """One company's own website, wired into a Web."""
    web: Web
    host: str
    name: str
    regno: str
    terms: str = TERMS_PERMITTED
    robots: str = "User-agent: *\nAllow: /\n"
    year: int = 2025

    @property
    def root(self) -> str:
        return f"https://{self.host}"

    @property
    def page(self) -> str:
        return f"{self.root}/investors/"

    @property
    def report(self) -> str:
        return f"{self.root}/investors/annual-report-{self.year}.pdf"

    @property
    def deck(self) -> str:
        return f"{self.root}/investors/h1-{self.year + 1}-investor-presentation.pdf"

    @property
    def terms_url(self) -> str:
        return f"{self.root}/legal/terms-of-use"

    def publish(self, *, with_deck: bool = False, report_url: str | None = None) -> "Site":
        report_url = report_url or self.report
        links = [(report_url, f"Annual Report {self.year}"), ("/legal/terms-of-use", "Terms of use")]
        if with_deck:
            links.append((self.deck, f"H1 {self.year + 1} investor presentation"))
        self.web.serve(f"{self.root}/robots.txt", self.robots, content_type="text/plain")
        self.web.serve(self.page, html_page(
            f"{self.name} — Investors", f"{self.name} is registered under number {self.regno}.",
            links=links))
        self.web.serve(self.terms_url, html_page("Terms of use",
                                                  self.terms.format(name=self.name)))
        if report_url.startswith(self.root):
            self.web.serve(report_url, annual_report_pdf(self.name, self.regno, self.year),
                           content_type="application/pdf")
        if with_deck:
            self.web.serve(self.deck, presentation_pdf(self.name, self.regno, self.year + 1),
                           content_type="application/pdf")
        return self


# ------------------------------------------------------------------ the harness

class Harness:
    """An engine over a database of its own, with counting collaborators.

    `searches` maps a kind to the candidate links the market lookup returns for
    it; `search_status` makes the vendor answer with that status instead.
    """

    def __init__(self, tmp_path: Path, monkeypatch, *, demo: bool = False, sessions=None,
                 **overrides):
        monkeypatch.setenv(SERPAPI_KEY_ENV, "test-serpapi-key")
        values = dict(service_name="retrieval-tests", jwt_secret="test-secret", dev_mode=True,
                      retrieval_demo_clear_all=demo, retrieval_contact=CONTACT,
                      retrieval_min_host_interval_seconds=0.0, retrieval_run_inline=True,
                      connector_serpapi_url=SERPAPI, connector_serpapi_key_env=SERPAPI_KEY_ENV,
                      connector_serpapi_country="", connector_serpapi_language="")
        values.update(overrides)
        self.settings = Settings(**values)
        self.web = Web()
        if sessions is None:
            engine = make_engine(f"sqlite:///{tmp_path}/retrieval-harness.db")
            Base.metadata.create_all(engine)
            sessions = make_session_factory(engine)
        self.sessions = sessions
        E.seed_countries(self.sessions, feed_confirmed=E.module_confirmed)
        self.searches: dict[str, list[str]] = {}
        self.search_status: int | None = None
        self.web.handle(SERPAPI, self._serpapi)
        self.web.handle("https://api.gleif.org/api/v1/lei-records", self._gleif_search)
        self.gleif_records: dict[str, dict] = {}
        self.fetchers: list[PoliteFetcher] = []
        self.calls: dict[str, int] = {"gleif": 0, "market_lookup": 0, "terms_model": 0,
                                      "feed": 0, "file": 0}
        self.market_requests: list[list[tuple[str, str]]] = []
        self.terms_model_answer: dict | None = None
        self.filed: list[dict] = []
        self.audit: list[dict] = []
        self.deleted: set[str] = set()
        self.quarantine_next: str | None = None
        self.collaborators = E.Collaborators(
            fetcher_factory=self._fetcher, feed_for=self._feed_for, gleif=self._gleif,
            market_lookup=self._market_lookup, terms_model=self._terms_model,
            file_document=self._file, case_document_ids=self._case_documents,
            audit=lambda **kw: self.audit.append(kw), scan=av.scan, now=lambda: NOW)
        self.engine = E.Engine(self.settings, self.sessions, self.collaborators)

    # ---- collaborators

    def _fetcher(self) -> PoliteFetcher:
        fetcher = PoliteFetcher(user_agent=E.user_agent(self.settings), min_interval=0.0,
                                transport=self.web.transport(), sleep=lambda s: None)
        self.fetchers.append(fetcher)
        return fetcher

    def _feed_for(self, name: str):
        self.calls["feed"] += 1
        return feed_for(name, settings_like=settings_like_from(self.settings))

    def _gleif(self, fetcher, **kw):
        self.calls["gleif"] += 1
        return gleif_module.lookup_lei(fetcher, **kw)

    def _market_lookup(self, fetcher, **kw):
        self.calls["market_lookup"] += 1
        before = len(fetcher.requests)
        try:
            return E.default_market_lookup(self.settings)(fetcher, **kw)
        finally:
            self.market_requests.append(list(fetcher.requests[before:]))

    def _terms_model(self, text: str, site: str):
        self.calls["terms_model"] += 1
        return self.terms_model_answer

    def _file(self, case_id, *, filename, content, content_type, meta):
        self.calls["file"] += 1
        status = "ready"
        reason = None
        if self.quarantine_next:
            status, reason, self.quarantine_next = "quarantined", self.quarantine_next, None
        doc = {"id": f"doc-{len(self.filed) + 1:03d}-{hashlib.sha256(content).hexdigest()[:6]}",
               "case_id": case_id, "filename": filename, "content_type": content_type,
               "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest(),
               "status": status, "quarantine_reason": reason, "origin": "retrieved",
               "meta": dict(meta)}
        self.filed.append(doc)
        return doc

    def _case_documents(self, case_id: str):
        return {d["id"] for d in self.filed
                if d["case_id"] == case_id and d["status"] != "quarantined"} - self.deleted

    def _serpapi(self, request: httpx.Request) -> httpx.Response:
        if self.search_status is not None:
            return httpx.Response(self.search_status, json={"error": "refused"})
        query = parse_qs(urlsplit(str(request.url)).query).get("q", [""])[0]
        for kind, phrases in lookup_module.PHRASES.items():
            if f'"{phrases[0]}"' in query:
                return httpx.Response(200, json=serp_body(self.searches.get(kind, [])))
        return httpx.Response(200, json=serp_body([]))

    def _gleif_search(self, request: httpx.Request) -> httpx.Response:
        params = parse_qs(urlsplit(str(request.url)).query)
        for field_name in ("filter[entity.registeredAs]", "filter[entity.legalName]"):
            value = params.get(field_name, [""])[0]
            for record in self.gleif_records.values():
                entity = record["attributes"]["entity"]
                if value and value in (entity["registeredAs"], entity["legalName"]["name"]):
                    return httpx.Response(200, json={"data": [record],
                                                     "meta": {"pagination": {"total": 1}}})
        return httpx.Response(200, json={"data": [], "meta": {"pagination": {"total": 0}}})

    # ---- set-up helpers

    def add_gleif(self, lei: str, name: str, country: str, regno: str) -> None:
        record = gleif_record(lei, name, country, regno)
        self.gleif_records[lei] = record
        self.web.serve(f"https://api.gleif.org/api/v1/lei-records/{lei}",
                       json.dumps({"data": record}), content_type="application/vnd.api+json")

    def clear(self, *codes: str, cleared: bool = True) -> None:
        with self.sessions() as db:
            for code in codes:
                db.get(Country, code).cleared = cleared
            db.commit()

    def site(self, host: str, name: str, regno: str, **kw) -> Site:
        return Site(self.web, host, name, regno, **kw)

    # ---- running

    def lookup(self, *, case_id: str = "case-harness", case_owner: str = "analyst1",
               kinds: list[str] | None = None, **request) -> dict:
        with self.sessions() as db:
            row = Lookup(case_id=case_id, party_id=request.pop("party_id", None),
                         requested_by=case_owner, case_owner=case_owner,
                         request={**request, "requested_roles": ["analyst"]},
                         kinds=list(kinds or E.KINDS), status="running", entity={})
            db.add(row)
            db.commit()
            lookup_id = row.id
        self.engine.run(lookup_id)
        with self.sessions() as db:
            return db.get(Lookup, lookup_id).to_dict()

    # ---- reading back

    def requests(self) -> list[tuple[str, str]]:
        return [r for f in self.fetchers for r in f.requests]

    def rows(self, model, **where) -> list:
        with self.sessions() as db:
            q = select(model)
            for name, value in where.items():
                q = q.where(getattr(model, name) == value)
            return [r.to_dict() for r in db.scalars(q).all()]

    def fallbacks(self, lookup_id: str) -> list[dict]:
        return self.rows(Fallback, lookup_id=lookup_id)

    def receipts(self, lookup_id: str) -> list[dict]:
        return self.rows(Receipt, lookup_id=lookup_id)

    def reviews(self, lookup_id: str | None = None) -> list[dict]:
        return self.rows(ReviewItem, **({"lookup_id": lookup_id} if lookup_id else {}))

    def register(self) -> list[dict]:
        return self.rows(RegisterEntry)


def outcome(lookup: dict, kind: str) -> dict:
    return next(o for o in lookup["outcomes"] if o["kind"] == kind)


def distinct_name(seed: str) -> str:
    """A legal name nothing else in the suite uses."""
    letters = "".join(ch for ch in seed if ch in string.ascii_letters)
    return f"{letters.capitalize()} Maschinenbau AG"


# ------------------------------------------------------------------ SEC EDGAR

def _filing_html(cover: list[str], paragraph: str, chars: int) -> str:
    body = "".join(f"<p>{line}</p>" for line in cover)
    repeat = max(1, chars // len(paragraph) + 1)
    return f"<html><body>{body}" + f"<p>{paragraph}</p>" * repeat + "</body></html>"


@dataclass
class SecRegistrant:
    """A US registrant as SEC EDGAR serves it: the ticker table, the
    submissions document, and a 10-K, a 10-Q and a proxy statement."""
    web: Web
    cik: int
    ticker: str
    name: str

    @property
    def archive(self) -> str:
        return f"https://www.sec.gov/Archives/edgar/data/{self.cik}"

    def filing_url(self, accession: str, document: str) -> str:
        return f"{self.archive}/{accession.replace('-', '')}/{document}"

    def publish(self, *, submissions_status: int = 200) -> "SecRegistrant":
        tk = self.ticker.lower()
        filings = [
            ("10-Q", f"{self.cik:010d}-26-000031", "2026-08-05", "2026-06-30",
             f"{tk}-20260630.htm", "10-Q"),
            ("DEF 14A", f"{self.cik:010d}-26-000012", "2026-03-30", "", f"{tk}-def14a.htm",
             "DEF 14A"),
            ("10-K", f"{self.cik:010d}-26-000004", "2026-02-20", "2025-12-31",
             f"{tk}-20251231.htm", "10-K"),
        ]
        recent = {"form": [], "accessionNumber": [], "filingDate": [], "reportDate": [],
                  "primaryDocument": [], "primaryDocDescription": []}
        for form, acc, filed, period, doc, desc in filings:
            for key, value in zip(recent, (form, acc, filed, period, doc, desc)):
                recent[key].append(value)
        self.web.serve("https://www.sec.gov/files/company_tickers.json", json.dumps(
            {"0": {"cik_str": self.cik, "ticker": self.ticker, "title": self.name.upper()}}),
            content_type="application/json")
        self.web.serve(f"https://data.sec.gov/submissions/CIK{self.cik:010d}.json",
                       json.dumps({"cik": str(self.cik), "name": self.name,
                                   "filings": {"recent": recent}}),
                       status=submissions_status, content_type="application/json")
        upper = self.name.upper()
        self.web.serve(self.filing_url(filings[2][1], filings[2][4]), _filing_html(
            ["UNITED STATES SECURITIES AND EXCHANGE COMMISSION", "FORM 10-K",
             "ANNUAL REPORT PURSUANT TO SECTION 13 OR 15(d) OF THE SECURITIES EXCHANGE ACT",
             "For the fiscal year ended December 31, 2025", upper,
             "Report of Independent Registered Public Accounting Firm"],
            f"{self.name} designs and sells industrial control systems. Results of operations "
            "for the fiscal year ended December 31, 2025 are discussed in Item 7, and the "
            "consolidated balance sheets and statements of operations follow in Item 8. ",
            64_000))
        self.web.serve(self.filing_url(filings[0][1], filings[0][4]), _filing_html(
            ["UNITED STATES SECURITIES AND EXCHANGE COMMISSION", "FORM 10-Q",
             "QUARTERLY REPORT PURSUANT TO SECTION 13 OR 15(d)",
             "For the quarterly period ended June 30, 2026", upper],
            f"{self.name} condensed consolidated statements of operations for the three and "
            "six months ended June 30, 2026 (unaudited). ", 9_000))
        self.web.serve(self.filing_url(filings[1][1], filings[1][4]), _filing_html(
            ["SCHEDULE 14A", "PROXY STATEMENT", upper,
             "Notice of 2026 Annual Meeting of Stockholders"],
            "The board of directors, its committees and executive compensation for the fiscal "
            "year ended December 31, 2025 are described below. ", 9_000))
        return self
