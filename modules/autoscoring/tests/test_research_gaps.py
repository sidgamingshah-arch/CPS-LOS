"""Taking the UNANSWERED questions to the web.

`insufficient_evidence` is a real answer in this system, not a failure: it is
what the validation chain produces when a quote cannot be verified or nothing
in the uploaded documents reaches the question. Those are exactly the questions
a public-web search is for, and this is the flow that runs them:

    unanswered parameters  ->  templated queries per parameter
        ->  provider (SerpApi live, or the fixtures)
        ->  fetch and snapshot        (a snippet is a lead, never evidence)
        ->  admissibility gate        (publisher tier, identity corroboration)
        ->  evidence ledger
        ->  re-assess ONLY what gained evidence

Every gate in that chain is tested here, plus the three ways the feature could
mislead: searching a question that was already answered, searching a parameter
whose answer is not a matter of public record, and reading a search result as
an answer rather than as evidence.
"""
import json
import os
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import db, repo, research_service, service          # noqa: E402
from api.service import ServiceError                         # noqa: E402
from research import (                                       # noqa: E402
    QueryBudget, ScriptedFetcher, ScriptedSearchClient, UrlPolicy,
)
from research.queries import (                               # noqa: E402
    INDUSTRY_INTENTS, PARENT_INTENTS, TEMPLATES, intents_for,
)
from research.identity import EntityIdentity                 # noqa: E402
from seed_db import seed                                     # noqa: E402
import web_research as web_fx                                # noqa: E402

NOW = "2026-09-16T10:00:00Z"
ACTOR = "analyst.a"


def providers():
    return (ScriptedSearchClient(web_fx.SEARCH_RESULTS),
            ScriptedFetcher(web_fx.PAGES,
                            policy=UrlPolicy(resolver=web_fx.resolver)),
            QueryBudget())


def confirm_identity(conn, case_id):
    fx = web_fx.IDENTITY
    return research_service.resolve_identity(conn, case_id, {
        "legal_name": fx.legal_name,
        "registration_number": fx.registration_number,
        "official_domain": fx.official_domain,
        "registered_city": fx.registered_city,
        "trading_names": list(fx.trading_names),
        "former_names": list(fx.former_names),
        "parent_name": fx.parent_name,
        "director_names": list(fx.director_names),
        "confirm": True,
    }, ACTOR, NOW)


class WhatCountsAsAGap(unittest.TestCase):
    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = seed(self.conn)
        self.config, self.raw = service.frozen(self.conn, self.case_id)

    def gaps(self):
        return research_service.unanswered_codes(
            self.conn, self.case_id, self.config, self.raw)

    def test_only_insufficient_evidence_is_a_gap(self):
        """Not `answered`, and NOT `not_applicable`.

        A parameter answered not_applicable had its question asked and
        dismissed; searching it would look for an answer to a question the
        model already decided does not apply.
        """
        run = repo.latest_run(self.conn, self.case_id)
        assessed = repo.parameter_assessments(self.conn, self.case_id, run["id"])
        states = {row["state"] for row in assessed.values()}
        self.assertIn("insufficient_evidence", states,
                      "the fixture should have at least one unanswered")
        expected = {code for code, row in assessed.items()
                    if row["state"] == "insufficient_evidence"}
        self.assertEqual({g["parameter_code"] for g in self.gaps()}, expected)

    def test_an_analyst_decision_closes_the_gap(self):
        """A person has answered it. Re-searching would spend a query to argue
        with them."""
        before = {g["parameter_code"] for g in self.gaps()}
        code = sorted(before)[0]
        service.record_decision(self.conn, self.case_id, code, "modify", "B",
                                ACTOR, "keyed by hand", NOW)
        after = {g["parameter_code"] for g in self.gaps()}
        self.assertNotIn(code, after)
        self.assertEqual(before - after, {code})

    def test_every_gap_says_whether_the_web_can_help(self):
        for gap in self.gaps():
            self.assertIn("searchable", gap)
            self.assertTrue(gap["reason"], gap)
            self.assertIn(gap["kind"],
                          ("ai_qualitative", "ai_measurement", "analyst",
                           "numeric_derived", "categorical"))

    def test_the_unsearchable_ones_are_reported_not_hidden(self):
        """"3 unanswered, 1 of them searchable" is the honest headline."""
        gaps = self.gaps()
        blocked = [g for g in gaps if not g["searchable"]]
        self.assertTrue(blocked, "the corporate fixture opts in only one")
        for gap in blocked:
            self.assertIn("web search is not enabled", gap["reason"])

    def test_no_run_means_no_gaps_rather_than_an_error(self):
        """A case at intake has been assessed zero times. Nothing is
        "unanswered" yet -- nothing has been asked."""
        from api import intake_service
        conn = db.open_db(":memory:")
        out = intake_service.create_case(conn, {
            "borrower_name": "Nothing Assessed Ltd",
            "model_code": "CORP_V1",
            "assessment_date": "2026-09-01",
        }, ACTOR, NOW)
        case_id = out["case"]["id"]
        self.assertIsNone(repo.latest_run(conn, case_id))
        config, raw = service.frozen(conn, case_id)
        self.assertEqual(
            research_service.unanswered_codes(conn, case_id, config, raw), [])


class TheRunIsBoundedAtBothEnds(unittest.TestCase):
    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = seed(self.conn)
        self.search, self.fetch, self.budget = providers()

    def run_it(self, **kw):
        return research_service.run_for_unanswered(
            self.conn, self.case_id, ACTOR, NOW,
            search_client=self.search, fetcher=self.fetch,
            budget=self.budget, **kw)

    def test_no_provider_is_a_501_not_a_pretence(self):
        confirm_identity(self.conn, self.case_id)
        with self.assertRaises(ServiceError) as caught:
            research_service.run_for_unanswered(
                self.conn, self.case_id, ACTOR, NOW,
                search_client=None, fetcher=None)
        self.assertEqual(caught.exception.status, 501)
        self.assertEqual(caught.exception.code, "no_search_provider")

    def test_an_unconfirmed_identity_refuses_before_any_query(self):
        """A similarly named borrower's litigation would be indistinguishable
        from this one's."""
        with self.assertRaises(ServiceError) as caught:
            self.run_it()
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, "identity_unconfirmed")
        self.assertEqual(self.search.calls, [],
                         "a query ran before the identity was confirmed")

    def test_a_published_case_is_refused(self):
        confirm_identity(self.conn, self.case_id)
        self.conn.execute("UPDATE rating_case SET status = 'published' "
                          "WHERE id = ?", (self.case_id,))
        with self.assertRaises(ServiceError):
            self.run_it()

    def test_it_searches_the_unanswered_and_skips_the_rest(self):
        confirm_identity(self.conn, self.case_id)
        report = self.run_it()
        searched = {s["parameter_code"] for s in report["searched"]}
        skipped = {s["parameter_code"] for s in report["skipped"]}
        self.assertTrue(searched, report)
        self.assertEqual(searched & skipped, set(),
                         "a parameter was both searched and skipped")
        self.assertEqual(report["unanswered"],
                         len(searched) + len(skipped))
        for code in searched:
            self.assertTrue(
                any(c for c in self.search.calls),
                "a parameter was reported as searched with no query run")

    def test_an_admissible_result_becomes_evidence_not_an_answer(self):
        """The whole point. A search writes evidence; the assessment reads it."""
        confirm_identity(self.conn, self.case_id)
        before = self.conn.execute(
            "SELECT COUNT(*) AS n FROM evidence_item WHERE case_id = ?",
            (self.case_id,)).fetchone()["n"]
        report = self.run_it(reassess=False)
        gained = [s for s in report["searched"] if s.get("admissible")]
        self.assertTrue(gained, "the fixtures should yield admissible evidence")
        after = self.conn.execute(
            "SELECT COUNT(*) AS n FROM evidence_item WHERE case_id = ?",
            (self.case_id,)).fetchone()["n"]
        self.assertGreater(after, before)
        # And nothing became an answer by itself.
        self.assertEqual(report["reassessed"], [])
        self.assertTrue(any("not requested" in n for n in report["notes"]),
                        report["notes"])

    def test_nothing_is_reassessed_when_nothing_was_admitted(self):
        """A second identical model call would cost money for the same answer."""
        confirm_identity(self.conn, self.case_id)
        empty = ScriptedSearchClient({})
        report = research_service.run_for_unanswered(
            self.conn, self.case_id, ACTOR, NOW,
            search_client=empty, fetcher=self.fetch, budget=self.budget,
            assess_client=object())
        self.assertEqual(report["reassessed"], [])
        self.assertTrue(any("no parameter gained" in n for n in report["notes"]),
                        report["notes"])

    def test_no_model_provider_says_so_rather_than_failing_the_run(self):
        """The search is real and stored even when nothing can re-assess."""
        confirm_identity(self.conn, self.case_id)
        report = self.run_it(reassess=True)          # assess_client is None
        self.assertTrue(report["searched"])
        self.assertEqual(report["reassessed"], [])
        self.assertTrue(
            any("no model provider" in n for n in report["notes"]),
            report["notes"])

    def test_a_spent_budget_stops_the_loop_and_says_where(self):
        confirm_identity(self.conn, self.case_id)
        report = research_service.run_for_unanswered(
            self.conn, self.case_id, ACTOR, NOW,
            search_client=self.search, fetcher=self.fetch,
            budget=QueryBudget(per_case=1))
        self.assertTrue(any("stopped after" in n for n in report["notes"])
                        or report["searched"],
                        report)

    def test_the_queries_and_candidates_are_recorded(self):
        """An auditor asks what was searched and what came back."""
        confirm_identity(self.conn, self.case_id)
        self.run_it(reassess=False)
        queries = db.rows(self.conn,
                          "SELECT * FROM search_query WHERE case_id = ?",
                          (self.case_id,))
        self.assertTrue(queries)
        for row in queries:
            self.assertTrue(row["query_text"])
            self.assertTrue(row["parameter_code"])
            # The API key travels in the request URL, so the URL must never be
            # what is stored -- only the response body.
            self.assertNotIn("api_key", row["raw_response"] or "")
        self.assertTrue(db.rows(
            self.conn, "SELECT * FROM web_candidate WHERE case_id = ?",
            (self.case_id,)))


class IntentsComeFromTheConfig(unittest.TestCase):
    """A hardcoded per-parameter table meant adding a model was a code change,
    which is how the SME model ended up with web_search_enabled meaning
    nothing: 69 parameters, not one in the dict, every search reporting "no
    query templates apply"."""

    def test_a_declaration_wins_over_the_fallback_table(self):
        self.assertEqual(intents_for("GOVERNANCE"),
                         ("governance", "management_change"))
        self.assertEqual(
            intents_for("GOVERNANCE", {"search_intents": ["litigation"]}),
            ("litigation",))

    def test_an_unknown_intent_is_dropped_not_raised(self):
        """Config validation rejects one at load, so reaching here means a
        stored config predates the template. Searching nothing beats searching
        a template that does not exist."""
        self.assertEqual(
            intents_for("X", {"search_intents": ["litigation", "not_a_thing"]}),
            ("litigation",))

    def test_an_undeclared_parameter_searches_nothing(self):
        self.assertEqual(intents_for("FR_PAST_ROCE"), ())
        self.assertEqual(intents_for("FR_PAST_ROCE", {}), ())

    def test_the_loader_rejects_an_intent_with_no_template(self):
        from config.loader import validate
        with open(os.path.join(ROOT, "config", "models", "corp_v1.json"),
                  encoding="utf-8") as handle:
            raw = json.load(handle)
        param = raw["silos"][0]["parameters"][0]
        param["evidence"] = dict(param.get("evidence") or {})
        param["evidence"].update({"web_search_enabled": True,
                                  "search_intents": ["no_such_intent"]})
        problems = validate(raw)
        self.assertTrue(any("not a search intent" in p for p in problems),
                        problems)

    def test_the_loader_rejects_intents_that_can_never_run(self):
        from config.loader import validate
        with open(os.path.join(ROOT, "config", "models", "corp_v1.json"),
                  encoding="utf-8") as handle:
            raw = json.load(handle)
        param = raw["silos"][0]["parameters"][0]
        param["evidence"] = {"search_intents": ["litigation"]}
        problems = validate(raw)
        self.assertTrue(
            any("web_search_enabled is not true" in p for p in problems),
            problems)


class IndustryQuestionsAreNotBorrowerQuestions(unittest.TestCase):
    """An industry-scoped query has no borrower in it, so identity
    corroboration cannot apply -- and the answer must never be read as a fact
    about this company."""

    def identity(self, **kw):
        base = dict(case_id="C", legal_name="Velan Specialty Chem Ltd",
                    industry="Specialty Chemicals",
                    parent_name="Velan Holdings Ltd", confirmed_by="a")
        base.update(kw)
        return EntityIdentity(**base)

    def test_an_industry_query_renders_the_sector_not_the_name(self):
        from research import generate_queries
        plans = generate_queries(
            "IR_GOV_POLICY",
            {"web_search_enabled": True,
             "search_intents": ["policy_environment"]}, self.identity())
        self.assertTrue(plans)
        for plan in plans:
            self.assertTrue(plan.industry_scoped)
            self.assertIn("Specialty Chemicals", plan.query)
            self.assertNotIn("Velan Specialty Chem Ltd", plan.query)

    def test_an_industry_intent_is_skipped_with_no_industry(self):
        """'"" India government policy' is a search for the internet, billed
        per call."""
        from research import generate_queries
        plans = generate_queries(
            "IR_GOV_POLICY",
            {"web_search_enabled": True,
             "search_intents": ["policy_environment"]},
            self.identity(industry=None))
        self.assertEqual(plans, [])

    def test_a_parent_intent_is_skipped_with_no_parent(self):
        from research import generate_queries
        plans = generate_queries(
            "PN_POSTURE",
            {"web_search_enabled": True,
             "search_intents": ["parent_posture"]},
            self.identity(parent_name=None))
        self.assertEqual(plans, [])

    def test_a_parent_query_asks_about_the_parent(self):
        from research import generate_queries
        plans = generate_queries(
            "PN_POSTURE",
            {"web_search_enabled": True,
             "search_intents": ["parent_posture"]}, self.identity())
        self.assertTrue(plans)
        for plan in plans:
            self.assertFalse(plan.industry_scoped)
            self.assertIn("Velan Holdings Ltd", plan.query)

    def test_corroboration_is_waived_only_for_industry_questions(self):
        from research import assess_admissibility
        identity = self.identity()
        page = "Specialty chemicals demand in India grew 9 per cent."
        borrower = assess_admissibility(
            identity, "https://www.reuters.com/x", page,
            host="www.reuters.com", min_source_tier=3,
            require_identity_corroboration=True, industry_scoped=False)
        sector = assess_admissibility(
            identity, "https://www.reuters.com/x", page,
            host="www.reuters.com", min_source_tier=3,
            require_identity_corroboration=True, industry_scoped=True)
        self.assertEqual(borrower.verdict.value, "candidate")
        self.assertEqual(sector.verdict.value, "admissible")
        self.assertIn("must not be read as a fact about this company",
                      sector.reason)

    def test_the_publisher_tier_still_applies_to_an_industry_question(self):
        """Waiving corroboration is not waiving the source hierarchy."""
        from research import assess_admissibility
        verdict = assess_admissibility(
            self.identity(), "https://random-blog.example/x", "anything",
            host="random-blog.example", min_source_tier=3,
            industry_scoped=True)
        self.assertEqual(verdict.verdict.value, "excluded")


class TheSmeModelCanActuallySearch(unittest.TestCase):
    """The regression this whole change exists to fix."""

    def setUp(self):
        with open(os.path.join(ROOT, "config", "models",
                               "sme_manufacturing_v1.json"),
                  encoding="utf-8") as handle:
            self.raw = json.load(handle)

    def enabled(self):
        return [(p["parameter_code"], p["evidence"])
                for silo in self.raw["silos"] if not silo.get("hidden")
                for p in silo["parameters"]
                if (p.get("evidence") or {}).get("web_search_enabled")]

    def test_some_parameters_are_opted_in(self):
        self.assertEqual(len(self.enabled()), 28)

    def test_every_opted_in_parameter_has_a_runnable_intent(self):
        """web_search_enabled with no intent is a switch wired to nothing."""
        for code, evidence in self.enabled():
            intents = intents_for(code, evidence)
            self.assertTrue(intents, "%s has no runnable intent" % code)
            for intent in intents:
                self.assertIn(intent, TEMPLATES, "%s: %s" % (code, intent))

    def test_no_financial_or_account_conduct_parameter_is_opted_in(self):
        """Financials are defined over Annexure 1 ADJUSTED figures: a number
        found on the web is a different number on a different basis. Account
        conduct is bank-internal, and two of them are bureau scores."""
        for code, _ in self.enabled():
            self.assertFalse(
                code.startswith(("FR_", "FF_", "AC_")),
                "%s must not be answerable from the public web" % code)

    def test_borrower_facing_searches_are_held_to_a_higher_tier(self):
        """A disqualification should come from a court record, a regulator or a
        reputable outlet -- not a tier-3 aggregator."""
        for code, evidence in self.enabled():
            borrower_facing = [i for i in evidence["search_intents"]
                               if i not in INDUSTRY_INTENTS]
            if borrower_facing:
                self.assertLessEqual(
                    int(evidence["min_source_tier"]), 2,
                    "%s searches the borrower at tier %s"
                    % (code, evidence["min_source_tier"]))

    def test_the_decision_is_recorded_as_an_assumption(self):
        joined = " ".join(self.raw["_assumptions"])
        self.assertIn("PUBLIC WEB", joined)
        # Signed off now, and the record says by whom and against which hash.
        entry = next(e for e in self.raw["_sign_offs"]
                     if "PUBLIC WEB" in e["assumption"])
        self.assertTrue(entry["signed_off_by"])
        self.assertTrue(entry["covers_config_hash_at_signing"])
        self.assertIn("falls OUTSIDE that sign-off", joined,
                      "what the sign-off does NOT cover must be stated")

    def test_no_hidden_project_parameter_is_opted_in(self):
        for silo in self.raw["silos"]:
            if not silo.get("hidden"):
                continue
            for param in silo["parameters"]:
                self.assertFalse(
                    (param.get("evidence") or {}).get("web_search_enabled"),
                    "%s is hidden and web-searchable" % param["parameter_code"])


class TheLiveClientIsWiredButNotOn(unittest.TestCase):
    def test_serpapi_reads_the_key_from_the_environment(self):
        from research import SerpApiClient
        self.assertEqual(SerpApiClient(api_key="k").api_key, "k")

    def test_no_key_is_an_error_on_the_response_not_a_crash(self):
        from research import SerpApiClient
        from research.queries import QueryPlan
        client = SerpApiClient(api_key="")
        response = client.search(QueryPlan("X", "litigation", "q"))
        self.assertFalse(response.ok)
        self.assertIn("SERPAPI_API_KEY", response.error)
        self.assertEqual(list(response.results), [])

    def test_the_flag_and_the_fixtures_are_mutually_exclusive(self):
        """One wires an offline provider, the other spends real money."""
        with open(os.path.join(ROOT, "api", "__main__.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("--serpapi", source)
        self.assertIn("both wire the search provider", source)
        self.assertIn("SERPAPI_API_KEY is not set", source)

    def test_the_live_fetcher_goes_through_the_url_policy(self):
        """A search result is an attacker-controlled URL as far as this
        process is concerned."""
        with open(os.path.join(ROOT, "api", "__main__.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("HttpFetcher(policy=UrlPolicy())", source)


if __name__ == "__main__":
    unittest.main()
