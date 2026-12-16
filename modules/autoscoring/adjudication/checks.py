"""Deterministic coherence checks.

Pure functions over the case's current state. No LLM, no I/O. Each one is a query
the evidence ledger was designed to make possible, or a config-declared rule
evaluated by the same AST evaluator the rating engine uses -- so a reviewer can
check every one of them by reading the config and the ledger.
"""
from typing import Any, Dict, List, Mapping, Optional, Sequence

from rating_engine.conditions import Tri, evaluate
from rating_engine.models import FrozenConfig, ParamState

from .models import Finding, FindingKind, Severity

POLARITY_CONFLICTS = (
    ({"positive"}, {"negative", "contradiction"}),
)


def run_checks(
    config: FrozenConfig,
    answers: Mapping[str, Any],
    rule_variables: Mapping[str, Any],
    citations: Mapping[str, Mapping[str, str]],
    evidence: Mapping[str, Mapping[str, Any]],
    coherence_rules: Sequence[Mapping[str, Any]] = (),
    assessment_date: Optional[str] = None,
    evidence_config: Optional[Mapping[str, Mapping[str, Any]]] = None,
    unverified_quotes: Optional[Mapping[str, Sequence[str]]] = None,
    new_since_assessment: Optional[Mapping[str, Sequence[str]]] = None,
    case_complete: bool = True,
) -> List[Finding]:
    """Every deterministic finding for the case.

    `answers`    parameter_code -> ParameterAnswer (the CURRENT answer, analyst
                 decision included, not just the model's recommendation)
    `citations`  parameter_code -> {evidence_id: polarity}
    `evidence`   evidence_id -> {tier, doc_type, observed_date, ...}

    `case_complete` says whether every parameter needing an analyst decision has
    one. It changes only how unevaluated coherence rules are reported -- see
    `_coherence_rules`. It defaults to True so that a caller who forgets it gets
    the noisier, safer behaviour rather than the quieter one.
    """
    findings: List[Finding] = []
    findings.extend(_coherence_rules(config, answers, rule_variables,
                                     coherence_rules, case_complete))
    findings.extend(_shared_evidence_conflicts(citations, evidence))
    findings.extend(_stale_only(citations, evidence, evidence_config or {},
                                assessment_date))
    findings.extend(_unverified_quotes(unverified_quotes or {}))
    findings.extend(_out_of_date(new_since_assessment or {}))
    return findings


# ── config-declared coherence rules ──────────────────────────────────────────
def _model_guardrail(rule, rule_variables, deferred, case_complete):
    """A coherence rule with no `requires`: its condition is the whole rule."""
    rule_id = rule.get("id") or "?"
    verdict = evaluate(rule.get("when") or {}, rule_variables)
    if verdict is Tri.UNRESOLVED:
        if case_complete:
            return [Finding(
                FindingKind.COHERENCE_RULE, Severity.LOW,
                "guardrail %s could not be evaluated" % rule_id,
                "Its condition reads a value the case does not supply. Every "
                "parameter has been decided, so this will not resolve on its "
                "own.", (), (), rule_id)]
        deferred.append(rule_id)
        return []
    if verdict is not Tri.TRUE:
        return []
    return [Finding(
        FindingKind.COHERENCE_RULE,
        Severity(rule.get("severity") or "medium"),
        rule.get("message") or "guardrail %s holds" % rule_id,
        "A model-level guardrail. It compares computed silo or scorecard "
        "grades, not a parameter's answer, so there is no single parameter to "
        "change -- it is a reason to look again at both sides.",
        (), (), rule_id)]


def _coherence_rules(config, answers, rule_variables, rules,
                     case_complete=True) -> List[Finding]:
    """A methodology-owned rule of the form "when X holds, parameter P cannot be Q".

    Declared rather than inferred, because whether a qualified audit opinion is
    compatible with a clean governance score is a methodology question, not
    something to be guessed from an option's wording.

    A rule whose condition reads a variable the case does not supply cannot be
    evaluated. On a COMPLETE case that is worth a finding per rule: the analyst has
    done everything they can and a rule still did not run, which at publish time is
    indistinguishable from a rule that passed. On an INCOMPLETE case it is just the
    normal early state -- most cross-parameter rules read `{code}_answer` and are
    unevaluable until that parameter is decided -- so the per-rule findings would
    be noise the analyst can only clear by working the queue they were already
    going to work. Those are collapsed into one line that says how many are
    waiting, which keeps the count visible without pretending each one is news.
    """
    out: List[Finding] = []
    deferred: List[str] = []
    for rule in rules:
        rule_id = rule.get("id") or "?"
        requires = rule.get("requires") or {}
        code = requires.get("parameter")
        if not code:
            # A MODEL-LEVEL guardrail: "business risk and industry risk are
            # more than six notches apart" constrains no parameter's option,
            # because it is about two silos' grades. It fires on its condition
            # alone.
            out.extend(_model_guardrail(rule, rule_variables, deferred,
                                        case_complete))
            continue
        try:
            param = config.parameter(code)
        except KeyError:
            out.append(Finding(
                FindingKind.COHERENCE_RULE, Severity.MEDIUM,
                "coherence rule %s names an unknown parameter" % rule_id,
                "The rule references %r, which is not in this model version. The "
                "rule cannot be evaluated." % code, (), (), rule_id))
            continue

        verdict = evaluate(rule.get("when") or {}, rule_variables)
        if verdict is Tri.UNRESOLVED:
            if not case_complete:
                deferred.append(rule_id)
                continue
            out.append(Finding(
                FindingKind.COHERENCE_RULE, Severity.LOW,
                "coherence rule %s could not be evaluated" % rule_id,
                "Its condition reads a variable the case does not supply, so "
                "whether the rule holds is unknown. Every parameter has now been "
                "decided, so this will not resolve on its own: either the rule "
                "reads a variable this model version never supplies, or the "
                "parameter it depends on was left unanswered. It is reported "
                "rather than skipped, because a silently unevaluated rule is "
                "indistinguishable from one that passed.", (code,), (), rule_id))
            continue
        if verdict is not Tri.TRUE:
            continue

        answer = answers.get(code)
        if answer is None or answer.state is not ParamState.ANSWERED:
            continue          # nothing to contradict yet
        forbidden = set(requires.get("option_not_in") or ())
        allowed = set(requires.get("option_in") or ())
        breached = ((forbidden and answer.option_code in forbidden)
                    or (allowed and answer.option_code not in allowed))
        if not breached:
            continue
        out.append(Finding(
            FindingKind.COHERENCE_RULE,
            Severity(rule.get("severity", "high")),
            rule.get("message") or ("coherence rule %s is breached" % rule_id),
            "%s is answered %s while the case condition for %s holds. Source: %s."
            % (code, answer.option_code, rule_id, answer.source),
            (code,), (), rule_id))

    if deferred:
        out.append(Finding(
            FindingKind.RULES_NOT_YET_EVALUATED, Severity.LOW,
            "%d coherence %s cannot be evaluated yet"
            % (len(deferred), "rule" if len(deferred) == 1 else "rules"),
            "Waiting on %s. Each reads a variable the case does not supply yet \u2014 "
            "usually another parameter's answer \u2014 and will be re-checked on "
            "every run. Any that still cannot be evaluated once every parameter has "
            "been decided is reported on its own line. Publication is blocked until "
            "then in any case, so nothing can be published over an unevaluated rule."
            % ", ".join(deferred)))
    return out


# ── the same evidence read two ways ──────────────────────────────────────────
def _shared_evidence_conflicts(citations, evidence) -> List[Finding]:
    """One evidence item cited positively by one parameter and negatively by
    another. This is the query §1.1 promoted the ledger to make possible."""
    by_item: Dict[str, Dict[str, str]] = {}
    for code, polarities in citations.items():
        for item_id, polarity in polarities.items():
            by_item.setdefault(item_id, {})[code] = polarity

    out: List[Finding] = []
    for item_id, per_param in sorted(by_item.items()):
        if len(per_param) < 2:
            continue
        polarities = set(per_param.values())
        for positive_set, negative_set in POLARITY_CONFLICTS:
            if polarities & positive_set and polarities & negative_set:
                supporting = sorted(c for c, p in per_param.items()
                                    if p in positive_set)
                opposing = sorted(c for c, p in per_param.items()
                                  if p in negative_set)
                quote = (evidence.get(item_id) or {}).get("quote", "")
                out.append(Finding(
                    FindingKind.SHARED_EVIDENCE_CONFLICT, Severity.HIGH,
                    "%s is read as support by %s and as a concern by %s"
                    % (item_id, ", ".join(supporting), ", ".join(opposing)),
                    "The same evidence cannot be both. One of the two assessments "
                    "has misread it, and whichever it is, the scorecard currently "
                    "says two incompatible things about the same fact.%s"
                    % (" Quote: %r" % quote[:200] if quote else ""),
                    tuple(sorted(per_param)), (item_id,)))
                break
    return out


# ── every citation older than the parameter's lookback ───────────────────────
def _stale_only(citations, evidence, evidence_config, assessment_date) -> List[Finding]:
    if not assessment_date:
        return []
    out: List[Finding] = []
    for code, polarities in sorted(citations.items()):
        if not polarities:
            continue
        lookback = (evidence_config.get(code) or {}).get("lookback_period_months")
        if not lookback:
            continue
        ages = []
        for item_id in polarities:
            observed = (evidence.get(item_id) or {}).get("observed_date")
            if not observed:
                ages = []
                break
            ages.append((item_id, _months_between(observed, assessment_date)))
        if not ages or any(age <= int(lookback) for _, age in ages):
            continue
        out.append(Finding(
            FindingKind.STALE_CITATIONS_ONLY, Severity.MEDIUM,
            "every item cited by %s is older than its %d-month lookback"
            % (code, int(lookback)),
            "Oldest %d months, newest %d months. The answer rests entirely on "
            "evidence the methodology considers out of date."
            % (max(a for _, a in ages), min(a for _, a in ages)),
            (code,), tuple(sorted(i for i, _ in ages))))
    return out


def _unverified_quotes(unverified) -> List[Finding]:
    out: List[Finding] = []
    for code, items in sorted(unverified.items()):
        if not items:
            continue
        out.append(Finding(
            FindingKind.UNVERIFIED_QUOTE, Severity.HIGH,
            "%s cites %d item(s) whose quote could not be verified"
            % (code, len(items)),
            "The span the model said it relied on was not found in the stored "
            "source at the cited anchor. Either the quote was fabricated or the "
            "citation points at the wrong item; both make the reasoning "
            "unreliable.", (code,), tuple(sorted(items))))
    return out


def _out_of_date(new_since) -> List[Finding]:
    out: List[Finding] = []
    for code, items in sorted(new_since.items()):
        if not items:
            continue
        out.append(Finding(
            FindingKind.ASSESSMENT_OUT_OF_DATE, Severity.MEDIUM,
            "%s has %d evidence item(s) added after it was assessed"
            % (code, len(items)),
            "The recommendation did not see this evidence, so accepting it would "
            "accept an answer formed without it.", (code,), tuple(sorted(items))))
    return out


def _months_between(start_iso: str, end_iso: str) -> int:
    sy, sm = int(start_iso[0:4]), int(start_iso[5:7])
    ey, em = int(end_iso[0:4]), int(end_iso[5:7])
    return (ey - sy) * 12 + (em - sm)
