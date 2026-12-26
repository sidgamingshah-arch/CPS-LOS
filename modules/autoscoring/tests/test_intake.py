"""Case intake: the model catalogue, opening a case, feeding its ledger.

Until this existed the only thing that created a case was `scripts/seed_db.py`,
so every screen in the app had only ever been seen against a case that already
had documents, evidence and a confirmed financial submission. Half of what is
asserted here is about the OTHER state -- the one every case is in for its first
few minutes.
"""
import json
import os
import threading
import unittest

from tests.helpers import ROOT, ApiClient, seed_users

from api import (
    assessment_service, config_service, db, intake_service as intake, repo,
    server, service, view,
)
from api.service import NotFound
from config.loader import config_hash

SME = "SME_MANUFACTURING_V1"
NOW = "2026-09-10T10:00:00Z"

PAGES = [
    {"page_no": 1, "text": "WIDGET WORKS PRIVATE LIMITED\nAnnual Report."},
    {"page_no": 2, "text": "The Board comprises five directors, of whom two "
                           "are independent."},
]


def fresh():
    conn = db.connect(":memory:")
    db.initialise(conn)
    return conn


def opened(conn, model=SME, **over):
    body = {"borrower_name": "Widget Works Private Limited",
            "model_code": model, "assessment_date": "2026-09-10"}
    body.update(over)
    return intake.create_case(conn, body, "analyst.a", NOW)


class TheModelCatalogue(unittest.TestCase):
    def setUp(self):
        self.conn = fresh()
        self.models = {m["model_code"]: m
                       for m in intake.available_models(self.conn)}

    def test_it_offers_a_model_whose_file_has_never_been_seeded(self):
        """A model with no database row is still selectable -- opening the
        first case under it is what seeds it. Listing only published rows
        would make a new model file unreachable from the UI."""
        self.assertEqual(
            db.rows(self.conn, "SELECT * FROM model_config"), [])
        self.assertIn("CORP_V1", self.models)
        self.assertIn(SME, self.models)
        self.assertEqual(self.models[SME]["source"], "file")
        self.assertIsNone(self.models[SME]["revision"])

    def test_it_states_the_shape_that_tells_two_models_apart(self):
        # The catalogue counts what is SCORED, because that is what an
        # analyst is choosing between. The hidden project branch is
        # reported separately.
        self.assertEqual(self.models[SME]["parameter_count"], 69)
        self.assertEqual(self.models[SME]["silo_count"], 10)
        self.assertEqual(self.models[SME]["grade_count"], 13)
        # Six past ratios are engine-computed now; the catalogue says so,
        # because "how many of these does a model judge" is exactly what an
        # analyst picking a scorecard wants to know.
        self.assertEqual(self.models[SME]["parameter_kinds"],
                         {"ai_qualitative": 40, "ai_measurement": 23,
                          "numeric_derived": 6})
        self.assertEqual(self.models[SME]["hidden_silos"], 6)
        self.assertTrue(self.models[SME]["hidden_note"])
        self.assertEqual(self.models["CORP_V1"]["parameter_count"], 12)

    def test_it_names_the_document_types_the_model_will_read(self):
        self.assertIn("annual_report", self.models[SME]["doc_types"])
        self.assertNotIn("audio_recording", self.models[SME]["doc_types"])

    def test_the_database_wins_once_something_is_published(self):
        opened(self.conn)
        models = {m["model_code"]: m
                  for m in intake.available_models(self.conn)}
        self.assertEqual(models[SME]["source"], "published")
        self.assertEqual(models[SME]["revision"], 1)


class OpeningACase(unittest.TestCase):
    def setUp(self):
        self.conn = fresh()

    def test_it_creates_a_case_under_the_chosen_model(self):
        out = opened(self.conn)
        case = out["case"]
        self.assertEqual(case["model_code"], SME)
        self.assertEqual(case["status"], "in_assessment")
        self.assertEqual(case["assessment_date"], "2026-09-10")
        # 69 SCORED. The file carries 84; the project branch is hidden.
        self.assertEqual(out["parameter_count"], 69)

    def test_it_collapses_whitespace_in_the_borrower_name(self):
        out = opened(self.conn, borrower_name="  Widget   Works  Pvt Ltd ")
        self.assertEqual(out["case"]["borrower_name"], "Widget Works Pvt Ltd")

    def test_the_config_is_frozen_into_the_row_not_referenced(self):
        out = opened(self.conn)
        raw = repo.frozen_config(self.conn, out["case"]["id"])
        self.assertEqual(config_hash(raw), out["case"]["config_hash"])
        effective = config_service.effective_config(
            self.conn, SME, intake._file_config(SME))
        self.assertEqual(config_hash(dict(effective)),
                         out["case"]["config_hash"])

    def test_a_later_revision_cannot_reach_an_existing_case(self):
        """The whole point of the snapshot. Asserted by publishing a changed
        config after the case exists and re-reading what the case computes."""
        first = opened(self.conn)
        before = first["case"]["config_hash"]

        raw = dict(repo.frozen_config(self.conn, first["case"]["id"]))
        silos = json.loads(json.dumps(raw["silos"]))
        silos[0]["parameters"][0]["parameter_definition"] = "changed"
        raw["silos"] = silos
        config_service._insert(self.conn, SME, raw, status="published",
                               revision=2, source="test", notes="",
                               actor="approver", now=NOW, publish_now=True)

        self.assertEqual(
            repo.get_case(self.conn, first["case"]["id"])["config_hash"],
            before)
        second = opened(self.conn)
        self.assertNotEqual(second["case"]["config_hash"], before)

    def test_every_missing_field_is_reported_at_once(self):
        """One at a time makes a person submit three times to learn three
        things."""
        with self.assertRaises(intake.Invalid) as caught:
            intake.create_case(self.conn, {}, "analyst.a", NOW)
        problems = caught.exception.problems
        self.assertEqual(len(problems), 3, problems)
        self.assertTrue(any("borrower_name" in p for p in problems))
        self.assertTrue(any("model_code" in p for p in problems))
        self.assertTrue(any("assessment_date" in p for p in problems))

    def test_a_date_that_is_not_a_date_is_refused(self):
        for bad in ("2026-13-01", "2026-02-30", "10/09/2026", "today",
                    "20226-01-01"):
            with self.assertRaises(intake.Invalid, msg=bad):
                opened(self.conn, assessment_date=bad)

    def test_there_is_no_default_assessment_date(self):
        """It is measured against, not recorded beside: every lookback window
        and the stale-evidence signal use it, so a case that meant `now()`
        would re-date its own evidence on every read."""
        with self.assertRaises(intake.Invalid):
            opened(self.conn, assessment_date="")
        with open(os.path.join(ROOT, "api", "intake_service.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        for clock in ("datetime.now", "utcnow", "time.time", "date.today"):
            self.assertNotIn(clock, source)

    def test_an_unknown_model_is_a_404_not_a_400(self):
        with self.assertRaises(NotFound):
            opened(self.conn, model="NOT_A_MODEL")

    def test_an_entity_type_the_model_does_not_cover_is_refused(self):
        with self.assertRaises(intake.Invalid) as caught:
            opened(self.conn, entity_type="sovereign")
        self.assertIn("domestic_manufacturing_sme", str(caught.exception))

    def test_the_declared_entity_type_is_accepted(self):
        out = opened(self.conn, entity_type="domestic_manufacturing_sme")
        self.assertEqual(out["case"]["model_code"], SME)

    def test_a_duplicate_case_id_is_refused(self):
        opened(self.conn, case_id="CASE-FIXED")
        with self.assertRaises(intake.Invalid):
            opened(self.conn, case_id="CASE-FIXED")

    def test_a_bad_mode_is_refused(self):
        with self.assertRaises(intake.Invalid):
            opened(self.conn, assessment_mode="whatever")

    def test_it_records_an_audit_event_naming_the_frozen_config(self):
        out = opened(self.conn)
        events = repo.audit(self.conn, out["case"]["id"])
        created = [e for e in events if e["action"] == "case.created"]
        self.assertEqual(len(created), 1)
        self.assertEqual(json.loads(created[0]["after_json"])["config_hash"],
                         out["case"]["config_hash"])
        # after_json, not before_json: a case being opened has no prior state,
        # and `at` has to carry the timestamp rather than the payload slot.
        self.assertIsNone(created[0]["before_json"])
        self.assertEqual(created[0]["at"], NOW)


class AnEmptyCaseRenders(unittest.TestCase):
    """The state every case is in for its first few minutes. Before intake
    existed nothing could reach it, and the payload builder had never been
    asked for a case with no financial submission."""

    def setUp(self):
        self.conn = fresh()

    def check(self, model, parameters):
        out = opened(self.conn, model=model)
        payload = view.case_payload(self.conn, out["case"]["id"])
        self.assertEqual(len(payload["assessments"]), parameters)
        self.assertIsNone(payload["rating"]["final_grade"])
        self.assertFalse(payload["rating"]["publishable"])
        self.assertTrue(payload["rating"]["blockers"])
        self.assertEqual(payload["documents"], [])
        self.assertEqual(payload["evidence"], [])
        return payload

    def test_a_new_sme_case_renders_every_scored_parameter(self):
        payload = self.check(SME, 69)
        self.assertEqual(len(payload["silos"]), 10)

    def test_a_new_corporate_case_renders_too(self):
        self.check("CORP_V1", 12)

    def test_financials_is_absent_rather_than_an_object_shaped_like_one(self):
        """It used to be `{"submission_id": None, ..., "period": None}`, which
        is truthy: the screen checked for a submission, saw yes, and then read
        a null period. That crashed the whole app on the first real case."""
        payload = self.check(SME, 69)
        self.assertIsNone(payload["financials"])


class AddingADocument(unittest.TestCase):
    def setUp(self):
        self.conn = fresh()
        self.case_id = opened(self.conn)["case"]["id"]

    def add(self, **over):
        body = {"doc_type": "annual_report", "filename": "ww-ar-2026.pdf",
                "pages": PAGES}
        body.update(over)
        return intake.add_document(self.conn, self.case_id, body,
                                   "analyst.a", NOW)

    def test_it_stores_the_pages_and_mints_a_citable_location_for_each(self):
        """Evidence cites a source_ref, so a page with none can never be
        quoted. Minting them lazily would mean two code paths that both have
        to agree on what a citable location is."""
        out = self.add()
        self.assertEqual(out["document"]["page_count"], 2)
        self.assertEqual(len(out["source_refs"]), 2)
        self.assertEqual([r["page_no"] for r in out["source_refs"]], [1, 2])
        refs = db.rows(self.conn,
                       "SELECT * FROM source_ref WHERE case_id = ?",
                       (self.case_id,))
        self.assertEqual({r["kind"] for r in refs}, {"doc"})

    def test_the_page_text_is_retrievable_for_quote_verification(self):
        """What the whole upload is for: the validation chain re-finds a quote
        in the stored page, and an answer whose quote is not there is
        refused."""
        out = self.add()
        ref = out["source_refs"][1]["source_ref_id"]
        text = repo.page_text(self.conn, self.case_id, ref)
        self.assertIn("five directors", text)

    def test_pages_are_stored_in_order_whatever_order_they_arrive_in(self):
        out = self.add(pages=list(reversed(PAGES)))
        rows = db.rows(self.conn, """
            SELECT page_no FROM doc_page WHERE document_id = ?
            ORDER BY page_no""", (out["document"]["id"],))
        self.assertEqual([r["page_no"] for r in rows], [1, 2])

    def test_the_hash_is_of_the_text_so_the_same_document_hashes_the_same(self):
        """The fixture used the row id, which made the column decorative."""
        first, second = self.add(), self.add(filename="a-copy.pdf")
        self.assertEqual(first["document"]["content_hash"],
                         second["document"]["content_hash"])
        third = self.add(pages=[{"page_no": 1, "text": "different"}])
        self.assertNotEqual(third["document"]["content_hash"],
                            first["document"]["content_hash"])

    def test_two_pages_numbered_the_same_are_refused(self):
        with self.assertRaises(intake.Invalid) as caught:
            self.add(pages=[{"page_no": 1, "text": "a"},
                            {"page_no": 1, "text": "b"}])
        self.assertIn("unlocatable", str(caught.exception))

    def test_a_page_with_no_text_is_refused(self):
        for empty in ("", "   ", "\n\t"):
            with self.assertRaises(intake.Invalid):
                self.add(pages=[{"page_no": 1, "text": empty}])

    def test_no_pages_at_all_is_refused(self):
        for bad in ([], None, "text", {}):
            with self.assertRaises(intake.Invalid):
                self.add(pages=bad)

    def test_a_page_number_below_one_is_refused(self):
        with self.assertRaises(intake.Invalid):
            self.add(pages=[{"page_no": 0, "text": "a"}])

    def test_a_boolean_page_number_is_refused(self):
        """isinstance(True, int) is True in Python, so a JSON `true` would sail
        through a plain int check and be stored as page 1."""
        with self.assertRaises(intake.Invalid):
            self.add(pages=[{"page_no": True, "text": "a"}])

    def test_a_doc_type_that_is_not_an_allowed_sources_value_is_refused(self):
        for bad in ("Annual Report", "annual report", "ANNUAL_REPORT", ""):
            with self.assertRaises(intake.Invalid, msg=bad):
                self.add(doc_type=bad)

    def test_an_inert_doc_type_is_stored_rather_than_refused(self):
        """A document no parameter admits is not invalid, it is unread. The
        next config revision may well admit it, and refusing it would make an
        analyst fight the form over a real file."""
        out = self.add(doc_type="board_minutes")
        self.assertEqual(out["document"]["doc_type"], "board_minutes")

    def test_a_bad_date_or_basis_is_refused(self):
        with self.assertRaises(intake.Invalid):
            self.add(reporting_date="31-03-2026")
        with self.assertRaises(intake.Invalid):
            self.add(consolidation="whichever")

    def test_a_published_case_takes_no_more_documents(self):
        repo.set_case_status(self.conn, self.case_id, "published")
        with self.assertRaises(Exception) as caught:
            self.add()
        self.assertEqual(getattr(caught.exception, "status", None), 409)

    def test_a_document_on_a_case_that_does_not_exist_is_a_404(self):
        with self.assertRaises(NotFound):
            intake.add_document(self.conn, "CASE-NOPE",
                                {"doc_type": "annual_report",
                                 "filename": "a.pdf", "pages": PAGES},
                                "analyst.a", NOW)

    def test_it_records_an_audit_event(self):
        out = self.add()
        events = [e for e in repo.audit(self.conn, self.case_id)
                  if e["action"] == "document.added"]
        self.assertEqual(len(events), 1)
        self.assertEqual(json.loads(events[0]["after_json"])["pages"], 2)
        self.assertIsNone(events[0]["before_json"])
        self.assertEqual(events[0]["at"], NOW)
        self.assertEqual(events[0]["entity_id"], out["document"]["id"])

    def test_the_listing_reports_pages_and_size_without_the_text(self):
        self.add()
        rows = intake.documents(self.conn, self.case_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["page_count"], 2)
        self.assertEqual(rows[0]["source_ref_count"], 2)
        self.assertEqual(rows[0]["chars"],
                         sum(len(p["text"]) for p in PAGES))
        self.assertNotIn("text", rows[0])
        self.assertNotIn("pages", rows[0])


class AHumanCanOnlyOverride(unittest.TestCase):
    """The methodology owner's stance: every parameter is AI-scored, and a
    person changes an answer rather than making one. Asserted at the seam a
    person actually reaches -- record_decision -- because that is the only
    place an answer can enter without the model."""

    def setUp(self):
        self.conn = fresh()
        self.case_id = opened(self.conn)["case"]["id"]

    def decide(self, code="IR_GOV_POLICY", decision="modify", option="O1"):
        return service.record_decision(
            self.conn, self.case_id, code, decision, option, "analyst.a",
            "because", NOW)

    def test_an_unassessed_parameter_cannot_be_answered_by_a_person(self):
        with self.assertRaises(Exception) as caught:
            self.decide()
        self.assertEqual(getattr(caught.exception, "status", None), 409)
        self.assertIn("nothing to override", str(caught.exception))

    def test_the_refusal_says_what_to_do_instead(self):
        with self.assertRaises(Exception) as caught:
            self.decide()
        message = str(caught.exception)
        self.assertIn("assess", message)
        self.assertIn("IR_GOV_POLICY", message)

    def test_request_info_is_refused_too(self):
        """Recording "I need more information" before anybody asked the model
        is still a person answering first."""
        with self.assertRaises(Exception) as caught:
            self.decide(decision="request_info", option=None)
        self.assertEqual(getattr(caught.exception, "status", None), 409)

    def assess(self, responses=None):
        """Run the real Call B, so the rows come from the path production
        uses rather than from a hand-built fixture that could drift."""
        from assessment.llm import ScriptedClient
        return assessment_service.assess(
            self.conn, self.case_id, "analyst.a", NOW,
            client=ScriptedClient(responses or {}))

    def test_but_an_assessed_parameter_can_be_overridden(self):
        """Including one the model DECLINED. insufficient_evidence is an
        answer, and overriding it is exactly what an analyst is for."""
        self.assess()
        stored = repo.parameter_assessments(
            self.conn, self.case_id,
            repo.latest_run(self.conn, self.case_id)["id"])
        self.assertEqual(stored["IR_GOV_POLICY"]["state"],
                         "insufficient_evidence")
        out = self.decide()
        self.assertIn("decision_id", out)
        rows = repo.decision_history(self.conn, self.case_id)
        self.assertEqual(len(rows), 1)
        # "modify", derived server-side: the model recommended nothing, so
        # this is not an acceptance of anything.
        self.assertEqual(rows[0]["decision"], "modify")

    def test_every_scored_parameter_gets_a_model_call(self):
        """"Everything AI driven" is only true if the orchestrator actually
        asks about all of them. An `analyst` parameter used to pass straight
        through with no call."""
        from assessment.llm import ScriptedClient
        client = ScriptedClient({})
        assessment_service.assess(self.conn, self.case_id, "analyst.a", NOW,
                                  client=client)
        config, _ = service.frozen(self.conn, self.case_id)
        asked = {call["parameter_code"] for call in client.calls}
        # The six past financial ratios are computed by the ENGINE from the
        # confirmed submission -- direct reported figures, on the methodology
        # owner's instruction -- so they are correctly NOT asked of a model.
        # Everything a model could judge still is.
        derived = {p.parameter_code for _, p in config.all_parameters
                   if p.kind.value == "numeric_derived"}
        self.assertEqual(len(derived), 6, sorted(derived))
        self.assertEqual(
            asked,
            {p.parameter_code for _, p in config.all_parameters} - derived)
        self.assertEqual(len(asked), 63)
        self.assertEqual(asked & derived, set(),
                         "a derived ratio must not also go to a model")

    def test_a_measurement_prompt_asks_for_the_calculation(self):
        from assessment.llm import ScriptedClient
        prompts = {}

        class Recording(ScriptedClient):
            def complete_json(self, system, user, schema, phash, version):
                for line in user.splitlines():
                    if line.startswith("Parameter: ") and "(" in line:
                        prompts[line.rsplit("(", 1)[1].rstrip(")")] = user
                return super().complete_json(system, user, schema, phash,
                                             version)

        assessment_service.assess(self.conn, self.case_id, "analyst.a", NOW,
                                  client=Recording({}))
        # FR_PAST_TD_TNW is engine-derived now, so it never reaches a model.
        # A measurement parameter that DOES -- capacity utilisation, which no
        # chart of accounts carries -- still gets the measurement prompt.
        self.assertNotIn("FR_PAST_TD_TNW", prompts,
                         "a derived ratio must not be prompted for")
        ratio = prompts["BR_CAPACITY_UTIL"]
        self.assertIn("Measure the following rating parameter", ratio)
        self.assertIn("Show the calculation", ratio)
        self.assertIn("EXACTLY ONE band", ratio)
        # And a judgement parameter still gets the judgement prompt.
        judgement = prompts["IR_GOV_POLICY"]
        self.assertIn("Assess the following rating parameter", judgement)
        self.assertNotIn("Show the calculation", judgement)

    def test_no_parameter_is_answered_by_a_person_first(self):
        """The invariant is that nothing waits on an analyst to ANSWER it --
        a person overrides. `numeric_derived` does not breach that: the engine
        answers it, deterministically, and an override is still available."""
        config, _ = service.frozen(self.conn, self.case_id)
        kinds = {p.kind.value for _, p in config.all_parameters}
        self.assertEqual(kinds, {"ai_qualitative", "ai_measurement",
                                 "numeric_derived"})
        self.assertNotIn("analyst", kinds,
                         "an analyst-keyed parameter waits on a person")


class TheHiddenProjectBranch(unittest.TestCase):
    def setUp(self):
        self.conn = fresh()
        self.case_id = opened(self.conn)["case"]["id"]
        self.payload = view.case_payload(self.conn, self.case_id)

    def test_no_hidden_parameter_reaches_the_screen(self):
        codes = set(self.payload["assessments"])
        self.assertTrue(codes)
        for code in codes:
            self.assertFalse(code.startswith(("PIR_", "PPIR_")), code)

    def test_no_hidden_silo_reaches_the_screen(self):
        for silo in self.payload["silos"]:
            self.assertFalse(silo["code"].startswith(("PIR_", "PPIR_")),
                             silo["code"])

    def test_but_the_frozen_snapshot_still_carries_them(self):
        """Hidden, not deleted -- including in the copy frozen into the case,
        so un-hiding is a config change and not a data recovery job."""
        raw = repo.frozen_config(self.conn, self.case_id)
        codes = [s["code"] for s in raw["silos"]]
        self.assertEqual(len(codes), 16)
        for code in ("PIR_CONSTRUCTION", "PPIR_MR"):
            self.assertIn(code, codes)
        self.assertEqual(len(raw["scorecards"]), 7)

    def test_a_hidden_parameter_cannot_be_answered(self):
        with self.assertRaises(NotFound):
            service.record_decision(
                self.conn, self.case_id, "PPIR_IRR", "modify", "O1",
                "analyst.a", "because", NOW)

    def test_the_publish_gate_does_not_wait_on_a_hidden_parameter(self):
        """The failure this guards against: a hidden branch that still blocks
        publication would make the case unratable with no way to see why."""
        problems = " ".join(self.payload["publish_readiness"]["problems"])
        self.assertNotIn("PIR_", problems)
        self.assertNotIn("PPIR_", problems)


class SplittingExtractedText(unittest.TestCase):
    def test_a_form_feed_starts_a_new_page(self):
        pages = intake.split_pages("one\fTWO\fthree")
        self.assertEqual([p["page_no"] for p in pages], [1, 2, 3])
        self.assertEqual(pages[1]["text"], "TWO")

    def test_a_blank_page_is_dropped_but_the_numbering_is_not_shifted(self):
        """Page numbers are citation coordinates. Renumbering after a blank
        page would move every quote on every page after it."""
        pages = intake.split_pages("one\f   \fthree")
        self.assertEqual([p["page_no"] for p in pages], [1, 3])

    def test_text_with_no_form_feed_is_one_page(self):
        self.assertEqual(len(intake.split_pages("just one page")), 1)


class OverHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_intake.db")
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        seed_users(conn)
        # An approver with no analyst role. The standard set pairs the two on
        # `head.b`, so nothing there can show that authoring is refused.
        from api import auth
        from tests.helpers import TEST_PASSWORD
        auth.create_user(conn, "approver.only", TEST_PASSWORD, ["approver"],
                         created_by="tests")
        conn.commit()
        conn.close()
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def open_one(self, client, **over):
        body = {"borrower_name": "Widget Works Private Limited",
                "model_code": SME, "assessment_date": "2026-09-10"}
        body.update(over)
        return client.call("POST", "/api/cases", body)

    def test_the_whole_path_works_over_http(self):
        client = ApiClient(self.port, "analyst.a")
        status, models = client.call("GET", "/api/models")
        self.assertEqual(status, 200)
        self.assertIn(SME, [m["model_code"] for m in models["models"]])

        status, out = self.open_one(client)
        self.assertEqual(status, 200, out)
        case_id = out["case"]["id"]

        status, added = client.call(
            "POST", "/api/cases/%s/documents" % case_id,
            {"doc_type": "annual_report", "filename": "ar.pdf",
             "pages": PAGES, "reporting_date": "2026-03-31",
             "consolidation": "standalone"})
        self.assertEqual(status, 200, added)
        self.assertEqual(added["document"]["page_count"], 2)

        status, listed = client.call("GET", "/api/cases/%s/documents" % case_id)
        self.assertEqual([d["filename"] for d in listed["documents"]],
                         ["ar.pdf"])

        status, payload = client.call("GET", "/api/cases/%s" % case_id)
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["assessments"]), 69)
        self.assertEqual(len(payload["documents"]), 1)

        status, cases = client.call("GET", "/api/cases")
        self.assertIn(case_id, [c["id"] for c in cases["cases"]])

    def test_every_problem_reaches_the_client_as_detail(self):
        client = ApiClient(self.port, "analyst.a")
        status, out = client.call("POST", "/api/cases", {})
        self.assertEqual(status, 400)
        self.assertEqual(len(out["error"]["detail"]), 3, out)

    def test_opening_a_case_needs_the_analyst_role(self):
        """An approver is a reviewer, not an author."""
        client = ApiClient(self.port, "approver.only")
        status, out = self.open_one(client)
        self.assertEqual(status, 403, out)
        status, out = client.call(
            "POST", "/api/cases/CASE-ANY/documents",
            {"doc_type": "annual_report", "filename": "a.pdf",
             "pages": PAGES})
        self.assertEqual(status, 403, out)

    def test_but_an_approver_can_still_read_the_catalogue(self):
        client = ApiClient(self.port, "approver.only")
        self.assertEqual(client.call("GET", "/api/models")[0], 200)

    def test_reading_the_catalogue_still_needs_a_session(self):
        client = ApiClient(self.port, username=None)
        self.assertEqual(client.call("GET", "/api/models")[0], 401)

    def test_a_document_larger_than_the_default_body_limit_is_accepted(self):
        """The route lifts the JSON body cap deliberately: a real annual
        report's extracted text is well over the 1 MiB every other endpoint
        gets, and a limit that made the character limit unreachable would
        report the wrong number to whoever hit it."""
        client = ApiClient(self.port, "analyst.a")
        _, out = self.open_one(client)
        case_id = out["case"]["id"]
        page = "Widget Works. " * 6000                 # ~84 KB per page
        pages = [{"page_no": n, "text": page} for n in range(1, 16)]
        self.assertGreater(len(json.dumps({"pages": pages})),
                           server.MAX_BODY)
        status, added = client.call(
            "POST", "/api/cases/%s/documents" % case_id,
            {"doc_type": "annual_report", "filename": "big.pdf",
             "pages": pages})
        self.assertEqual(status, 200, added)
        self.assertEqual(added["document"]["page_count"], 15)

    def test_the_two_size_limits_are_consistent(self):
        """MAX_DOCUMENT_CHARS has to be reachable through
        MAX_DOCUMENT_BODY, or the character limit is decorative and the
        person who hits the wall is told the wrong thing."""
        self.assertGreater(server.MAX_DOCUMENT_BODY,
                           intake.MAX_DOCUMENT_CHARS)
        self.assertGreater(server.MAX_DOCUMENT_BODY, server.MAX_BODY)

    def test_a_file_is_capped_at_what_the_readers_accept(self):
        """A REAL ANNUAL REPORT WAS REFUSED BY THIS, and the number was not
        the problem.

        The file route shared MAX_DOCUMENT_BODY, which is derived from a
        CHARACTER count -- the right basis for pages of text and the wrong one
        for a PDF. An annual report's bytes are mostly photographs, so a 46 MB
        file can carry less text than a 2 MB one. Asian Paints' 2025-26 report
        is 46,576,939 bytes and was refused at 16 MiB by a limit that exists
        to bound extracted characters.

        Behind that HTTP layer both readers accept 64 MiB. A front door
        narrower than the room makes the reader's own limit decorative and
        hands the person an error naming a number that is not the one that
        stopped them -- which is the actual defect, whatever the number is.
        So these are asserted EQUAL, not merely large.
        """
        import importlib

        # `documents.extract` the NAME is the function, re-exported over the
        # module by documents/__init__.py, so this asks for the module.
        readers = importlib.import_module("documents.extract")
        pdf_reader = importlib.import_module("documents.pdf")

        self.assertEqual(server.MAX_FILE_BODY, readers.MAX_BYTES)
        self.assertEqual(server.MAX_FILE_BODY, pdf_reader.MAX_BYTES)
        self.assertGreater(server.MAX_FILE_BODY, 46_576_939,
                           "the report that found this is still refused")
        # And the drain allowance has to clear the largest cap, or an
        # oversized POST is answered by closing the socket while the client is
        # still writing -- which looks like a crash, not a limit.
        self.assertGreaterEqual(server.DRAIN_LIMIT, server.MAX_FILE_BODY)

    def test_an_oversized_file_is_refused_by_its_own_number(self):
        """The 413 has to name the cap that applied, not another route's.

        Driven over a raw socket, declaring a length and sending none: the
        refusal is decided from Content-Length before the body is read, which
        is the only way to test a 64 MiB limit without transferring 64 MiB.
        The write side is shut down so the server's drain sees end-of-stream
        instead of waiting out its timeout.
        """
        import socket

        from api import auth

        client = ApiClient(self.port, "analyst.a")
        _, out = self.open_one(client)
        case_id = out["case"]["id"]
        declared = server.MAX_FILE_BODY + 1
        request = (
            "POST /api/cases/%s/documents/file?doc_type=annual_report"
            "&filename=huge.pdf HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n"
            "Content-Length: %d\r\n"
            "Cookie: %s=%s; %s=%s\r\n"
            "%s: %s\r\n"
            "Connection: close\r\n\r\n"
            % (case_id, self.port, declared,
               auth.SESSION_COOKIE, client.session,
               auth.CSRF_COOKIE, client.csrf,
               auth.CSRF_HEADER, client.csrf))
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=20)
        try:
            sock.sendall(request.encode())
            sock.shutdown(socket.SHUT_WR)
            received = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                received += chunk
        finally:
            sock.close()

        head = received.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        self.assertIn("413", head.splitlines()[0], head)
        self.assertIn(str(server.MAX_FILE_BODY), received.decode("latin-1"),
                      "the refusal names a cap other than the one that "
                      "applied to this route")
        self.assertIn(str(declared), received.decode("latin-1"))

    def test_a_body_shorter_than_its_length_is_refused_and_nothing_stored(self):
        """A body that ends before its Content-Length is a 400, never stored.

        Five bytes of a text file the route stores when it is complete
        (`hello` as `note.txt`), then end of stream: what was read is not the
        upload, so it must not become a document of the case.
        """
        import socket

        from api import auth

        client = ApiClient(self.port, "analyst.a")
        _, out = self.open_one(client)
        case_id = out["case"]["id"]
        _, before = client.call("GET", "/api/cases/%s/documents" % case_id)
        request = (
            "POST /api/cases/%s/documents/file?doc_type=annual_report"
            "&filename=note.txt HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n"
            "Content-Length: 10000\r\n"
            "Cookie: %s=%s; %s=%s\r\n"
            "%s: %s\r\n"
            "Connection: close\r\n\r\nhello"
            % (case_id, self.port,
               auth.SESSION_COOKIE, client.session,
               auth.CSRF_COOKIE, client.csrf,
               auth.CSRF_HEADER, client.csrf))
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=20)
        try:
            sock.sendall(request.encode())
            sock.shutdown(socket.SHUT_WR)
            received = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                received += chunk
        finally:
            sock.close()

        head = received.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        self.assertIn("400", head.splitlines()[0], head)
        self.assertIn(b"short_body", received)
        _, after = client.call("GET", "/api/cases/%s/documents" % case_id)
        self.assertEqual(before, after, "a short body was stored")

    def test_a_json_body_shorter_than_its_length_is_refused_and_nothing_stored(self):
        """The same rule on json_body: a short JSON body is a 400, never parsed.

        The bytes sent are a whole, valid JSON document that the route stores
        when it arrives complete (a two-page annual report), but the request
        declares more bytes than that and then ends. Parsed as it stands it
        would add the document, so the refusal has to come from the length,
        not from the JSON failing to parse.
        """
        import socket

        from api import auth

        client = ApiClient(self.port, "analyst.a")
        _, out = self.open_one(client)
        case_id = out["case"]["id"]
        _, before = client.call("GET", "/api/cases/%s/documents" % case_id)
        body = json.dumps(
            {"doc_type": "annual_report", "filename": "short.pdf",
             "pages": PAGES, "reporting_date": "2026-03-31",
             "consolidation": "standalone"}).encode()
        request = (
            "POST /api/cases/%s/documents HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n"
            "Content-Type: application/json\r\n"
            "Content-Length: %d\r\n"
            "Cookie: %s=%s; %s=%s\r\n"
            "%s: %s\r\n"
            "Connection: close\r\n\r\n"
            % (case_id, self.port, len(body) + 500,
               auth.SESSION_COOKIE, client.session,
               auth.CSRF_COOKIE, client.csrf,
               auth.CSRF_HEADER, client.csrf)).encode() + body
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=20)
        try:
            sock.sendall(request)
            sock.shutdown(socket.SHUT_WR)
            received = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                received += chunk
        finally:
            sock.close()

        head = received.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        self.assertIn("400", head.splitlines()[0], head)
        self.assertIn(b"short_body", received)
        _, after = client.call("GET", "/api/cases/%s/documents" % case_id)
        self.assertEqual(before, after, "a short JSON body was stored")

    def test_a_slow_upload_does_not_hold_the_write_lock(self):
        """A body still arriving is read before the module's one writer is taken.

        Run for the two routes whose body read moved before the write lock in
        batch 4: `POST /api/cases/{id}/documents` and
        `POST /api/cases/{id}/financials`.
        The first request sends its headers and half of its JSON body, then
        stalls. While it stalls, a second, complete request on another
        connection must be answered within a few seconds: the stalled body is
        not being read under the write lock. (Read under the lock, the second
        waits until the first finishes or the server's 30 s socket timeout
        ends it.) The first is then finished and gets its normal answer.

        The financials body is one the contract refuses (400
        `contract_violation`, raised inside `submit_financials`, so only once
        the write lock is held): any answer proves the lock was free, and a
        refusal stores nothing whichever request reaches the lock first. Its
        normal answer is taken from the same body sent whole beforehand.
        """
        client = ApiClient(self.port, "analyst.a")

        def document(filename):
            return {"doc_type": "annual_report", "filename": filename,
                    "pages": PAGES, "reporting_date": "2026-03-31",
                    "consolidation": "standalone"}

        def financials(_name):
            # Not a submission the contract knows; long enough that half of it
            # is a real partial body.
            return {"note": "not a financial submission",
                    "lines": [{"account": "REVENUE", "value": 100}] * 40}

        for route, body_of in (("documents", document),
                               ("financials", financials)):
            with self.subTest(route=route):
                _, out = self.open_one(client)
                case_id = out["case"]["id"]
                path = "/api/cases/%s/%s" % (case_id, route)
                if route == "financials":
                    ref_status, ref = client.call("POST", path,
                                                  body_of("reference"))
                    self.assertEqual(ref_status, 400, ref)
                    self.assertEqual(ref["error"]["code"],
                                     "contract_violation", ref)
                    expect = (" 400 ", "contract_violation")
                else:
                    expect = (" 200 ", None)
                self._a_slow_body_does_not_hold_the_write_lock(
                    client, path, body_of, expect)
                if route == "documents":
                    _, listed = client.call(
                        "GET", "/api/cases/%s/documents" % case_id)
                    self.assertEqual(
                        sorted(d["filename"] for d in listed["documents"]),
                        ["fast.pdf", "slow.pdf"])

    def _a_slow_body_does_not_hold_the_write_lock(self, client, path, body_of,
                                                  expect):
        import socket
        import time

        from api import auth

        status_text, code = expect

        def request(name):
            body = json.dumps(body_of(name)).encode()
            head = (
                "POST %s HTTP/1.1\r\n"
                "Host: 127.0.0.1:%d\r\n"
                "Content-Type: application/json\r\n"
                "Content-Length: %d\r\n"
                "Cookie: %s=%s; %s=%s\r\n"
                "%s: %s\r\n"
                "Connection: close\r\n\r\n"
                % (path, self.port, len(body),
                   auth.SESSION_COOKIE, client.session,
                   auth.CSRF_COOKIE, client.csrf,
                   auth.CSRF_HEADER, client.csrf)).encode()
            return head, body

        def answer(sock):
            """The whole answer up to the server's close, or None on timeout."""
            received = b""
            try:
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        return received
                    received += chunk
            except socket.timeout:
                return None

        def status_of(received):
            return (received.split(b"\r\n", 1)[0].decode("latin-1")
                    if received else repr(received))

        def check(received, what):
            self.assertIn(status_text, status_of(received), received[:400])
            if code is not None:
                payload = json.loads(received.split(b"\r\n\r\n", 1)[1])
                self.assertEqual(payload["error"]["code"], code,
                                 "%s: %r" % (what, payload))

        slow_head, slow_body = request("slow.pdf")
        half = len(slow_body) // 2
        slow = socket.create_connection(("127.0.0.1", self.port), timeout=20)
        fast = None
        try:
            slow.sendall(slow_head + slow_body[:half])
            time.sleep(1.0)          # the server is now inside the first read

            fast_head, fast_body = request("fast.pdf")
            fast = socket.create_connection(("127.0.0.1", self.port),
                                            timeout=12)
            started = time.monotonic()
            fast.sendall(fast_head + fast_body)
            fast.shutdown(socket.SHUT_WR)
            got = answer(fast)
            took = time.monotonic() - started
            self.assertIsNotNone(
                got, "the complete write got no answer within 12 s while "
                     "another request's body was stalled: the stalled body is "
                     "read under the write lock")
            check(got, "the complete write")
            self.assertLess(took, 5.0, "the complete write waited %.1f s "
                                       "behind a stalled body" % took)

            slow.sendall(slow_body[half:])
            slow.shutdown(socket.SHUT_WR)
            got_slow = answer(slow)
            self.assertIsNotNone(got_slow, "the finished slow upload got no "
                                           "answer")
            check(got_slow, "the finished slow write")
        finally:
            slow.close()
            if fast is not None:
                fast.close()


if __name__ == "__main__":
    unittest.main()
