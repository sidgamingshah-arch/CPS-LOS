"""Adjudication use cases.

Assembles the case's CURRENT state -- analyst decisions where they exist, model
recommendations elsewhere -- and runs Call C over it. That distinction matters: the
interesting coherence failure is usually an analyst answer that contradicts the
case, not the model's, and adjudicating only the AI run would miss it entirely.

Findings never change an answer. The only thing they do besides being displayed is
force review on the parameters they name, which is a routing signal exactly like
the others in §7.4.
"""
import json
from typing import Any, Dict, List, Mapping, Optional, Sequence

from adjudication import Severity, adjudicate
from rating_engine.models import ParamState

from . import db, repo, service
from .service import NotFound, ServiceError, new_id


def _state(conn, case_id: str):
    """Everything Call C needs, from persisted state."""
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    config, raw_config = service.frozen(conn, case_id)
    raw_params = {p["parameter_code"]: p
                  for silo in raw_config["silos"] for p in silo["parameters"]}

    inputs, _ = service.build_inputs(conn, case_id, config)
    run = repo.latest_run(conn, case_id)
    stored = repo.parameter_assessments(conn, case_id, run["id"]) if run else {}

    citations: Dict[str, Dict[str, str]] = {}
    unverified: Dict[str, List[str]] = {}
    rationales: Dict[str, str] = {}
    if run:
        for row in db.rows(conn, """
            SELECT pa.parameter_code, ac.evidence_item_id, ac.polarity,
                   ac.quote_verified
            FROM assessment_citation ac
            JOIN parameter_assessment pa ON pa.id = ac.parameter_assessment_id
            WHERE pa.case_id = ? AND pa.run_id = ?
        """, (case_id, run["id"])):
            citations.setdefault(row["parameter_code"], {})[
                row["evidence_item_id"]] = row["polarity"]
            if not row["quote_verified"]:
                unverified.setdefault(row["parameter_code"], []).append(
                    row["evidence_item_id"])
    for code, row in stored.items():
        rationales[code] = row.get("rationale") or ""

    evidence = {}
    for item in repo.evidence(conn, case_id):
        evidence[item["id"]] = {
            "kind": item["kind"], "tier": item["source_tier"],
            "doc_type": item["doc_type"], "observed_date": item["observed_date"],
            "quote": item["verbatim_quote"],
        }

    # A coherence rule may want to read another parameter's answer, so expose the
    # answers as rule variables alongside the financial ones.
    rule_variables = dict(inputs.rule_variables)
    for code, answer in inputs.answers.items():
        if answer.state is ParamState.ANSWERED:
            rule_variables["%s_answer" % code.lower()] = answer.option_code

    # An unevaluated coherence rule is normal until the analyst has worked the
    # queue, and worth a finding afterwards. "Complete" is the same predicate
    # publish_readiness uses, so the two cannot drift: every parameter that needs
    # an analyst decision has one.
    decisions = repo.current_decisions(conn, case_id)
    case_complete = all(
        param.kind.value == "numeric_derived"
        or param.parameter_code in decisions
        for _, param in config.all_parameters)

    evidence_config = {code: (raw_params[code].get("evidence") or {})
                       for code in raw_params}
    new_since = {}
    from .view import _available_evidence, arrived_after
    all_evidence = repo.evidence(conn, case_id)
    seq_by_id = {item["id"]: item["seq"] for item in all_evidence}
    for code in raw_params:
        # Only parameters that actually read the ledger can be out of date with
        # respect to it.
        if not evidence_config[code]:
            continue
        # AN ANSWER THAT DOES NOT EXIST CANNOT BE OUT OF DATE. The SME model
        # carries fifteen project-finance parameters in silos that are only
        # live for a project case; on any other case they are never assessed,
        # and every available item counted as "added after it was assessed" --
        # "PIR_CAPACITY has 120 evidence item(s) added after it was assessed"
        # for something nobody had assessed. Fifteen MEDIUM findings on a case
        # that has none of that, independent of the prompt budget.
        row = stored.get(code)
        if row is None:
            continue
        available = _available_evidence(all_evidence, evidence_config[code],
                                        case["assessment_date"])
        # The SAME definition the case payload uses. This was its own copy of
        # "available and not offered", which counted items the prompt budget
        # had merely left out as evidence added after the assessment.
        fresh = arrived_after(seq_by_id, available,
                              row.get("offered_ids") or [],
                              row.get("evidence_horizon"))
        if fresh:
            new_since[code] = fresh

    return {
        "case": case, "config": config,
        "coherence_rules": raw_config.get("coherence_rules") or [],
        "answers": inputs.answers, "rule_variables": rule_variables,
        "citations": citations, "evidence": evidence, "rationales": rationales,
        "evidence_config": evidence_config, "unverified": unverified,
        "new_since": new_since, "case_complete": case_complete,
    }


def run(conn, case_id: str, actor: str, now: str, client=None,
        include_model: bool = True) -> dict:
    state = _state(conn, case_id)
    case = state["case"]
    service._refuse_if_published(case, "running adjudication")

    result = adjudicate(
        config=state["config"], borrower_name=case["borrower_name"],
        assessment_date=case["assessment_date"], answers=state["answers"],
        rule_variables=state["rule_variables"], citations=state["citations"],
        evidence=state["evidence"], rationales=state["rationales"],
        coherence_rules=state["coherence_rules"],
        evidence_config=state["evidence_config"],
        unverified_quotes=state["unverified"],
        new_since_assessment=state["new_since"],
        case_complete=state["case_complete"],
        client=client, include_model=include_model)

    run_id = new_id("ADJ")
    with db.tx(conn):
        db.insert(conn, "adjudication_run", {
            "id": run_id, "case_id": case_id,
            "config_hash": state["config"].config_hash,
            "model_id": result.model_id, "prompt_hash": result.prompt_hash,
            "notes_json": db.as_json(result.notes),
            "dropped_json": db.as_json(result.dropped),
            "ran_by": service.canonical_actor(actor), "ran_at": now,
        })
        for finding in result.sorted_findings():
            db.insert(conn, "adjudication_finding", {
                "run_id": run_id, "case_id": case_id, "kind": finding.kind.value,
                "severity": finding.severity.value, "summary": finding.summary,
                "detail": finding.detail,
                "parameters_json": db.as_json(list(finding.parameters)),
                "evidence_json": db.as_json(list(finding.evidence_ids)),
                "rule_id": finding.rule_id, "source": finding.source,
            })
        repo.record_audit(conn, case_id, actor, "adjudication.ran", "case",
                          case_id, after={"findings": len(result.findings),
                                          **result.counts()}, at=now)
    return payload(conn, case_id)


DISPOSITIONS = ("accepted", "disputed")


def acknowledge(conn, case_id: str, finding_id: int, disposition: str, note: str,
                actor: str, now: str) -> dict:
    """Answer a finding. Accepting it does not change the answer -- it records that
    a person read it and decided anyway, with a reason."""
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    service._refuse_if_published(case, "acknowledging a finding")
    if disposition not in DISPOSITIONS:
        raise ServiceError(400, "bad_disposition",
                           "disposition must be one of %s."
                           % ", ".join(DISPOSITIONS))
    if not (note or "").strip():
        raise ServiceError(
            400, "note_required",
            "A finding says the scorecard contradicts itself. Dismissing it "
            "without a reason leaves nothing for a reviewer to weigh, so a note "
            "is required.")
    run_row = latest_run(conn, case_id)
    if run_row is None:
        raise NotFound("adjudication run for case %s" % case_id)
    finding = db.one(conn, """
        SELECT * FROM adjudication_finding
        WHERE id = ? AND case_id = ? AND run_id = ?
    """, (finding_id, case_id, run_row["id"]))
    if finding is None:
        raise NotFound("finding %s in the latest adjudication run" % finding_id)

    with db.tx(conn):
        try:
            db.insert(conn, "adjudication_ack", {
                "case_id": case_id, "finding_id": finding_id,
                "disposition": disposition, "note": note.strip()[:2000],
                "actor": service.canonical_actor(actor), "at": now,
            })
        except Exception:
            raise ServiceError(409, "already_acknowledged",
                               "This finding has already been answered.")
        repo.record_audit(conn, case_id, actor, "adjudication.acknowledged",
                          "finding", str(finding_id),
                          after={"disposition": disposition,
                                 "severity": finding["severity"]}, at=now)
    return payload(conn, case_id)


def unacknowledged_high(conn, case_id: str) -> List[dict]:
    """High-severity findings from the latest run that nobody has answered."""
    run_row = latest_run(conn, case_id)
    if run_row is None:
        return []
    return db.rows(conn, """
        SELECT f.id, f.summary, f.parameters_json FROM adjudication_finding f
        WHERE f.case_id = ? AND f.run_id = ? AND f.severity = 'high'
          AND NOT EXISTS (SELECT 1 FROM adjudication_ack a
                          WHERE a.finding_id = f.id)
        ORDER BY f.id
    """, (case_id, run_row["id"]))


def latest_run(conn, case_id: str) -> Optional[dict]:
    return db.one(conn, """
        SELECT * FROM adjudication_run WHERE case_id = ?
        ORDER BY ran_at DESC, rowid DESC LIMIT 1
    """, (case_id,))


def payload(conn, case_id: str) -> dict:
    """The adjudication the UI renders. None until it has been run."""
    run_row = latest_run(conn, case_id)
    if run_row is None:
        return {"run": None, "findings": [], "notes": [], "dropped": [],
                "by_parameter": {}, "counts": {}}
    findings = []
    by_parameter: Dict[str, List[dict]] = {}
    counts: Dict[str, int] = {}
    order = {"high": 0, "medium": 1, "low": 2}
    rows = db.rows(conn, """
        SELECT * FROM adjudication_finding WHERE case_id = ? AND run_id = ?
        ORDER BY rowid
    """, (case_id, run_row["id"]))
    rows.sort(key=lambda r: (order.get(r["severity"], 9),
                             r["source"] != "deterministic", r["kind"]))
    acks = {a["finding_id"]: a for a in db.rows(
        conn, "SELECT * FROM adjudication_ack WHERE case_id = ?", (case_id,))}
    for row in rows:
        ack = acks.get(row["id"])
        finding = {
            "id": row["id"],
            "acknowledgement": None if ack is None else {
                "disposition": ack["disposition"], "note": ack["note"],
                "actor": ack["actor"], "at": ack["at"]},
            "kind": row["kind"], "severity": row["severity"],
            "summary": row["summary"], "detail": row["detail"],
            "parameters": json.loads(row["parameters_json"]),
            "evidence_ids": json.loads(row["evidence_json"]),
            "rule_id": row["rule_id"], "source": row["source"],
        }
        findings.append(finding)
        counts[row["severity"]] = counts.get(row["severity"], 0) + 1
        for code in finding["parameters"]:
            by_parameter.setdefault(code, []).append(finding)
    outstanding = [f for f in findings
                   if f["severity"] == "high" and not f["acknowledgement"]]
    return {
        "unacknowledged_high": outstanding,
        "run": {"id": run_row["id"], "ran_by": run_row["ran_by"],
                "ran_at": run_row["ran_at"], "model_id": run_row["model_id"],
                "config_hash": run_row["config_hash"]},
        "findings": findings, "counts": counts, "by_parameter": by_parameter,
        "notes": json.loads(run_row["notes_json"]),
        "dropped": json.loads(run_row["dropped_json"]),
    }
