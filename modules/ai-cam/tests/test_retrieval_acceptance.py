"""Spec §9, the acceptance criteria, one test each and named for it.

Each criterion is a claim about what the tool does or does not CALL, so each is
asserted by counting: the requests that actually reached the (fake) wire
through the real PoliteFetcher, the fetchers the engine built, and the calls it
made to GLEIF, the market lookup, the feeds and the document filer. All of it
runs against fixtures served by an httpx.MockTransport. Nothing here was run
against a live service; what is proven is the engine's behaviour against the
documented shapes of those services.

AC1 is tested as amendment B rewrites it: a feed-country lookup for the kinds
the feed carries makes no market-lookup call. AC8 runs with the demo overlay
OFF, because it is the deployment rule.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from cam.services.retrieval import countries as C
from cam.services.retrieval import engine as E
from cam.services.retrieval.feeds.base import KINDS
from tests.conftest import make_user_headers
from tests.retrieval_harness import (CONTACT, TERMS_SOFT_UNCLEAR, Harness, SecRegistrant,
                                     html_page, make_lei, make_pdf, outcome)

DE_NAME, DE_REGNO, DE_HOST = "Brennholz Maschinenbau AG", "HRB 123456", "www.brennholz-ag.example"
US_NAME, US_TICKER, US_CIK = "Quarrell Axiom Systems Inc.", "QRLX", 1876543
FEED_KINDS = ["annual_report", "audited_financials", "interim_report", "governance_report"]
ANNUAL = ["annual_report", "audited_financials"]


def _de(h: Harness, **site_kw):
    h.clear("DE")
    site = h.site(DE_HOST, DE_NAME, DE_REGNO, **site_kw)
    return site


def _de_lookup(h: Harness, kinds=ANNUAL, **kw):
    return h.lookup(legal_name=DE_NAME, country="DE", registration_number=DE_REGNO,
                    kinds=kinds, **kw)


# ------------------------------------------------------------------------ AC1

def test_ac1_official_feed_country_returns_documents_with_no_market_lookup(tmp_path,
                                                                          monkeypatch):
    """"For an official-feed country, a lookup returns the documents
    automatically with no market-lookup call." """
    h = Harness(tmp_path, monkeypatch)
    h.clear("US")
    SecRegistrant(h.web, US_CIK, US_TICKER, US_NAME).publish()

    lookup = h.lookup(legal_name=US_NAME, country="US", stock_code=US_TICKER, kinds=FEED_KINDS)

    assert lookup["status"] == "complete", lookup
    assert lookup["route"] == "feed"
    assert all(outcome(lookup, k)["status"] == "retrieved" for k in FEED_KINDS)
    # the criterion: no market lookup, and nothing at all sent to the vendor
    assert h.calls["market_lookup"] == 0
    assert h.web.to_host("serpapi.com") == 0
    # nothing but the identification register and the regulator's own hosts
    assert h.web.hosts() <= {"api.gleif.org", "www.sec.gov", "data.sec.gov"}
    # the 10-K answers both annual kinds and is filed ONCE (amendment B)
    assert outcome(lookup, "annual_report")["document_id"] == \
        outcome(lookup, "audited_financials")["document_id"]
    assert h.calls["file"] == 3
    assert {r["route"] for r in h.receipts(lookup["id"])} == {"feed"}
    assert all(r["policy_text"] and "fair-access" in r["policy_text"]
               for r in h.receipts(lookup["id"]))


# ------------------------------------------------------------------------ AC2

def _scenario_pass(h):
    site = _de(h).publish()
    h.searches["annual_report"] = [site.page, site.report]
    return site, None


def _scenario_terms_forbid(h):
    from tests.retrieval_harness import TERMS_FORBIDDEN
    site = _de(h, terms=TERMS_FORBIDDEN).publish()
    h.searches["annual_report"] = [site.page, site.report]
    return site, "terms_forbidden"


def _scenario_terms_unclear(h):
    site = _de(h, terms=TERMS_SOFT_UNCLEAR).publish()
    h.searches["annual_report"] = [site.page, site.report]
    return site, "terms_unclear"


def _scenario_robots_disallow(h):
    site = _de(h, robots="User-agent: *\nDisallow: /investors/\n").publish()
    h.searches["annual_report"] = [site.page, site.report]
    return site, "robots_disallowed"


def _scenario_robots_unreadable(h):
    site = _de(h).publish()
    h.web.serve(f"{site.root}/robots.txt", "upstream error", status=500,
                content_type="text/plain")
    h.searches["annual_report"] = [site.page, site.report]
    return site, "robots_unavailable"


def _scenario_not_own_site(h):
    cdn = "https://files.brennholz-cdn.example/reports/annual-report-2025.pdf"
    site = _de(h).publish(report_url=cdn)
    from tests.retrieval_harness import annual_report_pdf
    h.web.serve(cdn, annual_report_pdf(DE_NAME, DE_REGNO), content_type="application/pdf")
    h.searches["annual_report"] = [site.page]
    return site, "not_own_site"


def _scenario_barrier(h):
    site = _de(h).publish()
    h.web.serve(site.page, "denied", status=403, content_type="text/plain")
    h.searches["annual_report"] = [site.page, site.report]
    return site, "barrier_blocked"


AC2_SCENARIOS = {
    "all four pass": _scenario_pass,
    "1 terms forbid robots": _scenario_terms_forbid,
    "1 terms unclear": _scenario_terms_unclear,
    "2 robots shuts the investor section": _scenario_robots_disallow,
    "2 robots cannot be read": _scenario_robots_unreadable,
    "3 file not on the company's own site": _scenario_not_own_site,
    "4 a barrier": _scenario_barrier,
}


def test_ac2_company_site_downloads_only_when_all_four_checks_pass(tmp_path, monkeypatch):
    """"For a company-own-site country, the tool downloads only when all four
    checks pass; any failure, or any unclear result, routes to analyst fallback
    and adds the site to the review queue." """
    for i, (label, scenario) in enumerate(AC2_SCENARIOS.items()):
        path = tmp_path / f"s{i}"
        path.mkdir()
        h = Harness(path, monkeypatch)
        site, failure = scenario(h)
        lookup = _de_lookup(h, kinds=["annual_report"])
        result = outcome(lookup, "annual_report")
        if failure is None:
            assert result["status"] == "retrieved", (label, lookup)
            assert h.web.count(site.report) == 1, label
            assert h.reviews(lookup["id"]) == [], label
            receipt = h.receipts(lookup["id"])[0]
            assert all(c["pass"] is True for c in receipt["checks"].values()), receipt
            continue
        # nothing downloaded: the report itself was never requested
        assert h.calls["file"] == 0, label
        assert h.web.count(site.report) == 0, label
        assert result["status"] in ("fallback", "blocked"), (label, result)
        assert result["reason_code"] == failure, (label, result)
        [fallback] = h.fallbacks(lookup["id"])
        assert fallback["reason_code"] == failure and fallback["status"] == "open", label
        # ... and the site is in the review queue
        assert [r["site_host"] for r in h.reviews(lookup["id"])] == [DE_HOST], label


# ------------------------------------------------------------------------ AC3

def _redirect(location: str, **headers):
    return {"status": 302, "body": "", "headers": {"location": location, **headers}}


AC3_BARRIERS = {
    # name: (how the investor page answers, the barrier kind it must be read as)
    "401 credentials": ({"status": 401, "body": "sign in",
                         "headers": {"www-authenticate": 'Basic realm="ir"'}}, "login"),
    "login form": ({"body": html_page("Sign in", '<form action="/session" method="post">'
                                      '<input type="password" name="pw"></form>')}, "login"),
    "redirect to sign-in": (_redirect("/account/login?next=/investors/"), "login"),
    "reCAPTCHA": ({"body": html_page("Check", '<div class="g-recaptcha" data-sitekey="x">'
                                     "</div>")}, "human_check"),
    "redirect into a challenge": (_redirect("/cdn-cgi/challenge-platform/h/b/orchestrate/x"),
                                  "human_check"),
    "cookie loop": (_redirect("/investors/", **{"set-cookie": "bm=1; Path=/"}), "human_check"),
    "403 block": ({"status": 403, "body": "Forbidden"}, "blocked"),
    "429 rate limit": ({"status": 429, "body": "slow down", "headers": {"retry-after": "120"}},
                       "rate_limited"),
    "503 challenge": ({"status": 503, "body": "<html><head><title>Just a moment...</title>"
                       "</head><body>cf-chl</body></html>"}, "rate_limited"),
}


def test_ac3_never_submits_to_or_passes_a_login_human_check_or_block(tmp_path, monkeypatch):
    """"The tool never submits to, or attempts to pass, a login, human-check or
    block." Driven through the whole engine against a site presenting each
    barrier: the entity goes to analyst fallback, the barrier URL is asked
    exactly once, nothing else is asked of that site afterwards, and nothing is
    ever sent but a cookie-less GET."""
    for i, (label, (answer, kind)) in enumerate(AC3_BARRIERS.items()):
        path = tmp_path / f"b{i}"
        path.mkdir()
        h = Harness(path, monkeypatch)
        site = _de(h).publish()
        h.web.serve(site.page, answer.get("body", ""), status=answer.get("status", 200),
                    headers=answer.get("headers"))
        h.searches["annual_report"] = [site.page, site.report]
        lookup = _de_lookup(h, kinds=ANNUAL)

        code = f"barrier_{kind}"
        assert lookup["status"] == "blocked", (label, lookup)
        for k in ANNUAL:
            assert outcome(lookup, k)["status"] == "blocked", label
            assert outcome(lookup, k)["reason_code"] == code, (label, outcome(lookup, k))
        assert {f["reason_code"] for f in h.fallbacks(lookup["id"])} == {code}, label
        assert len(h.fallbacks(lookup["id"])) == len(ANNUAL), label
        # exactly one request to the barrier URL, and nothing after it
        assert h.web.count(site.page) == 1, label
        to_site = [str(r.url) for r in h.web.sent if r.url.host == DE_HOST]
        assert to_site == [f"{site.root}/robots.txt", site.page], (label, to_site)
        assert h.web.count(site.report) == 0 and h.web.count(site.terms_url) == 0, label
        # never a form post, never a cookie, never the sign-in or challenge page
        assert all(r.method == "GET" for r in h.web.sent), label
        assert all("cookie" not in r.headers for r in h.web.sent), label
        assert h.calls["file"] == 0, label
        [review] = h.reviews(lookup["id"])
        assert review["site_host"] == DE_HOST and review["reason_code"] == code, label
        assert review["checks"]["no_barrier"]["pass"] is False, label


# ------------------------------------------------------------------------ AC4

def test_ac4_market_lookup_only_where_the_group_permits_fetching_and_only_finds_links(
        tmp_path, monkeypatch):
    """"Market-lookup is only ever called in countries whose group permits
    automated fetching, and only to find links." Every one of the fifty is
    cleared, so the GROUP alone decides; the candidates point at an exchange
    host, which only a visit could reach."""
    h = Harness(tmp_path, monkeypatch)
    h.clear(*[row["iso2"] for row in C.COUNTRIES])
    exchange_copy = "https://www.nseindia.com/annual-reports/report-2025.pdf"
    for kind in KINDS:
        h.searches[kind] = [exchange_copy]

    for row in C.COUNTRIES:
        group = row["group"]
        before = h.calls["market_lookup"]
        lookup = h.lookup(legal_name=f"Probe {row['iso2']} Holdings", country=row["iso2"],
                          registration_number=f"{row['iso2']}-0042", kinds=["annual_report"])
        called = h.calls["market_lookup"] - before
        if group in C.COMPANY_SITE_GROUPS:
            assert called == 1, (row["iso2"], lookup)
        else:
            # the feed carries the annual report (AC1); on hold and unclassified
            # never fetch at all with the overlay off
            assert called == 0, (row["iso2"], group, lookup)
        if group == C.GROUP_FEED:
            # amendment B: a kind no feed carries goes to the company-site
            # route, and so to the market lookup, in a feed country too
            before = h.calls["market_lookup"]
            h.lookup(legal_name=f"Probe {row['iso2']} Holdings", country=row["iso2"],
                     registration_number=f"{row['iso2']}-0042", kinds=["esg_report"])
            assert h.calls["market_lookup"] - before == 1, row["iso2"]

    # only to find links: every call sent exactly one request, to the vendor
    assert h.market_requests
    for sent in h.market_requests:
        assert len(sent) == 1 and sent[0][1].startswith("https://serpapi.com/search?"), sent
    # and the link it found was never visited
    assert h.web.to_host("www.nseindia.com") == 0


# ------------------------------------------------------------------------ AC5

def test_ac5_a_register_hit_reuses_the_verdict_and_does_no_new_finding_or_checking(
        tmp_path, monkeypatch):
    """"A second lookup of an entity already in the register uses the saved
    verdict and performs no new finding or checking." No GLEIF call, no market
    lookup, no proof test and no terms re-read inside the window — robots.txt
    IS read again, because §8 re-reads it on every visit (engine._saved_site)."""
    h = Harness(tmp_path, monkeypatch)
    site = _de(h).publish()
    h.searches["annual_report"] = [site.page, site.report]
    first = _de_lookup(h)
    assert first["status"] == "complete" and first["route"] == "company_site"
    [entry] = h.register()
    assert entry["verdict"] == "allowed"

    proofs = []
    real_proof = E.page_proves_entity
    monkeypatch.setattr(E, "page_proves_entity",
                        lambda *a, **kw: proofs.append(1) or real_proof(*a, **kw))
    calls_before = dict(h.calls)
    robots_before = h.web.count(f"{site.root}/robots.txt")
    terms_before = h.web.count(site.terms_url)

    second = _de_lookup(h)

    assert second["status"] == "complete" and second["route"] == "register"
    assert second["entity"]["source"] == "register"
    assert h.calls["gleif"] == calls_before["gleif"]                  # no identifying
    assert h.calls["market_lookup"] == calls_before["market_lookup"]  # no finding
    assert proofs == []                                               # no proof test
    assert h.web.count(site.terms_url) == terms_before                # no terms re-read
    assert h.web.count(f"{site.root}/robots.txt") == robots_before + 1  # robots: every visit
    assert len(h.register()) == 1

    # A feed entity likewise: straight to the feed, no GLEIF, no search.
    h.clear("US")
    SecRegistrant(h.web, US_CIK, US_TICKER, US_NAME).publish()
    h.lookup(legal_name=US_NAME, country="US", stock_code=US_TICKER, kinds=ANNUAL)
    calls_before = dict(h.calls)
    again = h.lookup(legal_name=US_NAME, country="US", stock_code=US_TICKER, kinds=ANNUAL)
    assert again["route"] == "register" and again["status"] == "complete"
    assert h.calls["gleif"] == calls_before["gleif"]
    assert h.calls["market_lookup"] == calls_before["market_lookup"]


# ------------------------------------------------------------------------ AC6

def test_ac6_every_download_has_a_receipt_and_every_verified_entity_a_register_entry(
        tmp_path, monkeypatch):
    """"Every automated download produces a stored permission receipt; every
    verified entity produces a register entry." """
    h = Harness(tmp_path, monkeypatch)
    site = _de(h).publish(with_deck=True)
    h.searches["annual_report"] = [site.page, site.report]
    h.searches["investor_presentation"] = [site.deck]
    lookup = _de_lookup(h, kinds=["annual_report", "audited_financials",
                                  "investor_presentation"])
    assert lookup["status"] == "complete"

    downloads = h.web.count(site.report) + h.web.count(site.deck)
    receipts = h.receipts(lookup["id"])
    assert downloads == 2 and len(receipts) == downloads
    filed = {d["id"]: d for d in h.filed}
    for receipt in receipts:
        assert receipt["outcome"] == "filed"
        document = filed[receipt["document_id"]]
        assert receipt["sha256"] == document["sha256"]
        # what was READ, in full, and when — not a pointer to a page that changes
        assert "Terms of Use" in receipt["terms_text"] and receipt["terms_sha256"]
        assert receipt["robots_text"].startswith("User-agent") and receipt["robots_sha256"]
        assert receipt["source_url"].startswith(site.root) and receipt["fetched_at"]
        assert receipt["clearance"] == "signoff"
    assert sorted(len(r["kinds"]) for r in receipts) == [1, 2]

    entries = {e["entity_key"]: e for e in h.register()}
    assert entries["DE:HRB123456"]["site_host"] == DE_HOST

    # the feed route: a receipt per filed filing, and the entity in the register
    h.clear("US")
    SecRegistrant(h.web, US_CIK, US_TICKER, US_NAME).publish()
    feed_lookup = h.lookup(legal_name=US_NAME, country="US", stock_code=US_TICKER,
                           kinds=FEED_KINDS)
    feed_receipts = h.receipts(feed_lookup["id"])
    sec_downloads = sum(1 for r in h.web.sent if "/Archives/edgar/data/" in r.url.path)
    assert len(feed_receipts) == sec_downloads == 3
    assert any(e["verdict"] == "feed" and e["feed"] == "sec_edgar" for e in h.register())

    # EVERY download, not every filed one: a leaflet that is not the report is
    # downloaded, read and refused, and its receipt says what was read before
    # the download and that nothing was filed from it
    leaflet_url = f"{site.root}/investors/sustainability-highlights-2025.pdf"
    h.web.serve(leaflet_url, make_pdf([DE_NAME, "Sustainability Report 2025 - Highlights",
                                       f"Registered number {DE_REGNO}"],
                                      f"{DE_NAME} highlights of 2025.", 2),
                content_type="application/pdf")
    # linked from the verified page, where a register visit looks
    h.web.serve(site.page, html_page(
        f"{DE_NAME} — Investors", f"{DE_NAME} is registered under number {DE_REGNO}.",
        links=[(site.report, "Annual Report 2025"), ("/legal/terms-of-use", "Terms of use"),
               (leaflet_url, "Sustainability Report 2025 — Highlights")]))
    filed_before = h.calls["file"]
    unfiled = _de_lookup(h, kinds=["esg_report"])
    assert outcome(unfiled, "esg_report")["reason_code"] == "document_unconfirmed"
    [receipt] = h.receipts(unfiled["id"])
    assert h.web.count(leaflet_url) == 1 and h.calls["file"] == filed_before
    assert receipt["outcome"] == "unconfirmed" and receipt["document_id"] is None
    assert receipt["source_url"] == leaflet_url and receipt["robots_text"]


# ------------------------------------------------------------------------ AC7

def test_ac7_a_reviewer_sees_and_clears_the_queue_and_the_verdict_persists(tmp_path,
                                                                          monkeypatch):
    """"A reviewer can see and clear the flagged-site queue, and cleared
    verdicts persist in the register." Through the service's own routes, under
    the reviewer's role, and across a restart."""
    from cam.services.retrieval import main

    main.startup()
    h = Harness(tmp_path, monkeypatch, sessions=main.SessionLocal)
    name, regno, host = "Kesselwerk Tiefbau AG", "HRB 778899", "www.kesselwerk-ag.example"
    site = h.site(host, name, regno, terms=TERMS_SOFT_UNCLEAR).publish()
    h.searches["annual_report"] = [site.page, site.report]
    monkeypatch.setattr(main, "COLLABORATORS", h.collaborators)
    monkeypatch.setattr(main.settings, "retrieval_run_inline", True)
    monkeypatch.setattr(main.settings, "retrieval_contact", CONTACT)
    owner = "ac7-analyst"
    monkeypatch.setattr(main.resolver, "fetch_case",
                        lambda case_id: {"id": case_id, "created_by": owner, "parties": []})
    analyst = make_user_headers(owner, ["analyst"])
    reviewer = make_user_headers("ac7-reviewer", ["reviewer"])
    body = {"case_id": "case-ac7", "legal_name": name, "country": "DE",
            "registration_number": regno, "kinds": ["annual_report"]}

    with TestClient(main.app) as client:
        first = client.post("/api/retrieval/lookups", json=body, headers=analyst).json()
        assert outcome(first, "annual_report")["reason_code"] == "terms_unclear"

        queue = client.get("/api/retrieval/review-queue", headers=reviewer).json()["items"]
        [item] = [i for i in queue if i["site_host"] == host]
        assert item["reason_code"] == "terms_unclear" and item["status"] == "open"

        decided = client.post("/api/retrieval/review-queue/decide", headers=reviewer, json={
            "decisions": [{"id": item["id"], "verdict": "allowed", "note": "terms reviewed"}]})
        assert decided.status_code == 200, decided.text
        queue = client.get("/api/retrieval/review-queue", headers=reviewer).json()["items"]
        assert all(i["id"] != item["id"] for i in queue)

    # a restart: the verdict is in the register, not in memory
    with TestClient(main.app) as client:
        entries = client.get("/api/retrieval/register", headers=reviewer).json()["items"]
        [entry] = [e for e in entries if e["site_host"] == host]
        assert entry["verdict"] == "allowed" and entry["verdict_source"] == "reviewer"
        assert entry["confirmed_by"] == "ac7-reviewer"

        searches_before = h.calls["market_lookup"]
        again = client.post("/api/retrieval/lookups", json=body, headers=analyst).json()
        assert outcome(again, "annual_report")["status"] == "retrieved", again
        assert again["route"] == "register"
        assert h.calls["market_lookup"] == searches_before
        # nobody is asked again: no new item in the queue for this site
        queue = client.get("/api/retrieval/review-queue", headers=reviewer).json()["items"]
        assert [i for i in queue if i["site_host"] == host] == []


# ------------------------------------------------------------------------ AC8

def test_ac8_no_country_outside_the_cleared_list_can_trigger_live_fetching(tmp_path,
                                                                          monkeypatch):
    """"No country outside the cleared list can trigger live fetching." With
    the demo overlay OFF — the deployment rule — every country not cleared is
    tried WITH THE COUNTRY GIVEN and every identifier an analyst could give, and
    not one request leaves: no fetcher is even built.

    With the country NOT given, spec §3's own order applies — identify, then
    route — so the gate can only run on the country GLEIF returns. That costs
    exactly one GLEIF request, the strongest identifier given, and nothing
    else: no search, no feed, no site."""
    h = Harness(tmp_path, monkeypatch, demo=False)
    with h.sessions() as db:
        from cam.services.retrieval.models import Country
        uncleared = [row.iso2 for row in db.query(Country).all() if not row.cleared]
    assert len(uncleared) == 50     # nothing is cleared by default
    expected = {C.GROUP_ON_HOLD: "on_hold", C.GROUP_UNCLASSIFIED: "country_unclassified"}

    for iso2 in uncleared:
        group = C.country(iso2)["group"]
        lookup = h.lookup(legal_name=f"Probe {iso2} Industries", country=iso2,
                          registration_number=f"{iso2}778", stock_code=f"{iso2}X",
                          lei=make_lei(f"5493PROBE{iso2}"), kinds=list(KINDS))
        assert lookup["status"] == "on_hold", (iso2, lookup)
        code = expected.get(group, "country_not_cleared")
        assert {o["reason_code"] for o in lookup["outcomes"]} == {code}, (iso2, lookup)
        assert len(h.fallbacks(lookup["id"])) == len(KINDS)

    assert h.fetchers == []          # no fetcher was ever built
    assert h.web.sent == []          # so nothing reached any wire
    assert h.calls == {"gleif": 0, "market_lookup": 0, "terms_model": 0, "feed": 0, "file": 0}

    # No country typed: one question to GLEIF, then the gate on its answer.
    lei = make_lei("5493PROBERUBLANK01")
    h.add_gleif(lei, "Probe Blank Country PJSC", "RU", "1027700000077")
    h.add_gleif(make_lei("5493PROBERUNAMEONL"), "Probe Nameonly Volga PJSC", "RU",
                "1027700000078")
    for request, code in (
            ({"legal_name": "Probe Blank Country PJSC", "lei": lei}, "on_hold"),
            # a number GLEIF does not hold, and a name it does: still ONE question
            ({"legal_name": "Probe Nameonly Volga PJSC", "registration_number": "RU-000-404"},
             "country_unknown"),
            ({"legal_name": "Probe Nameonly Volga PJSC"}, "on_hold"),
            ({"legal_name": "Probe Unheard Of Industries"}, "country_unknown")):
        sent_before = len(h.web.sent)
        blank = h.lookup(kinds=list(KINDS), **request)
        assert blank["status"] == "on_hold", (request, blank)
        assert {o["reason_code"] for o in blank["outcomes"]} == {code}, (request, blank)
        sent = h.web.sent[sent_before:]
        assert [r.url.host for r in sent] == ["api.gleif.org"], \
            (request, [str(r.url) for r in sent])
    assert (h.calls["market_lookup"], h.calls["feed"], h.calls["file"]) == (0, 0, 0)

    # the control: the counters do see a cleared country fetch
    h.clear("DE")
    h.lookup(legal_name="Probe DE Industries", country="DE", registration_number="DE778",
             kinds=["annual_report"])
    assert h.web.sent
