"""Config validation and freezing.

Publishing is where wrong weights and ambiguous cap precedence get caught. Both
are silent-wrong-answer generators: nothing downstream notices, the rating is
just wrong. So validate() rejects rather than repairs -- it never auto-normalises
a weight set, because a weight set that does not sum to 1.0 means the author
believes something untrue about their own model.
"""
import hashlib
import json
from dataclasses import replace
from typing import Any, Dict, List, Mapping, Optional, Sequence

from rating_engine.conditions import OPS, variables_used
from rating_engine.models import (
    AnswerOption, Band, FrozenConfig, Grade, Group, Measurement, NaTreatment,
    Node, OverridePolicy, ParamKind, Parameter, Rule, RuleType, Scorecard,
    Silo, SubParameter,
)

TOLERANCE = 1e-9

# ── what a config may contain ────────────────────────────────────────────────
# Every key the freezer or a downstream consumer actually reads, level by level.
# An unknown key is REPORTED rather than ignored: a hand-authored model that
# wrote `lookback_months` for `lookback_period_months` would otherwise validate
# cleanly and then run with the default lookback, and nothing downstream would
# notice. Keys beginning with "_" are exempt, by convention, so an author can
# leave notes in the file.
TOP_KEYS = {
    "model_code", "version", "entity_types", "coa_version", "rating_scale",
    "aggregation", "silos", "rule_pipeline", "coherence_rules",
    "override_policy", "prompt_policy",
    # the tree path
    "scorecards", "primary", "score_bound", "score_max",
    # Why some silos are hidden. Recorded so an omission is explained rather
    # than just visible.
    "hidden_note",
}
SILO_KEYS = {
    "code", "name", "group", "weight", "parameters", "na_treatment",
    "na_neutral_score", "min_answered_weight_pct", "parameter_refs",
    "hidden",
}
PARAM_KEYS = {
    "parameter_code", "parameter_name", "parameter_type", "weight", "mandatory",
    "allow_not_applicable", "answer_options", "formula", "formula_version",
    "required_accounts", "basis", "bands", "parameter_definition",
    "rating_guidance", "evidence", "review",
    "objective_sub_parameters", "multiplier_target", "measurement",
}
MEASUREMENT_KEYS = {"formula", "inputs", "period"}
OPTION_KEYS = {"code", "description", "score"}
BAND_KEYS = {"max_exclusive", "max_inclusive", "option_code"}
EVIDENCE_KEYS = {
    "allowed_sources", "preferred_sources", "min_source_tier",
    "lookback_period_months", "minimum_evidence_items", "web_search_enabled",
    "require_identity_corroboration",
    # Which query intents this parameter's web search runs. Declared here
    # rather than in a table in research/queries.py, so adding a model is not a
    # code change -- which is exactly how the SME model ended up with
    # web_search_enabled meaning nothing.
    "search_intents",
}
REVIEW_KEYS = {"human_review_required", "escalate_if_option_in",
               "self_consistency_samples"}
AGGREGATION_KEYS = {"financial_weight", "non_financial_weight"}
GRADE_KEYS = {"grade", "min_score", "pd", "category"}
SUB_PARAM_KEYS = {"code", "name", "weight", "measurement"}
NODE_KEYS = {"key", "weight", "silo", "scorecard", "children"}
SCORECARD_KEYS = {"code", "root", "when", "note"}
PRIMARY_KEYS = {"select", "of"}
REF_KEYS = {"code", "weight"}
SELECTIONS = ("first_applicable", "min", "max")
SCORE_BOUNDS = ("inclusive", "exclusive")
OVERRIDE_KEYS = {"max_notches_up", "max_notches_down", "reason_codes",
                 "approver_role"}
RULE_KEYS = {"id", "type", "when", "action", "precedence", "note"}
# Spellings a REM-derived config is likely to use, and the engine's name for
# the same thing. Named rather than silently accepted: two ways to say one
# thing is how a config comes to mean something its author did not intend.
PARAM_TYPE_ALIASES = {"qualitative": "ai_qualitative", "numeric": "numeric_derived"}

# Fields a config may sensibly declare that this engine has no concept of. Named
# individually so the refusal can say what is missing rather than just "unknown
# key" -- an author who weighted four sub-parameters believes they will be
# scored, and silence would let them believe it.
UNIMPLEMENTED = {
    "sub_parameter_na_treatment":
        "sub-parameters are prompt scaffolding and carry no score here, so "
        "there is no aggregation for an NA treatment to apply to. Say it in "
        "the prompt policy instead",
    "sub_parameter_scoring_rule":
        "sub-parameters are not scored by this engine -- the parameter's own "
        "option is what is scored. The rule belongs in rating_guidance, where "
        "the model reads it",
    "rem_weight":
        "the weight the engine uses is `weight`. Two weights on one parameter "
        "is a question about which one is real",
    "is_multiplier":
        "a multiplier has to say WHAT it multiplies: set multiplier_target to "
        "a node key or scorecard code",
    "optional":
        "the engine's field is `allow_not_applicable`, and it means the same "
        "thing: a parameter that may be answered \"not applicable\". "
        "`mandatory` is its mirror and is checked against it",
}

# The consolidation bases financials understands. Duplicated as literals rather
# than imported: config must not depend on financials, and the boundary test
# enforces that.
BASES = ("consolidated", "standalone")


class ConfigError(Exception):
    """Raised with every problem found, not just the first."""

    def __init__(self, problems: List[str]):
        self.problems = problems
        super().__init__("config invalid:\n  - " + "\n  - ".join(problems))


def config_hash(raw: Mapping[str, Any]) -> str:
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def validate(raw: Mapping[str, Any], canonical_accounts=None,
             known_formulas=None) -> List[str]:
    """Every problem with a config, reported at once and never repaired.

    `canonical_accounts` and `known_formulas` are INJECTED rather than imported:
    both belong to financials, and config must not depend on it. Omitting either
    skips only its own check, so a caller with no access to them still gets
    everything else.
    """
    # The shape gate runs first and short-circuits. Without it, a rating_scale
    # authored as a list instead of {"grades": [...]} raised AttributeError from
    # inside the validator -- so the one tool an author uses to find their
    # mistakes crashed on the first one.
    problems = _validate_shapes(raw)
    if problems:
        return problems

    silos = raw.get("silos") or []
    if not silos:
        problems.append("no silos defined")

    # ---- rule 1: weights ------------------------------------------------
    for silo in silos:
        params = list(silo.get("parameters") or [])
        refs = list(silo.get("parameter_refs") or [])
        if not params and not refs:
            problems.append("silo %s has no parameters" % silo.get("code"))
            continue
        # Multipliers carry no weight in the average -- they multiply a node
        # instead -- so they are excluded from the sum that must reach 1.0.
        scoring = [p for p in params if not p.get("multiplier_target")]
        total = (sum(float(p.get("weight", 0)) for p in scoring)
                 + sum(float(r.get("weight", 0)) for r in refs
                       if isinstance(r, Mapping)))
        if not scoring and not refs:
            continue        # a silo of nothing but multipliers
        if abs(total - 1.0) > 1e-6:
            problems.append(
                "silo %s: parameter weights sum to %.6f, must be 1.0 "
                "(multipliers excluded, references included)"
                % (silo.get("code"), total))

    # The GROUP path's weight rules. On the tree path a silo's weight is set by
    # the node that includes it, and the same silo may be included more than
    # once at different weights, so summing by group would be meaningless.
    if raw.get("scorecards"):
        problems.extend(_tree_weights(raw))
        problems.extend(_hidden_consistency(raw))
    else:
        for group in ("financial", "non_financial"):
            members = [s for s in silos if s.get("group") == group]
            if not members:
                continue
            total = sum(float(s.get("weight", 0)) for s in members)
            if abs(total - 1.0) > 1e-6:
                problems.append(
                    "%s silo weights sum to %.6f, must be 1.0" % (group, total))

        agg = raw.get("aggregation") or {}
        gw = (float(agg.get("financial_weight", 0))
              + float(agg.get("non_financial_weight", 0)))
        if abs(gw - 1.0) > 1e-6:
            problems.append(
                "financial + non_financial weight = %.6f, must be 1.0" % gw)

    # ---- rule 2: cap precedence ----------------------------------------
    caps = [r for r in (raw.get("rule_pipeline") or []) if r.get("type") == "cap"]
    seen: Dict[int, str] = {}
    for cap in caps:
        prec = cap.get("precedence")
        if prec is None:
            problems.append(
                "cap %s has no declared precedence; two caps that can fire "
                "together must be ordered" % cap.get("id"))
            continue
        if prec in seen and seen[prec] != cap.get("id"):
            problems.append(
                "caps %s and %s share precedence %d -- ambiguous ordering"
                % (seen[prec], cap.get("id"), prec))
        seen[prec] = cap.get("id")

    # ---- rule 3: numeric coverage and closed enums ----------------------
    scale_grades = {g["grade"] for g in (raw.get("rating_scale") or {}).get("grades", [])}
    known_vars = set()
    for silo in silos:
        for p in silo.get("parameters") or []:
            code = p.get("parameter_code")
            options = {o["code"] for o in (p.get("answer_options") or [])}
            if not options:
                problems.append("%s has no answer options" % code)
            bands = p.get("bands") or []
            if p.get("parameter_type") == "numeric_derived":
                if not bands:
                    problems.append("%s is numeric_derived but declares no bands" % code)
                if not p.get("formula"):
                    problems.append("%s is numeric_derived but declares no formula" % code)
                for b in bands:
                    if b["option_code"] not in options:
                        problems.append(
                            "%s: band option %r is not an active option of this "
                            "parameter" % (code, b["option_code"]))
                # A band's upper bound is in ONE of two keys: max_exclusive
                # for a "< x" threshold, max_inclusive for "<= x". Reading only
                # the first reported every inclusive band as having no
                # threshold -- three false errors per parameter -- so the whole
                # block below works on the resolved bound.
                tops = [b.get("max_exclusive") if b.get("max_exclusive") is not None
                        else b.get("max_inclusive") for b in bands]
                if tops and tops[-1] is not None:
                    problems.append("%s: bands are not exhaustive (last band must be open)" % code)
                # Every band but the last needs a THRESHOLD. Without one the
                # lookup is `max_exclusive is None or value < ...`, so the first
                # band matches everything: a config whose bands carried only
                # option codes scored a borrower at 99x leverage as the best
                # option, and validation passed. The most dangerous config this
                # validator can accept is one that always answers A.
                for position, top in enumerate(tops[:-1]):
                    if top is None:
                        problems.append(
                            "%s: band %d (option %s) has no upper bound "
                            "(max_exclusive or max_inclusive), so it "
                            "would match every value and no later band could "
                            "ever be reached. Only the LAST band is open."
                            % (code, position + 1,
                               bands[position].get("option_code")))
                finite = [t for t in tops if t is not None]
                for top in finite:
                    if not isinstance(top, (int, float)) or isinstance(top, bool):
                        problems.append(
                            "%s: band bound %r is not a number -- a band is a "
                            "numeric threshold, not a description of one"
                            % (code, top))
                finite = [t for t in finite if isinstance(t, (int, float))
                          and not isinstance(t, bool)]
                if finite != sorted(finite):
                    problems.append("%s: bands are not in ascending order" % code)
                if len(set(finite)) != len(finite):
                    problems.append("%s: bands overlap" % code)
                if known_formulas is not None:
                    formula = p.get("formula")
                    if formula and formula not in known_formulas:
                        problems.append(
                            "%s: formula %r is not implemented. Available: %s"
                            % (code, formula,
                               ", ".join(sorted(known_formulas))))
                if not (p.get("required_accounts") or ()):
                    problems.append(
                        "%s is numeric_derived but requires no accounts. The "
                        "ingest gates use that list to insist the figures are "
                        "present, so an empty one means the parameter can never "
                        "resolve." % code)
                if p.get("basis") is not None and p["basis"] not in BASES:
                    problems.append("%s: basis %r is not one of %s"
                                    % (code, p["basis"], ", ".join(BASES)))
                if canonical_accounts is not None:
                    for acct in p.get("required_accounts") or []:
                        if acct not in canonical_accounts:
                            problems.append(
                                "%s: required account %r is not in the canonical "
                                "account list" % (code, acct))
            elif bands:
                problems.append("%s declares bands but is not numeric_derived" % code)
            known_vars.add(code)

    # rule variables must resolve to something the engine will be given
    for r in raw.get("rule_pipeline") or []:
        when = r.get("when") or {}
        try:
            used = variables_used(when)
        except (KeyError, TypeError):
            problems.append("rule %s has a malformed condition" % r.get("id"))
            continue
        for node_op in _ops_used(when):
            if node_op not in OPS:
                problems.append("rule %s uses unknown operator %r" % (r.get("id"), node_op))
        action = r.get("action") or {}
        for key in ("force_grade", "max_grade"):
            if key in action and action[key] not in scale_grades:
                problems.append(
                    "rule %s: %s %r is not in the rating scale"
                    % (r.get("id"), key, action[key]))

    # ---- rule 4: coherence rules ---------------------------------------
    # These are methodology statements ("a qualified audit opinion is incompatible
    # with clean governance"), so a typo in one silently stops it firing. Validated
    # here rather than discovered when it fails to catch something.
    options_by_param = {}
    for silo in silos:
        for p in silo.get("parameters") or []:
            options_by_param[p.get("parameter_code")] = {
                o["code"] for o in (p.get("answer_options") or [])}
    seen_ids = set()
    for rule in raw.get("coherence_rules") or []:
        rule_id = rule.get("id")
        if not rule_id:
            problems.append("a coherence rule has no id")
            continue
        if rule_id in seen_ids:
            problems.append("coherence rule id %s is used twice" % rule_id)
        seen_ids.add(rule_id)
        if rule.get("severity") not in ("high", "medium", "low"):
            problems.append("coherence rule %s has severity %r, not high/medium/low"
                            % (rule_id, rule.get("severity")))
        if not (rule.get("message") or "").strip():
            problems.append("coherence rule %s has no message; a finding with no "
                            "explanation is not actionable" % rule_id)
        when = rule.get("when") or {}
        try:
            variables_used(when)
        except (KeyError, TypeError):
            problems.append("coherence rule %s has a malformed condition" % rule_id)
        for op in _ops_used(when):
            if op not in OPS:
                problems.append("coherence rule %s uses unknown operator %r"
                                % (rule_id, op))
        requires = rule.get("requires")
        if not requires:
            # A MODEL-LEVEL guardrail constrains no parameter: it compares
            # computed silo or scorecard grades. Its condition is the rule, so
            # an empty condition is the only way it can never fire.
            if not (rule.get("when") or {}):
                problems.append(
                    "coherence rule %s has neither a `requires` nor a `when`, "
                    "so nothing could ever make it fire" % rule_id)
            continue
        code = requires.get("parameter")
        if code not in options_by_param:
            problems.append("coherence rule %s requires parameter %r, which this "
                            "model does not have" % (rule_id, code))
            continue
        if not (requires.get("option_in") or requires.get("option_not_in")):
            problems.append("coherence rule %s constrains no option; it can never "
                            "be breached" % rule_id)
        for key in ("option_in", "option_not_in"):
            for option in requires.get(key) or ():
                if option not in options_by_param[code]:
                    problems.append(
                        "coherence rule %s references option %r, which is not an "
                        "active option of %s" % (rule_id, option, code))

    # ---- rating scale ---------------------------------------------------
    grades = (raw.get("rating_scale") or {}).get("grades") or []
    if not grades:
        problems.append("rating scale has no grades")
    mins = [g["min_score"] for g in grades]
    if mins != sorted(mins, reverse=True):
        problems.append("rating scale grades must be ordered best first (descending min_score)")

    # ---- silo NA treatment ---------------------------------------------
    for silo in silos:
        if silo.get("na_treatment") == "neutral_score" and silo.get("na_neutral_score") is None:
            problems.append(
                "silo %s: na_treatment is neutral_score but na_neutral_score is not set"
                % silo.get("code"))

    # ---- rule 7: multiplier targets and parameter references ------------
    node_keys = _node_keys(raw)
    defined = {p.get("parameter_code")
               for s in silos for p in (s.get("parameters") or ())}
    for silo in silos:
        for param in silo.get("parameters") or ():
            target = param.get("multiplier_target")
            if target is None:
                continue
            if not raw.get("scorecards"):
                problems.append(
                    "%s is a multiplier, but this model declares no scorecards, "
                    "so there is no node for it to multiply."
                    % param.get("parameter_code"))
            elif target not in node_keys:
                problems.append(
                    "%s multiplies %r, which is neither a node key nor a "
                    "scorecard code. Addressable: %s"
                    % (param.get("parameter_code"), target,
                       ", ".join(sorted(k for k in node_keys if k))))
            if param.get("weight"):
                problems.append(
                    "%s is a multiplier and also carries weight %s. A "
                    "multiplier contributes no weighted score, so the weight "
                    "would be silently ignored."
                    % (param.get("parameter_code"), param.get("weight")))
        for i, ref in enumerate(silo.get("parameter_refs") or ()):
            where = "silo %s: parameter_refs[%d]" % (silo.get("code"), i)
            if not isinstance(ref, Mapping):
                problems.append("%s must be an object" % where)
                continue
            problems.extend(_unknown(ref, REF_KEYS, where))
            if ref.get("code") not in defined:
                problems.append(
                    "%s references %r, which no silo defines."
                    % (where, ref.get("code")))
            if ref.get("weight") is None:
                problems.append(
                    "%s has no weight. A reused parameter carries the weight "
                    "of the silo that borrows it, not the one it was defined "
                    "in." % where)
            if ref.get("code") in {p.get("parameter_code")
                                   for p in (silo.get("parameters") or ())}:
                problems.append(
                    "%s references %r, which this same silo also defines."
                    % (where, ref.get("code")))

    # ---- rule 6: closed enums and field ranges --------------------------
    problems.extend(_validate_domains(raw))

    # ---- rule 5: the tier-2 prompt policy -------------------------------
    problems.extend(_validate_prompt_policy(raw))
    return problems


def _validate_domains(raw: Mapping[str, Any]) -> List[str]:
    """Every field with a closed set of values, or a bounded range.

    WHY THIS IS HERE. validate() is the publish-time gate, and freeze() is what
    the engine actually runs on. A value validate() let through and freeze()
    rejected surfaced as a raw ValueError from the enum constructor -- 'renormalise
    is not a valid NaTreatment', with no file, no silo and no list of what would
    have been valid. Authoring a second model is exactly when a typo in one of
    these happens, so it is caught here with the rest.
    """
    problems = []

    def check(value, enum, where):
        allowed = [m.value for m in enum]
        if value not in allowed:
            problems.append("%s: %r is not one of %s"
                            % (where, value, ", ".join(allowed)))

    for silo in raw.get("silos") or ():
        code = silo.get("code")
        check(silo.get("group"), Group, "silo %s: group" % code)
        check(silo.get("na_treatment", "pro_rata"), NaTreatment,
              "silo %s: na_treatment" % code)
        for param in silo.get("parameters") or ():
            check(param.get("parameter_type", "ai_qualitative"), ParamKind,
                  "%s: parameter_type" % param.get("parameter_code"))

    for rule in raw.get("rule_pipeline") or ():
        check(rule.get("type"), RuleType, "rule %s: type" % rule.get("id"))

    # min_answered_weight_pct is a FRACTION despite the name -- the engine
    # multiplies it by 100 to report coverage. Authoring 60 for "60%" produced
    # "answered weight 100% is below the required 6000%", which reads as a bug
    # in the engine rather than a typo in the config.
    for silo in raw.get("silos") or ():
        floor = silo.get("min_answered_weight_pct")
        if floor is None:
            continue
        try:
            floor = float(floor)
        except (TypeError, ValueError):
            problems.append("silo %s: min_answered_weight_pct %r is not a number"
                            % (silo.get("code"), floor))
            continue
        if not 0.0 <= floor <= 1.0:
            problems.append(
                "silo %s: min_answered_weight_pct is %s, but it is a fraction "
                "between 0 and 1, not a percentage -- write 0.6 for 60%%"
                % (silo.get("code"), floor))
    return problems



def _unknown(node: Mapping[str, Any], allowed, where: str) -> List[str]:
    """Keys this engine does not read. Underscore-prefixed keys are comments."""
    problems = []
    for key in node:
        if str(key).startswith("_") or key in allowed:
            continue
        if key in UNIMPLEMENTED:
            problems.append("%s: %s is not supported -- %s"
                            % (where, key, UNIMPLEMENTED[key]))
        else:
            problems.append(
                "%s: unknown key %r. This engine reads %s -- check the spelling "
                "rather than assuming it is ignored."
                % (where, key, ", ".join(sorted(allowed))))
    return problems


def _validate_shapes(raw: Mapping[str, Any]) -> List[str]:
    """That each section is the TYPE the rest of the validator assumes.

    Separate and first, because every later rule indexes into these. A wrong
    type here is an author who built the file from a different schema, and the
    most useful thing to say is which section and what shape it should be.
    """
    problems: List[str] = []
    if not isinstance(raw, Mapping):
        return ["the config must be a JSON object"]

    problems.extend(_unknown(raw, TOP_KEYS, "config"))

    for key in ("model_code", "version"):
        if raw.get(key) in (None, ""):
            problems.append("config: %s is required" % key)

    def wrong(key, value, want, shape):
        if not isinstance(value, want):
            problems.append("config: %s must be %s" % (key, shape))
            return True
        return False

    scale = raw.get("rating_scale")
    if scale is None:
        problems.append("config: rating_scale is required")
    elif not wrong("rating_scale", scale, Mapping,
                   'an object with a "grades" list, not a bare list'):
        grades = scale.get("grades")
        if not isinstance(grades, list) or not grades:
            problems.append("config: rating_scale.grades must be a non-empty list")
        else:
            for i, grade in enumerate(grades):
                if not isinstance(grade, Mapping):
                    problems.append("rating_scale.grades[%d] must be an object" % i)
                    continue
                problems.extend(_unknown(grade, GRADE_KEYS,
                                         "rating_scale grade %s"
                                         % grade.get("grade", i)))
                for field in ("grade", "min_score"):
                    if grade.get(field) is None:
                        problems.append("rating_scale grade %s: %s is required"
                                        % (grade.get("grade", i), field))
            # pd is OPTIONAL. A methodology that does not publish one gets a
            # null pd reported rather than a number somebody invented. What is
            # NOT allowed is some grades having one and others not: that reads
            # as an oversight, and a half-populated pd column is worse than an
            # empty one because it looks authoritative.
            with_pd = [g for g in grades if isinstance(g, Mapping)
                       and g.get("pd") is not None]
            if with_pd and len(with_pd) != len([g for g in grades
                                                if isinstance(g, Mapping)]):
                problems.append(
                    "rating_scale: %d of %d grades carry a pd. Either every "
                    "grade has one or none does -- a partly filled column "
                    "reads as authoritative and is not."
                    % (len(with_pd), len(grades)))

    agg = raw.get("aggregation")
    if agg is None:
        problems.append("config: aggregation is required")
    elif not wrong("aggregation", agg, Mapping, "an object"):
        problems.extend(_unknown(agg, AGGREGATION_KEYS, "aggregation"))

    override = raw.get("override_policy")
    if override is not None and not wrong("override_policy", override, Mapping,
                                          "an object"):
        problems.extend(_unknown(override, OVERRIDE_KEYS, "override_policy"))
        if not any(k in override for k in
                   ("max_notches_up", "max_notches_down")):
            problems.append(
                "override_policy declares neither max_notches_up nor "
                "max_notches_down, so both default to 0 and every override "
                "would be refused. State the bounds even if they are 0.")

    silos = raw.get("silos")
    if silos is None:
        problems.append("config: silos is required")
        return problems
    if wrong("silos", silos, list, "a list"):
        return problems

    for i, silo in enumerate(silos):
        if not isinstance(silo, Mapping):
            problems.append("silos[%d] must be an object" % i)
            continue
        code = silo.get("code", i)
        problems.extend(_unknown(silo, SILO_KEYS, "silo %s" % code))
        params = silo.get("parameters")
        if not isinstance(params, list):
            problems.append("silo %s: parameters must be a list" % code)
            continue
        for j, param in enumerate(params):
            if not isinstance(param, Mapping):
                problems.append("silo %s: parameters[%d] must be an object"
                                % (code, j))
                continue
            problems.extend(_param_shape(param, j))

    for i, rule in enumerate(raw.get("rule_pipeline") or ()):
        if not isinstance(rule, Mapping):
            problems.append("rule_pipeline[%d] must be an object" % i)
            continue
        problems.extend(_unknown(rule, RULE_KEYS, "rule %s" % rule.get("id", i)))

    problems.extend(_tree_shape(raw))
    return problems


def _tree_shape(raw: Mapping[str, Any]) -> List[str]:
    """The scorecard tree, if this model declares one."""
    problems = []
    bound = raw.get("score_bound", "inclusive")
    if bound not in SCORE_BOUNDS:
        problems.append("config: score_bound %r is not one of %s"
                        % (bound, ", ".join(SCORE_BOUNDS)))

    cards = raw.get("scorecards")
    if cards is None:
        if raw.get("primary"):
            problems.append(
                "config: primary selects among scorecards, but none are "
                "declared")
        return problems
    if not isinstance(cards, list) or not cards:
        problems.append("config: scorecards must be a non-empty list")
        return problems

    seen = set()
    for i, card in enumerate(cards):
        if not isinstance(card, Mapping):
            problems.append("scorecards[%d] must be an object" % i)
            continue
        code = card.get("code")
        where = "scorecard %s" % (code or i)
        problems.extend(_unknown(card, SCORECARD_KEYS, where))
        if not code:
            problems.append("scorecards[%d] has no code" % i)
        elif code in seen:
            problems.append("scorecard code %s is used twice" % code)
        seen.add(code)
        root = card.get("root")
        if not isinstance(root, Mapping):
            problems.append("%s: root must be an object" % where)
            continue
        problems.extend(_node_shape(root, where, top=True))

    primary = raw.get("primary")
    if primary is not None:
        if not isinstance(primary, Mapping):
            problems.append("config: primary must be an object")
        else:
            problems.extend(_unknown(primary, PRIMARY_KEYS, "primary"))
            how = primary.get("select")
            if how is not None and how not in SELECTIONS:
                problems.append("primary: select %r is not one of %s"
                                % (how, ", ".join(SELECTIONS)))
            for code in primary.get("of") or ():
                if code not in seen:
                    problems.append("primary: %r is not a declared scorecard"
                                    % code)
    return problems


def _node_keys(raw: Mapping[str, Any]):
    """Every addressable node key and scorecard code, for multiplier targets."""
    keys = set()

    def walk(node, path):
        key = (node.get("key") or node.get("silo") or node.get("scorecard")
               or path)
        keys.add(key)
        for i, child in enumerate(node.get("children") or ()):
            if isinstance(child, Mapping):
                walk(child, "%s/%d" % (path, i))

    for card in raw.get("scorecards") or ():
        if not isinstance(card, Mapping):
            continue
        keys.add(card.get("code"))
        root = card.get("root")
        if isinstance(root, Mapping):
            walk(root, card.get("code") or "")
    return keys


def _tree_weights(raw: Mapping[str, Any]) -> List[str]:
    """Each parent node's children must sum to 1.0, and every leaf must
    resolve. A leaf naming a scorecard must name one declared EARLIER, so a
    blend cannot depend on itself."""
    problems = []
    silo_codes = {s.get("code") for s in raw.get("silos") or ()}
    declared = []

    def walk(node, where):
        kids = [k for k in (node.get("children") or ())
                if isinstance(k, Mapping)]
        if kids:
            total = sum(float(k.get("weight", 0) or 0) for k in kids)
            if abs(total - 1.0) > 1e-6:
                problems.append(
                    "%s: child weights sum to %.6f, must be 1.0"
                    % (where, total))
            for i, child in enumerate(kids):
                walk(child, "%s/%s" % (where, child.get("key")
                                       or child.get("silo")
                                       or child.get("scorecard") or i))
            return
        if node.get("silo") and node["silo"] not in silo_codes:
            problems.append("%s: silo %r is not defined by this model"
                            % (where, node["silo"]))
        if node.get("scorecard") and node["scorecard"] not in declared:
            problems.append(
                "%s: scorecard %r is used as a leaf before it is declared. A "
                "blend has to read scorecards computed before it, or it would "
                "depend on itself." % (where, node["scorecard"]))

    for card in raw.get("scorecards") or ():
        if not isinstance(card, Mapping):
            continue
        root = card.get("root")
        if isinstance(root, Mapping):
            walk(root, "scorecard %s" % card.get("code"))
        declared.append(card.get("code"))

    # Every PARAMETER must contribute something, or it is asked of an analyst
    # and then thrown away. Checked per parameter rather than per silo, because
    # a silo can be absent from every scorecard and still contribute: its
    # parameters may be REUSED by a silo that is in one, which is exactly how
    # the post-project view reads the company's industry and management risk.
    reached = set()

    def collect(node):
        if node.get("silo"):
            reached.add(node["silo"])
        for child in node.get("children") or ():
            if isinstance(child, Mapping):
                collect(child)

    for card in raw.get("scorecards") or ():
        root = card.get("root") if isinstance(card, Mapping) else None
        if isinstance(root, Mapping):
            collect(root)

    borrowed = {ref.get("code")
                for silo in raw.get("silos") or ()
                if silo.get("code") in reached
                for ref in silo.get("parameter_refs") or ()
                if isinstance(ref, Mapping)}

    for silo in raw.get("silos") or ():
        code = silo.get("code")
        if silo.get("hidden"):
            # Contributing nothing is what hiding MEANS. Complaining here would
            # make the flag unusable, and _hidden_consistency checks the thing
            # that actually matters: that the tree still adds up without it.
            continue
        for param in silo.get("parameters") or ():
            param_code = param.get("parameter_code")
            if param.get("multiplier_target"):
                continue          # its target is checked separately
            if code in reached or param_code in borrowed:
                continue
            problems.append(
                "%s is in silo %s, which is in no scorecard, and no scorecard "
                "borrows it either -- so it would be asked of an analyst and "
                "contribute nothing." % (param_code, code))
    return problems


def _hidden_consistency(raw: Mapping[str, Any]) -> List[str]:
    """What a `hidden` silo may and may not leave behind.

    Hiding is a display-and-scope decision, so it must not quietly become a
    METHODOLOGY change. The rule that enforces that: a parent node loses all
    of its children or none of them. Losing some would leave the survivors
    summing to less than 1, and the only ways out are to renormalise -- which
    silently rescales every remaining silo's influence -- or to score a node
    that no longer adds up. Both are worse than a refusal.
    """
    problems: List[str] = []
    silos = [s for s in raw.get("silos") or () if isinstance(s, Mapping)]
    hidden = {s.get("code") for s in silos if s.get("hidden")}
    for silo in silos:
        if silo.get("hidden") not in (None, True, False):
            problems.append("silo %s: hidden must be true or false"
                            % silo.get("code"))
    if not hidden:
        return problems

    live = set()

    def prune(node, where):
        """Whether the node still scores anything. Appends problems in place."""
        kids = [k for k in (node.get("children") or ())
                if isinstance(k, Mapping)]
        if not kids:
            if node.get("silo"):
                return node["silo"] not in hidden
            if node.get("scorecard"):
                return node["scorecard"] in live
            return True
        kept, dropped = [], []
        for index, child in enumerate(kids):
            label = (child.get("key") or child.get("silo")
                     or child.get("scorecard") or index)
            (kept if prune(child, "%s/%s" % (where, label))
             else dropped).append((label, child))
        if kept and dropped:
            remaining = sum(float(k.get("weight", 0) or 0) for _, k in kept)
            problems.append(
                "%s: hiding %s leaves %s at weight %.4f of 1.0. A node loses "
                "all of its children or none of them -- renormalising the "
                "survivors would change every remaining silo's influence on "
                "the rating, which is a methodology change, not a display "
                "setting. Hide the whole branch, or none of it."
                % (where, ", ".join(str(label) for label, _ in dropped),
                   ", ".join(str(label) for label, _ in kept), remaining))
        return bool(kept)

    for card in raw.get("scorecards") or ():
        if not isinstance(card, Mapping):
            continue
        root = card.get("root")
        if isinstance(root, Mapping) and prune(root, "scorecard %s"
                                               % card.get("code")):
            live.add(card.get("code"))

    # A scorecard that survives but reads one that did not is a blend with a
    # missing half. Refused rather than scored on what is left.
    def reads(node):
        out = set()
        if node.get("scorecard"):
            out.add(node["scorecard"])
        for child in node.get("children") or ():
            if isinstance(child, Mapping):
                out |= reads(child)
        return out

    for card in raw.get("scorecards") or ():
        if not isinstance(card, Mapping) or card.get("code") not in live:
            continue        # a blend that lost EVERY input is removed, not partial
        root = card.get("root")
        gone = sorted(reads(root) - live) if isinstance(root, Mapping) else []
        if gone:
            problems.append(
                "scorecard %s blends %s, which hiding removed. A blend cannot "
                "run on half its inputs." % (card.get("code"), ", ".join(gone)))

    primary = raw.get("primary") or {}
    of = [code for code in (primary.get("of") or []) if isinstance(code, str)]
    if of and not [code for code in of if code in live]:
        problems.append(
            "primary selects from %s, and hiding removed every one of them, so "
            "no scorecard could produce a base score."
            % ", ".join(of))
    return problems


def _node_shape(node: Mapping[str, Any], where: str, top: bool = False
                ) -> List[str]:
    problems = _unknown(node, NODE_KEYS, where)
    kids = node.get("children")
    leafish = [k for k in ("silo", "scorecard") if node.get(k)]
    if kids is not None and not isinstance(kids, list):
        problems.append("%s: children must be a list" % where)
        kids = None
    if leafish and kids:
        problems.append(
            "%s: a node names %s AND has children. A node is either a leaf or "
            "a parent -- both at once has no defined weight."
            % (where, " and ".join(leafish)))
    if len(leafish) > 1:
        problems.append("%s: a leaf names a silo or a scorecard, not both"
                        % where)
    if not leafish and not kids:
        problems.append("%s: a node names no silo, no scorecard and no children"
                        % where)
    if not top and node.get("weight") is None:
        problems.append("%s: weight is required on a child node" % where)
    for i, child in enumerate(kids or ()):
        if not isinstance(child, Mapping):
            problems.append("%s: children[%d] must be an object" % (where, i))
            continue
        problems.extend(_node_shape(
            child, "%s/%s" % (where, child.get("key") or child.get("silo")
                              or child.get("scorecard") or i)))
    return problems


def _param_shape(param: Mapping[str, Any], index: int) -> List[str]:
    code = param.get("parameter_code", "parameters[%d]" % index)
    problems = _unknown(param, PARAM_KEYS, str(code))

    kind = param.get("parameter_type")
    if kind in PARAM_TYPE_ALIASES:
        problems.append(
            "%s: parameter_type %r is this engine's %r. The two names are not "
            "interchangeable elsewhere, so it is renamed rather than accepted."
            % (code, kind, PARAM_TYPE_ALIASES[kind]))

    subs = param.get("objective_sub_parameters")
    if subs is not None:
        if not isinstance(subs, list):
            problems.append("%s: objective_sub_parameters must be a list" % code)
        else:
            seen_subs = set()
            total = 0.0
            for i, sub in enumerate(subs):
                if not isinstance(sub, Mapping):
                    problems.append("%s: sub-parameter %d must be an object"
                                    % (code, i))
                    continue
                problems.extend(_unknown(sub, SUB_PARAM_KEYS,
                                         "%s sub-parameter %s"
                                         % (code, sub.get("code", i))))
                sub_code = sub.get("code")
                if not sub_code:
                    problems.append("%s: sub-parameter %d has no code"
                                    % (code, i))
                elif sub_code in seen_subs:
                    problems.append("%s: sub-parameter %s appears twice"
                                    % (code, sub_code))
                seen_subs.add(sub_code)
                try:
                    total += float(sub.get("weight", 0) or 0)
                except (TypeError, ValueError):
                    problems.append("%s sub-parameter %s: weight %r is not a "
                                    "number" % (code, sub_code,
                                                sub.get("weight")))
            if subs and abs(total - 1.0) > 1e-6:
                problems.append(
                    "%s: sub-parameter weights sum to %.6f, must be 1.0. They "
                    "are not scored here, but they are shown to the model as "
                    "relative importance, and a set that does not sum to 1 "
                    "says something the author did not mean."
                    % (code, total))
    # `mandatory` and `allow_not_applicable` are ONE fact stated twice with
    # opposite polarity, and nothing in the engine reads `mandatory` -- so a
    # config could claim a parameter was mandatory while the engine happily
    # accepted "not applicable" for it, and the screen and the workbook would
    # both show the claim. Six SME parameters said exactly that. Checked here
    # rather than derived silently, because the two fields have different
    # authors: one comes from the REM's own "optional" column and the other
    # from the applicability condition, and a disagreement between them is a
    # question about the methodology, not a formatting slip.
    if "mandatory" in param and "allow_not_applicable" in param:
        if bool(param["mandatory"]) == bool(param["allow_not_applicable"]):
            problems.append(
                "%s: mandatory is %r and allow_not_applicable is %r, which "
                "say opposite things about the same fact. A parameter that "
                "may be answered \"not applicable\" is not mandatory. The "
                "engine reads allow_not_applicable; set mandatory to its "
                "opposite, or drop it."
                % (code, param["mandatory"], param["allow_not_applicable"]))

    block = param.get("measurement")
    if block is not None:
        if not isinstance(block, Mapping):
            problems.append("%s: measurement must be an object" % code)
        else:
            problems.extend(_unknown(block, MEASUREMENT_KEYS,
                                     "%s measurement" % code))
            if param.get("parameter_type") != "ai_measurement":
                problems.append(
                    "%s: measurement is only read for parameter_type "
                    "\"ai_measurement\". On a %r parameter it would be "
                    "carried and never shown to anybody."
                    % (code, param.get("parameter_type", "ai_qualitative")))
            for field_name in ("formula", "period"):
                if field_name in block and not isinstance(
                        block[field_name], str):
                    problems.append("%s measurement.%s must be a string"
                                    % (code, field_name))
            inputs = block.get("inputs")
            if inputs is not None and (
                    not isinstance(inputs, list)
                    or not all(isinstance(i, str) for i in inputs)):
                problems.append("%s measurement.inputs must be a list of "
                                "strings" % code)

    if param.get("parameter_code") in (None, ""):
        problems.append("%s: parameter_code is required" % code)
    # A multiplier carries no weight: it multiplies a node rather than
    # contributing to an average, and a weight on one is refused separately.
    if param.get("weight") is None and not param.get("multiplier_target"):
        problems.append("%s: weight is required" % code)

    options = param.get("answer_options")
    if options is not None and not isinstance(options, list):
        problems.append("%s: answer_options must be a list" % code)
    else:
        for i, option in enumerate(options or ()):
            if not isinstance(option, Mapping):
                problems.append("%s: answer_options[%d] must be an object"
                                % (code, i))
                continue
            problems.extend(_unknown(option, OPTION_KEYS,
                                     "%s option %s" % (code, i)))
            if option.get("code") in (None, ""):
                problems.append(
                    "%s: answer_options[%d] has no \"code\". An option is "
                    "keyed on \"code\", not \"option_code\" -- every recorded "
                    "decision and eval label refers to it." % (code, i))
            if option.get("score") is None:
                problems.append("%s option %s: score is required"
                                % (code, option.get("code", i)))

    bands = param.get("bands")
    if bands is not None and not isinstance(bands, list):
        problems.append("%s: bands must be a list" % code)
    else:
        for i, band in enumerate(bands or ()):
            if not isinstance(band, Mapping):
                problems.append("%s: bands[%d] must be an object" % (code, i))
                continue
            problems.extend(_unknown(band, BAND_KEYS, "%s band %d" % (code, i)))
            if band.get("option_code") in (None, ""):
                problems.append("%s: bands[%d] has no option_code" % (code, i))
            # A band has ONE upper bound. Setting both is ambiguous, and which
            # one won would decide a notch silently.
            if band.get("max_exclusive") is not None \
                    and band.get("max_inclusive") is not None:
                problems.append(
                    "%s: bands[%d] sets both max_exclusive and max_inclusive. "
                    "A band has one upper bound -- use max_exclusive for a "
                    "'< x' threshold and max_inclusive for '<= x'." % (code, i))


    for key, allowed in (("evidence", EVIDENCE_KEYS), ("review", REVIEW_KEYS)):
        block = param.get(key)
        if block is None:
            continue
        if not isinstance(block, Mapping):
            problems.append("%s: %s must be an object" % (code, key))
            continue
        problems.extend(_unknown(block, allowed, "%s %s" % (code, key)))

    # search_intents names query templates that live in code. A typo here is
    # silent at runtime -- generate_queries drops an unknown intent, so the
    # parameter searches nothing and reports "no query templates apply", which
    # reads as a configuration choice rather than a spelling mistake. Caught
    # at load instead, with the list of what is available.
    evidence = param.get("evidence")
    if isinstance(evidence, Mapping) and "search_intents" in evidence:
        from research.queries import TEMPLATES as SEARCH_TEMPLATES
        declared = evidence.get("search_intents")
        if not isinstance(declared, (list, tuple)):
            problems.append("%s: search_intents must be a list of intent "
                            "names." % code)
        else:
            for intent in declared:
                if intent not in SEARCH_TEMPLATES:
                    problems.append(
                        "%s: %r is not a search intent. The intents with query "
                        "templates are: %s."
                        % (code, intent, ", ".join(sorted(SEARCH_TEMPLATES))))
            if declared and not evidence.get("web_search_enabled"):
                problems.append(
                    "%s: search_intents are declared but web_search_enabled is "
                    "not true, so no query would ever run. Set "
                    "web_search_enabled, or remove the intents." % code)
    return problems


def _validate_prompt_policy(raw: Mapping[str, Any]) -> List[str]:
    """Rule group 5: the tier-2 methodology prompt policy.

    Delegated to assessment.prompts so there is one implementation of what a
    policy may say -- a draft reaches the composer by a different path from a
    config file, and two copies of this rule would eventually disagree about
    which is the dangerous one.
    """
    from assessment.prompts import validate_policy
    silo_codes = [s.get("code") for s in raw.get("silos") or []]
    return validate_policy(raw.get("prompt_policy"), silo_codes)


def _ops_used(node):
    if "all" in node or "any" in node:
        key = "all" if "all" in node else "any"
        for child in node[key]:
            for op in _ops_used(child):
                yield op
    elif "not" in node:
        for op in _ops_used(node["not"]):
            yield op
    elif "op" in node:
        yield node["op"]


def freeze(raw: Mapping[str, Any], canonical_accounts=None,
           known_formulas=None) -> FrozenConfig:
    problems = validate(raw, canonical_accounts, known_formulas)
    if problems:
        raise ConfigError(problems)

    # HIDING HAPPENS HERE, once, and nothing downstream has to remember it.
    # A hidden silo is absent from `silos`, from every node that named it, from
    # every scorecard those nodes belonged to, and from `primary`. The
    # alternative -- a flag the engine, the orchestrator, the payload builder,
    # the queue and the publish gate each check -- is five places to forget.
    hidden = tuple(s["code"] for s in raw["silos"] if s.get("hidden"))

    silos = []
    defined = {}
    for s in raw["silos"]:
        params = []
        for p in s.get("parameters") or ():
            params.append(_parameter(p))
            # A hidden silo still DEFINES its parameters, so a visible silo may
            # go on reusing one. Only the silo is hidden, not the parameter.
            defined[p["parameter_code"]] = params[-1]
        if s["code"] in hidden:
            continue
        silos.append((s, params))

    # A second pass, because a reference may point at a parameter defined in a
    # silo that comes later in the file.
    frozen_silos = []
    for s, params in silos:
        slots = list(params)
        for ref in s.get("parameter_refs") or ():
            source = defined.get(ref["code"])
            if source is None:
                raise ConfigError(["silo %s references unknown parameter %r"
                                   % (s.get("code"), ref.get("code"))])
            slots.append(replace(source, weight=float(ref["weight"]),
                                 referenced_from=_defining_silo(silos,
                                                                ref["code"])))
        frozen_silos.append(Silo(
            code=s["code"], name=s.get("name", s["code"]),
            group=Group(s["group"]), weight=float(s["weight"]),
            parameters=tuple(slots),
            na_treatment=NaTreatment(s.get("na_treatment", "pro_rata")),
            na_neutral_score=s.get("na_neutral_score"),
            min_answered_weight_pct=float(s.get("min_answered_weight_pct", 0.0)),
        ))

    # In declaration order, because a leaf may name a scorecard declared
    # earlier and a blend of two removed scorecards is itself removed.
    # `_tree_weights` already refuses a forward reference, so one pass is
    # enough.
    cards = []
    live_cards = set()
    for c in raw.get("scorecards") or ():
        root = _prune(_node(c["root"], c["code"]), hidden, live_cards)
        if root is None:
            continue
        cards.append(Scorecard(code=c["code"], root=root, when=c.get("when"),
                               note=c.get("note", "")))
        live_cards.add(c["code"])

    # A scorecard the pruning removed cannot be selected, so it comes out of
    # `primary` too. Dropping it here rather than asking the author to keep two
    # lists in step is the point of deriving this.
    primary = dict(raw.get("primary") or {})
    if primary.get("of"):
        live = {card.code for card in cards}
        primary["of"] = [code for code in primary["of"] if code in live]

    op = raw.get("override_policy") or {}
    return FrozenConfig(
        model_code=raw["model_code"],
        version=int(raw["version"]),
        config_hash=config_hash(raw),
        silos=tuple(frozen_silos),
        financial_weight=float(raw["aggregation"].get("financial_weight", 0.0)),
        non_financial_weight=float(
            raw["aggregation"].get("non_financial_weight", 0.0)),
        scale=tuple(Grade(g["grade"], float(g["min_score"]),
                          None if g.get("pd") is None else float(g["pd"]),
                          g.get("category"))
                    for g in raw["rating_scale"]["grades"]),
        rule_pipeline=tuple(Rule(r["id"], RuleType(r["type"]), r["when"],
                                 r["action"], int(r.get("precedence", 0)))
                            for r in raw.get("rule_pipeline", ())),
        override_policy=OverridePolicy(
            max_notches_up=int(op.get("max_notches_up", 0)),
            max_notches_down=int(op.get("max_notches_down", 0)),
            reason_codes=tuple(op.get("reason_codes", ())),
        ),
        scorecards=tuple(cards),
        primary=primary,
        score_bound=raw.get("score_bound", "inclusive"),
        score_max=(None if raw.get("score_max") is None
                   else float(raw["score_max"])),
        hidden_silos=hidden,
        hidden_note=str(raw.get("hidden_note") or ""),
    )


def _prune(node: Node, hidden: Sequence[str],
           live_cards: Sequence[str] = ()) -> Optional[Node]:
    """Drop hidden silos from a node, and the node itself once it is empty.

    Returns None for a node that has nothing left to score. A leaf naming a
    scorecard that pruning already removed goes too, which is what turns
    "hide the project silos" into "and therefore the blends that read them".

    Weights are NOT renormalised: `validate` refuses a hide that leaves a node
    partly populated, because silently rescaling the survivors would change
    every other silo's effective weight -- a methodology change dressed as a
    display setting.
    """
    if node.silo is not None:
        return None if node.silo in hidden else node
    if node.scorecard is not None:
        return node if node.scorecard in live_cards else None
    if not node.children:
        return node
    kept = tuple(child for child in
                 (_prune(kid, hidden, live_cards) for kid in node.children)
                 if child is not None)
    if not kept:
        return None
    return replace(node, children=kept)


def _defining_silo(silos, code):
    for s, params in silos:
        if any(p.parameter_code == code for p in params):
            return s.get("code")
    return None


def _node(raw: Mapping[str, Any], path: str) -> Node:
    return Node(
        weight=float(raw.get("weight", 1.0) or 0.0),
        key=raw.get("key") or raw.get("silo") or raw.get("scorecard") or path,
        silo=raw.get("silo"),
        scorecard=raw.get("scorecard"),
        children=tuple(
            _node(child, "%s/%d" % (path, i))
            for i, child in enumerate(raw.get("children") or ())),
    )


def _parameter(p: Mapping[str, Any]) -> Parameter:
    return Parameter(
        parameter_code=p["parameter_code"],
        parameter_name=p.get("parameter_name", p["parameter_code"]),
        kind=ParamKind(p.get("parameter_type", "ai_qualitative")),
        weight=float(p.get("weight", 0.0) or 0.0),
        mandatory=bool(p.get("mandatory", True)),
        allow_not_applicable=bool(p.get("allow_not_applicable", False)),
        answer_options=tuple(
            AnswerOption(o["code"], o.get("description", ""), float(o["score"]))
            for o in p.get("answer_options", [])),
        formula=p.get("formula"),
        formula_version=p.get("formula_version"),
        required_accounts=tuple(p.get("required_accounts", ())),
        basis=p.get("basis"),
        bands=tuple(Band(max_exclusive=b.get("max_exclusive"),
                         max_inclusive=b.get("max_inclusive"),
                         option_code=b["option_code"])
                    for b in p.get("bands", ())),
        sub_parameters=tuple(
            SubParameter(code=sub["code"], name=sub.get("name", sub["code"]),
                         weight=float(sub.get("weight", 0.0) or 0.0),
                         measurement=sub.get("measurement", ""))
            for sub in p.get("objective_sub_parameters") or ()),
        multiplier_target=p.get("multiplier_target"),
        measurement=_measurement(p.get("measurement")),
    )


def _measurement(block: Optional[Mapping[str, Any]]) -> Optional[Measurement]:
    if not block:
        return None
    return Measurement(formula=str(block.get("formula") or ""),
                       inputs=tuple(block.get("inputs") or ()),
                       period=str(block.get("period") or ""))


def load_and_freeze(path: str, canonical_accounts=None, known_formulas=None) -> FrozenConfig:
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    return freeze(raw, canonical_accounts, known_formulas)
