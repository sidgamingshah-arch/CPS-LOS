"""The validation chain: seven checks, all code-side, all before an analyst sees
anything.

One property holds throughout: the chain can DOWNGRADE a model answer to
insufficient_evidence, but it can never upgrade one. All automated adjustment runs
toward caution.

Step 4 is the mechanism behind "citations are verified": the model must return the
verbatim span it relied on, and that span is matched against the stored source text
at the cited anchor. Exact, then whitespace-normalised, then a 95% similarity
floor. A model cannot pass this by inventing a plausible quote.
"""
import difflib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ledger.store import CaseLedger
from rating_engine.models import Parameter, ParamState

FUZZY_FLOOR = 0.95


@dataclass
class ValidationOutcome:
    state: ParamState
    option_code: Optional[str]
    rationale: str
    cited_evidence_ids: List[str] = field(default_factory=list)
    polarity: Dict[str, str] = field(default_factory=dict)
    unverified_quotes: List[str] = field(default_factory=list)
    failures: List[str] = field(default_factory=list)
    signals: List[str] = field(default_factory=list)
    model_confidence: Optional[float] = None
    best_source_tier: Optional[int] = None

    @property
    def downgraded(self) -> bool:
        return bool(self.failures) and self.state is ParamState.INSUFFICIENT_EVIDENCE


def validate_assessment(
    payload: Optional[Mapping[str, Any]],
    parameter: Parameter,
    evidence_config: Mapping[str, Any],
    admissible_ids: Sequence[str],
    case_ledger: CaseLedger,
    assessment_date: Optional[str] = None,
) -> ValidationOutcome:
    failures: List[str] = []
    signals: List[str] = []

    # -- step 1: schema ---------------------------------------------------
    if payload is None:
        return ValidationOutcome(ParamState.INSUFFICIENT_EVIDENCE, None,
                                 "model returned no usable payload",
                                 failures=["schema: no payload"])
    for required in ("parameter_code", "status", "rationale"):
        if required not in payload:
            failures.append("schema: missing %r" % required)
    if payload.get("parameter_code") not in (None, parameter.parameter_code):
        failures.append("schema: payload is for %r, expected %r"
                        % (payload.get("parameter_code"), parameter.parameter_code))
    if failures:
        return ValidationOutcome(ParamState.INSUFFICIENT_EVIDENCE, None,
                                 str(payload.get("rationale", "")), failures=failures)

    rationale = str(payload.get("rationale", ""))
    confidence = payload.get("confidence")
    status = payload.get("status")
    option = payload.get("recommended_option")

    # The model saying "insufficient" is always honoured. Only the reverse is checked.
    if status == "insufficient_evidence":
        return ValidationOutcome(
            ParamState.INSUFFICIENT_EVIDENCE, None, rationale,
            signals=["model_returned_insufficient"], model_confidence=confidence)

    # -- step 2: closed enum ---------------------------------------------
    if option not in parameter.option_codes:
        failures.append("closed_enum: %r is not an active option of %s"
                        % (option, parameter.parameter_code))
        return ValidationOutcome(ParamState.INSUFFICIENT_EVIDENCE, None, rationale,
                                 failures=failures, model_confidence=confidence)
    if "recommended_score" in payload:
        # The model never sets a score; the score comes from config. Flag loudly.
        failures.append("closed_enum: model returned a score, which is ignored")

    # -- step 3: citation existence --------------------------------------
    polarity = _collect_polarity(payload)
    cited = list(polarity)
    admissible = set(admissible_ids)
    unknown = [c for c in cited if c not in admissible]
    if unknown:
        failures.append("citations: %s were not in the evidence supplied"
                        % ", ".join(sorted(unknown)))
    cited = [c for c in cited if c in admissible]

    # -- step 4: verbatim quote verification -----------------------------
    quotes = payload.get("quotes") or {}
    unverified: List[str] = []
    for item_id in cited:
        claimed = quotes.get(item_id)
        if not claimed:
            unverified.append(item_id)
            continue
        item = case_ledger.evidence(item_id)
        haystacks = [item.verbatim_quote]
        page_text = case_ledger.page_text(item.source_ref_id)
        if page_text:
            haystacks.append(page_text)
        if not any(_quote_matches(claimed, h) for h in haystacks):
            unverified.append(item_id)
    if unverified:
        signals.append("quote_unverified:%s" % ",".join(sorted(unverified)))

    # -- step 5: source policy -------------------------------------------
    allowed_types = set(evidence_config.get("allowed_sources") or ())
    min_tier = int(evidence_config.get("min_source_tier", 5))
    lookback = evidence_config.get("lookback_period_months")
    tiers: List[int] = []
    for item_id in cited:
        item = case_ledger.evidence(item_id)
        tiers.append(int(item.source_tier))
        if allowed_types and item.doc_type not in allowed_types:
            failures.append("source_policy: %s is doc_type %r, not permitted here"
                            % (item_id, item.doc_type))
        if int(item.source_tier) > min_tier:
            failures.append("source_policy: %s is tier %d, below the required tier %d"
                            % (item_id, int(item.source_tier), min_tier))
        if lookback and assessment_date and item.observed_date:
            age = _months_between(item.observed_date, assessment_date)
            if age > int(lookback):
                signals.append("stale_evidence:%s(%dm)" % (item_id, age))

    # -- step 6: minimum evidence ----------------------------------------
    minimum = int(evidence_config.get("minimum_evidence_items", 1))
    verified_count = len([c for c in cited if c not in unverified])
    if verified_count < minimum:
        failures.append(
            "minimum_evidence: %d quote-verified item(s), %d required"
            % (verified_count, minimum))

    # -- step 7: dimension coverage --------------------------------------
    # Sub-parameters are prompt scaffolding: nothing per dimension is stored
    # and nothing about them is overridable. The findings are read HERE, once,
    # to check the model actually worked the dimensions it was handed, and are
    # then dropped. Only the verdict survives, as a signal.
    declared = {sub.code for sub in parameter.sub_parameters}
    if declared:
        findings = payload.get("sub_parameter_findings")
        if not isinstance(findings, list):
            findings = []
        seen = {f.get("code") for f in findings if isinstance(f, Mapping)}
        invented = sorted(c for c in seen if c and c not in declared)
        if invented:
            # The dimension list is closed, exactly as the option list is. A
            # model that answers a dimension nobody asked about has left the
            # methodology, whatever the answer.
            failures.append(
                "closed_enum: sub-parameter(s) %s were not among the "
                "dimensions supplied" % ", ".join(invented))
        # A contradicted dimension is one the evidence DOES bear on, and
        # so it counts as covered. The REM is explicit that only the
        # unavailable and the not-applicable drop out; a contradiction
        # stays in and routes the parameter to a human. Treating it as
        # uncovered would be the wrong failure: it would return
        # insufficient_evidence for a parameter the evidence speaks to
        # loudly, just inconsistently.
        contradicted = sorted(
            c for c in declared
            if any(f.get("code") == c and f.get("contradicted")
                   for f in findings if isinstance(f, Mapping)))
        addressed = sorted(
            c for c in declared
            if c in contradicted
            or any(f.get("code") == c and f.get("addressed")
                   for f in findings if isinstance(f, Mapping)))
        if not addressed:
            failures.append(
                "sub_parameters: none of the %d dimension(s) this parameter "
                "declares were addressed by the evidence" % len(declared))
        elif len(addressed) < len(declared):
            signals.append("sub_parameters_partial:%d/%d"
                           % (len(addressed), len(declared)))
        if contradicted:
            signals.append("sub_parameters_contradicted:%s"
                           % ",".join(contradicted))

    if failures:
        # Downgrade only. Never the reverse.
        return ValidationOutcome(
            ParamState.INSUFFICIENT_EVIDENCE, None, rationale,
            cited_evidence_ids=cited, polarity=polarity,
            unverified_quotes=unverified, failures=failures, signals=signals,
            model_confidence=confidence,
            best_source_tier=min(tiers) if tiers else None)

    if payload.get("contradictions"):
        signals.append("contradiction_flagged")

    return ValidationOutcome(
        ParamState.ANSWERED, option, rationale,
        cited_evidence_ids=cited, polarity=polarity,
        unverified_quotes=unverified, failures=[], signals=signals,
        model_confidence=confidence,
        best_source_tier=min(tiers) if tiers else None)


# --------------------------------------------------------------------------
POLARITY_KEYS = {
    "positive_evidence": "positive",
    "negative_evidence": "negative",
    "contradictions": "contradiction",
}


def _collect_citations(payload: Mapping[str, Any]) -> List[str]:
    return list(_collect_polarity(payload))


def _collect_polarity(payload: Mapping[str, Any]) -> Dict[str, str]:
    """evidence_item_id -> polarity, in citation order.

    Real polarity matters beyond display: adjudication (§7.1 Call C) looks for the
    same evidence item cited positively by one parameter and negatively by another,
    and that query is impossible if everything is stored as "positive".
    """
    out: Dict[str, str] = {}
    for key, polarity in POLARITY_KEYS.items():
        for entry in payload.get(key) or ():
            item_id = (entry if isinstance(entry, str)
                       else (entry or {}).get("evidence_item_id"))
            if not item_id:
                continue
            # A contradiction beats a negative beats a positive: if the model lists
            # an item twice, the stronger claim is the one worth recording.
            rank = {"positive": 0, "negative": 1, "contradiction": 2}
            if item_id not in out or rank[polarity] > rank[out[item_id]]:
                out[item_id] = polarity
    for key in (payload.get("quotes") or {}):
        out.setdefault(key, "positive")
    return out


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def _quote_matches(claimed: str, haystack: str) -> bool:
    if not claimed or not haystack:
        return False
    if claimed in haystack:
        return True
    c, h = _normalise(claimed), _normalise(haystack)
    if c and c in h:
        return True
    if not c:
        return False
    # Slide a window the length of the claim across the haystack.
    best = difflib.SequenceMatcher(None, c, h).find_longest_match(0, len(c), 0, len(h))
    if best.size / len(c) >= FUZZY_FLOOR:
        return True
    return difflib.SequenceMatcher(None, c, h).ratio() >= FUZZY_FLOOR


def _months_between(start_iso: str, end_iso: str) -> int:
    sy, sm = int(start_iso[0:4]), int(start_iso[5:7])
    ey, em = int(end_iso[0:4]), int(end_iso[5:7])
    return (ey - sy) * 12 + (em - sm)
