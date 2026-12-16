"""The industry library's fake internet: publishers that put reports on their own
sites, re-upload hosts that copy them, and a search vendor that returns links.

Built on tests/retrieval_harness.py, so every request goes through a real
PoliteFetcher over httpx.MockTransport and only the far side is a fixture. The
industry search is the real SerpApi client (`industry.default_industry_search`),
wrapped only to count; the document filer is the harness's fake, or the real
document service where a test wires it (the JOIN test).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from urllib.parse import parse_qs, urlsplit

import httpx

from cam.services.retrieval import countries as C
from cam.services.retrieval import industry as I
from cam.services.retrieval.confirm import html_to_text, plain_words
from cam.services.retrieval.models import (IndustryLookup, LibraryEntry, LibraryLink,
                                           Receipt)
from tests.retrieval_harness import (TERMS_PERMITTED, Harness, Web, html_page, make_pdf,
                                     serp_body)

STEEL = {"industry_code": "steel", "industry_name": "Steel and Metals",
         "sector_code": "metals_mining", "sector_name": "Metals and Mining"}

ROBOTS_OPEN = "User-agent: *\nAllow: /\n"


def industry_pdf(title: str, year: int, *, pages: int = 12, publisher: str = "Ferrum Research",
                 subject: str = "steel", country: str = "") -> bytes:
    """A real PDF with a text layer: a cover naming the report, its period and
    its publisher, then `pages` pages of an industry report's body. Created in
    the month its cover says it was published, as a publisher's own PDF is."""
    cover = [title, f"Published by {publisher}, October {year}"]
    if country:
        cover.append(f"Market focus: {country}")
    body = (f"{subject.capitalize()} demand is forecast to grow in {year} as construction "
            f"recovers. Capacity utilisation, prices and trade flows for {subject} by region. ")
    return make_pdf(cover, body * 3, pages,
                    created=datetime(year, 10, 1, 9, 0, tzinfo=timezone.utc))


def _index_words(text: str) -> str:
    """A PHRASE index's words: case, punctuation and whitespace folded, DIGITS
    KEPT, as a phrase search reads a page. With every number taken out of the
    page before matching, a query whose phrase skipped the year inside a title
    still matched, and the landing check's queries were not tested for being
    phrases the page can contain (K-H4)."""
    return plain_words(text)


def _address_words(url: str) -> str:
    """The words a file's address spells, digits kept: its last segment."""
    last = (urlsplit(url).path.rstrip("/").rsplit("/", 1) or [""])[-1]
    return re.sub(r"\.(?:pdf|docx)$", "", last, flags=re.I)


@dataclass
class Publisher:
    """One publisher's own site: robots.txt, a landing page that links the
    report and its terms, the terms, and the report."""
    web: Web
    host: str
    title: str = "Global Steel Outlook 2026"
    year: int = 2026
    slug: str = "global-steel-outlook"
    name: str = "Ferrum Research"
    terms: str = TERMS_PERMITTED
    robots: str = ROBOTS_OPEN
    pages: int = 12
    country: str = ""
    extra: list = field(default_factory=list)

    @property
    def root(self) -> str:
        return f"https://{self.host}"

    @property
    def landing(self) -> str:
        return f"{self.root}/insights/{self.slug}/"

    @property
    def report(self) -> str:
        return f"{self.root}/files/{self.slug}-{self.year}.pdf"

    @property
    def terms_url(self) -> str:
        return f"{self.root}/legal/terms"

    def pdf(self) -> bytes:
        return industry_pdf(self.title, self.year, pages=self.pages, publisher=self.name,
                            country=self.country)

    def publish(self, *, report: bytes | None = None, landing_extra: str = "") -> "Publisher":
        self.web.serve(f"{self.root}/robots.txt", self.robots, content_type="text/plain")
        self.web.serve(self.landing, html_page(
            f"{self.title} — {self.name}", f"Our {self.title} is free to download.",
            landing_extra,
            links=[(self.report, f"Download the {self.title} (PDF)"),
                   ("/legal/terms", "Terms of use")]))
        self.web.serve(f"{self.root}/", html_page(
            self.name, "Independent research on metals markets.",
            links=[("/legal/terms", "Terms of use")]))
        self.web.serve(self.terms_url, html_page("Terms of use",
                                                  self.terms.format(name=self.name)))
        self.web.serve(self.report, report if report is not None else self.pdf(),
                       content_type="application/pdf")
        return self


class IndustryHarness(Harness):
    """The retrieval harness with the industry search counted, its results
    configurable, and the library's storage under the test's own directory."""

    def __init__(self, tmp_path, monkeypatch, **overrides):
        overrides.setdefault("data_dir", str(tmp_path / "data"))
        super().__init__(tmp_path, monkeypatch, **overrides)
        self.industry_results: list[str] | dict[str, list[str]] = []
        self.queries: list[str] = []
        # the landing check's site-restricted searches, apart from `queries`
        self.site_queries: list[str] = []
        # None: the fake index answers them; a list, or {words in the query:
        # links}, answers them instead; `site_status` refuses them alone
        self.site_results: list[str] | dict[str, list[str]] | None = None
        self.site_status: int | None = None
        self.calls["industry_search"] = 0
        self.collaborators.industry_search = self._industry_search
        self.industry_engine = I.IndustryEngine(self.settings, self.sessions, self.collaborators)

    def _industry_search(self, fetcher, **kw):
        self.calls["industry_search"] += 1
        return I.default_industry_search(self.settings)(fetcher, **kw)

    def _serpapi(self, request: httpx.Request) -> httpx.Response:
        if self.search_status is not None:
            return httpx.Response(self.search_status, json={"error": "refused"})
        query = parse_qs(urlsplit(str(request.url)).query).get("q", [""])[0]
        if query.startswith("site:"):
            self.site_queries.append(query)
            if self.site_status is not None:
                return httpx.Response(self.site_status, json={"error": "refused"})
            found = self.site_results
            if found is None:
                found = self._site_index(query)
            elif isinstance(found, dict):
                found = next((links for words, links in found.items() if words in query), [])
            return httpx.Response(200, json=serp_body(list(found)))
        if "filetype:pdf" not in query:
            return super()._serpapi(request)
        self.queries.append(query)
        results = self.industry_results
        if isinstance(results, dict):
            results = next((links for words, links in results.items() if words in query), [])
        return httpx.Response(200, json=serp_body(list(results)))

    def _site_index(self, query: str) -> list[str]:
        """A quoted query matches the pages whose visible text holds its
        phrase (`_index_words`); a file, by the words its address spells."""
        found = re.match(r'site:(\S+)\s+"([^"]*)"', query)
        if not found:
            return []
        domain, want = found.group(1).lower(), _index_words(found.group(2))
        if not want:
            return []
        links = []
        for url, page in self.web.pages.items():
            parts = urlsplit(url)
            if page.status != 200 or parts.path.endswith("/robots.txt") or \
                    C.registrable_domain(parts.hostname or "") != domain:
                continue
            if "html" in page.content_type:
                words = _index_words(html_to_text(page.body.decode("utf-8", "replace")))
            elif parts.path.lower().endswith((".pdf", ".docx")):
                words = _index_words(_address_words(url))
            else:
                continue
            if f" {want} " in f" {words} ":
                links.append(url)
        return links

    def publisher(self, host: str, **kw) -> Publisher:
        return Publisher(self.web, host, **kw)

    # ---- running

    def industry_lookup(self, *, case_id: str = "case-ind-a", case_owner: str = "analyst1",
                        country: str = "AE", refresh: bool = False,
                        max_reports: int | None = None, industry: dict | None = None) -> dict:
        industry = dict(industry or STEEL)
        with self.sessions() as db:
            row = IndustryLookup(case_id=case_id, case_owner=case_owner,
                                 requested_by=case_owner,
                                 industry_code=industry["industry_code"],
                                 industry_name=industry["industry_name"], country=country,
                                 request={"sector_code": industry["sector_code"],
                                          "sector_name": industry["sector_name"],
                                          "refresh": refresh, "max_reports": max_reports,
                                          "requested_roles": ["analyst"]},
                                 status="running")
            db.add(row)
            db.commit()
            lookup_id = row.id
        self.industry_engine.run(lookup_id)
        with self.sessions() as db:
            return db.get(IndustryLookup, lookup_id).to_dict()

    # ---- reading back

    def library(self, **where) -> list[dict]:
        return self.rows(LibraryEntry, **where)

    def links(self, **where) -> list[dict]:
        return self.rows(LibraryLink, **where)

    def industry_receipts(self, lookup_id: str | None = None) -> list[dict]:
        rows = self.rows(Receipt, route="industry_library")
        return [r for r in rows if lookup_id is None or r["lookup_id"] == lookup_id]

    def filed_into(self, case_id: str) -> list[dict]:
        return [d for d in self.filed if d["case_id"] == case_id]
