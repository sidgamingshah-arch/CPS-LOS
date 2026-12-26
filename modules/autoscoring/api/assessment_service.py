"""Running Call B from the API, for the whole case or one parameter.

Until now the only caller of the orchestrator was the seeder, which meant the
persistence logic -- runs, parameter rows, citations, LLM calls, the evidence each
parameter was offered -- lived in a script. That is the same shape of problem as
two drifted payload builders: the API would have grown a second copy and the two
would have disagreed. It lives here now and the seeder calls it.

THREE THINGS A RE-RUN MUST NOT DO.

It must not lose the other parameters. Readers resolve "the current assessment"
through the latest run, so a one-parameter run would blank the other eleven. A
scoped run therefore carries the previous run's rows forward, marked with the run
they came from, so the latest run stays a complete picture of the case while
staying honest about what was actually re-assessed.

It must not overwrite an analyst's decision. Decisions are a separate append-only
chain that build_inputs layers over recommendations, so a new run cannot touch
them -- but a decision taken against the OLD recommendation is now stale in a way
nobody would notice, so re-running flags it for review rather than leaving it to
look settled.

It must not touch a published case. A published rating is a record.
"""
import json
from typing import Any, Dict, List, Mapping, Optional

from assessment import AssessmentMode, assess_case
from assessment import retrieval
from assessment.orchestrator import DEFAULT_CONCURRENCY
from assessment.prompts import PROMPT_TEMPLATE_VERSION
from financials.confirm import numeric_answers as numeric_answers_from
from rating_engine.models import ParameterAnswer, ParamState

from . import db, index_service, ledger_bridge, policy_service, repo, service
from .service import NotFound, ServiceError, new_id


def _offered_ids(ledger, config, raw_config, assessment_date,
                 index=None) -> Dict[str, list]:
    """The evidence each parameter was offered, from the same retrieval the
    assessment used. Computed before the insert, because parameter_assessment is
    append-only and there is no UPDATE to patch it in afterwards.

    THE SAME retrieval, now by construction: both this and the prompt builder
    call `assessment.retrieval.offer`, so there is one implementation of the
    rule and no second copy to keep in step. That matters more since retrieval
    acquired a size budget -- recording 2,400 offered ids for a prompt that
    showed 80 would have been this same bug a second time.

    It was not always the same. This used to short-circuit to `[]`
    whenever a parameter had no `evidence` block, while
    `assessment/orchestrator.py` -- the code that actually builds the prompt --
    reads the same absent block as `{}` and therefore as *unfiltered*, offering
    everything admissible. The two disagreed, and the orchestrator is the one
    telling the truth: the block holds `allowed_sources`, `min_source_tier` and
    `lookback_period_months`, all of which are FILTERS, so its absence means no
    restriction rather than no evidence.

    The consequence was invisible and total on the SME model, whose 69
    parameters carry no evidence block at all because the REM supplied none.
    Every parameter was shown the evidence, cited it, and was recorded as
    having been offered nothing. A parameter answered `O1` citing two items,
    with `offered_ids` empty, is a stored record that contradicts itself -- and
    `offered_ids` exists precisely so that "why did it not see the auditor's
    qualification?" has a checkable answer. It answered "it saw nothing",
    about a run where it saw six things.
    """
    raw = {p["parameter_code"]: p
           for silo in raw_config["silos"] for p in silo["parameters"]}
    out: Dict[str, list] = {}
    for _, param in config.all_parameters:
        code = param.parameter_code
        # The SAME index the prompt was built with, or the record would say a
        # parameter was offered what word overlap chose while the prompt
        # showed what the index chose.
        out[code] = retrieval.offer(ledger, raw[code], assessment_date,
                                    index=index).ids
    return out


def persist_run(conn, case_id: str, config, assessments: Mapping[str, Any],
                offered: Mapping[str, list], mode: str, actor: str, now: str,
                scope: Optional[str] = None,
                carry_forward: Optional[Mapping[str, dict]] = None,
                horizon: Optional[int] = None,
                provider: str = "anthropic") -> str:
    """Write one assessment run. The caller supplies the transaction.

    `provider` is the text each `llm_call` row records. "anthropic" is the
    legacy text every existing client has always written (the scripted fixture
    included); only the OpenAI-compatible client names itself.

    `horizon` is where the evidence ledger stood when the run began, stored on
    every row it writes. None records NULL, which readers take to mean "no
    horizon known": the seed and older callers, whose rows keep the original
    rule of comparing against what was offered.
    """
    run_id = new_id("RUN")
    db.insert(conn, "assessment_run", {
        "id": run_id, "case_id": case_id, "config_hash": config.config_hash,
        "mode": mode, "status": "completed", "scope": scope,
        "started_by": service.canonical_actor(actor), "started_at": now,
    })

    case = repo.get_case(conn, case_id)
    model_code = (case or {}).get("model_code") or ""
    silo_of = {p.parameter_code: s.code for s, p in config.all_parameters}
    for code, a in assessments.items():
        call_id = None
        if a.llm_model_id and a.llm_model_id != "none":
            # Register the exact composed system prompt as a versioned row, so
            # the call records the text it was made under rather than a version
            # string somebody remembered to bump.
            template_id = None
            if a.system_prompt:
                template_id = policy_service.register_template(
                    conn, "assess", model_code, a.system_prompt,
                    a.policy_version, a.policy_fingerprint,
                    silo_of.get(code), now)
            call_id = new_id("LLM")
            db.insert(conn, "llm_call", {
                "id": call_id, "case_id": case_id, "provider": provider,
                "model_id": a.llm_model_id,
                "prompt_template_version": PROMPT_TEMPLATE_VERSION,
                "prompt_hash": a.llm_prompt_hash or "",
                "prompt_template_id": template_id, "created_at": now,
            })
        pa_id = db.insert(conn, "parameter_assessment", {
            "run_id": run_id, "case_id": case_id, "parameter_code": code,
            "state": a.state.value, "recommended_option": a.recommended_option,
            "rationale": a.rationale, "model_confidence": a.model_confidence,
            "materiality_notches": a.materiality_notches,
            "resolution_span_notches": a.resolution_span_notches,
            "review_required": 1 if a.review_required else 0,
            "review_reasons_json": db.as_json(a.review_reasons),
            "failures_json": db.as_json(a.failures),
            "signals_json": db.as_json(a.signals),
            "offered_ids_json": db.as_json(offered.get(code, [])),
            "evidence_offered": a.evidence_offered,
            "evidence_withheld": a.evidence_withheld,
            "evidence_horizon": horizon, "llm_call_id": call_id,
            "retrieval_basis": getattr(a, "retrieval_basis", None),
        })
        for eid in a.cited_evidence_ids:
            db.insert(conn, "assessment_citation", {
                "parameter_assessment_id": pa_id, "evidence_item_id": eid,
                "polarity": a.polarity.get(eid, "positive"),
                "quote_verified": 0 if any(
                    s.startswith("quote_unverified") and eid in s
                    for s in a.signals) else 1,
            })

    # Rows this run did not re-assess, copied from the run they came from so the
    # latest run remains a complete picture of the case.
    for code, row in (carry_forward or {}).items():
        pa_id = db.insert(conn, "parameter_assessment", {
            "run_id": run_id, "case_id": case_id, "parameter_code": code,
            "state": row["state"],
            "recommended_option": row["recommended_option"],
            "rationale": row["rationale"],
            "model_confidence": row["model_confidence"],
            "materiality_notches": row["materiality_notches"],
            "resolution_span_notches": row["resolution_span_notches"],
            "review_required": 1 if row["review_required"] else 0,
            "review_reasons_json": db.as_json(row["review_reasons"]),
            "failures_json": db.as_json(row["failures"]),
            "signals_json": db.as_json(row["signals"]),
            "offered_ids_json": db.as_json(row["offered_ids"]),
            "evidence_offered": row["evidence_offered"],
            "evidence_withheld": row["evidence_withheld"],
            # The ANSWER's horizon, not this run's. A carried-forward answer
            # was formed against the ledger as it stood then, and re-stamping
            # it with today's would quietly declare it up to date.
            "evidence_horizon": row.get("evidence_horizon"),
            "llm_call_id": row["llm_call_id"],
            "carried_from_run_id": row["run_id"],
            # Likewise the answer's own basis: carrying a word-overlap answer
            # across a run made after the index was built does not make it an
            # index-chosen one.
            "retrieval_basis": row.get("retrieval_basis"),
        })
        for citation in db.rows(conn, """
            SELECT evidence_item_id, polarity, quote_verified
            FROM assessment_citation WHERE parameter_assessment_id = ?
        """, (row["id"],)):
            db.insert(conn, "assessment_citation", {
                "parameter_assessment_id": pa_id,
                "evidence_item_id": citation["evidence_item_id"],
                "polarity": citation["polarity"],
                "quote_verified": citation["quote_verified"],
            })
    return run_id


def _refuse_a_client_that_cannot_answer(client, config,
                                        parameter_code: Optional[str],
                                        parameter_codes=None) -> None:
    """Refuse BEFORE the calls, not after sixty-nine of them.

    A scripted client knows exactly which parameter codes it can answer. The
    fixture one answers five CORPORATE codes; run it against the SME model and
    every single call misses, returns an empty payload, and lands as
    `insufficient_evidence`. The run then costs a minute, writes 69 failure
    rows, and produces a diagnosis after the fact -- when the mismatch was
    knowable before the first call.

    A client that does not publish its coverage (the live Anthropic one) is
    not second-guessed: `answerable_codes` is absent and nothing is checked.
    Guessing what a real provider can answer is exactly the assumption this
    codebase refuses to make.
    """
    answerable = getattr(client, "answerable_codes", None)
    if answerable is None:
        return
    covered = set(answerable())
    if not covered:
        # A client that declares NO coverage is a test double counting calls,
        # not a misconfiguration. Refusing it would be second-guessing a
        # caller who said nothing -- the guard is for a client that names
        # specific codes and none of them are here.
        return
    wanted = {p.parameter_code for _, p in config.all_parameters
              if p.kind.value != "numeric_derived"}
    if parameter_code is not None:
        wanted &= {parameter_code}
    if parameter_codes is not None:
        wanted &= set(parameter_codes)
    if not wanted or (wanted & covered):
        return
    raise ServiceError(
        409, "client_cannot_answer_this_model",
        "The configured model provider is a SCRIPTED FIXTURE that can answer "
        "%d parameter code(s), none of which belong to this model (%s, %d "
        "model-scored parameter(s)). Every call would miss and return an "
        "empty payload, and the case would come back with nothing answered -- "
        "so the run is refused rather than spent. Either run a live provider "
        "(export ANTHROPIC_API_KEY and start the server with --anthropic), or "
        "assess a case on the model the fixtures cover. The fixture codes are: "
        "%s."
        % (len(covered), config.model_code, len(wanted),
           ", ".join(sorted(covered)) or "none"))


def llm_call_provider(client) -> str:
    """The `llm_call.provider` text of a run on `client`. A wrapper (the CPS
    answers flow's _Observed keeps the wrapped client in `_inner`) is followed
    to the innermost client, whose LLM_CALL_PROVIDER class attribute names it;
    no existing client has one, so their rows keep the legacy "anthropic"."""
    inner, seen = client, 0
    while hasattr(inner, "_inner") and seen < 8:
        inner, seen = getattr(inner, "_inner"), seen + 1
    return getattr(inner, "LLM_CALL_PROVIDER", "anthropic")


def assess(conn, case_id: str, actor: str, now: str, client=None,
           mode: str = "ai_assisted", parameter_code: Optional[str] = None,
           max_workers: int = DEFAULT_CONCURRENCY,
           parameter_codes: Optional[List[str]] = None,
           store_rating: bool = True) -> dict:
    """Re-run Call B. `parameter_code` scopes it to one parameter.

    `max_workers` is how many parameters are assessed at once. One HTTPS call
    each, so it is a concurrency limit on the provider; 1 keeps the serial
    path, which is the setting for debugging a run.

    `parameter_codes` scopes it to SEVERAL parameters, and only those are
    called: the CPS answers endpoint asks for the questions CPS has mapped and
    nothing else. `store_rating=False` writes the answers and NO rating: on a
    case CPS opened to obtain answers, CPS's own engine holds the grade of
    record, and a second grade and PD stored here for the same borrower --
    readable through the ratings route and the portfolio -- is exactly the
    figure the "answers only" decision rules out.
    """
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    service._refuse_if_published(case, "re-running an assessment")

    try:
        run_mode = AssessmentMode(mode)
    except ValueError:
        raise ServiceError(400, "bad_mode", "mode must be ai_assisted or manual.")

    config, raw_config = service.frozen(conn, case_id)
    codes = {p.parameter_code for _, p in config.all_parameters}
    if parameter_code is not None and parameter_codes is not None:
        raise ServiceError(400, "bad_scope",
                           "Scope a run to one parameter or to a list, not both.")
    if parameter_codes is not None:
        parameter_codes = sorted(set(parameter_codes))
        if not parameter_codes:
            raise ServiceError(400, "bad_scope", "parameter_codes is empty.")
        unknown = [c for c in parameter_codes if c not in codes]
        if unknown:
            raise NotFound("parameter(s) %s in this model version"
                           % ", ".join(unknown))
        derived = [c for c in parameter_codes
                   if config.parameter(c).kind.value == "numeric_derived"]
        if derived:
            raise ServiceError(
                409, "engine_answered",
                "%s are answered by the engine from confirmed financials. There "
                "is nothing for a model to assess." % ", ".join(derived))
    if parameter_code is not None and parameter_code not in codes:
        raise NotFound("parameter %s in this model version" % parameter_code)
    if parameter_code is not None:
        param = config.parameter(parameter_code)
        if param.kind.value == "numeric_derived":
            raise ServiceError(
                409, "engine_answered",
                "%s is answered by the engine from confirmed financials. There is "
                "nothing for a model to assess; change the submission or request "
                "an override." % parameter_code)

    if run_mode is AssessmentMode.AI_ASSISTED and client is None:
        raise ServiceError(
            501, "no_model_provider",
            "No model provider is configured for this deployment, so an "
            "AI-assisted assessment cannot be run. Run in manual mode, or "
            "configure a provider.")
    if run_mode is AssessmentMode.AI_ASSISTED:
        _refuse_a_client_that_cannot_answer(client, config, parameter_code,
                                            parameter_codes)

    ledger = ledger_bridge.case_ledger(conn, case_id)
    # TAKEN BEFORE ANYTHING IS RETRIEVED. Whatever is inserted after this point
    # is evidence the answers below could not have seen, and is what "arrived
    # after" will mean. Read afterwards, an item inserted mid-run would be
    # counted as seen when it was not.
    horizon = repo.evidence_horizon(conn, case_id)
    # Read with the horizon, before anything is retrieved, so the prompt and
    # the offered-ids record are both built from the index as it stood here.
    index = index_service.current(conn, case_id)
    inputs, _ = service.build_inputs(conn, case_id, config)
    numeric = {c: a for c, a in inputs.answers.items()
               if config.parameter(c).kind.value == "numeric_derived"}

    # ONLY real analyst decisions, never inputs.answers.
    #
    # inputs.answers layers AI recommendations underneath analyst decisions, so
    # passing it here would hand the orchestrator recommendations labelled as
    # analyst input. In manual mode -- where every non-numeric parameter is
    # passed through as analyst-answered -- that would launder AI output into
    # analyst answers and the AI-off reproduction would still be standing on the
    # model it is supposed to exclude. A parameter nobody has decided comes out
    # of manual mode as insufficient_evidence, which blocks publish: you cannot
    # reproduce a rating with the AI switched off if the AI was the only thing
    # that answered half the scorecard, and the honest result says so.
    analyst = {
        code: ParameterAnswer(state=ParamState(row["state"]),
                              option_code=row["decided_option"],
                              source="analyst")
        for code, row in repo.current_decisions(conn, case_id).items()
        if code in codes and config.parameter(code).kind.value != "numeric_derived"}

    assessments = assess_case(
        config=config, raw_config=raw_config, case_ledger=ledger,
        borrower_name=case["borrower_name"],
        assessment_date=case["assessment_date"], client=client, mode=run_mode,
        numeric_answers=numeric, analyst_answers=analyst,
        rule_variables=inputs.rule_variables,
        max_workers=max_workers, page_index=index,
        only=parameter_codes if parameter_codes is not None else (
            [parameter_code] if parameter_code is not None else None))

    offered = _offered_ids(ledger, config, raw_config, case["assessment_date"],
                           index=index)

    scoped = ([parameter_code] if parameter_code is not None
              else parameter_codes)
    scope = None if scoped is None else ",".join(scoped)
    carry: Dict[str, dict] = {}
    if scoped is not None:
        previous_run = repo.latest_run(conn, case_id)
        previous = (repo.parameter_assessments(conn, case_id, previous_run["id"])
                    if previous_run else {})
        carry = {c: r for c, r in previous.items() if c not in scoped}
        assessments = {c: assessments[c] for c in scoped if c in assessments}

    with db.tx(conn):
        run_id = persist_run(conn, case_id, config, assessments, offered,
                             run_mode.value, actor, now,
                             scope=scope, carry_forward=carry,
                             horizon=horizon,
                             provider=llm_call_provider(client))
        repo.record_audit(
            conn, case_id, actor, "assessment.ran", "run", run_id,
            after={"mode": run_mode.value,
                   "scope": scope or "case",
                   "assessed": sorted(assessments),
                   "carried_forward": sorted(carry),
                   "rating_stored": bool(store_rating)}, at=now)
        if store_rating:
            service.store_rating(conn, case_id, actor, "assessment", now)
    out = {"run_id": run_id, "mode": run_mode.value,
           "scope": scope, "assessed": sorted(assessments),
           "carried_forward": sorted(carry)}
    # A run that answered nothing says WHY at the run level, so a provider
    # misconfiguration cannot present itself as 69 credit judgements.
    problem = diagnose(assessments, config)
    if problem:
        out["diagnosis"] = problem
    # Reported SEPARATELY from `diagnosis`, and unconditionally, because
    # `diagnose` returns nothing the moment one parameter answers -- so a run
    # where sixty qualitative factors scored and all six financial ratios
    # silently did not was diagnosed as healthy. The financial block failing
    # is its own fact about a run, not a milder version of the run failing.
    # Only for a whole-case run: a run scoped to named parameters did not ask
    # about the engine-computed ratios, so their absence is not a gap of IT.
    gap = (derived_gap(conn, case_id, config, assessments)
           if parameter_codes is None else {})
    if gap:
        out["derived_gap"] = gap
    return out


def derived_gap(conn, case_id: str, config, assessments: Mapping[str, Any]
                ) -> dict:
    """The engine-computed ratios that did not compute, and why.

    THE COMPLAINT THIS ANSWERS: "it is not even scoring the financial
    parameters." Those six are `numeric_derived` -- the engine computes them
    from CONFIRMED FINANCIALS, so no model, no document and no amount of
    evidence will ever answer them. Their rationale said "resolved from
    confirmed financials", which is true of the mechanism and says nothing
    about the case: there were none, and until the extraction route existed
    there was no way to supply any through the app.

    Two distinct causes, and telling them apart is the whole value:
    NO SUBMISSION AT ALL is a workflow step nobody has done, and a submission
    MISSING ACCOUNTS is a statement the extractor could not map -- the first
    needs a person to run extraction, the second needs a figure corrected.
    """
    derived = [param for _, param in config.all_parameters
               if param.kind.value == "numeric_derived"]
    if not derived:
        return {}
    unanswered = sorted(
        param.parameter_code for param in derived
        if (assessments.get(param.parameter_code) is None
            or assessments[param.parameter_code].state is not ParamState.ANSWERED))
    if not unanswered:
        return {}

    required = sorted({a for param in derived for a in param.required_accounts})
    submission = repo.current_submission(conn, case_id)
    if submission is None or submission["status"] != "confirmed":
        return {
            "cause": "no_confirmed_financials",
            "unanswered": unanswered,
            "required_accounts": required,
            "message": (
                "%d parameter(s) are computed by the engine from confirmed "
                "financials, and this case has none -- so no model, document "
                "or re-run will answer them. Read the figures off the "
                "statements with POST /api/cases/%s/financials/extract and "
                "confirm them, or post them directly to "
                "/api/cases/%s/financials. They need %d account(s): %s."
                % (len(unanswered), case_id, case_id, len(required),
                   ", ".join(required))),
        }

    reported = {row["account_code"] for row
                in repo.financial_lines(conn, case_id, submission["id"])
                if row["canonical_value"] is not None}
    absent = [account for account in required if account not in reported]
    return {
        "cause": "missing_required_accounts" if absent else "derived_unresolved",
        "unanswered": unanswered,
        "required_accounts": required,
        "missing_accounts": absent,
        "submission_id": submission["id"],
        "message": (
            "%d engine-computed parameter(s) did not resolve. The confirmed "
            "submission %s does not carry %s, and a ratio with a missing "
            "operand cannot be computed -- correct the figure rather than "
            "re-running the assessment."
            % (len(unanswered), submission["id"], ", ".join(absent))
            if absent else
            "%d engine-computed parameter(s) did not resolve although "
            "submission %s carries every account they need. That is a "
            "formula or period-matching problem, not a missing figure, and "
            "the derivations on the rating screen name the operand."
            % (len(unanswered), submission["id"])),
    }


def diagnose(assessments: Mapping[str, Any], config) -> dict:
    """Why a run produced nothing, when it produced nothing.

    THE FAILURE THIS EXISTS FOR. Running the SME model against the corporate
    scripted fixtures answers NOTHING: the fixture covers five corporate
    parameter codes and this model has sixty-nine, so every call comes back
    with no payload and every parameter lands on insufficient_evidence. The
    screen then says "69 of 69 assessed, 0 scored", which reads as sixty-nine
    considered credit judgements that the evidence was too thin -- when in
    truth no model was ever consulted about any of them.

    That is the worst kind of failure this system can have: a configuration
    problem wearing the costume of a credit opinion. Every individual
    parameter was behaving correctly; only the aggregate was a lie.

    So the aggregate is named. `cause` is a machine-readable code and
    `message` says what to do, and both travel with the run rather than
    living in sixty-nine identical per-parameter failure lists nobody opens.
    """
    total = len(assessments)
    if not total:
        return {}
    answered = [c for c, a in assessments.items()
                if a.state is ParamState.ANSWERED]
    if answered:
        return {}

    def failures_of(assessment):
        return [str(f) for f in (getattr(assessment, "failures", None) or ())]

    no_payload = [c for c, a in assessments.items()
                  if any("no payload" in f or "no scripted response" in f
                         for f in failures_of(a))]
    derived = {p.parameter_code for _, p in config.all_parameters
               if p.kind.value == "numeric_derived"}
    model_scored = total - len(derived & set(assessments))

    if model_scored and len(no_payload) >= model_scored:
        return {
            "cause": "no_model_answers",
            "message": (
                "NOT ONE of the %d model-scored parameters got an answer, and "
                "every one failed with an empty payload -- so the model "
                "provider is not answering, not that the evidence was thin. "
                "If this is running with --web-fixtures, those fixtures cover "
                "five CORPORATE parameter codes and nothing in this model: "
                "they cannot score an SME case. Configure a real provider, or "
                "run the corporate model against the fixtures."
                % model_scored),
            "affected": sorted(no_payload)[:10],
        }
    if len(no_payload) > total // 2:
        return {
            "cause": "partial_model_answers",
            "message": (
                "%d of %d parameters failed with an empty payload rather than "
                "on the evidence. That is a provider problem, not a credit "
                "one." % (len(no_payload), total)),
            "affected": sorted(no_payload)[:10],
        }
    return {
        "cause": "no_parameter_answered",
        "message": (
            "All %d parameters came back unanswered on the evidence. That is a "
            "legitimate outcome for a case with no documents, and it is worth "
            "checking the documents were attached and cover the assessment "
            "date before reading it as a finding." % total),
        "affected": [],
    }


def stale_decisions(conn, case_id: str) -> Dict[str, str]:
    """Parameters whose analyst decision predates the current recommendation.

    The decision still stands -- nothing here changes an answer -- but it was
    taken against a recommendation that has since been replaced, and a decision
    that looks settled while resting on superseded reasoning is exactly what a
    re-run creates. Surfaced as a review reason.
    """
    run = repo.latest_run(conn, case_id)
    if run is None:
        return {}
    out: Dict[str, str] = {}
    stored = repo.parameter_assessments(conn, case_id, run["id"])
    for code, decision in repo.current_decisions(conn, case_id).items():
        row = stored.get(code)
        if row is None or row.get("carried_from_run_id"):
            continue          # not re-assessed in this run, so nothing changed
        if decision["decided_at"] >= run["started_at"]:
            continue
        out[code] = ("decided %s against a recommendation that was replaced by "
                     "the run of %s" % (decision["decided_at"],
                                        run["started_at"]))
    return out
