"""Assemble the case payload the front end consumes.

Deliberately the same shape scripts/export_case.py produces, so one front end serves
both the static snapshot and the live app.

The what-if matrix is kept, but computed HERE from persisted state rather than baked
in at export time. In the static export it existed because the page could not call
the engine; live, it exists because showing the analyst the consequence of every
option before they pick one is worth 61 microsecond-scale engine calls. Either way
the engine is the only thing that produces a grade.
"""
import json
from typing import Any, Dict, List, Optional

from financials.accounts import ACCOUNTS, account
from financials.normalise import from_canonical
from rating_engine import compute
from rating_engine.models import ParameterAnswer, ParamState, ScorecardInputs

from . import (
    adjudication_service, assessment_service, explain_service, index_service,
    repo, research_service, service,
)
from .issues import explain as explain_issues


def _months_between(start_iso: str, end_iso: str) -> int:
    sy, sm = int(start_iso[0:4]), int(start_iso[5:7])
    ey, em = int(end_iso[0:4]), int(end_iso[5:7])
    return (ey - sy) * 12 + (em - sm)


def _available_evidence(evidence, evidence_config, assessment_date):
    """The evidence a parameter would be offered RIGHT NOW.

    Distinct from the `offered_ids` recorded on the assessment, which is what the
    model actually saw. After research adds a web item, the two diverge -- and that
    divergence is worth surfacing rather than hiding: it means the recommendation
    predates evidence now in the ledger.

    A parameter with no evidence configuration consumes no ledger evidence at all:
    a numeric one is answered from the confirmed financials and an analyst one from
    the bank's own records. Treating an absent config as "no filter" made every
    ledger item look newly available to all seven of them, which is noise loud
    enough to bury the findings that matter.
    """
    if not evidence_config:
        return []
    allowed = set(evidence_config.get("allowed_sources") or ())
    min_tier = int(evidence_config.get("min_source_tier", 5))
    lookback = evidence_config.get("lookback_period_months")
    out = []
    for item in evidence:
        if not item["admissible"]:
            continue
        if allowed and item["doc_type"] not in allowed:
            continue
        if int(item["source_tier"]) > min_tier:
            continue
        if lookback and assessment_date and item["observed_date"]:
            if _months_between(item["observed_date"], assessment_date) > int(lookback):
                continue
        out.append(item["id"])
    return out


def arrived_after(seq_by_id, available, offered, horizon):
    """The evidence a factor's answer could not have seen, by id.

    "Available now, and not among what the model was shown" is NOT that, and
    for a while it was taken to be. Since the prompt acquired an evidence
    budget, what the model is shown is the 80 most relevant items of however
    many there are, so on a 60-page report every factor was told "106 pieces
    of evidence arrived after this answer was produced" when nothing had
    arrived: those were withheld by the budget, and re-running withholds the
    same 106 again, so the alarm could never be cleared. The same set
    difference fed adjudication, which raised a MEDIUM finding -- "accepting
    it would accept an answer formed without it" -- against every factor.

    The honest question is whether the item existed when the answer was
    produced, and that is a question about ORDER, not about the model's
    window. `horizon` is the ledger's highest rowid at that moment, so an item
    is new exactly when it was inserted past it. A NULL horizon is a row from
    before the budget existed, when offered really was everything available,
    and the original rule is exact for it.

    ONE implementation, used by the case payload and by adjudication -- these
    were two copies of the same set difference, which is how the one bug came
    to be in both.
    """
    seen = set(offered)
    out = []
    for item_id in available:
        if item_id in seen:
            continue
        if horizon is not None and seq_by_id.get(item_id, horizon + 1) <= horizon:
            continue            # it was there; the budget left it out
        out.append(item_id)
    return out


def case_payload(conn, case_id: str) -> dict:
    case = repo.get_case(conn, case_id)
    if case is None:
        raise service.NotFound("case %s" % case_id)

    config, raw_config = service.frozen(conn, case_id)
    raw_params = {p["parameter_code"]: p
                  for s in raw_config["silos"] for p in s["parameters"]}

    inputs, derivations = service.build_inputs(conn, case_id, config)
    result = compute(config, inputs)
    rating = service.serialise_result(result)

    run = repo.latest_run(conn, case_id)
    stored = repo.parameter_assessments(conn, case_id, run["id"]) if run else {}
    decisions = repo.current_decisions(conn, case_id)

    silo_of = {p.parameter_code: s.code for s, p in config.all_parameters}
    all_evidence = repo.evidence(conn, case_id)
    seq_by_id = {item["id"]: item["seq"] for item in all_evidence}
    candidates = research_service.candidates_for(conn, case_id)
    adjudication = adjudication_service.payload(conn, case_id)
    # A decision taken against a recommendation that a later run replaced still
    # stands, but it is resting on superseded reasoning and would otherwise look
    # settled.
    stale = assessment_service.stale_decisions(conn, case_id)

    # ── assessments, merged with any analyst decision ────────────────────
    assessments: Dict[str, dict] = {}
    for _, param in config.all_parameters:
        code = param.parameter_code
        stored_row = stored.get(code, {})
        decision = decisions.get(code)
        answer = inputs.answers[code]
        raw_evidence_config = (raw_params[code].get("evidence") or {})
        available = _available_evidence(all_evidence, raw_evidence_config,
                                        case["assessment_date"])
        offered = stored_row.get("offered_ids") or []
        new_since = arrived_after(seq_by_id, available, offered,
                                  stored_row.get("evidence_horizon"))
        assessments[code] = {
            "state": answer.state.value,
            "option": answer.option_code,
            "source": answer.source,
            "recommended_option": stored_row.get("recommended_option"),
            "recommended_state": stored_row.get("state"),
            "rationale": stored_row.get("rationale") or "",
            "cited": stored_row.get("cited") or [],
            "failures": stored_row.get("failures") or [],
            "signals": stored_row.get("signals") or [],
            "confidence": stored_row.get("model_confidence"),
            "review_required": bool(stored_row.get("review_required", True))
            or bool(adjudication["by_parameter"].get(code))
            or code in stale
            # A hand-entered answer standing in for a formula, or a parameter
            # the formula cannot resolve at all, is exactly what a reviewer
            # needs to look at. Numeric parameters carry review_required=0
            # because they are normally engine-resolved, so neither would
            # otherwise reach the queue.
            or bool((derivations.get(code) or {}).get("keyed"))
            or bool((derivations.get(code) or {}).get("keyable"))
            or bool((derivations.get(code) or {}).get(
                "keyed_answer_superseded")),
            "review_reasons": (stored_row.get("review_reasons") or []) + [
                "adjudication: %s" % f["summary"]
                for f in adjudication["by_parameter"].get(code, [])
                if not f.get("acknowledgement")]
            + (["decision is stale: %s" % stale[code]] if code in stale else [])
            + _keyed_reasons(derivations.get(code) or {}),
            "decision_is_stale": code in stale,
            # A numeric parameter the formula could not resolve may be answered
            # by hand. Surfaced per parameter so the UI can offer the options
            # only there, and counted case-wide below.
            "keyable": (derivations.get(code) or {}).get("keyable", False),
            "keyed": (derivations.get(code) or {}).get("keyed", False),
            "keyed_reason": (derivations.get(code) or {}).get("keyed_reason", ""),
            "keyed_answer_superseded":
                (derivations.get(code) or {}).get("keyed_answer_superseded", False),
            "carried_forward_from": stored_row.get("carried_from_run_id"),
            "materiality": stored_row.get("materiality_notches") or 0,
            "resolution_span": stored_row.get("resolution_span_notches") or 0,
            "evidence_offered": stored_row.get("evidence_offered") or 0,
            "evidence_withheld": stored_row.get("evidence_withheld") or 0,
            # What chose this answer's context. NULL on a stored row from
            # before the page index means word overlap did -- nothing else
            # existed -- and no stored row at all means nothing was retrieved.
            "retrieval_basis": (stored_row.get("retrieval_basis")
                                or ("words" if stored_row
                                    and stored_row.get("llm_call_id")
                                    else None)),
            "offered_ids": offered,
            "available_ids": available,
            # Evidence added after the assessment ran. A recommendation that
            # predates evidence in the ledger has to say so.
            "new_since_assessment": new_since,
            "candidates": [c for c in candidates
                           if c["parameter_code"] == code
                           and c["verdict"] != "admissible"],
            "adjudication_findings": adjudication["by_parameter"].get(code, []),
            "model_id": None,
            "decision": None if not decision else {
                "decision": decision["decision"],
                "option": decision["decided_option"],
                "by": decision["decided_by"], "at": decision["decided_at"],
                "rationale": decision["rationale"],
                "superseded_count": len(
                    repo.decision_history(conn, case_id, code)) - 1,
            },
        }

    # The raw `failures`, `signals` and `review_reasons` above are unchanged and
    # still what an audit consumer reads. `issues` is a reading of them, in
    # words, for the person deciding whether to accept the answer.
    for assessment in assessments.values():
        assessment["issues"] = explain_issues(assessment)

    whatif = _whatif(config, inputs, decisions)

    # The same function publish() uses. rating.publishable is the engine's narrower
    # answer and does not by itself mean the case can be published.
    outstanding = service.publish_readiness(conn, case_id, config, result)

    submission = repo.current_submission(conn, case_id)
    financials = _financials(conn, case_id, submission)
    override = repo.current_override(conn, case_id)

    # The page index, as the screen needs it: how much of the case is
    # indexed, and what it says about each page some answer cites -- so a
    # citation can show WHY its page was chosen. Only cited pages, because a
    # 320-page report's whole index is a payload nobody reads.
    index = index_service.current(conn, case_id)
    cited_pages = {(e["document_id"], e["page_no"]) for e in all_evidence
                   if e["document_id"] is not None
                   and any(e["id"] in (a.get("cited") or [])
                           for a in assessments.values())}
    page_index = dict(index_service.status(conn, case_id),
                      pages=index_service.tags_for_pages(index, cited_pages))

    return {
        "mode": "live",
        "case": {
            "case_id": case["id"], "borrower_name": case["borrower_name"],
            "assessment_date": case["assessment_date"], "reg_no": case["reg_no"],
            "model_code": case["model_code"], "model_version": case["model_version"],
            "config_hash": case["config_hash"], "status": case["status"],
            "mode": case["assessment_mode"],
            "industry": case["industry"], "exposure_cr": case["exposure_cr"],
            "created_by": case["created_by"], "created_at": case["created_at"],
        },
        # `ordinal` and `category` travel with the grade so a screen can
        # colour or group one without searching the scale. A client that
        # searched it for a grade would be one step from comparing a score
        # against min_score, which is step 5 of the engine.
        "scale": [{"grade": g.grade, "min_score": g.min_score, "pd": g.pd,
                   "ordinal": i, "category": g.category,
                   "scale_size": len(config.scale)}
                  for i, g in enumerate(config.scale)],
        "grade_ordinal": next(
            (i for i, g in enumerate(config.scale)
             if g.grade == rating["final_grade"]), None),
        "silos": [{"code": s.code, "name": s.name, "group": s.group.value,
                   "weight": s.weight,
                   # What this silo is actually worth in the composite, which
                   # is NOT `weight`. On the group path `weight` is the share
                   # WITHIN the group, so the four corporate silos read
                   # 45/55/55/45 and a screen showing them as pillar weights
                   # summed to 200%. On the tree path `weight` is unused
                   # entirely -- the node that includes the silo sets it.
                   # None where it is genuinely ambiguous, which a screen
                   # shows as unknown rather than as a number.
                   "effective_weight": _effective_weight(config, s),
                   "min_answered_weight_pct": s.min_answered_weight_pct,
                   "na_treatment": s.na_treatment.value} for s in config.silos],
        "parameters": [{
            "code": p.parameter_code, "name": p.parameter_name,
            "silo": silo_of[p.parameter_code], "kind": p.kind.value,
            "weight": p.weight, "mandatory": p.mandatory,
            "allow_not_applicable": p.allow_not_applicable,
            "definition": raw_params[p.parameter_code].get("parameter_definition"),
            "guidance": raw_params[p.parameter_code].get("rating_guidance"),
            "options": [{"code": o.code, "description": o.description,
                         "score": o.score} for o in p.answer_options],
            "formula": p.formula, "formula_version": p.formula_version,
            "required_accounts": list(p.required_accounts),
            "evidence_config": raw_params[p.parameter_code].get("evidence") or {},
        } for _, p in config.all_parameters],
        "documents": repo.documents(conn, case_id),
        "evidence": [{
            "id": e["id"], "kind": e["kind"], "claim": e["claim_text"],
            "quote": e["verbatim_quote"], "tier": e["source_tier"],
            "doc_type": e["doc_type"], "observed_date": e["observed_date"],
            "source_ref_id": e["source_ref_id"],
            "source_kind": e["source_kind"],
            "document_id": e["document_id"], "page_no": e["page_no"],
            "page_text": e["page_text"],
            # How that page's text was obtained. Carried to the front end
            # rather than left in the row: the two places a person decides
            # whether to rely on a citation are the evidence card and the page
            # viewer, and neither can say "read by OCR" from a column it
            # cannot see.
            "page_source": e["page_source"],
            "ocr_provider": e["ocr_provider"],
            "source_url": e["source_url"], "publisher": e["publisher"],
            "accessed_at": e["accessed_at"],
            "admissibility_reason": e["admissibility_reason"],
            "admissible": e["admissible"],
        } for e in all_evidence],
        "financials": financials,
        "gate_findings": json.loads(submission["validation_report_json"])
        if submission else [],
        "derivations": derivations,
        "assessments": assessments,
        "rating": rating,
        # Metadata only. The document itself is large and is fetched on demand
        # from /explanation, which reads the stored snapshot and nothing else.
        "explanations": explain_service.index(conn, case_id),
        # How much of this scorecard was answered by hand because a formula
        # could not run. A rating standing on several of these is a different
        # thing from one that computed cleanly, and the count belongs where a
        # reviewer sees it rather than buried per parameter.
        "keyed_summary": _keyed_summary(derivations, config),
        "assessment_run": None if not run else {
            "id": run["id"], "mode": run["mode"], "scope": run["scope"],
            "started_by": run["started_by"], "started_at": run["started_at"]},
        "publish_readiness": {"ready": not outstanding, "problems": outstanding},
        "whatif": whatif,
        "rule_variables": {k: service._plain(v)
                           for k, v in inputs.rule_variables.items()},
        "override": None if not override else {
            "id": override["id"], "notches": override["notches"],
            "reason_code": override["reason_code"],
            "requested_by": override["requested_by"],
            "approved_by": override["approved_by"],
        },
        "adjudication": adjudication,
        "identity": research_service.identity_payload(
            research_service.get_identity(conn, case_id)),
        "web_candidates": research_service.candidates_for(conn, case_id),
        "page_index": page_index,
        "override_policy": {
            "max_notches_up": config.override_policy.max_notches_up,
            "max_notches_down": config.override_policy.max_notches_down,
            "reason_codes": list(config.override_policy.reason_codes),
        },
    }


def _whatif(config, inputs: ScorecardInputs, decisions) -> Dict[str, dict]:
    """Every option of every parameter, priced by the engine."""
    out: Dict[str, dict] = {}
    for _, param in config.all_parameters:
        code = param.parameter_code
        per_option: Dict[str, dict] = {}
        choices = [(o.code, ParameterAnswer(ParamState.ANSWERED, o.code))
                   for o in param.answer_options]
        choices.append(("__insufficient__",
                        ParameterAnswer(ParamState.INSUFFICIENT_EVIDENCE, None)))
        if param.allow_not_applicable:
            choices.append(("__na__",
                            ParameterAnswer(ParamState.NOT_APPLICABLE, None)))
        for key, answer in choices:
            probe = dict(inputs.answers)
            probe[code] = answer
            probed = compute(config, ScorecardInputs(
                probe, inputs.rule_variables, inputs.override))
            per_option[key] = {
                "final_grade": probed.final_grade,
                "base_score": None if probed.base_score is None
                else round(probed.base_score, 2),
                "pd": probed.pd, "publishable": probed.publishable,
                "blocker_count": len(probed.blockers),
            }
        out[code] = per_option
    return out


def _effective_weight(config, silo) -> Optional[float]:
    """A silo's share of the composite, or None when it is not one number.

    GROUP PATH: the silo's within-group weight times its group's weight.
    TREE PATH: the product of the node weights from the primary scorecard's
    root down to the node that names the silo. A silo reachable by more than
    one path -- the REM reuses company silos at the project stage -- has no
    single share, and None says so rather than picking one.
    """
    if not config.scorecards:
        group = (config.financial_weight if silo.group.value == "financial"
                 else config.non_financial_weight)
        return round(silo.weight * group, 6)

    primary = (config.primary or {}).get("of") or []
    paths: List[float] = []
    for code in primary:
        try:
            card = config.scorecard(code)
        except KeyError:
            continue
        _collect_paths(config, card.root, silo.code, 1.0, paths, set())
    if len(paths) != 1:
        return None
    return round(paths[0], 6)


def _collect_paths(config, node, silo_code, carried, out, seen) -> None:
    if node.silo == silo_code:
        out.append(carried * node.weight)
        return
    if node.scorecard:
        if node.scorecard in seen:          # a cycle the loader refuses, but
            return                          # a guard costs nothing
        try:
            card = config.scorecard(node.scorecard)
        except KeyError:
            return
        _collect_paths(config, card.root, silo_code,
                       carried * node.weight, out, seen | {node.scorecard})
        return
    for child in node.children:
        _collect_paths(config, child, silo_code, carried * node.weight, out,
                       seen)


def _financials(conn, case_id: str, submission: Optional[dict]
                ) -> Optional[dict]:
    """None when there is no submission, not an object shaped like one.

    It used to return `{"submission_id": None, ..., "period": None}`, which is
    truthy: a caller checking "is there a submission" saw yes and then read a
    null period. A case with no financials yet is the normal state of every
    case at intake, so the empty answer has to be the absent one.
    """
    if submission is None:
        return None
    payload = json.loads(submission["payload_json"])
    period = (payload.get("periods") or [{}])[-1]
    rows = repo.financial_lines(conn, case_id, submission["id"])
    corrections = ["%s %s: %s -> %s" % (
        r["period_end"], r["account_code"], r["proposed_value"],
        None if r["canonical_value"] is None
        else float(from_canonical(r["canonical_value"], r["canonical_currency"])))
        for r in rows if r["corrected_by"]]
    return {
        "submission_id": submission["id"],
        "document_id": submission["document_id"],
        "extraction_run_id": submission["extraction_run_id"],
        "payload_hash": submission["payload_hash"],
        "confirmed_by": submission["confirmed_by"],
        "corrections": corrections,
        "period": {
            "period_start": period.get("period_start"),
            "period_end": period.get("period_end"),
            "period_type": period.get("period_type"),
            "months": _months(period),
            "basis": period.get("basis"),
            "audit_status": period.get("audit_status"),
            "currency": period.get("currency"), "scale": period.get("scale"),
            "declaration_kind": (period.get("declaration_source") or {}).get("kind"),
            "declaration_ref": (period.get("declaration_source") or {}).get("source_ref_id"),
            "declaration_quote": (period.get("declaration_source") or {}).get("quote"),
        },
        "lines": [{
            "account_code": r["account_code"],
            "label": account(r["account_code"]).label,
            "statement": account(r["account_code"]).statement.value,
            "canonical_value": r["canonical_value"],
            "display": None if r["canonical_value"] is None
            else float(from_canonical(r["canonical_value"], r["canonical_currency"])),
            "proposed_value": r["proposed_value"],
            "corrected_by": r["corrected_by"],
            "source_ref_id": r["source_ref_id"],
            "not_reported_reason": r["not_reported_reason"],
        } for r in rows],
    }


def _keyed_reasons(derivation: dict) -> List[str]:
    out = []
    if derivation.get("keyed"):
        out.append("answered by hand because the formula could not run (%s)"
                   % (derivation.get("detail") or derivation.get("outcome")))
    elif derivation.get("keyable"):
        out.append("the formula cannot resolve this (%s); it needs a keyed "
                   "answer or the missing figure"
                   % (derivation.get("detail") or derivation.get("outcome")))
    if derivation.get("keyed_answer_superseded"):
        out.append("the keyed answer was set aside: the figure is now reported, "
                   "so the formula answers this again")
    return out


def _keyed_summary(derivations: dict, config) -> dict:
    keyed = sorted(c for c, d in derivations.items() if d.get("keyed"))
    awaiting = sorted(c for c, d in derivations.items()
                      if d.get("keyable") and not d.get("keyed"))
    superseded = sorted(c for c, d in derivations.items()
                        if d.get("keyed_answer_superseded"))
    weights = {p.parameter_code: p.weight for _, p in config.all_parameters}
    return {
        "keyed": keyed,
        "awaiting_a_keyed_answer": awaiting,
        "superseded": superseded,
        # Weight, not just a count: one hand-keyed parameter carrying 45% of a
        # silo is not the same as one carrying 5%.
        "keyed_weight": round(sum(weights.get(c, 0.0) for c in keyed), 4),
        "numeric_total": len(derivations),
    }


def _months(period: dict) -> Optional[int]:
    start, end = period.get("period_start"), period.get("period_end")
    if not start or not end:
        return None
    sy, sm = int(start[0:4]), int(start[5:7])
    ey, em = int(end[0:4]), int(end[5:7])
    return (ey - sy) * 12 + (em - sm) + 1
