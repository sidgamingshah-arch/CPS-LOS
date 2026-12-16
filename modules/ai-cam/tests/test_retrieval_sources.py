"""The public sources the retrieval service identifies entities and fetches
filings from: GLEIF, the SerpApi market lookup, and the official feeds (SEC
EDGAR, Companies House, EDINET, OpenDART, and CVM, which is a candidate only).

There is no outbound network in the build container, so every source is
answered by httpx.MockTransport from the recorded-shape fixtures under
tests/fixtures/retrieval/, written to each service's documented API. These
tests prove the code against that documentation, not against the live
services; nothing here says a live service still answers as documented.

What every source is pinned on, because each is a different way for a
compliant tool to put the wrong thing in a credit file:

  * the happy path, against the documented request shape;
  * NOT FOUND is a plain answer ([] or None), and is never invented from an
    error: a 500 read as "no filing" tells the analyst the company publishes
    nothing;
  * a missing key or contact stops the source BEFORE anything is sent;
  * a Barrier raised by the fetcher (401, 403, 429) comes out of the source
    as the Barrier it is. Swallowed into "not found" it would turn a site
    declining us into a clean "nothing published", and the engine would not
    stop the entity as the hard boundary requires (spec §5);
  * the market lookup sends exactly one request, to SerpApi, and never one to
    a candidate it found (§5: finding a link is not visiting the site).
"""
from __future__ import annotations

import base64
import io
import json
import zipfile
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

import httpx
import pytest

from cam.services.retrieval import gleif, lookup
from cam.services.retrieval.feeds import (ANNUAL_KINDS, FEED_NAMES, KINDS, MARKUP_ARCHIVE, Feed,
                                          FeedUnavailable, feed_for, settings_like_from,
                                          unpack_markup_archive)
from cam.services.retrieval.feeds import base as feeds_base
from cam.services.retrieval.feeds.companies_house import company_number
from cam.services.retrieval.fetcher import (BARRIER_BLOCKED, BARRIER_LOGIN, BARRIER_RATE_LIMITED,
                                            Barrier, FetchError, PoliteFetcher)

FIX = Path(__file__).parent / "fixtures" / "retrieval"

CONTACT = "retrieval-desk@halvorsen-bank.example"
UA = f"CAM-Retrieval/1.0 (+{CONTACT})"

# Distinctive names, so a variable a developer has set in their own shell can
# never stand in for the one a test meant to leave unset.
CH_ENV, EDINET_ENV, DART_ENV = ("CAM_SOURCES_TEST_CH_KEY", "CAM_SOURCES_TEST_EDINET_KEY",
                                "CAM_SOURCES_TEST_DART_KEY")
CH_KEY = "ch-7f3c1a9e-5b2d-4e8f-9a61-0c4d2b7e8f13"
EDINET_KEY = "e4d2c1b0a9f8e7d6c5b4a3f2e1d0c9b8"
DART_KEY = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
SERP_KEY = "serp-4f1c9d2e7a3b5c8d"

SETTINGS = {"user_agent_contact": CONTACT, "companies_house_key_env": CH_ENV,
            "edinet_key_env": EDINET_ENV, "dart_key_env": DART_ENV, "edinet_scan_days": 160}

PDF = b"%PDF-1.7\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"


@pytest.fixture(autouse=True)
def feed_keys(monkeypatch):
    monkeypatch.setenv(CH_ENV, CH_KEY)
    monkeypatch.setenv(EDINET_ENV, EDINET_KEY)
    monkeypatch.setenv(DART_ENV, DART_KEY)


# ------------------------------------------------------------------ harness

Handler = Callable[[httpx.Request], httpx.Response]


class Web:
    """Answers each request from `routes` (URL without query -> handler) and
    records every request that reached it. 404 for anything unrouted, which is
    what a real service says to a URL that was built wrong."""

    def __init__(self, routes: dict[str, Handler]):
        self.routes = dict(routes)
        self.sent: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request)
        handler = self.routes.get(str(request.url).split("?")[0])
        if handler is None:
            return httpx.Response(404, json={"error": "not routed in this test"})
        return handler(request)

    def urls(self) -> list[str]:
        return [str(r.url).split("?")[0] for r in self.sent]

    def count(self, url: str) -> int:
        return self.urls().count(url)

    def hosts(self) -> set[str]:
        return {r.url.host for r in self.sent}


def fetcher_for(web: Web) -> PoliteFetcher:
    # No politeness interval: the interval is the fetcher's concern and is
    # tested there; here it would only make the EDINET scan take minutes.
    return PoliteFetcher(user_agent=UA, transport=httpx.MockTransport(web), min_interval=0.0)


def fixture(*parts: str) -> bytes:
    return FIX.joinpath(*parts).read_bytes()


def answer(content: bytes, content_type: str = "application/json", status: int = 200) -> Handler:
    return lambda request: httpx.Response(status, content=content,
                                          headers={"Content-Type": content_type})


def refuse(status: int) -> Handler:
    return lambda request: httpx.Response(status, json={"error": "refused"})


def zipped(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


# ------------------------------------------------------------------- GLEIF

GLEIF = "https://api.gleif.org/api/v1"
HALVORSEN_LEI = "2138004HMH9QX7RT2K02"
PELLUCID_LEI = "549300PVNI7Q3KD81Z19"
GLEIF_JSONAPI = "application/vnd.api+json"


def _gleif_search(request: httpx.Request) -> httpx.Response:
    """GLEIF's filter search, honouring the country filter as the service does,
    so a test that narrows by country is narrowed by the 'service', not only by
    the code under test."""
    params = request.url.params
    if params.get("filter[entity.registeredAs]") == "04821937":
        body = json.loads(fixture("gleif", "search_regno_halvorsen.json"))
    elif params.get("filter[entity.legalName]", "").upper() == "HALVORSEN MERIDIAN HOLDINGS PLC":
        body = json.loads(fixture("gleif", "search_name_halvorsen.json"))
    elif params.get("filter[entity.legalName]", "").upper() == "QUILLFEATHER TRADING LIMITED":
        body = json.loads(fixture("gleif", "search_name_quillfeather.json"))
    else:
        body = json.loads(fixture("gleif", "search_empty.json"))
    country = params.get("filter[entity.legalAddress.country]")
    if country:
        body["data"] = [item for item in body["data"]
                        if item["attributes"]["entity"]["legalAddress"]["country"] == country]
        body["meta"]["pagination"]["total"] = len(body["data"])
    return httpx.Response(200, content=json.dumps(body).encode(),
                          headers={"Content-Type": GLEIF_JSONAPI})


def gleif_routes() -> dict[str, Handler]:
    return {
        f"{GLEIF}/lei-records/{HALVORSEN_LEI}": answer(fixture("gleif", "lei_record_halvorsen.json"),
                                                       GLEIF_JSONAPI),
        f"{GLEIF}/lei-records/{PELLUCID_LEI}": answer(fixture("gleif", "lei_record_pellucid.json"),
                                                      GLEIF_JSONAPI),
        f"{GLEIF}/lei-records": _gleif_search,
    }


def test_gleif_by_lei_reads_the_documented_record():
    web = Web(gleif_routes())
    record = gleif.lookup_lei(fetcher_for(web), lei=HALVORSEN_LEI.lower())
    assert record is not None
    assert (record.lei, record.legal_name, record.country, record.registration_number,
            record.registration_authority, record.status, record.registration_status) == (
        HALVORSEN_LEI, "HALVORSEN MERIDIAN HOLDINGS PLC", "GB", "04821937", "RA000585",
        "ACTIVE", "ISSUED")
    assert record.other_names == ["Halvorsen Meridian"]
    assert web.urls() == [f"{GLEIF}/lei-records/{HALVORSEN_LEI}"]
    assert web.sent[0].headers["accept"] == GLEIF_JSONAPI


def test_gleif_country_is_the_jurisdictions_iso2_not_its_subdivision():
    # GLEIF writes a US state jurisdiction as "US-DE". Taken whole it is no
    # country in the routing table, and a US entity would stop as "unknown".
    record = gleif.lookup_lei(fetcher_for(Web(gleif_routes())), lei=PELLUCID_LEI)
    assert record.country == "US" and record.jurisdiction == "US-DE"


def test_gleif_unknown_lei_is_none_and_is_not_followed_by_a_name_search():
    # An LEI is authoritative. A 404 for it followed by a name search could
    # return a different entity under a similar name.
    routes = gleif_routes()
    unknown = "5493001KJTIIGC8Y1R12"
    assert gleif.valid_lei(unknown)
    routes[f"{GLEIF}/lei-records/{unknown}"] = answer(fixture("gleif", "not_found.json"),
                                                      GLEIF_JSONAPI, status=404)
    web = Web(routes)
    assert gleif.lookup_lei(fetcher_for(web), lei=unknown,
                            legal_name="HALVORSEN MERIDIAN HOLDINGS PLC") is None
    assert web.urls() == [f"{GLEIF}/lei-records/{unknown}"]


def test_gleif_a_mistyped_lei_sends_nothing():
    web = Web(gleif_routes())
    assert gleif.lookup_lei(fetcher_for(web), lei="2138004HMH9QX7RT2K03") is None
    assert web.sent == []


def test_gleif_by_registration_number_filters_on_registered_as_and_country():
    web = Web(gleif_routes())
    record = gleif.lookup_lei(fetcher_for(web), registration_number=" 04821937 ", country="gb")
    assert record is not None and record.lei == HALVORSEN_LEI
    params = web.sent[0].url.params
    assert params["filter[entity.registeredAs]"] == "04821937"
    assert params["filter[entity.legalAddress.country]"] == "GB"
    assert params["page[size]"] == str(gleif.PAGE_SIZE)


def test_gleif_by_name_takes_the_exact_name_and_never_a_lookalike():
    # The fixture's search returns "...HOLDING PLC" (registration 09917733)
    # first and "...HOLDINGS PLC" second. Taking the first hit would put a
    # different company's annual report in the case.
    record = gleif.lookup_lei(fetcher_for(Web(gleif_routes())),
                              legal_name="Halvorsen Meridian Holdings plc")
    assert record is not None
    assert (record.lei, record.registration_number) == (HALVORSEN_LEI, "04821937")


def test_gleif_the_same_name_in_two_countries_is_ambiguous_until_the_country_decides():
    fetcher = fetcher_for(Web(gleif_routes()))
    assert gleif.lookup_lei(fetcher, legal_name="Quillfeather Trading Limited") is None
    record = gleif.lookup_lei(fetcher, legal_name="Quillfeather Trading Limited", country="IE")
    assert record is not None and record.country == "IE" and record.registration_number == "654321"


def test_gleif_more_matches_than_one_page_shows_is_ambiguous():
    body = json.loads(fixture("gleif", "search_name_quillfeather.json"))
    body["data"] = body["data"][:1]
    body["meta"]["pagination"]["total"] = 75
    routes = gleif_routes()
    routes[f"{GLEIF}/lei-records"] = answer(json.dumps(body).encode(), GLEIF_JSONAPI)
    assert gleif.lookup_lei(fetcher_for(Web(routes)),
                            legal_name="Quillfeather Trading Limited") is None


def test_gleif_a_registration_number_miss_falls_back_to_the_name():
    web = Web(gleif_routes())
    record = gleif.lookup_lei(fetcher_for(web), registration_number="77777777",
                              legal_name="HALVORSEN MERIDIAN HOLDINGS PLC")
    assert record is not None and record.lei == HALVORSEN_LEI
    assert len(web.sent) == 2


def test_gleif_not_found_is_none():
    web = Web(gleif_routes())
    assert gleif.lookup_lei(fetcher_for(web), legal_name="Nonesuch Ventures Holdings Ltd") is None
    assert len(web.sent) == 1
    assert gleif.lookup_lei(fetcher_for(web)) is None      # nothing to look up: nothing sent
    assert len(web.sent) == 1


@pytest.mark.parametrize("handler", [refuse(500), answer(b"<html>gateway</html>", "text/html"),
                                     answer(b'{"data": {}}', GLEIF_JSONAPI)],
                         ids=["server-error", "not-json", "search-without-array"])
def test_gleif_an_error_is_raised_never_read_as_no_lei(handler):
    # "No LEI" is ordinary and the engine carries on with the analyst's name.
    # A GLEIF outage read as one would identify nobody and say so as if true.
    routes = gleif_routes()
    routes[f"{GLEIF}/lei-records"] = handler
    with pytest.raises(FetchError):
        gleif.lookup_lei(fetcher_for(Web(routes)), legal_name="HALVORSEN MERIDIAN HOLDINGS PLC")


# ---------------------------------------------------------- market lookup

SERP = "https://serpapi.com/search"


def serp_routes(name: str = "organic.json") -> dict[str, Handler]:
    return {SERP: answer(fixture("serpapi", name))}


def _serp(fetcher: PoliteFetcher, **overrides):
    args = {"api_url": SERP, "api_key": SERP_KEY, "engine": "google",
            "legal_name": "Halvorsen Meridian Holdings PLC", "identifier": "04821937",
            "kind": "annual_report", "gl": "uk", "hl": "en"}
    args.update(overrides)
    return lookup.market_lookup(fetcher, **args)


def test_market_lookup_returns_candidate_links_and_visits_none_of_them():
    web = Web(serp_routes())
    fetcher = fetcher_for(web)
    found = _serp(fetcher)
    assert [(c.url, c.host, c.is_pdf) for c in found] == [
        ("https://www.halvorsen-meridian.com/investors/annual-report-2025.pdf",
         "www.halvorsen-meridian.com", True),
        ("https://www.londonstockexchange.com/news-article/HMH/annual-financial-report/17012345",
         "www.londonstockexchange.com", False),
        ("https://www.halvorsen-meridian.com/investors/results-centre",
         "www.halvorsen-meridian.com", False),
    ]
    assert found[0].title == "Annual Report and Accounts 2025 - Halvorsen Meridian"
    # Spec §5: the lookup only finds. One request, to the search vendor, and
    # not one to any host a candidate names.
    assert web.urls() == [SERP] and web.hosts() == {"serpapi.com"}
    params = web.sent[0].url.params
    assert params["q"] == '"Halvorsen Meridian Holdings PLC" "04821937" "annual report"'
    assert (params["engine"], params["gl"], params["hl"], params["num"]) == ("google", "uk", "en", "10")
    assert params["api_key"] == SERP_KEY
    # ...and the key, which SerpApi only takes as a parameter, is masked in
    # everything the fetcher keeps.
    assert SERP_KEY not in repr(fetcher.requests)


def test_market_lookup_has_a_search_phrase_for_every_kind():
    assert set(lookup.PHRASES) == set(KINDS)
    every_phrase = {phrase.lower() for phrases in lookup.PHRASES.values() for phrase in phrases}
    # contract amendment B, by name
    assert {"earnings call transcript", "sustainability report", "esg report", "credit rating",
            "offering circular", "prospectus", "quarterly report", "half-year report",
            "results announcement", "results press release", "corporate governance report",
            "annual report", "investor presentation"} <= every_phrase


@pytest.mark.parametrize("kind", KINDS)
def test_market_lookup_searches_each_kind_by_its_own_words_in_one_request(kind):
    web = Web(serp_routes())
    _serp(fetcher_for(web), kind=kind)
    query = web.sent[0].url.params["q"]
    assert len(web.sent) == 1
    for phrase in lookup.PHRASES[kind]:
        assert f'"{phrase}"' in query
    if len(lookup.PHRASES[kind]) > 1:
        assert " OR " in query


def test_market_lookup_an_unknown_kind_is_refused_before_sending():
    web = Web(serp_routes())
    with pytest.raises(ValueError):
        _serp(fetcher_for(web), kind="annual_reports")
    assert web.sent == []


def test_market_lookup_a_quote_in_the_name_cannot_unquote_the_query():
    query = lookup.build_query('The "Quill" Group plc', "", "annual_report")
    assert query == '"The Quill Group plc" "annual report"'


def test_market_lookup_without_a_key_is_unavailable_and_sends_nothing():
    web = Web(serp_routes())
    with pytest.raises(lookup.LookupUnavailable) as raised:
        _serp(fetcher_for(web), api_key="")
    assert raised.value.reason and web.sent == []


def test_market_lookup_a_search_that_found_nothing_is_an_empty_list():
    # SerpApi reports zero results as an `error` with status "Success".
    assert _serp(fetcher_for(Web(serp_routes("no_results.json")))) == []


@pytest.mark.parametrize("handler", [answer(fixture("serpapi", "error.json")), refuse(500),
                                     answer(b"<html>proxy error</html>", "text/html")],
                         ids=["vendor-error", "server-error", "not-json"])
def test_market_lookup_a_search_that_did_not_run_is_unavailable_never_no_results(handler):
    # The resolver's rule, kept: "could not search" read as "searched and found
    # nothing" would send every entity to an analyst as "no candidate".
    with pytest.raises(lookup.LookupUnavailable) as raised:
        _serp(fetcher_for(Web({SERP: handler})))
    # No key and no URL in a reason that is stored and shown to analysts.
    assert SERP_KEY not in raised.value.reason and "serpapi.com" not in raised.value.reason


# ---------------------------------------------------------------- SEC EDGAR

TICKERS = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS = "https://data.sec.gov/submissions"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
PVNI_10K = f"{ARCHIVES}/1876543/000187654326000012/pvni-20251231.htm"
PVNI_10Q = f"{ARCHIVES}/1876543/000187654326000044/pvni-20260630.htm"
PVNI_PROXY = f"{ARCHIVES}/1876543/000119312526104477/d418877ddef14a.htm"
OSKN_20F = f"{ARCHIVES}/1765432/000176543226000008/oskn-20251231x20f.htm"
PELLUCID = {"legal_name": "PELLUCID VANE INDUSTRIES, INC.", "lei": PELLUCID_LEI, "country": "US",
            "registration_number": "4471902", "stock_code": "PVNI"}


def _filing(title: str) -> bytes:
    return (f"<html><head><title>{title}</title></head><body><p>Pellucid Vane Industries, "
            f"Inc.</p><p>{title}</p></body></html>").encode()


def sec_routes() -> dict[str, Handler]:
    return {
        TICKERS: answer(fixture("sec", "company_tickers.json")),
        f"{SUBMISSIONS}/CIK0001876543.json": answer(fixture("sec", "submissions_CIK0001876543.json")),
        f"{SUBMISSIONS}/CIK0001765432.json": answer(fixture("sec", "submissions_CIK0001765432.json")),
        PVNI_10K: answer(fixture("sec", "pvni-20251231.htm"), "text/html"),
        PVNI_10Q: answer(_filing("FORM 10-Q"), "text/html"),
        PVNI_PROXY: answer(_filing("SCHEDULE 14A PROXY STATEMENT"), "text/html"),
        OSKN_20F: answer(_filing("FORM 20-F"), "text/html"),
    }


def _sec(contact: str = CONTACT):
    return feed_for("sec_edgar", settings_like={**SETTINGS, "user_agent_contact": contact})


def test_sec_ticker_to_cik_to_the_latest_10k_10q_and_proxy():
    web = Web(sec_routes())
    documents = _sec().fetch(fetcher_for(web), PELLUCID, [])
    assert web.urls() == [TICKERS, f"{SUBMISSIONS}/CIK0001876543.json",
                          PVNI_10K, PVNI_10Q, PVNI_PROXY]
    annual, interim, proxy = documents
    # The 10-K is BOTH kinds, from one download: filed once, never twice.
    assert annual.kinds == ["annual_report", "audited_financials"]
    assert (annual.form, annual.reference, annual.period, annual.filed_at) == (
        "10-K", "0001876543-26-000012", "2025-12-31", "2026-02-26")
    assert annual.url == PVNI_10K and annual.filename == "pvni-20251231.htm"
    assert annual.content == fixture("sec", "pvni-20251231.htm")
    assert annual.content_type == "text/html" and annual.feed == "sec_edgar"
    # The latest 10-Q, not the earlier one.
    assert (interim.kinds, interim.form, interim.period) == (["interim_report"], "10-Q", "2026-06-30")
    assert (proxy.kinds, proxy.form) == (["governance_report"], "DEF 14A")
    # SEC's fair-access policy: every request names the operator and contact.
    assert {r.headers["user-agent"] for r in web.sent} == {UA}


def test_sec_never_takes_an_amendment_as_the_annual_report():
    # The fixture's 10-K/A was filed after the 10-K. An amendment is often
    # Part III alone; as "the latest 10-K" it would replace the annual report
    # with a cover page and a signature block.
    web = Web(sec_routes())
    documents = _sec().fetch(fetcher_for(web), PELLUCID, ["annual_report"])
    assert [d.form for d in documents] == ["10-K"]
    assert documents[0].kinds == ["annual_report"]
    assert f"{ARCHIVES}/1876543/000187654326000027/pvni-20251231a.htm" not in web.urls()


def test_sec_a_foreign_private_issuer_is_served_its_20f():
    entity = {"legal_name": "Ostrava Kinetic N.V.", "country": "US", "stock_code": "OSKN"}
    documents = _sec().fetch(fetcher_for(Web(sec_routes())), entity, ["audited_financials"])
    assert [(d.form, d.kinds, d.url) for d in documents] == [("20-F", ["audited_financials"], OSKN_20F)]


def test_sec_a_kind_the_feed_does_not_carry_sends_nothing():
    # Amendment B's routing: the engine sends an ESG report to the company-site
    # route because `carries` says EDGAR does not hold one. Asking EDGAR anyway
    # would be a request for nothing.
    web = Web(sec_routes())
    feed = _sec()
    assert "esg_report" not in feed.carries
    assert feed.fetch(fetcher_for(web), PELLUCID, ["esg_report", "earnings_call"]) == []
    assert web.sent == []


def test_sec_a_stock_code_that_is_a_cik_skips_the_ticker_table():
    web = Web(sec_routes())
    documents = _sec().fetch(fetcher_for(web), {**PELLUCID, "stock_code": "1876543"},
                             ["annual_report"])
    assert TICKERS not in web.urls() and documents[0].form == "10-K"


def test_sec_share_class_spelling_and_name_resolve_the_same_registrant():
    for entity in ({**PELLUCID, "stock_code": "pvni.p"}, {**PELLUCID, "stock_code": ""}):
        documents = _sec().fetch(fetcher_for(Web(sec_routes())), entity, ["annual_report"])
        assert documents[0].reference == "0001876543-26-000012"


def test_sec_entity_not_found_is_an_empty_list():
    web = Web(sec_routes())
    assert _sec().fetch(fetcher_for(web), {"legal_name": "Nonesuch Harbour Systems Inc.",
                                           "stock_code": "NHSX"}, []) == []
    assert web.urls() == [TICKERS]
    # A CIK EDGAR does not know: submissions answers 404.
    assert _sec().fetch(fetcher_for(Web(sec_routes())), {"stock_code": "1999999"}, []) == []


def test_sec_a_name_two_registrants_share_is_not_guessed():
    web = Web(sec_routes())
    assert _sec().fetch(fetcher_for(web), {"legal_name": "Twin Lantern Corporation"}, []) == []
    assert web.urls() == [TICKERS]


@pytest.mark.parametrize("contact", ["", "the retrieval desk", "other-desk@halvorsen-bank.example"],
                         ids=["no-contact", "not-an-email", "not-in-the-user-agent"])
def test_sec_without_the_operator_contact_in_the_user_agent_sends_nothing(contact):
    # Without this, SEC answers 403, the fetcher rightly calls it a block, and
    # every US entity lands with an analyst as "SEC blocked us" when the fix is
    # one setting.
    web = Web(sec_routes())
    with pytest.raises(FeedUnavailable) as raised:
        _sec(contact).fetch(fetcher_for(web), PELLUCID, [])
    assert "contact" in raised.value.reason and web.sent == []


def test_sec_a_server_error_is_unavailable_never_not_found():
    routes = sec_routes()
    routes[f"{SUBMISSIONS}/CIK0001876543.json"] = refuse(500)
    with pytest.raises(FeedUnavailable):
        _sec().fetch(fetcher_for(Web(routes)), PELLUCID, [])


def test_sec_a_later_failure_keeps_the_annual_report_already_downloaded():
    routes = sec_routes()
    routes[PVNI_10Q] = refuse(500)
    with pytest.raises(FeedUnavailable) as raised:
        _sec().fetch(fetcher_for(Web(routes)), PELLUCID, [])
    assert [d.form for d in raised.value.documents] == ["10-K"]


def test_sec_a_ticker_table_that_is_not_the_documented_object_is_unavailable():
    routes = sec_routes()
    routes[TICKERS] = answer(b"[]")
    with pytest.raises(FeedUnavailable):
        _sec().fetch(fetcher_for(Web(routes)), PELLUCID, [])


# ---------------------------------------------------------- Companies House

CH_API = "https://api.company-information.service.gov.uk"
CH_DOCS = "https://document-api.company-information.service.gov.uk"
CH_DOC_ID = "Hm3QkX9vT0aB1cD2eF3gH4iJ5kL6mN7oP8qR9sT0uV1w"
CH_HISTORY = f"{CH_API}/company/04821937/filing-history"
CH_METADATA = f"{CH_DOCS}/document/{CH_DOC_ID}"
CH_CONTENT = f"{CH_METADATA}/content"
CH_STORE = (f"https://document-api-images-live.ch.gov.uk.s3.eu-west-2.amazonaws.com/docs/"
            f"{CH_DOC_ID}/application-pdf")
CH_SIGNED = (f"{CH_STORE}?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires=60"
             "&X-Amz-Signature=5f1d0c2b9e8a7f6e")
HALVORSEN = {"legal_name": "HALVORSEN MERIDIAN HOLDINGS PLC", "lei": HALVORSEN_LEI,
             "country": "GB", "registration_number": "4821937", "stock_code": "HMH"}


def ch_routes() -> dict[str, Handler]:
    return {
        CH_HISTORY: answer(fixture("companies_house", "filing_history_04821937.json")),
        f"{CH_API}/company/13579246/filing-history":
            answer(fixture("companies_house", "filing_history_13579246.json")),
        CH_METADATA: answer(fixture("companies_house", "document_metadata.json")),
        # The documented behaviour: the content endpoint redirects to a signed
        # link on the storage host.
        CH_CONTENT: lambda request: httpx.Response(302, headers={"Location": CH_SIGNED}),
        CH_STORE: answer(PDF, "application/pdf"),
    }


def _ch(**settings):
    return feed_for("companies_house", settings_like={**SETTINGS, **settings})


def test_companies_house_filing_history_to_metadata_to_content():
    web = Web(ch_routes())
    fetcher = fetcher_for(web)
    (document,) = _ch().fetch(fetcher, HALVORSEN, [])
    assert web.urls() == [CH_HISTORY, CH_METADATA, CH_CONTENT, CH_STORE]
    assert web.sent[0].url.params["category"] == "accounts"
    assert document.kinds == list(ANNUAL_KINDS)
    assert document.content == PDF and document.content_type == "application/pdf"
    # The latest period's group accounts, not an older year's.
    assert (document.period, document.filed_at, document.form, document.page_count) == (
        "2025-12-31", "2026-09-18", "AA", 212)
    assert document.reference == "MzQ1Njc4OTAxMmFkaXF6a2N4"
    assert document.url == CH_CONTENT
    # The receipt keeps where the bytes came from, not the signature that
    # lapses in a minute.
    assert document.final_url == CH_STORE
    assert document.title == "Group accounts made up to 2025-12-31"


def test_companies_house_key_is_basic_auth_and_never_reaches_the_storage_host():
    web = Web(ch_routes())
    _ch().fetch(fetcher_for(web), HALVORSEN, ["annual_report"])
    basic = "Basic " + base64.b64encode(f"{CH_KEY}:".encode()).decode()
    by_url = {str(r.url).split("?")[0]: r for r in web.sent}
    for url in (CH_HISTORY, CH_METADATA, CH_CONTENT):
        assert by_url[url].headers["authorization"] == basic
    assert "authorization" not in by_url[CH_STORE].headers
    assert by_url[CH_CONTENT].headers["accept"] == "application/pdf"
    assert all(CH_KEY not in str(r.url) for r in web.sent)


def test_companies_house_the_contract_spelling_of_the_key_setting_is_a_name_too():
    settings = {k: v for k, v in SETTINGS.items() if k != "companies_house_key_env"}
    feed = feed_for("companies_house", settings_like={**settings, "companies_house_key": CH_ENV})
    assert len(feed.fetch(fetcher_for(Web(ch_routes())), HALVORSEN, [])) == 1


def test_companies_house_carries_accounts_only():
    web = Web(ch_routes())
    assert _ch().carries == frozenset(ANNUAL_KINDS)
    assert _ch().fetch(fetcher_for(web), HALVORSEN, ["interim_report", "esg_report"]) == []
    assert web.sent == []


def test_companies_house_without_a_key_sends_nothing_and_names_the_variable(monkeypatch):
    monkeypatch.delenv(CH_ENV)
    web = Web(ch_routes())
    with pytest.raises(FeedUnavailable) as raised:
        _ch().fetch(fetcher_for(web), HALVORSEN, [])
    assert CH_ENV in raised.value.reason and web.sent == []


def test_a_key_value_put_where_its_name_belongs_is_never_echoed():
    # NFR-06: settings carry the variable's NAME. A caller that passes the key
    # itself must not see it quoted back in a fallback reason that is stored
    # and shown to analysts. DART's keys are lower-case hex and look like an
    # identifier, which is exactly the case a loose check would let through.
    for feed_name, setting, value in (("companies_house", "companies_house_key", CH_KEY),
                                      ("dart", "dart_key", DART_KEY),
                                      ("edinet", "edinet_key", EDINET_KEY)):
        feed = feed_for(feed_name, settings_like={"user_agent_contact": CONTACT, setting: value})
        web = Web({})
        with pytest.raises(FeedUnavailable) as raised:
            feed.fetch(fetcher_for(web), {**HALVORSEN, "stock_code": "389870"}, ["annual_report"])
        assert value not in raised.value.reason and web.sent == []


def test_companies_house_unknown_company_is_an_empty_list():
    web = Web(ch_routes())
    assert _ch().fetch(fetcher_for(web), {**HALVORSEN, "registration_number": "09999999"}, []) == []
    assert len(web.sent) == 1


def test_companies_house_micro_and_dormant_accounts_are_not_the_annual_report():
    web = Web(ch_routes())
    assert _ch().fetch(fetcher_for(web), {**HALVORSEN, "registration_number": "13579246"}, []) == []
    assert web.urls() == [f"{CH_API}/company/13579246/filing-history"]


def test_companies_house_without_a_company_number_does_not_search_by_name():
    web = Web(ch_routes())
    assert _ch().fetch(fetcher_for(web), {**HALVORSEN, "registration_number": ""}, []) == []
    assert web.sent == []


def test_company_number_is_written_as_the_register_writes_it():
    assert company_number("4821937") == "04821937"
    assert company_number("sc 123456") == "SC123456"
    assert company_number("OC-301234") == "OC301234"
    assert company_number("04821937/2") == "" and company_number(None) == ""


def test_companies_house_a_server_error_is_unavailable_never_not_found():
    routes = ch_routes()
    routes[CH_METADATA] = refuse(500)
    with pytest.raises(FeedUnavailable):
        _ch().fetch(fetcher_for(Web(routes)), HALVORSEN, [])


def test_companies_house_content_that_is_not_the_format_asked_for_is_unavailable():
    routes = ch_routes()
    routes[CH_STORE] = answer(b'{"error": "not available"}')
    with pytest.raises(FeedUnavailable):
        _ch().fetch(fetcher_for(Web(routes)), HALVORSEN, [])


# --------------------------------------------------------------------- EDINET

EDINET = "https://api.edinet-fsa.go.jp/api/v2"
EDINET_LIST = f"{EDINET}/documents.json"
TODAY_IN_JAPAN = date(2026, 11, 20)
HOKUSHIN = {"legal_name": "北辰精機株式会社", "country": "JP", "stock_code": "9417",
            "registration_number": ""}


def _edinet_list(request: httpx.Request) -> httpx.Response:
    day = request.url.params["date"]
    path = FIX / "edinet" / f"documents_{day}.json"
    if path.exists():
        return httpx.Response(200, content=path.read_bytes(),
                              headers={"Content-Type": "application/json; charset=utf-8"})
    return httpx.Response(200, json={
        "metadata": {"title": "提出された書類を把握するためのAPI",
                     "parameter": {"date": day, "type": "2"}, "resultset": {"count": 0},
                     "processDateTime": f"{day} 18:01", "status": "200", "message": "OK"},
        "results": []})


def _edinet_document(request: httpx.Request) -> httpx.Response:
    if request.url.params.get("type") != "2":
        return httpx.Response(200, json={"metadata": {"status": "400", "message": "Bad Request"}})
    return httpx.Response(200, content=PDF, headers={"Content-Type": "application/pdf"})


def edinet_routes() -> dict[str, Handler]:
    routes: dict[str, Handler] = {EDINET_LIST: _edinet_list}
    for doc_id in ("S100Y3K8", "S100Y4M5", "S100Y4M9", "S100Y9W1", "S100Z111", "S100Z7Q2"):
        routes[f"{EDINET}/documents/{doc_id}"] = _edinet_document
    return routes


def _edinet(scan_days: int = 160):
    from cam.services.retrieval.feeds.edinet import EdinetFeed
    return EdinetFeed(settings_like={**SETTINGS, "edinet_scan_days": scan_days},
                      today=lambda: TODAY_IN_JAPAN)


def _days(web: Web) -> list[str]:
    return [r.url.params["date"] for r in web.sent if str(r.url).startswith(EDINET_LIST)]


def test_edinet_scans_back_by_date_and_takes_the_annual_and_semi_annual_reports():
    web = Web(edinet_routes())
    fetcher = fetcher_for(web)
    annual, interim = _edinet().fetch(fetcher, HOKUSHIN, [])
    days = _days(web)
    # Day by day from today, and no further back than the annual report: the
    # scan stops once every group asked for has been found.
    assert days[0] == "2026-11-20" and days[-1] == "2026-06-25"
    assert len(days) == (TODAY_IN_JAPAN - date(2026, 6, 25)).days + 1
    assert all(r.url.params["type"] == "2" for r in web.sent)
    # 06-26's annual report was withdrawn and 06-25's 130 is an amendment;
    # neither is the annual report.
    assert (annual.reference, annual.form, annual.kinds) == ("S100Y4M5", "120", list(ANNUAL_KINDS))
    assert (interim.reference, interim.form, interim.kinds) == ("S100Z7Q2", "160", ["interim_report"])
    assert annual.content == PDF and annual.content_type == "application/pdf"
    assert (annual.period, annual.filed_at) == ("2026-03-31", "2026-06-25 15:30")
    assert web.urls()[-2:] == [f"{EDINET}/documents/S100Y4M5", f"{EDINET}/documents/S100Z7Q2"]
    # The key is a query parameter. It is in no URL a receipt records.
    for document in (annual, interim):
        assert EDINET_KEY not in document.url and "Subscription-Key" not in document.url
    assert EDINET_KEY not in repr(fetcher.requests)
    assert all(r.url.params["Subscription-Key"] == EDINET_KEY for r in web.sent)


@pytest.mark.parametrize("entity", [
    {"stock_code": "6123"}, {"stock_code": "61230"},
    {"registration_number": "E01234"}, {"registration_number": "3010001012345"}],
    ids=["stock-code", "sec-code", "edinet-code", "corporate-number"])
def test_edinet_matches_the_filer_on_an_identifier(entity):
    documents = _edinet().fetch(fetcher_for(Web(edinet_routes())),
                                {"legal_name": "Towa Keisoku K.K.", **entity}, ["annual_report"])
    assert [d.reference for d in documents] == ["S100Y3K8"]


def test_edinet_asked_for_the_annual_report_only_downloads_only_that():
    web = Web(edinet_routes())
    documents = _edinet().fetch(fetcher_for(web), HOKUSHIN, ["audited_financials"])
    assert [(d.reference, d.kinds) for d in documents] == [("S100Y4M5", ["audited_financials"])]
    assert f"{EDINET}/documents/S100Z7Q2" not in web.urls()


def test_edinet_not_found_within_the_window_is_an_empty_list_after_a_bounded_scan():
    web = Web(edinet_routes())
    assert _edinet(scan_days=7).fetch(fetcher_for(web), {"stock_code": "1301"}, []) == []
    assert _days(web) == [(TODAY_IN_JAPAN - timedelta(days=n)).isoformat() for n in range(7)]


def test_edinet_a_name_alone_is_not_matched_and_sends_nothing():
    # filerName is Japanese and the analyst's legal name usually is not; a
    # match on it would be a guess.
    web = Web(edinet_routes())
    assert _edinet().fetch(fetcher_for(web), {"legal_name": "Hokushin Seiki K.K."}, []) == []
    assert web.sent == []


def test_edinet_without_a_key_sends_nothing(monkeypatch):
    monkeypatch.delenv(EDINET_ENV)
    web = Web(edinet_routes())
    with pytest.raises(FeedUnavailable) as raised:
        _edinet().fetch(fetcher_for(web), HOKUSHIN, [])
    assert EDINET_ENV in raised.value.reason and web.sent == []


@pytest.mark.parametrize("name", ["invalid_key.json", "bad_request.json"])
def test_edinet_a_refusal_in_the_body_is_unavailable_never_a_day_without_filings(name):
    # EDINET reports a bad key or request in the body. Read past, a whole scan
    # of refusals would say the company files nothing on EDINET.
    routes = edinet_routes()
    routes[EDINET_LIST] = answer(fixture("edinet", name))
    web = Web(routes)
    with pytest.raises(FeedUnavailable) as raised:
        _edinet().fetch(fetcher_for(web), HOKUSHIN, [])
    assert "status" in raised.value.reason and EDINET_KEY not in raised.value.reason
    assert len(web.sent) == 1


def test_edinet_a_document_that_comes_back_as_json_is_not_filed_as_the_report():
    routes = edinet_routes()
    routes[f"{EDINET}/documents/S100Y4M5"] = answer(b'{"metadata": {"status": "404"}}')
    with pytest.raises(FeedUnavailable) as raised:
        _edinet().fetch(fetcher_for(Web(routes)), HOKUSHIN, [])
    assert raised.value.documents == []


def test_edinet_a_server_error_is_unavailable_never_not_found():
    routes = edinet_routes()
    routes[EDINET_LIST] = refuse(500)
    with pytest.raises(FeedUnavailable):
        _edinet().fetch(fetcher_for(Web(routes)), HOKUSHIN, [])


@pytest.mark.parametrize("days", [0, 551, "a while"])
def test_edinet_a_scan_window_out_of_range_is_a_configuration_fault(days):
    with pytest.raises(FeedUnavailable):
        feed_for("edinet", settings_like={**SETTINGS, "edinet_scan_days": days})


# ---------------------------------------------------------------------- DART

DART = "https://opendart.fss.or.kr/api"
DART_CORP_CODES = f"{DART}/corpCode.xml"
DART_LIST = f"{DART}/list.json"
DART_DOCUMENT = f"{DART}/document.xml"
TODAY_IN_KOREA = date(2026, 10, 27)
HANBIT = {"legal_name": "HANBIT PRECISION CO.,LTD.", "country": "KR", "stock_code": "389870",
          "registration_number": ""}
HANBIT_INTERIM = ('<?xml version="1.0" encoding="utf-8"?><DOCUMENT><DOCUMENT-NAME ACODE="11012">'
                  '반기보고서</DOCUMENT-NAME><BODY><P>주식회사 한빛정밀</P></BODY></DOCUMENT>').encode()


def _dart_list(request: httpx.Request) -> httpx.Response:
    detail = request.url.params["pblntf_detail_ty"]
    if request.url.params.get("corp_code") != "01734567":
        return httpx.Response(200, content=fixture("dart", "no_data.json"),
                              headers={"Content-Type": "application/json"})
    return httpx.Response(200, content=fixture("dart", f"list_{detail}.json"),
                          headers={"Content-Type": "application/json"})


def _dart_document(request: httpx.Request) -> httpx.Response:
    rcept_no = request.url.params["rcept_no"]
    if rcept_no == "20260317000412":
        members = {"20260317000412_00760.xml": fixture("dart", "20260317000412_00760.xml"),
                   "20260317000412.xml": fixture("dart", "20260317000412.xml")}
    elif rcept_no == "20260814001234":
        members = {"20260814001234.xml": HANBIT_INTERIM}
    else:
        return httpx.Response(200, content=fixture("dart", "no_file.xml"),
                              headers={"Content-Type": "application/xml"})
    return httpx.Response(200, content=zipped(members),
                          headers={"Content-Type": "application/x-msdownload"})


def dart_routes() -> dict[str, Handler]:
    return {
        DART_CORP_CODES: answer(zipped({"CORPCODE.xml": fixture("dart", "CORPCODE.xml")}),
                                "application/x-msdownload"),
        DART_LIST: _dart_list,
        DART_DOCUMENT: _dart_document,
    }


def _dart():
    from cam.services.retrieval.feeds.dart import DartFeed
    return DartFeed(settings_like=SETTINGS, today=lambda: TODAY_IN_KOREA)


def test_dart_corp_code_to_business_report_and_the_later_interim():
    web = Web(dart_routes())
    fetcher = fetcher_for(web)
    annual, interim = _dart().fetch(fetcher, HANBIT, [])
    lists = [r.url.params["pblntf_detail_ty"] for r in web.sent if str(r.url).startswith(DART_LIST)]
    assert lists == ["A001", "A002", "A003"]
    assert all(r.url.params["corp_code"] == "01734567" and r.url.params["last_reprt_at"] == "Y"
               for r in web.sent if str(r.url).startswith(DART_LIST))
    assert (annual.form, annual.reference, annual.kinds) == ("A001", "20260317000412", list(ANNUAL_KINDS))
    assert (annual.period, annual.filed_at, annual.filename) == ("2025-12", "2026-03-17",
                                                                "20260317000412.zip")
    # The semi-annual report (filed August) is later than the quarterly (May).
    assert (interim.form, interim.reference, interim.kinds) == ("A002", "20260814001234",
                                                                ["interim_report"])
    # A markup archive, typed so the engine renders it as one rather than
    # taking it for an XBRL package.
    assert annual.content_type == MARKUP_ARCHIVE
    members = unpack_markup_archive(annual.content)
    assert [name for name, _text in members] == ["20260317000412.xml", "20260317000412_00760.xml"]
    assert "사업보고서" in members[0][1] and "감사보고서" in members[1][1]
    assert DART_KEY not in annual.url and DART_KEY not in repr(fetcher.requests)


@pytest.mark.parametrize("entity", [
    {"stock_code": "389870"}, {"registration_number": "01734567"},
    {"legal_name": "Hanbit Precision Co., Ltd."}, {"legal_name": "한빛정밀"}],
    ids=["stock-code", "corp-code", "english-name", "korean-name"])
def test_dart_resolves_the_corp_code_from_any_identifier_it_records(entity):
    documents = _dart().fetch(fetcher_for(Web(dart_routes())), entity, ["annual_report"])
    assert [d.reference for d in documents] == ["20260317000412"]


def test_dart_a_name_two_filers_share_is_not_guessed():
    web = Web(dart_routes())
    assert _dart().fetch(fetcher_for(web), {"legal_name": "대성상사"}, []) == []
    assert web.urls() == [DART_CORP_CODES]


def test_dart_entity_not_found_is_an_empty_list():
    web = Web(dart_routes())
    assert _dart().fetch(fetcher_for(web), {"stock_code": "005930"}, []) == []
    assert web.urls() == [DART_CORP_CODES]
    # Known to DART, but nothing in the window: status 013 is "no data".
    assert _dart().fetch(fetcher_for(Web(dart_routes())),
                         {"registration_number": "00434003"}, []) == []


def test_dart_without_a_key_sends_nothing(monkeypatch):
    monkeypatch.delenv(DART_ENV)
    web = Web(dart_routes())
    with pytest.raises(FeedUnavailable) as raised:
        _dart().fetch(fetcher_for(web), HANBIT, [])
    assert DART_ENV in raised.value.reason and web.sent == []


def test_dart_a_refused_key_is_unavailable_never_an_empty_register():
    # OpenDART answers a bad key with a status body and HTTP 200. Read as an
    # empty corp-code list, every Korean entity would be "not in DART".
    routes = dart_routes()
    routes[DART_CORP_CODES] = answer(fixture("dart", "invalid_key.xml"), "application/xml")
    with pytest.raises(FeedUnavailable) as raised:
        _dart().fetch(fetcher_for(Web(routes)), HANBIT, [])
    assert "010" in raised.value.reason and DART_KEY not in raised.value.reason


def test_dart_the_usage_limit_is_unavailable_never_no_data():
    routes = dart_routes()
    routes[DART_LIST] = answer(fixture("dart", "limit_exceeded.json"))
    with pytest.raises(FeedUnavailable) as raised:
        _dart().fetch(fetcher_for(Web(routes)), HANBIT, [])
    assert "020" in raised.value.reason


def test_dart_a_missing_interim_file_keeps_the_business_report():
    routes = dart_routes()
    inner = routes[DART_DOCUMENT]
    routes[DART_DOCUMENT] = lambda request: (
        answer(fixture("dart", "no_file.xml"), "application/xml")(request)
        if request.url.params["rcept_no"] == "20260814001234" else inner(request))
    with pytest.raises(FeedUnavailable) as raised:
        _dart().fetch(fetcher_for(Web(routes)), HANBIT, [])
    assert "014" in raised.value.reason
    assert [d.reference for d in raised.value.documents] == ["20260317000412"]


def test_dart_a_server_error_is_unavailable_never_not_found():
    routes = dart_routes()
    routes[DART_LIST] = refuse(500)
    with pytest.raises(FeedUnavailable):
        _dart().fetch(fetcher_for(Web(routes)), HANBIT, [])


# ----------------------------------------------------------------------- CVM

def test_cvm_is_a_candidate_feed_that_never_sends_anything():
    # Spec §10 and §11: Brazil's coverage and licence are unverified. Until a
    # person confirms them the feed refuses, and Brazil's kinds go to an analyst.
    feed = feed_for("cvm", settings_like=SETTINGS)
    web = Web({})
    assert feed.confirmed is False
    assert "UNCONFIRMED" in feed.policy
    with pytest.raises(FeedUnavailable) as raised:
        feed.fetch(fetcher_for(web), {"legal_name": "Petrobras", "country": "BR"}, [])
    assert "unverified" in raised.value.reason and web.sent == []
    # It still names what it is a candidate for, so the routing change does
    # not move Brazil's annual reports to the company-site route.
    assert set(ANNUAL_KINDS) <= feed.carries


# ----------------------------------------------- a Barrier always propagates

def _run_gleif(fetcher):
    return gleif.lookup_lei(fetcher, lei=HALVORSEN_LEI)


def _run_gleif_search(fetcher):
    return gleif.lookup_lei(fetcher, legal_name="HALVORSEN MERIDIAN HOLDINGS PLC")


def _run_serp(fetcher):
    return _serp(fetcher)


def _run_sec(fetcher):
    return _sec().fetch(fetcher, PELLUCID, [])


def _run_ch(fetcher):
    return _ch().fetch(fetcher, HALVORSEN, [])


def _run_edinet(fetcher):
    return _edinet().fetch(fetcher, HOKUSHIN, [])


def _run_dart(fetcher):
    return _dart().fetch(fetcher, HANBIT, [])


BARRIER_POINTS = [
    ("gleif-record", gleif_routes, f"{GLEIF}/lei-records/{HALVORSEN_LEI}", _run_gleif),
    ("gleif-search", gleif_routes, f"{GLEIF}/lei-records", _run_gleif_search),
    ("serpapi", serp_routes, SERP, _run_serp),
    ("sec-tickers", sec_routes, TICKERS, _run_sec),
    ("sec-submissions", sec_routes, f"{SUBMISSIONS}/CIK0001876543.json", _run_sec),
    ("sec-10k", sec_routes, PVNI_10K, _run_sec),
    ("ch-history", ch_routes, CH_HISTORY, _run_ch),
    ("ch-metadata", ch_routes, CH_METADATA, _run_ch),
    ("ch-content", ch_routes, CH_CONTENT, _run_ch),
    ("ch-storage", ch_routes, CH_STORE, _run_ch),
    ("edinet-list", edinet_routes, EDINET_LIST, _run_edinet),
    ("edinet-document", edinet_routes, f"{EDINET}/documents/S100Y4M5", _run_edinet),
    ("dart-corp-codes", dart_routes, DART_CORP_CODES, _run_dart),
    ("dart-list", dart_routes, DART_LIST, _run_dart),
    ("dart-document", dart_routes, DART_DOCUMENT, _run_dart),
]


@pytest.mark.parametrize("status,kind", [(401, BARRIER_LOGIN), (403, BARRIER_BLOCKED),
                                         (429, BARRIER_RATE_LIMITED)],
                         ids=["401", "403", "429"])
@pytest.mark.parametrize("point,routes,url,run", BARRIER_POINTS, ids=[p[0] for p in BARRIER_POINTS])
def test_a_barrier_from_the_fetcher_propagates_and_stops_the_source(point, routes, url, run,
                                                                     status, kind):
    # Not None, not [], not FeedUnavailable or LookupUnavailable: each of
    # those reads as "nothing here" or "try another way", and a site that has
    # declined us is neither. The engine stops the entity on a Barrier (§5).
    table = routes()
    table[url] = refuse(status)
    web = Web(table)
    with pytest.raises(Barrier) as raised:
        run(fetcher_for(web))
    assert raised.value.kind == kind
    # Stopped at the barrier: it was asked once, and nothing was sent after it.
    assert web.count(url) == 1 and web.urls()[-1] == url


# --------------------------------------------------------- the feed registry

def test_feed_for_builds_each_feed_with_its_policy_and_what_it_carries():
    carries = {"sec_edgar": {"annual_report", "audited_financials", "interim_report",
                             "governance_report"},
               "companies_house": set(ANNUAL_KINDS),
               "edinet": {*ANNUAL_KINDS, "interim_report"},
               "dart": {*ANNUAL_KINDS, "interim_report"},
               "cvm": {*ANNUAL_KINDS, "interim_report"}}
    assert set(FEED_NAMES) == set(carries)
    for name in FEED_NAMES:
        feed = feed_for(name, settings_like=SETTINGS)
        assert isinstance(feed, Feed)
        assert feed.name == name
        assert feed.confirmed is (name != "cvm")
        assert set(feed.carries) == carries[name]
        # The policy stands in a permission receipt (§8): it must say who runs
        # the service and where its terms are documented.
        assert len(feed.policy) > 120 and "http" in feed.policy


def test_feed_for_an_unknown_name_is_unavailable_not_a_crash():
    with pytest.raises(FeedUnavailable):
        feed_for("asx_feed", settings_like=SETTINGS)


def test_the_kinds_are_amendment_bs_ten():
    assert KINDS == ("annual_report", "audited_financials", "interim_report",
                     "results_announcement", "investor_presentation", "earnings_call",
                     "esg_report", "governance_report", "credit_rating", "prospectus")


def test_an_unknown_kind_is_refused_rather_than_read_as_not_carried():
    # "annual_reports" read as "a kind this feed does not carry" would route
    # the entity's annual report away from its feed.
    with pytest.raises(ValueError):
        _sec().fetch(fetcher_for(Web(sec_routes())), PELLUCID, ["annual_reports"])


def test_settings_like_from_carries_variable_names_never_keys(monkeypatch):
    monkeypatch.setenv("COMPANIES_HOUSE_API_KEY", CH_KEY)
    settings = SimpleNamespace(retrieval_contact=CONTACT,
                               retrieval_companies_house_key_env="COMPANIES_HOUSE_API_KEY",
                               retrieval_edinet_key_env="EDINET_API_KEY",
                               retrieval_dart_key_env="DART_API_KEY",
                               retrieval_edinet_scan_days=90)
    derived = settings_like_from(settings)
    assert derived == {"user_agent_contact": CONTACT,
                       "companies_house_key_env": "COMPANIES_HOUSE_API_KEY",
                       "edinet_key_env": "EDINET_API_KEY", "dart_key_env": "DART_API_KEY",
                       "edinet_scan_days": 90}
    assert CH_KEY not in repr(derived)


# ------------------------------------------------- unpacking a markup archive

def test_unpack_markup_archive_puts_the_main_document_first():
    archive = zipped({"20260317000412_00760.xml": b"<a>audit</a>", "20260317000412.xml": b"<a>main</a>",
                      "images/logo.png": b"\x89PNG"})
    assert unpack_markup_archive(archive) == [("20260317000412.xml", "<a>main</a>"),
                                              ("20260317000412_00760.xml", "<a>audit</a>")]


@pytest.mark.parametrize("content", [
    b"not a zip at all",
    zipped({"logo.png": b"\x89PNG"}),
    zipped({f"part_{n}.xml": b"<a/>" for n in range(feeds_base.ARCHIVE_MAX_MEMBERS + 1)}),
], ids=["not-a-zip", "no-markup", "too-many-members"])
def test_unpack_markup_archive_refuses_what_is_not_a_bounded_filing(content):
    with pytest.raises(ValueError):
        unpack_markup_archive(content)


def test_unpack_markup_archive_refuses_one_that_expands_past_the_limit(monkeypatch):
    monkeypatch.setattr(feeds_base, "ARCHIVE_MAX_BYTES", 1000)
    with pytest.raises(ValueError):
        unpack_markup_archive(zipped({"main.xml": b"<a>" + b"x" * 2000 + b"</a>"}))


def test_fixtures_are_valid_json():
    # A fixture that does not parse fails every test that reads it with an
    # error about the code, not the fixture.
    for path in FIX.rglob("*.json"):
        json.loads(path.read_bytes())
