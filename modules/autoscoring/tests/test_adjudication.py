"""Call C: adjudication.

The whole package rests on one claim -- Call C flags, it never answers -- and on
the deterministic checks running whether or not a model is reachable. Both are
properties of code that could regress silently, so both are asserted here rather
than left to the docstrings that state them.

Structured in three layers: the pure checks, the validation chain, then the
service (persistence, acknowledgement, and the publish gate) against a real
database.
"""
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request

from tests.helpers import (
    ROOT, ApiClient, corp_config, raw_config, seed_users,
)

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import acme_case as fx

from adjudication import (
    FindingKind, Severity, adjudicate, findings_by_parameter, run_checks,
    validate_findings,
)
from adjudication.models import AdjudicationResult, Finding
from adjudication.validation import FORBIDDEN_KEYS, MAX_FINDINGS
from api import adjudication_service, db, server, service
from api.service import NotFound, ServiceError
from api.view import case_payload
from assessment import ScriptedClient
from rating_engine.models import ParameterAnswer, ParamState
from seed_db import seed

NOW = "2026-08-28T09:00:00Z"
RULES = raw_config()["coherence_rules"]


def answered(code, option, source="ai"):
    return {code: ParameterAnswer(ParamState.ANSWERED, option, source=source)}


def rule(rule_id):
    return [r for r in RULES if r["id"] == rule_id]


# ── the config-declared coherence rules ──────────────────────────────────────
class CoherenceRules(unittest.TestCase):
    """A methodology rule of the form "when X holds, parameter P cannot be Q"."""

    def setUp(self):
        self.config = corp_config()

    def check(self, rules, answers, variables, case_complete=True):
        return run_checks(self.config, answers, variables, {}, {},
                          coherence_rules=rules, case_complete=case_complete)

    def test_breach_is_reported_with_the_configured_severity_and_message(self):
        found = self.check(rule("GOV_VS_AUDIT_OPINION"),
                           answered("GOVERNANCE", "B"),
                           {"audit_opinion": "qualified"})
        self.assertEqual(len(found), 1)
        finding, = found
        self.assertIs(finding.kind, FindingKind.COHERENCE_RULE)
        self.assertIs(finding.severity, Severity.HIGH)
        self.assertEqual(finding.rule_id, "GOV_VS_AUDIT_OPINION")
        self.assertEqual(tuple(finding.parameters), ("GOVERNANCE",))
        self.assertIn("auditor's opinion", finding.summary)

    def test_a_compliant_answer_fires_nothing(self):
        self.assertEqual(self.check(rule("GOV_VS_AUDIT_OPINION"),
                                    answered("GOVERNANCE", "C"),
                                    {"audit_opinion": "qualified"}), [])

    def test_condition_false_fires_nothing_even_for_a_forbidden_option(self):
        self.assertEqual(self.check(rule("GOV_VS_AUDIT_OPINION"),
                                    answered("GOVERNANCE", "A"),
                                    {"audit_opinion": "unmodified"}), [])

    def test_an_unresolved_condition_on_a_complete_case_is_reported(self):
        """Once every parameter is decided, a rule that still cannot be evaluated
        will not resolve on its own, and must not look like one that passed."""
        found = self.check(rule("GOV_VS_AUDIT_OPINION"),
                           answered("GOVERNANCE", "A"), {})
        self.assertEqual([f.severity for f in found], [Severity.LOW])
        self.assertIs(found[0].kind, FindingKind.COHERENCE_RULE)
        self.assertIn("could not be evaluated", found[0].summary)
        self.assertEqual(found[0].rule_id, "GOV_VS_AUDIT_OPINION")

    def test_reporting_unevaluated_rules_is_the_default(self):
        """A caller who forgets the flag gets the noisier, safer behaviour."""
        found = run_checks(self.config, answered("GOVERNANCE", "A"), {}, {}, {},
                           coherence_rules=rule("GOV_VS_AUDIT_OPINION"))
        self.assertEqual([f.kind for f in found], [FindingKind.COHERENCE_RULE])

    def test_an_unresolved_condition_is_suppressed_while_the_case_is_open(self):
        """Most cross-parameter rules are unevaluable until the parameter they
        read is decided. Reporting each one tells the analyst to do the work they
        were already going to do."""
        found = self.check(RULES, answered("GOVERNANCE", "A"), {},
                           case_complete=False)
        self.assertEqual([f.kind for f in found],
                         [FindingKind.RULES_NOT_YET_EVALUATED])
        self.assertIs(found[0].severity, Severity.LOW)

    def test_the_collapsed_summary_counts_correctly_at_one(self):
        one, = self.check(rule("GOV_VS_AUDIT_OPINION"), {}, {},
                          case_complete=False)
        self.assertEqual(one.summary, "1 coherence rule cannot be evaluated yet")

    def test_the_deferred_line_names_every_rule_it_stands_for(self):
        """Suppressed is not silent: an unevaluated rule and a passing rule must
        still be distinguishable."""
        found = self.check(RULES, {}, {}, case_complete=False)
        collapsed, = found
        self.assertIn("3 coherence rules", collapsed.summary)
        for rule_id in ("GOV_VS_AUDIT_OPINION", "ADVERSE_VS_NON_COOPERATION",
                        "MGMT_VS_GOVERNANCE"):
            self.assertIn(rule_id, collapsed.detail)

    def test_the_deferred_line_names_no_parameter(self):
        """It must not force review on anything -- there is nothing for an analyst
        to do about it beyond finishing the case."""
        collapsed, = self.check(RULES, {}, {}, case_complete=False)
        self.assertEqual(tuple(collapsed.parameters), ())
        self.assertIsNone(collapsed.rule_id)

    def test_suppression_never_hides_a_breach(self):
        """An incomplete case still reports a rule that is actually breached; only
        the ones that could not be evaluated are collapsed."""
        found = self.check(rule("MGMT_VS_GOVERNANCE"),
                           answered("MANAGEMENT_EXPERIENCE", "A"),
                           {"governance_answer": "C"}, case_complete=False)
        self.assertEqual([f.rule_id for f in found], ["MGMT_VS_GOVERNANCE"])
        self.assertIs(found[0].severity, Severity.MEDIUM)

    def test_a_rule_naming_an_unknown_parameter_is_never_suppressed(self):
        """That is a config defect, not a case that is merely unfinished, and no
        amount of analyst work will clear it."""
        broken = [{"id": "R", "when": {"var": "x", "op": "eq", "value": 1},
                   "requires": {"parameter": "NOT_A_PARAMETER",
                                "option_not_in": ["A"]}}]
        found = self.check(broken, {}, {}, case_complete=False)
        self.assertEqual(len(found), 1)
        self.assertIn("unknown parameter", found[0].summary)

    def test_nothing_is_emitted_when_every_rule_evaluates(self):
        found = self.check(rule("GOV_VS_AUDIT_OPINION"),
                           answered("GOVERNANCE", "C"),
                           {"audit_opinion": "qualified"}, case_complete=False)
        self.assertEqual(found, [])

    def test_an_unanswered_parameter_cannot_breach_a_rule(self):
        answers = {"GOVERNANCE": ParameterAnswer(
            ParamState.INSUFFICIENT_EVIDENCE, None)}
        self.assertEqual(self.check(rule("GOV_VS_AUDIT_OPINION"), answers,
                                    {"audit_opinion": "qualified"}), [])

    def test_a_rule_naming_an_unknown_parameter_says_so(self):
        broken = [{"id": "R", "when": {"var": "x", "op": "eq", "value": 1},
                   "requires": {"parameter": "NOT_A_PARAMETER",
                                "option_not_in": ["A"]}}]
        found = self.check(broken, {}, {"x": 1})
        self.assertEqual(len(found), 1)
        self.assertIn("unknown parameter", found[0].summary)

    def test_option_in_form_is_honoured(self):
        rules = [{"id": "ONLY_A", "when": {"var": "x", "op": "eq", "value": 1},
                  "requires": {"parameter": "GOVERNANCE", "option_in": ["A"]},
                  "severity": "medium", "message": "must be A"}]
        self.assertEqual(self.check(rules, answered("GOVERNANCE", "A"),
                                    {"x": 1}), [])
        self.assertEqual(len(self.check(rules, answered("GOVERNANCE", "B"),
                                        {"x": 1})), 1)

    def test_a_rule_can_read_another_parameters_answer(self):
        """MGMT_VS_GOVERNANCE is the cross-parameter case Calls A and B cannot
        see, because neither ever holds two parameters at once."""
        found = self.check(rule("MGMT_VS_GOVERNANCE"),
                           answered("MANAGEMENT_EXPERIENCE", "A"),
                           {"governance_answer": "C"})
        self.assertEqual([f.severity for f in found], [Severity.MEDIUM])
        self.assertEqual(tuple(found[0].parameters), ("MANAGEMENT_EXPERIENCE",))


# ── ledger queries ───────────────────────────────────────────────────────────
class SharedEvidence(unittest.TestCase):
    """The query §1.1 promoted the ledger to make possible."""

    def setUp(self):
        self.config = corp_config()

    def check(self, citations, evidence=None):
        return run_checks(self.config, {}, {}, citations, evidence or {})

    def test_one_item_read_as_support_and_as_a_concern_is_high(self):
        found = self.check({"GOVERNANCE": {"EV-03": "positive"},
                            "MANAGEMENT_EXPERIENCE": {"EV-03": "negative"}},
                           {"EV-03": {"quote": "qualified opinion"}})
        self.assertEqual(len(found), 1)
        finding, = found
        self.assertIs(finding.kind, FindingKind.SHARED_EVIDENCE_CONFLICT)
        self.assertIs(finding.severity, Severity.HIGH)
        self.assertEqual(tuple(finding.evidence_ids), ("EV-03",))
        self.assertEqual(set(finding.parameters),
                         {"GOVERNANCE", "MANAGEMENT_EXPERIENCE"})
        self.assertIn("qualified opinion", finding.detail)

    def test_contradiction_counts_as_the_opposing_polarity(self):
        found = self.check({"GOVERNANCE": {"EV-03": "positive"},
                            "ADVERSE_DEVELOPMENTS": {"EV-03": "contradiction"}})
        self.assertEqual(len(found), 1)

    def test_agreement_on_the_same_item_is_not_a_conflict(self):
        self.assertEqual(self.check({"GOVERNANCE": {"EV-03": "positive"},
                                     "ADVERSE_DEVELOPMENTS": {"EV-03": "positive"}}),
                         [])

    def test_one_parameter_citing_an_item_both_ways_needs_two_parameters(self):
        self.assertEqual(self.check({"GOVERNANCE": {"EV-03": "positive"}}), [])

    def test_findings_are_indexed_by_every_parameter_they_name(self):
        found = self.check({"GOVERNANCE": {"EV-03": "positive"},
                            "MANAGEMENT_EXPERIENCE": {"EV-03": "negative"}})
        index = findings_by_parameter(found)
        self.assertEqual(sorted(index), ["GOVERNANCE", "MANAGEMENT_EXPERIENCE"])


class StaleAndUnverified(unittest.TestCase):
    def setUp(self):
        self.config = corp_config()
        self.evidence_config = {"GOVERNANCE": {"lookback_period_months": 12}}

    def stale(self, evidence, citations=None):
        return run_checks(
            self.config, {}, {},
            citations or {"GOVERNANCE": {k: "positive" for k in evidence}},
            evidence, assessment_date="2026-08-28",
            evidence_config=self.evidence_config)

    def test_all_citations_beyond_the_lookback_is_reported(self):
        found = self.stale({"EV-01": {"observed_date": "2024-03-01"},
                            "EV-02": {"observed_date": "2024-06-01"}})
        self.assertEqual([f.kind for f in found],
                         [FindingKind.STALE_CITATIONS_ONLY])
        self.assertIs(found[0].severity, Severity.MEDIUM)
        self.assertEqual(tuple(found[0].evidence_ids), ("EV-01", "EV-02"))

    def test_one_recent_citation_is_enough_to_clear_it(self):
        self.assertEqual(self.stale({"EV-01": {"observed_date": "2024-03-01"},
                                     "EV-02": {"observed_date": "2026-06-01"}}), [])

    def test_no_lookback_configured_means_no_staleness_claim(self):
        self.evidence_config = {}
        self.assertEqual(self.stale({"EV-01": {"observed_date": "2019-01-01"}}), [])

    def test_a_missing_observed_date_is_not_treated_as_old(self):
        self.assertEqual(self.stale({"EV-01": {"observed_date": None}}), [])

    def test_an_unverified_quote_is_high_severity(self):
        found = run_checks(self.config, {}, {}, {}, {},
                           unverified_quotes={"GOVERNANCE": ["EV-09"]})
        self.assertEqual([f.kind for f in found], [FindingKind.UNVERIFIED_QUOTE])
        self.assertIs(found[0].severity, Severity.HIGH)

    def test_evidence_added_after_the_assessment_is_reported(self):
        found = run_checks(self.config, {}, {}, {}, {},
                           new_since_assessment={"GOVERNANCE": ["EV-11"]})
        self.assertEqual([f.kind for f in found],
                         [FindingKind.ASSESSMENT_OUT_OF_DATE])

    def test_empty_lists_produce_nothing(self):
        self.assertEqual(run_checks(self.config, {}, {}, {}, {},
                                    unverified_quotes={"GOVERNANCE": []},
                                    new_since_assessment={"GOVERNANCE": []}), [])


# ── the validation chain ─────────────────────────────────────────────────────
class Validation(unittest.TestCase):
    """Call C's output is validated exactly like Call B's: the chain can only
    drop a finding, never add or strengthen one."""

    PARAMS = ["GOVERNANCE", "MANAGEMENT_EXPERIENCE"]
    EVIDENCE = ["EV-01", "EV-03"]

    def validate(self, payload):
        return validate_findings(payload, self.PARAMS, self.EVIDENCE)

    def one(self, **overrides):
        finding = {"severity": "medium", "summary": "s", "detail": "d",
                   "parameters": ["GOVERNANCE"]}
        finding.update(overrides)
        return {"findings": [finding]}

    def test_a_well_formed_finding_survives_as_a_model_finding(self):
        out = self.validate(self.one(evidence_ids=["EV-03"]))
        self.assertEqual(out["dropped"], [])
        finding, = out["findings"]
        self.assertEqual(finding.source, "model")
        self.assertIs(finding.kind, FindingKind.NARRATIVE_INCOHERENCE)
        self.assertEqual(tuple(finding.evidence_ids), ("EV-03",))

    def test_every_forbidden_key_drops_the_finding(self):
        """Each of these would let Call C propose an answer, which is the one
        thing it must not do."""
        for key in sorted(FORBIDDEN_KEYS):
            out = self.validate(self.one(**{key: "C"}))
            self.assertEqual(out["findings"], [], key)
            self.assertTrue(any("proposing an answer" in d
                                for d in out["dropped"]), key)

    def test_the_finding_type_has_no_field_for_an_answer(self):
        """Belt and braces: even if validation let a key through, there is
        nowhere for it to land."""
        fields = set(Finding.__dataclass_fields__)
        self.assertEqual(fields & FORBIDDEN_KEYS, set())

    def test_an_unknown_parameter_drops_the_finding(self):
        out = self.validate(self.one(parameters=["LIQUIDITY_HEADROOM"]))
        self.assertEqual(out["findings"], [])
        self.assertTrue(any("no parameter this model version has" in d
                            for d in out["dropped"]))

    def test_an_unknown_parameter_alongside_a_known_one_is_stripped(self):
        out = self.validate(self.one(parameters=["GOVERNANCE", "NOPE"]))
        finding, = out["findings"]
        self.assertEqual(tuple(finding.parameters), ("GOVERNANCE",))
        self.assertTrue(any("NOPE" in d for d in out["dropped"]))

    def test_fabricated_evidence_is_stripped_but_the_finding_stands(self):
        out = self.validate(self.one(evidence_ids=["EV-03", "EV-999"]))
        finding, = out["findings"]
        self.assertEqual(tuple(finding.evidence_ids), ("EV-03",))
        self.assertTrue(any("EV-999" in d for d in out["dropped"]))

    def test_a_severity_outside_the_enum_drops_the_finding(self):
        for bad in ("critical", "HIGH", "", None, 3):
            out = self.validate(self.one(severity=bad))
            self.assertEqual(out["findings"], [], repr(bad))

    def test_a_finding_without_a_summary_is_dropped(self):
        self.assertEqual(self.validate(self.one(summary="  "))["findings"], [])

    def test_a_non_object_finding_is_dropped(self):
        out = self.validate({"findings": ["a string"]})
        self.assertEqual(out["findings"], [])

    def test_a_missing_or_malformed_payload_yields_nothing_and_says_why(self):
        for payload in (None, "text", [], {"findings": "not a list"}):
            out = self.validate(payload)
            self.assertEqual(out["findings"], [], repr(payload))
            self.assertTrue(out["dropped"], repr(payload))

    def test_findings_are_capped(self):
        many = {"findings": [{"severity": "low", "summary": "s%d" % i,
                              "detail": "", "parameters": ["GOVERNANCE"]}
                             for i in range(MAX_FINDINGS + 5)]}
        out = self.validate(many)
        self.assertEqual(len(out["findings"]), MAX_FINDINGS)
        self.assertTrue(any("beyond" in d for d in out["dropped"]))

    def test_notes_survive_but_only_as_text(self):
        out = self.validate({"findings": [], "notes": ["  a note  ", "", 7]})
        self.assertEqual(out["notes"], ["a note"])


# ── the runner ───────────────────────────────────────────────────────────────
class Runner(unittest.TestCase):
    def setUp(self):
        self.config = corp_config()
        self.kwargs = dict(
            config=self.config, borrower_name="Acme", assessment_date="2026-08-28",
            answers=answered("MANAGEMENT_EXPERIENCE", "A"),
            rule_variables={"governance_answer": "C"},
            citations={}, evidence={"EV-03": {"quote": "qualified opinion"}},
            coherence_rules=rule("MGMT_VS_GOVERNANCE"))

    def test_deterministic_findings_survive_a_missing_client(self):
        result = adjudicate(client=None, **self.kwargs)
        self.assertEqual([f.rule_id for f in result.findings],
                         ["MGMT_VS_GOVERNANCE"])
        self.assertTrue(any("no model client" in n for n in result.notes))

    def test_deterministic_findings_survive_a_failing_client(self):
        result = adjudicate(client=ScriptedClient({"": RuntimeError("boom")}),
                            **self.kwargs)
        self.assertEqual([f.rule_id for f in result.findings],
                         ["MGMT_VS_GOVERNANCE"])
        self.assertTrue(any("model adjudication failed" in n
                            for n in result.notes))

    def test_include_model_false_still_runs_the_checks(self):
        result = adjudicate(client=ScriptedClient({"": {"findings": []}}),
                            include_model=False, **self.kwargs)
        self.assertEqual(len(result.findings), 1)
        self.assertIsNone(result.model_id)

    def test_a_model_cannot_remove_a_deterministic_finding(self):
        result = adjudicate(
            client=ScriptedClient({"": {"findings": [], "notes": ["all fine"]}}),
            **self.kwargs)
        self.assertEqual([f.rule_id for f in result.findings],
                         ["MGMT_VS_GOVERNANCE"])

    def test_the_scripted_fixture_keeps_two_findings_and_rejects_two(self):
        result = adjudicate(
            client=ScriptedClient({"": fx.ADJUDICATION_RESPONSE}),
            **self.kwargs)
        model = [f for f in result.findings if f.source == "model"]
        self.assertEqual(len(model), 2)
        self.assertEqual(len(result.dropped), 2)
        self.assertTrue(any("proposing an answer" in d for d in result.dropped))
        self.assertTrue(any("LIQUIDITY_HEADROOM" in d for d in result.dropped))
        self.assertIsNotNone(result.prompt_hash)

    def test_a_model_finding_restating_a_deterministic_one_is_deduplicated(self):
        duplicate = Finding(FindingKind.COHERENCE_RULE, Severity.HIGH, "a", "b",
                            ("GOVERNANCE",), (), "R", source="model")
        result = AdjudicationResult(findings=[duplicate, duplicate])
        keys = {f.key() for f in result.findings}
        self.assertEqual(len(keys), 1)

    def test_sorting_puts_high_first_and_deterministic_before_model(self):
        result = AdjudicationResult(findings=[
            Finding(FindingKind.NARRATIVE_INCOHERENCE, Severity.HIGH, "m", "",
                    ("GOVERNANCE",), (), None, "model"),
            Finding(FindingKind.COHERENCE_RULE, Severity.LOW, "low", "",
                    ("GOVERNANCE",), (), "R"),
            Finding(FindingKind.SHARED_EVIDENCE_CONFLICT, Severity.HIGH, "d", "",
                    ("GOVERNANCE",), ("EV-01",)),
        ])
        self.assertEqual([f.source for f in result.sorted_findings()[:2]],
                         ["deterministic", "model"])
        self.assertEqual(result.sorted_findings()[-1].severity, Severity.LOW)
        self.assertEqual(result.counts(), {"high": 2, "low": 1})


# ── the service, against a real database ─────────────────────────────────────
def fresh_db():
    conn = db.open_db(":memory:")
    return conn, seed(conn)


def scripted():
    return ScriptedClient({"": fx.ADJUDICATION_RESPONSE}, model_id="scripted-c")


class Service(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh_db()

    def decide(self, code, option):
        service.record_decision(self.conn, self.case_id, code, "modify", option,
                                "analyst.sshah", "", NOW)

    def adjudicate_case(self, client=None, include_model=True):
        return adjudication_service.run(self.conn, self.case_id, "analyst.sshah",
                                        NOW, client=client,
                                        include_model=include_model)

    def test_payload_is_empty_until_a_run_happens(self):
        out = adjudication_service.payload(self.conn, self.case_id)
        self.assertIsNone(out["run"])
        self.assertEqual(out["findings"], [])

    def test_an_analyst_answer_that_contradicts_another_is_caught(self):
        """The interesting breach is usually an analyst's answer, not the
        model's, so the service adjudicates the CURRENT state."""
        self.decide("GOVERNANCE", "C")
        self.decide("MANAGEMENT_EXPERIENCE", "A")
        out = self.adjudicate_case()
        rules = [f for f in out["findings"] if f["rule_id"] == "MGMT_VS_GOVERNANCE"]
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["severity"], "medium")
        self.assertEqual(rules[0]["parameters"], ["MANAGEMENT_EXPERIENCE"])

    def test_the_rule_clears_once_the_analyst_resolves_it(self):
        self.decide("GOVERNANCE", "C")
        self.decide("MANAGEMENT_EXPERIENCE", "A")
        self.assertTrue([f for f in self.adjudicate_case()["findings"]
                         if f["rule_id"] == "MGMT_VS_GOVERNANCE"])
        self.decide("MANAGEMENT_EXPERIENCE", "B")
        self.assertEqual([f for f in self.adjudicate_case()["findings"]
                          if f["rule_id"] == "MGMT_VS_GOVERNANCE"], [])

    def test_a_findings_parameters_are_persisted_and_indexed(self):
        self.decide("GOVERNANCE", "C")
        self.decide("MANAGEMENT_EXPERIENCE", "A")
        out = self.adjudicate_case(client=scripted())
        self.assertIn("MANAGEMENT_EXPERIENCE", out["by_parameter"])
        self.assertEqual(out["run"]["model_id"], "scripted-c")
        self.assertEqual(out["run"]["config_hash"],
                         service.frozen(self.conn, self.case_id)[0].config_hash)

    def test_the_dropped_list_is_persisted_for_the_reviewer(self):
        out = self.adjudicate_case(client=scripted())
        self.assertTrue(any("proposing an answer" in d for d in out["dropped"]))

    def test_no_finding_carries_an_option_or_a_score(self):
        """The published guarantee, asserted against the serialised payload the
        UI actually receives."""
        self.decide("GOVERNANCE", "C")
        self.decide("MANAGEMENT_EXPERIENCE", "A")
        out = self.adjudicate_case(client=scripted())
        self.assertTrue(out["findings"])
        for finding in out["findings"]:
            self.assertEqual(set(finding) & FORBIDDEN_KEYS, set(), finding)

    def test_adjudication_never_changes_an_answer(self):
        before = service.build_inputs(self.conn, self.case_id,
                                      service.frozen(self.conn, self.case_id)[0])[0]
        self.decide("GOVERNANCE", "C")
        self.decide("MANAGEMENT_EXPERIENCE", "A")
        self.adjudicate_case(client=scripted())
        after = service.build_inputs(self.conn, self.case_id,
                                     service.frozen(self.conn, self.case_id)[0])[0]
        changed = {c for c in after.answers
                   if after.answers[c] != before.answers.get(c)}
        self.assertEqual(changed, {"GOVERNANCE", "MANAGEMENT_EXPERIENCE"},
                         "only the two analyst decisions moved an answer")

    def test_a_second_run_supersedes_the_first_in_the_payload(self):
        first = self.adjudicate_case()["run"]["id"]
        second = self.adjudicate_case()["run"]["id"]
        self.assertNotEqual(first, second)
        self.assertEqual(
            adjudication_service.payload(self.conn, self.case_id)["run"]["id"],
            second)

    def test_an_unknown_case_is_not_found(self):
        with self.assertRaises(NotFound):
            adjudication_service.run(self.conn, "CASE-nope", "a", NOW)

    def test_an_open_case_collapses_its_unevaluated_rules(self):
        """A fresh case has no analyst decisions, so every cross-parameter rule is
        unevaluable. One line, not one finding per rule."""
        out = self.adjudicate_case()
        kinds = [f["kind"] for f in out["findings"]]
        self.assertIn("rules_not_yet_evaluated", kinds)
        self.assertEqual(
            [f for f in out["findings"] if f["kind"] == "coherence_rule"], [],
            "no rule should be reported individually while the case is open")

    def test_deciding_every_parameter_reports_them_individually(self):
        """The line is a deferral, not a dismissal: the findings come back once the
        analyst can no longer clear them by finishing the case."""
        for code, option in [("GOVERNANCE", "insuf"),
                             ("COMPETITIVE_POSITION", "B"),
                             ("ADVERSE_DEVELOPMENTS", "A"),
                             ("MANAGEMENT_EXPERIENCE", "B"),
                             ("CUSTOMER_CONCENTRATION", "B"),
                             ("ACCOUNT_CONDUCT", "B")]:
            if option == "insuf":
                service.record_decision(self.conn, self.case_id, code,
                                        "request_info", None, "analyst.sshah",
                                        "not enough to answer on", NOW)
            else:
                self.decide(code, option)
        out = self.adjudicate_case()
        kinds = [f["kind"] for f in out["findings"]]
        self.assertNotIn("rules_not_yet_evaluated", kinds)
        unevaluated = [f for f in out["findings"]
                       if f["kind"] == "coherence_rule"
                       and "could not be evaluated" in f["summary"]]
        self.assertEqual([f["rule_id"] for f in unevaluated],
                         ["MGMT_VS_GOVERNANCE"],
                         "governance was left unanswered, so the rule that reads "
                         "its answer will never resolve")

    def test_the_collapsed_line_forces_review_on_no_parameter(self):
        out = self.adjudicate_case()
        collapsed = [f for f in out["findings"]
                     if f["kind"] == "rules_not_yet_evaluated"][0]
        self.assertEqual(collapsed["parameters"], [])
        self.assertNotIn(collapsed["id"],
                         [f["id"] for fs in out["by_parameter"].values()
                          for f in fs])


class Acknowledgement(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh_db()
        self.payload = adjudication_service.run(
            self.conn, self.case_id, "analyst.sshah", NOW, client=scripted())
        self.high = [f for f in self.payload["findings"]
                     if f["severity"] == "high"]
        self.assertTrue(self.high, "the fixture should produce a high finding")

    def ack(self, finding_id, disposition="disputed", note="a reason",
            actor="analyst.sshah"):
        return adjudication_service.acknowledge(
            self.conn, self.case_id, finding_id, disposition, note, actor, NOW)

    def test_a_note_is_required(self):
        with self.assertRaises(ServiceError) as caught:
            self.ack(self.high[0]["id"], note="   ")
        self.assertEqual(caught.exception.code, "note_required")

    def test_a_bad_disposition_is_refused(self):
        with self.assertRaises(ServiceError) as caught:
            self.ack(self.high[0]["id"], disposition="ignored")
        self.assertEqual(caught.exception.code, "bad_disposition")

    def test_an_acknowledgement_is_recorded_with_actor_and_reason(self):
        out = self.ack(self.high[0]["id"], "accepted", "reviewed, standing by C")
        finding = [f for f in out["findings"] if f["id"] == self.high[0]["id"]][0]
        self.assertEqual(finding["acknowledgement"]["disposition"], "accepted")
        self.assertEqual(finding["acknowledgement"]["note"],
                         "reviewed, standing by C")
        self.assertEqual(finding["acknowledgement"]["actor"], "analyst.sshah")

    def test_a_finding_cannot_be_answered_twice(self):
        self.ack(self.high[0]["id"])
        with self.assertRaises(ServiceError) as caught:
            self.ack(self.high[0]["id"])
        self.assertEqual(caught.exception.code, "already_acknowledged")

    def test_an_unknown_finding_id_is_not_found(self):
        with self.assertRaises(NotFound):
            self.ack(999999)

    def test_a_finding_from_a_superseded_run_cannot_be_answered(self):
        """Answering a stale row would clear nothing: the gate reads the latest
        run, so the acknowledgement has to land there."""
        stale = self.high[0]["id"]
        adjudication_service.run(self.conn, self.case_id, "analyst.sshah", NOW,
                                 client=scripted())
        with self.assertRaises(NotFound):
            self.ack(stale)

    def test_acknowledging_does_not_change_the_answer(self):
        config = service.frozen(self.conn, self.case_id)[0]
        before = service.build_inputs(self.conn, self.case_id, config)[0].answers
        self.ack(self.high[0]["id"], "accepted", "noted")
        after = service.build_inputs(self.conn, self.case_id, config)[0].answers
        self.assertEqual(before, after)

    def test_an_acknowledgement_is_audited(self):
        self.ack(self.high[0]["id"], "disputed", "the quote does support it")
        actions = [r["action"] for r in db.rows(
            self.conn, "SELECT action FROM audit_event WHERE case_id = ?",
            (self.case_id,))]
        self.assertIn("adjudication.ran", actions)
        self.assertIn("adjudication.acknowledged", actions)


class PublishGate(unittest.TestCase):
    """A high finding says the scorecard contradicts itself. Publishing over one
    nobody has read is the failure mode the gate exists to prevent."""

    # Deliberately not the pair that breaches MGMT_VS_GOVERNANCE: this class is
    # testing the gate, so the findings should come from the model pass alone.
    DECISIONS = [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
                 ("ADVERSE_DEVELOPMENTS", "A"), ("MANAGEMENT_EXPERIENCE", "B"),
                 ("CUSTOMER_CONCENTRATION", "B"), ("ACCOUNT_CONDUCT", "B")]

    def setUp(self):
        self.conn, self.case_id = fresh_db()
        for code, option in self.DECISIONS:
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.sshah", "", NOW)

    def problems(self):
        return service.publish_readiness(self.conn, self.case_id)

    def adjudicate_case(self):
        return adjudication_service.run(self.conn, self.case_id, "analyst.sshah",
                                        NOW, client=scripted())

    def ack_every_high(self, disposition="disputed", note="checked the cited "
                       "item; the reading does not hold"):
        for finding in adjudication_service.payload(
                self.conn, self.case_id)["findings"]:
            if finding["severity"] == "high" and not finding["acknowledgement"]:
                adjudication_service.acknowledge(
                    self.conn, self.case_id, finding["id"], disposition, note,
                    "analyst.sshah", NOW)

    def test_an_unanswered_high_finding_blocks_publish(self):
        self.assertEqual(self.problems(), [],
                         "the case should be publishable before Call C runs")
        payload = self.adjudicate_case()
        self.assertTrue([f for f in payload["findings"]
                         if f["severity"] == "high"],
                        "the fixture should produce a high finding")
        problems = self.problems()
        self.assertTrue(any("adjudication finding" in p for p in problems),
                        problems)

    def test_publish_refuses_while_a_high_finding_is_unanswered(self):
        self.adjudicate_case()
        with self.assertRaises(ServiceError) as caught:
            service.publish(self.conn, self.case_id, "head.b", NOW)
        self.assertEqual(caught.exception.code, "not_publishable")
        self.assertTrue(any("adjudication finding" in p
                            for p in caught.exception.detail))

    def test_the_payload_reports_the_gate_so_the_button_agrees(self):
        self.adjudicate_case()
        readiness = case_payload(self.conn, self.case_id)["publish_readiness"]
        self.assertFalse(readiness["ready"])
        self.assertTrue(any("adjudication finding" in p
                            for p in readiness["problems"]))

    def test_answering_every_high_finding_clears_the_gate(self):
        self.adjudicate_case()
        self.ack_every_high()
        self.assertEqual(self.problems(), [])
        out = service.publish(self.conn, self.case_id, "head.b", NOW)
        self.assertEqual(out["status"], "published")

    def test_accepting_a_finding_clears_the_gate_without_changing_the_answer(self):
        """Accepting records that a person read it and decided anyway. It is not
        an instruction to the engine."""
        config = service.frozen(self.conn, self.case_id)[0]
        before = service.build_inputs(self.conn, self.case_id, config)[0].answers
        self.adjudicate_case()
        self.ack_every_high("accepted", "the qualification is already priced in")
        after = service.build_inputs(self.conn, self.case_id, config)[0].answers
        self.assertEqual(before, after)
        self.assertEqual(self.problems(), [])

    def test_medium_findings_do_not_block_publish(self):
        self.adjudicate_case()
        self.ack_every_high()
        remaining = adjudication_service.payload(self.conn, self.case_id)
        self.assertTrue([f for f in remaining["findings"]
                         if f["severity"] == "medium"
                         and not f["acknowledgement"]],
                        "this test is vacuous without an unanswered medium")
        self.assertEqual(self.problems(), [])

    def test_a_later_run_reinstates_the_gate(self):
        """An acknowledgement answers one finding, not the case. Re-running Call C
        produces new finding rows, and those are unanswered again."""
        self.adjudicate_case()
        self.ack_every_high()
        self.assertEqual(self.problems(), [])
        self.adjudicate_case()
        self.assertTrue(any("adjudication finding" in p
                            for p in self.problems()))

    def test_a_published_case_refuses_adjudication(self):
        service.publish(self.conn, self.case_id, "head.b", NOW)
        with self.assertRaises(ServiceError) as caught:
            self.adjudicate_case()
        self.assertEqual(caught.exception.code, "case_published")

    def test_a_published_case_refuses_an_acknowledgement(self):
        payload = self.adjudicate_case()
        finding_id = [f["id"] for f in payload["findings"]
                      if f["severity"] == "high"][0]
        self.ack_every_high()
        service.publish(self.conn, self.case_id, "head.b", NOW)
        with self.assertRaises(ServiceError) as caught:
            adjudication_service.acknowledge(
                self.conn, self.case_id, finding_id, "accepted", "late", "x", NOW)
        self.assertEqual(caught.exception.code, "case_published")


# ── over HTTP ────────────────────────────────────────────────────────────────
class Http(unittest.TestCase):
    """The endpoints, against a real socket. A client must not be able to route
    around an invariant by talking to the API instead of the library."""

    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_adjudication.db")
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        cls.case_id = seed(conn)
        seed_users(conn)
        conn.close()
        server.set_adjudication_client(scripted())
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.set_adjudication_client(None)

    def call(self, method, path, body=None, actor="analyst.a"):
        if actor is None:
            return ApiClient(self.port, username=None).call(method, path, body)
        if not hasattr(self, "_clients"):
            type(self)._clients = {}
        if actor not in self._clients:
            self._clients[actor] = ApiClient(self.port, actor)
        return self._clients[actor].call(method, path, body)

    def base(self):
        return "/api/cases/%s/adjudication" % self.case_id

    def test_get_before_any_run_is_200_with_an_empty_result(self):
        status, body = self.call("GET", self.base())
        self.assertEqual(status, 200)
        self.assertIn("findings", body)

    def test_run_then_get_returns_the_same_findings(self):
        status, ran = self.call("POST", self.base())
        self.assertEqual(status, 200)
        self.assertTrue(ran["findings"])
        _, fetched = self.call("GET", self.base())
        self.assertEqual([f["id"] for f in fetched["findings"]],
                         [f["id"] for f in ran["findings"]])

    def test_no_finding_reaches_the_client_carrying_an_answer(self):
        _, body = self.call("POST", self.base())
        for finding in body["findings"]:
            self.assertEqual(set(finding) & FORBIDDEN_KEYS, set(), finding)

    def test_an_acknowledgement_without_a_note_is_400(self):
        _, body = self.call("POST", self.base())
        high = [f for f in body["findings"] if f["severity"] == "high"][0]
        status, error = self.call(
            "POST", "%s/findings/%d/ack" % (self.base(), high["id"]),
            {"disposition": "accepted"})
        self.assertEqual(status, 400)
        self.assertEqual(error["error"]["code"], "note_required")

    def test_a_non_numeric_finding_id_is_400(self):
        status, error = self.call("POST", "%s/findings/abc/ack" % self.base(),
                                  {"disposition": "accepted", "note": "n"})
        self.assertEqual(status, 400)
        self.assertEqual(error["error"]["code"], "bad_id")

    def test_a_missing_disposition_is_400(self):
        _, body = self.call("POST", self.base())
        high = [f for f in body["findings"] if f["severity"] == "high"][0]
        status, _ = self.call(
            "POST", "%s/findings/%d/ack" % (self.base(), high["id"]), {"note": "n"})
        self.assertEqual(status, 400)

    def test_an_acknowledgement_over_http_records_the_actor_from_the_header(self):
        _, body = self.call("POST", self.base())
        high = [f for f in body["findings"] if f["severity"] == "high"][0]
        status, out = self.call(
            "POST", "%s/findings/%d/ack" % (self.base(), high["id"]),
            {"disposition": "disputed", "note": "the cited item says otherwise"},
            actor="analyst.b")
        self.assertEqual(status, 200)
        acked = [f for f in out["findings"] if f["id"] == high["id"]][0]
        self.assertEqual(acked["acknowledgement"]["actor"], "analyst.b")

    def test_an_acknowledgement_requires_a_session(self):
        _, body = self.call("POST", self.base())
        high = [f for f in body["findings"] if f["severity"] == "high"][0]
        status, error = self.call(
            "POST", "%s/findings/%d/ack" % (self.base(), high["id"]),
            {"disposition": "accepted", "note": "n"}, actor=None)
        self.assertEqual(status, 401)
        self.assertEqual(error["error"]["code"], "not_authenticated")

    def test_an_unknown_case_is_404(self):
        status, _ = self.call("GET", "/api/cases/CASE-nope/adjudication")
        self.assertEqual(status, 404)

    def test_wrong_method_is_405(self):
        status, _ = self.call("PUT", self.base())
        self.assertEqual(status, 405)


if __name__ == "__main__":
    unittest.main()
