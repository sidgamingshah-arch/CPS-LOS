"""What is wrong with, or worth knowing about, one factor's answer -- in words.

THE PROBLEM. The validation chain records WHY it refused or doubted an answer
as machine text, because machine text is what a test can assert on and what an
audit row can store verbatim:

    closed_enum: 'O7' is not an active option of BR_KEY_FACTOR
    quote_unverified:EV-169fc38dcdab,EV-1ecca88242b4
    minimum_evidence: 0 quote-verified item(s), 1 required

That is the right form to STORE. It is the wrong form to show a credit analyst
who has to decide whether to accept the answer, and until now it was what the
screen showed: a red block reading "Downgraded by validation. citations: ...
were not in the evidence supplied". A reader has to know the chain's internals
to know whether that means "the model made something up" or "the plumbing
broke", and those need opposite responses.

So the translation lives HERE, in Python, next to the thing that produces the
strings, and is shipped with each assessment as `issues`. It is not done in the
front end for the same reason the front end does not compute a grade: the
client renders what the server decided, and the wording is tested against the
validator's real output rather than against a copy of it that could drift.

THE RAW STRINGS ARE UNCHANGED and still travel as `failures`, `signals` and
`review_reasons`. This adds a reading of them; it replaces nothing, so every
audit consumer keeps what it had.

SEVERITY MEANS WHAT THE ANALYST SHOULD DO, not how alarming the code is:

    rejected   validation threw the model's answer out. There is no band to
               accept; the factor needs more evidence, a re-run, or a human.
    check      the answer stands, but read the evidence before accepting it.
    note       true and occasionally useful; nothing to do about it.

`resolve` is the single most useful next step, as a word the screen maps to a
button: rerun | search_web | review_evidence | supply_figure | None.
"""
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence

REJECTED = "rejected"
CHECK = "check"
NOTE = "note"

#: Order in which issues are shown: what blocks an answer first.
_RANK = {REJECTED: 0, CHECK: 1, NOTE: 2}

#: Every prefix the validation chain puts on a failure. A failure that starts
#: with none of these is NOT a validation failure -- it is the provider's own
#: error text (a 429, a truncated reply, a missing key) -- and is worded as
#: such. `tests/test_issues.py` scans assessment/validation.py for the
#: prefixes it really uses and fails if one is missing here, which is how a
#: new check is stopped from reaching the screen as raw text.
VALIDATION_PREFIXES = (
    "schema", "closed_enum", "citations", "source_policy",
    "minimum_evidence", "sub_parameters",
)

#: Every signal the chain emits, by its leading word. Same discipline.
SIGNAL_KINDS = (
    "quote_unverified", "stale_evidence", "sub_parameters_partial",
    "sub_parameters_contradicted", "contradiction_flagged",
    "model_returned_insufficient",
)


def _issue(kind: str, severity: str, text: str,
           evidence_ids: Optional[Sequence[str]] = None,
           resolve: Optional[str] = None) -> Dict[str, Any]:
    return {"kind": kind, "severity": severity, "text": text,
            "evidence_ids": list(evidence_ids or ()), "resolve": resolve}


def _ids(text: str) -> List[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _unquote(text: str) -> str:
    """`'annual_report'` -> `annual report`. The validator formats with %r."""
    return text.strip().strip("'\"").replace("_", " ")


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


# ── failures: the model's answer was rejected ───────────────────────────────
def _from_failure(raw: str) -> Dict[str, Any]:
    if raw == "schema: no payload":
        return _issue(
            "schema", REJECTED,
            "The model returned nothing usable for this factor, so it was "
            "not assessed.", resolve="rerun")
    m = re.match(r"schema: missing '?([^']+)'?$", raw)
    if m:
        return _issue(
            "schema", REJECTED,
            "The model's reply was incomplete (it left out \"%s\"), so it "
            "was discarded." % m.group(1), resolve="rerun")
    if raw.startswith("schema:"):
        return _issue(
            "schema", REJECTED,
            "The model answered for a different factor than the one it was "
            "asked about, so its reply was discarded.", resolve="rerun")

    if raw.startswith("closed_enum: model returned a score"):
        return _issue(
            "closed_enum", REJECTED,
            "The model returned a numeric score. This system only accepts a "
            "band from a model, so the answer was discarded.",
            resolve="rerun")
    m = re.match(r"closed_enum: sub-parameter\(s\) (.+) were not among", raw)
    if m:
        return _issue(
            "closed_enum", REJECTED,
            "The model assessed dimensions this factor does not have (%s), "
            "so its answer was discarded." % m.group(1), resolve="rerun")
    m = re.match(r"closed_enum: (.+?) is not an active option of ", raw)
    if m:
        return _issue(
            "closed_enum", REJECTED,
            "The model chose a band (%s) that this factor does not offer, "
            "so its answer was discarded." % _unquote(m.group(1)),
            resolve="rerun")

    m = re.match(r"citations: (.+) were not in the evidence supplied", raw)
    if m:
        # The ids ARE shown here, unlike everywhere else: these are the ones
        # the model made up or misread, so they match no citation card, and
        # an analyst deciding how far to trust the rest of the answer wants
        # to see what it reached for.
        return _issue(
            "citations", REJECTED,
            "The model cited evidence it was never shown (%s), so its "
            "answer was discarded." % m.group(1), resolve="rerun")

    m = re.match(r"source_policy: (\S+) is doc_type (.+), not permitted", raw)
    if m:
        return _issue(
            "source_policy", REJECTED,
            "One citation comes from a %s, which this factor is not "
            "allowed to rely on." % _unquote(m.group(2)),
            [m.group(1)], resolve="review_evidence")
    m = re.match(r"source_policy: (\S+) is tier (\d+), below the required "
                 r"tier (\d+)", raw)
    if m:
        return _issue(
            "source_policy", REJECTED,
            "One citation is a tier-%s source, and this factor needs tier "
            "%s or better." % (m.group(2), m.group(3)),
            [m.group(1)], resolve="review_evidence")

    m = re.match(r"minimum_evidence: (\d+) quote-verified item\(s\), "
                 r"(\d+) required", raw)
    if m:
        have, need = int(m.group(1)), int(m.group(2))
        return _issue(
            "minimum_evidence", REJECTED,
            ("None of the model's citations could be checked against the "
             "document, and this factor needs %d." % need) if not have else
            "Only %d %s could be checked against the document, and this "
            "factor needs %d." % (
                have, _plural(have, "citation", "citations"), need),
            resolve="search_web")

    m = re.match(r"sub_parameters: none of the (\d+) dimension", raw)
    if m:
        return _issue(
            "sub_parameters", REJECTED,
            "None of the %s things this factor looks at were addressed by "
            "the evidence." % m.group(1), resolve="search_web")

    # Not the validation chain at all: the provider's own text.
    if raw == "no_client":
        return _issue(
            "no_model", REJECTED,
            "No model provider is configured, so this factor was never "
            "assessed.")
    if raw == "unanswered":
        return _issue(
            "unanswered", REJECTED,
            "Nothing has answered this factor yet.")
    if re.match(r"(ANTHROPIC|OPENROUTER)_API_KEY is not set", raw):
        return _issue(
            "model_error", REJECTED,
            "The model provider's API key is not set on the server, so "
            "nothing could be assessed.")
    if "cut off" in raw or "token ceiling" in raw:
        return _issue(
            "model_error", REJECTED,
            "The model's answer was cut off before it finished, so it was "
            "discarded.", resolve="rerun")
    return _issue(
        "model_error", REJECTED,
        "The model did not give a usable answer for this factor (%s)." %
        raw.rstrip(". "), resolve="rerun")


# ── signals: the answer stands, but ──────────────────────────────────────────
def _from_signal(raw: str) -> Dict[str, Any]:
    m = re.match(r"quote_unverified:(.+)$", raw)
    if m:
        ids = _ids(m.group(1))
        return _issue(
            "quote_unverified", CHECK,
            "The model's quote for %s could not be found in the document. "
            "Open the page and check it before relying on this answer." %
            ("this citation" if len(ids) == 1 else "%d citations" % len(ids)),
            ids, resolve="review_evidence")
    m = re.match(r"stale_evidence:(\S+?)\((\d+)m\)", raw)
    if m:
        return _issue(
            "stale_evidence", CHECK,
            "One citation is %s months old, which is older than the window "
            "this factor allows." % m.group(2), [m.group(1)],
            resolve="search_web")
    m = re.match(r"sub_parameters_partial:(\d+)/(\d+)", raw)
    if m:
        return _issue(
            "sub_parameters_partial", NOTE,
            "The evidence addresses %s of the %s things this factor looks "
            "at." % (m.group(1), m.group(2)))
    m = re.match(r"sub_parameters_contradicted:(.+)$", raw)
    if m:
        return _issue(
            "sub_parameters_contradicted", CHECK,
            "The evidence disagrees with itself on %s." % m.group(1).replace(
                ",", ", "))
    if raw == "contradiction_flagged":
        return _issue(
            "contradiction_flagged", CHECK,
            "The model flagged evidence that contradicts itself. Read the "
            "citations before accepting.")
    if raw == "model_returned_insufficient":
        return _issue(
            "model_declined", NOTE,
            "The model read the evidence and declined to choose a band, "
            "which is a legitimate answer rather than a failure.",
            resolve="search_web")
    # A signal nobody has worded yet. Shown as it is, never dropped: the
    # first draft of this returned None here, and so would have hidden
    # `model_returned_insufficient` -- which it had not been told about.
    return _issue("other", CHECK, raw)


# ── review reasons that carry information the signals do not ────────────────
#: Review reasons that restate a failure or signal handled above, or say
#: nothing a person can act on. Listed rather than guessed at, so that a
#: reason which is NOT here and not handled below is shown, never dropped.
_DUPLICATES = (
    re.compile(r"^policy:"),                # true of every factor
    re.compile(r"^insufficient evidence$"),  # the state already says so
    re.compile(r"^quote not verified"),     # quote_unverified signal
    re.compile(r"^stale evidence"),         # stale_evidence signal
    re.compile(r"^contradictory evidence"),  # contradiction signals
    re.compile(r"^decision is stale"),      # decision_is_stale flag
)


def _from_review_reason(raw: str) -> Optional[Dict[str, Any]]:
    if any(p.match(raw) for p in _DUPLICATES):
        return None
    m = re.match(r"option (\S+) requires senior review", raw)
    if m:
        return _issue(
            "senior_review", CHECK,
            "Band %s needs a senior reviewer under this model's policy." %
            m.group(1))
    m = re.match(r"only (\d+) admissible item\(s\), (\d+) required", raw)
    if m:
        have, need = int(m.group(1)), int(m.group(2))
        return _issue(
            "thin_evidence", CHECK,
            ("No admissible evidence was available, and this factor wants "
             "%d." % need) if not have else
            "Only %d admissible %s %s available, and this factor wants "
            "%d." % (have, _plural(have, "item", "items"),
                     _plural(have, "was", "were"), need),
            resolve="search_web")
    m = re.match(r"adjudication: (.+)$", raw, re.S)
    if m:
        return _issue("adjudication", CHECK,
                      "Cross-check: %s" % m.group(1).strip())
    m = re.match(r"answered by hand because the formula could not run "
                 r"\((.+)\)$", raw, re.S)
    if m:
        return _issue(
            "keyed", NOTE,
            "This answer was keyed by hand because the formula could not "
            "run (%s)." % m.group(1))
    m = re.match(r"the formula cannot resolve this \((.+?)\); it needs", raw,
                 re.S)
    if m:
        return _issue(
            "formula_blocked", CHECK,
            "The formula cannot compute this factor (%s). Supply the "
            "missing figure, or key an answer yourself." % m.group(1),
            resolve="supply_figure")
    if raw.startswith("the keyed answer was set aside"):
        return _issue(
            "keyed_superseded", NOTE,
            "The keyed answer was set aside: the figure is now reported, so "
            "the formula answers this factor again.")
    # Unknown. Shown as it is rather than dropped: a reason nobody anticipated
    # is exactly the kind a reviewer should not be spared.
    return _issue("other", CHECK, raw)


def explain(assessment: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The issues for one assessment dict, most serious first.

    Takes the dict `api/view.py` has just built, because that is where the
    stale-decision flag, the arrival of new evidence and the keyed reasons are
    already assembled -- re-deriving them here would be a second copy.
    """
    out: List[Dict[str, Any]] = []

    for raw in assessment.get("failures") or ():
        out.append(_from_failure(str(raw)))
    for raw in assessment.get("signals") or ():
        out.append(_from_signal(str(raw)))
    for raw in assessment.get("review_reasons") or ():
        found = _from_review_reason(str(raw))
        if found:
            out.append(found)

    arrived = assessment.get("new_since_assessment") or ()
    if arrived:
        out.append(_issue(
            "new_evidence", CHECK,
            "%d %s arrived after this answer was produced, so the model "
            "never saw %s. Re-run the factor to take %s into account." % (
                len(arrived), _plural(len(arrived), "piece of evidence",
                                      "pieces of evidence"),
                "it" if len(arrived) == 1 else "them",
                "it" if len(arrived) == 1 else "them"),
            list(arrived), resolve="rerun"))
    if assessment.get("decision_is_stale"):
        out.append(_issue(
            "decision_stale", CHECK,
            "Your earlier decision was taken against an answer that a later "
            "run has replaced. It still stands, but it rests on superseded "
            "reasoning."))

    # Stable by severity, so the order within a severity is the order the
    # pipeline produced things in.
    out.sort(key=lambda issue: _RANK[issue["severity"]])
    return out
