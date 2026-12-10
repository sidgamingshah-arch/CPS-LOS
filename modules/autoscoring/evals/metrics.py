"""Pure metric computation over labels.

No database, no engine, no clock. Notch impact is passed in already computed,
because it needs the engine and this module is the part a methodology owner
should be able to read without following a call into persistence.
"""
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .models import (
    Comparison, EvalReport, Label, Outcome, ParameterMetrics, Totals,
)

# How much a metric may move before the gate calls it a regression. Not zero:
# a labelled set of 40 changes by 2.5% when one label flips, and a gate that
# fires on that would be turned off within a week.
AGREEMENT_TOLERANCE = 0.02
CITATION_TOLERANCE = 0.01


def build_report(
    set_id: str,
    generated_at: str,
    labels: Sequence[Label],
    notch_impact: Optional[Mapping[str, Any]] = None,
    config_hashes: Sequence[str] = (),
    prompt_versions: Sequence[str] = (),
    model_ids: Sequence[str] = (),
) -> EvalReport:
    report = EvalReport(
        set_id=set_id, generated_at=generated_at,
        config_hashes=sorted(set(config_hashes)),
        prompt_versions=sorted(set(prompt_versions)),
        model_ids=sorted(set(model_ids)),
        notch_impact=dict(notch_impact or {}))

    by_parameter: Dict[str, ParameterMetrics] = {}
    for label in labels:
        metrics = by_parameter.setdefault(
            label.parameter_code, ParameterMetrics(label.parameter_code))
        _accumulate(metrics.all_labels, label)
        _accumulate(report.overall_all, label)
        if label.blind_reviewed:
            _accumulate(metrics.blind_only, label)
            _accumulate(report.overall_blind, label)

    report.per_parameter = [by_parameter[c] for c in sorted(by_parameter)]
    report.caveats = _caveats(report, labels)
    return report


def _accumulate(totals: Totals, label: Label) -> None:
    totals.labels += 1
    outcome = label.outcome
    if outcome is Outcome.AGREED:
        totals.agreed += 1
        totals.comparable += 1
    elif outcome is Outcome.CHANGED:
        totals.changed += 1
        totals.comparable += 1
        distance = label.option_distance
        if distance is not None:
            totals.distance_sum += distance
            totals.distance_counted += 1
    elif outcome is Outcome.ANSWERED_A_DECLINE:
        totals.answered_a_decline += 1
    elif outcome is Outcome.DECLINED_A_RECOMMENDATION:
        totals.declined_a_recommendation += 1
    elif outcome is Outcome.BOTH_DECLINED:
        totals.both_declined += 1
    else:
        totals.no_recommendation += 1

    totals.citations += label.citations
    totals.citations_verified += label.citations_verified
    if label.validation_failures:
        totals.labels_with_a_downgrade += 1


def _caveats(report: EvalReport, labels: Sequence[Label]) -> List[str]:
    """Said on the face of the report, not in a footnote.

    A number whose limits are recorded elsewhere gets quoted without them.
    """
    out: List[str] = []
    blind = report.overall_blind.labels
    total = report.overall_all.labels

    if not total:
        out.append("The labelled set is empty, so every figure below is None. "
                   "Nothing can be gated on this report.")
        return out

    if not blind:
        out.append(
            "NO LABEL IN THIS SET WAS BLIND-REVIEWED. Every analyst decision "
            "here was taken with the model's recommendation on screen, so "
            "agreement partly measures the model agreeing with itself. Treat "
            "%.1f%% as an upper bound, not a measurement."
            % (100 * (report.overall_all.agreement or 0)))
    elif blind < total:
        out.append(
            "%d of %d labels were blind-reviewed. The `blind` figures are the "
            "defensible ones; the `all` figures include labels taken with the "
            "recommendation visible." % (blind, total))

    if report.overall_all.comparable < 30:
        out.append(
            "Only %d labels have both sides answered, so the agreement figure "
            "is too small to gate a change on. One flip moves it by %.1f "
            "points." % (report.overall_all.comparable,
                         100 / max(report.overall_all.comparable, 1)))

    if len(report.config_hashes) > 1:
        out.append(
            "This set spans %d config versions (%s). Agreement is measured "
            "against different scorecards, so a change in the number may be a "
            "change in the model rather than in the recommendations."
            % (len(report.config_hashes), ", ".join(report.config_hashes)))

    thin = [p.parameter_code for p in report.per_parameter
            if p.all_labels.comparable < 5]
    if thin:
        out.append("Fewer than 5 comparable labels for: %s. Per-parameter "
                   "agreement for those is noise." % ", ".join(sorted(thin)))
    return out


def compare_reports(baseline: Mapping[str, Any],
                    candidate: Mapping[str, Any]) -> Comparison:
    """The promotion gate.

    Fails on a drop in agreement or citation validity, on a worse notch impact,
    or on a set that cannot support the comparison. Blind figures are preferred
    when the set has them, because the contaminated ones can improve for the
    wrong reason -- a model that mimics the analyst's visible answer more closely
    scores better without being more correct.
    """
    result = Comparison(passed=True)

    base_overall = (baseline.get("overall") or {})
    cand_overall = (candidate.get("overall") or {})
    scope = "blind" if (cand_overall.get("blind") or {}).get("comparable") \
        else "all"
    if scope == "all":
        result.notes.append(
            "Compared on ALL labels: the candidate set has no blind-reviewed "
            "labels with both sides answered. A gate on contaminated labels can "
            "be passed by a model that mimics the analyst more closely without "
            "being more correct.")
    base = base_overall.get(scope) or {}
    cand = cand_overall.get(scope) or {}

    if not cand.get("comparable"):
        result.passed = False
        result.regressions.append(
            "the candidate report has no comparable labels, so nothing was "
            "measured; a gate that passes on no data is not a gate")
        return result

    result.notes.append("Compared on the `%s` scope: %d comparable labels "
                        "against %d in the baseline."
                        % (scope, cand.get("comparable") or 0,
                           base.get("comparable") or 0))

    _gate_metric(result, "agreement", base.get("agreement"),
                 cand.get("agreement"), AGREEMENT_TOLERANCE, higher_is_better=True)
    _gate_metric(result, "citation validity", base.get("citation_validity"),
                 cand.get("citation_validity"), CITATION_TOLERANCE,
                 higher_is_better=True)

    base_notch = (baseline.get("notch_impact") or {})
    cand_notch = (candidate.get("notch_impact") or {})
    if base_notch.get("mean_abs_notches") is not None \
            and cand_notch.get("mean_abs_notches") is not None:
        _gate_metric(result, "mean absolute notch impact",
                     base_notch["mean_abs_notches"],
                     cand_notch["mean_abs_notches"], 0.1,
                     higher_is_better=False)
        if (cand_notch.get("cases_moving_a_grade") or 0) > \
                (base_notch.get("cases_moving_a_grade") or 0):
            result.passed = False
            result.regressions.append(
                "cases where the AI's answers alone would produce a different "
                "grade rose from %d to %d. Per-parameter agreement can look "
                "unchanged while this moves."
                % (base_notch.get("cases_moving_a_grade") or 0,
                   cand_notch["cases_moving_a_grade"]))

    # A PROMPT CHANGE WITH NO MEASUREMENT BEHIND IT.
    #
    # The gate compares numbers, so a change that alters every recommendation
    # would normally be caught by the numbers moving. The case it would miss is
    # the one where the prompt changed and the numbers happen not to move much
    # on this set -- which is not evidence the change is safe, it is evidence
    # the set is too small to see it. Reporting the prompt change explicitly is
    # cheaper than pretending a flat number is a clean bill of health.
    base_prompts = set(baseline.get("prompt_versions") or [])
    cand_prompts = set(candidate.get("prompt_versions") or [])
    if base_prompts and cand_prompts and base_prompts != cand_prompts:
        result.notes.append(
            "the prompt changed between these runs (%s -> %s), so a flat "
            "agreement figure is not by itself evidence the change is safe on "
            "a set this size"
            % (", ".join(sorted(base_prompts)), ", ".join(sorted(cand_prompts))))

    # A per-parameter collapse hidden by a flat overall number.
    base_params = {p["parameter_code"]: p
                   for p in baseline.get("per_parameter") or []}
    for entry in candidate.get("per_parameter") or []:
        code = entry["parameter_code"]
        previous = base_params.get(code)
        if previous is None:
            continue
        before = (previous.get(scope) or {}).get("agreement")
        after = (entry.get(scope) or {}).get("agreement")
        comparable = (entry.get(scope) or {}).get("comparable") or 0
        if before is None or after is None or comparable < 5:
            continue
        if after < before - 0.10:
            result.passed = False
            result.regressions.append(
                "%s agreement fell from %.0f%% to %.0f%% on %d labels"
                % (code, 100 * before, 100 * after, comparable))
    return result


def _gate_metric(result: Comparison, name: str, before, after, tolerance: float,
                 higher_is_better: bool) -> None:
    if before is None or after is None:
        result.notes.append("%s not comparable (missing on one side)" % name)
        return
    delta = after - before
    if not higher_is_better:
        delta = -delta
    if delta < -tolerance:
        result.passed = False
        result.regressions.append(
            "%s moved from %.4f to %.4f, past the %.2f tolerance"
            % (name, before, after, tolerance))
    elif delta > tolerance:
        result.improvements.append(
            "%s moved from %.4f to %.4f" % (name, before, after))
