"""Use cases.

This layer owns every invariant that a client could otherwise route around. The two
that matter most:

NUMERIC PARAMETERS ARE ENGINE-ANSWERED ONLY. build_inputs() takes numeric answers
from resolve_numeric_parameter over the confirmed financial lines and never consults
the decisions table for them. So a client POSTing a decision for a numeric parameter
cannot change its option code -- not because the handler checks, but because nothing
reads what it wrote. record_decision() also refuses it outright, so the client gets
told rather than silently ignored.

THE ENGINE NEVER READS A CLOCK. months_since_period_end is derived from
case.assessment_date, a value fixed when the case was created -- never from today.
If it were computed per request, a stored rating would silently change grade as
months passed, which is exactly the drift the replay test exists to catch.
"""
import json
import uuid
from typing import Any, Dict, List, Mapping, Optional, Tuple

from config.loader import freeze
from financials.accounts import ACCOUNTS, account
from financials.confirm import Confirmation
from financials.contract import (
    AuditStatus, Basis, ConfirmedLine, ContractError, DeclarationKind,
    DeclarationSource, PeriodType, parse_submission,
)
from financials.gates import GateContext, Severity, run_gates
from financials.normalise import from_canonical, to_canonical
from financials.ratios import format_value, resolve_numeric_parameter
from rating_engine import compute
from rating_engine.models import (
    Override, ParameterAnswer, ParamState, ScorecardInputs,
)

from . import db, repo

ENGINE_VERSION = "1.0.0"


class ServiceError(Exception):
    """A refusal the client should be told about, with an HTTP status."""

    def __init__(self, status: int, code: str, message: str, detail: Any = None):
        self.status = status
        self.code = code
        self.message = message
        self.detail = detail
        super().__init__(message)


class NotFound(ServiceError):
    def __init__(self, what: str):
        super().__init__(404, "not_found", "%s not found" % what)


def new_id(prefix: str) -> str:
    return "%s-%s" % (prefix, uuid.uuid4().hex[:12])


def canonical_actor(actor: str) -> str:
    """Casefold and collapse whitespace.

    The four-eyes check is a string comparison, so `alice` and `Alice` would
    otherwise be two different people and one of them could approve the other's
    override. Only the canonical form is ever stored.
    """
    return " ".join(str(actor or "").split()).casefold()


# ── config ───────────────────────────────────────────────────────────────────
def frozen(conn, case_id: str):
    raw = repo.frozen_config(conn, case_id)
    return freeze(raw, set(ACCOUNTS)), raw


def expected_basis(config) -> Optional[str]:
    """The consolidation basis the model's numeric parameters declare.

    A PREFERENCE, not a requirement. Gate 7 used to reject any period whose
    basis differed from this, which meant a borrower whose statements only came
    standalone could not be rated at all. The rule is now consolidated when both
    columns are available and otherwise whichever one is, so a disagreement with
    the declaration is flagged for an analyst rather than refused.

    Derived, not hardcoded. A model mixing bases across its own parameters is
    still a methodology error -- that is about the config's coherence, not about
    the submission -- so it raises rather than picking one.
    """
    declared = {p.basis for _, p in config.all_parameters if p.basis}
    if not declared:
        return None
    if len(declared) > 1:
        raise ServiceError(
            500, "mixed_basis",
            "This model declares more than one consolidation basis (%s). Which basis "
            "the financials must be on is a methodology decision, not something this "
            "service can pick." % ", ".join(sorted(declared)))
    return declared.pop()


# ── inputs ───────────────────────────────────────────────────────────────────
def months_between(start_iso: str, end_iso: str) -> int:
    sy, sm = int(start_iso[0:4]), int(start_iso[5:7])
    ey, em = int(end_iso[0:4]), int(end_iso[5:7])
    return (ey - sy) * 12 + (em - sm)


def _confirmation_from_rows(lines: List[dict]) -> Confirmation:
    conf = Confirmation(submission_id=lines[0]["submission_id"] if lines else "",
                        confirmed_by="")
    for row in lines:
        conf.lines.append(ConfirmedLine(
            account_code=row["account_code"],
            period_start=row["period_start"], period_end=row["period_end"],
            period_type=PeriodType(row["period_type"]), basis=Basis(row["basis"]),
            audit_status=AuditStatus(row["audit_status"]),
            canonical_value=row["canonical_value"],
            canonical_currency=row["canonical_currency"],
            declared_scale=row["declared_scale"],
            declaration_source=DeclarationSource(
                kind=DeclarationKind(row["declaration_kind"]),
                source_ref_id=row["declaration_ref"]),
            source_ref_id=row["source_ref_id"],
            not_reported_reason=row["not_reported_reason"],
            proposed_value=row["proposed_value"],
            corrected_by=row["corrected_by"]))
    return conf


def rule_variables(conn, case_id: str) -> Dict[str, Any]:
    """Non-financial variables from the case, financial ones from confirmed lines."""
    case = repo.get_case(conn, case_id)
    submission = repo.current_submission(conn, case_id)
    out: Dict[str, Any] = {"non_cooperation": False, "parent_support": "none"}

    if submission is None:
        return out
    payload = json.loads(submission["payload_json"])
    lines = repo.financial_lines(conn, case_id, submission["id"])
    if not lines:
        return out
    # Resolve the basis BEFORE picking the period. Taking the latest period end
    # first and then reading its lines mixes the two columns whenever both exist
    # for that period.
    basis = repo.basis_for(conn, case_id, submission["id"])
    on_basis = [l for l in lines if basis is None or l["basis"] == basis]
    if not on_basis:
        return out
    period_end = max(l["period_end"] for l in on_basis)

    for row in on_basis:
        if row["period_end"] == period_end and row["canonical_value"] is not None:
            out[row["account_code"].lower()] = row["canonical_value"]

    # From the case's fixed assessment_date -- never from the wall clock.
    out["months_since_period_end"] = months_between(period_end, case["assessment_date"])
    out["audit_opinion"] = payload.get("audit_opinion", "unmodified")
    out.update(payload.get("rule_variables") or {})
    return out


# Outcomes an analyst may answer for. NO_BAND is deliberately absent: it means
# the value computed fine but the configured bands do not cover it, which is a
# config defect to fix rather than a gap for a person to paper over. Permitting
# it here would recreate the fallback option codes §5 forbids.
KEYABLE_OUTCOMES = ("missing_operand", "denominator_zero")


def numeric_answers(conn, case_id: str, config) -> Tuple[Dict[str, ParameterAnswer], dict]:
    submission = repo.current_submission(conn, case_id)
    if submission is None:
        values: Dict[str, Optional[int]] = {}
        period_end = None
    else:
        lines = repo.financial_lines(conn, case_id, submission["id"])
        basis = repo.basis_for(conn, case_id, submission["id"])
        on_basis = [l for l in lines if basis is None or l["basis"] == basis]
        period_end = max((l["period_end"] for l in on_basis), default=None)
        values = repo.confirmed_values(conn, case_id, submission["id"],
                                       period_end, basis) \
            if period_end else {}

    decisions = repo.current_decisions(conn, case_id)
    answers: Dict[str, ParameterAnswer] = {}
    derivations: Dict[str, dict] = {}
    for _, param in config.all_parameters:
        if param.kind.value != "numeric_derived":
            continue
        code = param.parameter_code
        res = resolve_numeric_parameter(param, values)
        keyed = decisions.get(code)

        # THE FORMULA WINS WHENEVER IT CAN RUN. If the missing figure arrives in
        # a corrected submission, the computed band takes over and the keyed
        # answer is set aside rather than silently continuing to drive the
        # rating -- a hand-entered answer outliving the reason it was needed is
        # the failure mode this ordering prevents.
        if res.outcome.value == "resolved" or not keyed:
            answers[code] = ParameterAnswer(
                state=res.state, option_code=res.option_code, source="engine")
            superseded = bool(keyed) and res.outcome.value == "resolved"
        else:
            answers[code] = ParameterAnswer(
                state=ParamState(keyed["state"]),
                option_code=keyed["decided_option"],
                # A DIFFERENT source, not "engine" and not plain "analyst": the
                # whole point is that this entry must not be mistakable for a
                # computed band.
                source="analyst_keyed")
            superseded = False

        derivations[code] = {
            "outcome": res.outcome.value,
            # `value` is a float for the JSON payload; `value_exact` is the
            # canonical text form that gets persisted and replayed.
            "value": None if res.value is None else float(round(res.value, 4)),
            "value_exact": format_value(res.value),
            "option_code": res.option_code, "detail": res.detail,
            "operands": dict(res.operands or {}),
            "keyable": res.outcome.value in KEYABLE_OUTCOMES,
            "keyed": answers[code].source == "analyst_keyed",
            "keyed_answer_superseded": superseded,
            "keyed_reason": (keyed or {}).get("keyed_reason") or "",
            "keyed_by": (keyed or {}).get("decided_by") if keyed else None,
        }
    return answers, derivations


def build_inputs(conn, case_id: str, config) -> Tuple[ScorecardInputs, dict]:
    """The authoritative engine input for a case, assembled from persisted state."""
    num, derivations = numeric_answers(conn, case_id, config)
    decisions = repo.current_decisions(conn, case_id)
    run = repo.latest_run(conn, case_id)
    assessments = repo.parameter_assessments(conn, case_id, run["id"]) if run else {}

    answers: Dict[str, ParameterAnswer] = {}
    for _, param in config.all_parameters:
        code = param.parameter_code
        if param.kind.value == "numeric_derived":
            # numeric_answers has already layered a keyed answer where the
            # formula could not resolve, so the decision must NOT be applied
            # again here -- doing so would relabel it "analyst" and lose the
            # distinction from a computed band.
            answers[code] = num.get(
                code, ParameterAnswer(ParamState.INSUFFICIENT_EVIDENCE, None))
            continue
        decision = decisions.get(code)
        if decision:
            answers[code] = ParameterAnswer(
                state=ParamState(decision["state"]),
                option_code=decision["decided_option"], source="analyst")
            continue
        assessment = assessments.get(code)
        if assessment:
            answers[code] = ParameterAnswer(
                state=ParamState(assessment["state"]),
                option_code=assessment["recommended_option"],
                source="ai_recommended")
        else:
            answers[code] = ParameterAnswer(ParamState.INSUFFICIENT_EVIDENCE, None)

    override_row = repo.current_override(conn, case_id)
    override = None
    if override_row and override_row["approved_by"]:
        override = Override(
            notches=override_row["notches"], reason_code=override_row["reason_code"],
            requested_by=override_row["requested_by"],
            approved_by=override_row["approved_by"])

    return ScorecardInputs(answers, rule_variables(conn, case_id), override), derivations


# ── rating ───────────────────────────────────────────────────────────────────
def serialise_result(result) -> dict:
    return {
        "base_score": None if result.base_score is None else round(result.base_score, 4),
        "base_grade": result.base_grade, "final_grade": result.final_grade,
        "pd": result.pd, "publishable": result.publishable,
        "blockers": [{"code": b.code, "detail": b.detail} for b in result.blockers],
        "silo_scores": {k: (None if v is None else round(v, 2))
                        for k, v in result.silo_scores.items()},
        "group_scores": {k: (None if v is None else round(v, 2))
                         for k, v in result.group_scores.items()},
        # The tree path's own scores. Empty on the group path, which is how a
        # reader tells which aggregation a rating came from.
        "node_scores": {k: (None if v is None else round(v, 2))
                        for k, v in (result.node_scores or {}).items()},
        "scorecard_scores": {k: (None if v is None else round(v, 2))
                             for k, v in (result.scorecard_scores or {}).items()},
        "steps": [{"step": s.step, "name": s.name, "rule_id": s.rule_id,
                   "before": _plain(s.before), "after": _plain(s.after),
                   "inputs": {k: _plain(v) for k, v in s.inputs.items()}}
                  for s in result.steps],
    }


def _plain(value):
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _serialise_inputs(inputs: ScorecardInputs) -> dict:
    """Exactly what the engine was given, so the replay test can re-run it."""
    return {
        "answers": {c: {"state": a.state.value, "option_code": a.option_code,
                        "source": a.source} for c, a in inputs.answers.items()},
        "rule_variables": {k: _plain(v) for k, v in inputs.rule_variables.items()},
        "override": None if inputs.override is None else {
            "notches": inputs.override.notches,
            "reason_code": inputs.override.reason_code,
            "requested_by": inputs.override.requested_by,
            "approved_by": inputs.override.approved_by},
    }


def rate(conn, case_id: str) -> Tuple[dict, dict]:
    config, _ = frozen(conn, case_id)
    inputs, derivations = build_inputs(conn, case_id, config)
    result = compute(config, inputs)
    return serialise_result(result), derivations


def store_rating(conn, case_id: str, actor: str, reason: str, now: str) -> dict:
    config, _ = frozen(conn, case_id)
    inputs, derivations = build_inputs(conn, case_id, config)
    result = compute(config, inputs)
    payload = serialise_result(result)
    rating_id = db.insert(conn, "rating_result", {
        "case_id": case_id, "engine_version": ENGINE_VERSION,
        "config_hash": config.config_hash,
        "inputs_json": db.as_json(_serialise_inputs(inputs)),
        "base_score": payload["base_score"], "base_grade": payload["base_grade"],
        "final_grade": payload["final_grade"], "pd": payload["pd"],
        "publishable": 1 if payload["publishable"] else 0,
        "result_json": db.as_json(payload), "reason": reason,
        "created_by": actor, "created_at": now,
    })
    _store_derivations(conn, case_id, rating_id, config, derivations)
    return payload


def _store_derivations(conn, case_id, rating_id, config, derivations) -> None:
    for code, derivation in (derivations or {}).items():
        param = config.parameter(code)
        db.insert(conn, "rating_derivation", {
            "rating_id": rating_id, "case_id": case_id, "parameter_code": code,
            "formula": param.formula or "", "formula_version": param.formula_version,
            "outcome": derivation["outcome"],
            "value": derivation.get("value_exact"),
            "option_code": derivation["option_code"],
            "operands_json": db.as_json(derivation["operands"]),
        })


# ── decisions ────────────────────────────────────────────────────────────────
DECISIONS = {"accept", "modify", "not_applicable", "request_info"}


def record_decision(conn, case_id: str, parameter_code: str, decision: str,
                    option: Optional[str], actor: str, rationale: str,
                    now: str) -> dict:
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    if case["status"] == "published":
        raise ServiceError(409, "case_published",
                           "This case is published. Decisions can no longer change; "
                           "create a new assessment instead.")
    config, _ = frozen(conn, case_id)
    try:
        param = config.parameter(parameter_code)
    except KeyError:
        raise NotFound("parameter %s" % parameter_code)

    if decision not in DECISIONS:
        raise ServiceError(400, "bad_decision",
                           "decision must be one of %s" % sorted(DECISIONS))

    keyed_outcome = keyed_detail = ""
    if param.kind.value == "numeric_derived":
        # Permitted only where the formula CANNOT run. Where it can, the
        # original argument stands in full: hand-picking an option would produce
        # a scorecard entry indistinguishable from a computed band while
        # bypassing the formula, the contract and the override policy.
        _num, derivations = numeric_answers(conn, case_id, config)
        derivation = derivations.get(parameter_code) or {}
        if not derivation.get("keyable"):
            raise ServiceError(
                409, "engine_answered",
                "%s is computed from the confirmed financials by %s, and the "
                "formula resolves, so an analyst cannot select an option for "
                "it: that would produce a scorecard entry indistinguishable "
                "from a computed band while bypassing the formula and the "
                "override policy. Correct the submission, or request a bounded "
                "override." % (parameter_code, param.formula))
        if decision not in ("modify", "not_applicable", "request_info"):
            raise ServiceError(
                400, "bad_decision",
                "There is no recommendation to accept for %s -- the formula "
                "could not resolve it. Key an answer with `modify`, or record "
                "`request_info`." % parameter_code)
        if decision == "modify" and not (rationale or "").strip():
            raise ServiceError(
                400, "reason_required",
                "%s could not be computed (%s), so keying an answer by hand "
                "replaces a formula with a judgement. That needs a reason on "
                "the record." % (parameter_code, derivation.get("detail")
                                 or derivation.get("outcome")))
        keyed_outcome = derivation.get("outcome") or ""
        keyed_detail = derivation.get("detail") or ""

    # A HUMAN CAN ONLY OVERRIDE. An AI-scored parameter the model has not
    # answered yet has nothing to override, and letting a person answer it
    # first would make them the primary source for a rating the model is
    # supposed to produce -- the analyst's answer would be indistinguishable
    # in the scorecard from one the model reached and a reviewer checked.
    #
    # "Not answered" includes a model that RAN and returned
    # insufficient_evidence: that is an answer, and overriding it is exactly
    # what an analyst is for. What is refused is answering before the model
    # has been asked at all.
    if param.kind.ai_scored:
        run = repo.latest_run(conn, case_id)
        stored = (repo.parameter_assessments(conn, case_id, run["id"])
                  if run else {})
        if parameter_code not in stored:
            raise ServiceError(
                409, "not_assessed",
                "%s has not been assessed yet, so there is nothing to "
                "override. This model is AI-scored end to end and a person "
                "changes an answer rather than making one: an analyst answer "
                "recorded first would sit in the scorecard looking exactly "
                "like a model answer somebody had reviewed. Run the "
                "assessment for this parameter first (POST "
                "/api/cases/%s/assess/%s), then override what it says."
                % (parameter_code, case_id, parameter_code))

    if decision == "not_applicable":
        if not param.allow_not_applicable:
            raise ServiceError(
                409, "na_not_permitted",
                "%s cannot be marked not applicable: the model requires an answer."
                % parameter_code)
        state, option = ParamState.NOT_APPLICABLE, None
    elif decision == "request_info":
        state, option = ParamState.INSUFFICIENT_EVIDENCE, None
    else:
        if option not in param.option_codes:
            raise ServiceError(
                400, "bad_option",
                "%r is not an active option of %s. Valid options: %s."
                % (option, parameter_code, ", ".join(sorted(param.option_codes))))
        state = ParamState.ANSWERED

    # accept vs modify is derived here, not trusted from the client: the audit
    # trail must record whether the analyst agreed with the model, and a client
    # asserting "accept" while choosing something else would falsify that.
    #
    # A KEYED answer is exempt. There was no recommendation to agree with -- the
    # formula could not run -- but a numeric parameter's assessment row still
    # carries the option the formula produced on some earlier submission, so the
    # comparison below matched it and recorded "accept". The audit trail then
    # said the analyst accepted a recommendation that did not exist.
    if decision in ("accept", "modify") and not keyed_outcome:
        run = repo.latest_run(conn, case_id)
        recommended = None
        if run:
            stored = repo.parameter_assessments(conn, case_id, run["id"])
            recommended = (stored.get(parameter_code) or {}).get(
                "recommended_option")
        decision = "accept" if option == recommended else "modify"

    previous = repo.current_decisions(conn, case_id).get(parameter_code)
    with db.tx(conn):
      decision_id = db.insert(conn, "analyst_decision", {
        "case_id": case_id, "parameter_code": parameter_code, "decision": decision,
        "decided_option": option, "state": state.value, "rationale": rationale,
        "decided_by": actor, "decided_at": now,
          "supersedes_id": previous["id"] if previous else None,
          # Empty for an ordinary qualitative decision. Populated only when the
          # analyst is standing in for a formula that could not run, and the
          # engine's reason is captured here at the moment of keying so the row
          # can be read later without re-deriving why the gap existed.
          "keyed_outcome": keyed_outcome or None,
          "keyed_detail": keyed_detail,
          "keyed_reason": rationale if keyed_outcome else "",
      })
      repo.record_audit(conn, case_id, actor,
                        "decision.keyed" if keyed_outcome
                        else "decision.recorded",
                        "parameter", parameter_code,
                        before=None if not previous else {
                            "state": previous["state"],
                            "option": previous["decided_option"]},
                        after={"state": state.value, "option": option,
                               "decision": decision,
                               **({"keyed_because": keyed_outcome,
                                   "keyed_detail": keyed_detail}
                                  if keyed_outcome else {})}, at=now)
      rating = store_rating(conn, case_id, actor, "decision", now)
    return {"decision_id": decision_id, "rating": rating}


# ── financial correction ─────────────────────────────────────────────────────
def correct_financial_line(conn, case_id: str, account_code: str, value: float,
                           actor: str, now: str) -> dict:
    """A correction supersedes the whole submission -- lines are immutable."""
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    if case["status"] == "published":
        raise ServiceError(409, "case_published",
                           "This case is published; financials can no longer change.")
    if account_code not in ACCOUNTS:
        raise ServiceError(400, "unknown_account",
                           "%r is not in the canonical account list." % account_code)
    submission = repo.current_submission(conn, case_id)
    if submission is None:
        raise NotFound("financial submission for case %s" % case_id)

    lines = repo.financial_lines(conn, case_id, submission["id"])
    target = [l for l in lines if l["account_code"] == account_code]
    if not target:
        raise ServiceError(404, "line_not_found",
                           "%s is not in this submission." % account_code)

    # Re-run the twelve gates against the CORRECTED payload. Copying the previous
    # report forward would let a correction that breaks the balance sheet through
    # while carrying a clean report — the gates would be decoration.
    payload = json.loads(submission["payload_json"])
    applied = False
    for period in payload.get("periods", []):
        for line in period.get("lines", []):
            if line.get("account_code") == account_code:
                line["value"] = value
                line.pop("not_reported_reason", None)
                applied = True
    if not applied:
        raise ServiceError(404, "line_not_found",
                           "%s is not in this submission's payload." % account_code)

    try:
        proposed = parse_submission(payload)
    except ContractError as exc:
        raise ServiceError(400, "contract_violation",
                           "The corrected submission is malformed.",
                           detail=exc.problems)

    config, _ = frozen(conn, case_id)
    required = set()
    for _, param in config.all_parameters:
        required |= set(param.required_accounts)
    findings = run_gates(GateContext(
        submission=proposed, case_entity={"reg_no": case["reg_no"],
                                          "legal_name": case["borrower_name"]},
        required_accounts=required, expected_basis=expected_basis(config),
        known_source_refs=repo.source_ref_ids(conn, case_id),
        assessment_date=case["assessment_date"]))
    report = [{"gate": f.gate, "severity": f.severity.value, "message": f.message,
               "accounts": list(f.accounts)} for f in findings]
    rejections = [f for f in findings if f.severity is Severity.REJECT]
    if rejections:
        raise ServiceError(
            409, "gates_rejected",
            "Setting %s to %s fails %d ingest gate(s), so it cannot be confirmed."
            % (account_code, value, len(rejections)),
            detail=["%s: %s" % (f.gate, f.message) for f in rejections])

    new_sub = new_id("SUB")
    with db.tx(conn):
      db.insert(conn, "financial_submission", {
        "id": new_sub, "case_id": case_id, "document_id": submission["document_id"],
        "extraction_run_id": submission["extraction_run_id"],
        "payload_hash": submission["payload_hash"],
        "payload_json": json.dumps(payload, sort_keys=True), "status": "confirmed",
        "validation_report_json": db.as_json(report),
        "confirmed_by": actor, "confirmed_at": now,
          "supersedes_id": submission["id"], "created_at": now,
      })
      before = None
      for row in lines:
          canonical = row["canonical_value"]
          corrected_by = row["corrected_by"]
          if row["account_code"] == account_code:
              before = canonical
              canonical = to_canonical(value, row["declared_scale"],
                                       row["canonical_currency"])
              corrected_by = actor
          db.insert(conn, "financial_line", {
            "submission_id": new_sub, "case_id": case_id,
            "account_code": row["account_code"],
            "period_start": row["period_start"], "period_end": row["period_end"],
            "period_type": row["period_type"], "basis": row["basis"],
            "audit_status": row["audit_status"], "canonical_value": canonical,
            "canonical_currency": row["canonical_currency"],
            "declared_scale": row["declared_scale"],
            "declaration_kind": row["declaration_kind"],
            "declaration_ref": row["declaration_ref"],
            "source_ref_id": row["source_ref_id"],
            "not_reported_reason": row["not_reported_reason"],
              "proposed_value": row["proposed_value"], "corrected_by": corrected_by,
          })
      repo.record_audit(conn, case_id, actor, "financials.corrected", "account",
                        account_code, before={"canonical_value": before},
                        after={"declared_value": value, "submission": new_sub}, at=now)
      rating = store_rating(conn, case_id, actor, "financial_correction", now)
    return {"submission_id": new_sub, "rating": rating}


# ── overrides ────────────────────────────────────────────────────────────────
def _refuse_if_published(case: dict, what: str) -> None:
    if case["status"] == "published":
        raise ServiceError(
            409, "case_published",
            "This case is published, so %s can no longer change it. A published "
            "rating is a record; supersede it with a new assessment instead." % what)


def request_override(conn, case_id: str, notches: int, reason_code: str,
                     rationale: str, actor: str, now: str) -> dict:
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    _refuse_if_published(case, "an override")
    if isinstance(notches, bool) or not isinstance(notches, int):
        raise ServiceError(400, "bad_notches",
                           "notches must be a whole number of rating notches.")
    config, _ = frozen(conn, case_id)
    policy = config.override_policy
    if notches > policy.max_notches_up or -notches > policy.max_notches_down:
        raise ServiceError(
            400, "override_out_of_bounds",
            "This model permits at most +%d / -%d notches; %+d was requested."
            % (policy.max_notches_up, policy.max_notches_down, notches))
    if policy.reason_codes and reason_code not in policy.reason_codes:
        raise ServiceError(400, "bad_reason_code",
                           "reason_code must be one of %s."
                           % ", ".join(policy.reason_codes))
    previous = repo.current_override(conn, case_id)
    override_id = db.insert(conn, "override_request", {
        "case_id": case_id, "notches": notches, "reason_code": reason_code,
        "rationale": rationale, "requested_by": actor, "created_at": now,
        "supersedes_id": previous["id"] if previous else None,
    })
    repo.record_audit(conn, case_id, actor, "override.requested", "override",
                      str(override_id),
                      after={"notches": notches, "reason_code": reason_code}, at=now)
    return {"override_id": override_id, "rating": rate(conn, case_id)[0]}


def approve_override(conn, case_id: str, override_id: int, actor: str,
                     now: str) -> dict:
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    # Without this, an override requested before publication could be approved
    # after it and silently rewrite the published grade.
    _refuse_if_published(case, "approving an override")
    current = repo.current_override(conn, case_id)
    if current is None or current["id"] != override_id:
        raise NotFound("pending override %s" % override_id)
    if current["approved_by"]:
        raise ServiceError(409, "already_approved", "This override is already approved.")
    if canonical_actor(actor) == canonical_actor(current["requested_by"]):
        raise ServiceError(
            403, "not_four_eyes",
            "An override must be approved by someone other than the person who "
            "requested it. %s requested this one." % current["requested_by"])
    # override_request is append-only: approval is a new superseding row.
    with db.tx(conn):
      new_row = db.insert(conn, "override_request", {
        "case_id": case_id, "notches": current["notches"],
        "reason_code": current["reason_code"], "rationale": current["rationale"],
        "requested_by": current["requested_by"], "approved_by": actor,
        "approved_at": now, "created_at": now, "supersedes_id": current["id"],
      })
      repo.record_audit(conn, case_id, actor, "override.approved", "override",
                        str(new_row), after={"approved_by": actor}, at=now)
      rating = store_rating(conn, case_id, actor, "override", now)
    return {"override_id": new_row, "rating": rating}


# ── publish ──────────────────────────────────────────────────────────────────
def publish_readiness(conn, case_id: str, config=None, result=None) -> List[str]:
    """Every precondition for publishing, as a list of outstanding problems.

    Called by BOTH publish() and the case payload, so the button in the UI cannot
    disagree with what publish() will do. `rating.publishable` answers a narrower
    question -- the engine's own blockers -- and must never drive the button on its
    own: an engine-publishable case can still be missing analyst decisions.
    """
    if config is None:
        config, _ = frozen(conn, case_id)
    if result is None:
        inputs, _ = build_inputs(conn, case_id, config)
        result = compute(config, inputs)

    problems: List[str] = []
    if not result.publishable:
        problems.extend("%s: %s" % (b.code, b.detail) for b in result.blockers)

    # Every non-numeric parameter needs an explicit analyst decision. An AI
    # recommendation that nobody looked at is not a decision.
    decisions = repo.current_decisions(conn, case_id)
    for _, param in config.all_parameters:
        if param.kind.value == "numeric_derived":
            continue
        if param.parameter_code not in decisions:
            problems.append("%s has no analyst decision" % param.parameter_code)

    submission = repo.current_submission(conn, case_id)
    if submission is None:
        problems.append("no financial submission")
    elif not submission["confirmed_by"]:
        problems.append(
            "the financial submission %s has not been confirmed by anyone"
            % submission["id"])
    elif any(f.get("severity") == "reject" for f in
             json.loads(submission["validation_report_json"] or "[]")):
        problems.append("the financial submission has unresolved rejecting gates")

    # A high-severity adjudication finding says the scorecard contradicts itself.
    # Publishing over one without a word from anybody would make Call C decorative
    # at the only moment it matters. Imported here because adjudication reads
    # service, and a module-level import would be circular.
    from . import adjudication_service
    for finding in adjudication_service.unacknowledged_high(conn, case_id):
        problems.append("adjudication finding %d is unanswered: %s"
                        % (finding["id"], finding["summary"]))
    return problems


def publish(conn, case_id: str, actor: str, now: str) -> dict:
    """Every precondition is checked here. A client that lies cannot publish."""
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    if case["status"] == "published":
        raise ServiceError(409, "already_published",
                           "This case was already published.")

    config, _ = frozen(conn, case_id)
    inputs, _ = build_inputs(conn, case_id, config)
    result = compute(config, inputs)
    payload = serialise_result(result)

    problems = publish_readiness(conn, case_id, config, result)
    if problems:
        raise ServiceError(
            409, "not_publishable",
            "This case cannot be published yet: %d item(s) outstanding."
            % len(problems), detail=problems)

    _, publish_derivations = build_inputs(conn, case_id, config)
    inputs_json = _serialise_inputs(inputs)
    # Imported here because explain_service reads this module. A published rating
    # with no stored explanation is the audit gap the explanation exists to close,
    # so both writes share one transaction: if the document cannot be built, the
    # case does not publish.
    from . import explain_service
    with db.tx(conn):
        rating_id = db.insert(conn, "rating_result", {
            "case_id": case_id, "engine_version": ENGINE_VERSION,
            "config_hash": config.config_hash,
            "inputs_json": db.as_json(inputs_json),
            "base_score": payload["base_score"], "base_grade": payload["base_grade"],
            "final_grade": payload["final_grade"], "pd": payload["pd"],
            "publishable": 1, "result_json": db.as_json(payload), "reason": "publish",
            "created_by": actor, "created_at": now,
        })
        _store_derivations(conn, case_id, rating_id, config, publish_derivations)
        document = explain_service.build(conn, case_id, rating_id, payload,
                                        inputs_json, actor, now)
        explain_service.store(conn, case_id, rating_id, document, actor, now)
        repo.set_case_status(conn, case_id, "published")
        repo.record_audit(conn, case_id, actor, "case.published", "case", case_id,
                          after={"final_grade": payload["final_grade"],
                                 "pd": payload["pd"]}, at=now)
    return {"status": "published", "rating": payload,
            "explanation_stored": True}
