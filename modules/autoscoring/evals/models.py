"""Label and report types."""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence


class Outcome(str, Enum):
    AGREED = "agreed"                  # analyst chose the recommended option
    CHANGED = "changed"                # analyst chose a different option
    ANSWERED_A_DECLINE = "answered_a_decline"   # model declined, analyst answered
    DECLINED_A_RECOMMENDATION = "declined_a_recommendation"
    BOTH_DECLINED = "both_declined"    # model declined, analyst declined too
    NO_RECOMMENDATION = "no_recommendation"     # nothing to compare against


@dataclass(frozen=True)
class Label:
    """One analyst decision set against what the model recommended.

    `blind_reviewed` says the decision was made without the recommendation
    visible. It is false by default and never inferred: a label is contaminated
    unless someone recorded that it is not.
    """
    case_id: str
    parameter_code: str
    recommended_option: Optional[str]
    recommended_state: Optional[str]
    decided_option: Optional[str]
    decided_state: str
    decision: str
    model_confidence: Optional[float]
    citations: int = 0
    citations_verified: int = 0
    validation_failures: Sequence[str] = ()
    option_order: Sequence[str] = ()
    blind_reviewed: bool = False
    decided_at: str = ""

    @property
    def outcome(self) -> Outcome:
        model_answered = self.recommended_state == "answered" \
            and self.recommended_option is not None
        analyst_answered = self.decided_state == "answered" \
            and self.decided_option is not None
        if self.recommended_state is None:
            return Outcome.NO_RECOMMENDATION
        if model_answered and analyst_answered:
            return (Outcome.AGREED if self.recommended_option == self.decided_option
                    else Outcome.CHANGED)
        if not model_answered and analyst_answered:
            return Outcome.ANSWERED_A_DECLINE
        if model_answered and not analyst_answered:
            return Outcome.DECLINED_A_RECOMMENDATION
        return Outcome.BOTH_DECLINED

    @property
    def option_distance(self) -> Optional[int]:
        """How far apart the two options are in the configured order.

        One step off is a different failure from three steps off, and an average
        that mixes them says less than it appears to.
        """
        if self.outcome is not Outcome.CHANGED:
            return None
        order = list(self.option_order)
        try:
            return abs(order.index(self.recommended_option)
                       - order.index(self.decided_option))
        except ValueError:
            return None


@dataclass
class Totals:
    labels: int = 0
    comparable: int = 0               # both sides answered
    agreed: int = 0
    changed: int = 0
    answered_a_decline: int = 0
    declined_a_recommendation: int = 0
    both_declined: int = 0
    no_recommendation: int = 0
    citations: int = 0
    citations_verified: int = 0
    labels_with_a_downgrade: int = 0
    distance_sum: int = 0
    distance_counted: int = 0

    @property
    def agreement(self) -> Optional[float]:
        """Over comparable labels only.

        Counting a decline as a disagreement would punish the model for the one
        behaviour the design wants most: declining when the evidence is not
        there. Counting it as agreement would hide an over-declining model. So
        declines are reported as their own categories and excluded here.
        """
        if not self.comparable:
            return None
        return round(self.agreed / self.comparable, 4)

    @property
    def citation_validity(self) -> Optional[float]:
        if not self.citations:
            return None
        return round(self.citations_verified / self.citations, 4)

    @property
    def mean_option_distance(self) -> Optional[float]:
        if not self.distance_counted:
            return None
        return round(self.distance_sum / self.distance_counted, 4)

    @property
    def decline_rate(self) -> Optional[float]:
        if not self.labels:
            return None
        declined = self.declined_a_recommendation + self.both_declined
        return round(declined / self.labels, 4)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "labels": self.labels, "comparable": self.comparable,
            "agreed": self.agreed, "changed": self.changed,
            "answered_a_decline": self.answered_a_decline,
            "declined_a_recommendation": self.declined_a_recommendation,
            "both_declined": self.both_declined,
            "no_recommendation": self.no_recommendation,
            "agreement": self.agreement,
            "citations": self.citations,
            "citations_verified": self.citations_verified,
            "citation_validity": self.citation_validity,
            "mean_option_distance": self.mean_option_distance,
            "decline_rate": self.decline_rate,
            "labels_with_a_downgrade": self.labels_with_a_downgrade,
        }


@dataclass
class ParameterMetrics:
    parameter_code: str
    all_labels: Totals = field(default_factory=Totals)
    blind_only: Totals = field(default_factory=Totals)

    def as_dict(self) -> Dict[str, Any]:
        return {"parameter_code": self.parameter_code,
                "all": self.all_labels.as_dict(),
                "blind": self.blind_only.as_dict()}


@dataclass
class EvalReport:
    set_id: str
    generated_at: str
    config_hashes: List[str] = field(default_factory=list)
    prompt_versions: List[str] = field(default_factory=list)
    model_ids: List[str] = field(default_factory=list)
    overall_all: Totals = field(default_factory=Totals)
    overall_blind: Totals = field(default_factory=Totals)
    per_parameter: List[ParameterMetrics] = field(default_factory=list)
    notch_impact: Dict[str, Any] = field(default_factory=dict)
    caveats: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "set_id": self.set_id, "generated_at": self.generated_at,
            "config_hashes": self.config_hashes,
            "prompt_versions": self.prompt_versions,
            "model_ids": self.model_ids,
            "overall": {"all": self.overall_all.as_dict(),
                        "blind": self.overall_blind.as_dict()},
            "per_parameter": [p.as_dict() for p in self.per_parameter],
            "notch_impact": self.notch_impact,
            "caveats": self.caveats,
        }


@dataclass
class Comparison:
    """The gate's answer. `passed` is false when anything regressed."""
    passed: bool
    regressions: List[str] = field(default_factory=list)
    improvements: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {"passed": self.passed, "regressions": self.regressions,
                "improvements": self.improvements, "notes": self.notes}
