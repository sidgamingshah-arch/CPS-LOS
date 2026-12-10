"""Safe condition evaluation for the rule pipeline.

Rules are a structured AST, never a string passed to eval(). A missing variable
resolves to UNRESOLVED rather than False: a knockout that silently fails to fire
because its operand is absent would let missing data produce the most favourable
possible outcome, which is the one thing the engine must never do.
"""
from enum import Enum
from typing import Any, Mapping


class Tri(Enum):
    TRUE = "true"
    FALSE = "false"
    UNRESOLVED = "unresolved"


_COMPARISONS = {
    "lt": lambda a, b: a < b,
    "lte": lambda a, b: a <= b,
    "gt": lambda a, b: a > b,
    "gte": lambda a, b: a >= b,
    "eq": lambda a, b: a == b,
    "ne": lambda a, b: a != b,
}

# A comparison whose right-hand side is another VARIABLE rather than a
# constant. Added because the guardrails a methodology states are comparisons
# between two computed values -- "business risk and industry risk are more than
# six notches apart" -- and there is no constant to compare either one against.
# `abs_diff_gt` is the whole of the arithmetic on offer, deliberately: a general
# expression language in a rule is a second place where a rating is computed.
_PAIRWISE = {
    "abs_diff_gt": lambda a, b, n: abs(a - b) > n,
    "abs_diff_gte": lambda a, b, n: abs(a - b) >= n,
}

OPS = (frozenset(_COMPARISONS) | frozenset(_PAIRWISE)
       | {"in", "all", "any", "not"})


def evaluate(node: Mapping[str, Any], variables: Mapping[str, Any]) -> Tri:
    """Evaluate a condition node against a variable map."""
    if "all" in node:
        results = [evaluate(child, variables) for child in node["all"]]
        if Tri.FALSE in results:
            return Tri.FALSE          # decided regardless of unresolved siblings
        if Tri.UNRESOLVED in results:
            return Tri.UNRESOLVED
        return Tri.TRUE
    if "any" in node:
        results = [evaluate(child, variables) for child in node["any"]]
        if Tri.TRUE in results:
            return Tri.TRUE
        if Tri.UNRESOLVED in results:
            return Tri.UNRESOLVED
        return Tri.FALSE
    if "not" in node:
        inner = evaluate(node["not"], variables)
        if inner is Tri.UNRESOLVED:
            return Tri.UNRESOLVED
        return Tri.FALSE if inner is Tri.TRUE else Tri.TRUE

    var = node["var"]
    if var not in variables or variables[var] is None:
        return Tri.UNRESOLVED
    actual = variables[var]
    op = node["op"]

    # The right-hand side may be a second variable. Absent, it is UNRESOLVED
    # for the same reason a missing left-hand side is: a rule that quietly did
    # not fire is indistinguishable from one that passed.
    other = node.get("var2")
    if other is not None:
        if other not in variables or variables[other] is None:
            return Tri.UNRESOLVED
        try:
            if op in _PAIRWISE:
                return (Tri.TRUE if _PAIRWISE[op](actual, variables[other],
                                                  node["value"])
                        else Tri.FALSE)
            return (Tri.TRUE if _COMPARISONS[op](actual, variables[other])
                    else Tri.FALSE)
        except (TypeError, KeyError):
            return Tri.UNRESOLVED

    if op in _PAIRWISE:
        # A pairwise op with no second variable cannot mean anything.
        return Tri.UNRESOLVED

    if op == "in":
        return Tri.TRUE if actual in node["value"] else Tri.FALSE
    try:
        return Tri.TRUE if _COMPARISONS[op](actual, node["value"]) else Tri.FALSE
    except TypeError:
        # Comparing incompatible types is a config error, not a false condition.
        return Tri.UNRESOLVED


def variables_used(node: Mapping[str, Any]) -> set:
    """Every variable name a condition reads. Used by the config validator."""
    if "all" in node or "any" in node:
        key = "all" if "all" in node else "any"
        out = set()
        for child in node[key]:
            out |= variables_used(child)
        return out
    if "not" in node:
        return variables_used(node["not"])
    out = {node["var"]}
    if node.get("var2") is not None:
        out.add(node["var2"])
    return out
