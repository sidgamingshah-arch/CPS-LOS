"""The industry library, end to end through the engine (rulings R1-R9).

Every request goes through a real PoliteFetcher over the fake web of
tests/industry_harness.py, so "zero network requests", "never sent" and "one
search" are counts of what was sent, not promises. The document filer is the
harness's fake here; tests/test_retrieval_industry_service.py files through the
real document service and follows the document into the memo's section.

The fixed clock is 27 October 2026, so with the default two-year window a
report for 2024 or later is recent.
"""
from __future__ import annotations

import pytest

from cam.services.retrieval import industry as I
from cam.services.retrieval.models import BarrierRecord, LibraryEntry, PaywallRecord
from tests.industry_harness import STEEL, IndustryHarness, industry_pdf
from tests.retrieval_harness import TERMS_FORBIDDEN, TERMS_PERMITTED, TERMS_SOFT_UNCLEAR, make_pdf

FERRUM, METALS, GULF = "ferrum-research.example", "metals-insight.example", \
    "gulf-industry-review.example"


@pytest.fixture
def h(tmp_path, monkeypatch) -> IndustryHarness:
    # the demo overlay clears the UAE; R4's own tests switch it off
    return IndustryHarness(tmp_path, monkeypatch, demo=True)


def _three(h: IndustryHarness):
    """Three publishers, each with one report on its own site: one found by
    its landing page, one linked directly, one a sector review."""
    ferrum = h.publisher(FERRUM).publish()
    metals = h.publisher(METALS, title="Steel Market Report 2026 United Arab Emirates",
                         slug="uae-steel-market", name="Metals Insight",
                         country="United Arab Emirates").publish()
    gulf = h.publisher(GULF, title="Metals and Mining Sector Review 2025", year=2025,
                       slug="metals-mining-review", name="Gulf Industry Review").publish()
    h.industry_results = [ferrum.landing, metals.report, gulf.landing]
    return ferrum, metals, gulf


def _codes(lookup: dict) -> list[str]:
    return [s["reason_code"] for s in lookup["skipped"]]


# ================================================================ the whole flow

def test_the_whole_flow_fetches_once_and_files_into_every_case_of_the_industry(h):
    """Search, fetch, the checks, the library entry, filed into case A; then
    case B of the same industry is filed the SAME entries with ZERO requests to
    anyone — no fetcher is even built — and a refresh searches again."""
    ferrum, metals, gulf = _three(h)
    a = h.industry_lookup(case_id="case-ind-a")
    assert a["status"] == "complete", a
    assert (a["fetched"], a["from_library"], len(a["filed"])) == (3, 0, 3)
    assert a["clearance"] == "demo_default"
    # Metals Insight's report was linked directly, so the first search was not
    # enough even with three reports found: the remaining searches are run for
    # a page that sells it (J-N1), and its own page is searched for once per
    # distinct title stem — its title line's, then its address's (K-H4)
    assert h.calls["industry_search"] == 5
    assert h.queries == ['"Steel and Metals" industry outlook 2026 filetype:pdf',
                         '"Steel and Metals" market report United Arab Emirates 2026 '
                         'filetype:pdf', 'Metals and Mining sector review 2026 filetype:pdf']
    assert h.site_queries == ['site:metals-insight.example "steel market report"',
                              'site:metals-insight.example "uae steel market"']

    library = {e["source_url"]: e for e in h.library()}
    assert set(library) == {ferrum.report, metals.report, gulf.report}
    assert {e["status"] for e in library.values()} == {"active"}
    # a report about the case's market is scoped to it; the others are global
    assert library[metals.report]["country"] == "AE"
    assert library[ferrum.report]["country"] == library[gulf.report]["country"] == ""
    assert library[gulf.report]["period"] == "2025"
    assert library[ferrum.report]["title"] == "Global Steel Outlook 2026"

    # each filing is the document route's: retrieved, the industry type, no party
    filed_a = h.filed_into("case-ind-a")
    assert len(filed_a) == 3
    for doc in filed_a:
        meta = doc["meta"]
        assert (meta["doctype_code"], meta["kind"], meta["party_id"]) == \
            ("industry_report", "industry_report", None)
        assert meta["source_url"] in library and meta["lookup_id"] == a["id"]
        assert doc["origin"] == "retrieved"

    # every download has its receipt, naming the publisher and the document
    receipts = {r["id"]: r for r in h.industry_receipts(a["id"])}
    assert len(receipts) == 3
    for item in a["filed"]:
        receipt = receipts[item["receipt_id"]]
        assert receipt["route"] == "industry_library" and receipt["outcome"] == "filed"
        assert receipt["kind"] == "industry_report"
        assert receipt["document_id"] == item["document_id"]
        assert receipt["publisher_host"] == item["publisher_host"]
        assert receipt["checks"]["bots_permitted"]["pass"] is True
        assert receipt["terms_verdict"] == "permitted"
        assert receipt["clearance"] == "demo_default"
        assert library[receipt["source_url"]]["receipt_id"] == receipt["id"]

    sent, fetchers = len(h.web.sent), len(h.fetchers)
    b = h.industry_lookup(case_id="case-ind-b", case_owner="analyst2")
    assert len(h.web.sent) == sent, [str(r.url) for r in h.web.sent[sent:]]
    assert len(h.fetchers) == fetchers, "a fetcher was built for a lookup the library answered"
    assert b["status"] == "complete"
    assert (b["fetched"], b["from_library"]) == (0, 3)
    assert {f["library_entry_id"] for f in b["filed"]} == \
        {f["library_entry_id"] for f in a["filed"]}
    filed_b = h.filed_into("case-ind-b")
    # the case's own copy: the same bytes, its own document
    assert sorted(d["sha256"] for d in filed_b) == sorted(d["sha256"] for d in filed_a)
    assert not {d["id"] for d in filed_b} & {d["id"] for d in filed_a}
    # case B's filings point at the receipt of the download that brought them in
    assert {f["receipt_id"] for f in b["filed"]} == {f["receipt_id"] for f in a["filed"]}
    assert len(h.links()) == 6
    assert h.industry_receipts(b["id"]) == []

    searches = h.calls["industry_search"]
    c = h.industry_lookup(case_id="case-ind-b", case_owner="analyst2", refresh=True)
    assert h.calls["industry_search"] > searches, "refresh did not search again"
    # what it found is the library's already: a landing page is read again,
    # because it may link a newer edition now, and no report is downloaded twice
    assert set(_codes(c)) == {"already_in_library"}
    for publisher in (ferrum, metals, gulf):
        assert h.web.count(publisher.report) == 1, publisher.host
        assert h.web.count(publisher.terms_url) == 1, "terms re-read inside the window"
    assert h.web.count(ferrum.landing) == 2
    assert c["status"] == "complete" and c["filed"] == []
    assert h.industry_receipts(c["id"]) == []


def test_the_search_runs_while_the_library_holds_fewer_than_the_minimum(h):
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    a = h.industry_lookup(case_id="case-ind-a")
    assert a["status"] == "partial" and a["fetched"] == 1
    sent_to_ferrum = h.web.to_host(FERRUM)
    b = h.industry_lookup(case_id="case-ind-b")
    # one report is fewer than three, so the search runs; what it finds is the
    # library's, filed from the library, and the publisher is asked nothing
    assert h.calls["industry_search"] >= 2
    assert h.web.to_host(FERRUM) == sent_to_ferrum
    assert b["from_library"] == 1 and b["status"] == "partial"
    assert "already_in_library" in _codes(b)


def test_asking_for_more_reports_than_the_minimum_searches_nothing_while_it_is_held(h):
    """R3: the search runs only below `retrieval_industry_min_reports` or on a
    refresh. Asking for five files the library's three and asks nobody else."""
    _three(h)
    h.industry_lookup(case_id="case-ind-a")
    searches, sent = h.calls["industry_search"], len(h.web.sent)
    more = h.industry_lookup(case_id="case-ind-b", max_reports=5)
    assert h.calls["industry_search"] == searches and len(h.web.sent) == sent
    assert more["from_library"] == 3 and more["status"] == "partial"
    fewer = h.industry_lookup(case_id="case-ind-c", max_reports=2)
    assert fewer["from_library"] == 2 and fewer["status"] == "complete"


def test_a_case_that_already_holds_a_report_is_not_filed_it_again(h):
    _three(h)
    h.industry_lookup(case_id="case-ind-a")
    files, sent = h.calls["file"], len(h.web.sent)
    again = h.industry_lookup(case_id="case-ind-a")
    assert h.calls["file"] == files
    assert len(h.web.sent) == sent
    assert again["status"] == "complete" and again["filed"] == []
    assert any("already on the case" in n for n in again["notes"])


def test_the_same_bytes_at_two_addresses_are_filed_into_a_case_once(h):
    """R3: a publisher serving one report at two addresses is one report. The
    second download is still a download and has its receipt, which names the
    copy already on the case."""
    ferrum = h.publisher(FERRUM).publish()
    mirror = f"{ferrum.root}/media/global-steel-outlook-2026.pdf"
    h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
    h.industry_results = [ferrum.report, mirror]
    lookup = h.industry_lookup()
    assert h.calls["file"] == 1
    assert len(h.library()) == 1
    receipts = h.industry_receipts(lookup["id"])
    assert len(receipts) == 2
    assert {r["document_id"] for r in receipts} == {lookup["filed"][0]["document_id"]}


def test_a_landing_page_is_followed_to_one_report_and_no_further(h):
    """R5: ONE report link it offers, on the publisher's own site. Its
    appendix and the page it links to are not asked for."""
    ferrum = h.publisher(FERRUM)
    appendix = f"{ferrum.root}/files/appendix-tables.pdf"
    ferrum.publish(landing_extra=f'<a href="{appendix}">Appendix tables</a> '
                                 f'<a href="{ferrum.root}/insights/">More insights</a>')
    h.web.serve(appendix, industry_pdf("Appendix tables", 2026), content_type="application/pdf")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["fetched"] == 1
    assert h.web.count(ferrum.report) == 1
    assert h.web.count(appendix) == 0 and h.web.count(f"{ferrum.root}/insights/") == 0


def test_no_more_candidates_are_tried_than_the_setting_allows(h):
    """R5: the bound on what one lookup asks of sites that are not ours."""
    hosts = [f"publisher-{n}.example" for n in range(10)]
    for host in hosts:
        h.publisher(host, terms=TERMS_FORBIDDEN).publish()
    h.industry_results = [f"https://{host}/insights/global-steel-outlook/" for host in hosts]
    lookup = h.industry_lookup()
    contacted = {host for host in hosts if h.web.to_host(host)}
    assert len(contacted) == 8
    assert _codes(lookup) == ["terms_forbidden"] * 8
    assert lookup["status"] == "none_found"


# ================================================================ R1: the boundary

def test_terms_that_forbid_robots_stop_the_publisher_before_any_download(h):
    ferrum = h.publisher(FERRUM, terms=TERMS_FORBIDDEN).publish()
    h.industry_results = [ferrum.landing, ferrum.report]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["terms_forbidden", "terms_forbidden"]
    assert all(s["receipt_id"] is None for s in lookup["skipped"])
    assert h.web.count(ferrum.report) == 0
    # the second candidate on the same publisher is asked nothing at all
    assert h.web.count(ferrum.terms_url) == 1
    assert h.filed == [] and h.library() == [] and h.industry_receipts() == []


def test_terms_that_cannot_be_read_with_confidence_are_unclear_and_unclear_means_no(h):
    ferrum = h.publisher(FERRUM, terms=TERMS_SOFT_UNCLEAR).publish()
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["terms_unclear"]
    assert h.web.count(ferrum.report) == 0 and h.filed == []


def test_a_report_page_with_no_terms_link_is_judged_on_the_hosts_root_terms(h):
    """R1 check 1: the terms the page that links the report links, else those
    on the host's root."""
    ferrum = h.publisher(FERRUM, terms=TERMS_FORBIDDEN).publish()
    from tests.retrieval_harness import html_page
    h.web.serve(ferrum.landing, html_page("Global Steel Outlook 2026", "Free to download.",
                                          links=[(ferrum.report, "Download the report")]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["terms_forbidden"]
    assert h.web.count(f"{ferrum.root}/") == 1 and h.web.count(ferrum.report) == 0


def test_a_host_root_that_cannot_be_read_downloads_nothing_and_is_asked_once(h):
    """Two report files linked directly, on a publisher whose root answers
    500: their terms are the root's (R1), which cannot be read, so neither is
    downloaded — and the root is not asked again for the second file."""
    ferrum = h.publisher(FERRUM).publish()
    second = f"{ferrum.root}/files/steel-prices-2026.pdf"
    h.web.serve(f"{ferrum.root}/", "down", status=500, content_type="text/plain")
    h.industry_results = [ferrum.report, second]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["fetch_failed", "fetch_failed"]
    assert h.web.count(f"{ferrum.root}/") == 1
    assert h.web.count(ferrum.report) == 0 and h.web.count(second) == 0


def test_a_landing_page_without_terms_on_a_host_whose_root_fails_is_unclear(h):
    ferrum = h.publisher(FERRUM).publish()
    from tests.retrieval_harness import html_page
    h.web.serve(ferrum.landing, html_page("Global Steel Outlook 2026", "Free to download.",
                                          links=[(ferrum.report, "Download the report")]))
    h.web.serve(f"{ferrum.root}/", "down", status=500, content_type="text/plain")
    h.industry_results = [ferrum.landing, ferrum.report]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["terms_unclear", "terms_unclear"]
    assert h.web.count(f"{ferrum.root}/") == 1 and h.web.count(ferrum.report) == 0


@pytest.mark.parametrize("rules, asked", [
    ("User-agent: *\nDisallow: /files/\n", "landing"),
    ("User-agent: *\nDisallow: /insights/\n", "nothing"),
])
def test_robots_txt_that_shuts_the_page_or_the_file_is_never_got_past(h, rules, asked):
    ferrum = h.publisher(FERRUM, robots=rules).publish()
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["robots_disallowed"]
    assert h.web.count(ferrum.report) == 0
    assert h.web.count(ferrum.landing) == (1 if asked == "landing" else 0)
    assert h.filed == [] and h.industry_receipts() == []


@pytest.mark.parametrize("url", [
    "https://dokumen.pub/global-steel-outlook-2026.html",
    "https://pdfcoffee.com/global-steel-outlook-2026-pdf-free.html",
    "https://www.scribd.com/document/123456/Global-Steel-Outlook-2026",
    "https://vdocuments.mx/global-steel-outlook-2026.html",
    "https://www.researchgate.net/publication/1/Global_Steel_Outlook_2026.pdf",
])
def test_a_copy_on_a_reupload_host_is_never_fetched(h, url):
    """R1 check 3: a copy of a report on someone else's site is not that
    report released freely. Refused before anything is sent to the host."""
    h.industry_results = [url]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["not_own_site"]
    host = url.split("/")[2]
    assert h.web.to_host(host) == 0
    assert h.filed == [] and h.industry_receipts() == []


def test_a_publishers_link_that_redirects_onto_a_reupload_host_is_never_sent(h):
    """Every hop is judged as if it had been linked directly (R9)."""
    ferrum = h.publisher(FERRUM).publish()
    import httpx
    h.web.handle(ferrum.report, lambda request: httpx.Response(
        302, headers={"location": "https://dokumen.pub/global-steel-outlook-2026.pdf"}))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["not_own_site"]
    assert h.web.to_host("dokumen.pub") == 0
    assert h.filed == [] and h.industry_receipts() == []


def test_a_paywall_is_never_got_past_and_is_not_a_barrier(h):
    """R1 check 4: a paywalled report is never fetched. A paywall is a wording
    judgement, not the site's barrier, so it writes no barrier record (which
    the entity path would honour as the site's refusal of everything); the
    library remembers it, and the next lookup is refused the report before
    anything is sent for it."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra="<p>Purchase the full report now for $2,400.</p>")
    h.industry_results = [ferrum.landing, ferrum.report]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["paywalled", "paywalled"]
    assert h.web.count(ferrum.report) == 0
    assert h.filed == [] and h.industry_receipts() == []
    assert h.rows(BarrierRecord) == []
    [wall] = h.rows(PaywallRecord, lookup_id=lookup["id"])
    # the one report file the selling page links is the one it sells (J-N3)
    assert wall["site_key"] == FERRUM and wall["sold"] == [ferrum.report]
    assert "Purchase the full report now" in wall["quote"] and wall["until"]

    sent = h.web.to_host(FERRUM)
    later = h.industry_lookup(case_id="case-ind-b")
    assert h.web.to_host(FERRUM) == sent
    assert set(_codes(later)) == {"paywalled"}


def test_payment_required_is_a_paywall(h):
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.report, "payment required", status=402, content_type="text/plain")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["paywalled"] and "402" in lookup["skipped"][0]["reason"]
    assert h.filed == [] and h.industry_receipts() == []
    assert h.rows(BarrierRecord) == [] and h.rows(PaywallRecord, lookup_id=lookup["id"])


def test_a_report_that_asks_for_a_login_is_a_barrier(h):
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.report, "sign in", status=401, content_type="text/plain",
                headers={"www-authenticate": "Basic realm=reports"})
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["barrier_login"]
    assert h.filed == [] and h.industry_receipts() == []


CAPTCHA = ("<!doctype html><html><head><title>Download</title></head><body><h1>Download</h1>"
           "<form action='/files/verify'><div class='g-recaptcha' data-sitekey='x'></div>"
           "</form></body></html>")


def test_a_captcha_in_front_of_the_report_stops_the_publisher_and_not_the_next(h):
    """A captcha answering a request for the file is the gate in front of it.
    That publisher stops — its second report is not asked for — and another
    publisher is judged on its own."""
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.report, CAPTCHA)
    second = f"{ferrum.root}/files/steel-prices-2026.pdf"
    metals = h.publisher(METALS, slug="steel-market", name="Metals Insight").publish()
    h.industry_results = [ferrum.landing, second, metals.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["barrier_human_check", "barrier_human_check"]
    assert h.web.count(second) == 0
    assert [f["publisher_host"] for f in lookup["filed"]] == [METALS]
    assert h.industry_receipts(lookup["id"])[0]["publisher_host"] == METALS


# ================================================================ R2: confirmation

@pytest.mark.parametrize("report, code", [
    (industry_pdf("Global Coffee Market Outlook 2026", 2026, subject="coffee"), "off_topic"),
    (industry_pdf("Global Steel Outlook 2022", 2022), "too_old"),
    (industry_pdf("Global Steel Outlook 2026", 2026, pages=2), "not_full_report"),
])
def test_a_download_that_is_not_a_recent_full_report_about_the_industry_is_skipped(h, report,
                                                                                   code):
    """Downloaded under every check and then not filed: off-topic, too old, a
    two-page flyer. The download still has its receipt (R8)."""
    ferrum = h.publisher(FERRUM).publish(report=report)
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == [code]
    receipt_id = lookup["skipped"][0]["receipt_id"]
    receipts = h.industry_receipts(lookup["id"])
    assert [(r["id"], r["outcome"], r["document_id"]) for r in receipts] == \
        [(receipt_id, "unconfirmed", None)]
    assert h.filed == [] and h.library() == []
    assert lookup["status"] == "none_found"


def test_a_page_where_the_report_should_be_is_not_a_report(h):
    ferrum = h.publisher(FERRUM).publish()
    from tests.retrieval_harness import html_page
    h.web.serve(ferrum.report, html_page("Global Steel Outlook 2026",
                                         "Steel demand by region. " * 2000))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["not_a_report"]
    assert [r["outcome"] for r in h.industry_receipts(lookup["id"])] == ["unconfirmed"]
    assert h.filed == []


# ================================================================ R3: the library

def test_a_stale_entry_is_not_filed_into_a_new_case_and_is_not_fetched_again(h, monkeypatch):
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2024", year=2024).publish()
    h.industry_results = [ferrum.landing]
    a = h.industry_lookup(case_id="case-ind-a")
    assert a["fetched"] == 1
    # the window narrows to a year: 2024 is now older than 2025
    monkeypatch.setattr(h.settings, "retrieval_industry_max_age_years", 1)
    sent = h.web.to_host(FERRUM)
    b = h.industry_lookup(case_id="case-ind-b")
    [entry] = h.library()
    assert entry["status"] == "stale" and "2024" in entry["note"]
    assert h.filed_into("case-ind-b") == []
    assert _codes(b) == ["stale"] and h.web.to_host(FERRUM) == sent
    # the case that took it keeps its copy
    assert len(h.filed_into("case-ind-a")) == 1


def test_a_newer_edition_supersedes_the_older_and_only_it_reaches_a_new_case(h):
    older = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025).publish()
    h.industry_results = [older.report]
    h.industry_lookup(case_id="case-ind-a")
    newer = h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026).publish()
    h.industry_results = [older.report, newer.report]
    h.industry_lookup(case_id="case-ind-b")
    entries = {e["period"]: e for e in h.library()}
    assert entries["2025"]["status"] == "superseded"
    assert entries["2025"]["superseded_by"] == entries["2026"]["id"]
    assert entries["2026"]["status"] == "active"
    c = h.industry_lookup(case_id="case-ind-c")
    assert [f["library_entry_id"] for f in c["filed"]] == [entries["2026"]["id"]]


def test_an_older_edition_found_after_the_newer_is_not_filed(h):
    # each edition on a landing page of its own that links it (E1, round 4):
    # published under one slug, the older's page replaced the newer's, and
    # the newer was held for want of a page linking it
    newer = h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026).publish()
    older = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025,
                        slug="global-steel-outlook-archive").publish()
    h.industry_results = [newer.report, older.report]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["superseded"]
    assert [e["period"] for e in h.library()] == ["2026"]
    assert h.industry_receipts(lookup["id"])[-1]["outcome"] == "unconfirmed"


def test_the_library_keeps_each_report_once_under_its_sha256(h):
    _three(h)
    h.industry_lookup(case_id="case-ind-a")
    h.industry_lookup(case_id="case-ind-b")
    stored = sorted(p.name for p in I.library_dir(h.settings).iterdir())
    assert stored == sorted(f"{e['sha256']}.pdf" for e in h.library())


# ================================================================ R4: the gate

def test_an_uncleared_country_sends_nothing_and_files_nothing(tmp_path, monkeypatch):
    """R4, with the overlay off: the gate comes before the library, so not even
    a report the library already holds reaches a case in an uncleared country."""
    h = IndustryHarness(tmp_path, monkeypatch, demo=True)
    _three(h)
    h.industry_lookup(case_id="case-ind-a")
    monkeypatch.setattr(h.settings, "retrieval_demo_clear_all", False)
    sent, fetchers, files = len(h.web.sent), len(h.fetchers), h.calls["file"]
    lookup = h.industry_lookup(case_id="case-ind-b")
    assert lookup["status"] == "blocked"
    assert (len(h.web.sent), len(h.fetchers), h.calls["file"]) == (sent, fetchers, files)
    assert lookup["filed"] == [] and lookup["clearance"] is None
    assert any("before any request was sent" in n for n in lookup["notes"])


@pytest.mark.parametrize("country", ["RU", "MX", "AE", ""])
def test_an_on_hold_unclassified_uncleared_or_unknown_country_sends_nothing(tmp_path,
                                                                            monkeypatch,
                                                                            country):
    h = IndustryHarness(tmp_path, monkeypatch, demo=False)
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup(country=country)
    assert lookup["status"] == "blocked"
    assert h.fetchers == [] and h.web.sent == [] and h.calls["industry_search"] == 0


def test_the_demo_overlay_lets_an_on_hold_country_run_through_every_check(h):
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup(country="RU")
    assert lookup["clearance"] == "demo_default" and lookup["fetched"] == 1


def test_a_signed_off_country_runs_without_the_overlay(tmp_path, monkeypatch):
    h = IndustryHarness(tmp_path, monkeypatch, demo=False)
    h.clear("AE")
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["clearance"] == "signoff" and lookup["fetched"] == 1


# ================================================================ R6: licensing

LICENSED = TERMS_PERMITTED + (" The reports on this website are provided for your information "
                              "and may not be used for commercial purposes without a licence.")


def test_a_commercial_use_clause_is_recorded_everywhere_and_blocks_nothing(h):
    ferrum = h.publisher(FERRUM, terms=LICENSED).publish()
    h.industry_results = [ferrum.landing]
    a = h.industry_lookup(case_id="case-ind-a")
    assert a["fetched"] == 1 and a["status"] == "partial"
    [filed] = a["filed"]
    assert any("commercial purposes" in n for n in filed["licence_notes"])
    [receipt] = h.industry_receipts(a["id"])
    [entry] = h.library()
    [doc] = h.filed_into("case-ind-a")
    assert receipt["licence_notes"] == entry["licence_notes"] == filed["licence_notes"] == \
        doc["meta"]["licence_notes"]
    # and the case the library files it into is told the same
    b = h.industry_lookup(case_id="case-ind-b")
    assert h.filed_into("case-ind-b")[0]["meta"]["licence_notes"] == entry["licence_notes"]
    assert b["filed"][0]["licence_notes"] == entry["licence_notes"]
    audited = [e for e in h.audit if e["action"] == "retrieval.industry_report_filed"]
    assert audited and all(e["detail"]["licence_notes"] == entry["licence_notes"]
                           for e in audited)


# ================================================================ R9 and the outside world

def test_a_publishers_terms_are_reused_inside_the_window_and_robots_is_read_again(h):
    """§8's rules as they are: robots.txt on every visit, the terms once a
    year unless robots.txt or the page's terms link changes."""
    older = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025).publish()
    h.industry_results = [older.landing]
    h.industry_lookup(case_id="case-ind-a")
    newer = h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026,
                        slug="steel-outlook").publish()
    h.industry_results = [newer.landing]
    b = h.industry_lookup(case_id="case-ind-b")
    assert b["fetched"] == 1
    assert h.web.count(older.terms_url) == 1
    assert h.web.count(f"{older.root}/robots.txt") == 2
    assert any("reused" in n for n in b["notes"])


def test_a_search_vendor_refusal_blocks_the_search_and_is_kept_for_a_cool_down(h):
    h.search_status = 429
    lookup = h.industry_lookup()
    assert lookup["status"] == "blocked"
    [record] = h.rows(BarrierRecord, lookup_id=lookup["id"])
    assert record["host"] == "serpapi.com" and record["cool_until"]
    h.search_status = None
    sent = len(h.web.sent)
    again = h.industry_lookup(case_id="case-ind-b")
    assert len(h.web.sent) == sent and again["status"] == "blocked"


def test_with_no_operator_contact_nothing_is_sent_and_the_library_still_files(tmp_path,
                                                                              monkeypatch):
    h = IndustryHarness(tmp_path, monkeypatch, demo=True)
    _three(h)
    h.industry_lookup(case_id="case-ind-a")
    monkeypatch.setattr(h.settings, "retrieval_contact", "")
    sent = len(h.web.sent)
    lookup = h.industry_lookup(case_id="case-ind-b")
    assert len(h.web.sent) == sent and lookup["from_library"] == 3
    assert lookup["status"] == "complete"
    h.web.sent.clear()
    nothing = h.industry_lookup(case_id="case-ind-c", industry={
        "industry_code": "cement", "industry_name": "Cement", "sector_code": "construction",
        "sector_name": "Construction Materials"})
    assert h.web.sent == [] and nothing["status"] == "blocked"


def test_every_skip_code_the_flow_writes_is_one_the_module_declares():
    import inspect
    import re
    source = inspect.getsource(I)
    used = set(re.findall(r'_Skip\("([a-z_]+)"', source)) | \
        set(re.findall(r'self\._skip\([^,]+, "([a-z_]+)"', source))
    assert used and used <= I.SKIP_CODES


def test_an_industry_lookup_leaves_the_entity_tables_alone(h):
    """No review item, no fallback, no register entry, no country count: those
    are the entity path's records, and an industry lookup is not one."""
    from cam.services.retrieval.models import CountryStat, Fallback, RegisterEntry, ReviewItem
    ferrum = h.publisher(FERRUM, terms=TERMS_FORBIDDEN).publish()
    metals = h.publisher(METALS).publish()
    h.industry_results = [ferrum.landing, metals.landing]
    h.industry_lookup()
    assert h.rows(ReviewItem) == [] and h.rows(Fallback) == [] and h.rows(RegisterEntry) == []
    with h.sessions() as db:
        assert all(r.lookups == 0 for r in db.query(CountryStat).all())


def test_the_library_entry_records_what_the_contract_names(h):
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup()
    with h.sessions() as db:
        entry = db.query(LibraryEntry).one().to_dict(cases_filed=1)
    # the contract's fields, and `countries`: a report's scope is every market
    # it names, one to three, and `country` alone could hold only the first
    # and round 4's held queue: `held` (null unless held), `approved_by`,
    # `approved_at`; round 5's (N-L3): `has_file`, `bytes_deleted`; and
    # `bytes_refused`, whether a stored wall records its bytes
    assert set(entry) == {"id", "industry_code", "country", "countries", "title",
                          "publisher_host",
                          "source_url", "sha256", "size_bytes", "period", "pages",
                          "licence_notes", "receipt_id", "status", "superseded_by",
                          "fetched_at", "cases_filed", "note", "held", "approved_by",
                          "approved_at", "has_file", "bytes_deleted", "bytes_refused"}
    assert entry["bytes_refused"] is False
    assert (entry["held"], entry["approved_by"], entry["approved_at"]) == (None, None, None)
    assert entry["publisher_host"] == FERRUM and entry["pages"] == 12
    assert entry["industry_code"] == STEEL["industry_code"]


def test_a_report_pdf_fixture_is_long_enough_to_be_a_full_report():
    # the fixture itself, pinned, so a change to it cannot make every R2 test pass
    assert make_pdf(["x"], "y", 1).startswith(b"%PDF")


# ================================================================ the review's fixes

PAYWALLED = "<p>Purchase the full report now for $2,400.</p>"


@pytest.mark.parametrize("order", ["report_first", "landing_first"])
def test_a_paywall_met_anywhere_in_the_lookup_refuses_its_report_whatever_the_order(h, order):
    """R1 check 4, evaluate then file. Listed before the page that sells it,
    the report was downloaded, filed into the case and put in the library,
    and only then was the wall met. The pages a search found are read before
    the files it linked, and nothing is filed until every candidate is
    decided, so the order of the results cannot decide what is filed."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=PAYWALLED)
    h.industry_results = ([ferrum.report, ferrum.landing] if order == "report_first"
                          else [ferrum.landing, ferrum.report])
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.filed == [] and h.library() == []
    assert set(_codes(lookup)) == {"paywalled"}
    assert h.web.count(ferrum.report) == 0
    assert any("Purchase the full report now" in s["reason"] for s in lookup["skipped"])


def test_a_paywall_met_by_a_later_search_refuses_the_report_an_earlier_one_downloaded(h):
    """Across a lookup's searches the download cannot wait for the page, so
    the filing does: the report the first search linked is downloaded, then
    refused when the second search's page turns out to sell it. The download
    still has its receipt, which says the wall was met."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=PAYWALLED)
    h.industry_results = {"industry outlook": [ferrum.report],
                          "market report": [ferrum.landing]}
    lookup = h.industry_lookup()
    assert h.web.count(ferrum.report) == 1
    assert lookup["filed"] == [] and h.filed == [] and h.library() == []
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["outcome"] == "unconfirmed" and receipt["document_id"] is None
    assert receipt["checks"]["no_barrier"]["pass"] is False
    assert ferrum.landing in receipt["checks"]["no_barrier"]["detail"]
    skipped = {s["url"]: s for s in lookup["skipped"]}
    assert skipped[ferrum.report]["reason_code"] == "paywalled"
    assert skipped[ferrum.report]["receipt_id"] == receipt["id"]


def test_a_members_only_page_selling_its_report_is_not_followed_to_it(h):
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research",
        "This report is members-only. Single-user licence: USD 4,950. Buy now.",
        links=[(ferrum.report, "Global Steel Outlook 2026"), ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["paywalled"]
    assert h.web.count(ferrum.report) == 0 and h.filed == []


def test_a_licensed_copy_reached_by_a_direct_link_is_paid_not_free(h):
    """No page stands in front of a directly linked file to carry a wall; a
    paid copy then says whose it is on its own first pages."""
    copy = make_pdf(["Global Steel Outlook 2026", "Published by Ferrum Research, October 2026",
                     "Licensed to: Gulf Steel Trading LLC (j.smith@gulfsteel.example)"],
                    ("Steel demand is forecast to grow as construction recovers. Capacity "
                     "utilisation, prices and trade flows for steel by region. ") * 4, 12)
    ferrum = h.publisher(FERRUM).publish(report=copy)
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["paywalled"] and "Licensed to" in lookup["skipped"][0]["reason"]
    assert h.filed == [] and h.library() == []
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["outcome"] == "unconfirmed"
    assert receipt["checks"]["no_barrier"]["pass"] is False


def test_a_paywall_is_remembered_by_the_library_and_not_as_a_barrier(h):
    """The wall is the report's, so a later lookup that finds only the file
    is refused it before anything is sent for it; and it is a wording
    judgement, so no barrier record keeps anyone off the publisher."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=PAYWALLED)
    h.industry_results = [ferrum.landing]
    first = h.industry_lookup()
    assert _codes(first) == ["paywalled"]
    assert h.rows(BarrierRecord) == []
    h.industry_results = [ferrum.report]
    later = h.industry_lookup(case_id="case-ind-b")
    assert _codes(later) == ["paywalled"]
    assert h.web.count(ferrum.report) == 0 and h.filed == []


def test_a_later_lookup_that_meets_the_paywall_withdraws_the_library_entry(h):
    """The report was filed through its direct link, the page selling it
    unseen: no search indexed it, and a clean press page of the publisher's
    that links the file vouched for it (E1, round 4). A later lookup that
    reads the selling page withdraws it: no new case is filed it, and the
    case that holds a copy keeps it."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish(landing_extra=PAYWALLED)
    press = f"{ferrum.root}/press/steel-outlook-out-now/"
    h.web.serve(press, html_page("Our steel outlook is out — Ferrum Research",
                                 "The outlook is out.", links=[(ferrum.report, "PDF")]))
    h.industry_results = [ferrum.report]
    h.site_results = [press]
    a = h.industry_lookup(case_id="case-ind-a")
    assert [f["publisher_host"] for f in a["filed"]] == [FERRUM]
    h.site_results = None
    h.industry_results = [ferrum.landing]
    b = h.industry_lookup(case_id="case-ind-b", case_owner="analyst2")
    [entry] = h.library()
    assert entry["status"] == "withdrawn"
    assert "paywall" in entry["note"] and "2026-10-27" in entry["note"]
    assert b["filed"] == [] and h.filed_into("case-ind-b") == []
    assert any("withdrawn" in n and "1 case" in n for n in b["notes"]), b["notes"]
    assert len(h.filed_into("case-ind-a")) == 1
    c = h.industry_lookup(case_id="case-ind-c")
    assert c["filed"] == [] and h.filed_into("case-ind-c") == []
    [completed] = [e for e in h.audit if e["action"] == "retrieval.industry_lookup"
                   and e["entity_id"] == b["id"]]
    [withdrawal] = completed["detail"]["withdrawn"]
    assert withdrawal["entry_id"] == entry["id"]
    assert (withdrawal["cases_holding"], withdrawal["this_case_holds"]) == (1, False)
    assert withdrawal["wall_url"] == ferrum.landing


def test_an_add_to_cart_page_does_not_keep_a_company_from_its_own_entity_lookup(
        tmp_path, monkeypatch):
    """A paywall is a wording judgement, not the site's barrier: written as a
    login barrier, an industry visit to a company's shop page kept that
    company's own annual report from its entity lookup for a day."""
    from tests.retrieval_harness import html_page, outcome
    h = IndustryHarness(tmp_path, monkeypatch, demo=False)
    name, regno, host = "Feldbach Pumpentechnik AG", "HRB 445566", "www.feldbach-pumpen.example"
    h.clear("DE", "AE")
    site = h.site(host, name, regno).publish()
    h.searches["annual_report"] = [site.page, site.report]
    landing = f"{site.root}/markets/steel-outlook-2026/"
    h.web.serve(landing, html_page(
        "Steel market outlook 2026 — Feldbach", "Shop: pumps and spare parts. Add to cart.",
        links=[("/markets/steel-outlook-2026.pdf", "Steel market outlook 2026 (PDF)"),
               ("/legal/terms-of-use", "Terms of use")]))
    h.industry_results = [landing]
    industry = h.industry_lookup(case_id="case-i", country="AE")
    assert _codes(industry) == ["paywalled"]
    assert h.rows(BarrierRecord) == []
    entity = h.lookup(case_id="case-e", kinds=["annual_report"], legal_name=name,
                      country="DE", registration_number=regno)
    assert outcome(entity, "annual_report")["status"] == "retrieved"


def test_a_report_naming_many_countries_is_global_and_reaches_every_country(h):
    """R3 sharing. Scoped to the first case's country because its opening
    listed the UAE among its chapters, a global outlook was kept from a US
    case, which searched, found it and skipped it as already in the library."""
    report = make_pdf(["Global Steel Outlook 2026", "Published by Ferrum Research, October 2026",
                       "Regional chapters: China, India, United States, European Union, "
                       "United Arab Emirates"],
                      ("Steel demand is forecast to grow as construction recovers. Capacity "
                       "utilisation, prices and trade flows for steel by region. ") * 4, 12)
    ferrum = h.publisher(FERRUM).publish(report=report)
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a", country="AE")
    [entry] = h.library()
    assert entry["country"] == "" and entry["countries"] == []
    sent = len(h.web.sent)
    us = h.industry_lookup(case_id="case-ind-us", country="US", max_reports=1)
    assert us["from_library"] == 1 and len(h.web.sent) == sent


def test_a_report_on_another_market_is_filed_into_that_markets_cases_only(h):
    """A Saudi market report found by a UAE lookup was scoped global and filed
    into a US case. It names one market, so it is that market's."""
    report = make_pdf(["Saudi Arabia Steel Market Report 2026",
                       "Published by Najd Metals Research, October 2026",
                       "Market focus: Kingdom of Saudi Arabia"],
                      ("Steel demand is forecast to grow as construction recovers. Capacity "
                       "utilisation, prices and trade flows for steel by region. ") * 4, 12)
    najd = h.publisher("najd-metals.example", slug="ksa-steel", name="Najd Metals Research")
    najd.publish(report=report)
    h.industry_results = [najd.landing]
    ae = h.industry_lookup(case_id="case-ind-a", country="AE")
    assert _codes(ae) == ["out_of_scope"] and ae["filed"] == []
    us = h.industry_lookup(case_id="case-ind-us", country="US")
    assert _codes(us) == ["out_of_scope"] and h.filed_into("case-ind-us") == []
    sa = h.industry_lookup(case_id="case-ind-sa", country="SA")
    assert [f["title"] for f in sa["filed"]] == ["Saudi Arabia Steel Market Report 2026"]
    [entry] = h.library()
    assert entry["country"] == "SA" and entry["countries"] == ["SA"]


def test_a_url_already_in_the_library_has_its_scope_read_again_for_this_country(h):
    """The same URL is the same report. An entry scoped before this release
    to its first case's country is read again from the library's own copy
    when another country's search finds it, and filed with no download."""
    from sqlalchemy import update
    report = make_pdf(["Global Steel Outlook 2026", "Published by Ferrum Research, October 2026"],
                      ("Steel demand is forecast to grow as construction recovers. Capacity "
                       "utilisation, prices and trade flows for steel by region. ") * 4, 12)
    ferrum = h.publisher(FERRUM).publish(report=report)
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a", country="AE")
    with h.sessions() as db:
        db.execute(update(LibraryEntry).values(country="AE"))
        db.commit()
    us = h.industry_lookup(case_id="case-ind-us", country="US")
    assert [f["title"] for f in us["filed"]] == ["Global Steel Outlook 2026"]
    assert us["from_library"] == 1 and h.web.count(ferrum.report) == 1
    [entry] = h.library()
    assert entry["country"] == ""


def test_a_same_year_reissue_supersedes_the_earlier_copy(h):
    """A corrected reissue of the same year became a second active entry, and
    both copies were filed into every new case."""
    body = ("Steel demand is forecast to grow as construction recovers. Capacity "
            "utilisation, prices and trade flows for steel by region. ") * 4
    first = make_pdf(["Global Steel Outlook 2026", "Published by Ferrum Research, June 2026"],
                     body, 12)
    revised = make_pdf(["Global Steel Outlook 2026",
                        "Published by Ferrum Research, October 2026",
                        "Revised edition: corrects the regional tables"], body, 12)
    p1 = h.publisher(FERRUM).publish(report=first)
    h.industry_results = [p1.report]
    h.industry_lookup(case_id="case-ind-a")
    revised_url = f"{p1.root}/files/global-steel-outlook-2026-rev1.pdf"
    h.web.serve(revised_url, revised, content_type="application/pdf")
    # the publisher's page now links the reissue (E1, round 4)
    p1.publish(report=first, landing_extra=f'<p><a href="{revised_url}">Revised edition '
                                           '(PDF)</a></p>')
    h.industry_results = [revised_url]
    h.industry_lookup(case_id="case-ind-a", refresh=True)
    entries = {e["source_url"]: e for e in h.library()}
    assert entries[p1.report]["status"] == "superseded"
    assert entries[p1.report]["superseded_by"] == entries[revised_url]["id"]
    assert entries[revised_url]["status"] == "active"
    c = h.industry_lookup(case_id="case-ind-c")
    assert [f["library_entry_id"] for f in c["filed"]] == [entries[revised_url]["id"]]


def test_an_earlier_printing_found_after_its_reissue_is_not_filed(h):
    body = ("Steel demand is forecast to grow as construction recovers. Capacity "
            "utilisation, prices and trade flows for steel by region. ") * 4
    june = make_pdf(["Global Steel Outlook 2026", "Published by Ferrum Research, June 2026"],
                    body, 12)
    october = make_pdf(["Global Steel Outlook 2026", "Published by Ferrum Research, October 2026",
                        "Revised edition"], body, 12)
    ferrum = h.publisher(FERRUM).publish(report=october)
    june_url = f"{ferrum.root}/files/global-steel-outlook-2026-june.pdf"
    h.web.serve(june_url, june, content_type="application/pdf")
    h.industry_results = [ferrum.report, june_url]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["superseded"]
    assert [e["source_url"] for e in h.library()] == [ferrum.report]


def test_a_report_the_analyst_removed_from_the_case_is_not_filed_back(h):
    """One filing per library entry and case, ever. Removing the report from
    the case was undone by the next lookup, and only retiring it from the
    library for every case stopped that."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    a = h.industry_lookup(case_id="case-ind-a")
    [doc_id] = [f["document_id"] for f in a["filed"]]
    h.deleted.add(doc_id)
    again = h.industry_lookup(case_id="case-ind-a")
    assert again["from_library"] == 0 and again["filed"] == []
    assert any("removed" in n for n in again["notes"]), again["notes"]
    refreshed = h.industry_lookup(case_id="case-ind-a", refresh=True)
    assert refreshed["filed"] == []
    assert [d for d in h.filed_into("case-ind-a") if d["id"] not in h.deleted] == []
    # another case is still filed it
    b = h.industry_lookup(case_id="case-ind-b")
    assert b["from_library"] == 1


def test_an_old_outlook_forecasting_this_year_is_too_old(h):
    old = make_pdf(["Global Steel Outlook 2019", "Published by Ferrum Research, October 2019"],
                   ("Steel demand is expected to recover after the 2018 slowdown. Our forecast "
                    "for 2026 puts global capacity utilisation at 78 per cent. ") * 4, 12)
    ferrum = h.publisher(FERRUM).publish(report=old)
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["too_old"] and h.library() == []
    assert "2019" in lookup["skipped"][0]["reason"]


def test_a_pdfs_own_creation_date_is_its_period(h):
    from datetime import datetime, timezone
    report = make_pdf(["Steel Market Perspectives", "Ferrum Research"],
                      ("Steel prices in 2026 so far have tracked construction activity. Capacity "
                       "utilisation, prices and trade flows for steel by region. ") * 4, 12,
                      created=datetime(2025, 3, 2, tzinfo=timezone.utc))
    ferrum = h.publisher(FERRUM).publish(report=report)
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["period"] for f in lookup["filed"]] == ["2025"]


def test_a_report_on_another_industry_is_not_filed_on_a_word_of_the_sector_name(h):
    hospitals = {"industry_code": "hospitals", "industry_name": "Hospitals and Clinics",
                 "sector_code": "health_education", "sector_name": "Healthcare and Education"}
    report = make_pdf(["Higher Education Outlook 2026", "Published by Outlook Partners, "
                       "October 2026"],
                      ("University enrolment, tuition revenue and research funding across the "
                       "sector. ") * 6, 12)
    partners = h.publisher("outlook-partners.example", slug="higher-education-outlook",
                           name="Outlook Partners").publish(report=report)
    h.industry_results = [partners.landing]
    lookup = h.industry_lookup(industry=hospitals)
    assert _codes(lookup) == ["off_topic"] and h.library() == []


def test_a_copy_on_ebin_pub_is_never_fetched(h):
    url = "https://ebin.pub/global-steel-outlook-2026.html"
    h.industry_results = [url]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["not_own_site"]
    assert h.web.to_host("ebin.pub") == 0 and h.filed == []


def test_each_industry_report_is_labelled_with_its_publisher_title_and_period(h):
    """Traceability. Every report of one year was labelled
    "industry_report:2026", so a fact's source named no single report, a
    ratio across two publishers' reports was traced as one document, and the
    Sources appendix named no publisher."""
    from cam.common.citations import cite_figures
    from cam.services.orchestration import main as O
    from cam.services.orchestration.worker import _source_line
    ferrum, metals, _gulf = _three(h)
    h.industry_lookup()
    docs = [{"id": d["id"], "filename": d["filename"], "sha256": d["sha256"], "status": "ready",
             "party_id": None,
             "tags": [{"doctype_code": "industry_report",
                       "period_label": d["meta"]["period_label"], "seq_order": None}]}
            for d in h.filed]
    labels = {d["filename"]: r["label"] for d, r in zip(docs, O._case_tags(docs)["industry_report"])}
    assert len(set(labels.values())) == 3
    by_host = {d["meta"]["source_url"].split("/")[2]: d for d in h.filed}
    for host, doc in by_host.items():
        assert host in doc["meta"]["period_label"] and host in doc["filename"]
        assert len(doc["meta"]["period_label"]) <= 64
    ferrum_doc, metals_doc = by_host[FERRUM], by_host[METALS]
    # every label ends with its report's hash (L6)
    digest = ferrum_doc["sha256"][:6]
    assert ferrum_doc["meta"]["period_label"] == \
        f"2026 ferrum-research.example global-steel-outlook-{digest}"
    assert ferrum_doc["filename"] == \
        f"ferrum-research.example_global-steel-outlook_2026-{digest}.pdf"
    ferrum_label = f"industry_report:{ferrum_doc['meta']['period_label']}"
    metals_label = f"industry_report:{metals_doc['meta']['period_label']}"
    facts = [{"item": "GCC steel demand 2026", "value": "21.0", "unit": "Mt",
              "source": ferrum_label, "quote": "GCC demand 21.0 Mt"},
             {"item": "UAE steel demand 2026", "value": "4.2", "unit": "Mt",
              "source": metals_label, "quote": "UAE demand 4.2 Mt"}]
    [cite] = cite_figures("The UAE accounts for 20.0% of GCC steel demand.", facts)
    assert cite["derivations"][0]["same_source"] is False
    line = _source_line({"label": ferrum_label, "doctype_code": "industry_report",
                         "filename": ferrum_doc["filename"], "locator": "pp. 4-7"})
    assert FERRUM in line and "Global Steel Outlook".lower() in line.lower().replace("-", " ")


def test_a_receipt_a_library_entry_rests_on_is_never_swept(h, monkeypatch):
    """Retention and legal hold. The library entry's receipt belongs to the
    case that happened to fetch the report; swept with that case's other
    receipts, it was destroyed while a held case's copy rested on it, and the
    entry pointed at nothing. Kept while the entry exists — so while any case
    holding a copy, held or not, can be asked how the copy got there."""
    from datetime import timedelta

    from sqlalchemy import update

    from cam.services.retrieval import engine as E
    from cam.services.retrieval.models import Receipt
    from tests.retrieval_harness import NOW
    ferrum = h.publisher(FERRUM).publish()
    mirror = f"{ferrum.root}/media/global-steel-outlook-2026.pdf"
    h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
    h.industry_results = [ferrum.landing, mirror]
    a = h.industry_lookup(case_id="case-ind-a")
    h.industry_lookup(case_id="case-ind-b", case_owner="analyst2")
    [entry] = h.library()
    # the second download of the same bytes: a receipt no entry rests on
    [other] = [r for r in h.industry_receipts(a["id"]) if r["id"] != entry["receipt_id"]]
    with h.sessions() as db:
        db.execute(update(Receipt).values(created_at=NOW - timedelta(days=400)))
        db.commit()
    monkeypatch.setattr(h.settings, "retrieval_receipt_retention_days", 365)
    monkeypatch.setattr(h.settings, "retention_dry_run", False)
    # case B, which holds a copy filed from the library, is under legal hold;
    # case A, the case that fetched it, is not
    summary = E.sweep_receipts(h.settings, h.sessions, lambda: {"case_ids": ["case-ind-b"]})
    with h.sessions() as db:
        assert db.get(Receipt, entry["receipt_id"]) is not None
        assert db.get(Receipt, other["id"]) is None
    assert summary["receipts"] == 1 and summary["library"] == 1


def test_an_industry_report_filed_before_its_label_named_the_publisher_is_told_apart():
    """Copies filed before this release carry the bare period ("2026") as their
    label. Grounded under that label, three reports of one year were one
    source to the drafter and the figure tracer; the file's own name tells
    them apart. Every other document type is labelled as it always was."""
    from cam.services.orchestration import main as O
    docs = [{"id": f"doc-{n}", "filename": f"{slug}.pdf", "sha256": f"{n}" * 64,
             "status": "ready", "party_id": None,
             "tags": [{"doctype_code": code, "period_label": "2026", "seq_order": None}]}
            for n, (slug, code) in enumerate([("global-steel-outlook-2026", "industry_report"),
                                              ("uae-steel-market-2026", "industry_report"),
                                              ("annual-report-2026", "annual_report")], 1)]
    tags = O._case_tags(docs)
    assert [d["label"] for d in tags["industry_report"]] == [
        "industry_report:2026 global-steel-outlook-2026.pdf",
        "industry_report:2026 uae-steel-market-2026.pdf"]
    assert [d["label"] for d in tags["annual_report"]] == ["annual_report:2026"]


# ================================================================ the review's fixes, round 2

STEEL_BODY = ("Steel demand is forecast to grow as construction recovers. Capacity "
              "utilisation, prices and trade flows for steel by region. ")


def _host(h, host: str, *, root_html: str | None = None, robots: str = "User-agent: *\nAllow: /\n"):
    """A publisher's host with robots.txt, a root that links its terms, and
    terms that permit. Returns its root URL."""
    from tests.retrieval_harness import html_page
    root = f"https://{host}"
    h.web.serve(f"{root}/robots.txt", robots, content_type="text/plain")
    h.web.serve(f"{root}/", root_html or html_page(host, "Independent research.",
                                                   links=[("/legal/terms", "Terms of use")]))
    h.web.serve(f"{root}/legal/terms", html_page("Terms of use", TERMS_PERMITTED.format(name=host)))
    return root


def _report_pdf(cover: list[str], body: str = STEEL_BODY) -> bytes:
    return make_pdf(cover, body * 4, 12)


# J-N1 part 1: every query runs while a report found came by a direct link

@pytest.mark.parametrize("order", ["report_first", "landing_first"])
def test_search_order_across_queries_cannot_decide_that_a_paid_report_is_filed(h, order):
    """The review's probe, inverted. Wanting one report, the lookup stopped at
    the first query that found one: when the file came back from the first
    search and the page selling it from the second, the second was never run
    and the paid report was filed. No search indexes the selling page here,
    so only the second query can meet it."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=PAYWALLED)
    h.site_results = []
    first, second = ((ferrum.report, ferrum.landing) if order == "report_first"
                     else (ferrum.landing, ferrum.report))
    h.industry_results = {"industry outlook": [first], "market report": [second]}
    lookup = h.industry_lookup(max_reports=1)
    assert lookup["filed"] == [] and h.filed == [] and h.library() == []
    assert "paywalled" in _codes(lookup)
    assert len(h.queries) == 3, h.queries


def test_a_library_partly_full_still_runs_every_query_for_a_directly_linked_report(h):
    """The review's probe with the shipped defaults, inverted: a library that
    already holds two steel reports makes a new case want one more, and the
    paid report the first query linked was filed and kept active."""
    landings = []
    for n, host in enumerate(("alpha-steel.example", "beta-steel.example")):
        p = h.publisher(host, title=f"Steel Review {n} 2026", slug=f"steel-review-{n}")
        p.publish()
        landings.append(p.landing)
    h.industry_results = landings
    h.industry_lookup(case_id="case-seed", max_reports=2)
    assert len([e for e in h.library() if e["status"] == "active"]) == 2
    ferrum = h.publisher(FERRUM).publish(landing_extra=PAYWALLED)
    h.queries.clear()
    h.site_results = []
    h.industry_results = {"industry outlook": [ferrum.report], "market report": [ferrum.landing]}
    lookup = h.industry_lookup(case_id="case-new")
    assert FERRUM not in [f["publisher_host"] for f in lookup["filed"]]
    assert [e for e in h.library() if e["publisher_host"] == FERRUM] == []
    assert len(h.queries) == 3, h.queries


def test_once_enough_reports_are_found_a_later_search_is_read_for_its_pages_only(h):
    """A later search is run to meet a selling page, not to fetch more: its
    pages are read and not followed, its files are not asked for at all."""
    ferrum = h.publisher(FERRUM).publish()
    metals = h.publisher(METALS, title="Steel Market Report 2026", slug="steel-market",
                         name="Metals Insight").publish()
    gulf = h.publisher(GULF, title="Gulf Steel Review 2026", slug="gulf-steel-review",
                       name="Gulf Industry Review").publish()
    # the landing check finds the report's own clean page, which links it
    # (E1, round 4), and nothing more
    h.site_results = {FERRUM: [ferrum.landing]}
    h.industry_results = {"industry outlook": [ferrum.report],
                          "market report": [metals.report, gulf.landing]}
    lookup = h.industry_lookup(max_reports=1)
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    assert h.web.to_host(METALS) == 0
    assert h.web.count(gulf.landing) == 1 and h.web.count(gulf.report) == 0
    assert len(h.queries) == 3


def test_a_report_found_through_its_own_page_still_ends_the_search_early(h):
    """The control: a report whose own page was read in front of it, and names
    it, has met its sale already. One search, and no landing check."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup(max_reports=1)
    assert len(lookup["filed"]) == 1
    assert len(h.queries) == 1 and h.site_queries == []


# J-N1 part 2: the landing check

def test_a_report_linked_directly_is_refused_when_a_search_finds_the_page_selling_it(h):
    """The review's f2-direct probe, inverted. Linked directly — every query
    says filetype:pdf — the report was fetched and filed and its receipt said
    no paywall stood in front of it; the page selling it was never read."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=PAYWALLED)
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert h.site_queries == ['site:ferrum-research.example "global steel outlook"']
    assert h.web.count(ferrum.landing) == 1
    # the file the site search also lists is not asked for again
    assert h.web.count(ferrum.report) == 1
    assert lookup["filed"] == [] and h.filed == [] and h.library() == []
    assert _codes(lookup) == ["paywalled"]
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["outcome"] == "unconfirmed"
    assert receipt["checks"]["no_barrier"]["pass"] is False
    assert ferrum.landing in receipt["checks"]["no_barrier"]["detail"]
    assert h.rows(BarrierRecord) == []


@pytest.mark.parametrize("status", [429, 500])
def test_a_report_linked_directly_is_not_filed_when_its_page_cannot_be_searched_for(h, status):
    """Fail closed: the vendor refused (429) or could not answer (500) the
    landing check, so whether the report is sold is not known. INVERTED by
    round 4's ruling (the outcome lattice): the report is HELD for an
    analyst, `unchecked_paywall`, where round 3 skipped it."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    h.site_status = status
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.filed == []
    [entry] = h.library()
    assert (entry["status"], entry["held"]["reason"]) == ("held", "unchecked_paywall")
    assert _codes(lookup) == ["held_for_review"] and lookup["held"] == [entry["id"]]
    [skip] = lookup["skipped"]
    assert skip["held_reason"] == "unchecked_paywall" and skip["library_entry_id"] == entry["id"]
    assert "could not be checked" in skip["reason"]
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["outcome"] == "held" and receipt["id"] == skip["receipt_id"]
    assert receipt["document_id"] is None
    # S1: could not tell, not "sold" — the SPA's headline reads pass None
    assert receipt["checks"]["no_barrier"]["pass"] is None
    assert receipt["checks"]["no_barrier"]["detail"].startswith(
        "whether the report is sold could not be checked")
    assert receipt["checks"]["free_release"]["pass"] is None


def test_a_report_whose_page_no_search_finds_is_held_and_its_receipt_says_what_was_searched(h):
    """INVERTED by round 4's ruling (the outcome lattice): a landing check
    that met no wall because it met no page at all is no evidence of a free
    release. Round 3 filed the report; it is HELD, `no_free_release`, and
    the receipt still says what was searched."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    h.site_results = []
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.filed == []
    [entry] = h.library()
    assert (entry["status"], entry["held"]["reason"]) == ("held", "no_free_release")
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["outcome"] == "held"
    detail = receipt["checks"]["no_barrier"]["detail"]
    assert receipt["checks"]["no_barrier"]["pass"] is True
    assert "the search found no page of ferrum-research.example for this title" in detail
    assert "the page in front of the report" not in detail
    assert receipt["checks"]["free_release"]["pass"] is None


def test_a_report_whose_own_page_is_free_is_filed_and_its_receipt_counts_the_pages(h):
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    assert h.web.count(ferrum.landing) == 1
    [receipt] = h.industry_receipts(lookup["id"])
    assert "no paywall on 1 page(s) of ferrum-research.example the search found for this title" \
        in receipt["checks"]["no_barrier"]["detail"]


def test_the_landing_check_reads_at_most_five_pages_and_only_on_the_reports_own_domain(h):
    """The boundary: never a file with a report file's extension, never
    another registrable domain, never a re-upload host; five pages at most
    (L2), in the order the search ranks them when they share as many of the
    report's words. A download-shaped address with no extension is read as a
    page (K-M2), and the file it answers with is withheld by the fetcher."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    elsewhere = "https://other-research.example/insights/global-steel-outlook/"
    reupload = "https://dokumen.pub/global-steel-outlook-2026.html"
    files = [f"{ferrum.root}/files/global-steel-outlook-2026-summary.pdf",
             f"{ferrum.root}/files/global-steel-outlook.docx"]
    shaped = f"{ferrum.root}/download/global-steel-outlook"
    shop = f"https://shop.{FERRUM}/global-steel-outlook/"
    pages = [f"{ferrum.root}/p{n}/global-steel-outlook/" for n in range(5)]
    h.web.serve(f"https://shop.{FERRUM}/robots.txt", "User-agent: *\nAllow: /\n",
                content_type="text/plain")
    for url in (elsewhere, shop, *pages):
        h.web.serve(url, html_page("Global Steel Outlook 2026", "Free to download."))
    # the first page read on the report's own host links it (E1, round 4)
    h.web.serve(pages[0], html_page("Global Steel Outlook 2026", "Free to download.",
                                    links=[(ferrum.report, "PDF")]))
    for url in (*files, shaped):
        h.web.serve(url, ferrum.pdf(), content_type="application/pdf")
    h.site_results = [elsewhere, reupload, *files, shaped, shop, *pages]
    lookup = h.industry_lookup()
    assert h.web.to_host("other-research.example") == 0 and h.web.to_host("dokumen.pub") == 0
    assert [h.web.count(f) for f in files] == [0, 0]
    assert h.web.count(shaped) == 1           # asked for as a page; its file withheld
    assert [u for u in (shop, *pages) if h.web.count(u)] == [shop, *pages[:3]]
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    [receipt] = h.industry_receipts(lookup["id"])
    assert "no paywall on 4 page(s) of ferrum-research.example" in \
        receipt["checks"]["no_barrier"]["detail"]


def test_a_barrier_on_the_reports_own_page_halts_the_publisher_and_files_nothing(h):
    """INVERTED in part by round 4's ruling: the barrier halts the publisher
    exactly as before, and the report, whose landing check it cut short, is
    HELD (`unchecked_paywall`) where round 3 skipped it."""
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.landing, "<html><body>Access denied</body></html>", status=403)
    h.industry_results = [ferrum.report]
    h.site_results = [ferrum.landing]           # indexed before the site shut it
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.filed == []
    [entry] = h.library()
    assert (entry["status"], entry["held"]["reason"]) == ("held", "unchecked_paywall")
    assert _codes(lookup) == ["held_for_review"]
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["outcome"] == "held"
    assert receipt["checks"]["no_barrier"]["pass"] is False
    assert "blocked" in receipt["checks"]["no_barrier"]["detail"]
    [barrier] = h.rows(BarrierRecord)
    assert barrier["kind"] == "blocked" and FERRUM in barrier["host"]


def test_a_page_the_search_found_that_robots_txt_shuts_leaves_the_report_unfiled(h):
    """A selling page the tool may not read is a sale it cannot rule out."""
    ferrum = h.publisher(FERRUM, robots="User-agent: *\nDisallow: /insights/\n").publish()
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert h.web.count(ferrum.landing) == 0
    # INVERTED by round 4's ruling: held for an analyst, not skipped
    assert lookup["filed"] == []
    assert [(e["status"], e["held"]["reason"]) for e in h.library()] == \
        [("held", "unchecked_paywall")]
    assert [s["held_reason"] for s in lookup["skipped"]] == ["unchecked_paywall"]


def test_a_report_reached_through_a_page_that_does_not_name_it_is_checked_as_if_linked_directly(h):
    """A page that links the report but is not its own (a news post, a
    catalogue) is no proof that its sale was met: the landing check runs."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish(landing_extra=PAYWALLED)
    post = f"{ferrum.root}/news/steel-prices-this-week/"
    h.web.serve(post, html_page("Steel prices this week — Ferrum Research",
                                "Prices firmed again. Our outlook is out.",
                                links=[(ferrum.report, "Read more (PDF)"),
                                       ("/legal/terms", "Terms of use")]))
    h.industry_results = [post]
    lookup = h.industry_lookup()
    assert h.site_queries == ['site:ferrum-research.example "global steel outlook"']
    assert lookup["filed"] == [] and h.library() == []
    assert _codes(lookup) == ["paywalled"]


# J-N2: stems one word apart name one report

def test_a_wall_covers_the_report_whose_title_is_one_word_shorter(h):
    """The review's probe, inverted: the page sells "Global Steel Market
    Outlook 2026" and the file's cover reads "Global Steel Outlook 2026"."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM)
    landing = f"{root}/insights/global-steel-market-outlook-2026/"
    h.web.serve(landing, html_page("Global Steel Market Outlook 2026 — Ferrum Research",
                                   "Purchase the full report now for $2,400.",
                                   links=[("/shop/cart?item=gsmo-2026", "Buy now"),
                                          ("/legal/terms", "Terms of use")]))
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(["Global Steel Outlook 2026",
                                  "Published by Ferrum Research, October 2026"]),
                content_type="application/pdf")
    h.industry_results = [pdf, landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == []
    assert set(_codes(lookup)) == {"paywalled"}


# J-N3: a page's paywall covers only the reports that page sells

SHOP_ROOT_HTML = (
    "<!doctype html><html><head><title>Ferrum Research — steel market intelligence</title>"
    "</head><body><h1>Ferrum Research — steel market intelligence</h1>"
    "<p>Free download: our Global Steel Outlook 2026.</p>"
    "<p>Premium report: Steel Price Forecast 2027. Buy now.</p><ul>"
    '<li><a href="/files/global-steel-outlook-2026.pdf">Global Steel Outlook 2026 (PDF, free)</a>'
    '</li><li><a href="/legal/terms">Terms of use</a></li></ul></body></html>')


def test_shop_wording_on_the_hosts_root_walls_no_report_linked_directly(h):
    """The review's probe, inverted: the root is read for the terms, and its
    shop wording refused every free report on the host linked directly."""
    root = _host(h, FERRUM, root_html=SHOP_ROOT_HTML)
    pdf = f"{root}/files/uae-steel-market-2026.pdf"
    h.web.serve(pdf, _report_pdf(["UAE Steel Market Report 2026",
                                  "Published by Ferrum Research, October 2026"]),
                content_type="application/pdf")
    # its own clean page, found by the landing check, links it (E1, round 4)
    uae = _shop(h, f"{root}/insights/uae-steel-market/", "UAE Steel Market Report 2026",
                "Our UAE Steel Market Report 2026 is free to download.",
                links=[(pdf, "Download (PDF)")])
    h.industry_results = [pdf]
    h.site_results = [uae]
    lookup = h.industry_lookup()
    assert _codes(lookup) == []
    assert [f["title"] for f in lookup["filed"]] == ["UAE Steel Market Report 2026"]


def test_shop_wording_on_a_root_linking_one_report_withdraws_that_report(h):
    """Round 2 inverted this probe; K-M1 inverts it back, a FAIL-CLOSED
    residual (ADR-0040). A root with paywall wording that links exactly one
    report file is read as that report's selling page, as any page is (b):
    exempted, a home page selling its one report kept it filed as a free
    release. Here the one file the root links is the FREE outlook, and it is
    withdrawn; the analyst files it by hand. A root linking two report files
    or more walls none of them by (b)
    (`test_a_shop_root_linking_three_free_reports_walls_none_of_them`)."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM, root_html=SHOP_ROOT_HTML)
    landing = f"{root}/insights/global-steel-outlook/"
    gso = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(landing, html_page("Global Steel Outlook 2026 — Ferrum Research",
                                   "Our Global Steel Outlook 2026 is free to download.",
                                   links=[(gso, "Download (PDF)"), ("/legal/terms", "Terms of use")]))
    h.web.serve(gso, industry_pdf("Global Steel Outlook 2026", 2026),
                content_type="application/pdf")
    h.industry_results = [landing]
    assert len(h.industry_lookup(case_id="case-ind-a")["filed"]) == 1
    other = f"{root}/files/uae-steel-market-2026.pdf"
    h.web.serve(other, _report_pdf(["UAE Steel Market Report 2026",
                                    "Published by Ferrum Research, October 2026"]),
                content_type="application/pdf")
    h.industry_results = [other]
    h.site_results = []
    h.industry_lookup(case_id="case-ind-b")
    [entry] = [e for e in h.library() if e["source_url"] == gso]
    assert entry["status"] == "withdrawn", entry["note"]


def test_a_selling_page_that_names_the_report_walls_it(h):
    """(a): the page's own title names the report. It links no report file,
    only a cart, and walls the report by its name."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research", "Purchase the full report now for $2,400.",
        links=[("/shop/cart?item=gso-2026", "Buy now"), ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.landing, ferrum.report]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == []
    assert h.web.count(ferrum.report) == 0
    assert set(_codes(lookup)) == {"paywalled"}


def test_a_selling_page_that_links_one_report_file_walls_that_file(h):
    """(b): the page names no report, but links the report's exact address
    and no other report file: it is the page selling that one report."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    shop = f"{ferrum.root}/shop/item-4711/"
    h.web.serve(shop, html_page("Shop — Ferrum Research", "Add to cart. Price: USD 2,400.",
                                links=[(ferrum.report, "Download after purchase"),
                                       ("/legal/terms", "Terms of use")]))
    h.industry_results = [shop, ferrum.report]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == []
    assert h.web.count(ferrum.report) == 0
    assert set(_codes(lookup)) == {"paywalled"}


def test_a_sold_edition_does_not_wall_or_withdraw_the_free_edition_before_it(h):
    """The period: a page that names the report and exactly one plain year
    covers, BY NAME, only that period's report and undated ones. Kept from
    round 2 for its period rule; its selling page no longer links last
    year's edition as its one report file, because that is (b), which now
    covers the file whatever the years (K-H2)."""
    from tests.retrieval_harness import html_page
    older = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025,
                        slug="global-steel-outlook-2025").publish()
    h.industry_results = [older.landing]
    h.industry_lookup(case_id="case-ind-a")
    [entry] = h.library()
    sale = f"{older.root}/insights/global-steel-outlook-2026/"
    h.web.serve(sale, html_page("Global Steel Outlook 2026 — Ferrum Research",
                                "Purchase the full report now for $2,400.",
                                links=[("/shop/cart?item=gso-2026", "Add to cart"),
                                       ("/legal/terms", "Terms of use")]))
    h.industry_results = [sale, older.report]
    b = h.industry_lookup(case_id="case-ind-b", refresh=True)
    [entry] = h.library()
    assert entry["status"] == "active", entry["note"]
    # the selling page is refused, and never followed; the free edition is not
    assert {s["url"]: s["reason_code"] for s in b["skipped"]} == \
        {sale: "paywalled", older.report: "already_in_library"}
    # the wall was met and is kept, for the one period it names
    [wall] = h.rows(PaywallRecord, lookup_id=b["id"])
    assert wall["years"] == [2026] and wall["period"] == 2026 and wall["sold"] == []
    assert h.industry_lookup(case_id="case-ind-c")["from_library"] == 1


def test_a_selling_page_that_names_no_year_covers_every_edition(h):
    """No year on the page fails closed: it covers every period."""
    from tests.retrieval_harness import html_page
    older = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025).publish()
    h.industry_results = [older.landing]
    h.industry_lookup(case_id="case-ind-a")
    h.web.serve(older.landing, html_page("Global Steel Outlook — Ferrum Research",
                                         "Purchase the full report now for $2,400.",
                                         links=[("/legal/terms", "Terms of use")]))
    h.industry_results = [older.landing]
    h.industry_lookup(case_id="case-ind-b", refresh=True)
    [entry] = h.library()
    assert entry["status"] == "withdrawn"


# J-N4: an open licence is not a licensed copy, and a licensed copy walls only itself

def test_an_open_licence_edition_is_filed_and_withdraws_no_earlier_edition(h):
    """The review's probe, inverted: a CC-BY 2026 edition read as a licensed
    copy, and through its title stem withdrew the free 2025 edition."""
    p = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025)
    p.publish()
    h.industry_results = [p.landing]
    h.industry_lookup(case_id="case-ind-a")
    url = f"{p.root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(url, _report_pdf(["Global Steel Outlook 2026",
                                  "Published by Ferrum Research, October 2026",
                                  "This copy is licensed under a Creative Commons Attribution "
                                  "4.0 licence."]), content_type="application/pdf")
    h.industry_results = [url]
    h.site_results = []
    b = h.industry_lookup(case_id="case-ind-b", refresh=True)
    statuses = {e["title"]: e["status"] for e in h.library()}
    assert "paywalled" not in _codes(b)
    assert statuses == {"Global Steel Outlook 2025": "superseded",
                        "Global Steel Outlook 2026": "active"}


def test_a_licensed_copy_refuses_its_own_file_and_withdraws_no_other_edition(h):
    p = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025)
    p.publish()
    h.industry_results = [p.landing]
    h.industry_lookup(case_id="case-ind-a")
    url = f"{p.root}/files/global-steel-outlook-2026-licensed.pdf"
    h.web.serve(url, _report_pdf(["Global Steel Outlook 2026",
                                  "Published by Ferrum Research, October 2026",
                                  "Licensed to: Gulf Commercial Bank PJSC. Single-user licence."]),
                content_type="application/pdf")
    h.industry_results = [url]
    h.site_results = []
    b = h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert _codes(b) == ["paywalled"]
    [entry] = h.library()
    assert entry["status"] == "active", entry["note"]
    [wall] = h.rows(PaywallRecord, lookup_id=b["id"])
    assert wall["stems"] == [] and len(wall["sha256"]) == 64


def test_a_licensed_copy_withdraws_the_library_entry_of_its_own_bytes(h, monkeypatch):
    """Filed before its marker was read, the same bytes are withdrawn by the
    lookup that reads it; nothing else is."""
    copy = _report_pdf(["Global Steel Outlook 2026", "Published by Ferrum Research, October 2026",
                        "Licensed to: Gulf Commercial Bank PJSC. Single-user licence."])
    ferrum = h.publisher(FERRUM).publish(report=copy)
    h.industry_results = [ferrum.landing]
    with monkeypatch.context() as m:
        m.setattr(I, "licensed_copy", lambda text: None)
        h.industry_lookup(case_id="case-ind-a")
    [entry] = h.library()
    assert entry["status"] == "active"
    mirror = f"{ferrum.root}/media/gso-2026.pdf"
    h.web.serve(mirror, copy, content_type="application/pdf")
    h.industry_results = [mirror]
    h.site_results = []
    h.industry_lookup(case_id="case-ind-b", refresh=True)
    [entry] = h.library()
    assert entry["status"] == "withdrawn"


# J-N5 and J-N6, end to end

def test_a_macro_outlook_is_not_filed_as_a_real_estate_report(h):
    """The review's probe, inverted: "Real GDP" on page three put a Global
    Economic Outlook on topic for Real Estate Development."""
    from fpdf import FPDF
    from tests.retrieval_harness import html_page
    from datetime import datetime, timezone
    pdf = FPDF()
    pdf.set_creation_date(datetime(2026, 10, 1, tzinfo=timezone.utc))
    pdf.set_font("helvetica", size=10)
    pdf.add_page()
    for line in ["Global Economic Outlook 2026", "Published by Outlook Partners, October 2026"]:
        pdf.cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
    pdf.add_page()
    for line in ["Contents", "1 Executive summary", "2 Growth", "3 Inflation", "4 Rates",
                 "5 Trade", "6 Currencies", "7 Commodities", "8 Regions", "9 Risks",
                 "10 Scenarios", "Annex: Methodology"]:
        pdf.cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
    for _ in range(2, 12):
        pdf.add_page()
        pdf.multi_cell(0, 5, "Real GDP growth is projected to slow as interest rates stay high "
                             "and trade weakens. Inflation, currencies and commodity prices by "
                             "region. " * 6)
    root = _host(h, "outlook-partners.example")
    h.web.serve(f"{root}/insights/geo/", html_page(
        "Global Economic Outlook 2026", "Free download.",
        links=[("/files/geo-2026.pdf", "Global Economic Outlook 2026 (PDF)"),
               ("/legal/terms", "Terms of use")]))
    h.web.serve(f"{root}/files/geo-2026.pdf", bytes(pdf.output()), content_type="application/pdf")
    h.industry_results = [f"{root}/insights/geo/"]
    lookup = h.industry_lookup(industry={"industry_code": "re_dev",
                                         "industry_name": "Real Estate Development",
                                         "sector_code": "real_estate", "sector_name": "Real Estate"})
    assert lookup["filed"] == [] and _codes(lookup) == ["off_topic"]


def test_a_uae_report_with_a_london_publisher_is_not_filed_into_a_uk_case(h):
    report = _report_pdf(["UAE Steel Market Report 2026",
                          "Published by Ferrum Research Ltd, London, United Kingdom, October 2026",
                          "Market focus: United Arab Emirates"])
    p = h.publisher(FERRUM, title="UAE Steel Market Report 2026", slug="uae-steel-market")
    p.publish(report=report)
    h.industry_results = [p.landing]
    h.industry_lookup(case_id="case-ind-a", country="AE")
    [entry] = h.library()
    assert entry["countries"] == ["AE"]
    h.clear("GB")
    gb = h.industry_lookup(case_id="case-ind-gb", country="GB", max_reports=1)
    assert gb["filed"] == []


def test_a_dubai_report_is_the_uaes_whatever_its_buyers_nationalities(h):
    report = make_pdf(["Dubai Residential Real Estate Market Report 2026",
                       "Published by Ferrum Research, October 2026",
                       "Buyers from India, the United Kingdom and Russia led transactions in "
                       "Dubai Marina and Downtown."],
                      "Residential real estate prices, rents and transactions in Dubai by "
                      "district. Off-plan sales and handovers by quarter. " * 4, 12)
    p = h.publisher(FERRUM, title="Dubai Residential Real Estate Market Report 2026",
                    slug="dubai-residential")
    p.publish(report=report)
    h.industry_results = [p.landing]
    industry = {"industry_code": "re_dev", "industry_name": "Real Estate Development",
                "sector_code": "real_estate", "sector_name": "Real Estate"}
    ae = h.industry_lookup(case_id="case-ae", country="AE", industry=industry)
    assert [f["title"] for f in ae["filed"]] == ["Dubai Residential Real Estate Market Report 2026"]
    india = h.industry_lookup(case_id="case-in", country="IN", industry=industry)
    assert india["filed"] == []


# J-N7: an unfiled report's receipt says why in a failed check

def test_an_out_of_scope_download_receipt_fails_in_scope(h):
    report = _report_pdf(["Saudi Arabia Steel Market Report 2026",
                          "Published by Najd Metals Research, October 2026"])
    najd = h.publisher("najd-metals.example", slug="ksa-steel", name="Najd Metals Research")
    najd.publish(report=report)
    h.industry_results = [najd.landing]
    lookup = h.industry_lookup(case_id="case-ind-a", country="AE")
    assert _codes(lookup) == ["out_of_scope"]
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["outcome"] == "unconfirmed"
    assert receipt["checks"]["in_scope"]["pass"] is False
    assert "SA" in receipt["checks"]["in_scope"]["detail"]


def test_a_superseded_download_receipt_fails_newest(h):
    newer = h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026).publish()
    older = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025,
                        slug="global-steel-outlook-2025").publish()
    h.industry_results = [newer.landing, older.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["superseded"]
    [receipt] = [r for r in h.industry_receipts(lookup["id"]) if r["outcome"] != "filed"]
    assert receipt["checks"]["newest"]["pass"] is False


def test_a_download_that_fails_confirmation_carries_the_confirmation_checks(h):
    report = _report_pdf(["Global Dairy Outlook 2026", "Published by Ferrum Research, October 2026"],
                         "Milk prices, herd sizes and dairy exports by region. ")
    ferrum = h.publisher(FERRUM, title="Global Dairy Outlook 2026", slug="global-dairy-outlook")
    ferrum.publish(report=report)
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert _codes(lookup) == ["off_topic"]
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["checks"]["topic"]["pass"] is False
    assert {"topic", "year", "full"} <= set(receipt["checks"])


def test_the_sweeps_held_count_leaves_out_receipts_kept_only_for_the_library(h, monkeypatch):
    """J-N10: a receipt kept because a library entry rests on it counts under
    "library" alone; "held" is the receipts a legal hold keeps."""
    from datetime import timedelta

    from sqlalchemy import update

    from cam.services.retrieval import engine as E
    from cam.services.retrieval.models import Receipt
    from tests.retrieval_harness import NOW
    ferrum = h.publisher(FERRUM).publish()
    mirror = f"{ferrum.root}/media/global-steel-outlook-2026.pdf"
    h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
    h.industry_results = [ferrum.landing, mirror]
    h.industry_lookup(case_id="case-ind-a")
    metals = h.publisher(METALS, title="Steel Market Report 2026", slug="steel-market",
                         name="Metals Insight").publish()
    h.industry_results = [metals.landing]
    h.industry_lookup(case_id="case-ind-held", refresh=True)
    with h.sessions() as db:
        db.execute(update(Receipt).values(created_at=NOW - timedelta(days=400)))
        db.commit()
    monkeypatch.setattr(h.settings, "retrieval_receipt_retention_days", 365)
    monkeypatch.setattr(h.settings, "retention_dry_run", True)
    summary = E.sweep_receipts(h.settings, h.sessions, lambda: {"case_ids": ["case-ind-held"]})
    # case A: its library receipt (kept for the library only) and the second
    # download's (swept); the held case: its library receipt, kept for both
    assert (summary["receipts"], summary["library"], summary["held"]) == (1, 2, 1), summary


def test_a_vendor_that_refused_a_search_is_not_asked_again_by_the_landing_check(h):
    """The vendor rate-limited the lookup's second search: the landing check
    of the report the first search linked directly sends it nothing more,
    and the report is not filed (fail closed)."""
    import httpx

    from tests.retrieval_harness import SERPAPI
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    answered = []

    def vendor(request):
        answered.append(str(request.url))
        if len(answered) > 1:
            return httpx.Response(429, json={"error": "rate limited"})
        return h._serpapi(request)
    h.web.handle(SERPAPI, vendor)
    lookup = h.industry_lookup()
    assert len(answered) == 2 and h.site_queries == []
    # INVERTED by round 4's ruling: held for an analyst, not skipped
    assert lookup["filed"] == []
    assert [(e["status"], e["held"]["reason"]) for e in h.library()] == \
        [("held", "unchecked_paywall")]
    assert _codes(lookup) == ["held_for_review"]
    assert "could not be checked" in lookup["skipped"][0]["reason"]


# ================================================================ the review's fixes, round 3
#
# The paywall boundary FAILS CLOSED: wherever the evidence ties a report to a
# sale, even ambiguously, the report is refused. A missed free report costs
# the analyst one manual upload; a filed sold report is the breach.

SELL = "Purchase the full report now for $2,400."


def _shop(h, url: str, title: str, *body: str, links=(), h1: str | None = None) -> str:
    anchors = "".join(f'<li><a href="{href}">{text}</a></li>' for href, text in
                      [*links, ("/legal/terms", "Terms of use")])
    paras = "".join(f"<p>{p}</p>" for p in body)
    h.web.serve(url, f"<!doctype html><html><head><title>{title}</title></head><body>"
                     f"<h1>{h1 if h1 is not None else title}</h1>{paras}<ul>{anchors}</ul>"
                     "</body></html>")
    return url


def _pdf_titled(cover: list[str], meta_title: str = "") -> bytes:
    """A report PDF whose own /Title is `meta_title`."""
    from datetime import datetime, timezone

    from fpdf import FPDF
    pdf = FPDF()
    pdf.set_creation_date(datetime(2026, 10, 1, tzinfo=timezone.utc))
    if meta_title:
        pdf.set_title(meta_title)
    pdf.set_font("helvetica", size=10)
    for n in range(12):
        pdf.add_page()
        for line in (cover if n == 0 else [f"Page {n + 1}"]):
            pdf.cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
        pdf.multi_cell(0, 5, STEEL_BODY * 4)
    return bytes(pdf.output())


GSO_COVER = ["Global Steel Outlook 2026", "Published by Ferrum Research, October 2026"]


# K-H1: a page whose wording sells is never followed to any file it links

@pytest.mark.parametrize("title, body, files", [
    ("Global Steel Outlook 2026 — Ferrum Research", SELL,
     [("/dl/sample-4471.pdf", "Free sample (PDF)"), ("/dl/4471.pdf", "Download the full report")]),
    ("Steel Market Report 2026 | Buy | Ferrum",
     "Global Steel Outlook 2026. Single-user licence: USD 4,950. Add to cart.",
     [("/files/gso-sample.pdf", "Free sample (PDF)"),
      ("/files/global-steel-outlook-2026.pdf", "Full report (PDF)")]),
    ("Global Steel Industry Outlook Report 2026",
     "Global Steel Outlook 2026. Single-user licence: USD 4,950. Add to cart.",
     [("/files/gso-sample.pdf", "Free sample (PDF)"),
      ("/files/global-steel-outlook-2026.pdf", "Full report (PDF)")]),
])
def test_a_page_whose_wording_sells_is_never_followed_to_any_file_it_links(h, title, body, files):
    """The review's H1 probes, inverted. Followed whenever its wall did not
    cover the link — and before a download only the link's address is known —
    a page selling the report had its full report fetched past the sale, and
    with the shop's own wording of the title, filed."""
    root = _host(h, FERRUM)
    shop = _shop(h, f"{root}/shop/gso-2026/", title, body, links=files)
    for href, _text in files:
        h.web.serve(f"{root}{href}", _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [shop]
    lookup = h.industry_lookup()
    assert [h.web.count(f"{root}{href}") for href, _t in files] == [0, 0]
    assert lookup["filed"] == [] and h.library() == []
    assert _codes(lookup) == ["paywalled"]


# K-H2: the address and (b) cover whatever the years; the period narrows (a) only

@pytest.mark.parametrize("title", ["Global Steel Outlook to 2030 — Ferrum Research",
                                   "Global Steel Outlook 2025–2030 — Ferrum Research",
                                   "Global Steel Outlook 2030 — Ferrum Research"])
def test_a_page_selling_its_one_report_file_covers_it_whatever_years_it_names(h, title):
    """The review's H2 probes, inverted: the period rule ran before (b), and a
    page that links exactly this one file, titled with a horizon or a range,
    covered nothing for the 2026 report it linked. The report linked
    directly is now refused before anything is sent for it."""
    root = _host(h, FERRUM)
    pdf = f"{root}/files/global-steel-outlook-2026.pdf"
    shop = _shop(h, f"{root}/insights/global-steel-outlook/", title, SELL,
                 links=[("/files/global-steel-outlook-2026.pdf", "Download after purchase")])
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [shop, pdf]
    lookup = h.industry_lookup()
    assert h.web.count(pdf) == 0
    assert lookup["filed"] == [] and h.library() == []
    assert set(_codes(lookup)) == {"paywalled"}


@pytest.mark.parametrize("title", ["Global Steel Outlook 2025–2030 — Ferrum Research",
                                   "Global Steel Outlook to 2030 — Ferrum Research",
                                   "Global Steel Outlook: forecasts for 2030 — Ferrum Research"])
def test_a_page_naming_a_range_or_a_horizon_covers_the_report_it_names_in_any_year(h, title):
    """(a) alone, and the page names no ONE plain year: when in doubt, it
    covers. Read as the years it reaches, it walled no 2026 report."""
    root = _host(h, FERRUM)
    sale = _shop(h, f"{root}/insights/global-steel-outlook/", title, SELL,
                 links=[("/shop/cart?item=gso", "Add to cart")])
    pdf = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [sale, pdf]
    lookup = h.industry_lookup()
    assert h.web.count(pdf) == 0
    assert lookup["filed"] == [] and h.library() == []
    [wall] = h.rows(PaywallRecord, lookup_id=lookup["id"])
    assert wall["period"] is None


# K-H3: a buyer-stamped copy citing an open data source is refused

def test_a_buyer_stamped_copy_citing_a_cc_by_source_is_refused(h):
    """The review's H3 probe, inverted: a paid copy stamped with its buyer,
    linked directly, whose selling page no search indexes — the case where
    the marker is the only defence — cited a CC BY data source on page three,
    and the marker was cancelled and the copy filed."""
    root = _host(h, FERRUM)
    body = STEEL_BODY * 30 + " Source: World Bank WDI (CC BY 4.0). " + STEEL_BODY * 5
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, make_pdf([*GSO_COVER, "Licensed to: Gulf Commercial Bank PJSC. "
                                           "Single-user licence."], body, 12),
                content_type="application/pdf")
    h.industry_results = [pdf]
    h.site_results = []
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == []
    assert _codes(lookup) == ["paywalled"]


# K-H4: a report is known by all its title stems

def _gso_sale(h, root: str) -> str:
    return _shop(h, f"{root}/insights/global-steel-outlook-2026/",
                 "Global Steel Outlook 2026 — Ferrum Research", SELL,
                 links=[("/shop/cart?item=gso-2026", "Add to cart")])


@pytest.mark.parametrize("route", ["landing_check", "same_lookup"])
def test_a_report_under_a_series_banner_is_refused_by_the_page_selling_it(h, route):
    """The review's H4 probes, inverted. A series banner above the title was
    the title: the landing check searched for "industry insight" and found
    nothing, and when the selling page was read in the same lookup its wall
    did not cover a report it knew only by the banner. Both filed it."""
    root = _host(h, FERRUM)
    sale = _gso_sale(h, root)
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(["INDUSTRY INSIGHT", *GSO_COVER]),
                content_type="application/pdf")
    if route == "landing_check":
        h.industry_results = [pdf]
        lookup = h.industry_lookup()
        assert h.site_queries == [f'site:{FERRUM} "global steel outlook"']
    else:
        h.industry_results = {"industry outlook": [pdf], "market report": [sale]}
        lookup = h.industry_lookup(max_reports=1)
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and h.library() == []
    assert "paywalled" in _codes(lookup)


def test_a_report_is_walled_by_its_files_own_title_and_the_check_stops_at_the_wall(h):
    """Its cover names it "Steel Annual"; its own /Title, and the page that
    sells it, "Global Steel Outlook 2026". Known by the cover line alone, the
    landing check searched once, for a phrase the selling page does not
    print, and the report was filed. The searches go title line, /Title,
    address, and stop at the first wall that covers it."""
    root = _host(h, FERRUM)
    sale = _gso_sale(h, root)
    pdf = f"{root}/files/gulf-steel-annual-2026.pdf"
    h.web.serve(pdf, _pdf_titled(["Steel Annual 2026", "Published by Ferrum Research, October "
                                                       "2026"], "Global Steel Outlook 2026"),
                content_type="application/pdf")
    h.industry_results = [pdf]
    lookup = h.industry_lookup()
    assert h.site_queries == [f'site:{FERRUM} "steel annual"',
                              f'site:{FERRUM} "global steel outlook"']
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and h.library() == []
    assert _codes(lookup) == ["paywalled"]


def test_the_landing_check_searches_once_per_distinct_stem_and_at_most_three_times(h):
    import httpx
    root = _host(h, FERRUM)
    listed = f"{root}/dl/global-steel-outlook-2026.pdf"
    final = f"{root}/files/gulf-steel-annual-2026.pdf"
    h.web.handle(listed, lambda r: httpx.Response(302, headers={"location": final}))
    h.web.serve(final, _pdf_titled(["Steel Annual 2026", "Published by Ferrum Research, "
                                                         "October 2026"],
                                   "Gulf Metals Yearbook 2026"),
                content_type="application/pdf")
    h.industry_results = [listed]
    # the first search finds a clean page of the publisher's linking the
    # listed address (E1, round 4); the other two find nothing
    page = _shop(h, f"{root}/insights/steel-annual/", "Steel Annual 2026",
                 "Our Steel Annual 2026 is free to download.", links=[(listed, "PDF")])
    h.site_results = {"steel annual": [page]}
    lookup = h.industry_lookup()
    # title line, /Title, the address searched for; the fourth stem, the
    # address it redirected to, is not
    assert h.site_queries == [f'site:{FERRUM} "steel annual"',
                              f'site:{FERRUM} "gulf metals yearbook"',
                              f'site:{FERRUM} "global steel outlook"']
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]


def test_the_landing_check_finds_a_selling_page_that_prints_the_title_with_its_year(h):
    """M3, the review's phrase-index probe inverted: with its year taken out
    from the middle, the quoted query was a phrase no page prints."""
    root = _host(h, FERRUM)
    title = "Global Steel Outlook 2026: Navigating Overcapacity"
    sale = _shop(h, f"{root}/insights/gso-2026/", f"{title} — Ferrum Research", SELL,
                 links=[("/shop/cart?item=gso-2026", "Add to cart")])
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf([title, GSO_COVER[1]]), content_type="application/pdf")
    h.industry_results = [pdf]
    lookup = h.industry_lookup()
    assert h.site_queries == [f'site:{FERRUM} "global steel outlook"']
    assert h.web.count(sale) == 1 and lookup["filed"] == [] and h.library() == []


# K-M1: a root that sells its one linked report walls it

def test_a_root_that_sells_its_one_linked_report_walls_it(h):
    """The review's M1 probe, inverted: a home page selling its one report,
    which it links, did not wall that report linked directly."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM, root_html=html_page(
        "Ferrum Research", "Global Steel Outlook 2026. Single-user licence: USD 4,950. Buy now.",
        links=[("/files/global-steel-outlook-2026.pdf", "Global Steel Outlook 2026 (PDF)"),
               ("/legal/terms", "Terms of use")]))
    pdf = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    lookup = h.industry_lookup()
    assert h.web.count(pdf) == 0
    assert lookup["filed"] == [] and h.library() == []
    assert _codes(lookup) == ["paywalled"]


def test_a_shop_root_linking_three_free_reports_walls_none_of_them(h):
    """The control K-M1 keeps: a root that links two report files or more
    sells none of them by (b), and its shop wording walls none of the free
    reports it links."""
    from tests.retrieval_harness import html_page
    titles = ["Global Steel Outlook 2026", "Gulf Steel Review 2026", "Steel Trade Monitor 2026"]
    paths = [f"/files/report-{n}.pdf" for n in range(3)]
    root = _host(h, FERRUM, root_html=html_page(
        "Ferrum Research", "Premium report: Steel Price Forecast 2027. Buy now.",
        links=[*[(p, "Download (PDF)") for p in paths], ("/legal/terms", "Terms of use")]))
    for n, (path, title) in enumerate(zip(paths, titles)):
        h.web.serve(f"{root}{path}", _report_pdf([title, "Published by Ferrum Research, "
                                                         "October 2026"]),
                    content_type="application/pdf")
        # each its own clean page, which links it (E1, round 4): the
        # control's point is the shop root walling none of them
        _shop(h, f"{root}/insights/report-{n}/", title, f"Our {title} is free to download.",
              links=[(path, "Download (PDF)")])
    h.industry_results = [f"{root}{p}" for p in paths]
    lookup = h.industry_lookup(max_reports=3)
    assert sorted(f["title"] for f in lookup["filed"]) == sorted(titles)


# K-M2: the landing check reads a download-shaped address as a page

def test_a_selling_page_at_a_download_shaped_address_is_read_by_the_landing_check(h):
    """The review's M2 probe, inverted: every result at /download/...,
    /files/... or /dl/... was dropped, and the selling page there missed."""
    root = _host(h, FERRUM)
    sale = _shop(h, f"{root}/download/global-steel-outlook-2026", "Global Steel Outlook 2026",
                 SELL, links=[("/shop/cart?item=gso-2026", "Add to cart")])
    pdf = f"{root}/reports/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    lookup = h.industry_lookup()
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and h.library() == []
    assert _codes(lookup) == ["paywalled"]


# K-M5: a regional report is filed into its region's cases only

def test_a_gcc_report_is_not_filed_into_a_us_case(h):
    """The review's M5 probe, inverted: a GCC report naming its six markets
    read as global, and was filed into a US case."""
    gcc = ["Saudi Arabia", "the United Arab Emirates", "Qatar", "Kuwait", "Oman", "Bahrain"]
    body = " ".join(f"Steel demand in {c} grew. Prices in {c} rose." for c in gcc)
    pdf = make_pdf(["GCC Steel Market Report 2026", "Published by Gulf Analytics, October 2026"],
                   body + " " + STEEL_BODY * 4, 12)
    p = h.publisher("gulf-analytics.example", title="GCC Steel Market Report 2026",
                    slug="gcc-steel-market")
    p.publish(report=pdf)
    h.industry_results = [p.landing]
    ae = h.industry_lookup(case_id="case-ind-a", country="AE")
    assert [f["title"] for f in ae["filed"]] == ["GCC Steel Market Report 2026"]
    [entry] = h.library()
    assert entry["countries"] == ["AE", "SA", "QA", "KW", "BH", "OM"]
    us = h.industry_lookup(case_id="case-ind-us", country="US", max_reports=1)
    assert us["filed"] == []


# L1: a page the landing search finds that asks to be paid, and names no other report

def test_a_payment_required_page_the_landing_search_finds_covers_the_report(h):
    """The review's L1 probe, inverted: an HTTP 402 at an address that spells
    no title was skipped, the report filed, and its receipt said the search
    found no page."""
    root = _host(h, FERRUM)
    shop = f"https://shop.{FERRUM}/p/88213"
    h.web.serve(f"https://shop.{FERRUM}/robots.txt", "User-agent: *\nAllow: /\n",
                content_type="text/plain")
    h.web.serve(shop, "<html><body>Payment required.</body></html>", status=402)
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    h.site_results = [shop]
    lookup = h.industry_lookup()
    assert h.web.count(shop) == 1
    assert lookup["filed"] == [] and h.library() == []
    assert _codes(lookup) == ["paywalled"]
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["checks"]["no_barrier"]["pass"] is False
    assert shop in receipt["checks"]["no_barrier"]["detail"]


def test_a_selling_page_the_landing_search_finds_that_names_no_report_covers_it(h):
    root = _host(h, FERRUM)
    shop = _shop(h, f"{root}/shop/item-4711/", "Shop — Ferrum Research",
                 "Global Steel Outlook. Add to cart. Price: USD 2,400.")
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    lookup = h.industry_lookup()
    assert h.web.count(shop) == 1
    assert lookup["filed"] == [] and _codes(lookup) == ["paywalled"]


def test_a_selling_page_the_landing_search_finds_that_names_another_report_holds_it(h):
    """INVERTED by round 4's ruling (F3): the page's own title names a
    DIFFERENT report, which round 3 read as no wall for this one, and filed
    it. Found by the search for this report's title, it sells and prints
    that title in its text: the report is HELD, `selling_page_names_it`."""
    root = _host(h, FERRUM)
    _shop(h, f"{root}/insights/gulf-aluminium-review/", "Gulf Aluminium Review 2026 — Ferrum",
          "Includes our Global Steel Outlook figures. Buy now.")
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["selling_page_names_it"]
    [receipt] = h.industry_receipts(lookup["id"])
    assert "1 more sell(s) without being shown to sell this report" in \
        receipt["checks"]["no_barrier"]["detail"]


# L2: the landing check reads first the pages whose address names the report

def test_the_landing_check_reads_first_the_pages_whose_address_names_the_report(h):
    """The review's L2 probe, inverted, and harder: ranked as the search
    listed them, a selling page behind three news pages was never read."""
    root = _host(h, FERRUM)
    news = [_shop(h, f"{root}/news/{n}/", f"Press coverage {n} — Ferrum", "Our outlook is out.")
            for n in range(6)]
    sale = _gso_sale(h, root)
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    h.site_results = [*news, sale]
    lookup = h.industry_lookup()
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and _codes(lookup) == ["paywalled"]


# L3: a wall reads one address however it is written

def test_a_shop_linking_the_report_at_the_www_host_covers_the_file_listed_at_the_bare_host(h):
    """The review's L3 probe, inverted."""
    root = _host(h, FERRUM)
    shop = _shop(h, f"{root}/shop/item-4711/", "Shop — Ferrum Research",
                 "Add to cart. Price: USD 2,400.",
                 links=[(f"https://www.{FERRUM}/files/gso-2026.pdf", "Download after purchase")])
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [shop, pdf]
    lookup = h.industry_lookup()
    assert h.web.count(pdf) == 0
    assert lookup["filed"] == [] and set(_codes(lookup)) == {"paywalled"}


# L6: one case, two editions, two labels

def test_one_case_holds_two_editions_of_one_year_under_two_labels(h):
    """The review's L6 probe, inverted: a January and a March monitor of one
    host were one label and one filename in the case."""
    jan = make_pdf(["Steel Market Monitor January 2026",
                    "Published by Ferrum Research, January 2026"], STEEL_BODY * 4, 12)
    mar = make_pdf(["Steel Market Monitor March 2026",
                    "Published by Ferrum Research, March 2026"], STEEL_BODY * 4, 12)
    p = h.publisher(FERRUM, title="Steel Market Monitor January 2026", slug="smm-jan")
    p.publish(report=jan)
    h.industry_results = [p.landing]
    h.industry_lookup(case_id="case-ind-a")
    q = h.publisher(FERRUM, title="Steel Market Monitor March 2026", slug="smm-mar")
    q.publish(report=mar)
    h.industry_results = [q.landing]
    h.industry_lookup(case_id="case-ind-a", refresh=True)
    docs = h.filed_into("case-ind-a")
    assert len(docs) == 2
    assert len({d["filename"] for d in docs}) == 2
    assert len({d["meta"]["period_label"] for d in docs}) == 2


# ================================================================ the review's fixes, round 4
#
# THE OUTCOME LATTICE. A report is FILED only on positive evidence that its
# publisher releases it free — E1, a page of the publisher's own that sells
# nothing, carries no doubt and links this exact file; E2, the file's own open
# release. A clear wall REFUSES it. Everything in between is HELD for an
# analyst: kept in the library as "held", filed into no case. Four review
# rounds each found a sale worded some way the reader did not know, and the
# report was filed on "no sale found": a deny-list fails open.

def _held(h: IndustryHarness) -> list[dict]:
    return [e for e in h.library() if e["status"] == "held"]


def _free_release(h: IndustryHarness, lookup: dict) -> dict:
    [receipt] = h.industry_receipts(lookup["id"])
    return receipt["checks"]["free_release"]


def test_a_report_is_filed_on_e1_by_the_landing_page_the_walk_reached_it_through(h):
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    assert lookup["held"] == [] and h.site_queries == []
    check = _free_release(h, lookup)
    assert check["pass"] is True and ferrum.landing in check["detail"] and "E1" in check["detail"]


def test_a_report_linked_directly_is_filed_on_e1_by_a_clean_page_the_landing_check_found(h):
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    assert h.site_queries == [f'site:{FERRUM} "global steel outlook"']
    check = _free_release(h, lookup)
    assert check["pass"] is True and ferrum.landing in check["detail"]


def test_a_report_linked_directly_is_filed_on_e1_by_a_clean_root_that_links_it(h):
    """A clean ROOT that links the exact file counts (round 4)."""
    from tests.retrieval_harness import html_page
    pdf = f"https://{FERRUM}/files/gso-2026.pdf"
    root = _host(h, FERRUM, root_html=html_page(
        "Ferrum Research", "Independent research. Our latest outlook is free.",
        links=[("/files/gso-2026.pdf", "Global Steel Outlook 2026 (PDF)"),
               ("/legal/terms", "Terms of use")]))
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    h.site_results = []
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    assert f"{root}/" in _free_release(h, lookup)["detail"]


def test_a_report_stating_its_own_open_release_is_filed_on_e2(h):
    _host(h, FERRUM)
    pdf = f"https://{FERRUM}/files/gso-2026.pdf"
    line = "This report is licensed under a Creative Commons Attribution 4.0 licence."
    h.web.serve(pdf, _report_pdf([*GSO_COVER, line]), content_type="application/pdf")
    h.industry_results = [pdf]
    h.site_results = []
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    check = _free_release(h, lookup)
    assert check["pass"] is True and line in check["detail"] and "E2" in check["detail"]


def test_a_report_with_no_positive_evidence_is_held_and_filed_into_no_case(h):
    """no_free_release: the landing check met no wall, and no page that links
    the file. Held: its bytes kept for a reviewer, no copy in the case, the
    lookup's row and `held` list point at it, and its note says so."""
    from cam.services.retrieval.models import LibraryEntry as Entry
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    h.site_results = []
    lookup = h.industry_lookup(case_id="case-ind-a")
    assert lookup["filed"] == [] and h.filed == [] and h.calls["file"] == 0
    # round 5 (N-L3): `fetched` counts every download, the held one included
    assert lookup["status"] == "none_found" and lookup["fetched"] == 1
    [entry] = h.library()
    assert entry["status"] == "held" and entry["cases_filed"] == 0
    assert entry["held"]["reason"] == "no_free_release"
    assert (entry["held"]["case_id"], entry["held"]["lookup_id"]) == ("case-ind-a", lookup["id"])
    assert entry["held"]["detail"].startswith("Held for an analyst's review: no page of the")
    assert lookup["held"] == [entry["id"]]
    [row] = lookup["skipped"]
    assert row["reason_code"] == "held_for_review" and row["held_reason"] == "no_free_release"
    assert row["library_entry_id"] == entry["id"] and row["reason"] == entry["held"]["detail"]
    assert any("1 report(s) were held for an analyst's review" in n for n in lookup["notes"])
    [receipt] = h.industry_receipts(lookup["id"])
    assert (receipt["outcome"], receipt["document_id"]) == ("held", None)
    assert receipt["id"] == row["receipt_id"] == entry["receipt_id"]
    # the bytes are kept apart, for the reviewer to read
    with h.sessions() as db:
        held = db.get(Entry, entry["id"])
        assert I.read_report(h.settings, held.sha256, held.filename) == ferrum.pdf()
    # and a later case is filed nothing from it: held is not active
    later = h.industry_lookup(case_id="case-ind-b")
    assert later["filed"] == [] and h.filed == []


def test_a_held_report_is_neither_fetched_nor_held_again_by_a_later_lookup(h):
    """Dedupe: the same address held already is not asked for again, and the
    row points at the held entry; the same BYTES at another address are held
    once, and that row points at the held entry too."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    h.site_results = []
    a = h.industry_lookup(case_id="case-ind-a")
    [entry] = _held(h)
    b = h.industry_lookup(case_id="case-ind-b")
    assert h.web.count(ferrum.report) == 1
    assert b["held"] == [entry["id"]] and b["skipped"][0]["receipt_id"] is None
    mirror = f"{ferrum.root}/media/gso.pdf"
    h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
    h.industry_results = [mirror]
    c = h.industry_lookup(case_id="case-ind-c")
    assert len(h.library()) == 1 and c["held"] == [entry["id"]]
    [row] = c["skipped"]
    assert row["reason_code"] == "held_for_review" and row["library_entry_id"] == entry["id"]
    assert [r["outcome"] for r in h.industry_receipts(c["id"])] == ["held"]
    assert a["held"] == [entry["id"]]


def test_a_file_is_fetched_once_per_lookup_and_the_page_reached_later_vouches_for_it(h):
    """F2's second half: listed directly by one search and linked from its
    own page by the next, one file was fetched twice. Fetched once, the page
    reached later is evidence (E1) about that one download."""
    ferrum = h.publisher(FERRUM).publish()
    h.site_results = []
    h.industry_results = {"industry outlook": [ferrum.report],
                          "market report": [ferrum.landing]}
    lookup = h.industry_lookup()
    assert h.web.count(ferrum.report) == 1
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    assert ferrum.landing in _free_release(h, lookup)["detail"]


@pytest.mark.parametrize("listed", ["both", "file_only"])
def test_a_selling_page_linking_the_reports_exact_address_among_two_files_holds_it(h, listed):
    """F2, rule (c): a selling page that is not the host's root links the
    report's exact address among two or more report files. Not a wall — a
    catalogue sells some of what it lists — but no free release either: the
    report is HELD, `selling_page_links_it`, and its file is fetched once."""
    root = _host(h, FERRUM)
    shop = _shop(h, f"{root}/shop/gso-2026/", "Global Steel Industry Outlook Report 2026",
                 "Global Steel Outlook 2026. Single-user licence: USD 4,950. Add to cart.",
                 links=[("/files/gso-sample.pdf", "Free sample (PDF)"),
                        ("/files/global-steel-outlook-2026.pdf", "Full report (PDF)")])
    full = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(full, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.web.serve(f"{root}/files/gso-sample.pdf", _report_pdf(["Sample pages", "Ferrum Research"]),
                content_type="application/pdf")
    h.industry_results = [shop, full] if listed == "both" else [full]
    lookup = h.industry_lookup()
    assert h.web.count(shop) == 1 and h.web.count(full) == 1
    assert lookup["filed"] == [] and h.filed == []
    [entry] = h.library()
    assert entry["status"] == "held" and entry["held"]["reason"] == "selling_page_links_it"
    assert shop in entry["held"]["detail"]


def test_a_catalogue_listing_a_free_report_beside_a_paid_one_holds_the_free_report(h):
    """The round-4 catalogue regression: refused by L1 in round 3, a free
    report a selling catalogue lists beside a paid one is HELD by rule (c),
    not refused (L1 refuses only a page linking one report file at most)."""
    root = _host(h, FERRUM)
    _shop(h, f"{root}/reports/", "Research Reports — Ferrum Research",
          "Global Steel Outlook 2026 — free download.",
          "Steel Price Forecast 2027 — USD 2,400. Buy now.",
          "Gulf Aluminium Review 2026 — free download.",
          links=[("/files/global-steel-outlook-2026.pdf", "Global Steel Outlook 2026"),
                 ("/files/gulf-aluminium-review-2026.pdf", "Gulf Aluminium Review 2026"),
                 ("/shop/cart?item=spf-2027", "Steel Price Forecast 2027")])
    free = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(free, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [free]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and "paywalled" not in _codes(lookup)
    assert [s["held_reason"] for s in lookup["skipped"]] == ["selling_page_links_it"]


@pytest.mark.parametrize("title, h1", [
    ("Checkout — Ferrum Research", "Choose your licence"),
    ("Buy Industry Reports Online — Ferrum Research", None),
    ("Ferrum Research", "Add to your basket"),
])
def test_a_selling_page_headed_with_shop_words_sells_the_report_it_prints(h, title, h1):
    """F3: a shop's heading names no report. Dropped of the publisher's words
    and the shop's, it names nothing, and the page the landing search found
    for the title, selling it and linking no report file, covers it."""
    root = _host(h, FERRUM)
    sale = _shop(h, f"{root}/shop/p/4711/", title,
                 "Global Steel Outlook 2026. Single-user licence: USD 4,950. Buy now.",
                 links=[("/shop/cart?item=4711", "Add to cart")], h1=h1)
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    lookup = h.industry_lookup()
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and _codes(lookup) == ["paywalled"]
    assert _free_release(h, lookup)["pass"] is False


def test_a_selling_page_naming_another_report_and_printing_none_of_this_ones_is_nothing(h):
    """The control F3 keeps: a page whose title names another report and
    whose text prints none of this report's stems neither covers nor holds
    it, and a clean page linking the report files it."""
    root = _host(h, FERRUM)
    other = _shop(h, f"{root}/insights/gulf-aluminium-review/",
                  "Gulf Aluminium Review 2026 — Ferrum", "Aluminium demand. Buy now.")
    own = _shop(h, f"{root}/insights/gso/", "Global Steel Outlook 2026",
                "Our Global Steel Outlook 2026 is free to download.",
                links=[("/files/gso-2026.pdf", "PDF")])
    pdf = f"{root}/files/gso-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    h.site_results = [other, own]
    lookup = h.industry_lookup()
    assert h.web.count(other) == 1
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]


def test_a_doubt_on_the_landing_page_holds_the_report_it_links(h):
    """doubt_on_page: the walk's landing page sells nothing in words, names
    and links the report, and offers a sample by a link. Not a wall, and not
    E1. (Re-fixtured in round 5: its checkout link with an item parameter is
    an add-to-cart link, a SALE under N-H7, and a bare one no doubt at all.)"""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra='<p><a href="/contact/sample-request">Request a sample</a></p>')
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.site_queries == []
    [entry] = h.library()
    assert entry["held"]["reason"] == "doubt_on_page" and ferrum.landing in entry["held"]["detail"]
    assert _free_release(h, lookup)["pass"] is None


def test_a_doubt_on_any_page_beats_the_e1_another_page_gave(h):
    """Doubt beats evidence: the landing check finds a clean page linking the
    file (E1) and, for the same title, a page offering a sample. (Re-fixtured
    in round 5: its add-to-cart link is a SALE under N-H7, which would refuse
    the report, not hold it.)"""
    ferrum = h.publisher(FERRUM).publish()
    cart = _shop(h, f"{ferrum.root}/news/gso-launch/", "Global Steel Outlook 2026 launch",
                 "The outlook is out.", links=[("/contact/sample-request", "Request a sample")])
    h.industry_results = [ferrum.report]
    h.site_results = [ferrum.landing, cart]
    lookup = h.industry_lookup()
    assert h.web.count(ferrum.landing) == 1 and h.web.count(cart) == 1
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["doubt_on_page"]


def test_a_wall_met_anywhere_beats_the_e1_the_walk_gave(h):
    """Wall beats evidence: the report's own clean page names it and links
    it, and a later search returns a page selling it by name."""
    ferrum = h.publisher(FERRUM).publish()
    sale = _shop(h, f"{ferrum.root}/shop/gso-2026/",
                 "Global Steel Outlook 2026 — Ferrum Research", SELL,
                 links=[("/shop/cart?item=gso-2026", "Add to cart")])
    h.industry_results = {"industry outlook": [ferrum.landing], "market report": [sale]}
    lookup = h.industry_lookup(max_reports=2)
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and h.library() == []
    assert "paywalled" in _codes(lookup)


def test_a_licence_marker_beside_a_free_phrase_in_its_own_clause_is_held(h):
    """licence_conflict: a marker that names no buyer, and a free phrase in
    its own clause, is HELD (round 4's ruling)."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([
        *GSO_COVER, "Single-user licence, published free of charge."]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    [entry] = h.library()
    assert entry["held"]["reason"] == "licence_conflict"
    assert "Single-user licence" in entry["held"]["detail"]


def test_the_ministrys_prepared_for_line_is_refused_as_a_buyers_copy(h):
    """INVERTED by round 6's P-O5: the Ministry's line, held as a licence
    conflict by round 4's ruling, is a buyer's stamp — "Prepared for the
    exclusive use of" names whose copy it is — and is refused."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([
        *GSO_COVER, "Prepared for the exclusive use of the Ministry of Industry and published "
        "free of charge."]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]


def test_a_named_buyer_beside_an_open_line_is_still_refused(h):
    """A named buyer still means REFUSED, however open a line beside it."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([
        *GSO_COVER, "Licensed to: Gulf Commercial Bank PJSC",
        "This report is licensed under a Creative Commons Attribution 4.0 licence."]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]
    assert _free_release(h, lookup)["pass"] is False


def test_a_file_that_says_it_is_an_excerpt_of_a_paid_report_is_held(h):
    """sample_of_paid, in wording the confirmation does not read as a teaser:
    held, never filed."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf(
        GSO_COVER, STEEL_BODY + "This excerpt covers the first three chapters. "))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    [entry] = h.library()
    assert entry["held"]["reason"] == "sample_of_paid" and "this excerpt" in \
        entry["held"]["detail"].lower()


@pytest.mark.parametrize("link, filed", [
    ("/files/gso-2026.pdf", True),
    ("https://www.ferrum-research.example/files/gso-2026.pdf#top", True),
    ("/files/gso%2D2026.pdf", True),            # an unreserved character, decoded
    ("/files/gso-2026.pdf/", True),
    ("/files/GSO-2026.pdf", False),             # the path's case is kept
    ("/files/gso-2026.pdf?edition=2", False),   # the query is kept
    ("/files/gso%2F2026.pdf", False),           # a reserved character is not decoded
])
def test_a_clean_page_vouches_only_for_the_exact_address_it_links(h, link, filed):
    """L3's strict half: E1 compares addresses strictly, so a clean page can
    vouch only for the file it links."""
    root = _host(h, FERRUM)
    pdf = f"{root}/files/gso-2026.pdf"
    page = _shop(h, f"{root}/insights/gso/", "Global Steel Outlook 2026",
                 "Our Global Steel Outlook 2026 is out.", links=[(link, "PDF")])
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [pdf]
    h.site_results = [page]
    lookup = h.industry_lookup()
    assert bool(lookup["filed"]) is filed
    if not filed:
        assert [s["held_reason"] for s in lookup["skipped"]] == ["no_free_release"]


def test_an_active_entry_is_held_when_a_selling_page_links_it_among_other_files(h):
    """A doubt met for the library's own copy counts: a later lookup reads a
    selling catalogue (not the root) linking the active report's exact
    address among two report files, and holds the entry. The case that holds
    a copy keeps it; a new case is filed nothing from it."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    [entry] = h.library()
    assert entry["status"] == "active"
    catalogue = _shop(h, f"{ferrum.root}/reports/", "Research Reports — Ferrum Research",
                      "Steel Price Forecast 2027 — USD 2,400. Buy now.",
                      links=[(ferrum.report, "Global Steel Outlook 2026"),
                             ("/files/spf-2027.pdf", "Steel Price Forecast 2027")])
    h.industry_results = [catalogue]
    b = h.industry_lookup(case_id="case-ind-b", refresh=True)
    [entry] = h.library()
    assert entry["status"] == "held" and entry["held"]["reason"] == "selling_page_links_it"
    assert entry["held"]["case_id"] == "case-ind-b" and "held on 2026-10-27" in entry["note"]
    assert any("is held for an analyst's review from the library" in n and "1 case(s)" in n
               for n in b["notes"]), b["notes"]
    assert len(h.filed_into("case-ind-a")) == 1
    c = h.industry_lookup(case_id="case-ind-c")
    assert c["filed"] == [] and h.filed_into("case-ind-c") == []


def test_the_same_bytes_met_with_a_doubt_move_the_active_entry_to_held(h):
    """The same bytes ACTIVE in the library, downloaded again at another
    address through a page with a doubt, move that entry to "held"."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    mirror = f"{ferrum.root}/media/gso.pdf"
    h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
    # a sample offered by a link: the doubt (round 5 re-fixture; a basket link
    # with an item parameter is a SALE under N-H7)
    page = _shop(h, f"{ferrum.root}/insights/gso-mirror/", "Global Steel Outlook 2026",
                 "Our Global Steel Outlook 2026.",
                 links=[(mirror, "PDF"), ("/contact/sample-request", "Request a sample")])
    h.industry_results = [page]
    b = h.industry_lookup(case_id="case-ind-b", refresh=True)
    [entry] = h.library()
    assert entry["status"] == "held" and entry["held"]["reason"] == "doubt_on_page"
    assert b["held"] == [entry["id"]] and b["filed"] == []
    assert len(h.filed_into("case-ind-a")) == 1


def test_a_held_entry_is_withdrawn_when_a_wall_later_covers_it(h):
    ferrum = h.publisher(FERRUM).publish(landing_extra=PAYWALLED)
    h.industry_results = [ferrum.report]
    h.site_results = []
    h.industry_lookup(case_id="case-ind-a")
    [entry] = _held(h)
    h.site_results = None
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-b")
    [entry] = h.library()
    assert entry["status"] == "withdrawn" and "paywall" in entry["note"]


def test_a_held_entry_is_filed_into_no_case_until_approved_then_by_the_next_lookup(h):
    """Approval files nothing itself: the case that held the report gets it on
    its next industry lookup, from the library, as every case does."""
    from cam.services.retrieval.models import LibraryEntry as Entry
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    h.site_results = []
    h.industry_lookup(case_id="case-ind-a")
    [entry] = _held(h)
    again = h.industry_lookup(case_id="case-ind-a")
    assert again["filed"] == [] and h.filed_into("case-ind-a") == []
    with h.sessions() as db:          # what the approve route does to the row
        db.get(Entry, entry["id"]).status = "active"
        db.commit()
    after = h.industry_lookup(case_id="case-ind-a")
    assert [f["library_entry_id"] for f in after["filed"]] == [entry["id"]]
    assert after["from_library"] == 1 and len(h.filed_into("case-ind-a")) == 1


def test_a_held_report_does_not_count_toward_the_reports_a_lookup_wants(h):
    """Held reports are not counted: a named page with a doubt does not end
    the search, and a later report is still fetched and filed."""
    # a sample offered by a link: the doubt (round 5 re-fixture; a cart link
    # with an item parameter is a SALE under N-H7)
    ferrum = h.publisher(FERRUM).publish(
        landing_extra='<p><a href="/contact/sample-request">Request a sample</a></p>')
    metals = h.publisher(METALS, title="Steel Market Report 2026", slug="steel-market",
                         name="Metals Insight").publish()
    h.industry_results = {"industry outlook": [ferrum.landing],
                          "market report": [metals.landing]}
    lookup = h.industry_lookup(max_reports=1)
    assert [f["publisher_host"] for f in lookup["filed"]] == [METALS]
    assert [s["held_reason"] for s in lookup["skipped"]] == ["doubt_on_page"]
    assert lookup["status"] == "complete"


def test_a_clean_page_that_links_the_report_without_naming_it_vouches_for_it_once_checked(h):
    """E1 by the walk, on a landing page that does not name the report: once
    its landing check meets no wall and no doubt, the page it was reached
    through — clean, linking its exact address — is the evidence."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    post = f"{ferrum.root}/news/steel-prices-this-week/"
    h.web.serve(post, html_page("Steel prices this week — Ferrum Research",
                                "Prices firmed again. Our outlook is out.",
                                links=[(ferrum.report, "Read more (PDF)"),
                                       ("/legal/terms", "Terms of use")]))
    h.industry_results = [post]
    h.site_results = []
    lookup = h.industry_lookup()
    assert h.site_queries == [f'site:{FERRUM} "global steel outlook"']
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    assert post in _free_release(h, lookup)["detail"]


# ======================================== round 4's items, end to end (F1, F4-F9, L3)

_CAPS_COVERS = {
    "with_subtitle": ["STEEL OUTLOOK", "Overcapacity, prices and trade in a slowing steel market",
                      "Published by Ferrum Research, October 2026"],
    "title_only": ["STEEL OUTLOOK", "Published by Ferrum Research, October 2026"],
}


def _steel_outlook_sale(h, root: str) -> str:
    return _shop(h, f"{root}/insights/steel-outlook-2026/",
                 "Steel Outlook 2026 — Ferrum Research", SELL,
                 links=[("/shop/cart?item=so-2026", "Add to cart")])


@pytest.mark.parametrize("cover", sorted(_CAPS_COVERS))
@pytest.mark.parametrize("route", ["landing_check", "same_lookup"])
def test_a_report_whose_cover_title_is_in_capitals_is_refused_by_the_page_selling_it(
        h, cover, route):
    """F1, the review's H1 probes inverted: "STEEL OUTLOOK" was a banner and
    in no stem, so the page selling "Steel Outlook 2026" — read by the
    lookup's own search, or only indexed — covered nothing, and the report,
    known by its subtitle or its first body sentence, was filed (held, under
    the lattice). The banner is a stem and is searched for: refused."""
    root = _host(h, FERRUM)
    sale = _steel_outlook_sale(h, root)
    full = f"{root}/dl/4471.pdf"
    h.web.serve(full, _report_pdf(_CAPS_COVERS[cover]), content_type="application/pdf")
    h.industry_results = [full] if route == "landing_check" else [sale, full]
    lookup = h.industry_lookup()
    if route == "landing_check":
        assert f'site:{FERRUM} "steel outlook"' in h.site_queries
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and h.library() == []
    assert "paywalled" in _codes(lookup) and "held_for_review" not in _codes(lookup)


def test_the_landing_check_searches_the_title_under_a_dated_header(h):
    """F5, the review's H5 probe inverted: the dated header "Sector Report |
    March 2026" was the title, the landing check asked "sector report march"
    alone, and the page the index returns for "global steel outlook" was never
    read. The header is never the title line."""
    root = _host(h, FERRUM)
    sale = _gso_sale(h, root)
    full = f"{root}/dl/4471.pdf"
    h.web.serve(full, _report_pdf(["Sector Report | March 2026", "Global Steel Outlook 2026",
                                   "Published by Ferrum Research, March 2026"]),
                content_type="application/pdf")
    h.industry_results = [full]
    lookup = h.industry_lookup()
    assert h.site_queries[0] == f'site:{FERRUM} "global steel outlook"'
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]


def test_the_landing_check_searches_a_covers_other_title_lines_after_its_title(h):
    """F5: every distinct cover stem within the cap of three — the title line,
    then the title block's other lines and banners — before /Title and the
    address."""
    root = _host(h, FERRUM)
    sale = _gso_sale(h, root)
    full = f"{root}/dl/4471.pdf"
    h.web.serve(full, _report_pdf(["GLOBAL STEEL OUTLOOK", "Steel Annual 2026",
                                   "Published by Ferrum Research, October 2026"]),
                content_type="application/pdf")
    h.industry_results = [full]
    lookup = h.industry_lookup()
    assert h.site_queries == [f'site:{FERRUM} "steel annual"',
                              f'site:{FERRUM} "global steel outlook"']
    assert h.web.count(sale) == 1 and lookup["filed"] == [] and _codes(lookup) == ["paywalled"]


def test_a_publisher_printed_otherwise_than_its_domain_is_not_the_title_and_names_no_page(h):
    """F9, the review's probe inverted: "Ferrum Research" at frx.example was
    the title, every page whose title ended in it "named" the report, its
    landing check was never made, and it was filed through a publications
    page that sells nothing."""
    from tests.retrieval_harness import html_page
    host = "frx.example"
    root = _host(h, host)
    sale = _shop(h, f"{root}/insights/global-steel-outlook/",
                 "Global Steel Outlook — Ferrum Research", SELL,
                 links=[("/shop/cart?item=gso", "Add to cart")])
    pubs = f"{root}/publications/"
    h.web.serve(pubs, html_page("Publications — Ferrum Research", "Our research.",
                                links=[("/files/gso.pdf", "Global Steel Outlook (PDF)"),
                                       ("/legal/terms", "Terms of use")]))
    h.web.serve(f"{root}/files/gso.pdf", _report_pdf(["Ferrum Research", "Global Steel Outlook",
                                                      "Published by Ferrum Research, October "
                                                      "2026"]), content_type="application/pdf")
    h.industry_results = [pubs]
    lookup = h.industry_lookup()
    assert h.site_queries == [f'site:{host} "global steel outlook"']
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]


def test_the_name_a_publishers_own_pages_give_it_is_not_the_title(h):
    """F9: a cover line equal to the publisher's og:site_name is its name,
    whatever word it ends in."""
    host = "frx.example"
    root = _host(h, host)
    sale = _shop(h, f"{root}/insights/global-steel-outlook/",
                 "Global Steel Outlook — Ferrum Metals", SELL,
                 links=[("/shop/cart?item=gso", "Add to cart")])
    pubs = f"{root}/publications/"
    h.web.serve(pubs, '<!doctype html><html><head><title>Publications — Ferrum Metals</title>'
                      '<meta property="og:site_name" content="Ferrum Metals"></head><body>'
                      '<h1>Publications</h1><ul><li><a href="/files/gso.pdf">Global Steel Outlook'
                      ' (PDF)</a></li><li><a href="/legal/terms">Terms of use</a></li></ul>'
                      '</body></html>')
    h.web.serve(f"{root}/files/gso.pdf", _report_pdf(["Ferrum Metals", "Global Steel Outlook",
                                                      "Published October 2026"]),
                content_type="application/pdf")
    h.industry_results = [pubs]
    lookup = h.industry_lookup()
    assert h.site_queries == [f'site:{host} "global steel outlook"']
    assert h.web.count(sale) == 1 and lookup["filed"] == [] and _codes(lookup) == ["paywalled"]


@pytest.mark.parametrize("stamp", [
    "Licensed to: The Public Investment Fund. Single-user licence.",
    "This report is free for Ferrum Pro subscribers. Single-user licence.",
    "Complimentary copy for Gulf Commercial Bank PJSC. Not for redistribution.",
])
def test_a_buyers_copy_linked_directly_is_refused_by_its_own_first_pages(h, stamp):
    """F4 and F6, the review's end-to-end probes inverted: with no selling page
    indexed, the copy's own stamp is the only defence, and "The Public
    Investment Fund", "free for subscribers" or a complimentary copy for a
    named client cancelled it (filed, then held under the lattice)."""
    root = _host(h, FERRUM)
    full = f"{root}/files/gso-2026.pdf"
    h.web.serve(full, _report_pdf([*GSO_COVER, stamp]), content_type="application/pdf")
    h.industry_results = [full]
    h.site_results = []
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]


@pytest.mark.parametrize("title", ["Global Steel Outlook | December 2025 | Ferrum Research",
                                   "Global Steel Outlook — Vision 2030 | Ferrum Research"])
def test_a_selling_page_dated_by_its_release_or_a_programme_covers_any_year(h, title):
    """F7, the review's H7 probes inverted: the release date's year and the
    programme's were read as the one plain year sold, the 2026 file listed
    beside the page was fetched past it, and filed when the site search did
    not return the page. Neither is a plain year: the file is never asked for."""
    root = _host(h, FERRUM)
    sale = _shop(h, f"{root}/insights/global-steel-outlook/", title, SELL,
                 links=[("/shop/cart?item=gso", "Add to cart")], h1="Global Steel Outlook")
    full = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(full, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [sale, full]
    h.site_results = []
    lookup = h.industry_lookup()
    assert h.web.count(sale) == 1 and h.web.count(full) == 0
    assert lookup["filed"] == [] and h.library() == [] and set(_codes(lookup)) == {"paywalled"}


def test_an_upload_folders_year_does_not_let_a_walled_report_be_fetched(h):
    """F7: "/wp-content/uploads/2025/10/" read as the report's 2025, and the
    file was fetched past the page selling its 2026 edition."""
    root = _host(h, FERRUM)
    sale = _gso_sale(h, root)
    full = f"{root}/wp-content/uploads/2025/10/global-steel-outlook.pdf"
    h.web.serve(full, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [sale, full]
    lookup = h.industry_lookup()
    assert h.web.count(sale) == 1 and h.web.count(full) == 0
    assert lookup["filed"] == [] and set(_codes(lookup)) == {"paywalled"}


def test_an_undated_cover_filed_earlier_is_withdrawn_by_its_named_selling_page(h):
    """F7, the review's probe inverted: "Global Steel Outlook" (no year on its
    cover, published 2025) was dated by its publication year, so the page
    selling "Global Steel Outlook 2026" by name did not withdraw it, and the
    next case was filed it. A report's period is its cover's printed year."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM)
    h.web.serve(f"{root}/files/gso.pdf", _report_pdf(["Global Steel Outlook",
                                                      "Published by Ferrum Research, October "
                                                      "2025"]), content_type="application/pdf")
    landing = f"{root}/insights/gso/"
    h.web.serve(landing, html_page("Global Steel Outlook — Ferrum Research", "Read the outlook.",
                                   links=[("/files/gso.pdf", "Download (PDF)"),
                                          ("/legal/terms", "Terms of use")]))
    h.industry_results = [landing]
    assert len(h.industry_lookup(case_id="case-ind-a")["filed"]) == 1
    sale = _gso_sale(h, root)
    h.industry_results = [sale]
    h.industry_lookup(case_id="case-ind-b", refresh=True)
    [entry] = h.library()
    assert h.web.count(sale) == 1
    assert entry["status"] == "withdrawn", entry["note"]
    assert h.industry_lookup(case_id="case-ind-c")["filed"] == []


@pytest.mark.parametrize("raw", [
    '<table><tr><th>Price</th><td>USD 4,950</td></tr><tr><th>Format</th><td>PDF</td></tr>'
    '</table><form action="/cart"><input type="submit" value="Add to cart"></form>',
    '<p>USD 4,950</p><iframe src="https://checkout.example-pay.com/b/4711"></iframe>',
    '<p>USD 4,950</p><button><svg><text>Buy now</text></svg></button>',
    '<p>The full report: 120 pages. USD 4,950.</p><p>Order now</p>',
    '<p>The full report: 120 pages. USD 4,950.</p><p>Buy report</p>',
    '<p>The full report: 120 pages, single user.</p><p>Purchase: USD 4,950</p>',
])
def test_a_selling_page_the_text_reader_could_not_see_is_a_wall(h, raw):
    """F8, the review's H8 probes inverted: a price in a table's cells, a
    button's value, a checkout in an iframe, an SVG "Buy now", and calls to
    action the list did not hold. The page the landing search finds covers
    the report: refused, not held."""
    root = _host(h, FERRUM)
    sale = _shop(h, f"{root}/insights/global-steel-outlook-2026/",
                 "Global Steel Outlook 2026 — Ferrum Research", "The full report.", raw)
    full = f"{root}/files/gso-2026.pdf"
    h.web.serve(full, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [full]
    lookup = h.industry_lookup()
    assert h.web.count(sale) == 1
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]


def test_a_steel_reports_own_page_printing_a_market_price_files_it(h):
    """F8's control: "prices averaged USD 650/t" on a free report's own page
    is the steel market's price, not the report's, and the page is E1."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research",
        "Hot-rolled coil prices averaged USD 650/t in the third quarter.",
        "Price: USD 650 per tonne for rebar. Capex cost: USD 2 billion.",
        "Our Global Steel Outlook 2026 is free to download.",
        links=[(ferrum.report, "Download the Global Steel Outlook 2026 (PDF)"),
               ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    assert _free_release(h, lookup)["pass"] is True


@pytest.mark.parametrize("wording", [
    # round 5, N-H7: a sample counts only as a link's or a button's offer, so
    # the offer is now a link; and "Client access" is dropped as a doubt — a
    # subscribers' access (N-M3) stands in for it
    '<a href="/contact/sample-request">Download a free sample of the report</a>',
    "Request a copy of the full report.",
    "Fill in the form below to download the report.",
    "Subscription required."])
def test_an_offer_or_a_request_on_the_landing_page_holds_the_report_it_links(h, wording):
    """F8's doubt signals, end to end: the walk's landing page sells nothing
    in words, but offers a sample, asks to be asked, or restricts access;
    it does not show the report to be free. Held, never filed."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=wording)
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["doubt_on_page"]
    assert [e["status"] for e in h.library()] == ["held"]


@pytest.mark.parametrize("link", ["/files/gso-2026.pdf?ref=shop", "/files/GSO-2026.pdf",
                                  "/files/gso%2D2026.pdf"])
def test_a_shop_writing_the_reports_address_another_way_still_walls_it(h, link):
    """L3's lenient half, the review's probes inverted: the shop's one linked
    file, written with a query, in capitals or percent-encoded, did not cover
    the file the search listed, which was fetched past it."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM)
    shop = f"{root}/shop/item-4711/"
    h.web.serve(shop, html_page("Shop — Ferrum Research", "Add to cart. Price: USD 2,400.",
                                links=[(link, "Download after purchase"),
                                       ("/legal/terms", "Terms of use")]))
    full = f"{root}/files/gso-2026.pdf"
    h.web.serve(full, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results = [shop, full]
    lookup = h.industry_lookup()
    assert h.web.count(shop) == 1 and h.web.count(full) == 0
    assert lookup["filed"] == [] and set(_codes(lookup)) == {"paywalled"}


# ================================================================ the review's fixes, round 5
#
# A REPORT IS ITS BYTES ACROSS THE WHOLE LIBRARY (N-M4, N-M5, N-M6). Every
# status decision about a report's bytes — a reviewer's rejection, a
# withdrawal, a hold, a doubt, a wall — applies by sha256 in EVERY industry,
# and so does every match by address. Looked up within one industry only, a
# report the reviewer rejected, or held for a doubt, was filed by the next
# industry's lookup on its own page's evidence, and a doubt or a refusal met
# for an entry's bytes elsewhere left the entry active and filed.

METALS_IND = {"industry_code": "metals_mining_ind", "industry_name": "Steel and Metals Producers",
              "sector_code": "metals_mining", "sector_name": "Metals and Mining"}
# an offer of a sample, as a link: a doubt on the page that carries it
SAMPLE_LINK = '<p><a href="/contact/sample-request">Request a sample</a></p>'


def _reject(h: IndustryHarness, entry_id: str) -> None:
    """What the retire route does to a HELD entry (main.py): the reviewer's
    rejection. Retired, from held, its bytes deleted."""
    from cam.services.retrieval.models import LibraryEntry as Entry
    with h.sessions() as db:
        row = db.get(Entry, entry_id)
        row.status, row.retired_from = "retired", "held"
        I.delete_held_report(db, h.settings, row)
        db.commit()


def _by_industry(h: IndustryHarness) -> dict[str, dict]:
    return {e["industry_code"]: e for e in h.library()}


def test_a_report_a_reviewer_rejected_is_filed_by_no_lookup_of_any_industry(h):
    """N-M4: rejected while held, in its own industry or any other, a report
    is skipped `rejected_by_reviewer` — neither filed nor held — and matched by
    its address first it is not downloaded again. Matched by its bytes at
    another address, it is not held either."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    h.site_results = []
    h.industry_lookup(case_id="case-ind-a")
    [entry] = _held(h)
    _reject(h, entry["id"])
    h.site_results = None           # its own page is found now: E1
    before = h.web.count(ferrum.report)
    for case_id, industry in (("case-ind-b", METALS_IND), ("case-ind-c", None)):
        later = h.industry_lookup(case_id=case_id, industry=industry)
        assert later["filed"] == [] and later["held"] == [], later
        assert _codes(later) == ["rejected_by_reviewer"], later["skipped"]
        assert later["skipped"][0]["receipt_id"] is None
    assert h.web.count(ferrum.report) == before
    mirror = f"{ferrum.root}/media/gso.pdf"
    h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
    h.industry_results = [mirror]
    m = h.industry_lookup(case_id="case-ind-d", industry=METALS_IND)
    assert m["filed"] == [] and m["held"] == [] and _codes(m) == ["rejected_by_reviewer"]
    assert [e["status"] for e in h.library()] == ["retired"]
    [receipt] = h.industry_receipts(m["id"])
    assert receipt["outcome"] == "unconfirmed"
    assert receipt["checks"]["library_open"]["pass"] is False


def test_bytes_held_for_one_industry_are_held_not_filed_by_another_on_its_own_e1(h):
    """N-M4: held for a doubt in Steel, the same bytes reached by Metals
    through a clean page of the publisher's (E1) are not filed past that
    review: Metals holds them in an entry of its own, with Steel's reason and
    the detail that says why."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=SAMPLE_LINK)
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    [steel] = _held(h)
    assert steel["held"]["reason"] == "doubt_on_page"
    clean = _shop(h, f"{ferrum.root}/research/metals/global-steel-outlook-2026/",
                  "Global Steel Outlook 2026 — Ferrum Research", "Free to download.",
                  links=[(ferrum.report, "Download (PDF)")])
    h.industry_results = [clean]
    metals = h.industry_lookup(case_id="case-ind-b", industry=METALS_IND)
    assert metals["filed"] == [] and h.filed_into("case-ind-b") == []
    mine = _by_industry(h)[METALS_IND["industry_code"]]
    assert mine["status"] == "held" and mine["sha256"] == steel["sha256"]
    assert metals["held"] == [mine["id"]]
    assert mine["held"]["reason"] == "doubt_on_page"
    # round 6, P-O4: the detail the ruling names for bytes held elsewhere on
    # a doubt
    assert "held for Steel and Metals on a doubt" in mine["held"]["detail"]
    assert _by_industry(h)["steel"]["status"] == "held"


def test_a_doubt_met_for_bytes_holds_their_active_entry_in_every_industry(h):
    """N-M4: Steel files the report on E1. Metals reaches the same bytes
    through a page offering a sample (a doubt): its own entry is held, AND
    Steel's active entry is moved to held, so the next Steel case is filed
    nothing from it. The case that holds a copy keeps it."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    assert _by_industry(h)["steel"]["status"] == "active"
    doubtful = _shop(h, f"{ferrum.root}/research/metals/global-steel-outlook-2026/",
                     "Global Steel Outlook 2026 — Ferrum Research", "Our outlook.",
                     links=[(ferrum.report, "Download (PDF)"),
                            ("/contact/sample-request", "Request a sample")])
    h.industry_results = [doubtful]
    h.industry_lookup(case_id="case-ind-b", industry=METALS_IND)
    entries = _by_industry(h)
    assert entries[METALS_IND["industry_code"]]["status"] == "held"
    assert entries["steel"]["status"] == "held"
    assert entries["steel"]["held"]["reason"] == "doubt_on_page"
    c = h.industry_lookup(case_id="case-ind-c")
    assert c["filed"] == [] and h.filed_into("case-ind-c") == []
    assert len(h.filed_into("case-ind-a")) == 1


def test_bytes_withdrawn_for_one_industry_are_refused_by_every_other(h):
    """N-M4: withdrawn by a wall in Steel, the bytes are walled everywhere. A
    year on, the wall itself has run out, but the withdrawal stands: Metals
    reaching the file at its address is refused without a download, and at a
    mirror address is refused by its bytes, its receipt failing as a wall's."""
    from datetime import datetime

    from sqlalchemy import update
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    shop = _shop(h, f"{ferrum.root}/shop/global-steel-outlook-2026/",
                 "Global Steel Outlook 2026 — Ferrum Research", SELL)
    h.industry_results = [shop]
    h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert _by_industry(h)["steel"]["status"] == "withdrawn"
    with h.sessions() as db:
        db.execute(update(PaywallRecord).values(until=datetime(2026, 1, 1)))
        db.commit()
    clean = _shop(h, f"{ferrum.root}/research/metals/global-steel-outlook-2026/",
                  "Global Steel Outlook 2026 — Ferrum Research", "Free to download.",
                  links=[(ferrum.report, "Download (PDF)")])
    h.industry_results = [clean]
    before = h.web.count(ferrum.report)
    m = h.industry_lookup(case_id="case-ind-c", industry=METALS_IND)
    assert m["filed"] == [] and m["held"] == [] and _codes(m) == ["withdrawn"], m["skipped"]
    assert h.web.count(ferrum.report) == before
    mirror = f"{ferrum.root}/media/gso.pdf"
    h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
    clean = _shop(h, f"{ferrum.root}/research/metals/gso-mirror/",
                  "Global Steel Outlook 2026 — Ferrum Research", "Free to download.",
                  links=[(mirror, "Download (PDF)")])
    h.industry_results = [clean]
    n = h.industry_lookup(case_id="case-ind-d", industry=METALS_IND)
    assert n["filed"] == [] and n["held"] == [] and _codes(n) == ["withdrawn"], n["skipped"]
    [receipt] = h.industry_receipts(n["id"])
    assert receipt["checks"]["no_barrier"]["pass"] is False
    assert receipt["checks"]["free_release"]["pass"] is False
    assert len(h.library()) == 1


def test_a_wall_met_for_bytes_withdraws_every_entry_with_those_bytes_in_every_industry(h):
    """N-M4: one file at two addresses, filed by Steel at one and by Metals at
    the other. A shop selling the second address as its one file withdraws
    Metals' entry by its address, and Steel's by its bytes; the Steel lookup
    that met the shop files the entry it planned from the library into no
    case."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM)
    u1, u2 = f"{root}/files/global-steel-outlook-2026.pdf", f"{root}/dl/4471.pdf"
    pdf = _report_pdf(GSO_COVER)
    for url in (u1, u2):
        h.web.serve(url, pdf, content_type="application/pdf")
    for url, link in ((f"{root}/insights/gso/", u1), (f"{root}/insights/gso-mirror/", u2)):
        h.web.serve(url, html_page("Global Steel Outlook 2026 — Ferrum Research",
                                   "Free to download.", links=[(link, "Download (PDF)"),
                                                               ("/legal/terms", "Terms of use")]))
    h.industry_results = [f"{root}/insights/gso/"]
    h.industry_lookup(case_id="case-ind-a")
    h.industry_results = [f"{root}/insights/gso-mirror/"]
    h.industry_lookup(case_id="case-ind-b", industry=METALS_IND)
    assert {e["status"] for e in h.library()} == {"active"} and len(h.library()) == 2
    shop = f"{root}/shop/item-4711/"
    h.web.serve(shop, html_page("Item 4711 — Ferrum Research",
                                "Buy now for USD 4,950. Instant download after payment.",
                                links=[("/dl/4471.pdf", "Your download"),
                                       ("/legal/terms", "Terms of use")]))
    h.industry_results = [shop]
    c = h.industry_lookup(case_id="case-ind-c", refresh=True)
    assert {e["industry_code"]: e["status"] for e in h.library()} == {
        "steel": "withdrawn", METALS_IND["industry_code"]: "withdrawn"}
    assert c["filed"] == [] and h.filed_into("case-ind-c") == []


@pytest.mark.parametrize("met", ["doubt", "doubt_no_refresh", "wall", "rule_c", "bytes"])
def test_everything_met_for_an_address_reaches_the_entry_matched_at_it(h, met):
    """N-M5: a library entry matched by its address is never downloaded again,
    and everything the lookup met for that address reaches it before its row
    is decided: a doubt on the page in front of it, a wall that writes its
    address another way, rule (c), and its bytes met with a doubt at another
    address. Matched by URL, the row read "already_in_library" and the doubt
    was applied to nothing; the entry stayed active and was filed."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    [entry] = h.library()
    if met.startswith("doubt"):
        page = _shop(h, f"{ferrum.root}/research/steel/global-steel-outlook-2026/",
                     "Global Steel Outlook 2026 — Ferrum Research", "Our outlook.",
                     links=[(ferrum.report, "Download (PDF)"),
                            ("/contact/sample-request", "Request a sample")])
        results, expect = [page], ("held", "doubt_on_page")
    elif met == "wall":
        shop = _shop(h, f"{ferrum.root}/shop/item-4711/", "Item 4711 — Ferrum Research",
                     "Buy now for USD 4,950.",
                     links=[("/FILES/Global-Steel-Outlook-2026.pdf", "Your download")])
        results, expect = [ferrum.landing, shop], ("withdrawn", None)
    elif met == "rule_c":
        catalogue = _shop(h, f"{ferrum.root}/reports/", "Research Reports — Ferrum Research",
                          "Steel Price Forecast 2027 — USD 2,400. Buy now.",
                          links=[(ferrum.report, "Global Steel Outlook 2026"),
                                 ("/files/spf-2027.pdf", "Steel Price Forecast 2027")])
        results, expect = [ferrum.landing, catalogue], ("held", "selling_page_links_it")
    else:
        mirror = f"{ferrum.root}/media/gso.pdf"
        h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
        page = _shop(h, f"{ferrum.root}/insights/gso-mirror/", "Global Steel Outlook 2026",
                     "Our Global Steel Outlook 2026.",
                     links=[(mirror, "PDF"), ("/contact/sample-request", "Request a sample")])
        results, expect = [ferrum.landing, page], ("held", "doubt_on_page")
    h.industry_results = results
    before = h.web.count(ferrum.report)
    b = h.industry_lookup(case_id="case-ind-b", refresh=met != "doubt_no_refresh")
    assert h.web.count(ferrum.report) == before
    [entry] = h.library()
    assert (entry["status"], (entry["held"] or {}).get("reason")) == expect
    assert "already_in_library" not in _codes(b), b["skipped"]
    assert b["filed"] == [] and h.filed_into("case-ind-b") == []
    if expect[0] == "held":
        assert b["held"] == [entry["id"]]
        assert any(s["reason_code"] == "held_for_review" and s["library_entry_id"] == entry["id"]
                   for s in b["skipped"])


@pytest.mark.parametrize("state", ["active", "held"])
def test_bytes_refused_at_another_address_withdraw_the_entry_that_holds_them(h, state):
    """N-M6: the library's entry holds a file at one address; a later lookup
    downloads the same bytes at a second address, which a shop sells as its
    one file, and refuses them. The bytes' sha256 is recorded on the shop's
    wall record, the entry is withdrawn — as a wall withdraws any entry it
    covers — and the lookup that refused them files them into its case from
    the library no more than any later one does."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM)
    u1, u2 = f"{root}/files/global-steel-outlook-2026.pdf", f"{root}/dl/4471.pdf"
    pdf = _report_pdf(GSO_COVER)
    for url in (u1, u2):
        h.web.serve(url, pdf, content_type="application/pdf")
    landing = f"{root}/insights/global-steel-outlook-2026/"
    h.web.serve(landing, html_page("Global Steel Outlook 2026 — Ferrum Research",
                                   "Free to download.", links=[(u1, "Download (PDF)"),
                                                               ("/legal/terms", "Terms of use")]))
    if state == "active":
        h.industry_results = [landing]
    else:
        h.industry_results, h.site_results = [u1], []
    h.industry_lookup(case_id="case-ind-a")
    [entry] = h.library()
    assert entry["status"] == state
    shop = f"{root}/shop/item-4711/"
    h.web.serve(shop, html_page("Item 4711 — Ferrum Research",
                                "Buy now for USD 4,950. Instant download after payment.",
                                links=[("/dl/4471.pdf", "Your download"),
                                       ("/legal/terms", "Terms of use")]))
    h.industry_results, h.site_results = [u2], [shop]
    b = h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert "paywalled" in _codes(b)
    [entry] = h.library()
    assert entry["status"] == "withdrawn"
    assert b["filed"] == [] and h.filed_into("case-ind-b") == []
    with h.sessions() as db:
        record = db.query(PaywallRecord).filter(PaywallRecord.url == shop).one()
        assert entry["sha256"] in (record.refused_sha256 or [])
    h.industry_results, h.site_results = [], None
    c = h.industry_lookup(case_id="case-ind-c")
    assert c["filed"] == [] and h.filed_into("case-ind-c") == []


def test_a_wall_covers_the_bytes_it_refused_whatever_its_kind():
    """N-M6: a wall's record of the bytes it refused covers those bytes for
    every kind of wall, wherever the library holds them; read only for a
    licensed copy, a refusal at one address left the same file at another
    filed, withdrawn by nothing and approvable."""
    sha = "a" * 64
    for what in ("page", "copy"):
        wall = I._Wall(key=FERRUM, url=f"https://{FERRUM}/shop/", quote="Buy now", urls=set(),
                       stems=set(), what=what, refused={sha})
        assert wall.covers(FERRUM, urls={f"https://{FERRUM}/elsewhere.pdf"}, sha256=sha)
        assert not wall.covers(FERRUM, urls={f"https://{FERRUM}/elsewhere.pdf"}, sha256="b" * 64)
    record = PaywallRecord(site_key=FERRUM, url=f"https://{FERRUM}/shop/", quote="Buy now",
                           urls=[], stems=[], refused_sha256=[sha], lookup_id="lk")
    entry = LibraryEntry(industry_code="steel", publisher_host=FERRUM, title="Other title",
                         source_url=f"https://{FERRUM}/x.pdf", final_url=f"https://{FERRUM}/x.pdf",
                         sha256=sha, filename="x.pdf")
    [wall] = [I._Wall(key=record.site_key, url=record.url, quote=record.quote, urls=set(),
                      stems=set(), refused=set(record.refused_sha256))]
    assert I._covers_entry(wall, entry)


def test_a_refusal_by_a_wall_an_earlier_lookup_met_records_the_bytes_on_that_wall(h):
    """N-M6: the bytes a remembered wall refuses are recorded on THAT wall's
    record, kept until it runs out as it would have been: refused again by
    the same page's earlier reading, a copy of the same file elsewhere in the
    library was left uncovered."""
    root = _host(h, FERRUM)
    shop = _shop(h, f"{root}/shop/global-steel-outlook-2026/",
                 "Global Steel Outlook 2026 — Ferrum Research", SELL)
    h.industry_results = [shop]
    first = h.industry_lookup(case_id="case-ind-a")
    assert _codes(first) == ["paywalled"]
    with h.sessions() as db:
        [record] = db.query(PaywallRecord).all()
        until = record.until
    pdf = f"{root}/dl/4471.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.industry_results, h.site_results = [pdf], []
    second = h.industry_lookup(case_id="case-ind-b")
    assert _codes(second) == ["paywalled"]
    [receipt] = h.industry_receipts(second["id"])
    with h.sessions() as db:
        [record] = db.query(PaywallRecord).all()
        assert record.refused_sha256 == [receipt["sha256"]] and record.until == until


def test_a_lookup_counts_every_download_as_fetched_held_ones_included(h):
    """N-L3: `fetched` is what was fetched from the web on this lookup. Counted
    only for a report filed, a lookup that downloaded a report and held it
    said it fetched nothing."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.report]
    h.site_results = []
    lookup = h.industry_lookup()
    assert lookup["held"] and lookup["fetched"] == 1


def test_a_rejection_for_one_industry_overrules_another_industrys_unapproved_entry(h):
    """N-M4: Steel filed the report on its own page's evidence; Metals, with no
    evidence, held the same bytes, and Metals' reviewer rejected them. A
    person's rejection beats a lookup's evidence: Steel's next case is filed
    nothing from its entry, and a Steel search that finds the report again is
    told it was rejected. Only a reviewer's approval of Steel's own entry —
    approving one industry's entry approves only that one — stands against
    it. Read on Steel's entry alone, the rejected bytes went on being filed
    into every new Steel case."""
    from cam.services.retrieval.models import LibraryEntry as Entry
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    h.industry_results, h.site_results = [ferrum.report], []
    h.industry_lookup(case_id="case-ind-b", industry=METALS_IND)
    entries = _by_industry(h)
    assert (entries["steel"]["status"], entries[METALS_IND["industry_code"]]["status"]) == \
        ("active", "held")
    _reject(h, entries[METALS_IND["industry_code"]]["id"])
    h.industry_results, h.site_results = [ferrum.landing], None
    c = h.industry_lookup(case_id="case-ind-c")
    assert c["filed"] == [] and h.filed_into("case-ind-c") == []
    assert _codes(c) == ["rejected_by_reviewer"], c["skipped"]
    # not counted toward the minimum either (round 12, M1): the lookup's note
    # names the entry it will not file, and why
    assert any("was not filed from the library, is not counted among the active reports it "
               "holds for" in n and n.endswith(": a reviewer rejected the same bytes as "
                                               f"'{entries[METALS_IND['industry_code']]['title']}'"
                                               f" for the {METALS_IND['industry_name']} industry, "
                                               "and no reviewer has approved them for this one")
               for n in c["notes"]), c["notes"]
    with h.sessions() as db:          # what the approve route leaves on Steel's entry
        db.get(Entry, entries["steel"]["id"]).approved_by = "a-reviewer"
        db.commit()
    d = h.industry_lookup(case_id="case-ind-d")
    assert [f["library_entry_id"] for f in d["filed"]] == [entries["steel"]["id"]]


# ================================================================ round 5, what counts as evidence
#
# WHAT COUNTS AS EVIDENCE, AS A SALE AND AS A DOUBT (N-H1, N-M2, N-M3, N-H7,
# N-L1, N-L2). E2 is a named open licence on the file's own first pages; a
# buyer's or a subscriber's line refuses the copy; a shop's other ways of
# asking are walls; a page's furniture is no doubt; and E1 is found where it
# exists — the strict address read as the same file whatever its scheme or
# tracking parameters, at any host of the publisher's domain, and on the
# listing pages the file's address sits under.

def _direct_pdf(h, cover, *, href: str = "/files/gso-2026.pdf", site_results=()):
    """A report linked directly, with no clean page anywhere unless a test
    serves one, and the landing search answered by `site_results`."""
    root = _host(h, FERRUM)
    pdf = f"{root}{href}"
    h.web.serve(pdf, _report_pdf(cover), content_type="application/pdf")
    h.industry_results = [pdf]
    h.site_results = list(site_results)
    return root, pdf


YOU_STAMPS = [
    "This copy is licensed to you, the purchaser, under the terms of your Ferrum Pro "
    "subscription.",
    "Licensed to: You",
    "This copy is licensed to you - please do not share it.",
]


@pytest.mark.parametrize("stamp", YOU_STAMPS)
def test_a_copy_licensed_to_you_linked_directly_is_refused_as_a_licensed_copy(h, stamp):
    """N-H1, the review's HIGH finding inverted: "you" is the buyer. Read as
    the whole public, the purchaser's stamp became the copy's own open
    release (E2), and the paid copy, linked directly with no selling page
    indexed, was filed. Round 3 refused it."""
    _direct_pdf(h, [*GSO_COVER, stamp])
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]
    assert _free_release(h, lookup)["pass"] is False


SUBSCRIBER_LINES = [
    "This report is free of charge as part of your Ferrum Pro subscription.",
    "This report is free of charge, subject to an active Ferrum Pro subscription.",
    "This report is free to download from the members' area.",
    "This report is freely available within your organisation.",
]


@pytest.mark.parametrize("line", SUBSCRIBER_LINES)
def test_a_subscribers_copy_linked_directly_is_refused_by_its_own_line(h, line):
    """N-M2: a subscriber's line about this copy is a licensed-copy marker.
    Read as "free of charge" (E2), the subscriber's copy was filed."""
    _direct_pdf(h, [*GSO_COVER, line])
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]


def test_a_copy_said_only_to_be_free_with_no_page_vouching_for_it_is_held(h):
    """N-M2: "free of charge" is no E2 any more. With no clean page of the
    publisher's linking the file (E1), the copy is HELD, never filed."""
    _direct_pdf(h, [*GSO_COVER, "This report is free of charge."])
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["no_free_release"]


@pytest.mark.parametrize("line", [
    "This publication is licensed under the Open Government Licence v3.0.",
    "This report is in the public domain.",
    "This work is licensed under CC BY-SA 4.0.",
])
def test_a_copy_released_under_a_named_open_licence_is_filed_on_e2(h, line):
    """N-M2: E2 is a named open licence — Creative Commons in any form, the
    Open Government Licence, the public domain — said of this copy."""
    _direct_pdf(h, [*GSO_COVER, line])
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    check = _free_release(h, lookup)
    assert check["pass"] is True and "E2" in check["detail"]


@pytest.mark.parametrize("wording", [
    "Available to our members. Members can download the full report below.",
    "Subscription required. Ferrum Pro subscribers can download the full report here.",
])
def test_a_members_page_linking_its_full_file_holds_it(h, wording):
    """N-M3, the review's probes inverted: a members' page that links its
    unprotected full file was clean to the reader, so E1, and the members'
    report was filed."""
    root = _host(h, FERRUM)
    full = f"{root}/members/files/gso-2026-full.pdf"
    h.web.serve(full, _report_pdf(GSO_COVER), content_type="application/pdf")
    landing = _shop(h, f"{root}/insights/global-steel-outlook-2026/",
                    "Global Steel Outlook 2026 — Ferrum Research", wording,
                    links=[("/members/files/gso-2026-full.pdf", "Download the full report (PDF)")])
    h.industry_results = [landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["doubt_on_page"]


@pytest.mark.parametrize("wording", [
    "Single User PDF - USD 4,950. Multi User PDF - USD 9,900.",
    "Price: 4,950 USD (excl. VAT).",
    "Report price from USD 4,950. Enquire about pricing.",
])
def test_a_page_selling_by_a_price_form_the_reader_did_not_know_refuses_the_report(h, wording):
    """N-M3: the shop's other ways of asking are walls. The walk's landing
    page selling the report in these words was clean, and its file was
    followed and filed on its E1."""
    root = _host(h, FERRUM)
    full = f"{root}/files/gso-2026.pdf"
    h.web.serve(full, _report_pdf(GSO_COVER), content_type="application/pdf")
    landing = _shop(h, f"{root}/insights/global-steel-outlook-2026/",
                    "Global Steel Outlook 2026 — Ferrum Research", wording,
                    links=[("/files/gso-2026.pdf", "Download the full report (PDF)")])
    h.industry_results = [landing]
    lookup = h.industry_lookup()
    assert h.web.count(full) == 0
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]


_FURNITURE = {
    "newsletter_form": '<footer><form action="/newsletter"><label>Sign up to receive our latest '
                       'research</label><input type="email" name="email"><button>Subscribe'
                       '</button></form></footer>',
    "newsletter_line": '<footer><p>Enter your email to receive our monthly steel briefing.</p>'
                       '</footer>',
    "client_access": '<nav><a href="/client-access">Client access</a></nav>',
    "cart_link": '<nav><a href="/cart">Cart (0)</a></nav>',
    "checkout_link": '<nav><a href="/checkout/">Checkout</a></nav>',
    "for_clients": '<p>We provide bespoke research for clients across the Gulf.</p>',
    "payments_sector": '<nav><a href="/sectors/payments">Payments</a></nav>',
    "table_of_contents": '<p>Download the table of contents, or the full report above.</p>',
    "press_excerpt": '<p>An excerpt from the report appeared in the Gulf Times.</p>',
}


@pytest.mark.parametrize("name", list(_FURNITURE))
def test_a_free_reports_page_furniture_does_not_hold_it(h, name):
    """N-H7, the review's survey inverted: a free report's own landing page
    with the furniture such pages carry is E1, and the report is FILED. Read
    as doubts, these held three free reports in four."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=_FURNITURE[name])
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    assert _free_release(h, lookup)["pass"] is True


@pytest.mark.parametrize("href", [
    "http://ferrum-research.example/files/global-steel-outlook-2026.pdf",
    "https://ferrum-research.example/files/global-steel-outlook-2026.pdf?utm_source=insights"
    "&utm_medium=web",
    "https://ferrum-research.example/files/global-steel-outlook-2026.pdf?gclid=x1&_ga=2.1",
    # the CDN host's case went with round 6's P-O3, which compares the file's
    # host too: `test_a_page_linking_the_cdn_copy_vouches_for_no_other_hosts_file`
])
def test_a_pdf_listed_directly_is_vouched_for_by_its_page_linking_it_another_way(h, href):
    """N-H7: the strict address reads "http" as "https" and drops only the
    known tracking parameters. Compared with the scheme or the campaign's
    parameters kept, the publisher's own clean page linking the very file
    vouched for nothing, and the free report was held."""
    ferrum = h.publisher(FERRUM)
    ferrum.publish()
    from tests.retrieval_harness import html_page
    h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research", "Our Global Steel Outlook 2026 is free.",
        links=[(href, "Download the report (PDF)"), ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    assert ferrum.landing in _free_release(h, lookup)["detail"]


def test_a_page_linking_the_cdn_copy_vouches_for_no_other_hosts_file(h):
    """INVERTED by round 6's P-O3: the page links the file at its CDN host;
    the search lists the address on the main host, and that is the file
    downloaded. E1 compares the file's own host and path, so the page
    vouches for the CDN's file, not this one: held. Read host-collapsed, a
    public page linking one file vouched for another host's at the same path."""
    ferrum = h.publisher(FERRUM)
    ferrum.publish()
    cdn = f"https://cdn.{FERRUM}/files/global-steel-outlook-2026.pdf"
    h.web.serve(f"https://cdn.{FERRUM}/robots.txt", "User-agent: *\nAllow: /\n",
                content_type="text/plain")
    h.web.serve(cdn, ferrum.pdf(), content_type="application/pdf")
    from tests.retrieval_harness import html_page
    h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research", "Our Global Steel Outlook 2026 is free.",
        links=[(cdn, "Download the report (PDF)"), ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["no_free_release"]


def test_a_page_linking_the_same_path_on_another_domain_vouches_for_nothing(h):
    """N-H7's control: any host of the publisher's OWN registrable domain,
    never another domain's file at the same path."""
    ferrum = h.publisher(FERRUM)
    ferrum.publish()
    from tests.retrieval_harness import html_page
    h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research", "Our Global Steel Outlook 2026 is free.",
        links=[(f"https://{METALS}/files/global-steel-outlook-2026.pdf", "PDF"),
               ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["no_free_release"]


def _listing(h, url: str, *body: str, links=()):
    from tests.retrieval_harness import html_page
    h.web.serve(url, html_page("Reports — Ferrum Research", *body,
                               links=[*links, ("/legal/terms", "Terms of use")]))
    return url


def test_a_listing_page_the_files_address_sits_under_is_e1_when_no_search_gives_it(h):
    """N-H7: with no page the search finds linking the file, the directory
    pages its address sits under are read, nearest first, as pages; a clean
    one linking the exact file is E1. Given up before them, a free report on
    the publisher's own report index was held."""
    root, pdf = _direct_pdf(h, GSO_COVER, href="/reports/2026/gso.pdf")
    year = _listing(h, f"{root}/reports/2026/", "This year's reports, free to download.",
                    links=[("/reports/2026/gso.pdf", "Global Steel Outlook 2026 (PDF)")])
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    assert year in _free_release(h, lookup)["detail"]
    assert h.web.count(year) == 1 and h.web.count(pdf) == 1
    # E1 found at the first, the second is not read
    assert h.web.count(f"{root}/reports/") == 0


def test_parent_pages_are_two_at_most_never_the_root_and_never_a_file(h):
    """N-H7's boundary: two parent pages at most, nearest first; never the
    host's root as one (it is read in front of the direct link already); a
    directory that answers with a file is withheld, not read as a page; and
    the file itself is fetched once."""
    root, pdf = _direct_pdf(h, GSO_COVER, href="/a/b/c/gso.pdf")
    h.web.serve(f"{root}/a/b/c/", _report_pdf(GSO_COVER), content_type="application/pdf")
    _listing(h, f"{root}/a/b/", "Our reports.")
    _listing(h, f"{root}/a/", "Our reports.", links=[("/a/b/c/gso.pdf", "PDF")])
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["no_free_release"]
    assert [h.web.count(u) for u in (f"{root}/a/b/c/", f"{root}/a/b/", f"{root}/a/")] == \
        [1, 1, 0]
    assert h.web.count(f"{root}/") == 1 and h.web.count(pdf) == 1


def test_a_parent_page_with_a_doubt_holds_the_report_and_gives_no_e1(h):
    """N-H7: the same doubt rules on a parent page as on any page read for the
    report: a listing that offers samples holds it, and is no E1."""
    root, _pdf = _direct_pdf(h, GSO_COVER, href="/reports/2026/gso.pdf")
    _listing(h, f"{root}/reports/2026/", "This year's reports.",
             links=[("/reports/2026/gso.pdf", "Global Steel Outlook 2026 (PDF)"),
                    ("/contact/sample", "Request a sample")])
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["doubt_on_page"]


def test_a_parent_page_that_sells_the_report_refuses_it(h):
    """N-H7: the same wall rules on a parent page: a listing selling the
    report by name covers it."""
    root, _pdf = _direct_pdf(h, GSO_COVER, href="/reports/2026/gso.pdf")
    _shop(h, f"{root}/reports/2026/", "Global Steel Outlook 2026 — Ferrum Research", SELL,
          links=[("/reports/2026/gso.pdf", "Download after purchase")])
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]


def test_a_selling_page_the_walk_read_printing_the_title_holds_the_report(h):
    """N-L1, the review's probe inverted: F3's rule holds on EVERY selling page
    the lookup read. A bundle's selling page the main search returned, by
    another title and printing this report's, held nothing when a clean
    page the landing check found vouched for the report."""
    root = _host(h, FERRUM)
    full = f"{root}/dl/4471.pdf"
    h.web.serve(full, _report_pdf(GSO_COVER), content_type="application/pdf")
    bundle = _shop(h, f"{root}/shop/steel-bundle-2026/",
                   "Steel Markets Bundle 2026 — Ferrum Research",
                   "The bundle includes the Global Steel Outlook 2026 and the Steel Price Monitor. "
                   "Buy now for USD 6,500.")
    clean = _shop(h, f"{root}/news/new-research-this-month/",
                  "New research this month — Ferrum Research",
                  "Recent publications from our analysts.", links=[("/dl/4471.pdf", "PDF")])
    h.industry_results = [bundle, full]
    h.site_results = [clean]
    lookup = h.industry_lookup()
    assert h.web.count(bundle) == 1 and h.web.count(clean) == 1
    assert lookup["filed"] == []
    assert [(s["reason_code"], s.get("held_reason")) for s in lookup["skipped"]] == \
        [("paywalled", None), ("held_for_review", "selling_page_names_it")]
    [entry] = h.library()
    assert entry["held"]["reason"] == "selling_page_names_it" and bundle in entry["held"]["detail"]


def test_a_doubt_on_the_root_in_front_of_a_direct_link_holds_it(h):
    """N-L2, the review's probe inverted: the root in front of a report linked
    directly can vouch for it (E1), and its doubt holds it as any page's in
    front does. Its "Request access" offer was read as nothing, and the
    report was filed on another page's word."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM, root_html=html_page(
        "Ferrum Research", "Independent research. Request access to our data platform.",
        links=[("/legal/terms", "Terms of use")]))
    full = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(full, _report_pdf(GSO_COVER), content_type="application/pdf")
    _shop(h, f"{root}/insights/global-steel-outlook-2026/",
          "Global Steel Outlook 2026 — Ferrum Research", "Free to download.",
          links=[("/files/global-steel-outlook-2026.pdf", "Download (PDF)")])
    h.industry_results = [full]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    [entry] = h.library()
    assert entry["held"]["reason"] == "doubt_on_page" and f"{root}/" in entry["held"]["detail"]


def test_an_add_to_cart_link_on_the_landing_page_is_a_sale(h):
    """N-H7: a link to a cart, a basket or a checkout that puts the report in
    it is a SALE, not a doubt: the page is a wall, and its file is never
    followed."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra='<p><a href="/checkout/?add-to-cart=4711">Get the printed edition</a></p>')
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert h.web.count(ferrum.report) == 0
    assert lookup["filed"] == [] and h.library() == [] and _codes(lookup) == ["paywalled"]


# ================================================================ the review's fixes, round 6
#
# What a page and a file are evidence of (P-O1 to P-O5, P-C1 to P-C5): a
# server's directory listing is evidence of nothing; a currency amount is a
# market figure, a sale or a doubt, in that order; "members" is not always an
# audience; a gate form's label is its own; a sole cache-busting parameter is
# no part of a report's address; E1 matches the file's own host and path; a
# doubt held for another industry holds the bytes here too; and a photo's
# licence, an audience's licence and a buyer's stamp are no E2.

_AUTOINDEX = ("<!DOCTYPE HTML PUBLIC \"-//W3C//DTD HTML 3.2 Final//EN\"><html><head><title>Index "
              "of {path}</title></head><body><h1>Index of {path}</h1><table><tr><th>Name</th>"
              "<th>Last modified</th><th>Size</th></tr><tr><td><a href=\"../\">Parent Directory"
              "</a></td></tr>{rows}</table><address>Apache/2.4.58 Server at {host} Port 443"
              "</address></body></html>")


def _autoindex(path: str, files, host: str = FERRUM) -> str:
    rows = "".join(f'<tr><td><a href="{f}">{f}</a></td><td>2026-03-02 10:14</td><td>2.1M</td></tr>'
                   for f in files)
    return _AUTOINDEX.format(path=path, rows=rows, host=host)


@pytest.mark.parametrize("indexed", [True, False])
@pytest.mark.parametrize("folder", ["/files/reports/", "/wp-content/uploads/2026/03/"])
def test_a_servers_directory_listing_is_no_evidence_for_the_files_it_lists(h, folder, indexed):
    """P-O1, the review's probes inverted: no page of the publisher's links
    the file; the server lists the folder it sits in. Read as a clean page
    that links the exact file — by the parent-page read, or when a search
    returns the listing itself — it was E1 for every file in the folder."""
    root = _host(h, FERRUM)
    pdf = f"{root}{folder}global-steel-outlook-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    listing = f"{root}{folder}"
    h.web.serve(listing, _autoindex(folder, ["global-steel-outlook-2026.pdf",
                                             "client-pack-gcb.pdf"]))
    h.industry_results = [pdf]
    h.site_results = [listing] if indexed else []
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [(s["reason_code"], s["held_reason"]) for s in lookup["skipped"]] == \
        [("held_for_review", "no_free_release")]


def test_a_directory_listing_the_search_returns_is_never_walked(h):
    """P-O1 on the walk: a listing the main search returns is no landing page
    of the publisher's, so no file it lists is followed through it."""
    root = _host(h, FERRUM)
    pdf = f"{root}/files/reports/global-steel-outlook-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    listing = f"{root}/files/reports/"
    h.web.serve(listing, _autoindex("/files/reports/", ["global-steel-outlook-2026.pdf"]))
    h.industry_results = [listing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.web.count(pdf) == 0
    assert _codes(lookup) == ["no_report_link"]


_MARKET = {
    "gold_per_oz": "Gold price averaged USD 2,400/oz in 2025.",
    "edition_billion": "The 2025 edition: USD 4.9 billion of new capacity.",
}
# Round 8's S1 takes the market-move reading out: a market's price printed
# without its unit is a doubt, and holds the free report it stands in front
# of (the ruled residual). These four filed under round 7's rule 3.
_MARKET_WITHOUT_A_UNIT = {
    "iron_ore_price": "The iron ore price averaged USD 105 in 2025.",
    "copper_record": "The copper price hit a record USD 11,000 in May.",
    "steel_cost": "The cost of steel rose 12% to USD 640.",
    "freight_teu": "Freight cost per TEU rose to USD 3,200.",
}


@pytest.mark.parametrize("name", list(_MARKET))
def test_a_free_page_printing_a_market_price_files_the_report(h, name):
    """C1, the review's probes inverted: a market figure is never a sale.
    Read as one, the free report's own clean page refused it outright, and
    kept the wall for a year."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_MARKET[name]}</p>")
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


@pytest.mark.parametrize("name", list(_MARKET_WITHOUT_A_UNIT))
def test_a_free_page_printing_a_market_price_without_its_unit_holds_the_report(h, name):
    """S1's ruled residual: never a sale, so never a wall, but no longer
    clean either — a doubt, held for a reviewer."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_MARKET_WITHOUT_A_UNIT[name]}</p>")
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _codes(lookup) == ["held_for_review"], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_a_market_price_added_to_a_free_page_does_not_withdraw_the_filed_report(h):
    """C1: filed on E1, the report's page then prints a commodity price. The
    refresh read it as a wall and WITHDREW the free report from the library."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    assert [f["publisher_host"] for f in h.industry_lookup()["filed"]] == [FERRUM]
    # was "The iron ore price averaged USD 105 in 2025.": round 8's S1 reads
    # a market's price without its unit as a doubt, which holds the entry
    # (`test_a_commodity_price_added_to_a_free_page_holds_and_never_withdraws_the_report`);
    # a price in its unit leaves it active
    ferrum.publish(landing_extra="<p>Gold price averaged USD 2,400/oz in 2025.</p>")
    h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert [e["status"] for e in h.library()] == ["active"]


_SALE_OR_DOUBT = {
    "buy_the_report": "Global Steel Outlook 2026 — USD 4,950. Buy the report.",
    "costs": "This report costs USD 4,950.",
    "buy_for": "Buy for USD 4,950.",
    "get_full_for": "Get the full report for $499.",
    "pay_to_download": "Pay USD 4,950 to download.",
    "vat": "£1,995 + VAT. Order your copy.",
    "quote": "Contact us for pricing. Request a quote.",
    "login_account": "Log in to your account to download the full report.",
    "exclusive_to": "Exclusive to Ferrum Pro subscribers.",
    "members_colon": "Members: download the full report below.",
    "create_account": "Create an account to download the report.",
    "join": "Join Ferrum Pro to download.",
}


@pytest.mark.parametrize("name", list(_SALE_OR_DOUBT))
@pytest.mark.parametrize("route", ["walk", "direct"])
def test_a_page_in_the_sale_or_members_wording_round_5_missed_files_nothing(h, name, route):
    """P-O2, the review's probes inverted: in these words a selling or a
    members' page was clean, so E1, and the report it linked was filed —
    reached through it (the walk) or listed directly and vouched for by it."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_SALE_OR_DOUBT[name]}</p>")
    h.industry_results = [ferrum.landing if route == "walk" else ferrum.report]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert {(s["reason_code"], s.get("held_reason")) for s in lookup["skipped"]} <= {
        ("paywalled", None), ("held_for_review", "doubt_on_page"),
        ("held_for_review", "selling_page_names_it")}, lookup["skipped"]


def test_an_amount_no_unit_or_sale_explains_holds_the_report(h):
    """P-O2, rule 3: an amount on the page in front of the report that is no
    market figure and no strong sale is a doubt: held for a reviewer, never
    refused."""
    ferrum = h.publisher(FERRUM).publish(landing_extra="<p>Our outlook: USD 950.</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    [entry] = h.library()
    assert entry["status"] == "held" and entry["held"]["reason"] == "doubt_on_page"
    assert "USD 950" in entry["held"]["detail"]


def _approved_active(h):
    """Ferrum's outlook held for want of evidence, then approved by a
    reviewer (what the approve route leaves): active, approved_by set."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results, h.site_results = [ferrum.report], []
    h.industry_lookup()
    [entry] = h.library()
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry["id"])
        row.status, row.approved_by, row.held_reason = "active", "a-reviewer", None
        db.commit()
    h.site_results = None
    return ferrum, entry["id"]


def test_a_doubt_never_moves_back_to_held_an_entry_a_reviewer_approved(h):
    """P-O2: the reviewer saw the bytes, and a doubt is weaker than that
    judgment. Met with a doubt, the approved entry went back to held, and
    the reviewer's decision was undone by a page offering a sample."""
    ferrum, entry_id = _approved_active(h)
    ferrum.publish(landing_extra='<p><a href="/contact/sample-request">Request a sample</a></p>')
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup(case_id="case-ind-b", refresh=True)
    [entry] = h.library()
    assert (entry["status"], entry["approved_by"]) == ("active", "a-reviewer")
    assert [f["library_entry_id"] for f in lookup["filed"]] == [entry_id]


def test_a_wall_still_withdraws_an_entry_a_reviewer_approved(h):
    """P-O2's other half: a wall is a sale shown, and beats the approval."""
    ferrum, _entry_id = _approved_active(h)
    shop = _shop(h, f"{ferrum.root}/shop/gso-2026/", "Global Steel Outlook 2026 — Shop", SELL,
                 links=[(ferrum.report, "Download after purchase")])
    h.industry_results = [shop]
    lookup = h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert lookup["filed"] == []
    assert [e["status"] for e in h.library()] == ["withdrawn"]


@pytest.mark.parametrize("line, filed", [
    ("This report is free to download for members of the public.", True),
    ("This publication is available free of charge to all member countries.", True),
    # the confirmation reads "available to members" as a teaser's wording
    # (`confirm._INDUSTRY_TEASER_BODY`), which no ruling touched: not a full
    # report, so neither filed nor refused
    ("This report is available to members and non-members alike.", False),
])
def test_a_free_line_naming_members_of_the_public_is_no_subscribers_copy(h, line, filed):
    """P-C2, the review's probes inverted: a clean page links the file (E1),
    and its own line names "members" that are no audience. Read as a
    subscriber's line, it was refused as a licensed copy."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER, line]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert "paywalled" not in _codes(lookup) and h.library(status="withdrawn") == []
    assert bool(lookup["filed"]) is filed, lookup["skipped"]
    if not filed:
        assert _codes(lookup) == ["not_full_report"]


def test_a_page_available_to_members_and_the_public_files_the_report(h):
    """C5: the chamber's page says its report is available to members and
    the public free of charge. Read as "available to members", a paywall,
    the free report was refused."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=(
        "<p>This report is available to members and the public free of charge.</p>"))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


def test_a_newsletter_form_under_the_download_heading_gates_nothing(h):
    """P-C3, the review's probe inverted: the footer's email box took the last
    heading before it — the page's own "Download the report" — as its label,
    and the free report was held as gated."""
    root = _host(h, FERRUM)
    pdf = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    h.web.serve(f"{root}/insights/global-steel-outlook-2026/", (
        "<!doctype html><html><head><title>Global Steel Outlook 2026 — Ferrum Research</title>"
        "</head><body><h1>Global Steel Outlook 2026</h1><p>Our Global Steel Outlook 2026 is free "
        f'to download.</p><h2>Download the report</h2><p><a href="{pdf}">Global Steel Outlook '
        '2026 (PDF)</a></p><p><a href="/legal/terms">Terms of use</a></p><footer><form action="'
        '/newsletter"><input type="email" name="email" placeholder="Your email"><button>Subscribe'
        "</button></form></footer></body></html>"))
    h.industry_results = [pdf]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


def test_a_cache_busting_parameter_on_the_pages_link_still_vouches_for_the_file(h):
    """P-C4, the review's probe inverted: the page links "?v=3", the search
    lists the bare address; kept whole, the parameter gave no E1."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM)
    ferrum.publish()
    h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research", "Our Global Steel Outlook 2026 is free.",
        links=[(ferrum.report + "?v=3", "Download (PDF)"), ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    assert ferrum.landing in _free_release(h, lookup)["detail"]


def test_a_clean_page_does_not_vouch_for_the_same_path_on_another_host(h):
    """P-O3, the review's probe inverted: the search lists the full report on
    the members' host; the public page links a different file at the same
    path on the main host. Compared host-collapsed, the public page vouched
    for the members' copy, and its receipt said it linked "this exact file"."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM)
    members = f"https://members.{FERRUM}/files/global-steel-outlook-2026.pdf"
    h.web.serve(f"https://members.{FERRUM}/robots.txt", "User-agent: *\nAllow: /\n",
                content_type="text/plain")
    h.web.serve(f"https://members.{FERRUM}/", html_page(
        "Ferrum Research members", "Welcome.", links=[(f"{root}/legal/terms", "Terms")]))
    h.web.serve(members, _report_pdf([*GSO_COVER, "Full report"]), content_type="application/pdf")
    h.web.serve(f"{root}/files/global-steel-outlook-2026.pdf",
                _report_pdf([*GSO_COVER, "Executive summary"]), content_type="application/pdf")
    _shop(h, f"{root}/insights/global-steel-outlook-2026/",
          "Global Steel Outlook 2026 — Ferrum Research",
          "Read the executive summary of our Global Steel Outlook 2026.",
          links=[(f"{root}/files/global-steel-outlook-2026.pdf", "Download the report (PDF)")])
    h.industry_results = [members]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [s["held_reason"] for s in lookup["skipped"]] == ["no_free_release"]


@pytest.mark.parametrize("how", ["listed_at_the_cdn", "redirected_to_the_cdn"])
def test_a_cdn_file_the_page_links_by_its_cdn_address_is_vouched_for(h, how):
    """P-O3's control: the page may stand on any host of the publisher's
    domain, and the file it links at the CDN is the file downloaded from the
    CDN — listed there, or reached there by a redirect (the final address)."""
    import httpx

    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM)
    ferrum.publish()
    cdn = f"https://cdn.{FERRUM}/files/global-steel-outlook-2026.pdf"
    h.web.serve(f"https://cdn.{FERRUM}/robots.txt", "User-agent: *\nAllow: /\n",
                content_type="text/plain")
    h.web.serve(cdn, ferrum.pdf(), content_type="application/pdf")
    h.web.serve(f"https://cdn.{FERRUM}/", html_page("Ferrum Research", "Files.",
                                                    links=[("/legal/terms", "Terms of use")]))
    h.web.serve(f"https://cdn.{FERRUM}/legal/terms",
                html_page("Terms of use", TERMS_PERMITTED.format(name="Ferrum Research")))
    h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research", "Our Global Steel Outlook 2026 is free.",
        links=[(cdn, "Download the report (PDF)"), ("/legal/terms", "Terms of use")]))
    if how == "redirected_to_the_cdn":
        h.web.handle(ferrum.report, lambda r: httpx.Response(302, headers={"location": cdn}))
        h.industry_results = [ferrum.report]
    else:
        h.industry_results = [cdn]
    lookup = h.industry_lookup()
    host = f"cdn.{FERRUM}" if how == "listed_at_the_cdn" else FERRUM
    assert [f["publisher_host"] for f in lookup["filed"]] == [host], lookup["skipped"]
    assert ferrum.landing in _free_release(h, lookup)["detail"]


def _hold_for_metals_on(h, ferrum, code: str) -> str:
    """Metals' own entry of Ferrum's bytes, held for `code`, beside Steel's:
    what a hold leaves that did not reach Steel's entry (one inherited from
    a third industry's entry, or made before a doubt moved every entry)."""
    from cam.services.retrieval.models import IndustryLookup
    [steel] = [e for e in h.library() if e["industry_code"] == "steel"]
    with h.sessions() as db:
        src = db.get(LibraryEntry, steel["id"])
        lookup = IndustryLookup(case_id="case-ind-m", case_owner="analyst1",
                                requested_by="analyst1", country="AE", status="complete",
                                industry_code=METALS_IND["industry_code"],
                                industry_name=METALS_IND["industry_name"], request={})
        db.add(lookup)
        db.flush()
        db.add(LibraryEntry(industry_code=METALS_IND["industry_code"], title=src.title,
                            title_stem=src.title_stem, stems=list(src.stems or []),
                            publisher_host=src.publisher_host, source_url=src.source_url,
                            final_url=src.final_url, sha256=src.sha256, filename=src.filename,
                            content_type=src.content_type, period_year=src.period_year,
                            status="held", held_reason=code, lookup_id=lookup.id,
                            held_lookup_id=lookup.id,
                            held_detail=I.held_words(code, "met by a Metals lookup")))
        db.commit()
    return steel["id"]


def test_bytes_held_elsewhere_on_a_doubt_hold_this_industrys_active_entry(h):
    """P-O4: held for Metals on a doubt, the bytes are held in every industry.
    Steel's active entry of them was filed into Steel's next case from the
    library, past the doubt another industry's lookup had met."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup()
    steel_id = _hold_for_metals_on(h, ferrum, "doubt_on_page")
    h.industry_results = []
    nxt = h.industry_lookup(case_id="case-ind-b")
    assert nxt["filed"] == [] and h.filed_into("case-ind-b") == []
    steel = next(e for e in h.library() if e["id"] == steel_id)
    assert steel["status"] == "held" and steel["held"]["reason"] == "doubt_on_page"
    assert "held for Steel and Metals Producers on a doubt" in steel["held"]["detail"]
    # found again by its own E1 on a refresh, it is not filed either
    h.industry_results = [ferrum.landing]
    again = h.industry_lookup(case_id="case-ind-c", refresh=True)
    assert again["filed"] == [] and h.filed_into("case-ind-c") == []


def test_bytes_held_elsewhere_on_a_doubt_hold_a_new_entry_here(h):
    """P-O4: with no entry of its own, this industry holds the bytes another
    holds on a doubt, for that entry's reason, and says so."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=SAMPLE_LINK)
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a", industry=METALS_IND)
    ferrum.publish()
    clean = _shop(h, f"{ferrum.root}/research/steel/gso/", "Global Steel Outlook 2026 — Ferrum",
                  "Free to download.", links=[(ferrum.report, "Download (PDF)")])
    h.industry_results = [clean]
    steel = h.industry_lookup(case_id="case-ind-b")
    assert steel["filed"] == []
    mine = _by_industry(h)["steel"]
    assert mine["status"] == "held" and mine["held"]["reason"] == "doubt_on_page"
    assert "held for Steel and Metals Producers on a doubt" in mine["held"]["detail"]


@pytest.mark.parametrize("own", ["active_entry", "new_entry"])
def test_bytes_held_elsewhere_for_want_of_evidence_do_not_override_this_industrys_e1(h, own):
    """P-O4's other half: `no_free_release` (or `unchecked_paywall`) elsewhere
    is ABSENCE of evidence there, not a doubt; this industry's own E1 files
    the bytes. Held over it, a free report this industry had shown free was
    held for what another industry's lookup did not find."""
    ferrum = h.publisher(FERRUM).publish()
    if own == "active_entry":
        h.industry_results = [ferrum.landing]
        h.industry_lookup()
    h.industry_results, h.site_results = [ferrum.report], []
    h.industry_lookup(case_id="case-ind-b", industry=METALS_IND)
    assert _by_industry(h)[METALS_IND["industry_code"]]["held"]["reason"] == "no_free_release"
    h.industry_results, h.site_results = [ferrum.landing], None
    lookup = h.industry_lookup(case_id="case-ind-c", refresh=own == "active_entry")
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    assert _by_industry(h)["steel"]["status"] == "active"


@pytest.mark.parametrize("line, code", [
    ("Cover photo: steel mill, Wikimedia Commons. This work is licensed under CC BY-SA 4.0.",
     ("held_for_review", "no_free_release")),
    # REFUSED in round 6; round 7's Q-C2 reads "Licensee:" as a stamp only on
    # a line of twelve words or fewer, and this one has thirteen: a label the
    # reader cannot place, beside an open licence, is a conflict, held
    ("Licensee: Gulf Commercial Bank PJSC. This report is licensed under CC BY 4.0.",
     ("held_for_review", "licence_conflict")),
    ("This report is released under CC BY-NC 4.0 to Ferrum Pro subscribers.",
     ("paywalled", None)),
    ("This report is published under CC BY-NC 4.0 for Ferrum Pro members.",
     ("paywalled", None)),
])
def test_a_line_that_is_not_this_copys_open_release_files_nothing(h, line, code):
    """P-O5, the review's probes inverted: linked directly with no page of
    the publisher's indexed, only E2 can file the report, and each of these
    read as the copy's own open release."""
    _direct_pdf(h, [*GSO_COVER, line])
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [(s["reason_code"], s.get("held_reason")) for s in lookup["skipped"]] == [code]


def test_bytes_held_elsewhere_on_a_doubt_hold_the_entry_reached_at_another_address(h):
    """P-O4 through the bytes: Steel reaches its active entry's bytes at a
    mirror address, through a clean page (E1). Held for Metals on a doubt,
    the bytes are held here, and the row says so."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup()
    steel_id = _hold_for_metals_on(h, ferrum, "selling_page_links_it")
    mirror = f"{ferrum.root}/media/gso-2026.pdf"
    h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
    page = _shop(h, f"{ferrum.root}/media/", "Global Steel Outlook 2026 — Ferrum Research",
                 "Free to download.", links=[(mirror, "Download (PDF)")])
    h.industry_results = [page]
    lookup = h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert lookup["filed"] == [] and h.filed_into("case-ind-b") == []
    rows = [s for s in lookup["skipped"] if s["reason_code"] == "held_for_review"]
    assert [(s["library_entry_id"], s["held_reason"]) for s in rows] == \
        [(steel_id, "selling_page_links_it")]
    assert "held for Steel and Metals Producers on a doubt" in rows[0]["reason"]


def test_a_doubt_met_for_an_approved_entrys_bytes_elsewhere_files_it_from_the_library(h):
    """P-O2 through the bytes: the approved entry's bytes reached at another
    address with a doubt on the page in front. The approval stands: the case
    is filed the entry from the library, and the entry stays active."""
    ferrum, entry_id = _approved_active(h)
    mirror = f"{ferrum.root}/media/gso-2026.pdf"
    h.web.serve(mirror, ferrum.pdf(), content_type="application/pdf")
    page = _shop(h, f"{ferrum.root}/media/", "Global Steel Outlook 2026 — Ferrum Research",
                 "Our outlook.", links=[(mirror, "Download (PDF)"),
                                        ("/contact/sample-request", "Request a sample")])
    h.industry_results = [page]
    lookup = h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert [f["library_entry_id"] for f in lookup["filed"]] == [entry_id]
    assert [(e["status"], e["approved_by"]) for e in h.library()] == [("active", "a-reviewer")]


def test_bytes_held_elsewhere_on_a_doubt_are_filed_from_no_approved_entry_either(h):
    """P-O4 beside P-O2: a reviewer approved Steel's entry, and Metals holds
    the same bytes on a doubt. The approval stands — the entry is not moved
    back to held — but the bytes are filed into no case from this library
    while they are held there; the row points at the entry under review."""
    ferrum, entry_id = _approved_active(h)
    _hold_for_metals_on(h, ferrum, "doubt_on_page")
    metals_id = next(e["id"] for e in h.library() if e["industry_code"] != "steel")
    h.industry_results = []
    nxt = h.industry_lookup(case_id="case-ind-b")
    assert nxt["filed"] == [] and h.filed_into("case-ind-b") == []
    steel = next(e for e in h.library() if e["id"] == entry_id)
    assert (steel["status"], steel["approved_by"]) == ("active", "a-reviewer")
    assert any("the approval of this industry's entry" in n for n in nxt["notes"]), nxt["notes"]
    h.industry_results = [ferrum.landing]
    again = h.industry_lookup(case_id="case-ind-c", refresh=True)
    assert again["filed"] == [] and again["held"] == []
    assert [(s["reason_code"], s.get("library_entry_id")) for s in again["skipped"]] == \
        [("held_for_review", metals_id)]


# ================================================================ the review's fixes, round 7
#
# Ambiguity holds (round 7): an amount, a marker or a listing the reader
# cannot place goes to HELD for a reviewer. A strong sale's form walls
# whatever stands beside the amount; an ordinary amount on a free page holds
# its report and never refuses or withdraws it; a zero is nothing.

_BEHIND_A_UNIT = {
    "valued_per_licence": "The full report is valued at USD 4,950 per licence.",
    "price_reached_per_copy": "Introductory price reached USD 4,950 per copy.",
    "site_licence_per_site": "Single-site licence: USD 4,950 per site.",
    "global_licence_per_site": "Global licence USD 9,900 per site.",
    "order_per_organisation": "Order your copy: USD 4,950 per organisation.",
    "price_k": "Price: USD 4.95k.",
    "price_per_site": "Price: USD 4,950 per site.",
    "buy_the_report_per_site": "Buy the report: USD 4,950 per site.",
}


@pytest.mark.parametrize("name", list(_BEHIND_A_UNIT))
@pytest.mark.parametrize("route", ["walk", "direct"])
def test_a_page_selling_the_report_behind_a_per_word_or_a_scale_refuses_it(h, name, route):
    """Q-O1, the review's O7-1 probes inverted: read as a market's figure
    before the sale forms, "per site", "per licence", "4.95k" and a market
    verb before the amount made the selling page clean, so E1, and the sold
    report was FILED."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_BEHIND_A_UNIT[name]}</p>")
    h.industry_results = [ferrum.landing if route == "walk" else ferrum.report]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and h.library() == []
    assert ("paywalled", None) in [(s["reason_code"], s.get("held_reason"))
                                   for s in lookup["skipped"]], lookup["skipped"]


def test_a_report_price_that_dropped_holds_the_report(h):
    """Q-O1: the report's own price dropping is no market's move; read as
    one, the launch offer's page was E1."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra="<p>Launch offer: the report's price dropped to USD 3,960.</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    [entry] = h.library()
    assert (entry["status"], entry["held"]["reason"]) == ("held", "doubt_on_page")


_ORDINARY = {
    "iron_ore_and_coal": "Iron ore: USD 105, coking coal: USD 230.",
    "gdp_per_capita": "GDP per capita USD 21,000.",
    "donate": "Support our work: donate $25.",
    "event_tickets": "Join us at the launch event, tickets from USD 95.",
    "steel_prices_colon": "Steel prices: USD 640 (HRC), USD 710 (CRC).",
    "membership_fee": "Membership fee: USD 500 per year.",
    "licence_fees_from": "Licence fees from USD 2,000 for mining permits.",
    "licence_costs": "A mining licence costs USD 2,000.",
    "print_copy_for": "Order a print copy for USD 45.",
}


@pytest.mark.parametrize("name", list(_ORDINARY))
def test_a_free_page_printing_an_ordinary_amount_holds_the_report_and_walls_nothing(h, name):
    """Q-C1, the review's C7-1 probes inverted: the report's own free page,
    its "Download PDF" link in the next paragraph. Each amount was REFUSED
    as a strong sale and the wall kept a year; each is a doubt, held."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research",
        f"Our Global Steel Outlook 2026 is free to download. {_ORDINARY[name]}",
        links=[(ferrum.report, "Download PDF"), ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [(s["reason_code"], s.get("held_reason")) for s in lookup["skipped"]] == \
        [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_a_commodity_price_added_to_a_free_page_holds_and_never_withdraws_the_report(h):
    """Q-C1, the review's withdrawal probe inverted: filed on E1, the page
    then prints steel prices with no unit. The refresh WITHDREW the free
    report and walled it for a year; it is held for a reviewer instead."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    assert [f["publisher_host"] for f in h.industry_lookup()["filed"]] == [FERRUM]
    ferrum.publish(landing_extra="<p>Steel prices: USD 640 (HRC), USD 710 (CRC).</p>")
    second = h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert not any("withdrawn" in n for n in second["notes"]), second["notes"]
    assert [(e["status"], (e["held"] or {}).get("reason")) for e in h.library()] == \
        [("held", "doubt_on_page")]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_a_basket_total_of_zero_on_the_hosts_root_holds_no_report_it_links(h):
    """Q-C1, rule 4: a shop-enabled site's "Cart £0.00" on its root, in front
    of a report linked directly whose own clean page links it (E1). Read as
    a doubt, it held every report the publisher's root stood in front of."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(f"{ferrum.root}/", html_page(
        "Ferrum Research", "Independent research on metals markets.",
        '<nav><a href="/cart">Cart £0.00</a></nav>', links=[("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.report]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


_PROSE = {
    "downloaded_by_readers": "Last year's edition was downloaded by more than 20,000 readers.",
    "copy_no_issued_to": "Copy no. 3 of the ministerial brief was issued to the cabinet.",
}
# Round 8's S8: these keep a stamp's words in a looser form than its label —
# a "Licensee:" row, "issued to:", "for the sole use of" a capitalised name —
# and are a licence conflict, held for a reviewer, never refused (the C7-2
# prose cases, as ruled)
_PROSE_IN_A_STAMPS_LOOSER_FORM = {
    "licensee_table": "Licensee: Etisalat; licence type: unified; expiry: 2031.",
    "licences_issued_to": "Mining licences issued to: Ma'aden (3), Emirates Global Aluminium (1).",
    "sole_use_terminal": "The terminal operates for the sole use of Vale's Valemax fleet.",
}


@pytest.mark.parametrize("name", list(_PROSE))
def test_a_free_reports_prose_in_a_stamps_words_files_it_on_e1(h, name):
    """Q-C2, the review's C7-2 probes inverted: each line is a free report's
    own prose on its first pages, and the publisher's clean page links it.
    Read as a buyer's stamp, each was REFUSED as a licensed copy."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER, _PROSE[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


@pytest.mark.parametrize("name", list(_PROSE_IN_A_STAMPS_LOOSER_FORM))
def test_a_free_reports_prose_in_a_stamps_looser_form_holds_it_as_a_conflict(h, name):
    """S8: never refused as a licensed copy (Q-C2), never filed past either."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf(
        [*GSO_COVER, _PROSE_IN_A_STAMPS_LOOSER_FORM[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [(s["reason_code"], s["held_reason"]) for s in lookup["skipped"]] == \
        [("held_for_review", "licence_conflict")], lookup["skipped"]


def _caddy(path: str, files) -> str:
    rows = "".join(f'<tr><td><a href="./{f}">{f}</a></td><td>2.1 MiB</td></tr>' for f in files)
    return (f"<!DOCTYPE html><html><head><title>{path}</title></head><body><header><h1>"
            f'<a href="/">/</a>{path}</h1></header><main><table><thead><tr><th><a href="?sort='
            'name">Name</a></th><th><a href="?sort=size">Size</a></th></tr></thead><tbody><tr>'
            f'<td><a href=".."><span>Go up</span></a></td><td>-</td></tr>{rows}</tbody></table>'
            "</main></body></html>")


def _go_fileserver(_path: str, files) -> str:
    return "<pre>\n" + "".join(f'<a href="{f}">{f}</a>\n' for f in files) + "</pre>\n"


@pytest.mark.parametrize("indexed", [True, False])
@pytest.mark.parametrize("server", ["caddy", "go_fileserver"])
def test_a_listing_the_round_6_markers_missed_is_no_evidence_for_its_files(h, server, indexed):
    """Q-O2, the review's O7-2 probes inverted: no page of the publisher's
    links the file; Caddy's browse page or Go's file server lists its folder.
    Read as a clean page linking the exact file, either was E1."""
    root = _host(h, FERRUM)
    folder = "/files/reports/"
    pdf = f"{root}{folder}global-steel-outlook-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    page = {"caddy": _caddy, "go_fileserver": _go_fileserver}[server]
    h.web.serve(f"{root}{folder}", page(folder, ["global-steel-outlook-2026.pdf",
                                                 "client-pack-gcb.pdf"]))
    h.industry_results = [pdf]
    h.site_results = [f"{root}{folder}"] if indexed else []
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [(s["reason_code"], s["held_reason"]) for s in lookup["skipped"]] == \
        [("held_for_review", "no_free_release")]


@pytest.mark.parametrize("marker", ["prose", "layout_table"])
def test_a_listing_marker_on_a_shop_page_never_hides_its_wall(h, marker):
    """Q-O3, the review's O7-3 probes inverted: the landing check reads a
    clean press page linking the exact file (E1) and the shop page selling
    the report by name. A listing marker on the shop page read it as gone:
    its wall counted for nothing, and the sold report was FILED."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM)
    pdf = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    press = f"{root}/press/global-steel-outlook-2026-launch/"
    h.web.serve(press, html_page("Global Steel Outlook 2026 launched — Ferrum Research",
                                 "Ferrum Research today launched its Global Steel Outlook 2026.",
                                 links=[(pdf, "Global Steel Outlook 2026")]))
    sale = "<h1>Global Steel Outlook 2026</h1><p>Price: USD 4,950. Buy now.</p>"
    body = ({"prose": f"{sale}<p>Includes a directory listing for 400 steel producers.</p>",
             "layout_table": f'<table><tr><td><a href="../">&larr; All reports</a></td></tr><tr>'
                             f"<td>{sale}</td></tr></table>"})[marker]
    shop = f"{root}/shop/global-steel-outlook-2026/"
    h.web.serve(shop, "<!doctype html><html><head><title>Global Steel Outlook 2026 — Shop"
                      f"</title></head><body>{body}</body></html>")
    h.industry_results, h.site_results = [pdf], [shop, press]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and _codes(lookup) == ["paywalled"], lookup["skipped"]


def test_a_free_page_that_names_a_directory_listing_in_its_prose_files_the_report(h):
    """Q-C3: the report's own free page says it "includes a directory
    listing for 400 steel producers". Read as a server's listing, the walk
    followed no link on it, and the free report was neither filed nor held."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra="<p>It includes a directory listing for 400 steel producers.</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


def test_a_version_parameter_naming_another_file_vouches_for_nothing_else(h):
    """Q-O4, the review's O7-4 probe inverted: the page links the free
    summary at "?version=summary"; the search lists the full report at
    "?version=full", other bytes at the same path. Dropped as a
    cache-buster, the parameter made the page vouch for the full report."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM)
    pdf = f"{root}/files/global-steel-outlook-2026.pdf"
    summary, full = f"{pdf}?version=summary", f"{pdf}?version=full"
    h.web.serve(summary, _report_pdf([*GSO_COVER, "Executive summary"]),
                content_type="application/pdf")
    h.web.serve(full, _report_pdf([*GSO_COVER, "Full report"]), content_type="application/pdf")
    landing = f"{root}/insights/global-steel-outlook-2026/"
    h.web.serve(landing, html_page("Global Steel Outlook 2026 — Ferrum Research",
                                   "Read the executive summary of our Global Steel Outlook 2026.",
                                   links=[(summary, "Download the summary (PDF)"),
                                          ("/legal/terms", "Terms of use")]))
    h.industry_results = [full]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [(s["reason_code"], s["held_reason"]) for s in lookup["skipped"]] == \
        [("held_for_review", "no_free_release")], lookup["skipped"]


def test_an_email_gate_wrapped_below_its_sections_heading_holds_the_report(h):
    """Q-O5, the review's O7-5 probe inverted: the gate sits in a wrapper
    <div> inside the section headed "Download the full report". Read from
    its parent alone, it had no label: a clean page, E1, FILED."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=(
        '<section><h2>Download the full report</h2><div class="form-wrap"><form action="/dl">'
        '<input type="email" name="email"><button>Submit</button></form></div></section>'))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert [(s["reason_code"], s["held_reason"]) for s in lookup["skipped"]] == \
        [("held_for_review", "doubt_on_page")], lookup["skipped"]


def test_a_member_institutions_only_copy_linked_by_a_clean_page_is_refused(h):
    """Q-C4, the review's O7-6 probe inverted: the file says it is "available
    free of charge to member institutions only", and the publisher's clean
    page links it. Read as no audience, the members' copy was FILED on E1."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf(
        [*GSO_COVER, "This report is available free of charge to member institutions only."]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and _codes(lookup) == ["paywalled"], lookup["skipped"]


def test_a_reports_own_cc_line_after_its_cover_photos_credit_is_e2(h):
    """Q-C5, the review's C7-3 probe inverted: linked directly with no page
    of the publisher's indexed, the file's own CC line after the cover
    photo's credit is E2, and the free report is filed."""
    _direct_pdf(h, [*GSO_COVER, "Cover photo: Reuters. This report is licensed under CC BY 4.0."])
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


# ================================================================ the review's fixes, round 8
#
# Every loose match holds (round 8): the market-move reading is gone, so an
# amount is clean only in a market's units (S1); a zero put on sale, who a
# licence is bought for, a head label a membership's qualifier heads, and a
# next sentence that buys no object are doubts (S2 to S5); tons are a unit
# (S6); the Gulf's currency forms are amounts (S7); a stamp's looser words
# are a licence conflict (S8); a restricting word keeps members an audience
# (S9); a body-level form takes the last heading (S10); a year names an
# edition (S11).

def _held_on(lookup: dict) -> list[tuple[str, str | None]]:
    return [(s["reason_code"], s.get("held_reason")) for s in lookup["skipped"]]


_OWN_PRICE_MOVES = {
    "introductory": "Introductory price fell to USD 3,960.",
    "special": "Special price dropped to USD 3,960.",
    "early_bird": "Early-bird price dropped to USD 3,960.",
    "sale": "Sale price dropped to USD 3,960.",
    "member": "Member price dropped to USD 3,960.",
    "our_price_then_get_the_report": "Our price dropped to USD 3,960 until 31 March. Get the "
                                     "report today.",
    "subscription": "The annual subscription rose to USD 4,950.",
}


@pytest.mark.parametrize("name", list(_OWN_PRICE_MOVES))
def test_the_pages_own_price_put_as_a_market_move_holds_the_report(h, name):
    """S1, the review's R8-O1 probes inverted: read as a market's move, the
    page's own price with a verb before it was clean, so E1, and the sold
    report was FILED. No market verb makes an amount clean."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_OWN_PRICE_MOVES[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


@pytest.mark.parametrize("name", ["introductory", "our_price_then_get_the_report"])
def test_a_page_putting_its_price_as_a_market_move_vouches_for_no_file_listed_directly(h, name):
    """S1, the review's direct-link variant inverted: the search lists the
    PDF; the landing check reads the page that prices it with a verb before
    the amount. Read as clean, it was E1 for the file."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_OWN_PRICE_MOVES[name]}</p>")
    h.industry_results, h.site_results = [ferrum.report], [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


_ZERO_SALES = {
    "member_price_zero": "Member price: USD 0.00",
    "price_zero_with_subscription": "Price: USD 0 (with an annual subscription)",
    "subscribers_pay_zero": "Subscribers pay USD 0 for this report.",
}


@pytest.mark.parametrize("name", list(_ZERO_SALES))
def test_a_zero_put_on_sale_holds_the_report(h, name):
    """S2, the review's R8-O2 probes inverted: a zero read before the sale
    forms cancelled them, and the members' or subscribers' page was E1."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_ZERO_SALES[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


_PER_WHO = {
    "arpu_per_subscriber": "Mobile ARPU averaged AED 85 per subscriber per month.",
    "compliance_cost_per_firm": "The average compliance cost was USD 4,950 per firm.",
    "tenancy_revenue_per_site": "Tower tenancy revenue reached USD 12,000 per site.",
}


@pytest.mark.parametrize("name", list(_PER_WHO))
def test_a_market_figure_per_subscriber_firm_or_site_holds_a_free_report(h, name):
    """S3, the review's R8-C1 probes inverted: read as what a shop sells by,
    "per subscriber", "per firm" and "per site" REFUSED the free report and
    kept the wall a year. Each is a doubt: held, and no wall."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_PER_WHO[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_an_arpu_figure_added_to_a_free_page_holds_and_never_withdraws_the_report(h):
    """S3, the review's withdrawal probe inverted: filed on E1, the page
    then prints ARPU per subscriber. The refresh WITHDREW the free report
    and walled it for a year; it is held for a reviewer instead."""
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    assert [f["publisher_host"] for f in h.industry_lookup()["filed"]] == [FERRUM]
    ferrum.publish(landing_extra=f"<p>{_PER_WHO['arpu_per_subscriber']}</p>")
    second = h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert not any("withdrawn" in n for n in second["notes"]), second["notes"]
    assert [(e["status"], (e["held"] or {}).get("reason")) for e in h.library()] == \
        [("held", "doubt_on_page")]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_a_market_figure_per_seat_still_refuses_the_report(h):
    """S3's ruled residual: "per seat" is a round-5 sold-by form and walls,
    whatever market figure it counts."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra="<p>Cinema admissions averaged SAR 55 per seat.</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == [] and _codes(lookup) == ["paywalled"], lookup["skipped"]


@pytest.mark.parametrize("wording", ["Annual fee: USD 500.", "Standard fee: USD 500 for members.",
                                     "Full price: USD 82 (Brent, the 2025 average)."])
def test_a_label_a_membership_or_a_market_qualifier_heads_holds_the_report(h, wording):
    """S4, the review's R8-C6 probes inverted: each REFUSED a free report as
    a head price label. A label "annual", "standard" or "full" heads is a
    doubt: held."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


@pytest.mark.parametrize("wording", [
    "Iron ore averaged USD 105. Order books at Gulf mills remain full.",
    "GDP per capita reached USD 4,950. Purchase prices for scrap rose 4%.",
])
def test_a_next_sentence_opening_on_order_or_purchase_with_no_object_holds_the_report(h, wording):
    """S5, the review's R8-C2 probes inverted: run into "Order books" and
    "Purchase prices", the window REFUSED the free report."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


@pytest.mark.parametrize("wording", ["Cement: USD 60 per ton.", "Copper: USD 9,800 per metric ton.",
                                     "Exports: USD 640 a ton."])
def test_a_commodity_price_per_ton_files_the_free_report(h, wording):
    """S6, the review's R8-C3 probes inverted: "ton" was no unit, and the
    free report a commodity priced per ton stood in front of was held."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


@pytest.mark.parametrize("wording, ends", [
    ("Price: SR 18,500 per user.", ("paywalled", None)),
    ("Price: Dhs 18,500 per user.", ("paywalled", None)),
    ("Fiyat: 4.950 TL", ("held_for_review", "doubt_on_page")),
    ("Price: 4,950 $ per user.", ("paywalled", None)),
])
def test_a_price_in_the_gulfs_own_currency_forms_files_nothing(h, wording, ends):
    """S7, the review's R8-O6 probes inverted: read as no amount, a price in
    these forms left the selling page clean, so E1, and the report filed."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [ends], lookup["skipped"]


_CC = "This report is licensed under CC BY 4.0."
_STAMPS = {
    "licensee_with_an_order_field": ("Licensee: Gulf Commercial Bank PJSC | Order no: 77812",
                                     ("paywalled", None)),
    "licensee_with_a_semicolon": ("Licensee: Gulf Commercial Bank PJSC; single site",
                                  ("held_for_review", "licence_conflict")),
    "copy_issued_to": ("Copy issued to: Gulf Commercial Bank PJSC",
                       ("held_for_review", "licence_conflict")),
    "downloaded_by_in_a_sentence": ("This copy was downloaded by Jane Doe on 2 March 2026.",
                                    ("held_for_review", "licence_conflict")),
    "is_for_the_exclusive_use_of": ("This document is for the exclusive use of Gulf Commercial "
                                    "Bank PJSC.", ("paywalled", None)),
}


@pytest.mark.parametrize("name", list(_STAMPS))
def test_a_buyers_stamp_in_a_looser_form_beside_a_cc_line_files_nothing(h, name):
    """S8, the review's R8-O3 probes inverted: linked directly with no page
    of the publisher's indexed, a buyer's stamp the label forms missed,
    beside the copy's CC line, was E2, and the buyer's copy was FILED. A
    strict form refuses it; every looser one holds it as a conflict."""
    stamp, ends = _STAMPS[name]
    _direct_pdf(h, [*GSO_COVER, stamp, _CC])
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [ends], lookup["skipped"]


@pytest.mark.parametrize("name", ["licensee_with_an_order_field", "copy_issued_to"])
def test_a_buyers_stamp_in_a_looser_form_on_a_copy_a_clean_page_links_files_nothing(h, name):
    """S8, the review's E1 variant inverted: the publisher's clean page
    links the buyer's copy. Read as no marker, the stamp let E1 file it."""
    stamp, ends = _STAMPS[name]
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER, stamp]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [ends], lookup["skipped"]


def test_a_stamps_words_opening_a_wrapped_line_hold_a_free_report_as_a_conflict(h):
    """S8, the review's R8-C5 probe inverted: a PDF wraps its prose, and the
    C7-2 terminal sentence broke before "for the exclusive use of". Read as
    a stamp at a line's start, it REFUSED the free report; a line that
    continues a sentence is no line start, and the stamp's words there are
    a conflict, held."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf(
        [*GSO_COVER, "The new terminal at Ras Al Khair is reserved",
         "for the exclusive use of Ma'aden's phosphate exports."]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


_NARROWED_MEMBERS = {
    "which_subscribe": "This report is available free of charge to member institutions which "
                       "subscribe to Ferrum Pro.",
    "comma_only": "This report is available free of charge to member institutions, only.",
    "alone": "This report is available free of charge to member institutions alone.",
    "exclusively": "This report is available free of charge to member institutions exclusively.",
}


@pytest.mark.parametrize("name", list(_NARROWED_MEMBERS))
def test_a_members_copy_narrowed_in_other_words_linked_by_a_clean_page_is_held(h, name):
    """S9, the review's R8-O4 probes inverted: narrowed in words round 7
    did not list, the members' copy named no audience and was FILED on E1.
    Round 8 REFUSED each as a subscriber's copy; a narrowing only round 8's
    words make is a licence conflict (T1, round 9), held for a reviewer."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER,
                                                             _NARROWED_MEMBERS[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


@pytest.mark.parametrize("wording", [
    "Available exclusively to members and the public with a Ferrum Pro subscription.",
    "Available to members and the public who are Ferrum Pro subscribers.",
])
def test_members_and_a_narrowed_public_on_the_page_hold_the_report(h, wording):
    """S9, the review's C5 page probes inverted: read as the public, each
    members' page walled nothing, and the report it linked was FILED. Round
    8 walled the page; narrowed only by round 8's words, it is a doubt (T1,
    round 9), and the report is held."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_a_free_report_for_members_of_the_public_only_files_on_e1(h):
    """S9's exception, the review's R8-C4 probe inverted: "members of the
    public only" is everyone. Read as narrowed, the free report the
    publisher's clean page links was REFUSED as a subscriber's copy."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf(
        [*GSO_COVER, "This report is free to download for members of the public only."]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


def test_an_email_gate_under_its_heading_directly_in_the_body_holds_the_report(h):
    """S10, the review's R8-O5 probe inverted: the form sits straight under
    <body> below "Get the full report". Never reading the body's headings,
    the gate had no label: a clean page, E1, FILED."""
    ferrum = h.publisher(FERRUM).publish()
    # served whole: `html_page` wraps what it is given in a paragraph, which
    # would hold the heading and the form together
    h.web.serve(ferrum.landing, "<!doctype html><html><head><title>Global Steel Outlook 2026 — "
                                "Ferrum Research</title></head><body><h1>Global Steel Outlook "
                                "2026</h1><h2>Get the full report</h2><form action=\"/lead\">"
                                "<input type=\"email\" name=\"email\"><input type=\"submit\" "
                                f"value=\"Go\"></form><p><a href=\"{ferrum.report}\">PDF</a></p>"
                                "<p><a href=\"/legal/terms\">Terms of use</a></p></body></html>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


def test_a_year_valued_version_parameter_vouches_for_no_other_edition(h):
    """S11, the review's R8-O7 probe inverted: the page links last year's
    edition at "?version=2025"; the search lists "?version=2026", other
    bytes at the same path. Dropped as a cache-buster, the year made the
    page vouch for the file it does not link."""
    from tests.retrieval_harness import html_page
    root = _host(h, FERRUM)
    pdf = f"{root}/files/global-steel-outlook-2026.pdf"
    h.web.serve(f"{pdf}?version=2025", _report_pdf(GSO_COVER), content_type="application/pdf")
    h.web.serve(f"{pdf}?version=2026", _report_pdf([*GSO_COVER, "Second printing"]),
                content_type="application/pdf")
    landing = f"{root}/insights/global-steel-outlook-2026/"
    h.web.serve(landing, html_page("Global Steel Outlook 2026 — Ferrum Research",
                                   "The outlook covers steel demand by region.",
                                   links=[(f"{pdf}?version=2025", "Download the report (PDF)"),
                                          ("/legal/terms", "Terms of use")]))
    h.industry_results = [f"{pdf}?version=2026"]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "no_free_release")], lookup["skipped"]


# ================================================================ the review's fixes, round 9
#
# A reading new in round 8 that matches on loose wording holds, and never
# refuses, walls or withdraws (round 9): a restricting word only round 8
# reads makes a members' copy a licence conflict and a members' page a
# doubt, and a relative clause, a negated word or "the public only" narrows
# nothing (T1); prose that "is for the exclusive use of" a company is loose
# (T2), as is a bulleted bare "Licensee:" (T3); the plain words of a sale
# are a doubt (T4); more of a stamp's words are a conflict (T5); more
# narrowing words (T6); more currency forms (T8); ordinary words are no
# amounts (T9); more of a market's units (T10); three more listings (T11).

_PLAIN_RELEASE = {
    "member_countries_which_use": "This report is available free of charge to all member "
                                  "countries, which use it to plan their budgets.",
    "member_states_that_request": "This report is available free of charge to member states "
                                  "that request it.",
    "public_who_wish": "This publication is available free of charge to members of the public "
                       "who wish to obtain a copy.",
    "public_who_may_reproduce": "This report is free to download for members of the public, "
                                "who may reproduce it with attribution.",
    "non_members_alike_which": "This report is available free of charge to members and "
                               "non-members alike, which reflects our mandate.",
    "public_registered_charities": "This report is free for members of the public, registered "
                                   "charities and schools.",
}


@pytest.mark.parametrize("name", list(_PLAIN_RELEASE))
def test_a_free_reports_release_line_with_no_restricting_word_files_on_e1(h, name):
    """T1, the review's R9-C1 probes inverted: "which", "who" or "that" and
    any verb narrowed P-C2's exclusions, so an intergovernmental body's own
    release line was a subscriber's line, and the free report its clean page
    links was REFUSED as a licensed copy. With no restricting word in the
    clause, the exclusion stands as in round 7, and E1 files it."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER, _PLAIN_RELEASE[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


_NARROWED_BEYOND_S9 = {
    "in_good_standing": "This report is available free of charge to member institutions in "
                        "good standing.",
    "upon_payment": "This report is available free of charge to member institutions upon "
                    "payment of the annual fee.",
    "colon_subscribers": "This report is available free of charge to member institutions: "
                         "Ferrum Pro subscribers.",
    "under_their_licence": "This report is available free of charge to member institutions "
                           "under their Ferrum Pro licence.",
}


@pytest.mark.parametrize("name", list(_NARROWED_BEYOND_S9))
def test_a_members_copy_narrowed_in_words_round_8_did_not_list_is_held(h, name):
    """T6, the review's R9-O4 probes inverted: narrowed in words S9 did not
    list, the members' copy named no audience and was FILED on E1. Each is a
    licence conflict, held."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER,
                                                             _NARROWED_BEYOND_S9[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


_PUBLIC_PAGES = {
    "who_can_download": "Available to members and the public, who can download it below.",
    "public_only": "Available to members and the public only.",
    "no_login_required": "Available to members and the public with no login required.",
    "registered_or_not": "Available to members and the public, registered or not.",
}


@pytest.mark.parametrize("name", list(_PUBLIC_PAGES))
def test_members_and_the_public_no_restricting_word_narrows_files_the_report(h, name):
    """T1, the review's R9-C1 page probes inverted: a relative clause with
    no restricting word, "only" after the public, and a negated login or
    registration each narrowed C5's "members and the public", so "Available
    to members" walled the page and the free report was REFUSED."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_PUBLIC_PAGES[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


def test_members_and_the_public_who_can_download_never_withdraws_the_filed_report(h):
    """T1, the review's withdrawal probe inverted: filed on E1, the page then
    adds "who can download it below". Read as a members' wall, the refresh
    WITHDREW the free report and walled it."""
    ferrum = h.publisher(FERRUM).publish(landing_extra="<p>Available to members and the "
                                                       "public.</p>")
    h.industry_results = [ferrum.landing]
    assert [f["publisher_host"] for f in h.industry_lookup()["filed"]] == [FERRUM]
    ferrum.publish(landing_extra=f"<p>{_PUBLIC_PAGES['who_can_download']}</p>")
    second = h.industry_lookup(case_id="case-ind-b", refresh=True)
    assert not any("withdrawn" in n for n in second["notes"]), second["notes"]
    assert [e["status"] for e in h.library()] == ["active"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def _plant_e1_entry(h, cover: list[str], *, approved: bool) -> tuple[str, str]:
    """A library entry filed on E1 in an earlier round, its bytes stored, as
    the startup sweep finds it."""
    from cam.services.retrieval.models import ROUTE_INDUSTRY, Receipt
    content = _report_pdf(cover)
    sha = I.E._sha(content)
    pdf = f"https://{FERRUM}/files/global-steel-outlook-2026.pdf"
    I.store_report(h.settings, sha, "global-steel-outlook-2026.pdf", content)
    with h.sessions() as db:
        detail = (f"https://{FERRUM}/insights/global-steel-outlook-2026/, a page of {FERRUM}'s "
                  "own that sells nothing and carries no doubt, links this exact file (E1)")
        receipt = Receipt(route=ROUTE_INDUSTRY, source_url=pdf, final_url=pdf, sha256=sha,
                          original_sha256=sha, lookup_id="lookup-earlier", kind="industry_report",
                          size_bytes=len(content), outcome="filed", case_id="case-ind-a",
                          checks={"free_release": {"pass": True, "detail": detail}})
        db.add(receipt)
        db.flush()
        entry = LibraryEntry(industry_code="steel", country="", countries=[],
                             title="Global Steel Outlook 2026", title_stem="global steel outlook",
                             stems=["global steel outlook"], publisher_host=FERRUM, source_url=pdf,
                             final_url=pdf, sha256=sha, size_bytes=len(content),
                             filename="global-steel-outlook-2026.pdf",
                             content_type="application/pdf", period_year=2026,
                             receipt_id=receipt.id, status="active", fetched_at=I.utcnow(),
                             updated_at=I.utcnow())
        if approved:
            entry.approved_by, entry.approved_at = "reviewer1", I.utcnow()
        db.add(entry)
        db.commit()
        return entry.id, sha


_SWEPT_PROSE = {
    "member_countries_which_use": _PLAIN_RELEASE["member_countries_which_use"],
    "public_who_wish": _PLAIN_RELEASE["public_who_wish"],
    "terminal_is_for": "The Jebel Ali terminal is for the exclusive use of DP World's container "
                       "fleet.",
}


@pytest.mark.parametrize("name", list(_SWEPT_PROSE))
def test_the_startup_sweep_keeps_an_approved_free_report_whose_prose_round_8_refused(h, name):
    """T1 and T2, the review's sweep probe inverted: read again at startup,
    a relative clause after "member countries" and a terminal "for the
    exclusive use of" a company made an APPROVED free report a licensed
    copy: withdrawn, and its bytes walled for good. Neither is a licensed
    copy; the reviewer's approval stands."""
    entry_id, sha = _plant_e1_entry(h, [*GSO_COVER, _SWEPT_PROSE[name]], approved=True)
    with h.sessions() as db:
        assert I.hold_unevidenced(db, now=I.utcnow(), settings=h.settings) == []
        db.commit()
    with h.sessions() as db:
        assert db.get(LibraryEntry, entry_id).status == "active"
        assert sha not in I.walled_bytes(db)
        assert db.query(PaywallRecord).count() == 0


def test_the_startup_sweep_holds_an_unapproved_report_whose_prose_is_a_loose_stamp(h):
    """T2: unapproved, the same terminal line is a licence conflict at
    startup: held for a reviewer, never withdrawn or walled."""
    entry_id, sha = _plant_e1_entry(h, [*GSO_COVER, _SWEPT_PROSE["terminal_is_for"]],
                                    approved=False)
    with h.sessions() as db:
        assert I.hold_unevidenced(db, now=I.utcnow(), settings=h.settings) == [entry_id]
        db.commit()
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.held_reason) == ("held", "licence_conflict")
        assert sha not in I.walled_bytes(db)


_FACILITY_PROSE = {
    "terminal_is_for": _SWEPT_PROSE["terminal_is_for"],
    "pipeline_is_for": "The East-West pipeline is for the exclusive use of Saudi Aramco.",
    "berths_are_for": "Both berths are for the exclusive use of Qatar Petroleum.",
    "land_is_for_the": "The land bank is for the exclusive use of the Ministry of Housing.",
}


@pytest.mark.parametrize("name", list(_FACILITY_PROSE))
def test_prose_saying_a_facility_is_for_the_exclusive_use_of_a_company_holds_a_free_report(
        h, name):
    """T2, the review's R9-C2 probes inverted: "is for the exclusive use of"
    a capitalised name was a strict stamp anywhere, so the free report a
    clean page links was REFUSED for its prose about a berth or a pipeline.
    Said of anything but the document, it is a conflict, held."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER, _FACILITY_PROSE[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


_BULLETED_LICENSEE = {
    "key_facts_bullet": ["Key facts:", "· Licensee: Ooredoo Qatar", "· Spectrum: 3.5 GHz"],
    "dash_list": ["Licences awarded in 2025:", "- Licensee: Ma'aden"],
}


@pytest.mark.parametrize("name", list(_BULLETED_LICENSEE))
def test_a_bulleted_licensee_line_in_a_free_reports_facts_holds_it(h, name):
    """T3, the review's R9-C6 probes inverted: a bulleted "Licensee:" in a
    key-facts list was a strict stamp, and the free report was REFUSED."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER,
                                                             *_BULLETED_LICENSEE[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


_PLAIN_SALES = {
    "buy_the_report_button": ("The definitive guide to the Gulf steel market.",
                              f'<p><a class="btn" href="https://{FERRUM}/shop/gso-2026">Buy the '
                              "report</a></p>"),
    "order_your_copy": ("Order your copy of the Global Steel Outlook 2026 today.", ""),
    "buy_the_pdf": ("The definitive guide.", "<p><button>Buy the PDF</button></p>"),
    "purchase_a_copy": (f"To purchase a copy, contact sales@{FERRUM}.", ""),
    "contact_us_to_buy": ("Contact us to buy the report.", ""),
    "become_a_subscriber": ("Become a subscriber to access the full report.", ""),
    "sign_up_to_download": ("Sign up to download the report.", ""),
    "members_get_it": ("Full report available to Ferrum Pro members.", ""),
}


@pytest.mark.parametrize("name", list(_PLAIN_SALES))
def test_a_selling_page_that_asks_to_buy_in_plain_words_holds_the_report(h, name):
    """T4, the review's R9-O1 probes inverted: with no amount on the page,
    "Buy the report", "Order your copy" and their kin were no wall and no
    doubt, and the selling page was E1 for the report it links. Each is a
    doubt: held, never a wall."""
    text, extra = _PLAIN_SALES[name]
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{text}</p>{extra}")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


_LOOSER_STAMPS = {
    "copy_was_purchased_by": "This copy was purchased by Gulf Commercial Bank PJSC on 2 March "
                             "2026.",
    "downloaded_on_by": "Downloaded on 2 March 2026 by Jane Doe (Gulf Commercial Bank PJSC)",
    "licensed_user": "Licensed user: Jane Doe, Gulf Commercial Bank PJSC",
    "prepared_for": "Prepared for: Gulf Commercial Bank PJSC",
    "licencee_spelling": "Licencee: Gulf Commercial Bank PJSC",
    "this_copy_issued_to": "This copy issued to Gulf Commercial Bank PJSC.",
}


@pytest.mark.parametrize("name", list(_LOOSER_STAMPS))
def test_a_buyers_stamp_in_more_words_beside_a_cc_line_holds_the_copy(h, name):
    """T5, the review's R9-O3 probes inverted: linked directly, a buyer's
    stamp in words no form read, beside the copy's CC line, was E2, and the
    buyer's copy was FILED. Each is a conflict, held."""
    _direct_pdf(h, [*GSO_COVER, _LOOSER_STAMPS[name], _CC])
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


_MORE_CURRENCIES = {
    "india_rs": ("Price: Rs. 1,25,000 (single user)", ("paywalled", None)),
    "dirham_dhs_stop": ("Price: Dhs. 18,500 per user", ("paywalled", None)),
    "saudi_arabic": ("السعر: 18,500 ريال", ("held_for_review", "doubt_on_page")),
    "sweden_sek": ("Price: SEK 49,500", ("paywalled", None)),
    "poland_pln": ("Price: PLN 19,000", ("paywalled", None)),
    "korea_krw": ("Price: KRW 6,500,000", ("paywalled", None)),
    "china_rmb": ("Price: RMB 35,000", ("paywalled", None)),
}


@pytest.mark.parametrize("name", list(_MORE_CURRENCIES))
def test_a_price_in_more_currency_forms_files_nothing(h, name):
    """T8, the review's R9-O2 probes inverted: read as no amount, a price in
    these forms left the selling page clean, so E1, and the report filed."""
    wording, ends = _MORE_CURRENCIES[name]
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [ends], lookup["skipped"]


_ORDINARY_WORDS = {
    "euro_5_diesel": "The new refinery produces Euro 5 diesel for export.",
    "euro_6_standard": "New trucks must meet Euro 6 emission standards from 2027.",
    "romanian_postcode": "Ferrum Research, Str. Victoriei 12, Bucharest, RO 010101.",
    "trial_offer": "Try 14 days of Ferrum Pro free.",
}


@pytest.mark.parametrize("name", list(_ORDINARY_WORDS))
def test_an_ordinary_word_read_as_an_amount_no_longer_holds_a_free_report(h, name):
    """T9, the review's R9-C4 probes inverted: "Euro 5", "Euro 6", the
    postcode "RO 010101" and "Try 14 days" read as amounts, and the free
    report was held."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_ORDINARY_WORDS[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


_MORE_UNITS = {
    "dubai_per_sq_ft": "Dubai residential prices rose to AED 1,450 per sq ft.",
    "per_square_metre": "Riyadh office rents rose to SAR 1,200 per square metre.",
    "iron_ore_dmt": "Iron ore averaged USD 105/dmt in 2025.",
    "gold_troy_oz": "Gold averaged USD 2,400/troy oz.",
    "per_liter": "Diesel averaged USD 0.62 per liter.",
    "us_scale_t": "The global steel market reached $1.2T in 2025.",
}


@pytest.mark.parametrize("name", list(_MORE_UNITS))
def test_a_market_figure_in_more_of_a_markets_units_files_the_free_report(h, name):
    """T10, the review's R9-C3 probes inverted: a market's figure in a unit
    rule 1 did not list — "per sq ft", "/dmt", "/troy oz", "$1.2T" — was a
    doubt, and the free report it stood in front of was held."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_MORE_UNITS[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


@pytest.mark.parametrize("wording", ["Member price USD 0", "USD 0 for subscribers"])
def test_a_members_zero_outside_shop_furniture_holds_the_report(h, wording):
    """T7, the review's R9-O7 probes inverted: a zero no sale form listed
    put on sale was nothing, and the members' page was E1."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


def _s3_index(files) -> str:
    rows = "".join(f'<tr><td><a href="{f}">{f}</a></td><td>2026</td><td>2M</td></tr>'
                   for f in files)
    return ("<html><head><title>Index of bucket 'ferrum-reports'</title></head><body><h1>Index "
            "of bucket 'ferrum-reports'</h1><table><tr><th>Name</th><th>Last modified</th>"
            f"<th>Size</th></tr>{rows}</table></body></html>")


def test_an_s3_style_index_is_no_evidence_for_the_files_it_lists(h):
    """T11, the review's R9-O6 battery on the flow: an S3-style "Index of
    bucket" page lists the folder the file sits in, and read as a clean page
    that links the exact file it was E1."""
    root = _host(h, FERRUM)
    pdf = f"{root}/files/reports/global-steel-outlook-2026.pdf"
    h.web.serve(pdf, _report_pdf(GSO_COVER), content_type="application/pdf")
    listing = f"{root}/files/reports/"
    h.web.serve(listing, _s3_index(["global-steel-outlook-2026.pdf", "client-pack-gcb.pdf"]))
    h.industry_results = [pdf]
    h.site_results = [listing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "no_free_release")], lookup["skipped"]


# ================================================================ the review's fixes, round 10
#
# A reading new in rounds 8 to 10 that matches on loose wording holds, and
# never refuses, walls or withdraws (round 10): a sale form decides a Gulf
# code or a currency word before a bare number, and the IMF list's codes
# before a small number are a doubt at most (W1); P-C2's exclusions reach
# the page (W2); more restricting words and a narrower negation (W3); the
# document-subject exclusive-use form (W4); T4's forms (W5); T5 and T6
# narrowed (W6); bullets and the "| field" stamp (W7).

_GUARDED_PRICES = {
    "kd_two_digits": "Price: KD 75 per user",
    "bd_two_digits": "Price: BD 95 (single user)",
    "ro_two_digits_sold_by": "Single-user PDF - RO 96",
    "sr_unseparated": "Price: SR 18500 per user",
    "qr_per_seat": "QR 18500 per seat",
    "rm_year_like": "Price: RM 1999",
    "tl_for_the_report": "Get the full report for TL 2000",
    # back from Y2's held test: a currency word before five digits or more
    # is an amount, read as "USD" is (round 12, G1)
    "riyals_by_name": "Price: riyals 18500",
}


@pytest.mark.parametrize("name", list(_GUARDED_PRICES))
def test_a_price_in_a_gulf_code_before_a_bare_number_under_a_sale_form_refuses_the_report(
        h, name):
    """W1, the review's R10-O1 probes inverted: T9 read the selling page's
    own "Price: KD 75 per user" as no amount, so the page was clean and E1
    filed the sold report. A sale form decides the token: a price."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_GUARDED_PRICES[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("paywalled", None)], lookup["skipped"]


_WORD_CODES = {
    "price_of_ron95": ("The price of RON 95 petrol rose to RM 2.05 per litre in 2025.", "held"),
    "price_label_ron95": ("Price: RON95 petrol is subsidised at RM 2.05 per litre.", "filed"),
    "cost_of_nis2": ("Cost of NIS2 compliance for Gulf banks: USD 1.2 billion.", "filed"),
    "edition_cop28": ("Edition: COP 28 special.", "held"),
}


@pytest.mark.parametrize("name", list(_WORD_CODES))
def test_an_imf_list_code_that_is_a_word_never_refuses_a_free_report(h, name):
    """W1, the review's R10-C1 probes inverted: under "The price of",
    "Price:", "Cost of" or "Edition:", "RON 95", "NIS2" and "COP 28" were
    strong sales, and the free report was REFUSED. Before a bare small
    number the code is a doubt; fused to it, no amount."""
    wording, ends = _WORD_CODES[name]
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    if ends == "filed":
        assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    else:
        assert lookup["filed"] == []
        assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


@pytest.mark.parametrize("wording", [
    "The price of RON 95 petrol rose to RM 2.05 per litre in 2025.",
    "The full report is available to members of the public free of charge.",
])
def test_a_refresh_reading_a_word_code_or_the_public_never_withdraws_an_approved_report(
        h, wording):
    """W1 and W2, the review's withdrawal probes inverted: an approved
    report's page then printed "The price of RON 95 petrol" or "available
    to members of the public", and read as a wall, the refresh WITHDREW the
    reviewer's approved report and walled it."""
    ferrum, entry_id = _approved_active(h)
    ferrum.publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-b", refresh=True)
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.approved_by) == ("active", "a-reviewer")
        assert row.sha256 not in I.walled_bytes(db)
        assert db.query(PaywallRecord).count() == 0


_PUBLIC_ON_THE_PAGE = {
    "members_of_the_public": "The full report is available to members of the public free of "
                             "charge.",
    "members_and_non_members": "The report is available to members and non-members alike, "
                               "free of charge.",
}


@pytest.mark.parametrize("name", list(_PUBLIC_ON_THE_PAGE))
def test_a_free_page_naming_members_of_the_public_files_its_report(h, name):
    """W2, the review's R10-C2 probes inverted: the page's "available to
    members of the public" was `_PAYWALL`'s members' wall, and the free
    report was REFUSED. P-C2's exclusions are no audience on the page."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_PUBLIC_ON_THE_PAGE[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


def test_a_titles_purchase_study_in_running_text_holds_and_never_refuses(h):
    """W2.2: "Our 2026 Car Purchase Study is free to download" was the
    "Purchase Study" wall, and the free study was REFUSED. In running text
    the title's words are a doubt."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra="<p>Our 2026 Car Purchase Study is free to download.</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


_NARROWED_IN_MORE_WORDS = {
    "which_have_purchased": "This report is available free of charge to member institutions "
                            "which have purchased a Ferrum Pro seat.",
    "that_purchase": "This report is available free of charge to member institutions that "
                     "purchase Ferrum Pro.",
    "which_hold_a_seat": "This report is available free of charge to member institutions, which "
                         "hold a Ferrum Pro seat.",
    "public_who_are_clients": "This report is available free of charge to members of the public, "
                              "who are Ferrum Pro clients.",
    "not_individuals_subscribing": "This report is available free of charge to member "
                                   "institutions, not individuals, subscribing to Ferrum Pro.",
    "without_delay_that_subscribe": "This report is available free of charge to member "
                                    "institutions without delay that subscribe to Ferrum Pro.",
    "ferrum_public_only": "This report is available free of charge to member institutions listed "
                          "as Ferrum Public only.",
}


@pytest.mark.parametrize("name", list(_NARROWED_IN_MORE_WORDS))
def test_a_members_copy_narrowed_in_words_round_9_did_not_read_is_held(h, name):
    """W3, the review's R10-O2 probes inverted: narrowed by a purchase, a
    seat or clients, by a word a far-off "not" was read to negate, or by
    "Ferrum Public only", the members' copy named no audience and was FILED
    on E1. Each is a licence conflict, held."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER,
                                                             _NARROWED_IN_MORE_WORDS[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


_PUBLIC_NARROWED_IN_MORE_WORDS = {
    "who_are_clients": "Available to members and the public who are Ferrum Pro clients.",
    "that_buy": "Available to members and the public that buy the Ferrum Pro package.",
    "only_after_they_subscribe": "Available to members and the public only after they "
                                 "subscribe.",
}


@pytest.mark.parametrize("name", list(_PUBLIC_NARROWED_IN_MORE_WORDS))
def test_members_and_the_public_narrowed_in_words_round_9_did_not_read_hold_the_report(h, name):
    """W3, the review's R10-O3 probes inverted: read as the public, these
    members' pages were clean, and E1 filed the report. Each is a doubt."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra=f"<p>{_PUBLIC_NARROWED_IN_MORE_WORDS[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


_EXCLUSIVE_USE_OF_NO_NAME = {
    "an_email_address": ("This copy is for the sole use of jane.doe@gcb.example.",
                         ("paywalled", None)),
    "a_lower_case_name": ("This document is for the exclusive use of gulf commercial bank.",
                          ("held_for_review", "licence_conflict")),
}


@pytest.mark.parametrize("name", list(_EXCLUSIVE_USE_OF_NO_NAME))
def test_an_exclusive_use_stamp_with_no_capitalised_name_beside_a_cc_line_files_nothing(h, name):
    """W4, the review's R10-O4 probes inverted: with an email address or a
    lower-case name after "use of", the stamp was nothing, and beside the
    copy's CC line it was E2: the buyer's copy was FILED."""
    stamp, ends = _EXCLUSIVE_USE_OF_NO_NAME[name]
    _direct_pdf(h, [*GSO_COVER, stamp, _CC])
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [ends], lookup["skipped"]


_ASKING_WITH_MORE_WORDS = {
    "become_a_named_member": "Become a Ferrum Pro member to read the full report.",
    "subscribe_today": "Subscribe today to read the full report.",
    "sign_up_now": "Sign up now to download the report.",
    "included_in_subscription": "The full report is included in your Ferrum Pro subscription.",
}


@pytest.mark.parametrize("name", list(_ASKING_WITH_MORE_WORDS))
def test_a_selling_page_asking_in_t4s_words_with_more_holds_the_report(h, name):
    """W5, the review's R10-O5 probes inverted: one word more than T4's
    forms, and the selling page was E1. Each is a doubt, never a wall."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra=f"<p>{_ASKING_WITH_MORE_WORDS[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


@pytest.mark.parametrize("extra", [
    '<p><a href="/en/knowledge/print-order?pub=gso-2026">Order a print copy</a></p>',
    "<p>Order your copy free of charge.</p>",
    "<p>Contact us to order printed copies.</p>",
])
def test_a_free_page_selling_its_print_copy_or_giving_its_copy_free_files_the_report(h, extra):
    """W5.3 and W5.4, the review's R10-C4 probes inverted: T4 read "Order a
    print copy" and "Order your copy free of charge" as selling the PDF, and
    the free report a clean page links was held."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=extra)
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


_PROSE_IN_T5S_WORDS = {
    "stake_bought_by": "The stake was bought by Saudi Aramco in 2025.",
    "mill_purchased_by": "The mill was purchased by Emirates Steel Arkan in 2024.",
    "operators_licensed_by": "Telecom operators licensed by CITRA reported revenue growth.",
    "licensed_by_under_cc": "This report is licensed by Ferrum Research under CC BY 4.0.",
}


@pytest.mark.parametrize("name", list(_PROSE_IN_T5S_WORDS))
def test_a_free_reports_prose_in_t5s_words_files_it(h, name):
    """W6, the review's R10-C3 probes inverted: "bought by" or "purchased
    by" a company, and "licensed by" a regulator or a publisher, held a
    free report as a licence conflict."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER,
                                                             _PROSE_IN_T5S_WORDS[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


def test_a_free_reports_prepared_for_line_is_still_held(h):
    """W6.3: "Prepared for:" stays a licence conflict."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf(
        [*GSO_COVER, "Prepared for: Ministry of Economy, United Arab Emirates"]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


_STAMPS_WORDS_IN_A_FREE_REPORT = {
    "bulleted_downloaded_by": ["Key facts:", "· Downloaded by Gulf banks and regulators, last "
                               "year's edition set the benchmark."],
    "bulleted_sole_use": ["Key facts:", "- For the sole use of NEOM's construction traffic, the "
                          "new road opened in March."],
    "licensee_users_row": ["Licensee: du | Users: 9.2 million"],
    "licensee_licence_number_row": ["Licensee: Etisalat | Licence number: 001 | Expiry: 2030"],
}


@pytest.mark.parametrize("name", list(_STAMPS_WORDS_IN_A_FREE_REPORT))
def test_a_free_reports_bulleted_fact_or_licensee_row_holds_it(h, name):
    """W7, the shapes round 9 left refused: a bullet made a key-facts line a
    strict stamp, and a telecom regulator's "Licensee: du | Users: 9.2
    million" row was a buyer's; each REFUSED the free report a clean page
    links. Each is a licence conflict, held."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf(
        [*GSO_COVER, *_STAMPS_WORDS_IN_A_FREE_REPORT[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


def test_the_startup_sweep_keeps_an_approved_report_whose_bulleted_fact_round_9_refused(h):
    """W7 at startup: read again, the approved report's bulleted "Downloaded
    by Gulf banks" made it a licensed copy, withdrawn with its bytes walled
    for good. A conflict leaves the reviewer's approval standing."""
    entry_id, sha = _plant_e1_entry(h, [*GSO_COVER, *_STAMPS_WORDS_IN_A_FREE_REPORT[
        "bulleted_downloaded_by"]], approved=True)
    with h.sessions() as db:
        assert I.hold_unevidenced(db, now=I.utcnow(), settings=h.settings) == []
        db.commit()
    with h.sessions() as db:
        assert db.get(LibraryEntry, entry_id).status == "active"
        assert sha not in I.walled_bytes(db)
        assert db.query(PaywallRecord).count() == 0


# ================================================================ the review's fixes, round 11
#
# The rules stand: a reading new in rounds 8 to 11 that matches on loose
# wording holds, and never refuses, walls or withdraws. A Gulf code before a
# small number is a doubt with no sale form (Y1); a guarded token walls only
# under a sale, a currency word only doubts under a label (Y2); a free
# phrase frees only its own clause, for everyone (Y3); a body's name is no
# public, and sale terms narrow (Y4); a buyer's stamp in a stamp's place
# (Y5), "Licensed to <Name>" (Y6), "an account for" (Y7) and a plural
# exclusive-use subject (Y8) are conflicts; an insurer's "Premium Report"
# is a doubt (Y9); a print copy through the gap words is no doubt (Y10).

_GULF_PRICES_WITH_NO_SALE_FORM = {
    "price_element_alone": '<p class="price">KD 75</p>',
    "definition_list": "<dl><dt>Price</dt><dd>BD 95</dd></dl>",
    "price_without_colon": "<p>Price KD 75</p>",
    "prices_from": "<p>Prices from RO 96 for a single user.</p>",
    "members_and_non_members": "<p>Members: KD 50 | Non-members: KD 75</p>",
    "priced_at": "<p>The report is priced at KD 75.</p>",
    "annual_subscription": "<p>Annual subscription: KD 75</p>",
}


@pytest.mark.parametrize("name", list(_GULF_PRICES_WITH_NO_SALE_FORM))
def test_a_gulf_price_beside_no_sale_form_holds_the_report(h, name):
    """Y1, the review's R11-O1 probes inverted: a Kuwaiti, Bahraini or Omani
    price before two digits, in its own element or beside no rule-2 form,
    was no amount, so the selling page was clean and E1 filed the sold
    report. A doubt: held, never refused."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=_GULF_PRICES_WITH_NO_SALE_FORM[name])
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


_EURO_UNDER_A_RULE_2_FORM = {
    # held since round 12: "for" beside a report noun is a form, and every
    # form only doubts a currency word (G1, the allowed move)
    "demand_for_euro_6": ("This report examines demand for Euro 6 trucks in the Gulf.", "held"),
    "cost_of_euro_7": ("The cost of Euro 7 compliance for European carmakers is set out below.",
                       "held"),
    "price_of_euro_95": ("The price of Euro 95 petrol rose to EUR 1.85 per litre in 2025.",
                         "held"),
    "spending_for_euro_2024": ("Sponsorship spending for Euro 2024 is analysed in this report.",
                               "held"),
    "edition_euro_2024": ("Edition: Euro 2024 special.", "held"),
    # "riyals_by_name" went back to W1's refusal test (round 12, G1)
}


@pytest.mark.parametrize("name", list(_EURO_UNDER_A_RULE_2_FORM))
def test_a_euro_standard_or_a_currency_word_under_a_rule_2_form_never_refuses(h, name):
    """Y2, the review's R11-C1 probes inverted: W1 read "Euro 6", "Euro 7",
    "Euro 95" and "Euro 2024" as prices under any rule-2 form, and each
    REFUSED a free report. Every form put to a currency word only doubts it
    (round 12, G1), and a label ending in "of" doubts a code."""
    wording, ends = _EURO_UNDER_A_RULE_2_FORM[name]
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    if ends == "filed":
        assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    else:
        assert lookup["filed"] == []
        assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_a_refresh_reading_demand_for_euro_6_never_withdraws_an_approved_report(h):
    """Y2, the review's R11-C1 refresh probe inverted: the approved
    report's page then said "This report examines demand for Euro 6
    trucks", read as a wall, and the refresh WITHDREW the reviewer's
    approved report."""
    ferrum, entry_id = _approved_active(h)
    ferrum.publish(landing_extra="<p>This report examines demand for Euro 6 trucks in the "
                                 "Gulf.</p>")
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-b", refresh=True)
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.approved_by) == ("active", "a-reviewer")
        assert row.sha256 not in I.walled_bytes(db)
        assert db.query(PaywallRecord).count() == 0


_SOLD_WITH_A_FREE_PHRASE_BESIDE = {
    "free_for_subscribers": "Contact our sales team to buy the report, free of charge for "
                            "subscribers.",
    "summary_for_free": "Buy the report, or download the executive summary for free.",
    "copy_free_to_subscribers": "Purchase a copy, free of charge to subscribers.",
    "summary_online_for_free": "Order your copy of the report, or read the summary online for "
                               "free.",
}


@pytest.mark.parametrize("name", list(_SOLD_WITH_A_FREE_PHRASE_BESIDE))
def test_a_selling_page_whose_sale_words_share_a_sentence_with_a_free_phrase_holds(h, name):
    """Y3, the review's R11-O2 probes inverted: a free phrase anywhere in the
    sentence cancelled T4's doubt — said of the summary, or free to
    subscribers — and E1 filed the sold report. A doubt."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra=f"<p>{_SOLD_WITH_A_FREE_PHRASE_BESIDE[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


_MEMBERS_READ_AS_THE_PUBLIC = {
    "for_a_fee": ("The full report is available to members and non-members for a fee.",
                  ("held_for_review", "doubt_on_page")),
    "by_subscription": ("The full report is available to members and non-members by "
                        "subscription.", ("held_for_review", "doubt_on_page")),
    "on_purchase": ("The full report is available to members and non-members on purchase.",
                    ("held_for_review", "doubt_on_page")),
    "public_organisation": ("The full report is available to members of the Public Relations "
                            "Society.", ("paywalled", None)),
}


@pytest.mark.parametrize("name", list(_MEMBERS_READ_AS_THE_PUBLIC))
def test_a_members_page_narrowed_by_sale_terms_or_naming_a_body_files_nothing(h, name):
    """Y4, the review's R11-O3 probes inverted: "members and non-members
    for a fee" and "members of the Public Relations Society" were read as
    the public, and E1 filed the members' report. Sale terms hold it; a
    body's name leaves C5's members wall standing (REFUSED, as rounds 7 to
    9)."""
    wording, ends = _MEMBERS_READ_AS_THE_PUBLIC[name]
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [ends], lookup["skipped"]


_BUYERS_STAMPS_ROUND_9_HELD = {
    "licensed_by_to": "This report is licensed by Ferrum Research to Gulf Commercial Bank PJSC.",
    "footer_purchased_by_email": "© Ferrum Research 2026 · Purchased by jane.doe@gcb.example · "
                                 "12 Oct 2026",
    "pdf_purchased_by": "PDF purchased by Gulf Commercial Bank PJSC on 12/10/2026",
    "edition_purchased_by": "This edition was purchased by Gulf Commercial Bank PJSC.",
    "username_after_downloaded_by": "This copy was downloaded by jdoe on 12 October 2026.",
    # Y6
    "licensed_to_with_no_colon": "Licensed to Gulf Commercial Bank PJSC",
}


@pytest.mark.parametrize("name", list(_BUYERS_STAMPS_ROUND_9_HELD))
def test_a_buyers_stamp_round_9_held_beside_a_cc_line_files_nothing(h, name):
    """Y5 and Y6, the review's R11-O4 and R11-O5 probes inverted: each stamp
    was nothing, and beside the copy's CC line it was E2, so the buyer's
    copy was FILED. A licence conflict, held."""
    _direct_pdf(h, [*GSO_COVER, _BUYERS_STAMPS_ROUND_9_HELD[name], _CC])
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


def test_a_members_copy_with_an_account_for_a_portal_is_held(h):
    """Y7, the review's R11-O6 case: "member institutions with an account
    for the Ferrum Pro portal" named no audience, and E1 filed the members'
    copy. "An account" is the noun: a licence conflict, as round 9 read it."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf(
        [*GSO_COVER, "This report is available free of charge to member institutions with an "
                     "account for the Ferrum Pro portal."]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]


_THE_FILES_LINE = ["The design files are held by NEOM. The files are for the exclusive use of "
                   "Saudi Aramco engineers."]


def test_a_free_reports_plural_exclusive_use_line_holds_it(h):
    """Y8, the review's R11-C4 probe inverted: "The files are for the
    exclusive use of Saudi Aramco engineers" in a free report's prose was a
    licensed copy, and the report was REFUSED. A licence conflict, held."""
    ferrum = h.publisher(FERRUM).publish(report=_report_pdf([*GSO_COVER, *_THE_FILES_LINE]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_the_startup_sweep_keeps_an_approved_report_whose_plural_exclusive_use_line_w4_refused(h):
    """Y8 at startup, the review's sweep probe inverted: read again, the
    approved report's "The files are for the exclusive use of …" made it a
    licensed copy, withdrawn with its bytes walled for good. A conflict
    leaves the reviewer's approval standing."""
    entry_id, sha = _plant_e1_entry(h, [*GSO_COVER, *_THE_FILES_LINE], approved=True)
    with h.sessions() as db:
        assert I.hold_unevidenced(db, now=I.utcnow(), settings=h.settings) == []
        db.commit()
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        assert row.status == "active" and row.approved_by
        assert sha not in I.walled_bytes(db)
        assert db.query(PaywallRecord).count() == 0


def test_an_insurers_premium_report_title_holds_a_free_report_and_never_refuses(h):
    """Y9, the review's insurer probe inverted: round 1's "Premium report"
    wall read "Gulf Insurance Premium Report 2026" as a sale, and the free
    report on written premiums was REFUSED. A doubt."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.landing, html_page(
        "Gulf Insurance Premium Report 2026",
        "Our annual report on written premiums is free to download.",
        links=[(ferrum.report, "Download the report (PDF)"), ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


@pytest.mark.parametrize("extra, ends", [
    ("<p>Download the free PDF or order a printed copy from our bookshop.</p>", "filed"),
    ('<p><a href="/files/x.pdf">Download PDF</a> | <a href="/print">Order a print copy</a></p>',
     "held"),
    ('<p><a href="/print">Order a print copy</a></p>', "filed"),
])
def test_a_free_page_offering_a_printed_copy_through_the_gap_words_files_its_report(
        h, extra, ends):
    """Y10, the review's R11-C2 probe inverted: "Download the free PDF or
    order a printed copy from our bookshop" held the free report round 9
    filed. A print copy named through the gap words is no doubt; inline
    links "Download PDF | Order a print copy" stay held, as at round 9."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=extra)
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    if ends == "filed":
        assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    else:
        assert lookup["filed"] == []
        assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


# ---------------------------------------------------------------- the review's fixes, round 12
#
# Only the ambiguous tokens are guarded, and a code before a small number
# walls only under a strict form (G1); a print copy through the gap words
# keeps the digital check (G2); a free phrase's clause breaks at "and",
# "with", "plus" and brackets, and a condition is its audience (G3); a sale
# term narrows only as an access's term (G4); a body's name needs a body's
# noun (G5); fewer false buyers' stamps (G6) and more true ones, as
# conflicts (G7); and an insurer's premium study, or a premium title said
# to be free, is a doubt (G8).

_PLAIN_GULF_PRICE_FOR_A_REPORT = {
    "full_report_for_sr_18500": ("Full report for SR 18500", ("paywalled", None)),
    "download_for_sr_1999": ("Download the full report for SR 1999.", ("paywalled", None)),
    "annual_access_for_qr_18000": ("Annual access for QR 18000", ("paywalled", None)),
    "available_for_tl_2000": ("The full report is available for TL 2000.", ("paywalled", None)),
    "full_report_for_riyals": ("Full report for riyals 18500", ("paywalled", None)),
    # a code before a small number: "for" beside a report noun alone doubts it
    "full_report_for_rm_95": ("Full report for RM 95", ("held_for_review", "doubt_on_page")),
}


@pytest.mark.parametrize("name", list(_PLAIN_GULF_PRICE_FOR_A_REPORT))
def test_a_gulf_price_for_the_report_with_no_sale_verb_files_nothing(h, name):
    """G1, the review's R12-O1 probes inverted: Y2.1 made "for" beside a
    report noun alone no form for a guarded token, and Y1's doubt reached
    only five codes before small numbers, so "Full report for SR 18500"
    left the selling page clean and E1 filed the sold report; the same page
    in USD was refused. A plain price is read as USD is; a code before a
    small number is a doubt."""
    wording, ends = _PLAIN_GULF_PRICE_FOR_A_REPORT[name]
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [ends], lookup["skipped"]


_PLAIN_GULF_PRICE_BESIDE_NO_FORM = {
    "price_element_sr_18500": '<p class="price">SR 18500</p>',
    "definition_list_qr_2000": "<dl><dt>Price</dt><dd>QR 2000</dd></dl>",
    "price_of_this_report_is": "<p>The price of this report is SR 18500.</p>",
    "price_of_the_report_colon": "<p>Price of the report: SR 18500</p>",
    "a_fee_of_bd_1999": "<p>A fee of BD 1999 applies to the full report.</p>",
    "price_element_rm_95": '<p class="price">RM 95</p>',
}


@pytest.mark.parametrize("name", list(_PLAIN_GULF_PRICE_BESIDE_NO_FORM))
def test_a_gulf_price_at_a_year_or_five_digits_beside_no_form_holds_the_report(h, name):
    """G1, the review's R12-O5 probes inverted: T9 read "SR 18500", "QR
    2000", "BD 1999" and "RM 95" beside no rule-2 form as no amount, so the
    selling page was clean and E1 filed the sold report; the same layout in
    USD held it. A doubt, as in USD."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=_PLAIN_GULF_PRICE_BESIDE_NO_FORM[name])
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


_A_SALE_VERB_NEVER_PUT_TO_THE_TOKEN = {
    "order_books_for_euro_6": "Order books for Euro 6 trucks rose 20% in 2025.",
    "purchase_incentives_for_euro_7": "Purchase incentives for Euro 7 cars end in 2027.",
    "get_ready_for_euro_7": "Carmakers get ready for Euro 7 in this outlook.",
    "order_intake_for_ro_2": "Order intake for RO 2 plants doubled.",
}


@pytest.mark.parametrize("name", list(_A_SALE_VERB_NEVER_PUT_TO_THE_TOKEN))
def test_a_sale_verb_beside_a_currency_word_or_a_small_code_never_refuses_a_free_report(h, name):
    """G1, the review's R12-C5 probes inverted: "for" in a sentence with any
    sale verb walled a guarded token, so an order book, a purchase
    incentive and "get ready for Euro 7" REFUSED free reports. A currency
    word never walls, and a code before a small number walls under "for"
    only beside a report noun too: held, never refused."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra=f"<p>{_A_SALE_VERB_NEVER_PUT_TO_THE_TOKEN[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_a_refresh_reading_order_books_for_euro_6_never_withdraws_an_approved_report(h):
    """G1, the review's R12-C5 refresh probe inverted: read as a wall,
    "Order books for Euro 6 trucks rose 20%" on the approved report's page
    WITHDREW it on a refresh. A doubt, which a reviewer's approval
    outweighs."""
    ferrum, entry_id = _approved_active(h)
    ferrum.publish(landing_extra="<p>Order books for Euro 6 trucks rose 20% in 2025.</p>")
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-b", refresh=True)
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.approved_by) == ("active", "a-reviewer")
        assert row.sha256 not in I.walled_bytes(db)
        assert db.query(PaywallRecord).count() == 0


_PRINT_COPY_SOLD_WITH_THE_PDF = {
    "printed_copy_and_the_pdf": "Buy a printed copy of the report and the PDF.",
    "printed_copy_pdf_included": "Purchase a printed copy, PDF included.",
    "hard_copy_with_pdf_access": "Buy a hard copy with PDF access.",
    "print_and_digital_copy": "Buy your print-and-digital copy.",
}


@pytest.mark.parametrize("name", list(_PRINT_COPY_SOLD_WITH_THE_PDF))
def test_a_page_selling_the_pdf_with_a_printed_copy_holds_the_report(h, name):
    """G2, the review's R12-O2 probes inverted: Y10 made a print copy named
    through the gap words no doubt whatever digital copy its sentence
    named, so a page selling the PDF with the paper was clean, and E1 filed
    the sold report. A doubt unless the PDF is said to be free."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra=f"<p>{_PRINT_COPY_SOLD_WITH_THE_PDF[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


_FREE_PHRASE_SAID_OF_SOMETHING_ELSE = {
    "and_receive_the_annex_free": "Purchase the report and receive the data annex free of "
                                  "charge.",
    "and_download_the_summary_free": "Order a copy of the report and download the summary free "
                                     "of charge.",
    "with_shipping_at_no_cost": "Order your copy of the report with shipping at no cost.",
    "summary_free_in_brackets": "Buy the report (summary free of charge).",
    "free_if_you_subscribe": "Buy the report free of charge if you subscribe to Ferrum Pro.",
    "free_as_a_member": "Order your copy free of charge as a Ferrum Pro member.",
}


@pytest.mark.parametrize("name", list(_FREE_PHRASE_SAID_OF_SOMETHING_ELSE))
def test_a_selling_page_whose_free_phrase_is_said_of_something_else_holds_the_report(h, name):
    """G3, the review's R12-O3 probes inverted: Y3's clause did not break at
    "and", "with" or a bracket, and its audience left out "if" and "as", so
    the free phrase cancelled T4's doubt and E1 filed the sold report."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra=f"<p>{_FREE_PHRASE_SAID_OF_SOMETHING_ELSE[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


_MEMBERS_AT_A_PRICE_OR_TOPIC = {
    "at_a_price": ("The full report is available to members and non-members at a price.",
                   "held"),
    "for_a_small_charge": ("The full report is available to members of the public for a small "
                           "charge.", "held"),
    "pricing_on_request": ("The full report is available to members and non-members - pricing "
                           "on request.", "held"),
    # a topic's words: the public, as round 10 read them (the named move)
    "covers_rates_costs_fees": ("It is available to members of the public and covers rates, "
                                "costs and fees.", "filed"),
    "on_the_costs_of_steel": ("It is available to members and non-members on the costs of "
                              "steel.", "filed"),
}


@pytest.mark.parametrize("name", list(_MEMBERS_AT_A_PRICE_OR_TOPIC))
def test_a_sale_term_narrows_a_members_page_only_as_an_accesss_term(h, name):
    """G4, the review's R12-O4 and R12-C4 probes inverted: Y4.2 left out
    price, pricing and charge, so "members and non-members at a price" was
    the public and E1 filed the members' report; and read anywhere in the
    block, "… and covers rates, costs and fees" held a free report."""
    wording, ends = _MEMBERS_AT_A_PRICE_OR_TOPIC[name]
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{wording}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    if ends == "filed":
        assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    else:
        assert lookup["filed"] == []
        assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]


_TITLE_CASE_PUBLIC = {
    "public_worldwide": "The report is available to Members of the Public Worldwide.",
    "public_online": "Available to Members of the Public Online.",
}


@pytest.mark.parametrize("name", list(_TITLE_CASE_PUBLIC))
def test_title_case_members_of_the_public_files_a_free_report(h, name):
    """G5, the review's R12-C1 probes inverted: Y4.1 read "Public" before any
    capitalised word as a body's name, so C5's members wall REFUSED the free
    report. A body's name ends in a body's noun."""
    ferrum = h.publisher(FERRUM).publish(landing_extra=f"<p>{_TITLE_CASE_PUBLIC[name]}</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_title_case_members_of_the_public_on_a_refresh_never_withdraws_an_approved_report(h):
    """G5, the review's R12-C1 refresh probe inverted: the approved report's
    page then said "available to Members of the Public Worldwide", read as
    a body's members, and the refresh WITHDREW it."""
    ferrum, entry_id = _approved_active(h)
    ferrum.publish(landing_extra=f"<p>{_TITLE_CASE_PUBLIC['public_worldwide']}</p>")
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-b", refresh=True)
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.approved_by) == ("active", "a-reviewer")
        assert row.sha256 not in I.walled_bytes(db)
        assert db.query(PaywallRecord).count() == 0


def test_members_and_the_public_investment_fund_is_a_members_page(h):
    """G5's named move for C5: "members and the Public Investment Fund" names
    a body, no public, and the members' wall stands: REFUSED."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra="<p>The full report is available to members and the Public Investment "
                      "Fund.</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("paywalled", None)], lookup["skipped"]


_A_FREE_REPORTS_OWN_LINE = {
    "licensed_by_to_everyone": ["This report is licensed by Ferrum Research to Everyone under "
                                "CC BY 4.0."],
    "licensed_by_authors_to_publisher": ["This report is licensed by its authors to Ferrum "
                                         "Research under CC BY 4.0."],
    "study_purchased_by_ministry": ["Figures are from a study purchased by the Ministry of "
                                    "Energy.", _CC],
    "downloaded_by_analysts_at": ["The report was downloaded by analysts at 40 banks.", _CC],
}


@pytest.mark.parametrize("name", list(_A_FREE_REPORTS_OWN_LINE))
def test_a_free_reports_own_line_in_a_buyers_words_files_it(h, name):
    """G6, the review's R12-C2 probes inverted: Y5 read the report's own
    "licensed by … under CC BY 4.0", a study an indefinite article names and
    a readership after "downloaded by" as buyers' stamps, and each held the
    free report. None names this copy's buyer."""
    ferrum = h.publisher(FERRUM).publish(
        report=_report_pdf([*GSO_COVER, *_A_FREE_REPORTS_OWN_LINE[name]]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM], lookup["skipped"]


@pytest.mark.parametrize("approved", [True, False], ids=["approved", "unapproved"])
@pytest.mark.parametrize("line, unapproved_ends", [
    ("Figures are from a study purchased by the Ministry of Energy.", "active"),
    # the accepted residual: two "Licensed to" cells still hold
    ("Table 3 | Licensed to Saudi Aramco | Licensed to SABIC", "held"),
])
def test_the_startup_sweep_keeps_an_approved_report_whose_line_y5_or_y6_reads(
        h, line, unapproved_ends, approved):
    """G6 at startup, the review's sweep probe: an approved entry stays active
    and unwalled whatever the line; an unapproved one is held only for a
    line that is still a conflict."""
    entry_id, sha = _plant_e1_entry(h, [*GSO_COVER, line], approved=approved)
    with h.sessions() as db:
        I.hold_unevidenced(db, now=I.utcnow(), settings=h.settings)
        db.commit()
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        assert row.status == ("active" if approved else unapproved_ends)
        assert sha not in I.walled_bytes(db)
        assert db.query(PaywallRecord).count() == 0


_BUYERS_STAMPS_IN_A_STAMPS_PLACE = {
    "footer_comma_purchased_by": "© Ferrum Research 2026, purchased by Gulf Commercial Bank PJSC",
    "footer_slash_purchased_by": "© Ferrum Research 2026 / Purchased by Gulf Commercial Bank PJSC",
    "downloaded_by_user_from": "This copy was downloaded by jdoe from Gulf Commercial Bank",
    "licensed_to_after_a_full_stop": "© Ferrum Research 2026. Licensed to Gulf Commercial Bank "
                                     "PJSC.",
    "has_been_licensed_to": "This report has been licensed to Gulf Commercial Bank PJSC",
    "licensed_to_an_email": "Licensed to jane.doe@gcb.example",
    "sold_to": "Sold to Gulf Commercial Bank PJSC",
}


@pytest.mark.parametrize("name", list(_BUYERS_STAMPS_IN_A_STAMPS_PLACE))
def test_a_buyers_stamp_in_a_stamps_place_beside_a_cc_line_files_nothing(h, name):
    """G6 and G7, the review's R12-O6 probes inverted: each stamp was
    nothing, and beside the copy's CC line it was E2, so the buyer's copy
    was FILED. A licence conflict, held, never refused."""
    _direct_pdf(h, [*GSO_COVER, _BUYERS_STAMPS_IN_A_STAMPS_PLACE[name], _CC])
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "licence_conflict")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


@pytest.mark.parametrize("title, body", [
    ("Motor Insurance Premium Study 2026", "Free to download."),
    ("Global Insurance Outlook 2026", "Our annual premium report is free to download."),
])
def test_an_insurers_premium_study_or_a_premium_report_said_to_be_free_holds_and_never_refuses(
        h, title, body):
    """G8, the review's pre-existing h_title cases inverted: round 1's
    "Premium Study" wall, and its "Premium Report" wall beside a free
    phrase in its own clause, REFUSED insurers' free reports on every tree.
    A doubt."""
    from tests.retrieval_harness import html_page
    ferrum = h.publisher(FERRUM).publish()
    h.web.serve(ferrum.landing, html_page(
        title, body,
        links=[(ferrum.report, "Download the report (PDF)"), ("/legal/terms", "Terms of use")]))
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
    with h.sessions() as db:
        assert db.query(PaywallRecord).count() == 0


def test_a_shop_page_whose_premium_report_follows_an_insurers_word_is_held_never_filed(h):
    """G8's control, the review's R12 check: a shop cannot hide its "Premium
    Report" wall behind an insurer's word; the page is held, never filed."""
    ferrum = h.publisher(FERRUM).publish(
        landing_extra="<p>Motor Premium Report. Purchase to download.</p>")
    h.industry_results = [ferrum.landing]
    lookup = h.industry_lookup()
    assert lookup["filed"] == []
    assert _held_on(lookup) == [("held_for_review", "doubt_on_page")], lookup["skipped"]
