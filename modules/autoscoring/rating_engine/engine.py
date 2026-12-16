"""The ten-step rating computation, in a pinned order.

Order is pinned in code, not configuration: a configurable step order cannot be
held to a fixed golden suite. Only within-step precedence (which cap beats which)
is configurable.

compute() never raises on missing data. It returns a result carrying blockers,
because the AI layer calls it continuously during assessment -- for materiality
routing and the live rating strip -- long before a scorecard is complete. A
blocker prevents PUBLISH; it does not prevent compute.
"""
from typing import Any, Dict, List, Mapping, Optional

from .conditions import Tri, evaluate
from .models import (
    Blocker, FrozenConfig, Group, NaTreatment, Node, ParamState, RatingResult,
    RuleType, ScorecardInputs, Step,
)


def compute(config: FrozenConfig, inputs: ScorecardInputs) -> RatingResult:
    steps: List[Step] = []
    blockers: List[Blocker] = []

    silo_scores, multipliers = _silo_scores(config, inputs, steps, blockers)

    # Steps 3 and 4 have two shapes. The GROUP path is the original two-level
    # financial/non-financial split and is untouched. The TREE path replaces it
    # when a model declares scorecards, because a model whose silos are peers,
    # one of them splitting again, cannot be said in two levels.
    node_scores: Dict[str, Optional[float]] = {}
    scorecard_scores: Dict[str, Optional[float]] = {}
    if config.scorecards:
        group_scores = {}
        base_score = _tree_base_score(config, inputs, silo_scores, multipliers,
                                      node_scores, scorecard_scores, steps,
                                      blockers)
    else:
        group_scores = _group_scores(config, silo_scores, steps, blockers)
        base_score = _base_score(config, group_scores, steps)

    variables = _computed_variables(config, silo_scores, scorecard_scores,
                                    node_scores)

    if base_score is None:
        return RatingResult(None, None, None, None, silo_scores, group_scores,
                            steps, blockers, scorecard_scores, node_scores,
                            variables)

    base_score = _clamped(config, base_score, steps)
    base_grade = config.grade_for_score(base_score)
    steps.append(Step(5, "base_score_to_grade", None,
                      {"base_score": round(base_score, 4)}, base_score, base_grade))

    # Rules may read the computed silo and scorecard values as well as whatever
    # the caller supplied. Case facts win a collision: a rule variable the
    # caller asserted is data, and a computed one is derived from it.
    rule_vars = {**variables, **dict(inputs.rule_variables)}
    inputs = ScorecardInputs(answers=inputs.answers, rule_variables=rule_vars,
                             override=inputs.override)

    grade = base_grade
    grade = _knockouts(config, inputs, grade, steps, blockers)           # step 6
    grade = _caps(config, inputs, grade, steps, blockers)                # step 7
    grade = _notching(config, inputs, grade, steps, blockers)            # step 8
    grade = _override(config, inputs, grade, steps, blockers)            # step 9

    pd = config.pd_for(grade)
    steps.append(Step(10, "grade_to_pd", None, {"grade": grade}, grade, pd))

    return RatingResult(base_score, base_grade, grade, pd, silo_scores,
                        group_scores, steps, blockers, scorecard_scores,
                        node_scores, variables)


def _clamped(config, score, steps):
    """A multiplier above 1.0 can push a score past the top of the scale.

    Clamping is recorded as a step rather than done quietly: "this borrower
    scored 10.4 on a scale that ends at 10" is something a reviewer should see.
    """
    top = config.score_max
    bottom = config.scale[-1].min_score if config.scale else None
    out = score
    if top is not None and out > top:
        out = top
    if bottom is not None and out < bottom:
        out = bottom
    if out != score:
        steps.append(Step(4, "clamped_to_scale", None,
                          {"scale_min": bottom, "scale_max": top},
                          round(score, 4), round(out, 4)))
    return out


def _computed_variables(config, silo_scores, scorecard_scores, node_scores):
    """Derived values a rule or a guardrail may read.

    Silo GRADES are exposed as an index as well as a name: a guardrail like
    "business risk and industry risk differ by more than six notches" is a
    comparison of positions on the scale, and there is no way to say it over
    parameter answers.
    """
    out = {}
    for code, score in silo_scores.items():
        out["silo.%s.score" % code] = score
        if score is not None:
            grade = config.grade_for_score(score)
            out["silo.%s.grade" % code] = grade
            out["silo.%s.notch" % code] = config.grade_index(grade)
    for code, score in scorecard_scores.items():
        out["scorecard.%s.score" % code] = score
        if score is not None:
            grade = config.grade_for_score(score)
            out["scorecard.%s.grade" % code] = grade
            out["scorecard.%s.notch" % code] = config.grade_index(grade)
    for key, score in node_scores.items():
        out["node.%s.score" % key] = score
        if score is not None:
            grade = config.grade_for_score(score)
            out["node.%s.grade" % key] = grade
            out["node.%s.notch" % key] = config.grade_index(grade)
    return out


# --------------------------------------------------------------------------
# steps 1-2: sufficiency gate and parameter -> silo
# --------------------------------------------------------------------------
def _silo_scores(config, inputs, steps, blockers):
    """Returns (silo scores, multiplier factors by target).

    MULTIPLIERS are answered like any other parameter and reviewed like any
    other parameter, but they contribute no weighted score: their chosen
    option's value multiplies a node further up. So they are excluded from the
    silo average and from the coverage denominator -- counting them would
    dilute the coverage gate with parameters that carry no weight.
    """
    out: Dict[str, Optional[float]] = {}
    multipliers: Dict[str, List[tuple]] = {}

    for silo in config.silos:
        answered_w = 0.0
        weighted = 0.0
        denom = 0.0
        scoring = [p for p in silo.parameters if not p.is_multiplier]
        total_w = sum(p.weight for p in scoring)
        detail = {"answered": [], "not_applicable": [], "insufficient": [],
                  "missing": [], "multipliers": []}

        for p in silo.parameters:
            answer = inputs.answers.get(p.parameter_code)

            # A reused slot is the same decision as its definition. Reporting
            # it again would raise the same blocker twice and read as two
            # unanswered parameters where there is one.
            quiet = p.referenced_from is not None

            if p.is_multiplier:
                # A multiplier the REM applies only to some cases -- "review
                # cases only", "where exports exceed 40% of sales" -- is
                # answered not-applicable and contributes no factor. That is
                # not the same as leaving it blank: one is a decision, the
                # other is an omission, and only the first may pass.
                if (answer is not None
                        and answer.state is ParamState.NOT_APPLICABLE
                        and p.allow_not_applicable):
                    detail["not_applicable"].append(p.parameter_code)
                    continue
                if answer is None or answer.state is not ParamState.ANSWERED:
                    if not quiet:
                        blockers.append(Blocker(
                            "unanswered",
                            "%s: a multiplier has no neutral default, so it "
                            "has to be answered, or marked not applicable "
                            "where the model allows it" % p.parameter_code))
                    continue
                if answer.option_code not in p.option_codes:
                    blockers.append(Blocker(
                        "invalid_option",
                        "%s: option %r is not an active option"
                        % (p.parameter_code, answer.option_code)))
                    continue
                factor = p.option(answer.option_code).score
                multipliers.setdefault(p.multiplier_target, []).append(
                    (p.parameter_code, factor))
                detail["multipliers"].append(
                    "%s x%s -> %s" % (p.parameter_code, factor,
                                      p.multiplier_target))
                continue

            if answer is None:
                if not quiet:
                    detail["missing"].append(p.parameter_code)
                continue

            if answer.state is ParamState.ANSWERED:
                if answer.option_code not in p.option_codes:
                    blockers.append(Blocker(
                        "invalid_option",
                        "%s: option %r is not an active option"
                        % (p.parameter_code, answer.option_code)))
                    continue
                score = p.option(answer.option_code).score
                weighted += p.weight * score
                denom += p.weight
                answered_w += p.weight
                detail["answered"].append(p.parameter_code)

            elif answer.state is ParamState.NOT_APPLICABLE:
                detail["not_applicable"].append(p.parameter_code)
                if not p.allow_not_applicable or silo.na_treatment is NaTreatment.DISALLOWED:
                    blockers.append(Blocker(
                        "na_not_permitted",
                        "%s: not-applicable is not permitted here" % p.parameter_code))
                elif silo.na_treatment is NaTreatment.NEUTRAL_SCORE:
                    # Declared worst-case/neutral treatment is a rule, not a default.
                    weighted += p.weight * silo.na_neutral_score
                    denom += p.weight
                # PRO_RATA: excluded from both numerator and denominator.

            else:   # INSUFFICIENT_EVIDENCE -- no score, no default, ever.
                if not quiet:
                    detail["insufficient"].append(p.parameter_code)

        # step 1: data-sufficiency gate. Blocks publish, not compute.
        # A silo of nothing but multipliers has no weight to cover, so the gate
        # is not applicable rather than failed at 0%.
        coverage = (answered_w / total_w) if total_w else 0.0
        if total_w and coverage < silo.min_answered_weight_pct:
            blockers.append(Blocker(
                "insufficient_coverage",
                "silo %s: answered weight %.0f%% is below the required %.0f%%"
                % (silo.code, coverage * 100, silo.min_answered_weight_pct * 100)))
        for code in detail["insufficient"]:
            blockers.append(Blocker("insufficient_evidence", code))
        for code in detail["missing"]:
            blockers.append(Blocker("unanswered", code))

        score = (weighted / denom) if denom > 0 else None
        out[silo.code] = score
        steps.append(Step(2, "parameters_to_silo", None,
                          {"silo": silo.code, "coverage": round(coverage, 4),
                           **{k: v for k, v in detail.items() if v}},
                          None, None if score is None else round(score, 4)))
    return out, multipliers


# --------------------------------------------------------------------------
# step 3: silo -> group
# --------------------------------------------------------------------------
def _group_scores(config, silo_scores, steps, blockers) -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {}
    for group in (Group.FINANCIAL, Group.NON_FINANCIAL):
        num = 0.0
        den = 0.0
        members = []
        for silo in config.silos:
            if silo.group is not group:
                continue
            score = silo_scores.get(silo.code)
            if score is None:
                continue
            num += silo.weight * score
            den += silo.weight
            members.append(silo.code)
        score = (num / den) if den > 0 else None
        out[group.value] = score
        steps.append(Step(3, "silos_to_group", None,
                          {"group": group.value, "silos": members},
                          None, None if score is None else round(score, 4)))
    return out


# --------------------------------------------------------------------------
# step 4: group -> base score
# --------------------------------------------------------------------------
def _base_score(config, group_scores, steps) -> Optional[float]:
    fin = group_scores.get(Group.FINANCIAL.value)
    non = group_scores.get(Group.NON_FINANCIAL.value)
    pairs = []
    if fin is not None:
        pairs.append((config.financial_weight, fin))
    if non is not None:
        pairs.append((config.non_financial_weight, non))
    if not pairs:
        steps.append(Step(4, "groups_to_base_score", None, {}, None, None))
        return None
    den = sum(w for w, _ in pairs)
    score = sum(w * s for w, s in pairs) / den
    steps.append(Step(4, "groups_to_base_score", None,
                      {"financial": None if fin is None else round(fin, 4),
                       "non_financial": None if non is None else round(non, 4),
                       "renormalised": len(pairs) < 2},
                      None, round(score, 4)))
    return score


# --------------------------------------------------------------------------
# steps 3-4, tree path: silos -> nodes -> scorecards -> base score
# --------------------------------------------------------------------------
def _tree_base_score(config, inputs, silo_scores, multipliers, node_scores,
                     scorecard_scores, steps, blockers) -> Optional[float]:
    """Every applicable scorecard, then the base score chosen among them.

    A scorecard whose `when` is not TRUE does not apply and scores None -- it is
    not zero. A project scorecard on a borrower with no project would otherwise
    drag the rating down by existing.
    """
    for card in config.scorecards:
        if card.when:
            verdict = evaluate(card.when, inputs.rule_variables)
            if verdict is Tri.UNRESOLVED:
                blockers.append(Blocker(
                    "unresolved_scorecard",
                    "scorecard %s cannot be shown to apply or not apply: its "
                    "condition needs data that is missing. Leaving it out would "
                    "decide the question by omission." % card.code))
                scorecard_scores[card.code] = None
                continue
            if verdict is not Tri.TRUE:
                scorecard_scores[card.code] = None
                steps.append(Step(3, "scorecard_not_applicable", None,
                                  {"scorecard": card.code}, None, None))
                continue
        score = _node_score(config, card.root, silo_scores, multipliers,
                            scorecard_scores, node_scores, steps,
                            "%s" % card.code)
        score = _apply_multipliers(card.code, score, multipliers, steps)
        scorecard_scores[card.code] = score
        steps.append(Step(3, "scorecard", None, {"scorecard": card.code},
                          None, None if score is None else round(score, 4)))

    return _select_primary(config, scorecard_scores, steps, blockers)


def _node_score(config, node: Node, silo_scores, multipliers,
                scorecard_scores, node_scores, steps, path) -> Optional[float]:
    key = node.key or node.silo or node.scorecard or path
    if node.silo:
        score = silo_scores.get(node.silo)
    elif node.scorecard:
        # A scorecard used as a leaf must already be computed: the loader
        # orders them so a reference points backwards.
        score = scorecard_scores.get(node.scorecard)
    else:
        num = 0.0
        den = 0.0
        for i, child in enumerate(node.children):
            child_score = _node_score(config, child, silo_scores, multipliers,
                                      scorecard_scores, node_scores, steps,
                                      "%s/%d" % (path, i))
            if child_score is None:
                continue
            num += child.weight * child_score
            den += child.weight
        # PRO RATA over the children that resolved, which is what
        # "future_financials_unavailable: redistribute pro rata" asks for.
        score = (num / den) if den > 0 else None

    score = _apply_multipliers(key, score, multipliers, steps)
    node_scores[key] = score
    return score


def _apply_multipliers(key, score, multipliers, steps) -> Optional[float]:
    """Compose every multiplier aimed at this node, in a fixed order.

    Sorted by parameter code, not by config order: multiplication is
    commutative but floating point is not associative, and a replayed rating
    that differs in the last decimal is a replay failure.
    """
    factors = sorted(multipliers.get(key) or ())
    if score is None or not factors:
        return score
    out = score
    for code, factor in factors:
        before = out
        out = out * factor
        steps.append(Step(4, "multiplier", code,
                          {"target": key, "factor": factor},
                          round(before, 4), round(out, 4)))
    return out


def _select_primary(config, scorecard_scores, steps, blockers) -> Optional[float]:
    """The base score, chosen among the scorecards that applied.

    `first_applicable` is a precedence list. `min` is the conservative reading
    of "the overall rating is the lower of the two", and it is stated in config
    rather than assumed here, because which one a methodology means is a
    methodology decision.
    """
    spec = config.primary or {}
    codes = list(spec.get("of") or [c.code for c in config.scorecards])
    how = spec.get("select") or "first_applicable"
    live = [(c, scorecard_scores.get(c)) for c in codes
            if scorecard_scores.get(c) is not None]

    if not live:
        steps.append(Step(4, "scorecards_to_base_score", None,
                          {"select": how, "of": codes, "applied": []},
                          None, None))
        return None

    if how == "first_applicable":
        chosen, score = live[0]
    elif how == "min":
        chosen, score = min(live, key=lambda pair: pair[1])
    elif how == "max":
        chosen, score = max(live, key=lambda pair: pair[1])
    else:
        blockers.append(Blocker(
            "unknown_selection",
            "the model selects its base score by %r, which this engine does "
            "not implement" % how))
        return None

    steps.append(Step(4, "scorecards_to_base_score", None,
                      {"select": how, "of": codes,
                       "applied": [c for c, _ in live], "chosen": chosen},
                      None, round(score, 4)))
    return score


# --------------------------------------------------------------------------
# step 6: knockouts
# --------------------------------------------------------------------------
def _knockouts(config, inputs, grade, steps, blockers) -> str:
    for rule in _rules_of(config, RuleType.KNOCKOUT):
        verdict = evaluate(rule.when, inputs.rule_variables)
        if verdict is Tri.UNRESOLVED:
            # Never fail open. A knockout that silently does not fire would let
            # missing data produce the most favourable possible outcome.
            blockers.append(Blocker(
                "unresolved_rule",
                "knockout %s cannot be evaluated: operand missing" % rule.id))
            steps.append(Step(6, "knockout_unresolved", rule.id,
                              dict(rule.when), grade, grade))
            continue
        if verdict is Tri.TRUE:
            forced = rule.action["force_grade"]
            steps.append(Step(6, "knockout", rule.id, dict(rule.when), grade, forced))
            grade = forced
    return grade


# --------------------------------------------------------------------------
# step 7: caps -- a cap can only worsen
# --------------------------------------------------------------------------
def _caps(config, inputs, grade, steps, blockers) -> str:
    for rule in _rules_of(config, RuleType.CAP):
        verdict = evaluate(rule.when, inputs.rule_variables)
        if verdict is Tri.UNRESOLVED:
            blockers.append(Blocker(
                "unresolved_rule",
                "cap %s cannot be evaluated: operand missing" % rule.id))
            steps.append(Step(7, "cap_unresolved", rule.id, dict(rule.when), grade, grade))
            continue
        if verdict is not Tri.TRUE:
            continue
        # A cap names a grade, or a CATEGORY -- "no better than
        # sub-investment" is how the REM states it, and naming the grade at the
        # top of that band would have to be restated every time the scale moves.
        if "max_grade" in rule.action:
            cap = rule.action["max_grade"]
        else:
            category = rule.action["max_category"]
            cap = config.worst_of_category(category)
            if cap is None:
                blockers.append(Blocker(
                    "unknown_category",
                    "cap %s limits to category %r, which no grade in the scale "
                    "carries" % (rule.id, category)))
                continue
        after = grade if config.grade_index(grade) >= config.grade_index(cap) else cap
        steps.append(Step(7, "cap", rule.id, dict(rule.when), grade, after))
        grade = after
    return grade


# --------------------------------------------------------------------------
# step 8: notching
# --------------------------------------------------------------------------
def _notching(config, inputs, grade, steps, blockers) -> str:
    for rule in _rules_of(config, RuleType.NOTCH):
        verdict = evaluate(rule.when, inputs.rule_variables)
        if verdict is Tri.UNRESOLVED:
            steps.append(Step(8, "notch_unresolved", rule.id, dict(rule.when), grade, grade))
            continue
        if verdict is not Tri.TRUE:
            continue
        notches = int(rule.action["notches"])
        after = config.shift(grade, notches)
        steps.append(Step(8, "notch", rule.id,
                          {**dict(rule.when), "notches": notches}, grade, after))
        grade = after
    return grade


# --------------------------------------------------------------------------
# step 9: override -- bounded, reason-coded, four-eyes
# --------------------------------------------------------------------------
def _override(config, inputs, grade, steps, blockers) -> str:
    ov = inputs.override
    if ov is None:
        return grade
    policy = config.override_policy
    if ov.notches > policy.max_notches_up or -ov.notches > policy.max_notches_down:
        blockers.append(Blocker(
            "override_out_of_bounds",
            "override of %+d notches exceeds policy (+%d/-%d)"
            % (ov.notches, policy.max_notches_up, policy.max_notches_down)))
        return grade
    if policy.reason_codes and ov.reason_code not in policy.reason_codes:
        blockers.append(Blocker("override_reason_invalid", ov.reason_code))
        return grade
    if not ov.approved_by or ov.approved_by == ov.requested_by:
        blockers.append(Blocker(
            "override_not_four_eyes",
            "override approver must differ from requester"))
        return grade
    after = config.shift(grade, ov.notches)
    steps.append(Step(9, "override", None,
                      {"notches": ov.notches, "reason_code": ov.reason_code,
                       "requested_by": ov.requested_by, "approved_by": ov.approved_by},
                      grade, after))
    return after


def _rules_of(config, rule_type):
    return sorted((r for r in config.rule_pipeline if r.type is rule_type),
                  key=lambda r: (r.precedence, r.id))
