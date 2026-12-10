"""The cross-case screens: portfolio, peers and model governance.

The screens most tempting to fill with plausible numbers, so most of what is
asserted here is that they do not. The design handoff these were built from
ships sample data with an outlook on every grade and a Gini on every
scorecard; this system produces neither, and a fabricated one on a screen an
auditor reads would be worse than a visible gap.
"""
import json
import os
import threading
import unittest

from tests.helpers import ROOT, ApiClient, seed_users

from api import (
    db, intake_service as intake, portfolio_service as ps, repo, server,
    service,
)

NOW = "2026-09-12T10:00:00Z"
SME = "SME_MANUFACTURING_V1"


def fresh():
    conn = db.connect(":memory:")
    db.initialise(conn)
    return conn


def opened(conn, name="Widget Works", model="CORP_V1", **over):
    body = {"borrower_name": name, "model_code": model,
            "assessment_date": "2026-09-10"}
    body.update(over)
    return intake.create_case(conn, body, "analyst.a", NOW)["case"]["id"]


class GradeBuckets(unittest.TestCase):
    def test_the_longest_prefix_wins(self):
        """AA must not match as A, or the distribution puts every AA entity
        in the A column."""
        self.assertEqual(ps.bucket_of("AAA"), "AAA")
        self.assertEqual(ps.bucket_of("AA-"), "AA")
        self.assertEqual(ps.bucket_of("A+"), "A")
        self.assertEqual(ps.bucket_of("BBB-"), "BBB")
        self.assertEqual(ps.bucket_of("BB+"), "BB")

    def test_a_scale_that_is_not_lettered_has_no_bucket(self):
        """SME1..SME13 would otherwise all land in the C bucket by prefix, or
        worse, be forced into one. None means "chart it as itself"."""
        for grade in ("SME1", "SME7", "SME13"):
            self.assertIsNone(ps.bucket_of(grade), grade)

    def test_the_median_is_by_scale_position_not_alphabetical(self):
        self.assertEqual(ps._median_grade(["A", "BBB", "AA", "BB", "A"]), "A")
        self.assertIsNone(ps._median_grade([]))
        self.assertIsNone(ps._median_grade(["SME3", "SME9"]))


class ThePreviousGrade(unittest.TestCase):
    """A rating is stored on every decision, so "the previous grade" is not
    "the previous row"."""

    def rows(self, *grades):
        return [{"final_grade": g} for g in grades]

    def test_repeats_are_skipped(self):
        """Three successive stores of A would otherwise make previous equal
        current and hide a real migration two stores back."""
        self.assertEqual(ps._previous_grade(self.rows("BBB", "A", "A", "A")),
                         "BBB")

    def test_a_single_rating_has_no_previous(self):
        self.assertIsNone(ps._previous_grade(self.rows("A")))
        self.assertIsNone(ps._previous_grade([]))

    def test_no_movement_means_no_previous(self):
        self.assertIsNone(ps._previous_grade(self.rows("A", "A")))


class ConfidenceIsAggregatedOnce(unittest.TestCase):
    def setUp(self):
        self.conn = fresh()
        self.case_id = opened(self.conn)

    def test_not_measured_is_none_and_not_zero(self):
        """A screen rendering 0% for "not measured" would read as a
        catastrophic case rather than an unassessed one."""
        summary = ps.confidence_summary(self.conn, self.case_id)
        self.assertIsNone(summary["mean"])
        self.assertEqual(summary["measured"], 0)
        self.assertEqual(summary["flagged_count"], 0)

    def test_the_threshold_decides_what_is_flagged(self):
        from assessment.llm import ScriptedClient
        from api import assessment_service
        assessment_service.assess(self.conn, self.case_id, "analyst.a", NOW,
                                  client=ScriptedClient({}))
        # Nothing carries a confidence with no client payload, so the flag
        # count is zero at every threshold -- which is the honest answer, and
        # the test that a missing confidence is never treated as a low one.
        for t in (0.5, 0.95):
            self.assertEqual(
                ps.confidence_summary(self.conn, self.case_id, t)["flagged_count"],
                0)


class ThePortfolio(unittest.TestCase):
    def setUp(self):
        self.conn = fresh()

    def test_an_empty_portfolio_says_so_rather_than_showing_zeroes(self):
        out = ps.portfolio(self.conn)
        self.assertEqual(out["totals"]["entities"], 0)
        self.assertIsNone(out["totals"]["median_grade"])
        self.assertTrue(any("No cases yet" in g for g in out["not_available"]))

    def test_it_names_every_entity_with_no_industry(self):
        """An entity with no industry is in no peer set, and the portfolio
        says how many rather than leaving the column blank."""
        opened(self.conn, "No Industry Co")
        out = ps.portfolio(self.conn)
        self.assertTrue(any("Industry is not set on 1 of 1" in g
                            for g in out["not_available"]), out["not_available"])

    def test_it_always_says_grades_carry_no_outlook(self):
        """The design puts an outlook on every grade. This engine does not
        produce one, and the gap is stated on every read rather than once in
        a document nobody opens."""
        out = ps.portfolio(self.conn)
        self.assertTrue(any("Outlook" in g for g in out["not_available"]))

    def test_an_unrated_case_needs_attention(self):
        opened(self.conn, "Unrated Co")
        out = ps.portfolio(self.conn)
        self.assertEqual([r["reason"] for r in out["attention"]],
                         ["not yet rated"])

    def test_the_grade_ordinal_travels_with_the_grade(self):
        """Sent so a screen can colour a non-lettered grade without reading
        the scale itself."""
        case_id = opened(self.conn, "Rated Co")
        service.store_rating(self.conn, case_id, "test", "test", NOW)
        row = ps.case_row(self.conn, repo.get_case(self.conn, case_id))
        if row["grade"]:
            self.assertIsNotNone(row["scale_size"])
            self.assertIsInstance(row["grade_ordinal"], int)

    def test_a_sme_case_and_a_corporate_case_coexist(self):
        opened(self.conn, "Corp Co", "CORP_V1")
        opened(self.conn, "Sme Co", SME)
        out = ps.portfolio(self.conn)
        self.assertEqual(out["totals"]["entities"], 2)
        self.assertEqual(len(out["rows"]), 2)


class Peers(unittest.TestCase):
    def setUp(self):
        self.conn = fresh()

    def test_an_entity_with_no_industry_has_no_peer_set(self):
        """Rather than comparing it to everything, which is what a missing
        criterion silently becomes."""
        case_id = opened(self.conn, "No Industry Co")
        out = ps.peers(self.conn, case_id)
        self.assertEqual(out["peers"], [])
        self.assertTrue(any("no industry set" in g
                            for g in out["not_available"]))

    def test_an_industry_of_one_says_there_is_nothing_to_compare(self):
        case_id = opened(self.conn, "Only One", industry="Cement")
        out = ps.peers(self.conn, case_id)
        self.assertTrue(any("No other rated entity" in g
                            for g in out["not_available"]),
                        out["not_available"])

    def test_only_the_same_industry_is_in_the_set(self):
        subject = opened(self.conn, "Cement A", industry="Cement")
        opened(self.conn, "Cement B", industry="Cement")
        opened(self.conn, "Pharma C", industry="Pharma")
        out = ps.peers(self.conn, subject)
        self.assertEqual([p["entity"] for p in out["peers"]], ["Cement B"])

    def test_the_criteria_the_design_offers_and_this_does_not_are_named(self):
        case_id = opened(self.conn, "Cement A", industry="Cement")
        out = ps.peers(self.conn, case_id)
        joined = " ".join(out["not_available"])
        self.assertIn("region", joined)
        self.assertIn("custom peer-set editor", joined)

    def test_an_unknown_case_is_a_404(self):
        with self.assertRaises(service.NotFound):
            ps.peers(self.conn, "CASE-NOPE")


class ModelGovernance(unittest.TestCase):
    def setUp(self):
        self.conn = fresh()
        self.case_id = opened(self.conn)

    def test_gini_ks_and_psi_are_refused_with_the_reason(self):
        """They are measured against realised defaults over a performance
        window. There is no outcome table here, so there is no honest number
        -- and a plausible 0.71 on a governance screen is the worst possible
        thing to invent."""
        out = ps.model_governance(self.conn)
        joined = " ".join(out["not_available"])
        for name in ("Gini", "KS", "PSI"):
            self.assertIn(name, joined)
        self.assertIn("realised defaults", joined)
        self.assertIn("is computable", joined)   # "none of the three is computable"
        # And no FIELD carries one, anywhere in the payload -- a name in the
        # refusal text is the only place any of the three may appear.
        for key in ("gini", "ks_statistic", "psi", "ks", "accuracy_ratio"):
            self.assertNotIn(key, out, key)
        for version in out["versions"]:
            for key in ("gini", "ks", "psi"):
                self.assertNotIn(key, version, key)

    def test_it_names_what_is_measured_instead(self):
        out = ps.model_governance(self.conn)
        joined = " ".join(out["not_available"])
        self.assertIn("agreement with", joined)
        self.assertIn("citation validity", joined)

    def test_the_absence_of_an_approval_chain_is_stated(self):
        """The design's screen 9 has a two-signature chain. This product
        gates a revision on a MEASUREMENT instead, by decision."""
        out = ps.model_governance(self.conn)
        joined = " ".join(out["not_available"])
        self.assertIn("no approval chain", joined.lower())
        self.assertIn("shadow run", joined)
        self.assertIn("four-eyes", joined)

    def test_the_override_rate_is_none_with_no_decisions(self):
        """Not zero: no decisions means the rate is not measured, and 0%
        would read as "nobody ever overrides"."""
        out = ps.model_governance(self.conn)
        self.assertIsNone(out["override_rate"])
        self.assertEqual(out["decision_total"], 0)

    def test_the_override_state_is_derived_not_stored(self):
        """override_request has no status column: the state is the shape of
        the row. A status column could disagree with the three fields and
        then there would be two answers to "is this override live"."""
        out = ps.model_governance(self.conn)
        self.assertEqual(out["grade_overrides"], {})
        with open(os.path.join(ROOT, "api", "db.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        block = source.split("CREATE TABLE IF NOT EXISTS override_request")[1]
        self.assertNotIn("status", block.split(");")[0])

    def test_the_published_revision_is_listed(self):
        out = ps.model_governance(self.conn, "CORP_V1")
        self.assertEqual(len(out["versions"]), 1)
        self.assertEqual(out["versions"][0]["status"], "published")
        self.assertEqual(out["versions"][0]["revision"], 1)


class EffectiveWeight(unittest.TestCase):
    """The bug this closes: the result screen showed a pillar weight column
    that summed to 200%. On the group path a silo's weight is its share
    WITHIN its group, and four corporate silos read 45/55/55/45."""

    def setUp(self):
        self.conn = fresh()

    def weights(self, model):
        case_id = opened(self.conn, "W", model)
        from api import view
        payload = view.case_payload(self.conn, case_id)
        return {s["code"]: s["effective_weight"] for s in payload["silos"]}

    def test_the_group_path_weights_sum_to_one(self):
        out = self.weights("CORP_V1")
        self.assertAlmostEqual(sum(out.values()), 1.0, places=6)
        # 0.45 within financial x 0.55 financial
        self.assertAlmostEqual(out["LEVERAGE"], 0.2475, places=6)

    def test_the_tree_path_weights_sum_to_one(self):
        out = self.weights(SME)
        scored = {k: v for k, v in out.items() if v is not None}
        self.assertAlmostEqual(sum(scored.values()), 1.0, places=6)
        self.assertAlmostEqual(scored["IR_COMPANY"], 0.10, places=6)
        # 0.35 financial x 0.5 past
        self.assertAlmostEqual(scored["FR_PAST"], 0.175, places=6)

    def test_a_pillar_with_no_single_share_is_none_not_a_guess(self):
        """The multiplier silo contributes no weighted score, and the support
        scorecards are not in `primary`. None says so; a number would be
        made up."""
        out = self.weights(SME)
        self.assertIsNone(out["FR_MODIFIERS"])
        self.assertIsNone(out["PARENT_SUPPORT"])


class OverHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_portfolio.db")
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        seed_users(conn)
        intake.create_case(conn, {"borrower_name": "Cement A",
                                  "model_code": "CORP_V1",
                                  "industry": "Cement",
                                  "exposure_cr": 1240,
                                  "assessment_date": "2026-09-10"},
                           "analyst.a", NOW)
        conn.commit()
        conn.close()
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_the_three_endpoints_answer(self):
        client = ApiClient(self.port, "analyst.a")
        for path in ("/api/portfolio", "/api/admin/models"):
            status, body = client.call("GET", path)
            self.assertEqual(status, 200, (path, body))
            self.assertIn("not_available", body)
        cases = client.call("GET", "/api/cases")[1]["cases"]
        status, body = client.call(
            "GET", "/api/peers/%s" % cases[0]["id"])
        self.assertEqual(status, 200, body)
        self.assertIn("not_available", body)

    def test_the_industry_and_exposure_reach_the_portfolio(self):
        client = ApiClient(self.port, "analyst.a")
        row = client.call("GET", "/api/portfolio")[1]["rows"][0]
        self.assertEqual(row["industry"], "Cement")
        self.assertEqual(row["exposure_cr"], 1240)

    def test_a_threshold_outside_the_range_is_refused(self):
        client = ApiClient(self.port, "analyst.a")
        for bad in ("2", "0.1", "nope", "-1"):
            status, _ = client.call("GET", "/api/portfolio?threshold=%s" % bad)
            self.assertEqual(status, 400, bad)

    def test_a_threshold_inside_the_range_is_honoured(self):
        client = ApiClient(self.port, "analyst.a")
        status, body = client.call("GET", "/api/portfolio?threshold=0.9")
        self.assertEqual(status, 200)
        self.assertEqual(body["threshold"], 0.9)

    def test_these_reads_still_need_a_session(self):
        client = ApiClient(self.port, username=None)
        for path in ("/api/portfolio", "/api/admin/models", "/api/peers/X"):
            self.assertEqual(client.call("GET", path)[0], 401, path)


class TheSpaFallback(unittest.TestCase):
    """A pasted evidence link must resolve. The handoff's reason: a citation
    that cannot be pasted into an email loses most of its value."""

    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_spa.db")
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        seed_users(conn)
        conn.commit()
        conn.close()
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_a_deep_link_serves_the_app_shell(self):
        client = ApiClient(self.port, username=None)
        for path in ("/portfolio", "/entities/CASE-1",
                     "/assessments/CASE-1", "/assessments/CASE-1/audit",
                     "/peers/CASE-1", "/scorecards/CASE-1", "/admin/models",
                     "/new", "/evals"):
            status, body = client.call("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn("/dist/assets/", body["raw"], path)

    def test_it_is_a_closed_prefix_list_not_a_catch_all(self):
        """A catch-all would answer 200 for every mistyped URL and turn a
        missing asset into a silent blank page."""
        client = ApiClient(self.port, username=None)
        for path in ("/nope", "/dist/assets/missing.js", "/portfolioo"):
            self.assertNotEqual(client.call("GET", path)[0], 200, path)

    def test_the_api_is_not_swallowed_by_the_fallback(self):
        client = ApiClient(self.port, username=None)
        status, body = client.call("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "no_route")


if __name__ == "__main__":
    unittest.main()
