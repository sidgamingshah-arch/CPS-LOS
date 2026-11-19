"""Frozen value types for the rating engine.

Everything here is immutable. FrozenConfig is a snapshot of one published model
version; the engine never reads a live config table.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Optional, Sequence


class ParamState(str, Enum):
    ANSWERED = "answered"
    NOT_APPLICABLE = "not_applicable"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class NaTreatment(str, Enum):
    PRO_RATA = "pro_rata"
    NEUTRAL_SCORE = "neutral_score"
    DISALLOWED = "disallowed"


class Group(str, Enum):
    FINANCIAL = "financial"
    NON_FINANCIAL = "non_financial"


class RuleType(str, Enum):
    KNOCKOUT = "knockout"
    CAP = "cap"
    NOTCH = "notch"


class ParamKind(str, Enum):
    AI_QUALITATIVE = "ai_qualitative"
    # Also AI-scored, but the task is measure-then-band rather than weigh-the-
    # evidence: extract the figures, compute, and map the result to exactly one
    # configured band. Kept distinct from AI_QUALITATIVE because the prompt is
    # a different shape and because calling a leverage ratio "qualitative" on
    # screen would mislead the person reading it.
    AI_MEASUREMENT = "ai_measurement"
    ANALYST = "analyst"
    NUMERIC_DERIVED = "numeric_derived"
    CATEGORICAL = "categorical"

    @property
    def ai_scored(self) -> bool:
        return self in (ParamKind.AI_QUALITATIVE, ParamKind.AI_MEASUREMENT)


@dataclass(frozen=True)
class AnswerOption:
    code: str
    description: str
    score: float


@dataclass(frozen=True)
class SubParameter:
    """A named dimension a parameter is reasoned across, with its weight.

    SCAFFOLDING, NOT ARITHMETIC. The engine never sees a sub-parameter score:
    it scores the parameter's chosen option, as it always has. These exist so
    the prompt can ask the model to work through named dimensions instead of
    forming one impression, and by decision they are neither stored per
    dimension nor overridable. That decision has a consequence worth naming:
    the reasoning behind a recommendation survives only in its rationale text,
    not as data an auditor can pivot on.
    """
    code: str
    name: str
    weight: float
    measurement: str = ""


@dataclass(frozen=True)
class Measurement:
    """What an AI-scored measurement parameter measures, in the methodology's
    own words.

    Deliberately NOT the `formula` / `required_accounts` / `basis` fields on
    Parameter, which look like the same thing and are not:

    - `Parameter.formula` names a function in the ratio registry and is
      executed. This `formula` is prose a model reads.
    - `Parameter.required_accounts` holds CANONICAL chart-of-accounts codes,
      and the financial extraction gates demand every one of them from the
      submission. These `inputs` are the methodology document's own account
      names, which are not canonical and must not be demanded of anybody.
    - `Parameter.basis` means standalone versus consolidated, and the engine
      requires one basis across a model. This `period` is the time basis --
      "latest three years", "+1 projection only" -- and legitimately differs
      per parameter.

    Reusing those three fields would have made every measurement parameter's
    account names a hard requirement of the financial submission, and turned
    nine different time bases into nine conflicting consolidation bases.
    """
    formula: str = ""
    inputs: Sequence[str] = ()
    period: str = ""

    @property
    def stated(self) -> bool:
        return bool(self.formula or self.inputs or self.period)


def _as_decimal(value):
    """str() first: Decimal(0.1) is not 0.1, and a band boundary read from JSON
    as a float would shift the threshold in the last places."""
    from decimal import Decimal
    return Decimal(str(value))


@dataclass(frozen=True)
class Band:
    """One band on a numeric value, with its UPPER bound and how it closes.

    Exactly one of `max_exclusive` and `max_inclusive` is set; both None means
    the open top band, which every band list must end with.

    BOTH FORMS EXIST BECAUSE REAL METHODOLOGIES USE BOTH, sometimes in the same
    document. The SME REM states interest coverage as ">=4.5 and <6.95" --
    [lower, upper), which is `max_exclusive` -- and operating margin as ">1.84%
    and <=4.62%" -- (lower, upper], which is `max_inclusive`. Expressing the
    second with the first puts the value exactly ON a boundary in the wrong
    band. That is one notch on a real borrower, and it is invisible unless the
    figure lands precisely on the threshold, which is exactly when a rounded
    figure from a statement does.
    """
    max_exclusive: Optional[float] = None
    max_inclusive: Optional[float] = None
    option_code: str = ""

    def __post_init__(self):
        if self.max_exclusive is not None and self.max_inclusive is not None:
            raise ValueError(
                "band %r sets both max_exclusive and max_inclusive; a band has "
                "one upper bound" % self.option_code)

    @property
    def open_top(self) -> bool:
        return self.max_exclusive is None and self.max_inclusive is None

    def contains(self, value) -> bool:
        """Whether a value at or below this band's upper bound falls in it.

        Called in band order, so "at or below" is all that is needed: an
        earlier band already claimed anything lower.
        """
        if self.open_top:
            return True
        if self.max_exclusive is not None:
            return value < _as_decimal(self.max_exclusive)
        return value <= _as_decimal(self.max_inclusive)


@dataclass(frozen=True)
class Parameter:
    parameter_code: str
    parameter_name: str
    kind: ParamKind
    weight: float
    # The mirror of allow_not_applicable, carried for display. The ENGINE
    # reads allow_not_applicable and only that; `validate` refuses a config
    # where the two disagree, which is what keeps this honest rather than
    # decorative.
    mandatory: bool = True
    allow_not_applicable: bool = False
    answer_options: Sequence[AnswerOption] = ()
    # numeric_derived only
    formula: Optional[str] = None
    formula_version: Optional[int] = None
    required_accounts: Sequence[str] = ()
    basis: Optional[str] = None
    bands: Sequence[Band] = ()
    # ai_measurement only: what to measure, in prose. See Measurement for why
    # this is not the three fields above.
    measurement: Optional["Measurement"] = None
    # Dimensions for the prompt. Never scored here -- see SubParameter.
    sub_parameters: Sequence[SubParameter] = ()
    # A MULTIPLIER does not contribute a weighted score. Its chosen option's
    # score multiplies the named node or scorecard instead, which is how the
    # REM models accounting quality, contingent liabilities and liquidity.
    multiplier_target: Optional[str] = None
    # Set when this slot REUSES a parameter defined in another silo, at this
    # silo's own weight. One decision answers both slots.
    referenced_from: Optional[str] = None

    @property
    def is_multiplier(self) -> bool:
        return self.multiplier_target is not None

    def option(self, code: str) -> AnswerOption:
        for opt in self.answer_options:
            if opt.code == code:
                return opt
        raise KeyError(
            "option %r is not an active option of %s" % (code, self.parameter_code)
        )

    @property
    def option_codes(self) -> frozenset:
        return frozenset(o.code for o in self.answer_options)


@dataclass(frozen=True)
class Silo:
    code: str
    name: str
    group: Group
    weight: float
    parameters: Sequence[Parameter]
    na_treatment: NaTreatment = NaTreatment.PRO_RATA
    na_neutral_score: Optional[float] = None
    min_answered_weight_pct: float = 0.0


@dataclass(frozen=True)
class Node:
    """One level of a weighted roll-up.

    A node is either a LEAF -- naming a silo or another scorecard -- or a
    parent with children. `key` names it for reporting and is what a multiplier
    targets.

    WHY A TREE AT ALL. The two-level financial/non-financial split covers a
    scorecard whose groups are exactly those two. The SME model's five company
    silos are peers, one of which (financial risk) splits again into past,
    future and flexibility. A tree says that without pretending it is a group.
    """
    weight: float
    key: str = ""
    silo: Optional[str] = None
    scorecard: Optional[str] = None
    children: Sequence["Node"] = ()

    @property
    def is_leaf(self) -> bool:
        return not self.children


@dataclass(frozen=True)
class Scorecard:
    """A named roll-up. `when` gates whether it applies to this case at all.

    More than one exists because a project rating is not a variant of a company
    rating -- it is a second assessment of a different thing, blended with the
    first only when there is a project.
    """
    code: str
    root: Node
    when: Optional[Mapping[str, Any]] = None
    note: str = ""


@dataclass(frozen=True)
class Rule:
    id: str
    type: RuleType
    when: Mapping[str, Any]
    action: Mapping[str, Any]
    precedence: int = 0


@dataclass(frozen=True)
class Grade:
    grade: str
    min_score: float
    # OPTIONAL, because a methodology may not publish one. Reporting None is
    # honest; inventing a number and calling it a probability of default is not.
    pd: Optional[float] = None
    # A band of grades a cap can target as a whole -- "cap at Sub-Investment"
    # is a rule the REM states without naming a grade.
    category: Optional[str] = None


@dataclass(frozen=True)
class OverridePolicy:
    max_notches_up: int = 0
    max_notches_down: int = 0
    reason_codes: Sequence[str] = ()


@dataclass(frozen=True)
class FrozenConfig:
    model_code: str
    version: int
    config_hash: str
    silos: Sequence[Silo]
    financial_weight: float
    non_financial_weight: float
    scale: Sequence[Grade]          # ordered best -> worst
    rule_pipeline: Sequence[Rule] = ()
    override_policy: OverridePolicy = field(default_factory=OverridePolicy)
    # ── the tree path ────────────────────────────────────────────────────
    # Empty means the two-level group path, unchanged. Non-empty replaces
    # steps 3 and 4 with a recursive roll-up over these scorecards.
    scorecards: Sequence[Scorecard] = ()
    # How the base score is chosen from the scorecards that apply:
    # {"select": "first_applicable" | "min" | "max", "of": [codes]}
    primary: Mapping[str, Any] = field(default_factory=dict)
    # "inclusive": a grade needs score >= min_score. "exclusive": score >
    # min_score, which is what a scale written as min_score_exclusive means.
    # The difference lands on exactly the round numbers scores sit on.
    score_bound: str = "inclusive"
    # The top of the scale. Multipliers above 1.0 can push a score past it, and
    # a score outside the scale has no grade.
    score_max: Optional[float] = None
    # Silos the config marks hidden, kept for the record and NOT scored.
    #
    # Hiding happens in the FREEZER, not here: a hidden silo is absent from
    # `silos`, from every node that named it, and from `primary`, so nothing in
    # the engine has to remember to skip it. This carries the codes so the UI
    # can say what is not being scored -- an invisible omission is worse than a
    # visible one.
    hidden_silos: Sequence[str] = ()
    hidden_note: str = ""

    # -- grade helpers: index 0 is the best grade -------------------------
    def grade_index(self, grade: str) -> int:
        for i, g in enumerate(self.scale):
            if g.grade == grade:
                return i
        raise KeyError("grade %r not in scale" % grade)

    def grade_for_score(self, score: float) -> str:
        exclusive = self.score_bound == "exclusive"
        for g in self.scale:                      # scale is ordered best first
            if (score > g.min_score) if exclusive else (score >= g.min_score):
                return g.grade
        return self.scale[-1].grade

    def pd_for(self, grade: str) -> Optional[float]:
        return self.scale[self.grade_index(grade)].pd

    def category_of(self, grade: str) -> Optional[str]:
        return self.scale[self.grade_index(grade)].category

    def worst_of_category(self, category: str) -> Optional[str]:
        """The worst grade still inside a category -- what "cap at
        Sub-Investment" means: no better than the top of that band."""
        for g in self.scale:
            if g.category == category:
                return g.grade
        return None

    def silo(self, code: str) -> Silo:
        for s in self.silos:
            if s.code == code:
                return s
        raise KeyError("unknown silo %r" % code)

    def scorecard(self, code: str) -> Scorecard:
        for s in self.scorecards:
            if s.code == code:
                return s
        raise KeyError("unknown scorecard %r" % code)

    def shift(self, grade: str, notches: int) -> str:
        """Positive notches improve the grade; negative worsen it."""
        idx = self.grade_index(grade) - notches
        idx = max(0, min(len(self.scale) - 1, idx))
        return self.scale[idx].grade

    def parameter(self, code: str) -> Parameter:
        """The parameter as DEFINED -- never a reused slot, whose only
        difference is the weight it carries in the silo that borrows it."""
        for silo in self.silos:
            for p in silo.parameters:
                if p.parameter_code == code and p.referenced_from is None:
                    return p
        for silo in self.silos:
            for p in silo.parameters:
                if p.parameter_code == code:
                    return p
        raise KeyError("unknown parameter %r" % code)

    @property
    def all_parameters(self):
        """Each parameter once, at its defining silo.

        Reused slots are excluded on purpose: this is what the review queue,
        the what-if matrix and materiality iterate, and a parameter listed
        twice would be asked of the analyst twice.
        """
        for silo in self.silos:
            for p in silo.parameters:
                if p.referenced_from is None:
                    yield silo, p

    @property
    def scoring_slots(self):
        """Every (silo, parameter) pair that CONTRIBUTES a score, reused slots
        included. Only the engine's silo roll-up wants this."""
        for silo in self.silos:
            for p in silo.parameters:
                yield silo, p


@dataclass(frozen=True)
class ParameterAnswer:
    state: ParamState
    option_code: Optional[str] = None
    source: str = "analyst"        # analyst | engine | ai_accepted


@dataclass(frozen=True)
class Override:
    notches: int
    reason_code: str
    requested_by: str
    approved_by: str


@dataclass(frozen=True)
class ScorecardInputs:
    answers: Mapping[str, ParameterAnswer]
    rule_variables: Mapping[str, Any] = field(default_factory=dict)
    override: Optional[Override] = None


@dataclass(frozen=True)
class Step:
    step: int
    name: str
    rule_id: Optional[str]
    inputs: Mapping[str, Any]
    before: Any
    after: Any


@dataclass(frozen=True)
class Blocker:
    code: str
    detail: str


@dataclass(frozen=True)
class RatingResult:
    base_score: Optional[float]
    base_grade: Optional[str]
    final_grade: Optional[str]
    pd: Optional[float]
    silo_scores: Mapping[str, Optional[float]]
    group_scores: Mapping[str, Optional[float]]
    steps: Sequence[Step]
    blockers: Sequence[Blocker]
    # Each scorecard that applied, and each node inside it. Empty on the
    # two-level path.
    scorecard_scores: Mapping[str, Optional[float]] = field(default_factory=dict)
    node_scores: Mapping[str, Optional[float]] = field(default_factory=dict)
    # Computed values a RULE may read: silo and scorecard scores and grades.
    # This is what lets a guardrail compare two silos' grades, which no
    # condition over parameter answers can express.
    variables: Mapping[str, Any] = field(default_factory=dict)

    @property
    def publishable(self) -> bool:
        return not self.blockers
