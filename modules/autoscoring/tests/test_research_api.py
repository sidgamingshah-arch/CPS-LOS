"""Web research through the live app.

The rule under test: only an ADMISSIBLE candidate becomes an evidence_item.
Everything else is persisted with its verdict and reason, visible to the analyst
and invisible to `minimum_evidence_items`.
"""
import json
import os
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import web_research as wfx
from api import db, repo, research_service, service
from api.service import ServiceError
from api.view import case_payload
from research import QueryBudget, ScriptedFetcher, ScriptedSearchClient, UrlPolicy
from seed_db import seed

NOW = "2026-08-27T09:00:00Z"


def provider(results=None, max_fetch=20):
    return (ScriptedSearchClient(results or wfx.SEARCH_RESULTS),
            ScriptedFetcher(wfx.PAGES, policy=UrlPolicy(resolver=wfx.resolver)))


class Base(unittest.TestCase):
    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = seed(self.conn)

    def confirm_identity(self, **overrides):
        fields = {
            "legal_name": wfx.IDENTITY.legal_name,
            "registration_number": wfx.IDENTITY.registration_number,
            "official_domain": wfx.IDENTITY.official_domain,
            "registered_city": wfx.IDENTITY.registered_city,
            "trading_names": list(wfx.IDENTITY.trading_names),
            "director_names": list(wfx.IDENTITY.director_names),
            "confirm": True,
        }
        fields.update(overrides)
        return research_service.resolve_identity(
            self.conn, self.case_id, fields, "analyst.sshah", NOW)

    def run_research(self, parameter="ADVERSE_DEVELOPMENTS", results=None):
        client, fetcher = provider(results)
        return research_service.run_for_parameter(
            self.conn, self.case_id, parameter, "analyst.sshah", NOW,
            search_client=client, fetcher=fetcher, budget=QueryBudget())


class IdentityGate(Base):
    def test_research_is_refused_before_the_identity_is_confirmed(self):
        with self.assertRaises(ServiceError) as ctx:
            self.run_research()
        self.assertEqual(ctx.exception.code, "identity_unconfirmed")

    def test_resolving_without_confirming_is_still_not_enough(self):
        self.confirm_identity(confirm=False)
        identity = research_service.get_identity(self.conn, self.case_id)
        self.assertFalse(identity.confirmed)
        with self.assertRaises(ServiceError) as ctx:
            self.run_research()
        self.assertEqual(ctx.exception.code, "identity_unconfirmed")

    def test_confirmation_records_who_and_when(self):
        self.confirm_identity()
        identity = research_service.get_identity(self.conn, self.case_id)
        self.assertEqual(identity.confirmed_by, "analyst.sshah")
        self.assertEqual(identity.confirmed_at, NOW)

    def test_the_actor_is_canonicalised(self):
        research_service.resolve_identity(
            self.conn, self.case_id, {"confirm": True}, "Analyst.SShah", NOW)
        identity = research_service.get_identity(self.conn, self.case_id)
        self.assertEqual(identity.confirmed_by, "analyst.sshah")

    def test_identity_defaults_from_the_case(self):
        research_service.resolve_identity(self.conn, self.case_id, {}, "a", NOW)
        identity = research_service.get_identity(self.conn, self.case_id)
        case = repo.get_case(self.conn, self.case_id)
        self.assertEqual(identity.legal_name, case["borrower_name"])
        self.assertEqual(identity.registration_number, case["reg_no"])


class OptIn(Base):
    def setUp(self):
        super().setUp()
        self.confirm_identity()

    def test_a_parameter_without_web_search_is_refused(self):
        with self.assertRaises(ServiceError) as ctx:
            self.run_research("MANAGEMENT_EXPERIENCE")
        self.assertEqual(ctx.exception.code, "web_search_disabled")

    def test_a_numeric_parameter_is_refused(self):
        with self.assertRaises(ServiceError) as ctx:
            self.run_research("TOL_TNW")
        self.assertEqual(ctx.exception.code, "web_search_disabled")

    def test_an_unknown_parameter_is_404(self):
        with self.assertRaises(ServiceError) as ctx:
            self.run_research("NO_SUCH_PARAMETER")
        self.assertEqual(ctx.exception.status, 404)

    def test_no_provider_configured_is_501_not_a_silent_empty_result(self):
        with self.assertRaises(ServiceError) as ctx:
            research_service.run_for_parameter(
                self.conn, self.case_id, "ADVERSE_DEVELOPMENTS", "a", NOW)
        self.assertEqual(ctx.exception.code, "no_search_provider")


class OnlyAdmissibleBecomesEvidence(Base):
    def setUp(self):
        super().setUp()
        self.confirm_identity()
        self.before = {e["id"] for e in repo.evidence(self.conn, self.case_id)}
        self.outcome = self.run_research()

    def _new_evidence(self):
        return [e for e in repo.evidence(self.conn, self.case_id)
                if e["id"] not in self.before]

    def test_admissible_candidates_become_evidence(self):
        new = self._new_evidence()
        self.assertEqual(len(new), self.outcome["counts"]["admissible"])
        self.assertGreater(len(new), 0)

    def test_no_inadmissible_candidate_became_evidence(self):
        rows = research_service.candidates_for(self.conn, self.case_id)
        for row in rows:
            if row["verdict"] == "admissible":
                self.assertIsNotNone(row["evidence_item_id"], row["url"])
            else:
                self.assertIsNone(row["evidence_item_id"],
                                  "%s (%s) became evidence"
                                  % (row["url"], row["verdict"]))

    def test_web_evidence_carries_a_web_source_ref(self):
        for item in self._new_evidence():
            ref = repo.db.one(self.conn,
                              "SELECT * FROM source_ref WHERE id = ?",
                              (item["source_ref_id"],))
            self.assertEqual(ref["kind"], "web")
            self.assertTrue(ref["url"])
            self.assertTrue(ref["accessed_at"])

    def test_the_admissibility_reason_is_stored_on_the_evidence(self):
        for item in self._new_evidence():
            self.assertTrue(item["admissibility_reason"])

    def test_a_snapshot_is_persisted_for_every_fetched_page(self):
        snapshots = db.rows(self.conn,
                            "SELECT * FROM web_snapshot WHERE case_id = ?",
                            (self.case_id,))
        self.assertTrue(snapshots)
        for snapshot in snapshots:
            self.assertTrue(snapshot["content_hash"].startswith("sha256:"))
            self.assertTrue(snapshot["html"])
            self.assertEqual(snapshot["fetched_at"], NOW)

    def test_every_query_and_raw_response_is_persisted(self):
        queries = db.rows(self.conn,
                          "SELECT * FROM search_query WHERE case_id = ?",
                          (self.case_id,))
        self.assertTrue(queries)
        for query in queries:
            self.assertTrue(query["query_text"])
            self.assertTrue(query["intent"])
            self.assertEqual(query["provider"], "scripted")

    def test_research_tables_are_append_only(self):
        for table in ("search_query", "web_snapshot", "web_candidate"):
            with self.assertRaises(Exception, msg=table):
                self.conn.execute("DELETE FROM %s" % table)

    def test_no_url_is_fetched_twice_across_runs(self):
        """A run stops at its fetch cap, so a second run legitimately reaches URLs
        the first never opened. What must not happen is re-fetching one."""
        first = {c["url"] for c in self.outcome["candidates"]}
        second = {c["url"] for c in self.run_research()["candidates"]}
        self.assertEqual(first & second, set(),
                         "these URLs were fetched twice: %s" % (first & second))

    def test_a_second_run_continues_rather_than_repeating(self):
        rows = research_service.candidates_for(self.conn, self.case_id)
        urls = [r["url"] for r in rows]
        self.assertEqual(len(urls), len(set(urls)),
                         "a URL was recorded as a candidate twice")


class CollisionSetThroughTheApi(Base):
    """§12's acceptance criterion, at the service boundary rather than in isolation."""

    def setUp(self):
        super().setUp()
        self.confirm_identity()

    def test_no_collision_becomes_evidence(self):
        before = {e["id"] for e in repo.evidence(self.conn, self.case_id)}
        outcome = self.run_research(results=wfx.COLLISION_ONLY_RESULTS)
        after = [e for e in repo.evidence(self.conn, self.case_id)
                 if e["id"] not in before]
        self.assertEqual(outcome["counts"].get("admissible", 0), 0)
        self.assertEqual(after, [], "a collision reached the ledger")

    def test_collisions_are_still_visible_to_the_analyst(self):
        self.run_research(results=wfx.COLLISION_ONLY_RESULTS)
        payload = case_payload(self.conn, self.case_id)
        self.assertTrue(payload["web_candidates"])
        for candidate in payload["web_candidates"]:
            self.assertNotEqual(candidate["verdict"], "admissible")
            self.assertTrue(candidate["reason"])


class HostileUrls(Base):
    def setUp(self):
        super().setUp()
        self.confirm_identity()

    def test_ssrf_urls_from_a_search_result_are_refused(self):
        """The URL comes from outside, so fetching it naively is an SSRF primitive."""
        results = {'"acme speciality chemicals limited" regulatory action': [
            {"url": u, "title": "hostile", "snippet": ""} for u in wfx.SSRF_PAGES]}
        outcome = self.run_research(results=results)
        self.assertEqual(outcome["counts"].get("admissible", 0), 0)
        errors = [c for c in outcome["candidates"] if c["error"]]
        self.assertEqual(len(errors), len(wfx.SSRF_PAGES))
        for candidate in errors:
            self.assertIn("non-public", candidate["error"])
        snapshots = db.rows(self.conn,
                            "SELECT * FROM web_snapshot WHERE case_id = ?",
                            (self.case_id,))
        self.assertEqual(snapshots, [], "a refused fetch stored a snapshot")

    def test_a_refused_fetch_is_still_recorded_as_a_candidate(self):
        results = {'"acme speciality chemicals limited" regulatory action': [
            {"url": u, "title": "hostile", "snippet": ""} for u in wfx.SSRF_PAGES]}
        self.run_research(results=results)
        rows = research_service.candidates_for(self.conn, self.case_id)
        self.assertEqual(len(rows), len(wfx.SSRF_PAGES))
        for row in rows:
            self.assertEqual(row["verdict"], "error")
            self.assertIsNone(row["evidence_item_id"])


class PublishedCaseIsClosed(Base):
    def test_research_is_refused_on_a_published_case(self):
        self.confirm_identity()
        for code, option in [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
                             ("ADVERSE_DEVELOPMENTS", "A"),
                             ("MANAGEMENT_EXPERIENCE", "B"),
                             ("CUSTOMER_CONCENTRATION", "B"),
                             ("ACCOUNT_CONDUCT", "B")]:
            service.record_decision(self.conn, self.case_id, code, "modify", option,
                                    "analyst.a", "", NOW)
        service.publish(self.conn, self.case_id, "head.b", NOW)
        with self.assertRaises(ServiceError) as ctx:
            self.run_research()
        self.assertEqual(ctx.exception.code, "case_published")


if __name__ == "__main__":
    unittest.main()


class PayloadForTheUi(Base):
    """The fields the analyst screen needs to render candidates honestly."""

    def setUp(self):
        super().setUp()
        self.confirm_identity()
        self.run_research()
        self.payload = case_payload(self.conn, self.case_id)

    def test_web_evidence_carries_its_own_provenance(self):
        """A web item has no page number. Rendering one would be a lie."""
        web = [e for e in self.payload["evidence"] if e["source_kind"] == "web"]
        self.assertTrue(web)
        for item in web:
            self.assertIsNone(item["page_no"])
            self.assertIsNone(item["document_id"])
            self.assertIsNone(item["page_text"])
            self.assertTrue(item["source_url"])
            self.assertTrue(item["publisher"])
            self.assertTrue(item["accessed_at"])
            self.assertTrue(item["admissibility_reason"])

    def test_document_evidence_still_carries_a_page_anchor(self):
        docs = [e for e in self.payload["evidence"] if e["source_kind"] == "doc"]
        self.assertTrue(docs)
        for item in docs:
            self.assertIsNotNone(item["page_no"])
            self.assertTrue(item["page_text"])

    def test_candidates_are_attached_to_their_parameter(self):
        assessment = self.payload["assessments"]["ADVERSE_DEVELOPMENTS"]
        self.assertTrue(assessment["candidates"])
        for candidate in assessment["candidates"]:
            self.assertEqual(candidate["parameter_code"], "ADVERSE_DEVELOPMENTS")

    def test_no_admissible_item_appears_as_a_candidate(self):
        """An admitted item is evidence. Showing it twice would double-count it in
        the reader's head even though the engine counts it once."""
        for assessment in self.payload["assessments"].values():
            for candidate in assessment.get("candidates") or []:
                self.assertNotEqual(candidate["verdict"], "admissible")

    def test_every_candidate_carries_a_reason(self):
        for candidate in self.payload["web_candidates"]:
            self.assertTrue(candidate["reason"] or candidate["error"],
                            "%s has no explanation" % candidate["url"])

    def test_evidence_added_after_the_assessment_is_flagged(self):
        """A recommendation that predates evidence in the ledger has to say so."""
        assessment = self.payload["assessments"]["ADVERSE_DEVELOPMENTS"]
        self.assertTrue(assessment["new_since_assessment"])
        for item_id in assessment["new_since_assessment"]:
            self.assertNotIn(item_id, assessment["offered_ids"])
            self.assertIn(item_id, assessment["available_ids"])

    def test_a_parameter_untouched_by_research_has_nothing_new(self):
        assessment = self.payload["assessments"]["MANAGEMENT_EXPERIENCE"]
        self.assertEqual(assessment["new_since_assessment"], [])
        self.assertEqual(assessment["candidates"], [])

    def test_identity_is_in_the_payload(self):
        identity = self.payload["identity"]
        self.assertTrue(identity["confirmed"])
        self.assertEqual(identity["confirmed_by"], "analyst.sshah")
        self.assertIn("registration_number", identity["available_corroborators"])

    def test_available_evidence_respects_the_parameter_tier_floor(self):
        """GOVERNANCE requires tier 2; a tier 3 web item must not appear for it."""
        governance = self.payload["assessments"]["GOVERNANCE"]
        by_id = {e["id"]: e for e in self.payload["evidence"]}
        for item_id in governance["available_ids"]:
            self.assertLessEqual(int(by_id[item_id]["tier"]), 2)
