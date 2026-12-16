"""The web research pipeline.

The centrepiece is the collision set: §12's acceptance criterion for this phase is
zero admissible items on a deliberate name-collision test set, because a wrong
adverse-media hit that caps a rating is a far worse failure than a missed one.
"""
import os
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))

import web_research as fx
from research import (
    Corroborator, FetchError, QueryBudget, ScriptedFetcher, ScriptedSearchClient,
    SourceTier, UrlPolicy, Verdict, assess_admissibility, corroborators_for,
    generate_queries, run_research, tier_for_url,
)
from research.identity import EntityIdentity, name_appears, normalise_name
from research.queries import planned_query_count
from research.search import BudgetExceeded
from research.tiers import is_blocked

NOW = "2026-08-27T09:00:00Z"


def pipeline(results, pages=None, identity=None, config=None, **kw):
    policy = UrlPolicy(resolver=fx.resolver)
    return run_research(
        "ADVERSE_DEVELOPMENTS", config or fx.EVIDENCE_CONFIG,
        identity or fx.IDENTITY, ScriptedSearchClient(results),
        ScriptedFetcher(pages or fx.PAGES, policy=policy), NOW,
        budget=kw.pop("budget", QueryBudget()),
        max_fetch_per_parameter=kw.pop("max_fetch_per_parameter", 20), **kw)


# ── the acceptance criterion ─────────────────────────────────────────────────
class NameCollisions(unittest.TestCase):
    def test_zero_admissible_items_on_the_collision_set(self):
        outcome = pipeline(fx.COLLISION_ONLY_RESULTS)
        self.assertEqual(outcome.admissible, [],
                         "admitted a collision: %s"
                         % [c.url for c in outcome.admissible])
        self.assertTrue(outcome.candidates, "the set produced no candidates at all")

    def test_every_collision_page_is_individually_inadmissible(self):
        for url, page in fx.COLLISION_PAGES.items():
            from research.fetch import extract
            _, text, _ = extract(page["html"])
            verdict = assess_admissibility(
                fx.IDENTITY, url, text, host=url.split("/")[2])
            self.assertIsNot(verdict.verdict, Verdict.ADMISSIBLE,
                             "%s was admitted: %s" % (url, verdict.reason))
            self.assertFalse(verdict.counts_toward_minimum)

    def test_a_collision_is_kept_as_a_candidate_not_discarded(self):
        """A human may recognise a genuine hit the rule cannot."""
        outcome = pipeline(fx.COLLISION_ONLY_RESULTS)
        self.assertTrue(outcome.unverified)
        for candidate in outcome.unverified:
            self.assertTrue(candidate.admissibility.reason)

    def test_the_reason_explains_why(self):
        outcome = pipeline(fx.COLLISION_ONLY_RESULTS)
        reasons = " ".join(c.admissibility.reason for c in outcome.unverified)
        self.assertIn("similarly named", reasons.lower() + " ")


# ── identity matching ────────────────────────────────────────────────────────
class NameMatching(unittest.TestCase):
    def test_suffixes_are_stripped(self):
        self.assertEqual(normalise_name("Acme Chemicals Private Limited"),
                         "acme chemicals")
        self.assertEqual(normalise_name("Acme Chemicals Ltd."), "acme chemicals")

    def test_the_same_company_written_differently_matches(self):
        self.assertTrue(name_appears("Acme Chemicals Ltd",
                                     "acme chemicals private limited was fined"))

    def test_a_longer_different_name_does_not_match(self):
        """Substring matching would make Acme match Acmegen — the exact collision."""
        self.assertFalse(name_appears("Acme", "Acmegen Pharma Ltd announced"))
        self.assertFalse(name_appears("Acme Speciality",
                                      "Acme Specialities Limited defaulted"))

    def test_a_name_inside_a_longer_phrase_still_matches(self):
        self.assertTrue(name_appears(
            "Acme Speciality Chemicals",
            "In the matter of Acme Speciality Chemicals Limited, a penalty"))

    def test_registration_number_matching_ignores_spacing(self):
        identity = EntityIdentity(case_id="C", legal_name="X",
                                  registration_number="U24100MH2009PLC194512")
        self.assertIn(Corroborator.REGISTRATION_NUMBER,
                      corroborators_for(identity, "CIN: U24100 MH2009 PLC194512"))

    def test_official_domain_matches_on_a_label_boundary(self):
        identity = EntityIdentity(case_id="C", legal_name="X",
                                  official_domain="acme.example.com")
        self.assertIn(Corroborator.OFFICIAL_DOMAIN,
                      corroborators_for(identity, "", "ir.acme.example.com"))
        self.assertNotIn(Corroborator.OFFICIAL_DOMAIN,
                         corroborators_for(identity, "", "notacme.example.com"))
        self.assertNotIn(Corroborator.OFFICIAL_DOMAIN,
                         corroborators_for(identity, "",
                                           "acme.example.com.attacker.net"))


# ── tiers ────────────────────────────────────────────────────────────────────
class Tiers(unittest.TestCase):
    def test_regulators_are_tier_one(self):
        for url in ("https://sebi.gov.in/x", "https://indiankanoon.org/doc/1",
                    "https://www.nseindia.com/y"):
            self.assertEqual(tier_for_url(url), SourceTier.REGULATORY, url)

    def test_the_official_domain_is_treated_as_company_disclosure(self):
        self.assertEqual(
            tier_for_url("https://acme.example.com/ir",
                         official_domain="acme.example.com"),
            SourceTier.AUDITED)

    def test_an_unlisted_publisher_is_tier_five_not_tier_three(self):
        """Defaulting an unknown host to 'reputable' would make the allowlist
        decorative, since anything absent would still qualify."""
        self.assertEqual(tier_for_url("https://someblog.example.net/a"),
                         SourceTier.UNVERIFIED)

    def test_blocklisted_publishers(self):
        self.assertTrue(is_blocked("https://x.com/a/status/1"))
        self.assertTrue(is_blocked("https://mobile.twitter.com/a"))
        self.assertFalse(is_blocked("https://sebi.gov.in/a"))


# ── admissibility rules ──────────────────────────────────────────────────────
class Admissibility(unittest.TestCase):
    def _assess(self, url, text, **kw):
        return assess_admissibility(fx.IDENTITY, url, text,
                                    host=url.split("/")[2], **kw)

    def test_registration_number_on_a_tier_one_source_is_admissible(self):
        verdict = self._assess("https://sebi.gov.in/o/1",
                               "Acme Speciality Chemicals Limited "
                               "(CIN: U24100MH2009PLC194512) penalised")
        self.assertIs(verdict.verdict, Verdict.ADMISSIBLE)
        self.assertTrue(verdict.counts_toward_minimum)

    def test_name_and_city_on_a_tier_three_source_is_admissible(self):
        verdict = self._assess(
            "https://www.livemint.com/a",
            "Acme Speciality Chemicals Limited, of Mumbai, said on Tuesday")
        self.assertIs(verdict.verdict, Verdict.ADMISSIBLE)

    def test_a_tier_four_aggregator_is_a_lead_even_when_corroborated(self):
        verdict = self._assess(
            "https://www.zaubacorp.com/company/ACME",
            "CIN U24100MH2009PLC194512 Acme Speciality Chemicals Limited Mumbai")
        self.assertIs(verdict.verdict, Verdict.CANDIDATE)
        self.assertIn("lead generation", verdict.reason)

    def test_a_tier_five_source_is_excluded_even_when_corroborated(self):
        verdict = self._assess(
            "https://gossip.example.net/a",
            "CIN U24100MH2009PLC194512 Acme Speciality Chemicals Limited Mumbai")
        self.assertIs(verdict.verdict, Verdict.EXCLUDED)

    def test_the_parameter_tier_floor_is_respected(self):
        verdict = self._assess(
            "https://www.livemint.com/a",
            "Acme Speciality Chemicals Limited of Mumbai",
            min_source_tier=2)
        self.assertIs(verdict.verdict, Verdict.CANDIDATE)
        self.assertIn("below this parameter's required tier", verdict.reason)

    def test_corroboration_can_be_waived_only_by_configuration(self):
        text = "Acme Speciality Chemicals Limited was fined"
        strict = self._assess("https://www.livemint.com/a", text)
        self.assertIs(strict.verdict, Verdict.CANDIDATE)
        relaxed = self._assess("https://www.livemint.com/a", text,
                               require_identity_corroboration=False)
        self.assertIs(relaxed.verdict, Verdict.ADMISSIBLE)


# ── query generation ─────────────────────────────────────────────────────────
class Queries(unittest.TestCase):
    def test_no_queries_unless_the_parameter_opts_in(self):
        config = dict(fx.EVIDENCE_CONFIG, web_search_enabled=False)
        self.assertEqual(
            generate_queries("ADVERSE_DEVELOPMENTS", config, fx.IDENTITY), [])

    def test_no_queries_before_the_identity_is_confirmed(self):
        self.assertEqual(
            generate_queries("ADVERSE_DEVELOPMENTS", fx.EVIDENCE_CONFIG,
                             fx.UNCONFIRMED_IDENTITY), [])

    def test_a_parameter_with_no_intents_gets_nothing(self):
        self.assertEqual(
            generate_queries("TOL_TNW", fx.EVIDENCE_CONFIG, fx.IDENTITY), [])

    def test_every_configured_intent_is_covered(self):
        """Depth-first template ordering dropped whole intents silently."""
        plans = generate_queries("ADVERSE_DEVELOPMENTS", fx.EVIDENCE_CONFIG,
                                 fx.IDENTITY)
        self.assertEqual(sorted({p.intent for p in plans}),
                         ["adverse_regulatory", "default_signals", "litigation"])

    def test_queries_are_deduplicated(self):
        plans = generate_queries("ADVERSE_DEVELOPMENTS", fx.EVIDENCE_CONFIG,
                                 fx.IDENTITY)
        normalised = [p.normalised for p in plans]
        self.assertEqual(len(normalised), len(set(normalised)))

    def test_a_domain_template_is_skipped_without_an_official_domain(self):
        identity = EntityIdentity(case_id="C", legal_name="Acme Ltd",
                                  confirmed_by="a")
        plans = generate_queries("MANAGEMENT_EXPERIENCE", fx.EVIDENCE_CONFIG,
                                 identity)
        self.assertFalse([p for p in plans if "site:" in p.query])

    def test_truncation_is_reported_not_silent(self):
        outcome = pipeline(fx.SEARCH_RESULTS)
        total = planned_query_count("ADVERSE_DEVELOPMENTS", fx.IDENTITY)
        if total > len(outcome.queries):
            self.assertTrue(any("not run" in n for n in outcome.notes),
                            outcome.notes)


# ── URL policy ───────────────────────────────────────────────────────────────
class UrlPolicyRules(unittest.TestCase):
    def setUp(self):
        self.policy = UrlPolicy(resolver=fx.resolver)

    def test_a_public_https_url_is_allowed(self):
        self.assertEqual(self.policy.check("https://sebi.gov.in/a"), "sebi.gov.in")

    def test_loopback_is_refused(self):
        with self.assertRaises(FetchError) as ctx:
            self.policy.check("https://workbench-internal.example.com/api/cases")
        self.assertIn("non-public", ctx.exception.reason)

    def test_cloud_metadata_is_refused(self):
        with self.assertRaises(FetchError):
            self.policy.check("https://metadata.example.com/latest/meta-data/")

    def test_non_https_schemes_are_refused(self):
        for url in ("http://sebi.gov.in/a", "file:///etc/passwd",
                    "ftp://sebi.gov.in/a", "gopher://sebi.gov.in/a"):
            with self.assertRaises(FetchError, msg=url):
                self.policy.check(url)

    def test_credentials_in_the_url_are_refused(self):
        with self.assertRaises(FetchError):
            self.policy.check("https://user:pw@sebi.gov.in/a")

    def test_internal_hostnames_are_refused(self):
        for host in ("localhost", "db.internal", "printer.local"):
            with self.assertRaises(FetchError, msg=host):
                self.policy.check("https://%s/a" % host)

    def test_blocklisted_publishers_are_refused_before_dns(self):
        with self.assertRaises(FetchError) as ctx:
            self.policy.check("https://x.com/a")
        self.assertIn("blocklisted", ctx.exception.reason)

    def test_the_scripted_fetcher_applies_the_policy(self):
        """Otherwise the tests would exercise a fetcher the real one does not match."""
        fetcher = ScriptedFetcher(fx.PAGES, policy=self.policy)
        with self.assertRaises(FetchError):
            fetcher.fetch("https://workbench-internal.example.com/api/cases", NOW)


# ── pipeline behaviour ───────────────────────────────────────────────────────
class Pipeline(unittest.TestCase):
    def test_genuine_corroborated_pages_are_admitted(self):
        outcome = pipeline(fx.SEARCH_RESULTS)
        admitted = {c.url for c in outcome.admissible}
        self.assertIn("https://sebi.gov.in/orders/2026/acme-order.html", admitted)
        self.assertIn("https://indiankanoon.org/doc/998877/", admitted)

    def test_hostile_urls_are_refused_at_fetch(self):
        outcome = pipeline(fx.SEARCH_RESULTS)
        errors = [c for c in outcome.candidates if c.error]
        self.assertTrue(errors)
        for candidate in errors:
            self.assertIsNone(candidate.snapshot)
            self.assertFalse(candidate.admissible)

    def test_a_snapshot_is_stored_for_every_fetched_page(self):
        outcome = pipeline(fx.SEARCH_RESULTS)
        for candidate in outcome.candidates:
            if candidate.snapshot is None:
                # No snapshot is only legitimate for a refusal or an exclusion.
                self.assertTrue(
                    candidate.error
                    or candidate.admissibility.verdict is Verdict.EXCLUDED,
                    "%s has no snapshot and no reason" % candidate.url)
                continue
            self.assertTrue(candidate.snapshot.content_hash.startswith("sha256:"))
            self.assertTrue(candidate.snapshot.text)
            self.assertEqual(candidate.snapshot.fetched_at, NOW)

    def test_a_passage_is_extracted_for_admissible_items(self):
        outcome = pipeline(fx.SEARCH_RESULTS)
        for candidate in outcome.admissible:
            self.assertTrue(candidate.passage)
            self.assertLessEqual(len(candidate.passage), 520)

    def test_every_candidate_carries_the_query_that_found_it(self):
        outcome = pipeline(fx.SEARCH_RESULTS)
        for candidate in outcome.candidates:
            self.assertTrue(candidate.query)
            self.assertTrue(candidate.intent)

    def test_the_budget_stops_the_search(self):
        budget = QueryBudget(per_case=2)
        outcome = pipeline(fx.SEARCH_RESULTS, budget=budget)
        self.assertEqual(budget.spent(fx.IDENTITY.case_id), 2)
        self.assertTrue(any("budget" in n for n in outcome.notes), outcome.notes)

    def test_a_url_is_fetched_once_across_parameters(self):
        seen = set()
        first = pipeline(fx.SEARCH_RESULTS, seen_urls=seen)
        second = pipeline(fx.SEARCH_RESULTS, seen_urls=seen)
        self.assertTrue(first.candidates)
        self.assertEqual(second.candidates, [])

    def test_no_search_runs_without_a_confirmed_identity(self):
        client = ScriptedSearchClient(fx.SEARCH_RESULTS)
        outcome = run_research(
            "ADVERSE_DEVELOPMENTS", fx.EVIDENCE_CONFIG, fx.UNCONFIRMED_IDENTITY,
            client, ScriptedFetcher(fx.PAGES), NOW)
        self.assertEqual(client.calls, [])
        self.assertTrue(any("not confirmed" in n for n in outcome.notes))

    def test_a_disabled_parameter_runs_no_search(self):
        client = ScriptedSearchClient(fx.SEARCH_RESULTS)
        outcome = run_research(
            "ADVERSE_DEVELOPMENTS", dict(fx.EVIDENCE_CONFIG,
                                         web_search_enabled=False),
            fx.IDENTITY, client, ScriptedFetcher(fx.PAGES), NOW)
        self.assertEqual(client.calls, [])
        self.assertEqual(outcome.candidates, [])


class HtmlExtraction(unittest.TestCase):
    def test_script_and_style_content_is_dropped(self):
        from research.fetch import extract
        title, text, _ = extract(
            "<html><head><title>T</title><style>body{color:red}</style></head>"
            "<body><script>var x=1</script><p>Real content</p></body></html>")
        self.assertEqual(title, "T")
        self.assertEqual(text, "Real content")
        self.assertNotIn("var x", text)

    def test_malformed_html_does_not_raise(self):
        from research.fetch import extract
        title, text, _ = extract("<html><body><p>unclosed <div>nested")
        self.assertIn("unclosed", text)

    def test_a_published_date_is_read_from_meta(self):
        from research.fetch import extract
        _, _, date = extract(
            '<html><head><meta property="article:published_time" '
            'content="2026-02-14"></head><body>x</body></html>')
        self.assertEqual(date, "2026-02-14")


if __name__ == "__main__":
    unittest.main()
