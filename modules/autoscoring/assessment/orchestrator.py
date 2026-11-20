"""Per-case assessment orchestration.

Two things here are load-bearing beyond the obvious loop:

`AssessmentMode.MANUAL` runs the whole pipeline with no LLM call at all -- every
parameter is analyst-answered. That is what gives model risk a repeatable way to
reproduce any rating with the AI layer switched off, replacing what an AI-free
build phase would have provided once.

materiality() re-runs the pure engine with a parameter flipped to its adjacent
option, and reports how many notches the final rating moves. Review is sorted by
that, not by the model's self-reported confidence: an LLM's confidence tracks
fluency rather than correctness, so gating on it would under-review exactly the
confident-and-wrong cases. This is cheap only because compute() is pure.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ledger.store import CaseLedger
from rating_engine import compute
from rating_engine.models import (
    FrozenConfig, Parameter, ParameterAnswer, ParamState, ScorecardInputs,
)

from . import retrieval
from .llm import LLMClient, LLMResponse
from .prompts import (
    PROMPT_TEMPLATE_VERSION, RESPONSE_SCHEMA, compose_system_prompt,
    policy_fingerprint, prompt_hash, render_parameter_prompt,
)
from .validation import ValidationOutcome, validate_assessment


class AssessmentMode(str, Enum):
    AI_ASSISTED = "ai_assisted"
    MANUAL = "manual"          # no LLM call is made, at all


@dataclass
class ParameterAssessment:
    parameter_code: str
    state: ParamState
    recommended_option: Optional[str]
    rationale: str
    cited_evidence_ids: List[str] = field(default_factory=list)
    polarity: Dict[str, str] = field(default_factory=dict)
    failures: List[str] = field(default_factory=list)
    signals: List[str] = field(default_factory=list)
    model_confidence: Optional[float] = None
    review_required: bool = True
    review_reasons: List[str] = field(default_factory=list)
    materiality_notches: int = 0
    resolution_span_notches: int = 0
    llm_model_id: Optional[str] = None
    llm_prompt_hash: Optional[str] = None
    evidence_offered: int = 0
    #: Admissible, allowed by the parameter's own filters, and still not shown
    #: because the prompt's evidence budget was reached. Recorded because
    #: "offered 80" on a case holding 2,400 admissible items is a true number
    #: that reads as the whole picture.
    evidence_withheld: int = 0
    # The exact composed system prompt this parameter was assessed under, so
    # the caller can register it as a versioned row rather than recording a
    # version string somebody remembered to bump.
    system_prompt: Optional[str] = None
    policy_version: Optional[int] = None
    policy_fingerprint: Optional[str] = None
    #: What chose this answer's context -- see retrieval.Offer.basis. None for
    #: a factor no model assessed, for which no retrieval ran.
    retrieval_basis: Optional[str] = None

    def as_answer(self) -> ParameterAnswer:
        return ParameterAnswer(state=self.state, option_code=self.recommended_option,
                               source="ai_accepted" if self.state is ParamState.ANSWERED
                               else "engine")


#: Parameters assessed at once. One HTTPS call each, so this is a concurrency
#: limit on the provider, not a thread count worth tuning for CPU. 10 keeps a
#: 63-parameter SME case inside a couple of minutes without pushing a default
#: rate limit; raise it only with the provider's limits in view, since a 429
#: storm costs more wall-clock in backoff than it saves in parallelism.
DEFAULT_CONCURRENCY = 10


def _page_context(case_ledger, items, grade=None) -> List[dict]:
    """The pages the offered items were taken from, one entry per page.

    ONE ENTRY PER PAGE, not per item: several evidence items commonly come off
    the same page, and repeating that page once per item is where the token
    cost of page context would actually have gone. The items sharing a page
    are listed on it so the model knows which id to cite when it quotes from
    the surrounding text.

    Ordered by (document, page) rather than by evidence id, because that is
    the order somebody reading the document would meet them in, and the
    context budget then truncates from the back of the document rather than
    from an arbitrary point.

    Reads only through the ledger, which is what enforces case scoping -- this
    module has no database access and is not about to acquire any.

    `grade(document_id, page_no)`, when given, is the page index's verdict on
    the page for the parameter in hand, carried as `priority` so the context
    budget spends itself on the pages a reader tagged before the rest.
    """
    by_page: dict = {}
    for item in items:
        try:
            ref = case_ledger.source_ref(item.source_ref_id)
            text = case_ledger.page_text(item.source_ref_id)
        except (KeyError, ValueError):
            # A web-research item cites a URL rather than a page, and an
            # anchor can be missing. Neither is an error here: the item is
            # still offered with its own quote, it just has no page to show.
            continue
        if not text or ref.document_id is None or ref.page_no is None:
            continue
        key = (ref.document_id, ref.page_no)
        entry = by_page.setdefault(key, {
            "document_id": ref.document_id, "page_no": ref.page_no,
            "text": text, "items": [], "quotes": [],
            "priority": grade(ref.document_id, ref.page_no) if grade else 0,
        })
        entry["items"].append(item.id)
        entry["quotes"].append(item.verbatim_quote)
    return [by_page[key] for key in sorted(by_page)]


def assess_case(
    config: FrozenConfig,
    raw_config: Mapping[str, Any],
    case_ledger: CaseLedger,
    borrower_name: str,
    assessment_date: str,
    client: Optional[LLMClient] = None,
    mode: AssessmentMode = AssessmentMode.AI_ASSISTED,
    numeric_answers: Optional[Mapping[str, ParameterAnswer]] = None,
    analyst_answers: Optional[Mapping[str, ParameterAnswer]] = None,
    rule_variables: Optional[Mapping[str, Any]] = None,
    max_workers: int = DEFAULT_CONCURRENCY,
    page_index=None,
    only: Optional[Sequence[str]] = None,
) -> Dict[str, ParameterAssessment]:
    """Assess every AI-eligible parameter. Numeric and analyst parameters pass through.

    `page_index` is the case's index of which pages bear on which question
    (assessment/page_index.py). It changes which evidence and pages a
    parameter is shown when there is more than fits, and nothing else.

    `only`, when given, is the set of parameter codes to assess; every other
    parameter is left out of the result entirely and costs no call. Used by
    the CPS answers endpoint, which asks for the questions CPS maps and no
    others -- assessing (and paying for) the rest would answer questions
    nobody asked.
    """
    raw_params = _raw_parameters(raw_config)
    numeric_answers = dict(numeric_answers or {})
    analyst_answers = dict(analyst_answers or {})
    out: Dict[str, ParameterAssessment] = {}

    # A parameter REUSED ACROSS SILOS appears twice in `all_parameters`, and
    # the sequential loop wrote it twice with the last silo winning -- the silo
    # matters, because tier 2 may carry a per-silo prompt override. Run those
    # two writes concurrently and the winner becomes whichever call returns
    # first, so the same case could score differently on a re-run for no
    # reason a person could see.
    #
    # Deduplicated to the LAST occurrence, which is exactly what the
    # sequential version produced. Determinism is preserved rather than
    # traded for speed.
    wanted = None if only is None else set(only)
    work = {}
    for silo, param in config.all_parameters:
        if wanted is not None and param.parameter_code not in wanted:
            continue
        work[param.parameter_code] = (silo, param)

    jobs = []
    for code, (silo, param) in work.items():
        if param.kind.value == "numeric_derived":
            answer = numeric_answers.get(code)
            out[code] = _passthrough(code, answer, "resolved from confirmed financials")
            continue

        if param.kind.value == "analyst" or mode is AssessmentMode.MANUAL:
            answer = analyst_answers.get(code)
            note = ("manual mode: analyst-answered, no LLM call"
                    if mode is AssessmentMode.MANUAL else "analyst-entered parameter")
            out[code] = _passthrough(code, answer, note)
            continue
        jobs.append((silo, param))

    def one(silo, param) -> ParameterAssessment:
        code = param.parameter_code
        raw = raw_params[code]
        ev_config = raw.get("evidence") or {}
        # Filtered by the parameter's evidence block, then fitted to the
        # prompt's size budget -- one shared implementation with
        # assessment_service, so what the prompt shows and what the run
        # records cannot drift apart. See assessment/retrieval.py.
        offered = retrieval.offer(case_ledger, raw, assessment_date,
                                  index=page_index)
        admissible = offered.items

        # Composed per parameter, because tier 2 may carry a silo override --
        # so the system prompt is not a constant and the hash below covers the
        # policy as well as the parameter.
        system_prompt = compose_system_prompt(
            raw_config.get("prompt_policy"), silo.code)
        user_prompt = render_parameter_prompt(
            raw, borrower_name, assessment_date,
            [{"id": e.id, "kind": e.kind.value, "source_tier": int(e.source_tier),
              "doc_type": e.doc_type, "observed_date": e.observed_date,
              # What the fact describes, as distinct from when the document
              # was published. Extracted and stored since Call A existed, and
              # not passed to the prompt until now.
              "as_of_date": e.as_of_date,
              "verbatim_quote": e.verbatim_quote} for e in admissible],
            # Page context is built from the items the prompt SHOWS, not from
            # everything admissible: a <page> block naming evidence ids that
            # are not in the list above would point at ids the model never
            # saw, and the budget would be spent on pages for them.
            page_context=_page_context(
                case_ledger, admissible,
                grade=(lambda doc, page: page_index.grade(doc, page, code))
                if page_index else None),
            withheld=offered.withheld)
        phash = prompt_hash(system_prompt, user_prompt)

        if client is None:
            outcome = ValidationOutcome(
                ParamState.INSUFFICIENT_EVIDENCE, None,
                "no LLM client configured", failures=["no_client"])
            response = LLMResponse(None, "", "none", PROMPT_TEMPLATE_VERSION, phash)
        else:
            response = client.complete_json(
                system_prompt, user_prompt, RESPONSE_SCHEMA, phash,
                PROMPT_TEMPLATE_VERSION)
            outcome = validate_assessment(
                response.payload if response.ok else None, param, ev_config,
                [e.id for e in admissible], case_ledger, assessment_date)

        assessment = ParameterAssessment(
            parameter_code=code, state=outcome.state,
            recommended_option=outcome.option_code, rationale=outcome.rationale,
            cited_evidence_ids=outcome.cited_evidence_ids,
            polarity=dict(outcome.polarity),
            failures=outcome.failures + ([response.error] if response.error else []),
            signals=outcome.signals, model_confidence=outcome.model_confidence,
            llm_model_id=response.model_id, llm_prompt_hash=phash,
            evidence_offered=len(admissible),
            evidence_withheld=offered.withheld,
            system_prompt=system_prompt,
            policy_version=(raw_config.get("prompt_policy") or {}).get(
                "version"),
            policy_fingerprint=policy_fingerprint(
                raw_config.get("prompt_policy")),
            retrieval_basis=offered.basis)
        assessment.review_required, assessment.review_reasons = _review_decision(
            assessment, raw, outcome, len(admissible))
        return assessment

    # One call per parameter, and 63 of them on the SME model. Run serially at
    # ~20s each that is a twenty-minute wait for a single case, which is long
    # enough that people stop re-running an assessment they should re-run.
    #
    # Threads, not async: the calls are IO-bound on one HTTPS request each, the
    # client is stdlib urllib, and a thread pool needs no rewrite of anything
    # below it. The loop body touches nothing shared -- it reads the ledger and
    # the config and returns a value -- so the only shared state left is the
    # client's own usage counter, which is why AnthropicClient guards it.
    #
    # `workers <= 1` keeps the serial path rather than a pool of one: it is the
    # setting to reach for when debugging, and it makes the call order
    # reproducible.
    workers = max(1, int(max_workers))
    if workers == 1 or len(jobs) <= 1:
        for silo, param in jobs:
            out[param.parameter_code] = one(silo, param)
    else:
        with ThreadPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
            futures = {pool.submit(one, silo, param): param.parameter_code
                       for silo, param in jobs}
            for future in as_completed(futures):
                # No try/except: an exception here is a bug in our own code,
                # not a provider failure (those come back as an LLMResponse
                # carrying an error). Swallowing it would return a case scored
                # on fewer parameters than it claims, which is the failure this
                # codebase keeps finding and refusing.
                code = futures[future]
                out[code] = future.result()

    # Keyed by parameter code, so the assembled result does not depend on the
    # order the calls finished in.
    _attach_materiality(config, out, rule_variables or {})
    return out


# --------------------------------------------------------------------------
def _passthrough(code: str, answer: Optional[ParameterAnswer], note: str
                 ) -> ParameterAssessment:
    if answer is None:
        return ParameterAssessment(
            code, ParamState.INSUFFICIENT_EVIDENCE, None,
            "not answered", failures=["unanswered"], review_required=True,
            review_reasons=["unanswered"])
    return ParameterAssessment(
        code, answer.state, answer.option_code, note,
        review_required=answer.state is not ParamState.ANSWERED,
        review_reasons=[] if answer.state is ParamState.ANSWERED else ["not_answered"])


def _review_decision(assessment, raw, outcome, evidence_count):
    review = raw.get("review") or {}
    reasons: List[str] = []

    if review.get("human_review_required", True):
        reasons.append("policy: human review required")
    if assessment.state is ParamState.INSUFFICIENT_EVIDENCE:
        reasons.append("insufficient evidence")
    if outcome.unverified_quotes:
        reasons.append("quote not verified: %s" % ", ".join(outcome.unverified_quotes))
    for signal in outcome.signals:
        if signal.startswith("stale_evidence"):
            reasons.append("stale evidence (%s)" % signal.split(":", 1)[1])
        if signal == "contradiction_flagged":
            reasons.append("contradictory evidence flagged")
        if signal.startswith("sub_parameters_contradicted"):
            reasons.append("contradictory evidence on dimension(s) %s"
                           % signal.split(":", 1)[1])
    escalate = set(review.get("escalate_if_option_in") or ())
    if assessment.recommended_option in escalate:
        reasons.append("option %s requires senior review" % assessment.recommended_option)
    minimum = int((raw.get("evidence") or {}).get("minimum_evidence_items", 1))
    if evidence_count < minimum:
        reasons.append("only %d admissible item(s), %d required" % (evidence_count, minimum))
    return (bool(reasons), reasons)


def _attach_materiality(config, assessments, rule_variables):
    """Two different questions, kept as two different numbers.

    For an ANSWERED parameter: `materiality_notches` is how far the rating moves if
    the answer is one step wrong. That is the review-priority signal -- attention
    belongs where being wrong costs a notch.

    For an UNANSWERED one: `resolution_span_notches` is the spread between its best
    and worst possible option. An unanswered parameter has no "one step wrong", so
    reporting 0 materiality for it would say the opposite of the truth -- these are
    precisely the parameters whose resolution the rating is waiting on.
    """
    base_answers = {code: a.as_answer() for code, a in assessments.items()}
    base = compute(config, ScorecardInputs(base_answers, rule_variables))
    if base.final_grade is None:
        return
    base_idx = config.grade_index(base.final_grade)

    def probe_grade_index(code, answer):
        probe = dict(base_answers)
        probe[code] = answer
        result = compute(config, ScorecardInputs(probe, rule_variables))
        return (None if result.final_grade is None
                else config.grade_index(result.final_grade))

    for silo, param in config.all_parameters:
        code = param.parameter_code
        assessment = assessments.get(code)
        if assessment is None:
            continue
        codes = [o.code for o in param.answer_options]

        if assessment.state is ParamState.ANSWERED:
            try:
                pos = codes.index(assessment.recommended_option)
            except ValueError:
                continue
            worst = 0
            for neighbour in (pos - 1, pos + 1):
                if not 0 <= neighbour < len(codes):
                    continue
                idx = probe_grade_index(
                    code, ParameterAnswer(ParamState.ANSWERED, codes[neighbour]))
                if idx is not None:
                    worst = max(worst, abs(idx - base_idx))
            assessment.materiality_notches = worst
        else:
            indices = [probe_grade_index(code, ParameterAnswer(ParamState.ANSWERED, c))
                       for c in codes]
            indices = [i for i in indices if i is not None]
            if indices:
                assessment.resolution_span_notches = max(indices) - min(indices)


def _raw_parameters(raw_config: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    out = {}
    for silo in raw_config.get("silos", []):
        for param in silo.get("parameters", []):
            out[param["parameter_code"]] = param
    return out
