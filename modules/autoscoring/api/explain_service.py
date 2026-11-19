"""Assemble, store and read back the explanation of a published rating.

Written INSIDE the publish transaction. If building the explanation fails, the
publish fails with it -- a published rating with no stored explanation is exactly
the audit gap this exists to close, so the two must succeed or fail together.
"""
import json
from typing import Any, Dict, List, Optional

from explain import DOCUMENT_VERSION, build_explanation

from . import adjudication_service, db, repo
from .service import ENGINE_VERSION, NotFound


def _citations_by_parameter(conn, case_id: str, run_id: Optional[str]):
    if not run_id:
        return {}
    out: Dict[str, List[dict]] = {}
    for row in db.rows(conn, """
        SELECT pa.parameter_code, ac.evidence_item_id, ac.polarity,
               ac.quote_verified
        FROM assessment_citation ac
        JOIN parameter_assessment pa ON pa.id = ac.parameter_assessment_id
        WHERE pa.case_id = ? AND pa.run_id = ?
        ORDER BY pa.parameter_code, ac.id
    """, (case_id, run_id)):
        out.setdefault(row["parameter_code"], []).append(row)
    return out


def build(conn, case_id: str, rating_id: int, rating_payload: dict,
          inputs_json: dict, actor: str, now: str) -> Dict[str, Any]:
    """The document, assembled from state as it stands right now."""
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    raw_config = repo.frozen_config(conn, case_id)

    run = repo.latest_run(conn, case_id)
    assessments = repo.parameter_assessments(conn, case_id, run["id"]) if run else {}

    submission = repo.current_submission(conn, case_id)
    lines: List[dict] = []
    if submission is not None:
        submission = dict(submission)
        submission["validation_report"] = json.loads(
            submission["validation_report_json"] or "[]")
        lines = repo.financial_lines(conn, case_id, submission["id"])

    derivations = []
    for row in repo.derivations_for(conn, case_id, rating_id):
        row = dict(row)
        row["operands"] = json.loads(row.pop("operands_json") or "{}")
        derivations.append(row)

    return build_explanation(
        case=case, raw_config=raw_config, rating=rating_payload,
        inputs_json=inputs_json, assessments=assessments,
        citations=_citations_by_parameter(conn, case_id,
                                         run["id"] if run else None),
        evidence={e["id"]: e for e in repo.evidence(conn, case_id)},
        decisions=repo.current_decisions(conn, case_id),
        derivations=derivations, submission=submission, financial_lines=lines,
        override=repo.current_override(conn, case_id),
        findings=adjudication_service.payload(conn, case_id)["findings"],
        llm_calls=repo.llm_calls(conn, case_id),
        engine_version=ENGINE_VERSION, published_by=actor, published_at=now)


def store(conn, case_id: str, rating_id: int, document: Dict[str, Any],
          actor: str, now: str) -> int:
    """Insert the document. Caller supplies the transaction."""
    return db.insert(conn, "rating_explanation", {
        "rating_id": rating_id, "case_id": case_id,
        "document_version": DOCUMENT_VERSION,
        "engine_version": document["provenance"]["engine_version"],
        "config_hash": document["case"]["config_hash"],
        "document_json": db.as_json(document),
        "created_by": actor, "created_at": now,
    })


def read(conn, case_id: str, rating_id: Optional[int] = None) -> dict:
    """The stored document, verbatim. Nothing is recomputed and no other table is
    read -- that is the whole point of storing it."""
    if rating_id is None:
        rating = repo.latest_rating(conn, case_id)
        if rating is None:
            raise NotFound("any rating for case %s" % case_id)
        rating_id = rating["id"]
    row = repo.explanation_for(conn, case_id, rating_id)
    if row is None:
        raise NotFound("an explanation for rating %s" % rating_id)
    return {
        "explanation_id": row["id"], "rating_id": row["rating_id"],
        "document_version": row["document_version"],
        "created_by": row["created_by"], "created_at": row["created_at"],
        "document": json.loads(row["document_json"]),
    }


def index(conn, case_id: str) -> List[dict]:
    return repo.explanations(conn, case_id)
