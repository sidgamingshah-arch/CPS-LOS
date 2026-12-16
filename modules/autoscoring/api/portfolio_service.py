"""Portfolio, peer and model-governance reads.

The three screens that look ACROSS cases rather than at one. Everything here
is derived from rows that already exist -- there is no portfolio table, and
adding one would create a second place where a grade lives.

Two rules this module holds to, because the screens it feeds are the ones most
tempting to fill with plausible numbers:

NOTHING IS INVENTED. A figure the database cannot produce is absent, and the
payload says so with a `not_available` note the screen renders. The design's
sample data has an outlook on every grade and a Gini on every scorecard; this
system has neither, and showing a fabricated one on a screen an auditor reads
would be worse than showing a gap.

CONFIDENCE IS AGGREGATED THE SAME WAY EVERYWHERE. `aggregate_confidence` is the
one definition -- the mean of the model's self-reported confidence over the
parameters of the latest run that have one -- so the portfolio table, the
result header and the attention list cannot disagree about the same case.
"""
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import config_service, db, repo, service

# The design's default. A business rule, not a display setting: it decides
# which factors are flagged, what the portfolio shows as needing attention and
# what the result header counts.
DEFAULT_LOW_CONFIDENCE = 0.80

# Grade buckets the distribution chart uses, coarsest first. A scale's own
# grades are too many to chart (13 for the SME model), so they roll up by
# prefix -- which is also how the design's gradeColour works.
BUCKETS = ("AAA", "AA", "A", "BBB", "BB", "B", "C")


def bucket_of(grade: Optional[str]) -> Optional[str]:
    """The distribution bucket a grade falls in, longest prefix first."""
    if not grade:
        return None
    upper = str(grade).upper()
    for bucket in BUCKETS:
        if upper.startswith(bucket):
            return bucket
    # A scale that does not use letter grades at all -- SME1..SME13 -- has no
    # bucket. Reported as unbucketed rather than forced into "C".
    return None


def _latest_run_assessments(conn, case_id: str) -> List[dict]:
    run = repo.latest_run(conn, case_id)
    if run is None:
        return []
    return db.rows(conn, """
        SELECT parameter_code, state, model_confidence, review_required,
               failures_json, signals_json
        FROM parameter_assessment WHERE case_id = ? AND run_id = ?
    """, (case_id, run["id"]))


def confidence_summary(conn, case_id: str,
                       threshold: float = DEFAULT_LOW_CONFIDENCE) -> dict:
    """The one definition of a case's extraction confidence.

    `mean` is None when no parameter reported a confidence -- an unassessed
    case, or a model that returned none. None is not zero, and a screen that
    rendered 0% for "not measured" would read as a catastrophic case.
    """
    rows = _latest_run_assessments(conn, case_id)
    scored = [r["model_confidence"] for r in rows
              if r["model_confidence"] is not None]
    flagged = [r["parameter_code"] for r in rows
               if r["model_confidence"] is not None
               and r["model_confidence"] < threshold]
    return {
        "mean": (sum(scored) / len(scored)) if scored else None,
        "measured": len(scored),
        "of": len(rows),
        "flagged": flagged,
        "flagged_count": len(flagged),
        "threshold": threshold,
    }


def _grade_history(conn, case_id: str) -> List[dict]:
    """Every stored rating for a case, oldest first.

    This is the honest score history: the ratings this system actually
    computed. It is NOT the design's ten quarters of grade history, which
    would need a rating per period per entity over two and a half years.
    """
    return db.rows(conn, """
        SELECT id, base_score, base_grade, final_grade, pd, publishable,
               reason, created_at
        FROM rating_result WHERE case_id = ? ORDER BY id
    """, (case_id,))


def _previous_grade(history: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """The grade before the current one, skipping repeats.

    Repeats are skipped because a rating is stored on every decision: three
    successive stores of grade A would otherwise make "previous" equal
    "current" and hide a real migration two stores back.
    """
    if len(history) < 2:
        return None
    current = history[-1]["final_grade"]
    for row in reversed(history[:-1]):
        if row["final_grade"] != current:
            return row["final_grade"]
    return None


def _median_grade(grades: Sequence[str]) -> Optional[str]:
    """The middle grade by scale position, not alphabetically.

    Ordered by the bucket list so AA sorts better than BBB. A grade outside the
    buckets is left out of the median rather than sorted arbitrarily.
    """
    ranked = sorted((BUCKETS.index(bucket_of(g)), g) for g in grades
                    if bucket_of(g) is not None)
    if not ranked:
        return None
    return ranked[len(ranked) // 2][1]


def grade_position(conn, case_id: str, grade: Optional[str]) -> dict:
    """Where a grade sits on its own scale, best = 0.

    Sent with every grade because the CLIENT MUST NOT SEARCH THE SCALE. It
    needs the position to colour a grade whose scale is not lettered -- the SME
    model grades SME1..SME13, which a letter ramp would render entirely red --
    and a client that looked the position up itself would be reading the scale
    for logic, one short step from reading `min_score` and deriving the grade.
    That derivation is step 5 of the engine and belongs in exactly one place.
    """
    if not grade:
        return {"ordinal": None, "scale_size": None}
    try:
        config, _ = service.frozen(conn, case_id)
    except Exception:
        return {"ordinal": None, "scale_size": None}
    for index, band in enumerate(config.scale):
        if band.grade == grade:
            return {"ordinal": index, "scale_size": len(config.scale)}
    return {"ordinal": None, "scale_size": len(config.scale)}


def case_row(conn, case: Mapping[str, Any],
             threshold: float = DEFAULT_LOW_CONFIDENCE) -> dict:
    """One portfolio row. The shape every cross-case screen reads."""
    history = _grade_history(conn, case["id"])
    latest = history[-1] if history else None
    confidence = confidence_summary(conn, case["id"], threshold)
    position = grade_position(conn, case["id"],
                              latest["final_grade"] if latest else None)
    return {
        "grade_ordinal": position["ordinal"],
        "scale_size": position["scale_size"],
        "case_id": case["id"],
        "entity": case["borrower_name"],
        "reg_no": case.get("reg_no"),
        "industry": case.get("industry"),
        "exposure_cr": case.get("exposure_cr"),
        "model_code": case["model_code"],
        "model_version": case["model_version"],
        "status": case["status"],
        "assessment_date": case["assessment_date"],
        "grade": latest["final_grade"] if latest else None,
        "base_grade": latest["base_grade"] if latest else None,
        "score": latest["base_score"] if latest else None,
        "publishable": bool(latest["publishable"]) if latest else False,
        "previous_grade": _previous_grade(history),
        "last_run": latest["created_at"] if latest else None,
        "runs": len(history),
        "confidence": confidence["mean"],
        "confidence_measured": confidence["measured"],
        "flagged_count": confidence["flagged_count"],
    }


def portfolio(conn, threshold: float = DEFAULT_LOW_CONFIDENCE) -> dict:
    """The dashboard, entirely derived.

    `not_available` carries what the design asks for and this system does not
    have, so the screen can label the gap instead of leaving a blank nobody
    can interpret.
    """
    rows = [case_row(conn, case, threshold) for case in repo.list_cases(conn)]
    graded = [r for r in rows if r["grade"]]

    distribution: Dict[str, int] = {b: 0 for b in BUCKETS}
    unbucketed: Dict[str, int] = {}
    for row in graded:
        bucket = bucket_of(row["grade"])
        if bucket:
            distribution[bucket] += 1
        else:
            unbucketed[row["grade"]] = unbucketed.get(row["grade"], 0) + 1

    flagged_total = sum(r["flagged_count"] for r in rows)
    entities_flagged = len([r for r in rows if r["flagged_count"]])

    # Needs attention: low extraction confidence, or a grade that moved. The
    # design's own filter, over real rows.
    attention = []
    for row in rows:
        if str(row["case_id"]).startswith("CPS-"):
            # Opened by CPS for answers only (api/cps_service.py). It has no
            # grade here by design, and it is not this desk's to work: CPS
            # holds its grade of record and a named human there adopts each
            # answer. Said first, so it never reads as "not yet rated".
            reason = "answers only: CPS holds the grade of record"
        elif row["flagged_count"]:
            reason = ("%d factor%s below the %d%% confidence threshold"
                      % (row["flagged_count"],
                         "" if row["flagged_count"] == 1 else "s",
                         round(threshold * 100)))
        elif row["previous_grade"] and row["previous_grade"] != row["grade"]:
            reason = "grade migration %s → %s" % (row["previous_grade"],
                                                       row["grade"])
        elif row["grade"] is None:
            reason = "not yet rated"
        else:
            continue
        attention.append({**row, "reason": reason})
    attention.sort(key=lambda r: (-(r["flagged_count"] or 0),
                                  r["confidence"] if r["confidence"]
                                  is not None else 1.0))

    return {
        "threshold": threshold,
        "totals": {
            "entities": len(rows),
            "rated": len(graded),
            "median_grade": _median_grade([r["grade"] for r in graded]),
            "low_confidence_factors": flagged_total,
            "entities_with_low_confidence": entities_flagged,
            "runs": sum(r["runs"] for r in rows),
        },
        "distribution": [{"grade": b, "count": distribution[b]}
                         for b in BUCKETS],
        # Ordinals travel with the grade so the chart can colour a
        # non-lettered scale without the client reading the scale itself.
        "unbucketed": [{"grade": g, "count": n,
                        **_ordinal_of(graded, g)}
                       for g, n in sorted(unbucketed.items())],
        "attention": attention[:8],
        "rows": rows,
        "not_available": _portfolio_gaps(rows),
    }


def _ordinal_of(rows: Sequence[Mapping[str, Any]], grade: str) -> dict:
    for row in rows:
        if row["grade"] == grade:
            return {"ordinal": row["grade_ordinal"],
                    "scale_size": row["scale_size"]}
    return {"ordinal": None, "scale_size": None}


def _portfolio_gaps(rows: Sequence[Mapping[str, Any]]) -> List[str]:
    gaps = []
    if not rows:
        gaps.append("No cases yet. Open one on New assessment.")
    if any(r["industry"] is None for r in rows):
        gaps.append("Industry is not set on %d of %d entities, so those rows "
                    "show no industry and are in no peer set."
                    % (len([r for r in rows if r["industry"] is None]),
                       len(rows)))
    if any(r["exposure_cr"] is None for r in rows):
        gaps.append("Exposure is not set on %d of %d entities."
                    % (len([r for r in rows if r["exposure_cr"] is None]),
                       len(rows)))
    gaps.append("Outlook (stable / positive / negative) is a rating opinion "
                "this engine does not produce, so grades carry no outlook. "
                "The grade migration from the previous run is shown instead.")
    return gaps


# ── peers ───────────────────────────────────────────────────────────────────
def peers(conn, case_id: str,
          threshold: float = DEFAULT_LOW_CONFIDENCE) -> dict:
    """The subject entity against others in its industry.

    Industry is the only peer criterion implemented. The design offers five
    chips -- same industry, similar scale, same region, rated FY26, custom set
    -- and the other four need data this system does not hold (region) or an
    editor that does not exist (custom set). They are reported as unavailable
    rather than rendered as controls that do nothing.
    """
    case = repo.get_case(conn, case_id)
    if case is None:
        raise service.NotFound("case %s" % case_id)
    subject = case_row(conn, case, threshold)

    if not case.get("industry"):
        return {"subject": subject, "peers": [], "factors": [],
                "criteria": ["same_industry"],
                "not_available": [
                    "%s has no industry set, so it has no peer set. Set an "
                    "industry on the entity to compare it."
                    % case["borrower_name"]]}

    others = [c for c in repo.list_cases(conn)
              if c["id"] != case_id and c.get("industry") == case["industry"]]
    peer_rows = [case_row(conn, c, threshold) for c in others]
    rated = [p for p in peer_rows if p["score"] is not None]

    return {
        "subject": subject,
        "industry": case["industry"],
        "peers": sorted(peer_rows,
                        key=lambda p: -(p["score"] if p["score"]
                                        is not None else -1)),
        "factors": _factor_positions(conn, case_id, [p["case_id"]
                                                     for p in rated]),
        "criteria": ["same_industry"],
        "not_available": _peer_gaps(case, rated),
    }


def _peer_gaps(case, rated) -> List[str]:
    gaps = []
    if not rated:
        gaps.append("No other rated entity in %s yet, so there is nothing to "
                    "compare against." % case["industry"])
    gaps.append("Region and scale are not stored, so “same region” "
                "and “similar scale” peer sets are not available. "
                "A custom peer-set editor is not built.")
    return gaps


def _factor_positions(conn, case_id: str,
                      peer_ids: Sequence[str]) -> List[dict]:
    """Per-parameter subject score against the peer median.

    Scores come from the engine's own silo/parameter scores in the stored
    rating, not recomputed here -- two places computing a score is exactly
    what this codebase refuses to do.
    """
    if not peer_ids:
        return []
    subject = _parameter_scores(conn, case_id)
    if not subject:
        return []
    peer_scores: Dict[str, List[float]] = {}
    for peer in peer_ids:
        for code, score in _parameter_scores(conn, peer).items():
            peer_scores.setdefault(code, []).append(score)

    out = []
    for code, score in subject.items():
        values = sorted(peer_scores.get(code) or ())
        if not values:
            continue
        median = values[len(values) // 2]
        out.append({"parameter_code": code, "subject": score,
                    "peer_median": median, "delta": score - median,
                    "peers": len(values)})
    out.sort(key=lambda r: r["delta"])
    return out


def _parameter_scores(conn, case_id: str) -> Dict[str, float]:
    """Option scores for the current answers of a case, from the config."""
    case = repo.get_case(conn, case_id)
    if case is None:
        return {}
    try:
        config, _ = service.frozen(conn, case_id)
    except Exception:
        return {}
    decisions = repo.current_decisions(conn, case_id)
    rows = {r["parameter_code"]: r
            for r in _latest_run_assessments(conn, case_id)}
    out: Dict[str, float] = {}
    for _, param in config.all_parameters:
        code = param.parameter_code
        chosen = (decisions.get(code) or {}).get("decided_option") \
            or (rows.get(code) or {}).get("recommended_option")
        if not chosen:
            continue
        try:
            out[code] = param.option(chosen).score
        except KeyError:
            continue
    return out


# ── model governance ────────────────────────────────────────────────────────
def model_governance(conn, model_code: Optional[str] = None) -> dict:
    """Scorecard versions, and the measurements this system actually takes.

    The design's metric cards are Gini, KS, PSI and override rate. The first
    three are discriminatory-power statistics measured against REALISED
    DEFAULTS, which this system does not record -- there is no outcome table
    and no performance window -- so they are not computable and are reported
    as unavailable rather than filled in.

    Override rate IS computable, and is the one card that survives: the share
    of decisions where a person chose something other than what the model
    recommended.
    """
    versions = []
    codes = ([model_code] if model_code
             else [r["model_code"] for r in db.rows(
                 conn, "SELECT DISTINCT model_code FROM model_config "
                       "ORDER BY model_code")])
    for code in codes:
        for row in config_service.history(conn, code):
            versions.append({
                "model_code": code,
                "config_id": row["id"],
                "revision": row["revision"],
                "config_hash": row["config_hash"],
                "status": row["status"],
                "source": row["source"],
                "notes": row["notes"],
                "shadow_run_id": row.get("shadow_run_id"),
                "created_by": row["created_by"],
                "created_at": row["created_at"],
                "published_by": row.get("published_by"),
                "published_at": row.get("published_at"),
            })

    decisions = db.rows(conn, """
        SELECT d.case_id, d.parameter_code, d.decision
        FROM analyst_decision d
        WHERE NOT EXISTS (SELECT 1 FROM analyst_decision n
                          WHERE n.supersedes_id = d.id)
    """)
    modified = len([d for d in decisions if d["decision"] == "modify"])
    # override_request has no `status` column: the state is the shape of the
    # row. Derived here rather than added as a column, because a status column
    # and these three fields could disagree and then there would be two
    # answers to "is this override live".
    overrides = db.rows(conn, """
        SELECT CASE WHEN withdrawn = 1 THEN 'withdrawn'
                    WHEN approved_by IS NOT NULL THEN 'approved'
                    ELSE 'awaiting a second person' END AS status,
               COUNT(*) AS n
        FROM override_request GROUP BY status ORDER BY status
    """)

    runs = db.rows(conn, """
        SELECT id, set_id, label, is_baseline, ran_by, ran_at
        FROM eval_run ORDER BY id DESC LIMIT 10
    """)

    return {
        "versions": versions,
        "decision_total": len(decisions),
        "decisions_modified": modified,
        "override_rate": (modified / len(decisions)) if decisions else None,
        "grade_overrides": {r["status"]: r["n"] for r in overrides},
        "eval_runs": runs,
        "not_available": [
            "Gini, KS and PSI are measured against realised defaults over a "
            "performance window. This system records no default outcomes and "
            "has no outcome table, so none of the three is computable. What "
            "is measured instead is on the Evals screen: agreement with "
            "analyst decisions, citation validity, decline rate and notch "
            "distance.",
            "There is no approval chain. Publishing a scorecard revision "
            "requires a shadow run against a frozen labelled set and the "
            "approver role -- a measurement rather than a second signature. "
            "Grade overrides do have four-eyes: an approver cannot be the "
            "requester.",
        ],
    }
