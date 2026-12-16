#!/usr/bin/env python3
"""End-to-end run: upload -> extraction -> gates -> confirmation -> assessment -> rating.

No network and no API key: the LLM and the extractor are both scripted from
fixtures/acme_case.py, which is also what lets the failure paths be demonstrated
rather than described.

  python3 scripts/demo.py            # ai-assisted
  python3 scripts/demo.py --manual   # assessment_mode = manual, no LLM call
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "fixtures"))

import acme_case as fx
from assessment import AssessmentMode, ScriptedClient, assess_case
from config.loader import load_and_freeze
from financials.accounts import ACCOUNTS
from financials.confirm import (
    confirm_submission, numeric_answers, numeric_derivations, rule_variables_from,
)
from financials.contract import parse_submission
from financials.extraction import ScriptedExtractor
from financials.gates import GateContext, Severity, run_gates
from financials.normalise import from_canonical
from ledger import (
    CaseLedger, DocPage, Document, EvidenceItem, EvidenceKind, LedgerStore, SourceRef,
    SourceTier,
)
from rating_engine import compute
from rating_engine.models import ParameterAnswer, ParamState, ScorecardInputs
import json

W = 78


def _expected_basis(config):
    """Derived from the model, not hardcoded -- see api.service.expected_basis."""
    declared = {p.basis for _, p in config.all_parameters if p.basis}
    return declared.pop() if len(declared) == 1 else None


def rule(char="-"):
    print(char * W)


def head(title):
    print()
    rule("=")
    print(title)
    rule("=")


def main(argv):
    manual = "--manual" in argv
    as_json = "--json" in argv
    root = os.path.join(os.path.dirname(__file__), "..")

    # ---- 0. frozen config -------------------------------------------------
    cfg_path = os.path.join(root, "config", "models", "corp_v1.json")
    config = load_and_freeze(cfg_path, set(ACCOUNTS))
    raw_config = json.load(open(cfg_path, encoding="utf-8"))

    head("0. CASE AND FROZEN MODEL VERSION")
    print("Borrower        : %s" % fx.CASE["borrower_name"])
    print("Case            : %s" % fx.CASE["case_id"])
    print("Assessment date : %s" % fx.CASE["assessment_date"])
    print("Model           : %s v%d (frozen, hash %s)"
          % (config.model_code, config.version, config.config_hash))
    print("Mode            : %s" % ("manual (no LLM call)" if manual else "ai-assisted"))
    print("Parameters      : %d across %d silos"
          % (sum(len(s.parameters) for s in config.silos), len(config.silos)))

    # ---- 1. upload --------------------------------------------------------
    store = LedgerStore()
    case = store.for_case(fx.CASE["case_id"])
    for doc in fx.DOCUMENTS:
        case.add_document(Document(
            id=doc["id"], case_id=fx.CASE["case_id"], entity_id=fx.CASE["entity_id"],
            doc_type=doc["doc_type"], filename=doc["filename"],
            content_hash="sha256:%s" % doc["id"],
            reporting_date=doc.get("reporting_date"),
            period_start=doc.get("period_start"), period_end=doc.get("period_end"),
            consolidation=doc.get("consolidation")))
    for doc_id, page_no, ref_id, text in fx.PAGES:
        case.add_page(DocPage("PG-%s-%d" % (doc_id, page_no), doc_id, page_no, text))
        case.add_source_ref(SourceRef(ref_id, fx.CASE["case_id"], "doc",
                                      document_id=doc_id, page_no=page_no))
    for eid, kind, claim, quote, ref, tier, doc_type, observed in fx.EVIDENCE:
        case.add_evidence(EvidenceItem(
            id=eid, case_id=fx.CASE["case_id"], entity_id=fx.CASE["entity_id"],
            kind=EvidenceKind(kind), claim_text=claim, verbatim_quote=quote,
            source_ref_id=ref, source_tier=SourceTier(tier), doc_type=doc_type,
            observed_date=observed, extraction_run_id="EXR-0006"))

    head("1. UPLOAD AND LEDGER")
    for doc in case.documents():
        print("  %-8s %-16s %-38s %d pages"
              % (doc.id, doc.doc_type, doc.filename, len(case.pages(doc.id))))
    print("  evidence items: %d (all page-anchored)" % len(case.all_evidence()))

    # ---- 2. financial extraction -----------------------------------------
    extractor = ScriptedExtractor(fx.EXTRACTED_PROPOSAL)
    pages = [{"page_no": p.page_no, "source_ref_id": ref,
              "text": case.pages(p.document_id)[0].text}
             for ref, p in []] or []
    proposal_raw = extractor.extract(pages, fx.CASE["borrower_name"],
                                     fx.CASE["case_id"], "DOC-01")
    submission = parse_submission(proposal_raw)
    period = submission.latest

    head("2. FINANCIAL EXTRACTION FROM UPLOAD (proposal)")
    print("Document        : %s   run %s" % (submission.document_id,
                                             submission.extraction_run_id))
    print("Payload hash    : %s" % submission.payload_hash)
    print("Period          : %s to %s (%s, %d months)"
          % (period.period_start, period.period_end, period.period_type.value,
             period.months))
    print("Basis / audit   : %s / %s" % (period.basis.value, period.audit_status.value))
    print("Scale declared  : x%s %s via %s"
          % (int(period.scale), period.currency, period.declaration_source.kind.value))
    print("                  cited at %s: %r"
          % (period.declaration_source.source_ref_id, period.declaration_source.quote))
    print("Lines proposed  : %d (%d reported, %d not reported)"
          % (len(period.lines), sum(1 for l in period.lines if l.reported),
             sum(1 for l in period.lines if not l.reported)))

    # ---- 3. gates ---------------------------------------------------------
    required = set()
    for _, p in config.all_parameters:
        required |= set(p.required_accounts)
    ctx = GateContext(
        submission=submission, case_entity=fx.CASE["entity"],
        required_accounts=required, expected_basis=_expected_basis(config),
        known_source_refs=case.source_ref_ids(),
        assessment_date=fx.CASE["assessment_date"])
    findings = run_gates(ctx)

    head("3. INGEST GATES")
    if not findings:
        print("  all gates passed")
    for f in findings:
        print("  [%-15s] %-15s %s" % (f.gate, f.severity.value, f.message))
    rejected = [f for f in findings if f.severity is Severity.REJECT]
    print("\n  verdict: %s" % ("REJECTED" if rejected else "may proceed to confirmation"))
    if rejected:
        return 1

    # ---- 4. confirmation --------------------------------------------------
    confirmation = confirm_submission(submission, confirmed_by="analyst.sshah",
                                      corrections=fx.ANALYST_CORRECTIONS)
    values = confirmation.values(period.period_end)
    rule_vars = dict(fx.RULE_VARIABLES)
    rule_vars.update(rule_variables_from(confirmation, period.period_end,
                                         fx.CASE["assessment_date"]))

    head("4. ANALYST CONFIRMATION (the human gate)")
    print("Confirmed by    : %s   (extraction proposed; a person confirms)"
          % confirmation.confirmed_by)
    if confirmation.corrections:
        print("Corrections     :")
        for c in confirmation.corrections:
            print("    %s   <- caught against the cited page" % c)
    else:
        print("Corrections     : none")
    print("\n  %-22s %18s  %s" % ("ACCOUNT", "CONFIRMED (INR)", "PAGE"))
    for line in sorted(confirmation.lines, key=lambda l: l.account_code):
        if not line.reported:
            print("  %-22s %18s  %s" % (line.account_code, "not reported",
                                        line.not_reported_reason))
            continue
        major = from_canonical(line.canonical_value, line.canonical_currency)
        print("  %-22s %18s  %s" % (line.account_code, "{:,.2f}".format(major),
                                    line.source_ref_id))

    print("\n  Rule variables derived from the confirmed lines (the engine reads")
    print("  months_since_period_end as an integer; it never touches a clock):")
    for key in ("tangible_net_worth", "total_debt", "months_since_period_end"):
        if key in rule_vars:
            print("    %-26s %s" % (key, rule_vars[key]))

    # ---- 5. numeric resolution -------------------------------------------
    all_params = [p for _, p in config.all_parameters]
    derivations = numeric_derivations(all_params, values)
    num_answers = numeric_answers(all_params, values)

    head("5. NUMERIC PARAMETERS (pure code, no LLM)")
    print("  %-16s %-46s %10s  %s" % ("PARAMETER", "FORMULA", "VALUE", "OPT"))
    for code, res in derivations.items():
        param = config.parameter(code)
        value = "n/a" if res.value is None else "{:.3f}".format(res.value)
        opt = res.option_code or ("-- %s" % res.outcome.value)
        print("  %-16s %-46s %10s  %s"
              % (code, param.formula.replace("ratio.", ""), value, opt))
        if res.outcome.value != "resolved":
            print("      %s" % res.detail)

    # ---- 6. assessment ----------------------------------------------------
    client = None if manual else ScriptedClient(fx.MODEL_RESPONSES, model_id="claude-sonnet-5")
    analyst = {code: ParameterAnswer(ParamState.ANSWERED, opt)
               for code, opt in fx.ANALYST_ANSWERS.items()}
    if manual:
        # In manual mode the analyst answers every qualitative parameter.
        analyst.update({
            "MANAGEMENT_EXPERIENCE": ParameterAnswer(ParamState.ANSWERED, "B"),
            "GOVERNANCE": ParameterAnswer(ParamState.ANSWERED, "C"),
            "COMPETITIVE_POSITION": ParameterAnswer(ParamState.ANSWERED, "B"),
            "CUSTOMER_CONCENTRATION": ParameterAnswer(ParamState.ANSWERED, "B"),
            "ADVERSE_DEVELOPMENTS": ParameterAnswer(ParamState.ANSWERED, "A"),
        })

    assessments = assess_case(
        config=config, raw_config=raw_config, case_ledger=case,
        borrower_name=fx.CASE["borrower_name"],
        assessment_date=fx.CASE["assessment_date"], client=client,
        mode=AssessmentMode.MANUAL if manual else AssessmentMode.AI_ASSISTED,
        numeric_answers=num_answers, analyst_answers=analyst,
        rule_variables=rule_vars)

    head("6. PARAMETER ASSESSMENT")
    print("  %-24s %-6s %-22s %5s %4s %s"
          % ("PARAMETER", "OPT", "STATE", "CONF", "MAT", "REVIEW"))
    for _, param in config.all_parameters:
        a = assessments[param.parameter_code]
        conf = "-" if a.model_confidence is None else "%.2f" % a.model_confidence
        print("  %-24s %-6s %-22s %5s %4s %s"
              % (param.parameter_code, a.recommended_option or "-", a.state.value,
                 conf, a.materiality_notches, "yes" if a.review_required else "no"))

    downgraded = [a for a in assessments.values() if a.failures]
    if downgraded:
        print("\n  Validation chain downgrades (code-side, before an analyst sees it):")
        for a in downgraded:
            for f in a.failures:
                print("    %-24s %s" % (a.parameter_code, f))

    signals = [(a.parameter_code, s) for a in assessments.values() for s in a.signals]
    if signals:
        print("\n  Signals:")
        for code, s in signals:
            print("    %-24s %s" % (code, s))

    # ---- 7. rating --------------------------------------------------------
    answers = {code: a.as_answer() for code, a in assessments.items()}
    result = compute(config, ScorecardInputs(answers, rule_vars))

    head("7. DETERMINISTIC RATING")
    print("  %-16s %s" % ("SILO", "SCORE"))
    for silo in config.silos:
        score = result.silo_scores.get(silo.code)
        print("  %-16s %s" % (silo.code, "n/a" if score is None else "%.2f" % score))
    for group, score in result.group_scores.items():
        print("  %-16s %s" % (group, "n/a" if score is None else "%.2f" % score))
    print()
    print("  base score      : %s" % ("n/a" if result.base_score is None
                                      else "%.2f" % result.base_score))
    print("  base grade      : %s" % result.base_grade)
    print("  final grade     : %s" % result.final_grade)
    print("  PD              : %s" % ("n/a" if result.pd is None else "%.4f" % result.pd))
    print("  publishable     : %s" % result.publishable)

    print("\n  Audit trail (steps_json -- the explanation and the computation are")
    print("  the same object):")
    for step in result.steps:
        arrow = "%s -> %s" % (step.before, step.after)
        label = step.rule_id or step.name
        print("    %2d %-26s %-28s %s" % (step.step, label, arrow,
                                          _brief(step.inputs)))

    if result.blockers:
        print("\n  Blockers preventing PUBLISH (compute still returned a rating,")
        print("  which is what lets materiality routing work mid-assessment):")
        for b in result.blockers:
            print("    %-24s %s" % (b.code, b.detail))

    head("SUMMARY")
    print("Rating %s (PD %.2f%%) -- %s"
          % (result.final_grade, (result.pd or 0) * 100,
             "publishable" if result.publishable else
             "NOT publishable: %d blocker(s)" % len(result.blockers)))
    caps = [s for s in result.steps if s.step == 7]
    for step in caps:
        bit = "bit" if step.before != step.after else "did not bite"
        print("Cap %s %s (%s -> %s): the base grade was already at or below it."
              % (step.rule_id, bit, step.before, step.after)
              if step.before == step.after else
              "Cap %s applied: %s -> %s." % (step.rule_id, step.before, step.after))
    print("Every step above is a row in steps_json, so the scorecard's explanation")
    print("and its arithmetic are the same object.")
    return 0


def _brief(inputs, limit=34):
    if not inputs:
        return ""
    text = ", ".join("%s=%s" % (k, v) for k, v in inputs.items())
    return text if len(text) <= limit else text[:limit - 1] + "…"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
