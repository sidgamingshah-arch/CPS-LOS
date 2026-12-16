"""Orchestration: deterministic checks, then optionally the model.

The deterministic pass always runs and its findings are never removed by the model
pass. If the LLM is unavailable, adjudication still produces its deterministic
findings and says so -- a case-level check that silently does nothing when a model
call fails would be worse than no check.
"""
from typing import Any, Dict, List, Mapping, Optional, Sequence

from rating_engine.models import FrozenConfig

from .checks import run_checks
from .models import AdjudicationResult, Finding, Severity
from .prompts import (
    ADJUDICATION_SYSTEM_PROMPT, PROMPT_TEMPLATE_VERSION, RESPONSE_SCHEMA,
    prompt_hash, render_prompt,
)
from .validation import validate_findings


def adjudicate(
    config: FrozenConfig,
    borrower_name: str,
    assessment_date: str,
    answers: Mapping[str, Any],
    rule_variables: Mapping[str, Any],
    citations: Mapping[str, Mapping[str, str]],
    evidence: Mapping[str, Mapping[str, Any]],
    rationales: Optional[Mapping[str, str]] = None,
    coherence_rules: Sequence[Mapping[str, Any]] = (),
    evidence_config: Optional[Mapping[str, Mapping[str, Any]]] = None,
    unverified_quotes: Optional[Mapping[str, Sequence[str]]] = None,
    new_since_assessment: Optional[Mapping[str, Sequence[str]]] = None,
    case_complete: bool = True,
    client=None,
    include_model: bool = True,
) -> AdjudicationResult:
    result = AdjudicationResult()

    # ── deterministic, always ────────────────────────────────────────────
    result.findings.extend(run_checks(
        config=config, answers=answers, rule_variables=rule_variables,
        citations=citations, evidence=evidence,
        coherence_rules=coherence_rules, assessment_date=assessment_date,
        evidence_config=evidence_config, unverified_quotes=unverified_quotes,
        new_since_assessment=new_since_assessment, case_complete=case_complete))

    if not include_model:
        result.notes.append("model adjudication skipped by request; the "
                            "deterministic findings above still apply")
        return result
    if client is None:
        result.notes.append("no model client configured, so only the "
                            "deterministic checks ran")
        return result

    # ── the model, for what a rule cannot state ──────────────────────────
    silo_of = {p.parameter_code: s.code for s, p in config.all_parameters}
    parameter_blocks = []
    for _, param in config.all_parameters:
        code = param.parameter_code
        answer = answers.get(code)
        if answer is None:
            continue
        description = ""
        if answer.option_code:
            try:
                description = param.option(answer.option_code).description
            except KeyError:
                description = ""
        parameter_blocks.append({
            "code": code, "name": param.parameter_name,
            "silo": silo_of[code], "weight": "%.2f" % param.weight,
            "state": answer.state.value, "option": answer.option_code,
            "option_description": description, "source": answer.source,
            "cited": dict(citations.get(code) or {}),
            "rationale": (rationales or {}).get(code, ""),
        })

    evidence_blocks = [
        {"id": item_id, **{k: v for k, v in (item or {}).items()
                           if k in ("kind", "tier", "doc_type", "observed_date",
                                    "quote")}}
        for item_id, item in sorted(evidence.items())]

    user_prompt = render_prompt(
        borrower_name, assessment_date, parameter_blocks, evidence_blocks,
        [f.as_dict() for f in result.findings])
    phash = prompt_hash(ADJUDICATION_SYSTEM_PROMPT, user_prompt)
    result.prompt_hash = phash

    response = client.complete_json(
        ADJUDICATION_SYSTEM_PROMPT, user_prompt, RESPONSE_SCHEMA, phash,
        PROMPT_TEMPLATE_VERSION)
    result.model_id = response.model_id
    if not response.ok:
        result.notes.append(
            "model adjudication failed (%s); the deterministic findings above "
            "still apply" % (response.error or "no payload"))
        return result

    validated = validate_findings(
        response.payload,
        valid_parameters=[p.parameter_code for _, p in config.all_parameters],
        valid_evidence_ids=list(evidence))
    result.findings.extend(validated["findings"])
    result.notes.extend(validated["notes"])
    result.dropped.extend(validated["dropped"])

    # De-duplicate: a model finding that restates a deterministic one adds noise
    # without adding information.
    seen = set()
    unique: List[Finding] = []
    for finding in result.findings:
        key = finding.key()
        if key in seen:
            continue
        seen.add(key)
        unique.append(finding)
    result.findings = unique
    return result
