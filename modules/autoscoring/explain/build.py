"""Assemble the explanation document.

Pure over its arguments: it is handed already-fetched state and returns a dict. No
database, no engine call, no clock. That keeps it testable and keeps the decision
about WHAT to store separate from the plumbing that fetches it.
"""
from typing import Any, Dict, List, Mapping, Optional, Sequence

# The SAME normalisation the pipeline used. Recomputing with a second
# implementation would let the audit document disagree with the rating it
# explains, which is worse than not showing the comparison at all.
from financials.normalise import to_canonical

DOCUMENT_VERSION = 1


def build_explanation(
    case: Mapping[str, Any],
    raw_config: Mapping[str, Any],
    rating: Mapping[str, Any],
    inputs_json: Mapping[str, Any],
    assessments: Mapping[str, Mapping[str, Any]],
    citations: Mapping[str, Sequence[Mapping[str, Any]]],
    evidence: Mapping[str, Mapping[str, Any]],
    decisions: Mapping[str, Mapping[str, Any]],
    derivations: Sequence[Mapping[str, Any]],
    submission: Optional[Mapping[str, Any]],
    financial_lines: Sequence[Mapping[str, Any]],
    override: Optional[Mapping[str, Any]],
    findings: Sequence[Mapping[str, Any]],
    llm_calls: Sequence[Mapping[str, Any]],
    engine_version: str,
    published_by: str,
    published_at: str,
) -> Dict[str, Any]:
    """One self-contained record of why this rating is what it is."""
    silo_of, weight_of, params_by_code = _index_config(raw_config)

    return {
        "document_version": DOCUMENT_VERSION,
        "case": {
            "case_id": case["id"], "borrower_name": case["borrower_name"],
            "reg_no": case["reg_no"], "entity_id": case["entity_id"],
            "assessment_date": case["assessment_date"],
            "assessment_mode": case["assessment_mode"],
            "model_code": case["model_code"],
            "model_version": case["model_version"],
            "config_hash": case["config_hash"],
        },
        "provenance": {
            "engine_version": engine_version,
            "published_by": published_by, "published_at": published_at,
            # Named so a reader can tell at a glance how much of this was AI.
            "llm_calls": [
                {"id": c["id"], "provider": c["provider"],
                 "model_id": c["model_id"],
                 "prompt_template_version": c["prompt_template_version"],
                 "prompt_hash": c["prompt_hash"],
                 "error": c["error"], "created_at": c["created_at"]}
                for c in llm_calls],
        },
        "outcome": {
            "base_score": rating.get("base_score"),
            "base_grade": rating.get("base_grade"),
            "final_grade": rating.get("final_grade"),
            "pd": rating.get("pd"),
            "silo_scores": dict(rating.get("silo_scores") or {}),
            "group_scores": dict(rating.get("group_scores") or {}),
        },
        # The ten steps in their pinned order, before and after each. This is the
        # arithmetic; the parameter blocks below are the evidence behind it.
        "steps": [dict(s) for s in (rating.get("steps") or [])],
        "aggregation": dict(raw_config.get("aggregation") or {}),
        "silos": [
            {"code": s["code"], "name": s.get("name") or s["code"],
             "group": s.get("group"), "weight": s.get("weight"),
             "score": (rating.get("silo_scores") or {}).get(s["code"]),
             "parameters": [p["parameter_code"] for p in s["parameters"]]}
            for s in raw_config.get("silos") or []],
        "parameters": [
            _parameter_block(code, params_by_code[code], silo_of[code],
                             weight_of[code], assessments.get(code) or {},
                             citations.get(code) or [], evidence,
                             decisions.get(code), inputs_json)
            for code in params_by_code],
        "numeric_derivations": [
            {"parameter_code": d["parameter_code"], "formula": d["formula"],
             "formula_version": d.get("formula_version"),
             "outcome": d["outcome"], "value": d.get("value"),
             "option_code": d.get("option_code"),
             "operands": d.get("operands") or {}}
            for d in derivations],
        # Numeric parameters a person answered because the formula could not
        # run. Called out at the top level rather than left to be inferred from
        # twelve parameter blocks: a rating standing on several of these is a
        # different thing from one that computed cleanly, and an auditor should
        # not have to work that out.
        "answered_by_hand": [
            {"parameter_code": p["parameter_code"],
             "option_code": p["final"]["option_code"],
             "score": p["final"]["score"],
             "weight": p["weight"],
             "why_the_formula_could_not_run":
                 (p["analyst_decision"] or {}).get("keyed_detail") or "",
             "outcome": (p["analyst_decision"] or {}).get("keyed_outcome") or "",
             "reason": (p["analyst_decision"] or {}).get("keyed_reason") or "",
             "keyed_by": (p["analyst_decision"] or {}).get("decided_by"),
             "keyed_at": (p["analyst_decision"] or {}).get("decided_at")}
            for p in [
                _parameter_block(code, params_by_code[code], silo_of[code],
                                 weight_of[code], assessments.get(code) or {},
                                 citations.get(code) or [], evidence,
                                 decisions.get(code), inputs_json)
                for code in params_by_code]
            if p["final"]["source"] == "analyst_keyed"],
        "financials": _financials_block(submission, financial_lines),
        "rule_variables": dict(inputs_json.get("rule_variables") or {}),
        "override": None if override is None else {
            "notches": override["notches"], "reason_code": override["reason_code"],
            "justification": override.get("justification") or "",
            "requested_by": override["requested_by"],
            "approved_by": override.get("approved_by"),
            "approved_at": override.get("approved_at"),
        },
        # Every coherence finding and how it was answered. A rating published over
        # an accepted high-severity finding is a defensible decision only if the
        # acceptance and its reason are in the record.
        "coherence": [
            {"kind": f["kind"], "severity": f["severity"], "summary": f["summary"],
             "detail": f["detail"], "rule_id": f.get("rule_id"),
             "source": f["source"], "parameters": list(f.get("parameters") or []),
             "evidence_ids": list(f.get("evidence_ids") or []),
             "acknowledgement": f.get("acknowledgement")}
            for f in findings],
        "blockers": [dict(b) for b in (rating.get("blockers") or [])],
    }


def _index_config(raw_config):
    silo_of, weight_of, params_by_code = {}, {}, {}
    for silo in raw_config.get("silos") or []:
        for param in silo["parameters"]:
            code = param["parameter_code"]
            silo_of[code] = silo["code"]
            weight_of[code] = param.get("weight")
            params_by_code[code] = param
    return silo_of, weight_of, params_by_code


def _parameter_block(code, param, silo_code, weight, assessment, cited, evidence,
                     decision, inputs_json):
    """What this parameter contributed, and everything behind it.

    The AI recommendation and the analyst decision are kept as SEPARATE fields
    rather than merged into one "answer". Collapsing them would erase the only
    thing model risk actually wants to know: where a person overruled the model,
    and where they did not.
    """
    answer = (inputs_json.get("answers") or {}).get(code) or {}
    options = {o["code"]: o for o in param.get("answer_options") or []}
    final_option = answer.get("option_code")
    chosen = options.get(final_option) or {}

    return {
        "parameter_code": code,
        "parameter_name": param.get("parameter_name") or code,
        "silo": silo_code,
        "weight": weight,
        "parameter_type": param.get("parameter_type"),
        "definition": param.get("parameter_definition") or "",
        "rating_guidance": param.get("rating_guidance") or "",
        # What the engine actually used.
        "final": {
            "state": answer.get("state"), "option_code": final_option,
            "option_description": chosen.get("description"),
            "score": chosen.get("score"),
            "source": answer.get("source"),
        },
        "options_offered": [
            {"code": o["code"], "description": o.get("description"),
             "score": o.get("score")} for o in param.get("answer_options") or []],
        # What the model proposed, and what the validation chain did to it.
        "ai_recommendation": None if not assessment else {
            "state": assessment.get("state"),
            "option_code": assessment.get("recommended_option"),
            "rationale": assessment.get("rationale") or "",
            "model_confidence": assessment.get("model_confidence"),
            "evidence_offered": assessment.get("evidence_offered"),
            "offered_ids": list(assessment.get("offered_ids") or []),
            "llm_call_id": assessment.get("llm_call_id"),
            # The chain can only downgrade, so these are the reasons an answer is
            # weaker than the model claimed -- the single most audit-relevant
            # field in this document.
            "validation_failures": list(assessment.get("failures") or []),
            "review_reasons": list(assessment.get("review_reasons") or []),
            "materiality_notches": assessment.get("materiality_notches"),
            "resolution_span_notches": assessment.get("resolution_span_notches"),
        },
        "analyst_decision": None if decision is None else {
            "decision": decision["decision"], "state": decision["state"],
            "option_code": decision.get("decided_option"),
            "note": decision.get("note") or decision.get("rationale") or "",
            "decided_by": decision["decided_by"],
            "decided_at": decision["decided_at"],
            # Populated only where the analyst stood in for a formula that
            # could not run. The engine's reason and the analyst's are both
            # kept: either alone leaves the record unreadable later.
            "keyed_outcome": decision.get("keyed_outcome") or "",
            "keyed_detail": decision.get("keyed_detail") or "",
            "keyed_reason": decision.get("keyed_reason") or "",
        },
        # Quotes are copied in verbatim. A citation that only pointed at an
        # evidence id would make the document unreadable without the ledger, and
        # would let a superseded row change what the rating appears to rest on.
        "citations": [
            {"evidence_id": c["evidence_item_id"], "polarity": c["polarity"],
             "quote_verified": bool(c["quote_verified"]),
             **_evidence_facts(evidence.get(c["evidence_item_id"]))}
            for c in cited],
    }


def _evidence_facts(item):
    if not item:
        # Recorded rather than omitted: a citation whose item is missing is itself
        # a finding, and silently dropping it would hide that.
        return {"missing": True}
    return {
        "kind": item.get("kind"),
        "claim_text": item.get("claim_text") or "",
        "verbatim_quote": item.get("verbatim_quote") or "",
        "source_tier": item.get("source_tier"),
        "doc_type": item.get("doc_type"),
        "observed_date": item.get("observed_date"),
        "as_of_date": item.get("as_of_date"),
        "source_kind": item.get("source_kind"),
        "document_id": item.get("document_id"),
        "page_no": item.get("page_no"),
        # repo.evidence aliases source_ref.url to source_url; reading "url" here
        # returned None on every web citation while looking like a populated field.
        "url": item.get("source_url"),
        "publisher": item.get("publisher"),
        "accessed_at": item.get("accessed_at"),
        # A rating resting on an inadmissible item is a finding, so admissibility
        # travels with the citation rather than being left in the ledger.
        "admissible": bool(item.get("admissible")),
        "admissibility_reason": item.get("admissibility_reason") or "",
        "extraction_run_id": item.get("extraction_run_id") or "",
    }


def _financials_block(submission, lines):
    """The numbers the ratios were computed from, per account.

    What extraction read is kept alongside what the analyst confirmed, because the
    gap between them is the audit question: which figures did a person have to
    correct, and against what page.

    The two cannot be printed side by side raw. The extracted figure is in the
    statement's own declared units (6420.0 lakhs) and the confirmed figure is in
    integer minor units (62400000000) -- placing them adjacent invites a reader to
    conclude the analyst moved the number by seven orders of magnitude. So the
    extracted figure appears twice: `extracted_as_declared` with the scale that
    was declared for it, and `extracted_minor_units`, normalised by the same
    function the pipeline used, which is the one comparable to
    `confirmed_minor_units`. `corrected` states the comparison's answer outright
    rather than leaving it to the reader's arithmetic.

    Every figure is rendered as text: a float round-trip through JSON has already
    been observed to drop a trailing zero here, and a figure an auditor reads must
    be the figure that was stored.
    """
    if submission is None:
        return None
    bases = sorted({l["basis"] for l in lines})
    # Which basis the rating was actually computed on, by the same rule the
    # service applies: consolidated when both columns are present, otherwise
    # whichever one is. Listing both without saying which was used would leave
    # an auditor unable to tell.
    scored_on = "consolidated" if "consolidated" in bases else (
        bases[0] if bases else None)
    on_basis = [l for l in lines if l["basis"] == scored_on]
    period_end = max((l["period_end"] for l in on_basis), default=None)
    return {
        "submission_id": submission["id"],
        "document_id": submission.get("document_id"),
        "extraction_run_id": submission.get("extraction_run_id"),
        "payload_hash": submission.get("payload_hash"),
        "status": submission.get("status"),
        "period_end": period_end,
        "basis_scored_on": scored_on,
        "bases_available": bases,
        "basis_was_a_choice": len(bases) > 1,
        "confirmed_by": submission.get("confirmed_by"),
        "confirmed_at": submission.get("confirmed_at"),
        "validation_report": submission.get("validation_report") or [],
        "accounts": [_account_block(l, l["basis"] == scored_on)
                     for l in sorted(lines, key=lambda r: (r["basis"],
                                                           r["period_end"],
                                                           r["account_code"]))],
    }


def _account_block(line, used: bool = True):
    confirmed = line["canonical_value"]
    declared = line.get("proposed_value")
    currency = line["canonical_currency"]
    scale = line["declared_scale"]
    extracted_minor = None
    if declared is not None:
        try:
            extracted_minor = to_canonical(declared, scale, currency)
        except Exception:
            # A currency with no declared minor-unit factor cannot be normalised.
            # Say so rather than printing an incomparable number.
            extracted_minor = None
    return {
        "account_code": line["account_code"],
        "period_start": line["period_start"], "period_end": line["period_end"],
        "period_type": line["period_type"], "basis": line["basis"],
        "audit_status": line["audit_status"],
        "currency": currency,
        "declared_scale": scale,
        "declaration_kind": line["declaration_kind"],
        "declaration_ref": line.get("declaration_ref"),
        "source_ref_id": line.get("source_ref_id"),
        "not_reported_reason": line.get("not_reported_reason"),
        "confirmed_minor_units": None if confirmed is None else str(confirmed),
        "extracted_as_declared": None if declared is None else str(declared),
        "extracted_minor_units": (None if extracted_minor is None
                                  else str(extracted_minor)),
        "corrected_by": line.get("corrected_by"),
        # A row on the discarded consolidation basis is kept in the document and
        # marked, rather than dropped: an auditor should be able to see that the
        # other column existed and was not used.
        "used_in_scoring": used,
        # None means "not comparable", which is different from "unchanged".
        "corrected": (None if extracted_minor is None or confirmed is None
                      else extracted_minor != confirmed),
    }
