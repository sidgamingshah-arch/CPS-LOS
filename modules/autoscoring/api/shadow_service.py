"""Shadow assessment: score a candidate prompt policy without shipping it.

The eval harness measures what is STORED, which answers "did the last change
make things worse" but not "would this change make things worse". That gap is
the reason a prompt policy could not safely be editable: publishing one alters
every future rating, and nothing checked it first.

A shadow run closes it for prompt policies. It re-runs Call B over the cases in
a frozen labelled set using the DRAFT policy, in memory, and scores the
recommendations against the same labels the baseline was scored against. Then
the gate compares the two reports.

TWO PROPERTIES MAKE IT A SHADOW RUN RATHER THAN A RE-ASSESSMENT.

It writes NOTHING to the case: no assessment_run, no parameter_assessment, no
llm_call, no rating. A run that persisted would change the very state the
baseline was measured from, and the comparison would be against a moved target.

It reads each case's FROZEN config and substitutes only the slice under test.
Using the current config instead would confound the change being measured with
every scorecard change made since, and the report could not attribute a
regression to either.

It now covers tier-3 CONFIG revisions on the same terms, because a workbook
that rewrites what a parameter means changes future ratings exactly as a policy
does. A config shadow run applies only the candidate's TEXT to each case's own
frozen config, for the reason spelled out in config_service.overlay_text: the
candidate is built on the current published revision, and swapping an older
case's config wholesale would let a scorecard difference read as a text
regression.

Still narrower than §12's shadow mode, which also covers the scoring
arithmetic. Nothing here measures a weight or a band change, because neither is
editable outside the config file -- the limit is stated rather than implied.
"""
from typing import Dict, List

from assessment import AssessmentMode, assess_case
from evals import Label, build_report
from rating_engine.models import ParameterAnswer, ParamState

from config.loader import freeze
from financials.accounts import ACCOUNTS

from . import (config_service, db, eval_service, ledger_bridge,
               policy_service, repo, service)
from .service import NotFound, ServiceError, new_id


def run(conn, set_id: str, draft_id: str, actor: str, now: str,
        client=None) -> dict:
    """Assess the labelled set's cases under a draft POLICY and report."""
    draft = policy_service.get(conn, draft_id)
    if draft["status"] != "draft":
        raise ServiceError(409, "not_a_draft",
                           "A shadow run measures a draft. That policy is "
                           "already published.")

    def substitute(raw_config):
        shadow = dict(raw_config)
        shadow["prompt_policy"] = dict(draft["policy"])
        return shadow, []

    return _execute(
        conn, set_id, actor, now, client,
        substitute=substitute,
        draft_id=draft_id,
        label="shadow: policy v%s" % draft["version"],
        prompt_version="shadow:policy-v%s" % draft["version"],
        caveat=("SHADOW RUN. Nothing here was written to any case. The "
                "recommendations were produced under draft policy version %s "
                "and scored against the same labels as the baseline; notch "
                "impact is not measured, because no rating was persisted to "
                "measure." % draft["version"]),
        audit_action="policy.shadow_ran",
        attach=policy_service.attach_shadow_run)


def run_config(conn, set_id: str, draft_id: str, actor: str, now: str,
               client=None) -> dict:
    """Assess the labelled set's cases under a draft CONFIG revision."""
    draft = config_service.get(conn, draft_id)
    if draft["status"] != "draft":
        raise ServiceError(409, "not_a_draft",
                           "A shadow run measures a draft. That config "
                           "revision is already published.")

    def substitute(raw_config):
        return config_service.overlay_text(raw_config, draft["config"])

    return _execute(
        conn, set_id, actor, now, client,
        substitute=substitute,
        draft_id=draft_id,
        label="shadow: config r%s" % draft["revision"],
        prompt_version="shadow:config-r%s" % draft["revision"],
        caveat=("SHADOW RUN. Nothing here was written to any case. The "
                "recommendations were produced with the parameter text from "
                "draft config revision %s applied to each case's own frozen "
                "config, and scored against the same labels as the baseline; "
                "notch impact is not measured, because no rating was persisted "
                "to measure." % draft["revision"]),
        audit_action="config.shadow_ran",
        attach=config_service.attach_shadow_run)


def _execute(conn, set_id: str, actor: str, now: str, client, *, substitute,
             draft_id: str, label: str, prompt_version: str, caveat: str,
             audit_action: str, attach) -> dict:
    """The shared body: assess in memory, report, store the run, attach it.

    One body rather than two, because the two callers differ only in WHAT they
    substitute. Two copies is how the "writes nothing to the case" property
    would eventually hold in one of them and not the other.
    """
    if client is None:
        raise ServiceError(
            501, "no_model_provider",
            "A shadow run has to actually call the model -- that is what it "
            "measures. No provider is configured for this deployment.")

    members = eval_service.get_set(conn, set_id)["members"]
    if not members:
        raise ServiceError(400, "empty_set",
                           "This labelled set has no members, so a shadow run "
                           "would measure nothing.")

    wanted: Dict[str, set] = {}
    for member in members:
        wanted.setdefault(member["case_id"], set()).add(
            member["parameter_code"])

    labels: List[Label] = []
    per_case: List[dict] = []
    caveats: List[str] = []
    for case_id, codes in sorted(wanted.items()):
        outcome = _shadow_case(conn, case_id, substitute, client, codes)
        labels.extend(outcome["labels"])
        per_case.append(outcome["summary"])
        caveats.extend("%s: %s" % (case_id, n) for n in outcome["notes"])

    report = build_report(
        set_id=set_id, generated_at=now, labels=labels,
        # No notch impact: that compares the AI's answers to the analyst's on a
        # STORED rating, and nothing here is stored. Reporting a zero would
        # read as "no impact" rather than "not measured".
        notch_impact={"cases_measured": 0, "cases_moving_a_grade": None,
                      "mean_abs_notches": None, "worst_abs_notches": None,
                      "cases": [],
                      "note": "not measured: a shadow run persists no rating"},
        config_hashes=[c["config_hash"] for c in per_case],
        prompt_versions=[prompt_version],
        model_ids=sorted({m for c in per_case for m in c["model_ids"]}))
    # Anything the substitution could not carry across is a caveat on the
    # report, not a log line: it bounds what the number in front of the
    # publisher actually covers.
    report.caveats.extend(caveats)
    report.caveats.insert(0, caveat)

    run_id = new_id("EVR")
    with db.tx(conn):
        db.insert(conn, "eval_run", {
            "id": run_id, "set_id": set_id, "label": label,
            "report_json": db.as_json(report.as_dict()),
            "is_baseline": 0,
            "ran_by": service.canonical_actor(actor), "ran_at": now,
        })
        repo.record_audit(conn, None, actor, audit_action, "eval_run",
                          run_id, after={"draft_id": draft_id,
                                         "set_id": set_id,
                                         "cases": len(per_case),
                                         "labels": len(labels)}, at=now)
    attach(conn, draft_id, run_id, actor, now)
    return {"run_id": run_id, "draft_id": draft_id,
            "cases": per_case, "report": report.as_dict()}


def _shadow_case(conn, case_id: str, substitute, client, codes: set) -> dict:
    """One case, assessed in memory under the substituted config."""
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)

    # The case's OWN frozen config, with only the candidate's slice swapped in.
    # Using the current config instead would confound the change being measured
    # with every scorecard change made since this case was rated.
    config, raw_config = service.frozen(conn, case_id)
    shadow_config, notes = substitute(raw_config)
    # Re-freeze: option descriptions and the parameter text live in the frozen
    # object too, so a config substitution that only edited the raw dict would
    # be half-applied -- the prompt would change and the scoring metadata would
    # not.
    config = freeze(shadow_config, set(ACCOUNTS))

    ledger = ledger_bridge.case_ledger(conn, case_id)
    inputs, _ = service.build_inputs(conn, case_id, config)
    numeric = {c: a for c, a in inputs.answers.items()
               if config.parameter(c).kind.value == "numeric_derived"}
    analyst = {
        code: ParameterAnswer(state=ParamState(row["state"]),
                              option_code=row["decided_option"],
                              source="analyst")
        for code, row in repo.current_decisions(conn, case_id).items()
        if config.parameter(code).kind.value != "numeric_derived"}

    assessments = assess_case(
        config=config, raw_config=shadow_config, case_ledger=ledger,
        borrower_name=case["borrower_name"],
        assessment_date=case["assessment_date"], client=client,
        mode=AssessmentMode.AI_ASSISTED, numeric_answers=numeric,
        analyst_answers=analyst, rule_variables=inputs.rule_variables)

    decisions = repo.current_decisions(conn, case_id)
    labels: List[Label] = []
    for code in sorted(codes):
        decision = decisions.get(code)
        assessment = assessments.get(code)
        if decision is None or assessment is None:
            continue
        try:
            param = config.parameter(code)
        except KeyError:
            continue
        labels.append(Label(
            case_id=case_id, parameter_code=code,
            recommended_option=assessment.recommended_option,
            recommended_state=assessment.state.value,
            decided_option=decision.get("decided_option"),
            decided_state=decision["state"], decision=decision["decision"],
            model_confidence=assessment.model_confidence,
            citations=len(assessment.cited_evidence_ids),
            citations_verified=len([
                eid for eid in assessment.cited_evidence_ids
                if not any(s.startswith("quote_unverified") and eid in s
                           for s in assessment.signals)]),
            validation_failures=tuple(assessment.failures),
            option_order=tuple(o.code for o in param.answer_options),
            # Carried from the stored member row so a blind-reviewed label
            # stays blind-reviewed in the shadow report.
            blind_reviewed=_is_blind(conn, code, case_id),
            decided_at=decision["decided_at"]))

    return {
        "labels": labels,
        "notes": notes,
        "summary": {
            "case_id": case_id, "config_hash": case["config_hash"],
            "parameters": sorted(codes),
            "model_ids": sorted({a.llm_model_id for a in assessments.values()
                                 if a.llm_model_id and a.llm_model_id != "none"}),
        },
    }


def _is_blind(conn, parameter_code: str, case_id: str) -> bool:
    row = db.one(conn, """
        SELECT blind_reviewed FROM eval_set_member
        WHERE case_id = ? AND parameter_code = ?
        ORDER BY id DESC LIMIT 1
    """, (case_id, parameter_code))
    return bool(row and row["blind_reviewed"])
