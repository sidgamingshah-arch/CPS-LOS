"""A first-class search vendor behind the connector, and what it must not leak.

The connector framework has always POSTed to a URL the bank configures. That is
right for a bank with a curated intelligence feed — a licensed adverse-media
service, an internal research desk — and it is a wall for one without: the
declared per-section queries (ADR-0025) had nowhere to go until somebody built
an adapter. So `connector_<kind>_provider` selects the backend, `endpoint` stays
the default so no existing deployment changes, and `serpapi` calls the vendor.

What is pinned here:

  * the request carries the SECTION's question, capped, windowed to the declared
    recency EXACTLY rather than rounded to a vendor bucket;
  * both result shapes are read — news and organic are different keys;
  * the key comes from a named env var, reaches nothing but the vendor, and
    appears in no log line, no response and no document (NFR-06);
  * every failure is fail-open, and the two kinds of nothing stay distinct: a
    search that RAN and matched nothing is `[]`, a connector that could not
    search at all gets the stand-in that says so;
  * the vendor never receives a platform credential or a correlation id.

See docs/adr/0027-a-search-vendor-is-one-provider-among-two.md.
"""
from __future__ import annotations

import logging

import httpx
import pytest

from cam.services.orchestration import resolver, worker

KEY_ENV = "CAM_TEST_SERPAPI_KEY"
SECRET = "sk-serp-do-not-leak-4821"

# The REAL client, captured once at import. Captured inside the patch helper it
# silently breaks the SECOND patch in any one test: `resolver.httpx` is the httpx
# module itself, so the first patch replaces `httpx.Client` globally and the
# second then wraps the first — quietly reusing the FIRST handler and reporting
# its answer for every request after it.
_REAL_CLIENT = httpx.Client


def _transport(monkeypatch, handler):
    monkeypatch.setattr(resolver.httpx, "Client",
                        lambda *a, **k: _REAL_CLIENT(transport=httpx.MockTransport(handler)))

ORGANIC = {"organic_results": [
    {"position": 1, "title": "UAE steel demand to grow 6% in 2026",
     "link": "https://www.gulfnews.com/business/steel-2026",
     "snippet": "Construction activity is expected to lift regional steel demand.",
     "date": "2026-01-14"},
    {"position": 2, "title": "Rebar prices ease",
     "link": "https://tradingdesk.example.com/rebar",
     "snippet": "Prices fell 4% quarter on quarter.", "source": "Trading Desk"},
]}
NEWS = {"news_results": [
    {"position": 1, "title": "Acme Steel faces regulatory review",
     "link": "https://www.reuters.com/x", "source": "Reuters", "date": "2 days ago",
     "snippet": "The regulator opened a review of the group's disclosures."},
]}


@pytest.fixture
def serpapi(monkeypatch):
    """The search connector pointed at the vendor, with a key in the environment,
    and every request captured instead of sent."""
    monkeypatch.setattr(resolver.settings, "connector_search_provider", "serpapi")
    monkeypatch.setattr(resolver.settings, "connector_news_provider", "serpapi")
    monkeypatch.setattr(resolver.settings, "connector_serpapi_key_env", KEY_ENV)
    monkeypatch.setattr(resolver.settings, "connector_serpapi_country", "")
    monkeypatch.setattr(resolver.settings, "connector_serpapi_language", "")
    monkeypatch.setenv(KEY_ENV, SECRET)

    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        body = NEWS if request.url.params.get("tbm") == "nws" else ORGANIC
        return httpx.Response(200, json=body)

    _transport(monkeypatch, handler)
    return seen


# --------------------------------------------------------------- the request
class TestTheRequestAsksWhatTheSectionAsked:
    def test_the_section_s_own_query_is_what_is_searched(self, serpapi):
        resolver.fetch_connector_context(
            "search", "Acme Steel Ltd", "Steel",
            query="Steel demand outlook AE", max_items=3)
        (request,) = serpapi
        assert request.url.params["q"] == "Steel demand outlook AE"
        # ...and the borrower is NOT silently appended: the query is a governed
        # value on an approved prompt master, and a platform that edits it is
        # searching for something nobody approved
        assert "Acme" not in request.url.params["q"]

    def test_a_section_that_declared_nothing_gets_the_borrower_industry_screen(
            self, serpapi):
        """The run-level default, unchanged — a vendor needs some query string
        where an endpoint adapter was handed the fields separately."""
        resolver.fetch_connector_context("search", "Acme Steel Ltd", "Steel")
        (request,) = serpapi
        assert request.url.params["q"] == "Acme Steel Ltd Steel"

    def test_the_item_cap_is_passed_to_the_vendor_not_only_applied_after(
            self, serpapi):
        """A cap enforced only on the way back pays for results it discards."""
        resolver.fetch_connector_context("search", "Acme", "Steel",
                                         query="q", max_items=3)
        assert serpapi[0].url.params["num"] == "3"

    def test_news_and_web_are_different_requests_off_the_same_engine(self, serpapi):
        resolver.fetch_connector_context("news", "Acme", "Steel", query="Acme adverse")
        resolver.fetch_connector_context("search", "Acme", "Steel", query="Steel outlook")
        news, web = serpapi
        assert news.url.params["tbm"] == "nws"
        assert "tbm" not in web.url.params

    def test_the_declared_recency_is_honoured_exactly_not_bucketed(self, serpapi):
        """`qdr:d|w|m|y` buckets are wrong in both directions, and the 730-day
        case is the one that matters: it falls off the end of `qdr:y` and would
        get NO filter — silently widening a two-year question to all of recorded
        time, on a memo that discloses the window as two years."""
        resolver.fetch_connector_context("search", "Acme", "Steel",
                                         query="q", recency_days=730)
        window = serpapi[0].url.params["tbs"]
        assert window.startswith("cdr:1,cd_min:")
        since = resolver.utcnow() - resolver.timedelta(days=730)
        assert window.endswith(f"{since.month}/{since.day}/{since.year}")

    def test_no_window_is_sent_when_the_section_declared_none(self, serpapi):
        resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert "tbs" not in serpapi[0].url.params

    def test_the_locale_is_sent_only_when_configured(self, monkeypatch, serpapi):
        """A UAE exposure screened on google.com and one screened on google.ae do
        not return the same page. Empty stays absent rather than being sent as an
        empty string, which some engines read as a filter."""
        resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert "gl" not in serpapi[0].url.params and "hl" not in serpapi[0].url.params

        monkeypatch.setattr(resolver.settings, "connector_serpapi_country", "ae")
        monkeypatch.setattr(resolver.settings, "connector_serpapi_language", "en")
        resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert serpapi[1].url.params["gl"] == "ae"
        assert serpapi[1].url.params["hl"] == "en"


# --------------------------------------------------------------- the response
class TestBothResultShapesAreRead:
    def test_organic_results_become_grounding_documents(self, serpapi):
        docs = resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert [d["doctype_code"] for d in docs] == ["external_web", "external_web"]
        # title AND snippet: a snippet alone is a fragment mid-sentence
        assert docs[0]["text"] == ("UAE steel demand to grow 6% in 2026. Construction "
                                   "activity is expected to lift regional steel demand.")

    def test_news_results_become_grounding_documents(self, serpapi):
        docs = resolver.fetch_connector_context("news", "Acme", "Steel", query="q")
        assert [d["doctype_code"] for d in docs] == ["external_news"]
        assert docs[0]["label"] == "NEWS:Reuters 2 days ago"

    def test_the_publisher_names_the_document_and_the_url_does_not(self, serpapi):
        """The label reaches the memo's disclosure trailer. A credit committee's
        annexure listing raw URLs is worse to read and no more verifiable than
        the publisher's name — and an organic result carries no `source`, so the
        host is the honest answer for those."""
        docs = resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert docs[0]["label"] == "SEARCH:gulfnews.com 2026-01-14"   # from the host
        assert docs[1]["label"] == "SEARCH:Trading Desk"              # stated source
        for doc in docs:
            assert "http" not in doc["label"]

    def test_a_result_with_neither_title_nor_snippet_is_dropped(self, monkeypatch):
        """An empty hit contributes a document with no content, which the
        disclosure trailer then lists as intelligence consulted."""
        assert resolver._serpapi_items_from(
            "search", {"organic_results": [{"position": 1, "link": "https://x.example"},
                                           {"title": "Real", "snippet": "text"}]}) == [
            {"title": "Real", "source": "web", "date": "", "text": "Real. text"}]


# --------------------------------------------------------------- fail-open
class TestEveryFailureDisclosesRatherThanShrinking:
    """Fail-open, and NOT fail-silent. The distinction is the whole point.

    `[]` is what a screen that ran and found nothing adverse returns — a real
    finding, and a good one. Returning `[]` for a refused request, a timeout or
    an exhausted plan made an outage indistinguishable from a clean screen: no
    findings, no gap, and nothing in the memo's trailer saying the screen is
    outstanding. On a real search plan a rate limit is a Tuesday, so the memo
    would quietly assert a clearance nobody obtained.

    So every one of these produces the stand-in that SAYS no search was
    performed, which is what the trailer reads to disclose it.
    """

    def _failing(self, monkeypatch, handler):
        monkeypatch.setattr(resolver.settings, "connector_search_provider", "serpapi")
        monkeypatch.setattr(resolver.settings, "connector_serpapi_key_env", KEY_ENV)
        monkeypatch.setenv(KEY_ENV, SECRET)
        _transport(monkeypatch, handler)
        return resolver.fetch_connector_context("search", "Acme", "Steel", query="q")

    def _is_disclosure(self, docs):
        assert len(docs) == 1, docs
        assert resolver.NOT_PERFORMED in docs[0]["label"]   # the trailer's marker
        assert "NO PUBLIC-SOURCE SEARCH WAS PERFORMED" in docs[0]["text"]
        assert resolver.SEARCH_FAILED in docs[0]["text"]

    def test_an_unreachable_vendor_discloses(self, monkeypatch):
        def down(request):
            raise httpx.ConnectError("serpapi down")

        self._is_disclosure(self._failing(monkeypatch, down))

    def test_a_rejected_request_discloses(self, monkeypatch):
        self._is_disclosure(self._failing(monkeypatch,
                                          lambda r: httpx.Response(401, json={})))

    def test_an_exhausted_plan_reported_as_200_discloses(self, monkeypatch):
        """SerpAPI reports a bad query or a spent plan as 200 with an `error` key
        and no results. Read as a result set it is zero hits — which is exactly
        the clean screen that must never be inferred from a billing failure."""
        spent = {"error": "Your account has run out of searches."}
        self._is_disclosure(self._failing(monkeypatch,
                                          lambda r: httpx.Response(200, json=spent)))

    def test_a_body_that_is_not_json_discloses(self, monkeypatch):
        self._is_disclosure(self._failing(
            monkeypatch, lambda r: httpx.Response(200, text="<html>nope</html>")))

    def test_each_way_of_failing_is_logged_as_the_thing_it_is(self, monkeypatch,
                                                              caplog):
        """All of them disclose identically to the reader, and an operator has to
        fix them differently: a 401 is a credential, a connect error is a network,
        an HTML body is a proxy or a wrong URL. The status is named; the URL never
        is, because the URL carries the key."""
        cases = [(lambda r: httpx.Response(401, json={}), "returned 401", "unreachable"),
                 (lambda r: (_ for _ in ()).throw(httpx.ConnectError("down")),
                  "unreachable", "returned"),
                 (lambda r: httpx.Response(200, text="<html>proxy</html>"),
                  "not a result set", "unreachable")]
        for handler, expected, absent in cases:
            caplog.clear()
            with caplog.at_level(logging.WARNING, logger="cam.orchestration"):
                self._failing(monkeypatch, handler)
            assert expected in caplog.text, caplog.text
            assert absent not in caplog.text, caplog.text

    def test_a_search_that_ran_and_matched_nothing_stays_zero_hits(self, monkeypatch):
        """The other side of the same contract. A screen that genuinely found
        nothing must not be dressed up as an outstanding one, or the trailer cries
        wolf on every clean obligor and stops being read."""
        assert self._failing(monkeypatch, lambda r: httpx.Response(200, json={
            "organic_results": []})) == []

    def test_a_blanked_vendor_url_discloses_too(self, monkeypatch):
        """The other configuration mistake. Both reasons have to be REACHABLE, or
        the unreachable branch is free to rot: this and the key check were once
        the same test, asked twice, and only one of the two answers could ever
        be produced."""
        monkeypatch.setattr(resolver.settings, "connector_search_provider", "serpapi")
        monkeypatch.setattr(resolver.settings, "connector_serpapi_url", "")
        monkeypatch.setattr(resolver.settings, "connector_serpapi_key_env", KEY_ENV)
        monkeypatch.setenv(KEY_ENV, SECRET)
        (doc,) = resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert resolver.NO_ENDPOINT in doc["text"]
        assert "NO PUBLIC-SOURCE SEARCH WAS PERFORMED" in doc["text"]

    def test_an_unconfigured_vendor_discloses_the_missing_key(self, monkeypatch):
        """Two different things for an operator to fix, and the stand-in's text is
        the only place either is said. Telling someone who set a provider and no
        key to go configure an endpoint sends them to the wrong file."""
        monkeypatch.setattr(resolver.settings, "connector_search_provider", "serpapi")
        monkeypatch.setattr(resolver.settings, "connector_serpapi_key_env", KEY_ENV)
        monkeypatch.delenv(KEY_ENV, raising=False)
        (doc,) = resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert resolver.NO_VENDOR_KEY in doc["text"]
        assert resolver.NO_ENDPOINT not in doc["text"]

        # ...and the endpoint provider still says what IS true of it
        monkeypatch.setattr(resolver.settings, "connector_search_provider", "endpoint")
        monkeypatch.setattr(resolver.settings, "connector_search_url", "")
        (doc,) = resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert resolver.NO_ENDPOINT in doc["text"]
        assert resolver.NO_VENDOR_KEY not in doc["text"]

    def test_the_memo_discloses_it_without_naming_a_reason_that_may_be_wrong(
            self, monkeypatch):
        """The trailer speaks for every reason at once, so its wording cannot
        name one. It said "have no endpoint configured", which is false of a run
        whose vendor key expired — and telling a credit committee the wrong cause
        of a missing screen is worse than telling them none."""
        from types import SimpleNamespace

        run = SimpleNamespace(gaps=[], resolution={"connector_context": {
            "default:search": {"kind": "search", "docs": [
                {"label": f"SEARCH:{resolver.NOT_PERFORMED} n/a",
                 "text": "no search performed"}]}}})
        section = SimpleNamespace(name="Industry & Market", status="complete",
                                  skip_reason=None, error=None, untraceable=[],
                                  checks={}, facts=[], citations=[])
        trailer = worker.build_gap_trailer(run, [section])
        assert "External searches NOT performed" in trailer
        assert "Any screen they would have provided is outstanding" in trailer
        assert "no endpoint configured" not in trailer
        # ...and it is NOT listed as intelligence consulted
        assert "External intelligence consulted" not in trailer


# --------------------------------------------------------------- the key
class TestTheKeyGoesNowhereButTheVendor:
    def test_it_is_read_from_the_named_env_var_and_never_stored(self, serpapi):
        """NFR-06: Settings carries the NAME of the variable, never the value —
        the same rule as every other egress credential on this platform."""
        resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert serpapi[0].url.params["api_key"] == SECRET
        # nothing on Settings holds it
        dumped = resolver.settings.model_dump()
        assert SECRET not in str(dumped)
        assert dumped["connector_serpapi_key_env"] == KEY_ENV

    def test_it_reaches_no_document_and_no_label(self, serpapi):
        docs = resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        assert docs
        assert SECRET not in str(docs)

    def test_no_log_line_carries_it(self, monkeypatch, caplog):
        """The vendor's only auth mechanism is a query parameter, so the request
        URL IS a secret. Every log line on this path therefore names the status
        and the kind and never the URL — which is why the failures above are
        logged the way they are.
        """
        monkeypatch.setattr(resolver.settings, "connector_search_provider", "serpapi")
        monkeypatch.setattr(resolver.settings, "connector_serpapi_key_env", KEY_ENV)
        monkeypatch.setenv(KEY_ENV, SECRET)
        for handler in (lambda r: httpx.Response(401, json={}),
                        lambda r: httpx.Response(200, json={"error": "out of searches"}),
                        lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))):
            _transport(monkeypatch, handler)
            with caplog.at_level(logging.WARNING, logger="cam.orchestration"):
                resolver.fetch_connector_context("search", "Acme", "Steel", query="q")

        assert caplog.text, "nothing was logged, so this proves nothing"
        assert SECRET not in caplog.text
        assert "api_key" not in caplog.text

    def test_the_vendor_gets_no_platform_credential_and_no_run_identifier(
            self, monkeypatch, serpapi):
        """A search vendor is a third-party host outside the gateway. An internal
        service token there is a valid platform credential in someone else's logs
        (NFR-06); a correlation id there discloses the bank's own run identifiers
        to it for no benefit to the bank."""
        from cam.common.correlation import set_correlation_id

        set_correlation_id("run-corr-id-12345")
        try:
            resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        finally:
            set_correlation_id("")
        (request,) = serpapi
        assert "authorization" not in {k.lower() for k in request.headers}
        assert "x-connector-key" not in {k.lower() for k in request.headers}
        assert "run-corr-id-12345" not in str(request.headers)


# --------------------------------------------------------------- the default
class TestTheEndpointProviderIsStillTheDefault:
    def test_an_untouched_deployment_still_posts_its_own_endpoint(self, monkeypatch):
        """The whole point of a selector rather than a replacement: a bank with a
        curated intelligence feed is not moved onto a search vendor by upgrading.
        """
        from cam.common.config import Settings

        fresh = Settings()
        assert fresh.connector_search_provider == "endpoint"
        assert fresh.connector_news_provider == "endpoint"

        monkeypatch.setattr(resolver.settings, "connector_search_provider", "endpoint")
        monkeypatch.setattr(resolver.settings, "connector_search_url",
                            "https://feeds.internal/search")
        seen: list[httpx.Request] = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"items": [
                {"source": "internal-desk", "date": "2026-02-01", "text": "peer data"}]})

        _transport(monkeypatch, handler)
        docs = resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        (request,) = seen
        assert request.method == "POST"
        assert str(request.url) == "https://feeds.internal/search"
        assert docs[0]["label"] == "SEARCH:internal-desk 2026-02-01"

    def test_the_two_kinds_are_pointed_independently(self, monkeypatch):
        """Buying general web search from a vendor and adverse media from a
        specialist is the normal arrangement, so the selector is per kind."""
        monkeypatch.setattr(resolver.settings, "connector_search_provider", "serpapi")
        monkeypatch.setattr(resolver.settings, "connector_news_provider", "endpoint")
        monkeypatch.setattr(resolver.settings, "connector_news_url",
                            "https://adverse-media.internal/screen")
        monkeypatch.setattr(resolver.settings, "connector_serpapi_key_env", KEY_ENV)
        monkeypatch.setenv(KEY_ENV, SECRET)
        seen: list[httpx.Request] = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"items": [{"source": "s", "text": "t"}],
                                             "organic_results": [{"title": "T",
                                                                  "snippet": "s"}]})

        _transport(monkeypatch, handler)
        resolver.fetch_connector_context("search", "Acme", "Steel", query="q")
        resolver.fetch_connector_context("news", "Acme", "Steel", query="q")
        web, news = seen
        assert web.method == "GET" and "serpapi" in str(web.url)
        assert news.method == "POST" and str(news.url).startswith("https://adverse-media")

    def test_an_unknown_provider_name_does_not_silently_search_nothing(self):
        """A typo in a deployment variable must not read as "connector off". The
        vocabulary is closed and stated in one place, so a mismatch is findable."""
        assert resolver.CONNECTOR_PROVIDERS == ("endpoint", "serpapi")
        from cam.common.config import Settings

        fresh = Settings()
        for kind in ("news", "search"):
            assert getattr(fresh, f"connector_{kind}_provider") in resolver.CONNECTOR_PROVIDERS


# --------------------------------------------------------------- the budget
class TestTheQueryBudgetIsAvailableAndOff:
    """A per-run ceiling on distinct external queries, provided and NOT imposed.

    The exposure is real once a metered vendor is wired up: a 26-section format
    declaring four queries each is 104 searches for one memo in the worst case,
    and de-duplication plus `connector_max_items` bound the SIZE of each answer,
    not the NUMBER of questions. Whether to cap that is a commercial decision,
    so it ships at 0 — no cap, today's behaviour exactly.

    What is NOT optional is what happens when a cap is set. A refused query is
    disclosed, not dropped: a section that asked a question and got silence
    drafts as though it had screened and found nothing, which is the same defect
    as a silently failed search wearing different clothes.
    """

    def _fetch(self, monkeypatch, sections, budget):
        import copy

        from cam.services.orchestration import main as orch_main
        from tests.test_orchestration import RESOLVED_TEMPLATE

        resolved = copy.deepcopy(RESOLVED_TEMPLATE)
        for section, queries in zip(resolved["sections"], sections):
            section["prompt"]["payload"]["uses_external_context"] = queries is not None
            section["prompt"]["payload"]["external_queries"] = queries or []
        monkeypatch.setattr(orch_main.settings, "connector_max_queries_per_run", budget)

        searched: list[str] = []

        def counting(kind, borrower, industry, max_items=None, query="",
                     recency_days=None):
            searched.append(query)
            return [{"source": "vendor", "date": "", "text": f"result for {query}"}]

        monkeypatch.setattr(orch_main.resolver, "fetch_connector_context", counting)
        context = orch_main._fetch_external_context(
            resolved, {"borrower_name": "Acme Steel Ltd"}, "Steel",
            {"connectors_search_enabled": True, "connectors_news_enabled": True})
        return searched, context

    THREE = [[{"kind": "search", "query": "one {{industry_name}}"}],
             [{"kind": "search", "query": "two {{industry_name}}"}],
             [{"kind": "search", "query": "three {{industry_name}}"}]]

    def test_the_shipped_default_caps_nothing(self, monkeypatch):
        from cam.common.config import Settings

        assert Settings().connector_max_queries_per_run == 0
        searched, context = self._fetch(monkeypatch, self.THREE, 0)
        assert len(searched) == 3
        assert not any(e.get("over_budget") for e in context.values())

    def test_a_cap_stops_the_platform_paying_for_more_questions(self, monkeypatch):
        searched, context = self._fetch(monkeypatch, self.THREE, 2)
        assert len(searched) == 2, searched
        # the vendor is not called for the third at all — a cap enforced after
        # the fetch would bound nothing that costs money
        assert "three Steel" not in searched

    def test_a_refused_query_is_snapshotted_and_disclosed_not_dropped(self, monkeypatch):
        """It stays on the run's record, with the stand-in that says no search
        was performed and why — so the section that asked reads a disclosure
        rather than nothing, and the memo's trailer lists the screen."""
        _, context = self._fetch(monkeypatch, self.THREE, 2)
        assert len(context) == 3, "the refused query vanished from the record"
        refused = [e for e in context.values() if e.get("over_budget")]
        assert len(refused) == 1
        (doc,) = refused[0]["docs"]
        assert resolver.NOT_PERFORMED in doc["label"]
        assert resolver.OVER_BUDGET in doc["text"]
        assert "connector_max_queries_per_run" in doc["text"]  # names the knob
        # the question it did not ask is on the record too
        assert refused[0]["query"] == "three Steel"

    def test_the_questions_taken_are_the_first_in_template_order(self, monkeypatch):
        """Deterministic, so a retry re-reads the same snapshot rather than a
        different subset — and stated in the docstring, because "the earlier
        sections get their screens" is a real consequence of setting a cap."""
        searched, _ = self._fetch(monkeypatch, self.THREE, 2)
        assert searched == ["one Steel", "two Steel"]

    def test_the_run_level_default_screen_is_capped_too(self, monkeypatch):
        """Otherwise a bank that has authored no queries has no ceiling at all,
        which is the deployment most likely to want one."""
        sections = [[{"kind": "search", "query": "one {{industry_name}}"}], None, None]
        # section 2 opts in with no queries of its own -> the run-level default
        sections[1] = []
        searched, context = self._fetch(monkeypatch, sections, 1)
        assert searched == ["one Steel"]
        defaults = [e for k, e in context.items() if k.startswith("default:")]
        assert defaults and all(e.get("over_budget") for e in defaults)
        assert all(resolver.OVER_BUDGET in d["text"]
                   for e in defaults for d in e["docs"])

    def test_a_negative_or_junk_cap_is_read_as_no_cap(self, monkeypatch):
        """A misconfigured ceiling must not silently stop every search. Failing
        open on the SPEND is the right way round: an unexpected bill is visible
        and recoverable, a memo missing every screen is neither."""
        for junk in (-1, 0, None):
            searched, _ = self._fetch(monkeypatch, self.THREE, junk)
            assert len(searched) == 3, junk
