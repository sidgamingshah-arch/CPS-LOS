"""The eval harness's persistence and the notch-impact measurement.

Labels are DERIVED from what is already stored -- an analyst decision set against
the recommendation it answered -- so no table records a label. What does need a
table is the membership of a frozen set: if membership drifted as cases were
added, a fall in agreement could be a worse model or just a harder set, and
nobody could tell which.
"""
import json
from typing import Any, Dict, List, Mapping, Optional, Sequence

from evals import Label, build_report, compare_reports
from rating_engine import compute
from rating_engine.models import (
    ParameterAnswer, ParamState, ScorecardInputs,
)

from . import db, repo, service
from .service import NotFound, ServiceError, new_id


# ── sets ─────────────────────────────────────────────────────────────────────
def create_set(conn, name: str, description: str, actor: str, now: str) -> dict:
    if not (name or "").strip():
        raise ServiceError(400, "name_required", "An eval set needs a name.")
    set_id = new_id("EVS")
    with db.tx(conn):
        db.insert(conn, "eval_set", {
            "id": set_id, "name": name.strip(),
            "description": (description or "").strip(),
            "created_by": service.canonical_actor(actor), "created_at": now,
        })
        repo.record_audit(conn, None, actor, "eval_set.created", "eval_set",
                          set_id, after={"name": name}, at=now)
    return get_set(conn, set_id)


def get_set(conn, set_id: str) -> dict:
    row = db.one(conn, "SELECT * FROM eval_set WHERE id = ?", (set_id,))
    if row is None:
        raise NotFound("eval set %s" % set_id)
    members = db.rows(conn, """
        SELECT * FROM eval_set_member WHERE set_id = ?
        ORDER BY case_id, parameter_code
    """, (set_id,))
    return {
        "id": row["id"], "name": row["name"], "description": row["description"],
        "created_by": row["created_by"], "created_at": row["created_at"],
        "frozen_at": row["frozen_at"],
        "members": [dict(m, blind_reviewed=bool(m["blind_reviewed"]))
                    for m in members],
        "blind_count": sum(1 for m in members if m["blind_reviewed"]),
    }


def list_sets(conn) -> List[dict]:
    return [{
        "id": r["id"], "name": r["name"], "frozen_at": r["frozen_at"],
        "created_at": r["created_at"],
        "members": db.one(conn, "SELECT COUNT(*) n FROM eval_set_member "
                                "WHERE set_id = ?", (r["id"],))["n"],
    } for r in db.rows(conn, "SELECT * FROM eval_set ORDER BY created_at DESC")]


def add_members(conn, set_id: str, case_id: str, actor: str, now: str,
                parameter_codes: Optional[Sequence[str]] = None,
                blind_reviewed: bool = False,
                reviewed_by: str = "") -> dict:
    """Add a case's decided parameters to a set.

    `blind_reviewed` is never inferred. A label is contaminated by default,
    because assuming otherwise would overstate every agreement figure the
    harness reports.
    """
    get_set(conn, set_id)                        # 404s if unknown
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    if blind_reviewed and not (reviewed_by or "").strip():
        raise ServiceError(
            400, "reviewer_required",
            "A blind-reviewed label has to name who reviewed it. An unattributed "
            "claim that a review was blind is not evidence that it was.")

    decisions = repo.current_decisions(conn, case_id)
    wanted = set(parameter_codes) if parameter_codes else set(decisions)
    missing = sorted(wanted - set(decisions))
    if missing:
        raise ServiceError(
            400, "no_decision",
            "No analyst decision on %s, so there is nothing to label."
            % ", ".join(missing))

    added = []
    with db.tx(conn):
        for code in sorted(wanted):
            try:
                db.insert(conn, "eval_set_member", {
                    "set_id": set_id, "case_id": case_id,
                    "parameter_code": code,
                    "blind_reviewed": 1 if blind_reviewed else 0,
                    "reviewed_by": service.canonical_actor(reviewed_by),
                    "added_by": service.canonical_actor(actor), "added_at": now,
                })
                added.append(code)
            except Exception as exc:
                if "frozen" in str(exc):
                    raise ServiceError(
                        409, "set_frozen",
                        "This eval set is frozen, so its membership cannot "
                        "change. Create a new set instead -- a set that moves "
                        "under a gate cannot tell a worse model from a harder "
                        "set.")
                # Already a member; adding twice is not an error.
        repo.record_audit(conn, case_id, actor, "eval_set.members_added",
                          "eval_set", set_id,
                          after={"added": added,
                                 "blind_reviewed": blind_reviewed}, at=now)
    return get_set(conn, set_id)


def freeze_set(conn, set_id: str, actor: str, now: str) -> dict:
    current = get_set(conn, set_id)
    if current["frozen_at"]:
        raise ServiceError(409, "already_frozen",
                           "This set was frozen at %s." % current["frozen_at"])
    if not current["members"]:
        raise ServiceError(400, "empty_set",
                           "Freezing an empty set would create a gate that "
                           "always passes.")
    with db.tx(conn):
        conn.execute("UPDATE eval_set SET frozen_at = ? WHERE id = ?",
                     (now, set_id))
        repo.record_audit(conn, None, actor, "eval_set.frozen", "eval_set",
                          set_id, after={"members": len(current["members"])},
                          at=now)
    return get_set(conn, set_id)


# ── labels ───────────────────────────────────────────────────────────────────
def labels_for(conn, set_id: str) -> List[Label]:
    out: List[Label] = []
    for member in get_set(conn, set_id)["members"]:
        label = _label(conn, member)
        if label is not None:
            out.append(label)
    return out


def _label(conn, member: Mapping[str, Any]) -> Optional[Label]:
    case_id, code = member["case_id"], member["parameter_code"]
    decision = repo.current_decisions(conn, case_id).get(code)
    if decision is None:
        return None
    config, raw_config = service.frozen(conn, case_id)
    try:
        param = config.parameter(code)
    except KeyError:
        return None
    order = [o.code for o in param.answer_options]

    run = repo.latest_run(conn, case_id)
    stored = repo.parameter_assessments(conn, case_id, run["id"]) if run else {}
    row = stored.get(code) or {}

    citations = verified = 0
    if row.get("id"):
        for citation in db.rows(conn, """
            SELECT quote_verified FROM assessment_citation
            WHERE parameter_assessment_id = ?
        """, (row["id"],)):
            citations += 1
            verified += 1 if citation["quote_verified"] else 0

    return Label(
        case_id=case_id, parameter_code=code,
        recommended_option=row.get("recommended_option"),
        recommended_state=row.get("state"),
        decided_option=decision.get("decided_option"),
        decided_state=decision["state"], decision=decision["decision"],
        model_confidence=row.get("model_confidence"),
        citations=citations, citations_verified=verified,
        validation_failures=tuple(row.get("failures") or ()),
        option_order=tuple(order),
        blind_reviewed=bool(member["blind_reviewed"]),
        decided_at=decision["decided_at"])


# ── notch impact ─────────────────────────────────────────────────────────────
def notch_impact(conn, set_id: str) -> Dict[str, Any]:
    """How far the rating moves if the AI's answers are used instead of the
    analyst's.

    Per-parameter agreement can look fine while the rating still moves: a model
    one option off on three parameters in the same silo shifts the grade further
    than one wildly wrong on a parameter carrying 5% weight. This is the number
    that matters, and it is only affordable because compute() is pure.
    """
    cases = sorted({m["case_id"] for m in get_set(conn, set_id)["members"]})
    per_case = []
    for case_id in cases:
        config, _ = service.frozen(conn, case_id)
        analyst_inputs, _ = service.build_inputs(conn, case_id, config)
        analyst = compute(config, analyst_inputs)

        run = repo.latest_run(conn, case_id)
        stored = repo.parameter_assessments(conn, case_id,
                                           run["id"]) if run else {}
        ai_answers = dict(analyst_inputs.answers)
        for code, row in stored.items():
            try:
                param = config.parameter(code)
            except KeyError:
                continue
            if param.kind.value == "numeric_derived":
                continue          # never came from a model
            ai_answers[code] = ParameterAnswer(
                state=ParamState(row["state"]),
                option_code=row["recommended_option"], source="ai_recommended")
        ai = compute(config, ScorecardInputs(
            ai_answers, analyst_inputs.rule_variables, analyst_inputs.override))

        # grade_index is the engine's own ordering (index 0 is the best grade),
        # so the sign convention here matches every other notch figure in the
        # system rather than being invented locally.
        notches = None
        try:
            notches = (config.grade_index(ai.final_grade)
                       - config.grade_index(analyst.final_grade))
        except (KeyError, TypeError):
            notches = None
        per_case.append({
            "case_id": case_id,
            "analyst_grade": analyst.final_grade, "ai_grade": ai.final_grade,
            # A cap can pin both sides to the same grade while the underlying
            # score moves a long way, so the grade alone understates the gap.
            "analyst_base_score": (None if analyst.base_score is None
                                   else round(analyst.base_score, 4)),
            "ai_base_score": (None if ai.base_score is None
                              else round(ai.base_score, 4)),
            "ai_publishable": ai.publishable,
            "notches": notches,
        })

    measured = [c for c in per_case if c["notches"] is not None]
    return {
        "cases": per_case,
        "cases_measured": len(measured),
        "cases_moving_a_grade": sum(1 for c in measured if c["notches"]),
        "mean_abs_notches": (
            round(sum(abs(c["notches"]) for c in measured) / len(measured), 4)
            if measured else None),
        "worst_abs_notches": (max(abs(c["notches"]) for c in measured)
                              if measured else None),
    }


# ── runs and the gate ────────────────────────────────────────────────────────
def run(conn, set_id: str, actor: str, now: str, label: str = "",
        as_baseline: bool = False) -> dict:
    labels = labels_for(conn, set_id)
    cases = sorted({l.case_id for l in labels})
    config_hashes, prompts, models = [], [], []
    for case_id in cases:
        case = repo.get_case(conn, case_id)
        if case:
            config_hashes.append(case["config_hash"])
        for call in repo.llm_calls(conn, case_id):
            prompts.append(call["prompt_template_version"])
            models.append(call["model_id"])

    report = build_report(
        set_id=set_id, generated_at=now, labels=labels,
        notch_impact=notch_impact(conn, set_id),
        config_hashes=config_hashes, prompt_versions=prompts, model_ids=models)

    run_id = new_id("EVR")
    with db.tx(conn):
        # No UPDATE clearing the previous baseline: eval_run is append-only, and
        # a stored report that can be edited is not evidence. "The baseline" is
        # therefore the most recent run marked as one -- see baseline() -- which
        # also leaves every historical baseline visible.
        db.insert(conn, "eval_run", {
            "id": run_id, "set_id": set_id, "label": label or "",
            "report_json": db.as_json(report.as_dict()),
            "is_baseline": 1 if as_baseline else 0,
            "ran_by": service.canonical_actor(actor), "ran_at": now,
        })
        repo.record_audit(conn, None, actor, "eval.ran", "eval_run", run_id,
                          after={"set_id": set_id, "labels": len(labels),
                                 "baseline": as_baseline}, at=now)
    return {"run_id": run_id, "is_baseline": as_baseline,
            "report": report.as_dict()}


def get_run(conn, run_id: str) -> dict:
    row = db.one(conn, "SELECT * FROM eval_run WHERE id = ?", (run_id,))
    if row is None:
        raise NotFound("eval run %s" % run_id)
    return {"run_id": row["id"], "set_id": row["set_id"], "label": row["label"],
            "is_baseline": bool(row["is_baseline"]), "ran_by": row["ran_by"],
            "ran_at": row["ran_at"],
            "report": json.loads(row["report_json"])}


def list_runs(conn, set_id: str) -> List[dict]:
    return [{"run_id": r["id"], "label": r["label"],
             "is_baseline": bool(r["is_baseline"]), "ran_by": r["ran_by"],
             "ran_at": r["ran_at"]}
            for r in db.rows(conn, """
                SELECT * FROM eval_run WHERE set_id = ?
                ORDER BY ran_at DESC, rowid DESC
            """, (set_id,))]


def baseline(conn, set_id: str) -> Optional[dict]:
    row = db.one(conn, """
        SELECT * FROM eval_run WHERE set_id = ? AND is_baseline = 1
        ORDER BY ran_at DESC, rowid DESC LIMIT 1
    """, (set_id,))
    return None if row is None else get_run(conn, row["id"])


def gate(conn, set_id: str, candidate_run_id: str) -> dict:
    """Compare a candidate run against the set's baseline.

    Returns the comparison rather than raising: a caller wants the reasons, and
    CI wants the exit code, which scripts/evals.py derives from `passed`.
    """
    base = baseline(conn, set_id)
    if base is None:
        raise ServiceError(
            409, "no_baseline",
            "This set has no baseline run, so there is nothing to compare "
            "against. Mark a run as the baseline first.")
    candidate = get_run(conn, candidate_run_id)
    if candidate["set_id"] != set_id:
        raise ServiceError(400, "wrong_set",
                           "That run belongs to a different eval set.")
    comparison = compare_reports(base["report"], candidate["report"])
    return {"passed": comparison.passed,
            "baseline_run_id": base["run_id"],
            "candidate_run_id": candidate["run_id"],
            **comparison.as_dict()}
