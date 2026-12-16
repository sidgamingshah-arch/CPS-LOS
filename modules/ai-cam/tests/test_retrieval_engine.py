"""The lookup engine's branches: the overlay, the register, the reviewer's
verdict and what it may and may not stand in for, identification, the feeds,
the company-site route and the records it leaves.

Every outside call goes through a real PoliteFetcher into an
httpx.MockTransport (tests/retrieval_harness.py). Verified against fixtures
only; no live service was contacted.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from cam.common.security import Principal
from cam.services.retrieval import countries as C
from cam.services.retrieval import engine as E
from cam.services.retrieval.feeds.base import KINDS
from cam.services.retrieval.models import Country, CountryStat, RegisterEntry, ReviewItem
from tests.retrieval_harness import (NOW, SERPAPI, TERMS_FORBIDDEN, TERMS_PERMITTED,
                                     TERMS_SOFT_UNCLEAR, Harness, SecRegistrant,
                                     annual_report_pdf, html_page, make_lei, outcome)

NAME, REGNO, HOST = "Feldbach Pumpentechnik AG", "HRB 445566", "www.feldbach-pumpen.example"
ANNUAL = ["annual_report", "audited_financials"]


def _site(h: Harness, country: str = "DE", clear: bool = True, **kw):
    if clear:
        h.clear(country)
    site = h.site(HOST, NAME, REGNO, **kw).publish()
    h.searches["annual_report"] = [site.page, site.report]
    return site


def _lookup(h: Harness, country: str = "DE", kinds=("annual_report",), **kw):
    request = {"legal_name": NAME, "country": country, "registration_number": REGNO}
    request.update(kw)
    return h.lookup(kinds=list(kinds), **request)


def _decide(h: Harness, item_id: str, verdict: str, hosts=()):
    from cam.services.retrieval import main
    with h.sessions() as db:
        item = db.get(ReviewItem, item_id)
        main._apply_decision(db, item, main.Decision(id=item_id, verdict=verdict,
                                                    allowed_hosts=list(hosts)),
                             Principal(sub="r", username="engine-reviewer", roles=["reviewer"]),
                             datetime.now(timezone.utc))
        db.commit()


# ---------------------------------------------------------------- the overlay

def test_the_overlay_clears_every_country_without_writing_a_sign_off(tmp_path, monkeypatch):
    """Amendment A: every country cleared, on hold and unclassified routed
    through the four checks, receipts stamped demo_default, the table untouched."""
    h = Harness(tmp_path, monkeypatch, demo=True)
    for iso2 in ("RU", "MX", "IN"):
        h.web.sent.clear()
        site = h.site(f"www.feldbach-{iso2.lower()}.example", NAME, REGNO).publish()
        h.searches["annual_report"] = [site.page, site.report]
        lookup = _lookup(h, country=iso2)
        assert outcome(lookup, "annual_report")["status"] == "retrieved", (iso2, lookup)
        assert lookup["route"] == "company_site" and lookup["clearance"] == "demo_default"
        [receipt] = h.receipts(lookup["id"])
        assert receipt["clearance"] == "demo_default"
        # the four checks ran: robots, the page, the terms, the document
        assert h.web.count(f"{site.root}/robots.txt") == 1
        assert h.web.count(site.terms_url) == 1
    with h.sessions() as db:
        assert not any(row.cleared for row in db.query(Country).all())
    # and a recorded sign-off still says so under the overlay
    h.clear("FR")
    site = h.site("www.feldbach-fr.example", NAME, REGNO).publish()
    h.searches["annual_report"] = [site.page, site.report]
    assert _lookup(h, country="FR")["clearance"] == "signoff"


def test_the_overlay_waives_the_sign_off_and_never_a_check(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch, demo=True)
    site = _site(h, country="RU", clear=False, terms=TERMS_FORBIDDEN)
    lookup = _lookup(h, country="RU")
    assert outcome(lookup, "annual_report")["reason_code"] == "terms_forbidden"
    assert h.web.count(site.report) == 0


def test_country_gate_for_every_group_cleared_or_not_and_with_or_without_the_overlay():
    for row in C.COUNTRIES:
        for cleared in (False, True):
            for demo in (False, True):
                country = Country(iso2=row["iso2"], name=row["name"], group=row["group"],
                                  feed=row["feed"], cleared=cleared)
                gate = E.country_gate(country, demo, row["iso2"])
                never = row["group"] in (C.GROUP_ON_HOLD, C.GROUP_UNCLASSIFIED)
                if demo:
                    assert gate.ok
                    assert gate.clearance == ("signoff" if cleared else "demo_default")
                elif never or not cleared:
                    assert not gate.ok and gate.route == "none"
                else:
                    assert gate.ok and gate.clearance == "signoff"
                if gate.ok:
                    assert gate.route == ("feed" if row["group"] == C.GROUP_FEED
                                          else "company_site")
    assert E.country_gate(None, True, "ZZ").reason_code == "country_unknown"


# ---------------------------------------------------------------- the register

def test_a_manual_verdict_hands_the_entity_over_without_sending_anything(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    with h.sessions() as db:
        db.add(RegisterEntry(entity_key="DE:HRB445566", legal_name=NAME, country="DE",
                             registration_number=REGNO, regno_key="HRB445566",
                             verdict="manual", verdict_source="reviewer", site_verdict="manual"))
        db.commit()
    lookup = _lookup(h, kinds=ANNUAL)
    assert {o["reason_code"] for o in lookup["outcomes"]} == {"reviewer_manual"}
    assert lookup["route"] == "register" and h.fetchers == []


def test_a_not_entity_verdict_keeps_the_lookalike_out_of_the_next_lookup(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    fake = h.site("www.feldbach-pumpen-fans.example", "Feldbach Fan Club", "none").publish()
    real = h.site(HOST, NAME, REGNO).publish()
    h.searches["annual_report"] = [fake.page, real.page, real.report]
    first = _lookup(h)
    assert outcome(first, "annual_report")["status"] == "retrieved"
    [flagged] = h.reviews(first["id"])
    assert flagged["site_host"] == fake.host and flagged["reason_code"] == "proof_failed"
    _decide(h, flagged["id"], "not_entity")
    [entry] = h.register()
    assert fake.host in entry["not_entity_hosts"] and entry["site_host"] == real.host

    # a fresh search (the register's verified page is removed) skips the lookalike
    with h.sessions() as db:
        db.query(RegisterEntry).delete()
        db.add(RegisterEntry(entity_key="DE:HRB445566", legal_name=NAME, country="DE",
                             registration_number=REGNO, regno_key="HRB445566",
                             verdict="not_entity", verdict_source="reviewer",
                             site_host=fake.host, not_entity_hosts=[fake.host]))
        db.commit()
    page_requests = h.web.count(fake.page)
    second = _lookup(h)
    assert outcome(second, "annual_report")["status"] == "retrieved"
    assert h.web.count(fake.page) == page_requests


def test_robots_is_read_on_every_visit_and_a_reviewer_cannot_override_it(tmp_path, monkeypatch):
    """A reviewer's "allowed" may satisfy the terms; it never satisfies robots.txt,
    which is the site's own live instruction, re-read on this visit."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_SOFT_UNCLEAR)
    first = _lookup(h)
    [item] = h.reviews(first["id"])
    _decide(h, item["id"], "allowed")
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"

    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nDisallow: /investors/\n",
                content_type="text/plain")
    reports = h.web.count(site.report)
    pages = h.web.count(site.page)
    lookup = _lookup(h)
    result = outcome(lookup, "annual_report")
    assert result["reason_code"] == "robots_disallowed" and lookup["route"] == "register"
    assert h.web.count(site.report) == reports and h.web.count(site.page) == pages
    assert [r["reason_code"] for r in h.reviews(lookup["id"])] == ["robots_disallowed"]


def test_a_reviewer_cannot_override_a_barrier(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_SOFT_UNCLEAR)
    [item] = h.reviews(_lookup(h)["id"])
    _decide(h, item["id"], "allowed")
    h.web.serve(site.page, "checking", status=429, headers={"retry-after": "30"})
    lookup = _lookup(h)
    assert lookup["status"] == "blocked"
    assert outcome(lookup, "annual_report")["reason_code"] == "barrier_rate_limited"
    assert h.web.count(site.report) == 0


def test_a_reviewer_verdict_satisfies_the_terms_and_widens_the_own_site_check(tmp_path,
                                                                               monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    cdn = "https://static.feldbach-files.example/ar/annual-report-2025.pdf"
    site = h.site(HOST, NAME, REGNO, terms=TERMS_SOFT_UNCLEAR).publish(report_url=cdn)
    h.web.serve(cdn, annual_report_pdf(NAME, REGNO), content_type="application/pdf")
    h.searches["annual_report"] = [site.page]
    first = _lookup(h)
    assert outcome(first, "annual_report")["reason_code"] == "terms_unclear"
    [item] = h.reviews(first["id"])
    _decide(h, item["id"], "allowed", hosts=["static.feldbach-files.example"])

    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["status"] == "retrieved", lookup
    [receipt] = h.receipts(lookup["id"])
    assert receipt["checks"]["bots_permitted"]["pass"] is True
    assert "reviewer" in receipt["checks"]["bots_permitted"]["detail"]
    assert receipt["final_url"] == cdn and receipt["terms_verdict"] == "unclear"


def test_a_reviewer_verdict_lapses_when_the_terms_change(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_SOFT_UNCLEAR)
    [item] = h.reviews(_lookup(h)["id"])
    _decide(h, item["id"], "allowed")
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"
    with h.sessions() as db:
        db.query(RegisterEntry).one().terms_read_at = NOW - timedelta(days=400)
        db.commit()
    h.web.serve(site.terms_url, html_page("Nutzungsbedingungen", TERMS_SOFT_UNCLEAR.format(
        name=NAME) + " Neue Fassung vom 1. Oktober 2026."))
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "terms_unclear"
    assert [r["reason_code"] for r in h.reviews(lookup["id"])] == ["terms_unclear"]
    assert h.web.count(site.report) == 1     # only the first, approved, visit


def test_terms_are_reread_after_the_window_and_when_robots_changes(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    _lookup(h)
    assert h.web.count(site.terms_url) == 1
    _lookup(h)
    assert h.web.count(site.terms_url) == 1          # inside the window: reused
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\nCrawl-delay: 5\n",
                content_type="text/plain")
    _lookup(h)
    assert h.web.count(site.terms_url) == 2          # the site changed
    with h.sessions() as db:
        db.query(RegisterEntry).one().terms_read_at = NOW - timedelta(days=366)
        db.commit()
    _lookup(h)
    assert h.web.count(site.terms_url) == 3          # a year on


def test_changed_terms_that_now_forbid_robots_stop_an_automated_site(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    _lookup(h)
    h.web.serve(site.terms_url, html_page("Terms", TERMS_FORBIDDEN.format(name=NAME)))
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# v2\n",
                content_type="text/plain")
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "terms_forbidden"
    # and the stored reading is now the forbidding one: the next visit inside
    # the window fails on it without asking for the terms again
    terms_requests = h.web.count(site.terms_url)
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_forbidden"
    assert h.web.count(site.terms_url) == terms_requests


# ---------------------------------------------------------------- identification

def test_gleif_supplies_the_exact_name_the_country_and_the_lei(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    lei = make_lei("5299FELDBACHPUMPEN")
    h.add_gleif(lei, NAME.upper(), "DE", REGNO)
    site = _site(h)
    lookup = h.lookup(legal_name="feldbach pumpen", lei=lei, kinds=["annual_report"])
    assert lookup["entity"]["source"] == "gleif" and lookup["entity"]["lei"] == lei
    assert lookup["entity"]["legal_name"] == NAME.upper()
    assert lookup["entity"]["country"] == "DE"
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    assert h.register()[0]["entity_key"] == lei
    # found again by the registration number alone: the register is searched
    # by every identifier it holds, not only by the key it was written under
    again = _lookup(h)
    assert again["route"] == "register" and h.calls["gleif"] == 1
    assert h.web.count(site.page) == 2


@pytest.mark.parametrize("status", [429, 403])
def test_a_gleif_refusal_does_not_stop_the_lookup_which_goes_on_without_gleif(
        tmp_path, monkeypatch, status):
    """Ruling R5-6 (round-four s8): GLEIF is identification, not a gate. A
    GLEIF barrier stopped the entity, and with its cool-down one 403 stopped
    every lookup that missed the register, in any country, for a day — while
    a GLEIF 500 let the same lookup carry on with the analyst's own name and
    number and complete. A refusal now does what the 500 does, and the notes
    say so; GLEIF opens no review item and the company's site is asked as on
    any lookup GLEIF could not help."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    gleif = "https://api.gleif.org/api/v1/lei-records"
    h.web.handle(gleif, lambda request: httpx.Response(status, text="no"))
    lookup = _lookup(h, kinds=ANNUAL)
    assert lookup["status"] == "complete", lookup
    assert lookup["entity"]["source"] == "analyst"
    assert any("GLEIF refused the request" in n and "the name and number the analyst gave" in n
               for n in lookup["notes"]), lookup["notes"]
    assert h.web.count(gleif) == 1 and h.web.count(site.report) == 1
    assert h.reviews(lookup["id"]) == []


def test_gleif_unreachable_is_not_a_stop(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    h.web.handle("https://api.gleif.org/api/v1/lei-records",
                 lambda request: httpx.Response(500, text="oops"))
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    assert any("GLEIF could not be asked" in n for n in lookup["notes"])


def test_no_country_from_anyone_stops_after_identification(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    lookup = h.lookup(legal_name=NAME, registration_number=REGNO, kinds=["annual_report"])
    assert lookup["status"] == "on_hold"
    assert outcome(lookup, "annual_report")["reason_code"] == "country_unknown"
    assert h.web.hosts() == {"api.gleif.org"}


def test_a_country_outside_the_fifty_stops_before_any_request(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch, demo=True)
    lookup = _lookup(h, country="ZZ")
    assert outcome(lookup, "annual_report")["reason_code"] == "country_unknown"
    assert h.fetchers == []
    # "UK" is the one code typed that is not ISO; it is the United Kingdom
    assert E.normalise_country("uk") == "GB"


# ---------------------------------------------------------------- feeds

def test_brazils_candidate_feed_is_never_asked(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("BR")
    lookup = _lookup(h, country="BR", kinds=["annual_report", "esg_report"])
    assert outcome(lookup, "annual_report")["reason_code"] == "feed_unavailable"
    assert not any("cvm.gov.br" in (r.url.host or "") for r in h.web.sent)
    # the kind no feed carries went to the company-site route (amendment B)
    assert h.calls["market_lookup"] == 1


def test_a_kind_the_feed_carries_but_lacks_goes_to_an_analyst_not_a_search(tmp_path,
                                                                          monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("US")
    sec = SecRegistrant(h.web, 1765433, "TRBX", "Torbex Fluidics Inc.").publish()
    h.web.serve(sec.filing_url("0001765433-26-000031", "trbx-20260630.htm"), "gone",
                status=404, content_type="text/plain")
    lookup = h.lookup(legal_name="Torbex Fluidics Inc.", country="US", stock_code="TRBX",
                      kinds=["annual_report", "interim_report"])
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    assert outcome(lookup, "interim_report")["reason_code"] == "feed_unavailable"
    assert h.calls["market_lookup"] == 0


def test_a_barrier_after_a_download_files_what_was_already_confirmed(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("US")
    sec = SecRegistrant(h.web, 1765434, "VLMR", "Velmaro Instruments Inc.").publish()
    interim = sec.filing_url("0001765434-26-000031", "vlmr-20260630.htm")
    h.web.serve(interim, "slow down", status=429, content_type="text/plain")
    lookup = h.lookup(legal_name="Velmaro Instruments Inc.", country="US", stock_code="VLMR",
                      kinds=["annual_report", "interim_report", "governance_report"])
    assert lookup["status"] == "blocked"
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    assert outcome(lookup, "interim_report")["reason_code"] == "barrier_rate_limited"
    assert outcome(lookup, "governance_report")["reason_code"] == "barrier_rate_limited"
    assert h.web.count(interim) == 1
    sent_after = [str(r.url) for r in h.web.sent][-1]
    assert sent_after.endswith("vlmr-20260630.htm")     # nothing after the barrier


def test_markup_is_filed_as_its_text_rendering_with_the_originals_hash(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("US")
    SecRegistrant(h.web, 1765435, "ORVN", "Orvane Labs Inc.").publish()
    lookup = h.lookup(legal_name="Orvane Labs Inc.", country="US", stock_code="ORVN",
                      kinds=ANNUAL)
    [receipt] = h.receipts(lookup["id"])
    assert receipt["filed_as"] == "text_rendering"
    assert receipt["original_sha256"] != receipt["sha256"]
    assert receipt["kinds"] == ANNUAL
    [filed] = h.filed
    assert filed["filename"].endswith(".txt") and filed["meta"]["doctype_code"] == "annual_report"
    assert filed["meta"]["period_label"] == "FY2025"


# ---------------------------------------------------------------- company site

def test_a_lookalike_is_flagged_and_the_entitys_own_site_is_used(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    fake = h.site("www.feldbach-pumps-reviews.example", NAME, "HRB 999999").publish()
    real = h.site(HOST, NAME, REGNO).publish()
    h.searches["annual_report"] = [fake.page, fake.report, real.page, real.report]
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    assert h.web.count(fake.report) == 0 and h.web.count(fake.terms_url) == 0
    [flag] = h.reviews(lookup["id"])
    assert flag["site_host"] == fake.host and flag["checks"]["proof"]["pass"] is False


def test_an_exchanges_copy_is_never_requested(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("IN")
    h.searches["annual_report"] = ["https://www.bseindia.com/xml-data/corpfiling/AR_2025.pdf",
                                   "https://nsearchives.nseindia.com/annual_reports/AR.pdf"]
    lookup = _lookup(h, country="IN")
    result = outcome(lookup, "annual_report")
    assert result["reason_code"] == "not_own_site"
    assert "bans" not in result["reason"] or "automated" in result["reason"]
    assert h.web.hosts() <= {"api.gleif.org", "serpapi.com"}
    assert h.reviews(lookup["id"]) == []
    [fallback] = h.fallbacks(lookup["id"])
    assert len(fallback["candidate_urls"]) == 2      # handed to the analyst to fetch by hand


def test_an_infected_download_is_scanned_before_it_is_read_and_never_filed(tmp_path,
                                                                          monkeypatch):
    from cam.services.document.av import EICAR_SIGNATURE
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.web.serve(site.report, b"%PDF-1.4\n" + EICAR_SIGNATURE, content_type="application/pdf")
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "infected"
    assert h.calls["file"] == 0


def test_a_quarantined_filing_is_reported_and_not_counted_as_retrieved(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    h.quarantine_next = "malware detected by AV scan (Win.Test)"
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "infected"
    # the download still has its receipt (AC6), naming no document
    [receipt] = h.receipts(lookup["id"])
    assert receipt["outcome"] == "quarantined" and receipt["document_id"] is None


def test_a_filing_the_document_service_refuses_leaves_a_fallback(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _site(h)

    def refuse(*a, **kw):
        raise RuntimeError("document service down")
    h.engine.c.file_document = refuse
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "fetch_failed"
    assert lookup["status"] == "fallback"


def test_the_search_vendor_refusing_stops_the_entity_without_blaming_a_site(tmp_path,
                                                                            monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    h.search_status = 401
    lookup = _lookup(h, kinds=ANNUAL + ["esg_report"])
    assert {o["reason_code"] for o in lookup["outcomes"]} == {"lookup_unavailable"}
    assert lookup["status"] == "fallback"
    assert h.web.to_host("serpapi.com") == 1 and h.web.to_host(HOST) == 0


@pytest.mark.parametrize("how", ["switched off", "no key"])
def test_no_market_lookup_without_a_provider_and_a_key(tmp_path, monkeypatch, how):
    overrides = {"retrieval_lookup_provider": ""} if how == "switched off" else {}
    h = Harness(tmp_path, monkeypatch, **overrides)
    if how == "no key":
        monkeypatch.delenv("CAM_TEST_RETRIEVAL_SERPAPI_KEY")
    _site(h)
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "lookup_unavailable"
    assert h.web.to_host("serpapi.com") == 0


def test_the_model_lifts_a_soft_unclear_only_when_confident(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _site(h, terms=TERMS_SOFT_UNCLEAR)
    h.terms_model_answer = {"verdict": "permitted", "confidence": 0.6, "quote": "",
                            "reason": "nothing forbids it", "language": "de"}
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_unclear"

    path = tmp_path / "confident"
    path.mkdir()
    h = Harness(path, monkeypatch)
    _site(h, terms=TERMS_SOFT_UNCLEAR)
    h.terms_model_answer = {"verdict": "permitted", "confidence": 0.93, "quote": "",
                            "reason": "nothing forbids automated access", "language": "de"}
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"


def test_the_model_is_not_asked_about_a_prohibition(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _site(h, terms=TERMS_FORBIDDEN)
    h.terms_model_answer = {"verdict": "permitted", "confidence": 1.0}
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_forbidden"
    assert h.calls["terms_model"] == 0


def test_the_same_bytes_are_not_filed_twice_but_each_download_has_a_receipt(tmp_path,
                                                                           monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    first, second = _lookup(h), _lookup(h)
    assert h.calls["file"] == 1
    assert outcome(first, "annual_report")["document_id"] == \
        outcome(second, "annual_report")["document_id"]
    assert len(h.receipts(first["id"])) == len(h.receipts(second["id"])) == 1
    # unless the analyst deleted it from the case in between
    h.deleted.add(outcome(first, "annual_report")["document_id"])
    _lookup(h)
    assert h.calls["file"] == 2


# ---------------------------------------------------------------- records

def test_every_lookup_outcome_counts_in_the_country_stats(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    _lookup(h)                                           # complete
    _lookup(h, kinds=ANNUAL + ["esg_report"])            # partial
    h.web.serve(site.page, "no", status=403)
    with h.sessions() as db:
        db.query(RegisterEntry).delete()
        db.commit()
    _lookup(h)                                           # blocked
    _lookup(h, country="RU")                             # on hold: stopped at the gate
    with h.sessions() as db:
        de = db.get(CountryStat, "DE")
        ru = db.get(CountryStat, "RU")
        assert (de.lookups, de.automated, de.partial, de.blocked) == (3, 1, 1, 1)
        assert (ru.lookups, ru.blocked, ru.fallback, ru.fallback_items) == (1, 1, 0, 0)
        assert de.fallback_items == 2                    # the esg report, the blocked report


def test_the_seed_inserts_missing_countries_and_never_overwrites_a_decision(tmp_path,
                                                                           monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    with h.sessions() as db:
        row = db.get(Country, "IN")
        row.cleared, row.group, row.signoff_ref = True, C.GROUP_NO_FEED, "LEGAL-IN-7"
        db.delete(db.get(Country, "PE"))
        db.commit()
    assert E.seed_countries(h.sessions, feed_confirmed=E.module_confirmed) == 1
    with h.sessions() as db:
        row = db.get(Country, "IN")
        assert row.cleared and row.group == C.GROUP_NO_FEED and row.signoff_ref == "LEGAL-IN-7"
        assert db.get(Country, "PE") is not None
        assert db.get(Country, "BR").feed_confirmed is False
        assert db.get(Country, "US").feed_confirmed is True


def test_receipt_retention_keeps_everything_by_default_and_a_held_case_always(tmp_path,
                                                                            monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    lookup = _lookup(h)
    assert E.sweep_receipts(h.settings, h.sessions, lambda: {"case_ids": []})["enabled"] is False
    h.settings.retrieval_receipt_retention_days = 1
    h.settings.retention_dry_run = False
    from cam.services.retrieval.models import Receipt
    with h.sessions() as db:
        db.query(Receipt).update({"created_at": NOW - timedelta(days=10)})
        db.commit()
    held = E.sweep_receipts(h.settings, h.sessions, lambda: {"case_ids": ["case-harness"]})
    assert held["receipts"] == 0 and h.receipts(lookup["id"])

    def unreadable():
        raise RuntimeError("document service down")
    assert E.sweep_receipts(h.settings, h.sessions, unreadable)["skipped"] == "holds_unavailable"
    assert h.receipts(lookup["id"])
    gone = E.sweep_receipts(h.settings, h.sessions, lambda: {"case_ids": []})
    assert gone["receipts"] == 1 and h.receipts(lookup["id"]) == []


# ---------------------------------------------------------------- pure helpers

def test_min_year_is_last_year_for_annual_documents_from_july():
    assert E.min_year("annual_report", datetime(2026, 10, 27)) == 2025
    assert E.min_year("annual_report", datetime(2026, 3, 1)) == 2024
    assert E.min_year("earnings_call", datetime(2026, 3, 1)) == 2025
    assert E.min_year("prospectus", datetime(2026, 3, 1)) == 2023


def test_document_links_takes_documents_of_the_kind_newest_first():
    html = html_page("IR", links=[
        ("/files/annual-report-2023.pdf", "Annual Report 2023"),
        ("/files/annual-report-2025.pdf", "Annual Report 2025"),
        ("/files/annual-report", "Annual Report archive"),
        ("/files/esg-2025.pdf", "Sustainability Report 2025"),
        ("https://other.example/x.pdf", "Annual report 2024")])
    links = E.document_links(html, "https://ir.acme.example/investors/", "annual_report")
    assert links == ["https://ir.acme.example/files/annual-report-2025.pdf",
                     "https://other.example/x.pdf",
                     "https://ir.acme.example/files/annual-report-2023.pdf"]
    assert E.document_links(html, "https://ir.acme.example/", "esg_report") == [
        "https://ir.acme.example/files/esg-2025.pdf"]


def test_render_files_pdfs_as_they_are_and_markup_as_text():
    pdf = annual_report_pdf(NAME, REGNO, pages=2)
    rendered = E.render(pdf, "application/pdf", "AR 2025.pdf")
    assert rendered.filed_as == "original" and rendered.page_count == 2
    assert rendered.filename == "AR_2025.pdf" and NAME in rendered.text
    markup = E.render(b"<html><body><p>Form 10-K</p></body></html>", "text/html", "x-10k.htm")
    assert markup.filed_as == "text_rendering" and markup.filename == "x-10k.txt"
    assert markup.content == b"Form 10-K"
    with pytest.raises(E._Unsupported):
        E.render(b"\x00\x01binary", "application/octet-stream", "blob.bin")


def test_entity_keys_strongest_first():
    keys = E.entity_keys({"lei": "5299ABC", "country": "GB", "registration_number": "04 821937",
                          "stock_code": "HMH", "legal_name": "Halvorsen plc"})
    assert keys == ["5299ABC", "GB:04821937", "GB:stock:HMH", "GB:name:halvorsen plc"]
    assert E.entity_keys({"legal_name": "No country"}) == []


def test_every_kind_has_a_doctype_and_every_reason_is_the_contracts():
    assert set(E.KIND_DOCTYPE) == set(KINDS)
    import inspect
    source = inspect.getsource(E)
    import re
    used = set(re.findall(r'"((?:barrier_|country_|feed_|terms_|robots_)?[a-z_]+)"', source))
    for code in ("not_own_site", "proof_failed", "reviewer_manual", "infected",
                 "document_unconfirmed", "lookup_unavailable", "no_candidate", "fetch_failed"):
        assert code in E.REASON_CODES and code in used


# ---------------------------------------------------------------- every hop is judged
# A redirect is a second URL, and the own-site rule and robots.txt answer for
# the URL that is SENT, not the one that was asked for. Checked on the link
# alone, a company's own link redirected the tool into an exchange that forbids
# it, into a path robots.txt shuts, and onto a third party's host whose robots
# file nobody read — and each was filed with a receipt saying all four passed.

CDN_HOST = "static.feldbach-files.example"
CDN_REPORT = f"https://{CDN_HOST}/ar/annual-report-2025.pdf"


def test_a_redirect_from_the_companys_link_into_an_exchange_is_never_sent(tmp_path, monkeypatch):
    """§7: HKEXnews is never fetched from for Hong Kong, whoever points there."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("HK")
    name, regno, host = ("Harbourlight Kowloon Holdings Limited", "1234567",
                         "www.harbourlight-hk.example")
    site = h.site(host, name, regno).publish()
    exchange = "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0425/2026042500123.pdf"
    h.web.serve(site.report, "", status=302, headers={"location": exchange})
    h.web.serve(exchange, annual_report_pdf(name, regno), content_type="application/pdf")
    h.searches["annual_report"] = [site.page, site.report]

    lookup = h.lookup(legal_name=name, country="HK", registration_number=regno,
                      kinds=["annual_report"])

    assert h.web.to_host("www1.hkexnews.hk") == 0          # not the file, not its robots.txt
    result = outcome(lookup, "annual_report")
    assert result["status"] == "fallback" and result["reason_code"] == "not_own_site", result
    assert "hkexnews" in result["reason"]
    assert h.calls["file"] == 0 and h.receipts(lookup["id"]) == []
    [review] = h.reviews(lookup["id"])
    assert review["site_host"] == host and review["reason_code"] == "not_own_site"
    assert review["checks"]["own_site"]["pass"] is False


def test_an_investor_page_redirecting_to_an_exchange_is_never_sent(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("IN")
    name, regno, host = ("Pavitrapur Textiles Limited", "L17110MH1973PLC019786",
                         "www.pavitrapur-textiles.example")
    site = h.site(host, name, regno).publish()
    exchange_page = "https://www.bseindia.com/stock-share-price/pavitrapur/PAVT/500999/"
    h.web.serve(site.page, "", status=301, headers={"location": exchange_page})
    h.web.serve(exchange_page, html_page("Pavitrapur", f"{name} {regno}"))
    h.searches["annual_report"] = [site.page]

    lookup = h.lookup(legal_name=name, country="IN", registration_number=regno,
                      kinds=["annual_report"])

    assert h.web.to_host("www.bseindia.com") == 0
    assert outcome(lookup, "annual_report")["reason_code"] == "not_own_site"
    [review] = h.reviews(lookup["id"])
    assert review["site_host"] == host and review["reason_code"] == "not_own_site"


def test_a_redirect_into_a_path_robots_disallows_is_never_sent(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, robots="User-agent: *\nDisallow: /private/\nAllow: /\n")
    hidden = f"{site.root}/private/annual-report-2025.pdf"
    h.web.serve(site.report, "", status=302, headers={"location": hidden})
    h.web.serve(hidden, annual_report_pdf(NAME, REGNO), content_type="application/pdf")

    lookup = _lookup(h)

    assert h.web.count(hidden) == 0
    result = outcome(lookup, "annual_report")
    assert result["reason_code"] == "robots_disallowed" and hidden in result["reason"], result
    [review] = h.reviews(lookup["id"])
    assert review["reason_code"] == "robots_disallowed"
    assert review["checks"]["investor_section_open"]["pass"] is False


def test_a_redirect_to_another_partys_host_is_refused_as_a_direct_link_to_it_is(tmp_path,
                                                                             monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    other = "https://files.some-other-party.example/feldbach/annual-report-2025.pdf"
    h.web.serve("https://files.some-other-party.example/robots.txt", "User-agent: *\nAllow: /\n",
                content_type="text/plain")
    h.web.serve(site.report, "", status=302, headers={"location": other})
    h.web.serve(other, annual_report_pdf(NAME, REGNO), content_type="application/pdf")

    lookup = _lookup(h)

    assert h.web.to_host("files.some-other-party.example") == 0
    assert outcome(lookup, "annual_report")["reason_code"] == "not_own_site"
    [review] = h.reviews(lookup["id"])
    assert review["reason_code"] == "not_own_site"
    assert review["checks"]["own_site"]["pass"] is False


def _reviewer_allows_the_cdn(h: Harness):
    """A site whose terms a reviewer reads and allows, naming the CDN its files
    are served from; then its report link starts redirecting to that CDN."""
    h.clear("DE")
    site = h.site(HOST, NAME, REGNO, terms=TERMS_SOFT_UNCLEAR).publish()
    h.searches["annual_report"] = [site.page, site.report]
    [item] = h.reviews(_lookup(h)["id"])
    _decide(h, item["id"], "allowed", hosts=[CDN_HOST])
    h.web.serve(site.report, "", status=302, headers={"location": CDN_REPORT})
    h.web.serve(CDN_REPORT, annual_report_pdf(NAME, REGNO), content_type="application/pdf")
    return site


def test_a_redirect_to_a_host_a_reviewer_allowed_is_sent_only_where_its_own_robots_allow(
        tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _reviewer_allows_the_cdn(h)
    cdn_robots = f"https://{CDN_HOST}/robots.txt"
    h.web.serve(cdn_robots, "User-agent: *\nDisallow: /ar/\n", content_type="text/plain")

    lookup = _lookup(h)

    assert h.web.count(cdn_robots) == 1        # the TARGET's robots, read before the hop
    assert h.web.count(CDN_REPORT) == 0
    assert outcome(lookup, "annual_report")["reason_code"] == "robots_disallowed"

    h.web.serve(cdn_robots, "User-agent: *\nAllow: /\n", content_type="text/plain")
    again = _lookup(h)
    assert outcome(again, "annual_report")["status"] == "retrieved", again
    [receipt] = h.receipts(again["id"])
    assert receipt["final_url"] == CDN_REPORT
    # the receipt keeps the robots file that governed the file it describes
    assert receipt["robots_url"] == cdn_robots


def test_a_barrier_on_the_robots_file_of_a_redirect_target_stops_the_entity(tmp_path,
                                                                           monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _reviewer_allows_the_cdn(h)
    h.web.serve(f"https://{CDN_HOST}/robots.txt", "denied", status=403, content_type="text/plain")

    lookup = _lookup(h, kinds=ANNUAL)

    assert lookup["status"] == "blocked"
    assert {o["reason_code"] for o in lookup["outcomes"]} == {"barrier_blocked"}
    assert h.web.count(CDN_REPORT) == 0


def test_the_receipt_describes_the_url_the_document_was_served_from(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    moved = f"{site.root}/files/ar-2025-final.pdf"
    h.web.serve(site.report, "", status=301, headers={"location": moved})
    h.web.serve(moved, annual_report_pdf(NAME, REGNO), content_type="application/pdf")

    lookup = _lookup(h)

    assert outcome(lookup, "annual_report")["status"] == "retrieved", lookup
    [receipt] = h.receipts(lookup["id"])
    assert receipt["source_url"] == site.report and receipt["final_url"] == moved
    for check in ("investor_section_open", "own_site"):
        assert moved in receipt["checks"][check]["detail"], receipt["checks"][check]


# ---------------------------------------------------------------- the feed is the route
def test_in_a_feed_country_a_register_hit_takes_the_feeds_kinds_from_the_feed_alone(
        tmp_path, monkeypatch):
    """§7: an official-feed country's documents come from its feed, never a
    company site. A register entry made for a kind the feed does not carry
    (amendment B) must not become a company-site route for the kinds it does."""
    monkeypatch.delenv("COMPANIES_HOUSE_API_KEY", raising=False)
    h = Harness(tmp_path, monkeypatch)
    h.clear("GB")
    name, regno, host = "Thistlecombe Engineering PLC", "07654321", "www.thistlecombe.example"
    site = h.site(host, name, regno).publish(with_deck=True)
    h.searches["investor_presentation"] = [site.page, site.deck]
    first = h.lookup(legal_name=name, country="GB", registration_number=regno,
                     kinds=["investor_presentation"])
    assert outcome(first, "investor_presentation")["status"] == "retrieved", first
    feeds_asked = h.calls["feed"]

    second = h.lookup(legal_name=name, country="GB", registration_number=regno,
                      kinds=ANNUAL + ["investor_presentation"])

    assert second["route"] == "register"
    assert h.calls["feed"] > feeds_asked
    assert h.web.count(site.report) == 0
    for kind in ANNUAL:
        assert outcome(second, kind)["reason_code"] == "feed_unavailable", outcome(second, kind)
    # the kind no feed carries still uses the verified site
    assert outcome(second, "investor_presentation")["status"] == "retrieved"


# ---------------------------------------------------------------- unreadable terms
DISCLAIMER = (
    "Legal disclaimer. The information on this website is provided by {name} for general "
    "information only and does not constitute an offer or solicitation. While we take care "
    "to keep the information accurate, we make no warranty or representation as to its "
    "accuracy or completeness and accept no liability for any loss arising from reliance on "
    "it. Forward-looking statements involve risks and uncertainties. Copyright in the "
    "content of this website is owned by {name}. These provisions are governed by German "
    "law and the courts of Munich have exclusive jurisdiction.")


@pytest.mark.parametrize("how", ["server error", "robots"])
def test_terms_that_cannot_be_read_are_unclear_and_no_lower_ranked_page_stands_in(
        tmp_path, monkeypatch, how):
    robots = ("User-agent: *\nDisallow: /legal/terms-of-use\nAllow: /\n" if how == "robots"
              else "User-agent: *\nAllow: /\n")
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_FORBIDDEN, robots=robots)
    disclaimer = f"{site.root}/legal/disclaimer"
    h.web.serve(site.page, html_page(
        f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
        links=[(site.report, "Annual Report 2025"), ("/legal/terms-of-use", "Terms of use"),
               ("/legal/disclaimer", "Legal disclaimer")]))
    if how == "server error":
        h.web.serve(site.terms_url, "upstream error", status=500, content_type="text/plain")
    h.web.serve(disclaimer, html_page("Legal disclaimer", DISCLAIMER.format(name=NAME)))

    lookup = _lookup(h)

    result = outcome(lookup, "annual_report")
    assert result["reason_code"] == "terms_unclear", result
    assert h.web.count(disclaimer) == 0 and h.web.count(site.report) == 0
    assert [r["reason_code"] for r in h.reviews(lookup["id"])] == ["terms_unclear"]


def test_a_terms_page_that_was_read_and_is_empty_lets_the_next_link_be_read(tmp_path,
                                                                           monkeypatch):
    """The control: only a link that was FETCHED and turned out empty gives way."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.web.serve(site.page, html_page(
        f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
        links=[(site.report, "Annual Report 2025"), ("/legal/terms", "Terms of use"),
               ("/legal/terms-of-use", "Terms and conditions")]))
    h.web.serve(f"{site.root}/legal/terms", "<html><body></body></html>")
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"
    assert h.web.count(site.terms_url) == 1


def test_terms_that_could_not_be_read_on_a_visit_are_asked_again_on_the_next(tmp_path,
                                                                            monkeypatch):
    """A failed read is no reading. Stored as one, it was reused for the whole
    re-read window: a year of fallbacks for one bad afternoon on the site."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"
    # the site changes, which is the cue to read its terms again, and the
    # terms page fails that day
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\nCrawl-delay: 5\n",
                content_type="text/plain")
    h.web.serve(site.terms_url, "upstream error", status=500, content_type="text/plain")
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_unclear"

    h.web.serve(site.terms_url, html_page("Terms of use", TERMS_PERMITTED.format(name=NAME)))
    asked = h.web.count(site.terms_url)
    third = _lookup(h)
    assert h.web.count(site.terms_url) == asked + 1
    assert outcome(third, "annual_report")["status"] == "retrieved", third


def test_a_remembered_terms_page_that_is_gone_gives_way_to_the_pages_own_terms_link(
        tmp_path, monkeypatch):
    """Not a failure to read: the site moved its terms, and the page links the
    new address. Only a link remembered from an earlier visit, no longer on the
    page and gone (404), gives way."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"
    moved = f"{site.root}/legal/website-terms"
    h.web.serve(site.terms_url, "gone", status=404, content_type="text/plain")
    h.web.serve(moved, html_page("Terms of use", TERMS_PERMITTED.format(name=NAME)))
    h.web.serve(site.page, html_page(
        f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
        links=[(site.report, "Annual Report 2025"), ("/legal/website-terms", "Terms of use")]))
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# v2\n",
                content_type="text/plain")
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["status"] == "retrieved", lookup
    [receipt] = h.receipts(lookup["id"])
    assert receipt["terms_url"] == moved


def test_a_visit_that_fails_before_the_terms_leaves_the_cue_to_read_them_armed(tmp_path,
                                                                              monkeypatch):
    """§8 re-reads the terms when the site changes, which a changed robots.txt
    is taken to show. Stored on a visit that never reached the terms, the new
    robots hash told the next visit nothing had changed, and terms read before
    the change were reused."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    _lookup(h)
    assert h.web.count(site.terms_url) == 1
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# v2\n",
                content_type="text/plain")
    page = h.web.pages[f"{site.root}/investors/"]
    h.web.serve(site.page, "upstream error", status=500, content_type="text/plain")
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "fetch_failed"
    h.web.pages[f"{site.root}/investors/"] = page
    _lookup(h)
    assert h.web.count(site.terms_url) == 2


# ---------------------------------------------------------------- no anonymous request
def test_no_request_leaves_without_the_operator_named_in_the_user_agent(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch, retrieval_contact="  ")
    lei = make_lei("5299NAMENLOSWERKZG")
    h.add_gleif(lei, NAME, "DE", REGNO)
    _site(h)
    h.clear("US")
    SecRegistrant(h.web, 1765499, "NMLS", "Namenlos Controls Inc.").publish()
    for request in ({"legal_name": NAME, "country": "DE", "registration_number": REGNO,
                     "lei": lei},
                    {"legal_name": NAME, "lei": lei},          # GLEIF would be asked first
                    {"legal_name": "Namenlos Controls Inc.", "country": "US",
                     "stock_code": "NMLS"}):                    # a feed, not a site
        lookup = h.lookup(kinds=["annual_report", "esg_report"], **request)
        for result in lookup["outcomes"]:
            assert result["reason_code"] == "fetch_failed", (request, result)
            assert "retrieval_contact is not set" in result["reason"], result
    assert h.web.sent == [] and h.fetchers == []
    # the country gate still speaks first where it applies
    gated = h.lookup(legal_name="Probe FR Industries", country="FR", kinds=["annual_report"])
    assert outcome(gated, "annual_report")["reason_code"] == "country_not_cleared"


# ---------------------------------------------------------------- asked once per lookup
def test_a_url_that_fails_is_asked_once_per_lookup_not_once_per_kind(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    listing = f"{site.root}/investors/reports-and-presentations/"
    broken = f"{site.root}/investors/results-presentation-2026.pdf"
    for url in (listing, broken):
        h.web.serve(url, "Service Unavailable", status=503, content_type="text/plain")
    kinds = ["interim_report", "results_announcement", "investor_presentation", "esg_report",
             "governance_report"]
    for kind in kinds:
        h.searches[kind] = [site.page, listing, broken]
    _lookup(h, kinds=kinds)
    assert h.web.count(listing) == 1
    assert h.web.count(broken) == 1


def test_a_listing_page_read_for_one_kind_is_not_fetched_again_for_the_next(tmp_path,
                                                                           monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    listing = f"{site.root}/investors/library/"
    h.web.serve(listing, html_page("Library", "Nothing here yet."))
    kinds = ["interim_report", "results_announcement", "esg_report"]
    for kind in kinds:
        h.searches[kind] = [site.page, listing]
    _lookup(h, kinds=kinds)
    assert h.web.count(listing) == 1


# ---------------------------------------------------------------- what a reviewer covers
def test_a_reviewer_cannot_override_terms_that_forbid_robots(tmp_path, monkeypatch):
    """§6: a reviewer never lowers the permission bar. A reviewer may settle
    terms the tool could not read with confidence, never terms that say no."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_FORBIDDEN)
    first = _lookup(h)
    assert outcome(first, "annual_report")["reason_code"] == "terms_forbidden"
    [item] = h.reviews(first["id"])
    _decide(h, item["id"], "allowed")

    second = _lookup(h)

    assert outcome(second, "annual_report")["reason_code"] == "terms_forbidden"
    assert h.web.count(site.report) == 0 and h.calls["file"] == 0
    assert [r["reason_code"] for r in h.reviews(second["id"])] == ["terms_forbidden"]


def test_a_reviewer_verdict_given_when_no_terms_were_read_covers_no_terms(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    site = h.site(HOST, NAME, REGNO).publish()
    # the page does not carry the number, so the proof fails before any terms are read
    h.web.serve(site.page, html_page(f"{NAME} — Investors", f"{NAME} investor relations.",
                                     links=[(site.report, "Annual Report 2025"),
                                            ("/legal/terms-of-use", "Terms of use")]))
    h.searches["annual_report"] = [site.page, site.report]
    first = _lookup(h)
    assert outcome(first, "annual_report")["reason_code"] == "proof_failed"
    [item] = h.reviews(first["id"])
    _decide(h, item["id"], "allowed")
    with h.sessions() as db:
        assert db.query(RegisterEntry).one().reviewer_terms_sha256 is None

    # robots.txt now puts the terms off-limits: nothing is read, and the
    # reviewer, who read nothing either, does not stand in for it
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nDisallow: /legal/\n",
                content_type="text/plain")
    second = _lookup(h)
    assert outcome(second, "annual_report")["reason_code"] == "terms_unclear", second
    assert h.web.count(site.report) == 0

    # nor does a row an earlier build stored with an empty hash
    with h.sessions() as db:
        db.query(RegisterEntry).one().reviewer_terms_sha256 = ""
        db.commit()
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_unclear"
    assert h.web.count(site.report) == 0


# ---------------------------------------------------------------- found by name
def test_a_second_lookup_by_legal_name_and_country_alone_is_a_register_hit(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    assert _lookup(h)["status"] == "complete"
    before = dict(h.calls)

    second = h.lookup(legal_name=NAME, country="DE", kinds=["annual_report"])

    assert second["route"] == "register" and second["status"] == "complete", second
    assert h.calls["gleif"] == before["gleif"]
    assert h.calls["market_lookup"] == before["market_lookup"]
    assert h.reviews(second["id"]) == []
    assert second["entity"]["registration_number"] == REGNO


def test_two_register_entries_under_one_name_are_not_guessed_between(tmp_path, monkeypatch):
    """The control: a name shared by two entries in one country names neither."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    with h.sessions() as db:
        for regno in ("HRB 100001", "HRB 100002"):
            key = regno.replace(" ", "")
            db.add(RegisterEntry(entity_key=f"DE:{key}", legal_name=NAME, country="DE",
                                 registration_number=regno, regno_key=key,
                                 name_key=E.name_key(NAME), verdict="manual",
                                 verdict_source="reviewer", site_verdict="manual"))
        db.commit()
    lookup = h.lookup(legal_name=NAME, country="DE", kinds=["annual_report"])
    assert lookup["route"] != "register"
    assert outcome(lookup, "annual_report")["reason_code"] != "reviewer_manual"


# ---------------------------------------------------------------- when the terms were read
def test_a_receipt_says_when_the_terms_it_carries_were_read(tmp_path, monkeypatch):
    from cam.common.db import iso
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    [first] = h.receipts(_lookup(h)["id"])
    assert first["terms_read_at"] == iso(NOW)

    later = NOW + timedelta(days=200)
    h.engine.c.now = lambda: later
    [second] = h.receipts(_lookup(h)["id"])
    # inside the window the reading is reused, and the receipt says whose day it is
    assert second["terms_read_at"] == iso(NOW)
    assert second["terms_text"] == first["terms_text"]


# ---------------------------------------------------------------- cannot tell
@pytest.mark.parametrize("failure", ["server error", "network"])
def test_a_candidate_page_the_tool_cannot_read_is_flagged_for_review(tmp_path, monkeypatch,
                                                                     failure):
    """§4: "or the tool cannot tell" — the site is flagged."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    if failure == "server error":
        h.web.serve(site.page, "upstream error", status=500, content_type="text/plain")
    else:
        def refuse(request):
            raise httpx.ConnectError("connection refused", request=request)
        h.web.handle(site.page, refuse)
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "fetch_failed"
    [review] = h.reviews(lookup["id"])
    assert review["site_host"] == HOST and review["reason_code"] == "fetch_failed"


def test_a_candidate_page_that_is_not_there_is_not_flagged(tmp_path, monkeypatch):
    """The control: a stale link says nothing about the site it was on."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.web.serve(site.page, "gone", status=404, content_type="text/plain")
    h.searches["annual_report"] = [site.page]
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "fetch_failed"
    assert h.reviews(lookup["id"]) == []


# ---------------------------------------------------------------- a receipt per download
def _leaflet() -> bytes:
    from tests.retrieval_harness import make_pdf
    return make_pdf([NAME, "Annual Report 2025 - Highlights", f"Registered number {REGNO}"],
                    f"{NAME} highlights of the year ended 31 December 2025.", 2)


def test_a_download_that_is_not_the_document_still_has_its_receipt(tmp_path, monkeypatch):
    import hashlib
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    leaflet = _leaflet()
    h.web.serve(site.report, leaflet, content_type="application/pdf")
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "document_unconfirmed"
    assert h.web.count(site.report) == 1 and h.calls["file"] == 0
    [receipt] = h.receipts(lookup["id"])
    assert receipt["outcome"] == "unconfirmed" and receipt["document_id"] is None
    assert receipt["source_url"] == site.report and receipt["kind"] == "annual_report"
    assert receipt["original_sha256"] == hashlib.sha256(leaflet).hexdigest()
    # what was read before downloading, as for a filed one
    assert "Terms of Use" in receipt["terms_text"] and receipt["robots_text"]


@pytest.mark.parametrize("fate", ["filed", "quarantined", "refused", "infected"])
def test_a_receipt_records_what_became_of_its_download(tmp_path, monkeypatch, fate):
    from cam.services.document.av import EICAR_SIGNATURE
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    if fate == "quarantined":
        h.quarantine_next = "malware detected by AV scan (Win.Test)"
    elif fate == "refused":
        def refuse(*a, **kw):
            raise RuntimeError("document service down")
        h.engine.c.file_document = refuse
    elif fate == "infected":
        h.web.serve(site.report, b"%PDF-1.4\n" + EICAR_SIGNATURE, content_type="application/pdf")
    lookup = _lookup(h)
    [receipt] = h.receipts(lookup["id"])
    assert receipt["outcome"] == fate
    result = outcome(lookup, "annual_report")
    if fate == "filed":
        assert receipt["document_id"] == result["document_id"] and receipt["document_id"]
    else:
        assert receipt["document_id"] is None and result["status"] == "fallback"
        # and the kind's outcome is the way to it: no document names it
        assert result["receipt_id"] == receipt["id"], result


# ---------------------------------------------------------------- layer 3
def test_a_lookup_stopped_at_the_country_gate_is_blocked_and_adds_nothing_to_the_pile(
        tmp_path, monkeypatch):
    """A missing sign-off is not something a licence fixes, so it must not read
    as one in the numbers layer 3 makes the licence case from."""
    h = Harness(tmp_path, monkeypatch, demo=False)
    h.lookup(legal_name="Probe Azteca SA", country="MX", registration_number="MX1")
    h.lookup(legal_name="Probe Volga PJSC", country="RU", registration_number="RU1")
    h.lookup(legal_name="Probe Lyon SA", country="FR", registration_number="FR1")
    h.lookup(legal_name="Probe Nowhere Ltd", country="ZZ")
    with h.sessions() as db:
        for iso2 in ("MX", "RU", "FR", ""):
            row = db.get(CountryStat, iso2)
            assert (row.lookups, row.blocked, row.fallback, row.fallback_items) == (1, 1, 0, 0), \
                (iso2, row.lookups, row.blocked, row.fallback, row.fallback_items)


# ---------------------------------------------------------------- the register tells the truth
def test_a_revisit_that_reads_terms_forbidding_robots_no_longer_says_allowed(tmp_path,
                                                                            monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    _lookup(h)
    h.web.serve(site.terms_url, html_page("Terms", TERMS_FORBIDDEN.format(name=NAME)))
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# v2\n",
                content_type="text/plain")
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_forbidden"

    [entry] = h.register()
    assert entry["terms_verdict"] == "forbidden"
    assert (entry["site_verdict"], entry["site_verdict_source"]) == ("manual", "automated")
    assert (entry["verdict"], entry["verdict_source"]) == ("manual", "automated")

    # the tool's own verdict is its last reading, not a person's decision: the
    # next visit fails on that reading and says so, and asks for nothing new
    asked = h.web.count(site.terms_url)
    third = _lookup(h)
    assert outcome(third, "annual_report")["reason_code"] == "terms_forbidden"
    assert h.web.count(site.terms_url) == asked

    # and when the site's terms permit robots again, the next reading says so
    h.web.serve(site.terms_url, html_page("Terms", TERMS_PERMITTED.format(name=NAME)))
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# v3\n",
                content_type="text/plain")
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"
    [entry] = h.register()
    assert (entry["site_verdict"], entry["verdict"]) == ("allowed", "allowed")


# ---------------------------------------------------------------- retention, recorded
def test_receipt_retention_records_each_receipt_it_destroys(tmp_path, monkeypatch,
                                                            captured_audit):
    """ADR-0035 decision 4: one event per destroyed record, so "when was this
    receipt destroyed, and under what policy" has an answer by its own id."""
    from cam.services.retrieval.models import Receipt
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    lookup = _lookup(h)
    [receipt] = h.receipts(lookup["id"])
    h.settings.retrieval_receipt_retention_days = 1
    with h.sessions() as db:
        db.query(Receipt).update({"created_at": NOW - timedelta(days=10)})
        db.commit()

    h.settings.retention_dry_run = True
    E.sweep_receipts(h.settings, h.sessions, lambda: {"case_ids": []})
    assert [(e["action"], e["entity_id"]) for e in captured_audit] == [("retention.scan", "*")]
    assert h.receipts(lookup["id"])

    captured_audit.clear()
    h.settings.retention_dry_run = False
    E.sweep_receipts(h.settings, h.sessions, lambda: {"case_ids": []})
    assert h.receipts(lookup["id"]) == []
    summary, each = captured_audit
    assert (summary["action"], summary["entity_type"], summary["entity_id"]) == \
        ("retention.purged", "retrieval_receipt", "*")
    assert (each["action"], each["entity_type"], each["entity_id"], each["case_id"]) == \
        ("retention.purged", "retrieval_receipt", receipt["id"], "case-harness")
    assert each["detail"]["source_url"] == receipt["source_url"]
    assert each["detail"]["retention_days"] == 1


# ---------------------------------------------------------------- "failed" is the lookup breaking
@pytest.mark.parametrize("scenario, status", [
    ("a stale link, then the report", "complete"),
    ("one kind's document answers 500", "partial"),
    ("a stale link, then a barrier", "blocked"),
])
def test_a_document_url_that_fails_never_marks_the_lookup_failed(tmp_path, monkeypatch, scenario,
                                                                  status):
    """`failed` means an internal error or a restart. The memo of document URLs
    that failed (asked once per lookup) shared its name with that flag, so one
    stale link turned a filed report into a "failed" lookup, a barrier into a
    fallback, and layer 3's automated and blocked counts into fallbacks."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    site = h.site(HOST, NAME, REGNO).publish(with_deck=True)
    stale = f"{site.root}/investors/annual-report-2025-old.pdf"      # not served: a 404
    kinds = ["annual_report"]
    if scenario == "a stale link, then the report":
        h.searches["annual_report"] = [site.page, stale, site.report]
    elif scenario == "one kind's document answers 500":
        kinds = ["annual_report", "investor_presentation"]
        h.searches["annual_report"] = [site.page, site.report]
        h.searches["investor_presentation"] = [site.page, site.deck]
        h.web.serve(site.deck, "upstream error", status=500, content_type="text/plain")
    else:
        limited = f"{site.root}/investors/annual-report-2025-print.pdf"
        h.web.serve(limited, "slow down", status=429, headers={"retry-after": "60"})
        h.searches["annual_report"] = [site.page, stale, limited, site.report]

    lookup = _lookup(h, kinds=kinds)

    assert lookup["status"] == status, (lookup["status"], lookup["outcomes"])
    with h.sessions() as db:
        de = db.get(CountryStat, "DE")
        column = {"complete": de.automated, "partial": de.partial, "blocked": de.blocked}[status]
        assert (de.lookups, column, de.fallback) == (1, 1, 0), \
            (de.lookups, de.automated, de.partial, de.fallback, de.blocked)


# ---------------------------------------------------------------- a receipt nothing was filed under
def test_the_outcome_of_a_kind_names_the_receipt_of_a_download_that_filed_nothing(tmp_path,
                                                                                  monkeypatch):
    """A receipt for a download that was not filed names no document, so the
    documents list cannot reach it; the kind's outcome is the only way in. With
    `receipt_id` null there, the record of that request was unreachable."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.web.serve(site.report, _leaflet(), content_type="application/pdf")
    lookup = _lookup(h, kinds=ANNUAL)
    [receipt] = h.receipts(lookup["id"])
    assert receipt["outcome"] == "unconfirmed"
    for kind in ANNUAL:          # one download, confirmed against both annual kinds
        result = outcome(lookup, kind)
        assert result["status"] == "fallback" and result["receipt_id"] == receipt["id"], result


# ---------------------------------------------------------------- layer 3: a missing setting
def test_a_lookup_that_sent_nothing_for_want_of_a_contact_adds_nothing_to_the_pile(tmp_path,
                                                                                   monkeypatch):
    """Layer 3 reads the fallback pile as the case for a licence. A lookup that
    sent nothing because no operator contact is configured counted as a
    fallback with every kind in the pile; a missing setting is no more
    something a licence fixes than a missing sign-off (G13)."""
    h = Harness(tmp_path, monkeypatch, retrieval_contact="")
    _site(h)
    lookup = _lookup(h, kinds=ANNUAL + ["esg_report"])
    assert h.web.sent == []
    with h.sessions() as db:
        de = db.get(CountryStat, "DE")
        assert (de.lookups, de.automated, de.fallback, de.blocked, de.fallback_items) == \
            (1, 0, 0, 1, 0), (de.lookups, de.automated, de.fallback, de.blocked, de.fallback_items)
    # the analyst still has each kind to fetch by hand; only the count is spared
    assert len(h.fallbacks(lookup["id"])) == 3


# ---------------------------------------------------------------- a stored "no" is not asked again
def test_a_register_visit_on_a_stored_reading_that_forbids_robots_asks_only_for_robots_txt(
        tmp_path, monkeypatch):
    """§8 re-reads the terms only when the window has passed or robots.txt has
    changed; inside it, the stored reading is this visit's reading. A site
    whose terms forbid robots was still sent a page GET (and a GET for every
    link on it) on each visit, to be told no again. robots.txt is still read:
    it is how a changed site is noticed, and reading it is what it is for."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    robots = f"{site.root}/robots.txt"
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"
    h.web.serve(site.terms_url, html_page("Terms", TERMS_FORBIDDEN.format(name=NAME)))
    h.web.serve(robots, "User-agent: *\nAllow: /\n# v2\n", content_type="text/plain")
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_forbidden"

    def visit() -> tuple[dict, list[str]]:
        before = len(h.web.sent)
        lookup = _lookup(h)
        return lookup, [str(r.url) for r in h.web.sent[before:] if r.url.host == HOST]

    third, sent = visit()
    assert third["route"] == "register"
    assert outcome(third, "annual_report")["reason_code"] == "terms_forbidden"
    assert sent == [robots], sent
    assert [r["status"] for r in h.reviews()].count("open") == 1      # still the one question

    # robots.txt changes: the terms are read again
    h.web.serve(robots, "User-agent: *\nAllow: /\n# v3\n", content_type="text/plain")
    _fourth, sent = visit()
    assert site.terms_url in sent and site.page in sent, sent
    # and so they are once the window has passed
    _fifth, sent = visit()
    assert sent == [robots], sent
    with h.sessions() as db:
        db.query(RegisterEntry).one().terms_read_at = NOW - timedelta(days=400)
        db.commit()
    _sixth, sent = visit()
    assert site.terms_url in sent, sent


# ---------------------------------------------------------------- a barrier is remembered
def _open(h: Harness) -> list[dict]:
    return [r for r in h.reviews() if r["status"] == "open"]


def _sent_to(h: Harness, before: int, host: str = HOST) -> list[str]:
    return [str(r.url) for r in h.web.sent[before:] if r.url.host == host]


@pytest.mark.parametrize("barrier, code", [
    ("429 on the investor page", "barrier_rate_limited"),
    ("403 on robots.txt", "barrier_blocked"),
    ("a challenge on the report", "barrier_human_check"),
])
def test_a_barrier_keeps_later_lookups_off_its_host_until_a_reviewer_decides(
        tmp_path, monkeypatch, barrier, code):
    """§5: a barrier hands the entity to a person and is never engineered
    around. Remembered for one lookup only, pressing the button again sent the
    same requests to the site that had just refused them — a retry by another
    name. While the review item the barrier opened is open, no lookup contacts
    that host; once a reviewer decides it, fetching may resume, and the barrier
    met again stops it again and re-opens review."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    if barrier == "429 on the investor page":
        h.web.serve(site.page, "slow down", status=429, headers={"retry-after": "60"})
    elif barrier == "403 on robots.txt":
        h.web.serve(f"{site.root}/robots.txt", "denied", status=403, content_type="text/plain")
    else:
        h.web.serve(site.report, "", status=302,
                    headers={"location": f"{site.root}/cdn-cgi/challenge-platform/h/b/orchestrate/x"})

    first = _lookup(h, kinds=ANNUAL)
    assert first["status"] == "blocked", first
    [item] = _open(h)
    assert item["lookup_id"] == first["id"] and item["reason_code"] == code

    before = len(h.web.sent)
    second = _lookup(h, kinds=ANNUAL)
    assert _sent_to(h, before) == []                      # not robots.txt, not anything
    assert second["status"] == "blocked"
    for kind in ANNUAL:
        result = outcome(second, kind)
        assert result["status"] == "blocked" and result["reason_code"] == code, result
        assert "awaiting a reviewer" in result["reason"], result
        assert NOW.date().isoformat() in result["reason"] and HOST in result["reason"], result
    assert [i["id"] for i in _open(h)] == [item["id"]]    # the one question, still open

    _decide(h, item["id"], "allowed")
    before = len(h.web.sent)
    third = _lookup(h, kinds=ANNUAL)
    assert _sent_to(h, before), "a decided item lets automated fetching resume"
    assert third["status"] == "blocked"
    [reopened] = _open(h)
    assert reopened["lookup_id"] == third["id"] and reopened["reason_code"] == code

    before = len(h.web.sent)
    assert _lookup(h, kinds=ANNUAL)["status"] == "blocked"
    assert _sent_to(h, before) == []


def test_a_remembered_barrier_keeps_every_lookup_off_that_host(tmp_path, monkeypatch):
    """The site declined machines, not one entity: another entity whose search
    lands on the same host does not contact it either, while the item is open."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.web.serve(site.page, "slow down", status=429, headers={"retry-after": "60"})
    assert _lookup(h)["status"] == "blocked"
    before = len(h.web.sent)
    other = h.lookup(legal_name="Feldbach Pumpen Service GmbH", country="DE",
                     registration_number="HRB 445567", kinds=["annual_report"])
    assert _sent_to(h, before) == []
    assert "awaiting a reviewer" in outcome(other, "annual_report")["reason"]
    assert len(_open(h)) == 1


def test_a_hop_to_a_host_that_put_up_a_barrier_is_never_sent(tmp_path, monkeypatch):
    """The barrier was met on a CDN the entity's site redirects to: the CDN is
    not contacted again either, by a redirect or by a direct link."""
    h = Harness(tmp_path, monkeypatch)
    _reviewer_allows_the_cdn(h)
    h.web.serve(f"https://{CDN_HOST}/robots.txt", "denied", status=403, content_type="text/plain")
    assert _lookup(h)["status"] == "blocked"
    before = len(h.web.sent)
    again = _lookup(h)
    assert _sent_to(h, before, CDN_HOST) == [] and _sent_to(h, before) == []
    assert "awaiting a reviewer" in outcome(again, "annual_report")["reason"]


def test_a_barrier_met_while_the_site_is_already_queued_is_remembered_on_that_item(tmp_path,
                                                                                   monkeypatch):
    """One open item per entity and site: a barrier met while the site waits on
    another question is recorded on that item, which then says so. Met on
    robots.txt, because while the item holds a reading of "no" that still
    stands, robots.txt is the one thing a visit asks of the site."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_SOFT_UNCLEAR)
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_unclear"
    [item] = _open(h)
    h.web.serve(f"{site.root}/robots.txt", "slow down", status=429, headers={"retry-after": "60"},
                content_type="text/plain")
    assert _lookup(h)["status"] == "blocked"
    [same] = _open(h)
    assert same["id"] == item["id"] and same["reason_code"] == "barrier_rate_limited"
    assert same["checks"]["no_barrier"]["pass"] is False
    before = len(h.web.sent)
    assert "awaiting a reviewer" in outcome(_lookup(h), "annual_report")["reason"]
    assert _sent_to(h, before) == []


def test_a_stored_unclear_reading_no_reviewer_covers_is_not_asked_again_and_a_reviewer_reopens_it(
        tmp_path, monkeypatch):
    """The same rule for "unclear", which means no (§4) until a reviewer
    settles it: inside the window the site is asked for robots.txt alone. Once
    a reviewer allows the site on those very terms, the visit goes on to the
    page and the report."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    robots = f"{site.root}/robots.txt"
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"
    h.web.serve(site.terms_url, html_page("Nutzungsbedingungen",
                                          TERMS_SOFT_UNCLEAR.format(name=NAME)))
    h.web.serve(robots, "User-agent: *\nAllow: /\n# v2\n", content_type="text/plain")
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_unclear"

    before = len(h.web.sent)
    third = _lookup(h)
    assert outcome(third, "annual_report")["reason_code"] == "terms_unclear"
    assert _sent_to(h, before) == [robots]

    [item] = _open(h)
    _decide(h, item["id"], "allowed")
    before = len(h.web.sent)
    fourth = _lookup(h)
    assert outcome(fourth, "annual_report")["status"] == "retrieved", fourth
    assert site.page in _sent_to(h, before) and site.report in _sent_to(h, before)


# ---------------------------------------------------------------- one site, every host of it
def test_a_barrier_on_one_host_of_a_site_keeps_the_sites_other_hosts_off_too(tmp_path,
                                                                            monkeypatch):
    """The memory is keyed on the registrable domain as well as the host. Keyed
    on the host alone, a 429 on www.<domain> left its review item open and the
    next lookup fetched robots.txt, the page, the terms and the report from
    <domain> itself and filed it: the same site, asked again under another
    name."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    name, regno = "Apexfeld Ventile AG", "HRB 464646"
    www = h.site("www.apexfeld-ag.example", name, regno).publish()
    h.web.serve(www.page, "slow down", status=429, headers={"retry-after": "60"})
    h.searches["annual_report"] = [www.page, www.report]
    assert h.lookup(legal_name=name, country="DE", registration_number=regno,
                    kinds=["annual_report"])["status"] == "blocked"
    [item] = _open(h)
    for host in ("apexfeld-ag.example", "ir.apexfeld-ag.example"):
        other = h.site(host, name, regno).publish()
        h.searches["annual_report"] = [other.page, other.report]
        before = len(h.web.sent)
        again = h.lookup(legal_name=name, country="DE", registration_number=regno,
                         kinds=["annual_report"])
        assert _sent_to(h, before, host) == [] and _sent_to(h, before, www.host) == [], host
        assert again["status"] == "blocked", (host, again)
        assert "awaiting a reviewer" in outcome(again, "annual_report")["reason"], again
    assert [i["id"] for i in _open(h)] == [item["id"]]


def test_a_barrier_on_one_tenant_of_shared_hosting_leaves_the_other_tenants_alone(tmp_path,
                                                                                  monkeypatch):
    """Must hold beside the registrable-domain key: on shared hosting the key is
    the tenant (B3), so one tenant's 429 is not another company's refusal."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    first = h.site("mandant-eins-ir.azurewebsites.net", "Mandant Eins AG", "HRB 470001").publish()
    h.web.serve(first.page, "slow down", status=429)
    h.searches["annual_report"] = [first.page, first.report]
    assert h.lookup(legal_name="Mandant Eins AG", country="DE", registration_number="HRB 470001",
                    kinds=["annual_report"])["status"] == "blocked"
    second = h.site("mandant-zwei-ir.azurewebsites.net", "Mandant Zwei AG",
                    "HRB 470002").publish()
    h.searches["annual_report"] = [second.page, second.report]
    lookup = h.lookup(legal_name="Mandant Zwei AG", country="DE", registration_number="HRB 470002",
                      kinds=["annual_report"])
    assert outcome(lookup, "annual_report")["status"] == "retrieved", lookup
    assert h.web.count(second.report) == 1


@pytest.mark.parametrize("first_host, second_host", [
    ("acme-eins.q4web.com", "zwei-ir.q4web.com"),
    ("acme-eins.wpengine.com", "zwei-ir.wpengine.com"),
    ("acme-eins.my.site.com", "zwei-ir.my.site.com"),
], ids=["IR platform", "app host", "Salesforce sites"])
def test_a_barrier_on_one_tenant_of_an_ir_platform_leaves_another_company_alone(
        tmp_path, monkeypatch, first_host, second_host):
    """Round-4 s4. Keyed on the registrable domain, a 429 on acme-eins.q4web.com
    — an IR platform the curated list did not name — kept a DIFFERENT
    company's zwei-ir.q4web.com off while acme's item was open: one tenant's
    barrier spread to every tenant of the platform. Named, each tenant is its
    own site."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    first = h.site(first_host, "Plattform Eins AG", "HRB 535353").publish()
    h.web.serve(first.page, "slow down", status=429, headers={"retry-after": "60"})
    h.searches["annual_report"] = [first.page, first.report]
    assert h.lookup(legal_name="Plattform Eins AG", country="DE", registration_number="HRB 535353",
                    kinds=["annual_report"])["status"] == "blocked"
    second = h.site(second_host, "Plattform Zwei AG", "HRB 545454").publish()
    h.searches["annual_report"] = [second.page, second.report]
    lookup = h.lookup(legal_name="Plattform Zwei AG", country="DE",
                      registration_number="HRB 545454", kinds=["annual_report"])
    assert lookup["status"] == "complete", outcome(lookup, "annual_report")
    assert h.web.count(second.report) == 1


# ---------------------------------------------------------------- a first visit's "no"
@pytest.mark.parametrize("terms, code", [(TERMS_FORBIDDEN, "terms_forbidden"),
                                         (TERMS_SOFT_UNCLEAR, "terms_unclear")],
                         ids=["forbidden", "unclear"])
def test_terms_a_first_visit_read_as_no_are_not_asked_again_while_their_item_is_open(
        tmp_path, monkeypatch, terms, code):
    """A site whose terms say no on the FIRST visit is never verified, so it
    has no register entry, and E5's rule never reached it: every later lookup
    sent robots.txt, the page and the terms page again, while the open review
    item held that very reading. The item is the record of the reading, so it
    is consulted under E5's conditions — inside §8's window, robots.txt
    unchanged — and the kind falls back on robots.txt alone. The site's page
    proved the entity when the reading was made, so a lookalike further down
    the search is not visited in its place either."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=terms)
    robots = f"{site.root}/robots.txt"
    lookalike = h.site("www.feldbach-pumpen-shop.example", NAME, REGNO).publish()
    h.searches["annual_report"] = [site.page, site.report, lookalike.page]
    assert outcome(_lookup(h), "annual_report")["reason_code"] == code
    assert h.register() == []
    [item] = _open(h)

    def visit() -> tuple[dict, list[str]]:
        before = len(h.web.sent)
        lookup = _lookup(h)
        assert outcome(lookup, "annual_report")["reason_code"] == code, lookup
        return lookup, _sent_to(h, before)

    _second, sent = visit()
    assert sent == [robots], sent
    assert h.web.to_host(lookalike.host) == 0
    assert [i["id"] for i in _open(h)] == [item["id"]]          # still the one question

    # robots.txt changes: the terms are read again, and that reading is the one
    # the item holds from then on
    h.web.serve(robots, "User-agent: *\nAllow: /\n# v2\n", content_type="text/plain")
    _third, sent = visit()
    assert site.page in sent and site.terms_url in sent, sent
    _fourth, sent = visit()
    assert sent == [robots], sent
    # and once §8's window has passed
    with h.sessions() as db:
        row = db.get(ReviewItem, item["id"])
        row.evidence = {**row.evidence,
                        "terms_read_at": (NOW - timedelta(days=400)).isoformat()}
        db.commit()
    _fifth, sent = visit()
    assert site.terms_url in sent, sent
    assert [i["id"] for i in _open(h)] == [item["id"]]


@pytest.mark.parametrize("terms, code", [(TERMS_FORBIDDEN, "terms_forbidden"),
                                         (TERMS_SOFT_UNCLEAR, "terms_unclear")],
                         ids=["forbidden", "unclear"])
def test_another_entity_on_a_group_site_whose_terms_forbid_is_asked_only_for_robots_txt(
        tmp_path, monkeypatch, terms, code):
    """Round-4 s5. A group site's terms forbid robots, and the reading —
    inside §8's window, robots.txt unchanged — is held on the parent's open
    item. The subsidiary on the same site was a first visit: robots.txt, the
    page AND the terms page were asked again, to be told the same no. A
    prohibition is the SITE's, whichever entity's item holds it, so the
    subsidiary's visit sends robots.txt alone. Its page was not read, so
    nothing says the site is the subsidiary's: since round six (fix list T6)
    the site is SKIPPED, no item is opened for the subsidiary about it, and
    the kind goes on to the next candidate, which is judged on its own proof.
    Ending the kind there (R5-5), a company whose search listed another
    company's forbidding site first never had its own site asked.

    "Unclear" stays per entity: a reviewer settles it on an item, and the
    subsidiary's first visit reads the page and the terms as before."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    host = "www.konzernseite-verbot.example"
    a_name, a_regno = "Konzern Mutter AG", "HRB 565656"
    b_name, b_regno = "Konzern Tochter GmbH", "HRB 575757"
    site = h.site(host, a_name, a_regno, terms=terms).publish()
    h.web.serve(site.page, html_page(
        "Konzern — Investors", f"{a_name} is registered under number {a_regno}.",
        f"{b_name} is registered under number {b_regno}.",
        links=[(site.report, "Annual Report 2025"), ("/legal/terms-of-use", "Terms of use")]))
    lookalike = h.site("www.konzern-tochter-shop.example", b_name, b_regno).publish()
    h.searches["annual_report"] = [site.page, site.report, lookalike.page]
    first = h.lookup(legal_name=a_name, country="DE", registration_number=a_regno,
                     kinds=["annual_report"])
    assert outcome(first, "annual_report")["reason_code"] == code
    before = len(h.web.sent)
    second = h.lookup(legal_name=b_name, country="DE", registration_number=b_regno,
                      kinds=["annual_report"])
    sent = _sent_to(h, before, host)
    if code == "terms_unclear":
        assert outcome(second, "annual_report")["reason_code"] == code, second
        assert site.page in sent and site.terms_url in sent, sent
        assert h.web.to_host(lookalike.host) == 0
        return
    assert sent == [f"{site.root}/robots.txt"], sent
    assert not [i for i in _open(h) if i["entity"]["legal_name"] == b_name]
    assert h.web.to_host(lookalike.host) > 0, "the next candidate is tried"


def test_a_reviewer_who_allows_unclear_terms_a_first_visit_read_lets_the_visit_go_on(
        tmp_path, monkeypatch):
    """Must hold: the item is consulted only while it is open. Decided, the
    reviewer's verdict on those terms is what the next visit reads."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_SOFT_UNCLEAR)
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_unclear"
    [item] = _open(h)
    _decide(h, item["id"], "allowed")
    before = len(h.web.sent)
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"
    assert site.report in _sent_to(h, before)


# ---------------------------------------------------------------- a cool-down for a feed
def _sec_answers(h: Harness, status: int, headers: dict) -> SecRegistrant:
    h.clear("US")
    sec = SecRegistrant(h.web, 1899077, "PRBQ", "Probe Quarzwerk Dynamics Inc.").publish()
    h.web.serve(f"https://data.sec.gov/submissions/CIK{sec.cik:010d}.json", "slow down",
                status=status, headers=headers, content_type="application/json")
    return sec


def _sec_lookup(h: Harness, sec: SecRegistrant, at: datetime = NOW) -> tuple[dict, list[str]]:
    h.collaborators.now = lambda: at
    before = len(h.web.sent)
    lookup = h.lookup(legal_name=sec.name, country="US", stock_code=sec.ticker,
                      kinds=["annual_report", "interim_report"])
    return lookup, [str(r.url) for r in h.web.sent[before:]
                    if r.url.host == "sec.gov" or r.url.host.endswith(".sec.gov")]


@pytest.mark.parametrize("status, headers, cool_down", [
    (429, {"retry-after": "1800"}, timedelta(minutes=30)),
    (429, {"retry-after": "Tue, 27 Oct 2026 15:00:00 GMT"}, timedelta(hours=3)),
    (429, {"retry-after": "259200"}, timedelta(hours=24)),           # capped at a day
    (429, {"retry-after": "9" * 40}, timedelta(hours=24)),           # and never overflows
    (429, {"retry-after": "soon"}, timedelta(hours=1)),              # not a value: the default
    (429, {}, timedelta(hours=1)),
    (403, {}, timedelta(hours=24)),
], ids=["retry-after seconds", "retry-after date", "retry-after capped", "retry-after huge",
        "retry-after garbled", "rate limit", "blocked"])
def test_a_feed_that_put_up_a_barrier_is_sent_nothing_until_its_cool_down_ends(
        tmp_path, monkeypatch, status, headers, cool_down):
    """A barrier from a host that opens no review item — a feed — was recorded
    and then ignored: the next lookup asked www.sec.gov and data.sec.gov again
    at once, which is the retry by another name §5 rules out. It is remembered
    for a cool-down (the host's Retry-After, capped at a day; else an hour for
    a rate limit and a day for anything else), during which nothing is sent to
    the feed's domain and the kinds fall back saying what was met, when, and
    when the tool will ask again. The entity that met it went to an analyst at
    once, as before."""
    h = Harness(tmp_path, monkeypatch)
    sec = _sec_answers(h, status, headers)
    first, sent = _sec_lookup(h, sec)
    assert first["status"] == "blocked" and sent, first
    code = outcome(first, "annual_report")["reason_code"]
    assert code.startswith("barrier_")

    ends = NOW + cool_down
    second, sent = _sec_lookup(h, sec, NOW + timedelta(minutes=1))
    assert sent == [], sent
    assert second["status"] == "blocked"
    for kind in ("annual_report", "interim_report"):
        result = outcome(second, kind)
        assert result["reason_code"] == code, result
        assert "2026-10-27 12:00 UTC" in result["reason"], result          # when it was met
        assert ends.strftime("%Y-%m-%d %H:%M UTC") in result["reason"], result   # and ends

    _third, sent = _sec_lookup(h, sec, ends - timedelta(minutes=1))
    assert sent == [], sent
    _fourth, sent = _sec_lookup(h, sec, ends + timedelta(minutes=1))
    assert sent, "the cool-down over, the feed is asked again"


def test_a_feeds_cool_down_survives_a_restart(tmp_path, monkeypatch):
    """Persisted: an engine started afresh on the same database leaves the
    feed alone as the one that met the barrier would have."""
    h = Harness(tmp_path, monkeypatch)
    sec = _sec_answers(h, 429, {})
    assert _sec_lookup(h, sec)[0]["status"] == "blocked"
    restarted = Harness(tmp_path, monkeypatch, sessions=h.sessions)
    sec_again = SecRegistrant(restarted.web, sec.cik, sec.ticker, sec.name).publish()
    lookup, sent = _sec_lookup(restarted, sec_again, NOW + timedelta(minutes=5))
    assert sent == [] and lookup["status"] == "blocked", (lookup, sent)


def test_gleif_that_rate_limited_us_is_sent_nothing_until_its_cool_down_ends(tmp_path,
                                                                             monkeypatch):
    """The cool-down still holds (R5-6): no request goes to GLEIF until it
    ends. Nor does any lookup wait on it: each goes on without GLEIF and says
    so — before the ruling, every lookup that missed the register stopped
    'blocked' at identification until the cool-down ended."""
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    gleif = "https://api.gleif.org/api/v1/lei-records"
    h.web.handle(gleif, lambda r: httpx.Response(429, text="slow down",
                                                 headers={"retry-after": "600"}))
    first = _lookup(h)
    assert first["status"] == "complete", first
    assert any("api.gleif.org is sent nothing until 2026-10-27 12:10 UTC" in n
               for n in first["notes"]), first["notes"]
    assert h.reviews() == []                                   # GLEIF opens no review item

    def another(index: int, at: datetime) -> tuple[dict, int]:
        name, regno = f"Andere Firma {index} AG", f"HRB 63636{index}"
        other = h.site(f"www.andere-firma-{index}.example", name, regno).publish()
        h.searches["annual_report"] = [other.page, other.report]
        h.collaborators.now = lambda: at
        before = h.web.count(gleif)
        lookup = h.lookup(legal_name=name, country="DE", registration_number=regno,
                          kinds=["annual_report"])
        return lookup, h.web.count(gleif) - before

    second, asked = another(1, NOW + timedelta(minutes=5))
    assert asked == 0
    assert second["status"] == "complete", second
    assert any("GLEIF was not asked" in n and "2026-10-27 12:10 UTC" in n
               for n in second["notes"]), second["notes"]
    third, asked = another(2, NOW + timedelta(minutes=11))
    assert asked == 1, "the cool-down over, GLEIF is asked again"
    assert third["status"] == "complete"


def test_the_search_vendor_that_refused_us_is_sent_nothing_until_its_cool_down_ends(
        tmp_path, monkeypatch):
    """The vendor's barrier reads as "could not search", as it did when it was
    met, and was not recorded at all: every lookup asked the vendor again."""
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    h.search_status = 429
    first = _lookup(h)
    assert outcome(first, "annual_report")["reason_code"] == "lookup_unavailable"
    assert h.web.to_host("serpapi.com") == 1
    h.search_status = None
    h.collaborators.now = lambda: NOW + timedelta(minutes=10)
    second = _lookup(h)
    assert h.web.to_host("serpapi.com") == 1 and h.web.to_host(HOST) == 0
    result = outcome(second, "annual_report")
    assert result["reason_code"] == "lookup_unavailable" and second["status"] == "fallback"
    assert "serpapi.com" in result["reason"] and "2026-10-27 13:00 UTC" in result["reason"]
    h.collaborators.now = lambda: NOW + timedelta(hours=1, minutes=1)
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"


# ---------------------------------------------------------------- a Retry-After that is no number
@pytest.mark.parametrize("value, expected", [
    ("1800", timedelta(minutes=30)),
    (" 60 ", timedelta(seconds=60)),
    ("Tue, 27 Oct 2026 15:00:00 GMT", timedelta(hours=3)),
    ("²", None),                       # superscript two: str.isdigit() says yes
    ("٣٠", None),                 # Arabic-Indic thirty: str.isdecimal() says yes
    ("１８００", None),     # full-width 1800
    ("+60", None), ("-1", None), ("1.5", None), ("", None), ("soon", None),
    ("Wed, 28 Oct 99999 23:59:59 GMT", None),
], ids=["seconds", "padded", "http-date", "superscript", "arabic-indic", "full-width", "signed",
        "negative", "fraction", "empty", "word", "year out of range"])
def test_retry_after_is_ascii_seconds_or_an_http_date_and_nothing_else(value, expected):
    """RFC 9110 delay-seconds is 1*DIGIT, and DIGIT is ASCII. Python's digit
    tests are Unicode's: "²".isdigit() and "٣٠".isdecimal() are both True, so
    the first made int() raise inside _finish and lost the lookup, and the
    second set a 30-second cool-down from a header no HTTP server sends."""
    assert E._retry_after(value, NOW) == expected


def _sec_refuses(h: Harness, url_of, raw: bytes) -> SecRegistrant:
    h.clear("US")
    sec = SecRegistrant(h.web, 1899077, "PRBQ", "Probe Quarzwerk Dynamics Inc.").publish()
    h.web.handle(url_of(sec), lambda r: httpx.Response(
        429, headers=[(b"retry-after", raw), (b"content-type", b"text/plain")], content=b"slow"))
    return sec


def _submissions(sec: SecRegistrant) -> str:
    return f"https://data.sec.gov/submissions/CIK{sec.cik:010d}.json"


def _ten_q(sec: SecRegistrant) -> str:
    return sec.filing_url(f"{sec.cik:010d}-26-000031", f"{sec.ticker.lower()}-20260630.htm")


@pytest.mark.parametrize("raw", [b"\xb2", "٣٠".encode("utf-8")],
                         ids=["superscript two", "arabic-indic thirty"])
def test_a_retry_after_in_other_digits_takes_the_default_cool_down_and_keeps_the_lookup(
        tmp_path, monkeypatch, raw):
    """Round-4 s7. A 429 from data.sec.gov whose Retry-After is "²" left the
    lookup 'failed' with no outcomes and no fallback, so nothing reached an
    analyst, and wrote no barrier record, so the next lookup asked sec.gov
    again at once. "٣٠" parsed as 30 seconds. Neither is a value: each takes
    the default hour for a rate limit, and the lookup ends as any barrier ends
    it."""
    from cam.common.db import iso
    from cam.services.retrieval.models import BarrierRecord
    h = Harness(tmp_path, monkeypatch)
    sec = _sec_refuses(h, _submissions, raw)
    first, sent = _sec_lookup(h, sec)
    assert first["status"] == "blocked" and sent, first
    assert [o["reason_code"] for o in first["outcomes"]] == ["barrier_rate_limited"] * 2, first
    assert len(h.fallbacks(first["id"])) == 2
    [record] = h.rows(BarrierRecord)
    assert record["cool_until"] == iso(NOW + timedelta(hours=1)), record
    _second, sent = _sec_lookup(h, sec, NOW + timedelta(minutes=59))
    assert sent == [], sent
    _third, sent = _sec_lookup(h, sec, NOW + timedelta(minutes=61))
    assert sent, "the hour over, the feed is asked again"


def test_a_feed_barrier_after_a_filed_10k_keeps_its_receipt_and_files_it_once(tmp_path,
                                                                             monkeypatch):
    """Round-4 s7b and s7c. The feed delivered the 10-K, then the 10-Q
    answered 429 with "²". The 10-K went to the document service in _finish,
    the barrier record then raised, and the retrieval transaction rolled back:
    the case held a filed document no receipt named (AC6), and each press of
    the button filed it again — three copies after three presses."""
    h = Harness(tmp_path, monkeypatch)
    sec = _sec_refuses(h, _ten_q, b"\xb2")
    lookups = [_sec_lookup(h, sec)[0] for _press in range(3)]
    assert len(h.filed) == 1, [d["filename"] for d in h.filed]
    first = lookups[0]
    assert first["status"] == "blocked", first
    retrieved = outcome(first, "annual_report")
    assert retrieved["status"] == "retrieved" and retrieved["document_id"] == h.filed[0]["id"]
    assert outcome(first, "interim_report")["reason_code"] == "barrier_rate_limited"
    [receipt] = h.receipts(first["id"])
    assert receipt["outcome"] == "filed" and receipt["document_id"] == h.filed[0]["id"]
    assert receipt["id"] == retrieved["receipt_id"]


@pytest.mark.parametrize("breaks", ["the cool-down", "the write"])
def test_a_barrier_record_that_cannot_be_kept_loses_nothing_else(tmp_path, monkeypatch, breaks):
    """The barrier record is for the NEXT lookup; this one's documents,
    receipts, outcomes and fallbacks do not depend on it. Written in the
    lookup's own transaction, any failure there — working out the cool-down,
    or the database refusing the row — rolled all of them back after the
    documents had been filed. It is written best-effort: the failure is
    logged, and the lookup says the barrier could not be kept."""
    from sqlalchemy import event
    from sqlalchemy.exc import OperationalError
    from cam.services.retrieval.models import BarrierRecord
    h = Harness(tmp_path, monkeypatch)
    sec = _sec_refuses(h, _ten_q, b"60")

    def broken(barrier, met):
        raise RuntimeError("cool-down could not be worked out")

    def refused(mapper, connection, target):
        raise OperationalError("INSERT INTO barrier_records", {}, Exception("disk I/O error"))

    if breaks == "the cool-down":
        monkeypatch.setattr(E, "cool_down", broken)
    else:
        # the database refuses the row itself, as it would on a full disk
        event.listen(BarrierRecord, "before_insert", refused)
    try:
        lookup, _sent = _sec_lookup(h, sec)
    finally:
        if breaks == "the write":
            event.remove(BarrierRecord, "before_insert", refused)
    assert lookup["status"] == "blocked", lookup
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    assert outcome(lookup, "interim_report")["reason_code"] == "barrier_rate_limited"
    [receipt] = h.receipts(lookup["id"])
    assert receipt["outcome"] == "filed" and len(h.filed) == 1
    assert len(h.fallbacks(lookup["id"])) == 1
    assert h.rows(BarrierRecord) == []
    assert any("could not be kept" in note for note in lookup["notes"]), lookup["notes"]
    assert not any("is sent nothing until" in note for note in lookup["notes"]), lookup["notes"]


# ---------------------------------------------------------------- a page is asked for as a page
def _spy_on_expect(h: Harness) -> list[tuple[str, str | None]]:
    """(url, expect) for every call made to the lookup's fetcher, `expect` as
    the caller passed it: None is the fetcher's strict default."""
    calls: list[tuple[str, str | None]] = []
    make = h.collaborators.fetcher_factory

    def spying():
        fetcher = make()
        real = fetcher.get

        def get(url, **kw):
            calls.append((str(url), kw.get("expect")))
            return real(url, **kw)
        fetcher.get = get
        return fetcher
    h.collaborators.fetcher_factory = spying
    return calls


def test_only_html_the_tool_reads_as_a_page_is_asked_for_as_a_page(tmp_path, monkeypatch):
    """The fetcher lets a captcha widget stand on a long page only when it was
    asked for a PAGE: a signup form on a readable investor page. Asked for a
    document or for robots.txt, an HTML answer carrying a widget is the gate,
    however long. So "page" is said exactly where the engine reads HTML as a
    page — the investor page, a listing page, the site root, the terms, a
    register visit's saved page — and nowhere else: a document link, GLEIF, a
    feed and the market lookup keep the strict default, and a call that does
    not say is fail-closed."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    listing = f"{site.root}/investors/library/"
    h.web.serve(listing, html_page("Library", "Reports.",
                                   links=[(site.report, "Annual Report 2025")]))
    h.searches["annual_report"] = [site.page, listing, site.report]
    # A site found only by its PDF: its root is the page the proof is read on.
    root_name, root_regno = "Wurzelwerk Pumpen AG", "HRB 445599"
    root_host = "www.wurzelwerk.example"
    rooted = h.site(root_host, root_name, root_regno).publish()
    h.web.serve(f"{rooted.root}/", html_page(
        root_name, f"{root_name} is registered under number {root_regno}.",
        links=[(rooted.report, "Annual Report 2025"), ("/legal/terms-of-use", "Terms of use")]))
    h.clear("US")
    sec = SecRegistrant(h.web, 1765498, "SPYX", "Spyglass Controls Inc.").publish()
    calls = _spy_on_expect(h)

    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"
    assert outcome(_lookup(h), "annual_report")["status"] == "retrieved"   # a register visit
    h.searches["annual_report"] = [rooted.report]
    assert outcome(h.lookup(legal_name=root_name, country="DE", registration_number=root_regno,
                            kinds=["annual_report"]), "annual_report")["status"] == "retrieved"
    assert outcome(h.lookup(legal_name=sec.name, country="US", stock_code=sec.ticker,
                            kinds=["annual_report"]), "annual_report")["status"] == "retrieved"

    pages = {site.page, listing, site.terms_url, f"{rooted.root}/", rooted.terms_url}
    as_page = {url for url, expect in calls if expect == "page"}
    assert as_page == pages, sorted(as_page ^ pages)
    asked = {url for url, _ in calls}
    for other in (site.report, f"{site.root}/robots.txt", rooted.report, SERPAPI,
                  "https://api.gleif.org/api/v1/lei-records",
                  "https://www.sec.gov/files/company_tickers.json"):
        assert other in asked, other


_SIGNUP = ("<form action='/investors/alerts/subscribe' method='post'><label>E-mail alerts "
           "<input name='email'></label><div class='g-recaptcha' data-sitekey='6Lc-alerts'></div>"
           "<button>Subscribe</button></form>")


def _long_page(title: str, *paragraphs: str, links: list[tuple[str, str]] = ()) -> str:
    """A readable page in a site's own theme — news, a footer — that carries a
    reCAPTCHA on its e-mail-alert signup form, and runs well past the length a
    challenge page has."""
    news = [f"{day:02d} October 2026: the group published a notice to shareholders about item "
            f"{day} of its financial calendar, available in English and German."
            for day in range(1, 29)]
    body = html_page(title, *paragraphs, *news, links=links)
    return body.replace("</body>", f"{_SIGNUP}<footer>Impressum · Datenschutz · Cookie-"
                                   "Einstellungen · Nutzungsbedingungen</footer></body>")


def test_a_readable_page_with_a_signup_captcha_on_it_is_read_as_the_page_it_is(tmp_path,
                                                                             monkeypatch):
    """The investor page and the terms page each carry a captcha on a signup
    form. Asked for as pages, they are read; asked for under the fetcher's
    strict default, each widget was a human check and the entity stopped at
    the first page it was sent to read."""
    from cam.services.retrieval import fetcher as F
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    page = _long_page(f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
                      links=[(site.report, "Annual Report 2025"),
                             ("/legal/terms-of-use", "Terms of use")])
    terms = _long_page("Terms of use", TERMS_PERMITTED.format(name=NAME))
    for html in (page, terms):
        assert len(F._visible_text(html.lower())) > F.INTERSTITIAL_TEXT_CHARS
    h.web.serve(site.page, page)
    h.web.serve(site.terms_url, terms)
    lookup = _lookup(h)
    assert lookup["status"] == "complete", lookup
    assert h.web.count(site.report) == 1


def test_the_same_captcha_in_answer_to_a_document_link_stops_the_entity(tmp_path, monkeypatch):
    """Must hold beside the test above: a link to a report that answers with a
    readable-looking page carrying a captcha is the gate in front of the file,
    however long, and the site is asked for nothing after it."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    gated = f"{site.root}/investors/download/annual-report-2025.pdf"
    h.web.serve(gated, _long_page("Download: Annual Report 2025", "Confirm to download."))
    h.searches["annual_report"] = [site.page, gated, site.report]
    lookup = _lookup(h)
    assert lookup["status"] == "blocked", lookup
    assert outcome(lookup, "annual_report")["reason_code"] == "barrier_human_check"
    assert h.web.count(gated) == 1 and h.web.count(site.report) == 0


# ---------------------------------------------------------------- a download is a document
@pytest.mark.parametrize("url, shaped", [
    ("https://x.example/investors/download/geschaeftsbericht-2025", True),
    ("https://x.example/investors/downloads/ar-2025", True),
    ("https://x.example/de/investoren/herunterladen/gb-2025", True),
    ("https://x.example/fr/telechargement/rapport-annuel-2025", True),
    ("https://x.example/fr/t%C3%A9l%C3%A9charger/rapport-annuel", True),
    ("https://x.example/es/descargar/informe-anual", True),
    ("https://x.example/es/descargas/informe-anual", True),
    ("https://x.example/it/scarica/relazione-annuale", True),
    ("https://x.example/pt/baixar/relatorio-anual", True),
    ("https://x.example/pl/pobierz/raport-roczny", True),
    ("https://x.example/GetFile.aspx?id=4711", True),
    ("https://x.example/handlers/ViewFile.ashx?id=12", True),
    ("https://x.example/media/files/annual-report-2025", True),
    ("https://x.example/attachments/9081", True),
    ("https://x.example/dl/9081", True),
    ("https://x.example/IRDownloads/2025", True),
    ("https://x.example/investors/annual-report-download-2025", True),
    ("https://x.example/investors/report?file=ar-2025", True),
    ("https://x.example/investors/report?fileId=88", True),
    ("https://x.example/investors/report?download", True),
    ("https://x.example/investors/report?attachment=3", True),
    ("https://x.example/investors/annual-report-2025.pdf", True),
    ("https://x.example/investors/", False),
    ("https://x.example/investors/library/", False),
    ("https://x.example/legal/terms-of-use", False),
    ("https://x.example/investors/profile/", False),
    ("https://x.example/investors/filings/", False),
    ("https://x.example/de/dlr-kooperation/", False),
    ("https://x.example/investors/reports?year=2025&lang=de", False),
])
def test_a_download_shaped_address_is_a_document_extension_or_not(url, shaped):
    """A heuristic, written down so it can be argued with: the words a path
    or a query key uses when the address hands out a file. Its error is the
    closed one — a page it takes for a download is asked for under the strict
    reading and not followed for links — so the list errs long."""
    assert E._is_document_url(url) is shaped


@pytest.mark.parametrize("path", [
    "/investors/download/geschaeftsbericht-2025",
    "/de/investoren/herunterladen?datei=gb-2025",
    "/GetFile.aspx?id=4711",
    "/investors/report?file=ar-2025",
], ids=["download segment", "herunterladen", "GetFile", "file= key"])
def test_an_extensionless_download_link_answered_by_a_captcha_gate_stops_the_entity(
        tmp_path, monkeypatch, path):
    """Round-4 s3. Page or document was decided by the extension alone, so a
    gated download the search returned as /investors/download/geschaefts-
    bericht-2025 was asked for as a listing PAGE: the long gate's captcha read
    as a signup form, and the engine fetched and filed the same site's next
    URL — the gate engineered around. Download-shaped, it is asked for as a
    document; the gate is the human check it is, and nothing more is asked."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    gated = f"{site.root}{path}"
    h.web.serve(gated, _long_page("Download: Annual Report 2025", "Confirm to download."))
    h.searches["annual_report"] = [site.page, gated, site.report]
    lookup = _lookup(h)
    assert lookup["status"] == "blocked", lookup
    assert outcome(lookup, "annual_report")["reason_code"] == "barrier_human_check"
    assert h.web.count(gated) == 1 and h.web.count(site.report) == 0


# ---------------------------------------------------------------- a link back to the page
def _stale_link_to(h: Harness, site, target: str) -> str:
    page = _long_page(f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
                      links=[(site.report, "Annual Report 2025"),
                             ("/legal/terms-of-use", "Terms of use")])
    h.web.serve(site.page, page)
    stale = f"{site.root}/investors/annual-report-2024-final.pdf"
    h.web.serve(stale, "", status=301, headers={"location": target})
    h.searches["annual_report"] = [site.page, stale, site.report]
    return stale


def test_a_stale_report_link_redirecting_to_the_page_just_read_is_not_the_document(
        tmp_path, monkeypatch):
    """Round-4 s1. A stale report link 301s to the investor page this lookup
    has just read, proved the entity on and taken its links from. Reached as
    a document, that page's newsletter captcha was a human check: the entity
    stopped, the real report was never asked for, and the barrier memory kept
    the site off until a reviewer decided. The page is the page whatever link
    leads to it: the link is "not the document", the redirect's target is not
    asked for a second time, and the next candidate is tried."""
    from cam.services.retrieval.models import BarrierRecord
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    stale = _stale_link_to(h, site, site.page)
    lookup = _lookup(h)
    assert lookup["status"] == "complete", lookup
    assert h.web.count(stale) == 1 and h.web.count(site.report) == 1
    assert h.web.count(site.page) == 1, "the page already read is not asked for again"
    assert h.rows(BarrierRecord) == [] and _open(h) == []
    [receipt] = h.receipts(lookup["id"])
    assert receipt["outcome"] == "filed" and receipt["source_url"] == site.report


def test_a_stale_report_link_redirecting_to_a_page_not_read_is_still_strict(tmp_path,
                                                                            monkeypatch):
    """Must hold beside the test above: only a page this lookup has itself
    read as a page is exempt. A document link that redirects anywhere else and
    is answered by a page carrying a captcha is the gate it always was."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    elsewhere = f"{site.root}/investors/archive/"
    h.web.serve(elsewhere, _long_page("Archive", "Older reports."))
    _stale_link_to(h, site, elsewhere)
    lookup = _lookup(h)
    assert lookup["status"] == "blocked", lookup
    assert outcome(lookup, "annual_report")["reason_code"] == "barrier_human_check"
    assert h.web.count(site.report) == 0


def test_a_saved_download_shaped_listing_that_leads_back_to_the_page_flags_nothing(
        tmp_path, monkeypatch):
    """Not the document is never a failed check, on whichever path it is met.
    A register entry saved before the download heuristic holds the kind's
    listing at /investors/downloads/, which is now asked for as a document;
    it 301s to the verified page this visit has just read. The listing path
    put that refusal to a reviewer: an open item, its check named "", on a
    site nothing was wrong with. Its links are the page's, already in hand."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    assert _lookup(h)["status"] == "complete"
    saved = f"{site.root}/investors/downloads/"
    with h.sessions() as db:
        db.query(RegisterEntry).one().pages = {"annual_report": saved}
        db.commit()
    h.web.serve(saved, "", status=301, headers={"location": site.page})
    page_reads = h.web.count(site.page)
    lookup = _lookup(h)
    assert lookup["route"] == "register" and lookup["status"] == "complete", lookup
    assert h.web.count(saved) == 1
    assert h.web.count(site.page) == page_reads + 1, "the page is not asked for twice"
    assert _open(h) == [], [(i["reason_code"], sorted(i["checks"])) for i in _open(h)]


# ---------------------------------------------------------------- a "no" the site has withdrawn
def test_terms_forbid_items_are_closed_by_the_engine_once_a_reading_permits(tmp_path,
                                                                           monkeypatch):
    """Ruling R5-7 (round-four s6). A first visit read terms forbidding robots
    and opened an item; the site then changed robots.txt and its terms to
    permit, and the next lookup re-read them, passed and filed the report — but
    the item stayed open saying "terms forbid", and no verdict was right:
    "allowed" is refused over a prohibition, and "manual" turned the
    now-permitting site to fetch-by-hand for good. A reading that PERMITS
    closes the site's open terms-forbid items, every entity's, with a note
    saying why. An item on another site, or about anything else, stays."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_FORBIDDEN, robots="User-agent: *\nAllow: /\n")
    page = html_page(f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
                     "Feldbach Pumpen Service GmbH is registered under number HRB 445567.",
                     links=[(site.report, "Annual Report 2025"),
                            ("/legal/terms-of-use", "Terms of use")])
    h.web.serve(site.page, page)
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_forbidden"
    # robots.txt changes, so the sibling's visit reads the terms itself and
    # opens its own item (with it unchanged, the site is skipped: fix list T6)
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# sibling\n",
                content_type="text/plain")
    sibling = h.lookup(legal_name="Feldbach Pumpen Service GmbH", country="DE",
                       registration_number="HRB 445567", kinds=["annual_report"])
    assert outcome(sibling, "annual_report")["reason_code"] == "terms_forbidden"
    other = h.site("www.anderswo-verbot.example", "Anderswo Verbot AG", "HRB 445599",
                   terms=TERMS_FORBIDDEN).publish()
    h.searches["annual_report"] = [other.page, other.report]
    assert outcome(h.lookup(legal_name="Anderswo Verbot AG", country="DE",
                            registration_number="HRB 445599", kinds=["annual_report"]),
                   "annual_report")["reason_code"] == "terms_forbidden"
    forbidding = {i["id"]: i["site_host"] for i in _open(h)}
    assert sorted(forbidding.values()) == sorted([HOST, HOST, other.host])

    site.terms, site.robots = TERMS_PERMITTED, "User-agent: *\nAllow: /\n# 2026 policy\n"
    site.publish()
    h.web.serve(site.page, page)
    h.searches["annual_report"] = [site.page, site.report]
    h.audit.clear()
    again = _lookup(h)
    assert again["status"] == "complete", again
    assert [i["site_host"] for i in _open(h)] == [other.host]
    closed = [i for i in h.reviews() if i["id"] in forbidding and i["site_host"] == HOST]
    assert len(closed) == 2
    for item in closed:
        assert item["status"] == "decided" and item["verdict"] is None, item
        assert item["decided_by"] == "automated" and item["decided_at"]
        assert item["note"] == ("the site's terms now permit automated access (re-read "
                                f"{NOW.date().isoformat()})")
    events = [e for e in h.audit if e["action"] == "retrieval.site_reviewed"]
    assert sorted(e["entity_id"] for e in events) == sorted(i["id"] for i in closed)
    assert all(e["principal"] is None and e["detail"]["verdict"] is None for e in events)
    assert h.audit[-1]["action"] == "retrieval.lookup_completed"


# ---------------------------------------------------------------- the terms the visited page links
# Round six, fix list T1 and T2. The terms check read the register's
# REMEMBERED terms URL ahead of the link the visited page itself carries, and
# kept the first that answered. A site that moved its terms to a new page that
# forbids robots was read through its old one, which still permitted; a host
# of a group site was read through ANOTHER host's terms, or had another host's
# reading reused for it; and R5-7 then closed a "terms forbid" item on a host
# whose own terms were never read again. Each test below was seen failing
# before the fix.

_GROUP_A = ("Zweihaus Getriebe AG", "HRB 777777")
_GROUP_B = ("Zweihaus Antriebe GmbH", "HRB 787878")


def _group_hosts(h: Harness, *, same_robots: bool = False):
    """Two hosts of one registrable domain, two companies of one group:
    ir.<group>, whose own terms forbid robots, and www.<group>, whose terms
    permit. Their robots.txt differ unless `same_robots`."""
    h.clear("DE")
    ir = h.site("ir.zweihaus-gruppe.example", *_GROUP_A, terms=TERMS_FORBIDDEN,
                robots="User-agent: *\nAllow: /\n" + ("" if same_robots else "# ir\n")).publish()
    www = h.site("www.zweihaus-gruppe.example", *_GROUP_B).publish()
    return ir, www


def _de(h: Harness, entity: tuple[str, str]) -> dict:
    name, regno = entity
    return h.lookup(legal_name=name, country="DE", registration_number=regno,
                    kinds=["annual_report"])


@pytest.mark.parametrize("same_robots", [False, True], ids=["robots differ", "robots alike"])
def test_a_hosts_own_terms_are_read_never_another_hosts_remembered_ones(tmp_path, monkeypatch,
                                                                        same_robots):
    """Round-five t7b. www.<group> is verified for one company; ir.<group> is
    then visited for another. The register's word on the group's domain is
    www's, so ir's visit read www's remembered terms URL first, found it
    permitting and filed ir's report, ir's own forbidding terms never asked
    for; with the two robots.txt alike it did not even read www's terms again,
    it reused www's reading for ir."""
    h = Harness(tmp_path, monkeypatch)
    ir, www = _group_hosts(h, same_robots=same_robots)
    h.searches["annual_report"] = [www.page, www.report]
    assert _de(h, _GROUP_B)["status"] == "complete"
    www_terms = h.web.count(www.terms_url)
    h.searches["annual_report"] = [ir.page, ir.report]
    lookup = _de(h, _GROUP_A)
    assert outcome(lookup, "annual_report")["reason_code"] == "terms_forbidden", lookup
    assert h.web.count(ir.terms_url) == 1 and h.web.count(ir.report) == 0
    assert h.web.count(www.terms_url) == www_terms, "www's terms are not ir's"
    assert h.receipts(lookup["id"]) == []


def test_a_page_that_links_no_terms_is_never_read_through_another_hosts_terms(tmp_path,
                                                                             monkeypatch):
    """The same with ir's page linking no terms at all: www's remembered terms
    URL stood in for them and ir's report was filed. A host's remembered terms
    stand in only for that host's own page; here the terms are unclear."""
    h = Harness(tmp_path, monkeypatch)
    ir, www = _group_hosts(h)
    h.web.serve(ir.page, html_page(f"{_GROUP_A[0]} — Investors",
                                   f"{_GROUP_A[0]} is registered under number {_GROUP_A[1]}.",
                                   links=[(ir.report, "Annual Report 2025")]))
    h.searches["annual_report"] = [www.page, www.report]
    assert _de(h, _GROUP_B)["status"] == "complete"
    www_terms = h.web.count(www.terms_url)
    h.searches["annual_report"] = [ir.page, ir.report]
    lookup = _de(h, _GROUP_A)
    assert outcome(lookup, "annual_report")["reason_code"] == "terms_unclear", lookup
    assert h.web.count(www.terms_url) == www_terms and h.web.count(ir.report) == 0


def _move_terms(h: Harness, site, path: str, terms: str, *, robots_changed: bool = True) -> str:
    """The site moves its terms to `path`, which now says `terms`; the page
    links only the new address, and the old one still answers."""
    moved = f"{site.root}{path}"
    h.web.serve(moved, html_page("Nutzungsbedingungen", terms.format(name=NAME)))
    h.web.serve(site.page, html_page(
        f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
        links=[(site.report, "Annual Report 2025"), (path, "Terms of use")]))
    if robots_changed:
        h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# moved terms\n",
                    content_type="text/plain")
    return moved


@pytest.mark.parametrize("robots_changed", [True, False],
                         ids=["robots.txt changed", "robots.txt unchanged"])
def test_terms_the_page_now_links_are_read_ahead_of_the_ones_remembered(tmp_path, monkeypatch,
                                                                       robots_changed):
    """Round-five t7c. The verified site moves its terms: the page now links
    /legal/nutzungsbedingungen-2026, which forbids robots, and the old address
    still serves the old, permitting text. The register visit read the old
    address first (or, robots.txt unchanged, reused its reading although the
    page no longer links it) and filed the report under terms the page does
    not link. The terms a download rests on are the ones the page links."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    assert _lookup(h)["status"] == "complete"
    reports = h.web.count(site.report)
    moved = _move_terms(h, site, "/legal/nutzungsbedingungen-2026", TERMS_FORBIDDEN,
                        robots_changed=robots_changed)
    lookup = _lookup(h)
    assert lookup["route"] == "register"
    assert outcome(lookup, "annual_report")["reason_code"] == "terms_forbidden", lookup
    assert h.web.count(moved) == 1 and h.web.count(site.report) == reports
    [entry] = h.register()
    assert entry["terms_url"] == moved and entry["terms_verdict"] == "forbidden"


def test_the_pages_own_terms_link_failing_is_unclear_whatever_is_remembered(tmp_path,
                                                                           monkeypatch):
    """G3 stands for the page's own link: the terms it links answer 500, so
    they are unclear, and the old address remembered from the last visit,
    which still permits, is never read in their place."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    assert _lookup(h)["status"] == "complete"
    old_terms, reports = h.web.count(site.terms_url), h.web.count(site.report)
    moved = _move_terms(h, site, "/legal/website-terms", TERMS_PERMITTED)
    h.web.serve(moved, "upstream error", status=500, content_type="text/plain")
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "terms_unclear", lookup
    assert h.web.count(moved) == 1 and h.web.count(site.report) == reports
    assert h.web.count(site.terms_url) == old_terms


def test_a_remembered_terms_page_still_answering_is_read_too_and_the_stricter_stands(
        tmp_path, monkeypatch):
    """Both exist and differ: the page links new terms that permit, and the old
    address still answers with terms that now forbid robots. Both are read and
    the stricter reading stands. The old code read only the remembered one."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    assert _lookup(h)["status"] == "complete"
    reports = h.web.count(site.report)
    moved = _move_terms(h, site, "/legal/website-terms", TERMS_PERMITTED)
    h.web.serve(site.terms_url, html_page("Terms", TERMS_FORBIDDEN.format(name=NAME)))
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["reason_code"] == "terms_forbidden", lookup
    assert h.web.count(moved) == 1 and h.web.count(site.report) == reports
    [item] = _open(h)
    assert item["terms_url"] == site.terms_url
    assert moved in item["reason"], item["reason"]


def test_a_remembered_terms_page_stands_in_only_when_the_page_links_none(tmp_path, monkeypatch):
    """The control: the page no longer links any terms, and the address this
    host's terms were last read at still answers. It is read as the terms."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    assert _lookup(h)["status"] == "complete"
    h.web.serve(site.page, html_page(f"{NAME} — Investors",
                                     f"{NAME} is registered under number {REGNO}.",
                                     links=[(site.report, "Annual Report 2025")]))
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# v2\n",
                content_type="text/plain")
    terms = h.web.count(site.terms_url)
    lookup = _lookup(h)
    assert lookup["status"] == "complete", lookup
    assert h.web.count(site.terms_url) == terms + 1
    [receipt] = h.receipts(lookup["id"])
    assert receipt["terms_url"] == site.terms_url


def test_a_permitting_reading_closes_only_the_items_resting_on_the_terms_it_reread(
        tmp_path, monkeypatch):
    """Round-five t5 and c5. ir.<group>'s own terms forbid robots and its item
    is open. A lookup for another company on www.<group> reads www's terms,
    which permit, and R5-7 closed ir's item, "the site's terms now permit",
    although ir's terms were never read again; the next visit to ir then read
    www's terms in place of its own and filed ir's report. An item closes only
    when the URL just re-read is its own evidence's terms URL and now permits."""
    h = Harness(tmp_path, monkeypatch)
    ir, www = _group_hosts(h)
    h.searches["annual_report"] = [ir.page, ir.report]
    assert outcome(_de(h, _GROUP_A), "annual_report")["reason_code"] == "terms_forbidden"
    [item] = _open(h)
    assert item["terms_url"] == ir.terms_url
    h.searches["annual_report"] = [www.page, www.report]
    h.audit.clear()
    assert _de(h, _GROUP_B)["status"] == "complete"
    assert [i["id"] for i in _open(h)] == [item["id"]], "ir's terms were not re-read"
    assert not [e for e in h.audit if e["action"] == "retrieval.site_reviewed"]
    h.searches["annual_report"] = [ir.page, ir.report]
    again = _de(h, _GROUP_A)
    assert outcome(again, "annual_report")["reason_code"] == "terms_forbidden", again
    assert h.web.count(ir.report) == 0


# ---------------------------------------------------------------- another company's "no"
# Round six, fix list T6. R5-5 let another entity's reading of a site's
# prohibition settle check 1 without asking for the page, and then ENDED the
# kind there: a different company whose search listed that site before its own
# never had its own site asked, and its analyst was told another company's
# site's terms forbid robots as if they were its own. The site is skipped.

def _forbidding_site_of_another_company(h: Harness):
    h.clear("DE")
    x = h.site("www.verbotsfeld-holding.example", "Verbotsfeld Holding AG", "HRB 727272",
               terms=TERMS_FORBIDDEN).publish()
    h.searches["annual_report"] = [x.page, x.report]
    first = h.lookup(legal_name="Verbotsfeld Holding AG", country="DE",
                     registration_number="HRB 727272", kinds=["annual_report"])
    assert outcome(first, "annual_report")["reason_code"] == "terms_forbidden"
    return x


def test_another_companys_forbidding_site_is_skipped_and_the_next_candidate_tried(
        tmp_path, monkeypatch):
    """Round-five t3: the next candidate, this company's own site, is asked
    and its report filed; the other company's site is sent robots.txt alone,
    and no item is opened for this company about a site that is not its own."""
    h = Harness(tmp_path, monkeypatch)
    x = _forbidding_site_of_another_company(h)
    y = h.site("www.eigenseite-ventile.example", "Eigenseite Ventile GmbH", "HRB 737373").publish()
    h.searches["annual_report"] = [x.page, y.page, y.report]
    before = len(h.web.sent)
    lookup = h.lookup(legal_name="Eigenseite Ventile GmbH", country="DE",
                      registration_number="HRB 737373", kinds=["annual_report"])
    assert lookup["status"] == "complete", lookup
    assert h.web.count(y.report) == 1
    assert _sent_to(h, before, x.host) == [f"{x.root}/robots.txt"]
    assert h.reviews(lookup["id"]) == []


def test_with_no_other_candidate_the_fallback_names_this_entitys_outcome(tmp_path, monkeypatch):
    """Only the other company's site was found: the kind falls back, and the
    reason says no site could be used and why, not that this entity's terms
    forbid robots; the fallback names no site as this entity's own."""
    h = Harness(tmp_path, monkeypatch)
    x = _forbidding_site_of_another_company(h)
    before = len(h.web.sent)
    lookup = h.lookup(legal_name="Eigenseite Ventile GmbH", country="DE",
                      registration_number="HRB 737373", kinds=["annual_report"])
    result = outcome(lookup, "annual_report")
    assert lookup["status"] == "fallback", lookup
    assert result["reason_code"] == "no_candidate", result
    assert x.host in result["reason"] and "another entity" in result["reason"], result
    assert _sent_to(h, before, x.host) == [f"{x.root}/robots.txt"]
    assert h.reviews(lookup["id"]) == []
    [fallback] = h.fallbacks(lookup["id"])
    assert fallback["site_url"] is None


# ---------------------------------------------------------------- an investor page named like a download
# Round six, fix list T3 to T5. R5-2 asked for every download-shaped address
# as a document, and dropped it as the page the proof is read on and as a
# listing: an investor page at /investors/downloads/ was never read as the
# page, or was fetched strictly and its alert signup's captcha stopped the
# entity. It is now a LISTING: read like a page, except that a captcha widget
# on it is a form only when the page links a document file. Each test below
# was seen failing before the fix.

_DOWNLOAD_NAMED = ["/investors/files-and-reports/", "/investor-relations/downloads/",
                   "/investitori/download/", "/accionistas/descargas/"]


@pytest.mark.parametrize("path", _DOWNLOAD_NAMED)
def test_an_investor_page_named_like_a_download_section_is_read_as_the_page(tmp_path,
                                                                           monkeypatch, path):
    """Round-five t1: the search returns the company's investor page, named
    like a download section, and its report. The page was dropped as the
    proof page, the proof read on the site root (a 404 here), and the kind fell
    back; the page is read as the listing it is, and the report filed."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    ir = f"{site.root}{path}"
    h.web.serve(ir, _long_page(f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
                               links=[(site.report, "Annual Report 2025"),
                                      ("/legal/terms-of-use", "Terms of use")]))
    h.searches["annual_report"] = [ir, site.report]
    lookup = _lookup(h)
    assert lookup["status"] == "complete", lookup
    assert h.web.count(ir) == 1 and h.web.count(site.report) == 1
    assert h.web.count(f"{site.root}/") == 0
    [receipt] = h.receipts(lookup["id"])
    assert receipt["source_url"] == site.report and receipt["outcome"] == "filed"


def test_a_download_named_investor_page_with_a_signup_captcha_stops_nothing(tmp_path,
                                                                           monkeypatch):
    """Round-five t1b and t1c. The home page proves the entity; the investor
    page at /investors/files-and-reports/ carries the e-mail-alert reCAPTCHA
    B2 exempts. Fetched as a document, the captcha was a human check: the
    entity stopped and the barrier memory kept the site off. Read as a
    listing that links its reports, it is a page; and so it is again on the
    register visit, where the verified page is asked for once more."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    ir = f"{site.root}/investors/files-and-reports/"
    h.web.serve(f"{site.root}/", html_page(NAME, f"{NAME}, registered under number {REGNO}.",
                                           links=[(ir, "Investors"),
                                                  ("/legal/terms-of-use", "Terms of use")]))
    h.web.serve(ir, _long_page(f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
                               links=[(site.report, "Annual Report 2025"),
                                      ("/legal/terms-of-use", "Terms of use")]))
    h.searches["annual_report"] = [ir, site.report]
    first = _lookup(h)
    assert first["status"] == "complete", first
    assert _open(h) == []
    second = _lookup(h)
    assert second["route"] == "register" and second["status"] == "complete", second
    assert _open(h) == []


def test_a_register_entry_verified_on_a_download_named_page_is_still_read(tmp_path,
                                                                         monkeypatch):
    """Round-five t1c: an entity verified, as round four verified it, on
    /investors/downloads/, whose page carries the alert signup's captcha. The
    register visit turned the page request into a document request, the
    captcha was a human check, and the site was kept off."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    assert _lookup(h)["status"] == "complete"
    saved = f"{site.root}/investors/downloads/"
    h.web.serve(saved, _long_page(f"{NAME} — Investors",
                                  f"{NAME} is registered under number {REGNO}.",
                                  links=[(site.report, "Annual Report 2025"),
                                         ("/legal/terms-of-use", "Terms of use")]))
    with h.sessions() as db:
        entry = db.query(RegisterEntry).one()
        entry.site_url, entry.pages, entry.documents = saved, {}, {}
        db.commit()
    lookup = _lookup(h)
    assert lookup["route"] == "register" and lookup["status"] == "complete", lookup
    assert h.web.count(saved) == 1 and _open(h) == []


def test_a_download_named_investor_page_gets_no_receipt_as_a_document(tmp_path, monkeypatch):
    """Round-five t1d: with no captcha on it, the investor page at
    /investors/downloads/ was downloaded as a "document", rendered, not
    confirmed, and given a receipt "unconfirmed". It is the page."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    ir = f"{site.root}/investors/downloads/"
    h.web.serve(f"{site.root}/", html_page(NAME, f"{NAME}, registered under number {REGNO}.",
                                           links=[(ir, "Investors"),
                                                  ("/legal/terms-of-use", "Terms of use")]))
    h.web.serve(ir, html_page(f"{NAME} — Investors", f"{NAME} is registered under number {REGNO}.",
                              links=[(site.report, "Annual Report 2025"),
                                     ("/legal/terms-of-use", "Terms of use")]))
    h.searches["annual_report"] = [ir, site.report]
    lookup = _lookup(h)
    assert lookup["status"] == "complete", lookup
    receipts = h.receipts(lookup["id"])
    assert [(r["outcome"], r["source_url"]) for r in receipts] == [("filed", site.report)]
    assert h.web.count(ir) == 1


def test_a_download_named_listing_among_the_reports_is_read_as_a_listing(tmp_path, monkeypatch):
    """The search returns the investor page, a download-named listing beside
    it and the report. The listing was the first "document" tried, fetched
    strictly, and its alert signup's captcha stopped the entity."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    listing = f"{site.root}/investors/downloads/"
    h.web.serve(listing, _long_page("Downloads", "Reports and presentations.",
                                    links=[(site.report, "Annual Report 2025")]))
    h.searches["annual_report"] = [site.page, listing, site.report]
    lookup = _lookup(h)
    assert lookup["status"] == "complete", lookup
    assert h.web.count(listing) == 1 and h.web.count(site.report) == 1
    assert _open(h) == [] and len(h.receipts(lookup["id"])) == 1


def test_an_extensionless_download_address_that_hands_out_the_file_is_still_filed(tmp_path,
                                                                                 monkeypatch):
    """Must hold beside the tests above (R5-2's gain): an address with no
    extension that hands out the report itself — /GetFile.aspx?id=4711 — is
    read as a listing and answers with the file, which is the document."""
    from tests.retrieval_harness import annual_report_pdf as pdf
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    getfile = f"{site.root}/GetFile.aspx?id=4711"
    h.web.serve(getfile, pdf(NAME, REGNO), content_type="application/pdf")
    h.web.serve(site.page, html_page(f"{NAME} — Investors",
                                     f"{NAME} is registered under number {REGNO}.",
                                     links=[("/legal/terms-of-use", "Terms of use")]))
    h.searches["annual_report"] = [site.page, getfile]
    lookup = _lookup(h)
    assert lookup["status"] == "complete", lookup
    assert h.web.count(getfile) == 1
    [receipt] = h.receipts(lookup["id"])
    assert receipt["outcome"] == "filed" and receipt["source_url"] == getfile


def test_a_download_address_that_is_the_only_page_and_hands_out_a_file_proves_on_the_root(
        tmp_path, monkeypatch):
    """The only candidate without an extension hands out the file itself: it
    is no page to read the proof on, so the proof is read on the site's root.

    And the copy filed is the one asked for AFTER the four checks. The first
    request reached the file before its site's terms had been read; this test
    once pinned that its bytes were kept and filed, which is the closing
    review's N2 (round six) - a report downloaded from a site before its terms
    were asked for, including a site whose terms forbid it. That first answer
    is now withheld: its body is not read."""
    from tests.retrieval_harness import annual_report_pdf as pdf
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    getfile = f"{site.root}/static-files/0a1b2c3d"
    terms = f"{site.root}/legal/terms-of-use"
    h.web.serve(getfile, pdf(NAME, REGNO), content_type="application/pdf")
    h.web.serve(f"{site.root}/", html_page(NAME, f"{NAME}, registered under number {REGNO}.",
                                           links=[("/legal/terms-of-use", "Terms of use")]))
    h.searches["annual_report"] = [getfile]
    lookup = _lookup(h)
    assert lookup["status"] == "complete", lookup
    assert h.web.count(getfile) == 2 and h.web.count(f"{site.root}/") == 1
    sent = [str(r.url) for r in h.web.sent]
    first, last = sent.index(getfile), len(sent) - 1 - sent[::-1].index(getfile)
    assert first < sent.index(terms) < last, sent
    [receipt] = h.receipts(lookup["id"])
    assert receipt["outcome"] == "filed" and receipt["source_url"] == getfile
    assert _open(h) == []


def test_a_file_reached_before_the_checks_is_not_downloaded_from_a_site_that_forbids(
        tmp_path, monkeypatch):
    """N2, the defect itself. The search offers only /static-files/<id>, which
    hands out the report; the root proves the entity, and its terms forbid
    robots. The report must not be obtained: the one request that reached it
    before the terms were read is withheld, and after the terms said no
    nothing asks for it again."""
    from tests.retrieval_harness import annual_report_pdf as pdf
    from cam.services.retrieval import fetcher as F
    seen: list[F.Fetched] = []
    real_get = F.PoliteFetcher.get

    def spy(self, url, **kw):
        got = real_get(self, url, **kw)
        seen.append(got)
        return got

    monkeypatch.setattr(F.PoliteFetcher, "get", spy)
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    getfile = f"{site.root}/static-files/0a1b2c3d"
    h.web.serve(getfile, pdf(NAME, REGNO), content_type="application/pdf")
    h.web.serve(f"{site.root}/", html_page(NAME, f"{NAME}, registered under number {REGNO}.",
                                           links=[("/legal/terms-of-use", "Terms of use")]))
    h.web.serve(f"{site.root}/legal/terms-of-use",
                html_page("Terms", "You may not use robots, spiders, scrapers or any other "
                                   "automated means to access this website for any purpose."))
    h.searches["annual_report"] = [getfile]
    lookup = _lookup(h)
    assert lookup["outcomes"][0]["reason_code"] == "terms_forbidden", lookup
    assert h.web.count(getfile) == 1
    [answer] = [f for f in seen if f.url == getfile]
    assert answer.withheld and answer.content == b""
    assert h.receipts(lookup["id"]) == []


def test_the_download_heuristics_comment_claims_only_what_the_engine_does():
    """Fix list T5. The comment above the download words said a page taken
    for a download was never followed for links and cost "never a request the
    extension rule would not have sent". Neither held: R5-2 read the site root
    in the dropped page's place, and a listing's links are now followed. It
    says what the heuristic does, and what it costs."""
    import inspect
    source = inspect.getsource(E)
    comment = source[source.index("# DOWNLOAD-SHAPED ADDRESSES"):source.index("_DOWNLOAD_WORDS =")]
    assert "never a request the extension rule would not have sent" not in comment
    assert '"listing"' in comment and "root" in comment


# ---------------------------------------------------------------- a barrier record that fits its column
def test_a_barrier_met_at_a_url_longer_than_its_column_is_still_kept(tmp_path, monkeypatch):
    """Fix list T7. BarrierRecord.url is VARCHAR(2048). SQLite never enforces
    a length, so this database is made to, as PostgreSQL does: a barrier met
    at a 3,000-character URL — the investor page redirected to a challenge
    path with a long return query — failed the record's write, and the next
    lookup asked the site again while its item was open. The URL is cut to the
    column, its host and the start of its path kept."""
    from sqlalchemy import event

    from cam.services.retrieval.models import BarrierRecord

    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    long_url = f"{site.root}/challenge/{'x' * 3000}"
    h.web.serve(site.page, "", status=302, headers={"location": long_url})
    h.web.serve(long_url, "slow down", status=429)

    def as_postgresql_does(_mapper, _connection, target):
        for column in BarrierRecord.__table__.columns:
            limit = getattr(column.type, "length", None)
            value = getattr(target, column.key)
            if limit and isinstance(value, str) and len(value) > limit:
                raise ValueError(f"value too long for type character varying({limit})")
    event.listen(BarrierRecord, "before_insert", as_postgresql_does)
    try:
        first = _lookup(h)
        assert first["status"] == "blocked", first
        records = h.rows(BarrierRecord)
        assert len(records) == 1, first["notes"]
        record = records[0]
        assert len(record["url"]) <= 2048
        assert record["url"].startswith(f"{site.root}/challenge/xxx")
        before = len(h.web.sent)
        second = _lookup(h)
        assert second["status"] == "blocked" and _sent_to(h, before) == [], second
    finally:
        event.remove(BarrierRecord, "before_insert", as_postgresql_does)


# ---------------------------------------------------------------- closing review, round six
# N3-N7, each pinned the right way round (the reviewer's probes asserted the
# defect). Each was seen failing on the code before its fix.

def _de_named(h: Harness, name: str, regno: str, **kw) -> dict:
    return h.lookup(legal_name=name, country="DE", registration_number=regno,
                    kinds=["annual_report"], **kw)


def _moved_terms(h: Harness, *, old_status: int | None = None,
                 old_robots_shut: bool = False):
    """Verified under /legal/terms-of-use; the page then links new terms that
    permit, the old address answers `old_status` (or robots.txt shuts it), and
    robots.txt changes, so §8 re-reads the terms."""
    site = _site(h)
    assert _lookup(h)["status"] == "complete"
    new_terms = f"{site.root}/legal/nutzungsbedingungen-2026"
    h.web.serve(new_terms, html_page("Terms of use", TERMS_PERMITTED.format(name=NAME)))
    h.web.serve(site.page, html_page(f"{NAME} — Investors",
                                     f"{NAME} is registered under number {REGNO}.",
                                     links=[(site.report, "Annual Report 2025"),
                                            ("/legal/nutzungsbedingungen-2026", "Terms of use")]))
    robots = "User-agent: *\nAllow: /\n# moved terms\n"
    if old_robots_shut:
        robots = "User-agent: *\nDisallow: /legal/terms-of-use\nAllow: /\n"
    if old_status is not None:
        h.web.serve(site.terms_url, "unavailable", status=old_status)
    h.web.serve(f"{site.root}/robots.txt", robots, content_type="text/plain")
    return site


@pytest.mark.parametrize("old", [500, 503, "robots shut"], ids=["500", "503", "robots shut"])
def test_terms_last_read_that_fail_without_being_gone_leave_the_terms_unclear(
        tmp_path, monkeypatch, old):
    """N4. The page now links new terms that permit; the terms the entity was
    verified under answer 5xx, or robots.txt now shuts them. That is not
    "gone": they may still be in force, and stricter. Counted as stale, the
    new page alone stood and the report was filed."""
    h = Harness(tmp_path, monkeypatch)
    site = _moved_terms(h, old_status=old if isinstance(old, int) else None,
                        old_robots_shut=old == "robots shut")
    second = _lookup(h)
    assert outcome(second, "annual_report")["reason_code"] == "terms_unclear", second
    assert h.web.count(site.report) == 1


def test_terms_last_read_that_are_gone_are_stale_and_the_new_terms_stand(tmp_path, monkeypatch):
    """Must keep holding: 404 means the site took those terms down."""
    h = Harness(tmp_path, monkeypatch)
    site = _moved_terms(h, old_status=404)
    assert _lookup(h)["status"] == "complete"
    assert h.web.count(site.report) == 2


def test_www_and_the_bare_domain_share_the_terms_last_read(tmp_path, monkeypatch):
    """N7. Entity A verified on zweig-ag.example; entity B of the group is
    found on www.zweig-ag.example, whose page links no terms. One site, one
    host for this purpose: A's terms stand for B."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    a = h.site("zweig-ag.example", "Zweig Holding AG", "HRB 901901").publish()
    h.searches["annual_report"] = [a.page, a.report]
    assert _de_named(h, "Zweig Holding AG", "HRB 901901")["status"] == "complete"
    b_name, b_regno = "Zweig Service GmbH", "HRB 902902"
    report = "https://www.zweig-ag.example/investors/service-annual-report-2025.pdf"
    b = h.site("www.zweig-ag.example", b_name, b_regno)
    b.publish(report_url=report)
    h.web.serve(b.page, html_page(f"{b_name} — Investors",
                                  f"{b_name} is registered under number {b_regno}.",
                                  links=[("/investors/service-annual-report-2025.pdf",
                                          "Annual Report 2025")]))
    h.web.serve(report, annual_report_pdf(b_name, b_regno), content_type="application/pdf")
    h.searches["annual_report"] = [b.page]
    second = _de_named(h, b_name, b_regno)
    assert second["status"] == "complete", outcome(second, "annual_report")


def test_an_item_closes_when_its_site_took_the_forbidding_terms_down(tmp_path, monkeypatch):
    """N6. The terms at /legal/terms-of-use forbid robots on the first visit,
    so the site is never verified and has no register entry. The site then
    publishes permitting terms at a new address, links them, and drops the old
    page (404). The old address, held only by the item, is read beside the new
    one: gone, so stale, and the item closes."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_FORBIDDEN)
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_forbidden"
    [item] = _open(h)
    h.web.serve(f"{site.root}/legal/terms-2026",
                html_page("Terms of use", TERMS_PERMITTED.format(name=NAME)))
    h.web.serve(site.terms_url, "gone", status=404)
    h.web.serve(site.page, html_page(f"{NAME} — Investors",
                                     f"{NAME} is registered under number {REGNO}.",
                                     links=[(site.report, "Annual Report 2025"),
                                            ("/legal/terms-2026", "Terms of use")]))
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# 2026\n",
                content_type="text/plain")
    assert _lookup(h)["status"] == "complete"
    with h.sessions() as db:
        row = db.get(ReviewItem, item["id"])
        assert row.status == "decided" and "now permit" in (row.note or "")


def test_an_old_forbidding_terms_page_still_answering_beside_new_terms_stops_the_entity(
        tmp_path, monkeypatch):
    """The other half of N6's reading: the site moved to permitting terms but
    left the forbidding page up. Read beside the new one, the stricter stands."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h, terms=TERMS_FORBIDDEN)
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_forbidden"
    h.web.serve(f"{site.root}/legal/terms-2026",
                html_page("Terms of use", TERMS_PERMITTED.format(name=NAME)))
    h.web.serve(site.page, html_page(f"{NAME} — Investors",
                                     f"{NAME} is registered under number {REGNO}.",
                                     links=[(site.report, "Annual Report 2025"),
                                            ("/legal/terms-2026", "Terms of use")]))
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# 2026\n",
                content_type="text/plain")
    second = _lookup(h)
    assert outcome(second, "annual_report")["reason_code"] == "terms_forbidden", second
    assert h.web.count(site.report) == 0


def test_the_same_entity_under_other_keys_still_ends_on_its_own_sites_no(tmp_path, monkeypatch):
    """N3. Looked up first with its LEI (item keyed on the LEI), then without
    it while GLEIF is down: the item shares the registration number, so it is
    this entity's own site's "no", and the kind ends there. Taken for another
    company's, the site was skipped and a second site's copy filed."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    name, regno = "Verbotsfeld Holding AG", "HRB 727272"
    lei = make_lei("VERBOTSFELD")
    h.add_gleif(lei, name, "DE", regno)
    x = h.site("www.verbotsfeld-holding.example", name, regno, terms=TERMS_FORBIDDEN).publish()
    y = h.site("www.verbotsfeld-marken.example", name, regno).publish()
    h.searches["annual_report"] = [x.page, x.report, y.page, y.report]
    first = _de_named(h, name, regno, lei=lei)
    assert outcome(first, "annual_report")["reason_code"] == "terms_forbidden"
    h.web.handle("https://api.gleif.org/api/v1/lei-records",
                 lambda r: httpx.Response(500, text="down"))
    second = _de_named(h, name, regno)
    assert outcome(second, "annual_report")["reason_code"] == "terms_forbidden", second
    assert h.web.count(y.report) == 0


def test_an_item_stays_open_while_the_standing_reading_is_unclear(tmp_path, monkeypatch):
    """N5. The old terms page permits again, but the page now links new terms
    that are unclear; the stricter, unclear, stands. Only the reading that
    stood may close an item: the old page's overruled "permitted" closed it."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    assert _lookup(h)["status"] == "complete"
    h.web.serve(site.terms_url, html_page("Terms of use", TERMS_FORBIDDEN.format(name=NAME)))
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# v2\n",
                content_type="text/plain")
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_forbidden"
    [item] = _open(h)
    h.web.serve(site.terms_url, html_page("Terms of use", TERMS_PERMITTED.format(name=NAME)))
    h.web.serve(f"{site.root}/legal/nutzungsbedingungen",
                html_page("Nutzungsbedingungen", TERMS_SOFT_UNCLEAR.format(name=NAME)))
    h.web.serve(site.page, html_page(f"{NAME} — Investors",
                                     f"{NAME} is registered under number {REGNO}.",
                                     links=[(site.report, "Annual Report 2025"),
                                            ("/legal/nutzungsbedingungen", "Nutzungsbedingungen")]))
    h.web.serve(f"{site.root}/robots.txt", "User-agent: *\nAllow: /\n# v3\n",
                content_type="text/plain")
    assert outcome(_lookup(h), "annual_report")["reason_code"] == "terms_unclear"
    with h.sessions() as db:
        assert db.get(ReviewItem, item["id"]).status == "open"
