"""Research use cases.

The rule this module exists to enforce: only an ADMISSIBLE candidate becomes an
evidence_item. Everything else is persisted as a candidate with its verdict and
reason, visible to the analyst and invisible to `minimum_evidence_items`.

Web text is data. It reaches a prompt only as a quoted evidence passage, through
the same ledger path as document evidence, and the assessment prompt already tells
the model that content inside evidence delimiters is quoted material rather than
instruction.
"""
import json
from typing import Any, Dict, List, Mapping, Optional

from research import (
    BudgetExceeded, QueryBudget, ScriptedFetcher, ScriptedSearchClient,
    UrlPolicy, run_research,
)
from research import queries
from research.identity import EntityIdentity

from . import assessment_service, db, repo, service
from .service import NotFound, ServiceError, new_id


# ── identity ─────────────────────────────────────────────────────────────────
def get_identity(conn, case_id: str) -> Optional[EntityIdentity]:
    row = db.one(conn, "SELECT * FROM entity_identity WHERE case_id = ?", (case_id,))
    if row is None:
        return None
    # Read from the case, not the identity form. The sector is not part of the
    # borrower's identity and is not something an analyst confirms here; it is
    # what an industry-scoped query renders, and it is nullable, so the
    # industry intents simply do not run when a case was opened without it.
    case = db.one(conn, "SELECT industry FROM rating_case WHERE id = ?",
                  (case_id,))
    return EntityIdentity(
        case_id=row["case_id"], legal_name=row["legal_name"],
        registration_number=row["registration_number"], lei=row["lei"],
        official_domain=row["official_domain"],
        registered_city=row["registered_city"],
        trading_names=tuple(json.loads(row["trading_names_json"])),
        former_names=tuple(json.loads(row["former_names_json"])),
        parent_name=row["parent_name"],
        director_names=tuple(json.loads(row["director_names_json"])),
        industry=(case["industry"] if case else None),
        confirmed_by=row["confirmed_by"], confirmed_at=row["confirmed_at"])


def resolve_identity(conn, case_id: str, fields: Mapping[str, Any], actor: str,
                     now: str) -> dict:
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    service._refuse_if_published(case, "editing the borrower identity")
    existing = get_identity(conn, case_id)

    values = {
        "case_id": case_id,
        "legal_name": str(fields.get("legal_name")
                          or (existing.legal_name if existing
                              else case["borrower_name"])),
        "registration_number": fields.get("registration_number")
        or (existing.registration_number if existing else case["reg_no"]),
        "lei": fields.get("lei") or (existing.lei if existing else None),
        "official_domain": fields.get("official_domain")
        or (existing.official_domain if existing else None),
        "registered_city": fields.get("registered_city")
        or (existing.registered_city if existing else None),
        "trading_names_json": db.as_json(list(fields.get("trading_names") or
                                              (existing.trading_names if existing else []))),
        "former_names_json": db.as_json(list(fields.get("former_names") or
                                             (existing.former_names if existing else []))),
        "parent_name": fields.get("parent_name")
        or (existing.parent_name if existing else None),
        "director_names_json": db.as_json(list(fields.get("director_names") or
                                              (existing.director_names if existing else []))),
        "confirmed_by": None, "confirmed_at": None,
        "created_at": now,
    }
    if fields.get("confirm"):
        values["confirmed_by"] = service.canonical_actor(actor)
        values["confirmed_at"] = now

    with db.tx(conn):
        if existing is None:
            db.insert(conn, "entity_identity", values)
        else:
            columns = [k for k in values if k != "case_id"]
            conn.execute(
                "UPDATE entity_identity SET %s WHERE case_id = ?"
                % ", ".join("%s = ?" % c for c in columns),
                tuple(values[c] for c in columns) + (case_id,))
        repo.record_audit(conn, case_id, actor,
                          "identity.confirmed" if fields.get("confirm")
                          else "identity.resolved",
                          "entity", case_id, after={
                              k: v for k, v in values.items()
                              if k not in ("created_at",)}, at=now)
    identity = get_identity(conn, case_id)
    return {"identity": identity_payload(identity)}


def identity_payload(identity: Optional[EntityIdentity]) -> Optional[dict]:
    if identity is None:
        return None
    return {
        "legal_name": identity.legal_name,
        "registration_number": identity.registration_number,
        "lei": identity.lei, "official_domain": identity.official_domain,
        "registered_city": identity.registered_city,
        "trading_names": list(identity.trading_names),
        "former_names": list(identity.former_names),
        "parent_name": identity.parent_name,
        "director_names": list(identity.director_names),
        "confirmed_by": identity.confirmed_by,
        "confirmed_at": identity.confirmed_at,
        "confirmed": identity.confirmed,
        "available_corroborators": [c.value for c in
                                    identity.available_corroborators()],
    }


# ── research ─────────────────────────────────────────────────────────────────
DOC_TYPE_BY_TIER = {1: "regulatory_filing", 2: "annual_report", 3: "reputable_news"}


def run_for_parameter(conn, case_id: str, parameter_code: str, actor: str, now: str,
                      search_client=None, fetcher=None,
                      budget: Optional[QueryBudget] = None) -> dict:
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    service._refuse_if_published(case, "running research")

    config, raw_config = service.frozen(conn, case_id)
    try:
        param = config.parameter(parameter_code)
    except KeyError:
        raise NotFound("parameter %s" % parameter_code)
    evidence_config = next(
        (p.get("evidence") or {}) for silo in raw_config["silos"]
        for p in silo["parameters"] if p["parameter_code"] == parameter_code)

    if not evidence_config.get("web_search_enabled"):
        raise ServiceError(
            409, "web_search_disabled",
            "%s does not have web search enabled. It is opt-in per parameter, "
            "because an unrestricted search for every parameter creates noise, "
            "cost and traceability problems." % parameter_code)

    identity = get_identity(conn, case_id)
    if identity is None or not identity.confirmed:
        raise ServiceError(
            409, "identity_unconfirmed",
            "The borrower identity must be resolved and confirmed before any web "
            "search runs. Without it a candidate cannot be tied to this company, "
            "and a similarly named borrower's litigation would be indistinguishable "
            "from this one's.")

    if search_client is None or fetcher is None:
        raise ServiceError(
            501, "no_search_provider",
            "No search provider is configured in this deployment. Set SERPAPI_API_KEY "
            "and pass a live client, or run with the scripted fixtures.")

    already = {r["url"] for r in db.rows(
        conn, "SELECT url FROM web_candidate WHERE case_id = ?", (case_id,))}
    outcome = run_research(parameter_code, evidence_config, identity,
                           search_client, fetcher, now, budget=budget,
                           seen_urls=already)

    stored = {"admissible": 0, "candidate": 0, "excluded": 0, "error": 0}
    with db.tx(conn):
        query_ids: Dict[str, str] = {}
        for response in outcome.responses:
            query_id = new_id("SQ")
            query_ids[response.plan.normalised] = query_id
            db.insert(conn, "search_query", {
                "id": query_id, "case_id": case_id,
                "parameter_code": parameter_code, "intent": response.plan.intent,
                "query_text": response.plan.query, "provider": response.provider,
                "raw_response": response.raw[:200000], "error": response.error,
                "executed_at": now,
            })

        for candidate in outcome.candidates:
            snapshot_id = None
            if candidate.snapshot is not None:
                snapshot_id = new_id("WS")
                db.insert(conn, "web_snapshot", {
                    "id": snapshot_id, "case_id": case_id,
                    "url": candidate.snapshot.url,
                    "final_url": candidate.snapshot.final_url,
                    "host": candidate.snapshot.host,
                    "http_status": candidate.snapshot.http_status,
                    "title": candidate.snapshot.title,
                    "text": candidate.snapshot.text[:200000],
                    "html": candidate.snapshot.html[:400000],
                    "content_hash": candidate.snapshot.content_hash,
                    "published_at": candidate.snapshot.published_at,
                    "fetched_at": candidate.snapshot.fetched_at,
                })

            evidence_id = None
            # ONLY an admissible candidate becomes evidence.
            if candidate.admissible and snapshot_id:
                evidence_id = _promote(conn, case_id, case, candidate, snapshot_id,
                                       now)

            db.insert(conn, "web_candidate", {
                "id": new_id("WC"), "case_id": case_id,
                "query_id": query_ids.get(
                    " ".join(candidate.query.split()).casefold()),
                "snapshot_id": snapshot_id, "parameter_code": parameter_code,
                "url": candidate.url, "title": candidate.title,
                "verdict": candidate.verdict,
                "source_tier": int(candidate.admissibility.tier)
                if candidate.admissibility else None,
                "corroborators_json": db.as_json(
                    [c.value for c in candidate.admissibility.corroborators])
                if candidate.admissibility else "[]",
                "reason": candidate.admissibility.reason
                if candidate.admissibility else "",
                "passage": candidate.passage, "error": candidate.error,
                "evidence_item_id": evidence_id, "created_at": now,
            })
            stored[candidate.verdict] = stored.get(candidate.verdict, 0) + 1

        repo.record_audit(conn, case_id, actor, "research.ran", "parameter",
                          parameter_code,
                          after={"queries": len(outcome.responses), **stored},
                          at=now)

    return {
        "parameter_code": parameter_code,
        "queries": [{"intent": p.intent, "query": p.query} for p in outcome.queries],
        "counts": stored, "notes": outcome.notes,
        "candidates": [_candidate_payload(c) for c in outcome.candidates],
    }


def _promote(conn, case_id, case, candidate, snapshot_id, now) -> str:
    """Write an admissible candidate into the evidence ledger."""
    tier = int(candidate.admissibility.tier)
    source_ref_id = new_id("SR")
    db.insert(conn, "source_ref", {
        "id": source_ref_id, "case_id": case_id, "kind": "web",
        "url": candidate.snapshot.final_url or candidate.snapshot.url,
        "publisher": candidate.snapshot.host,
        "published_at": candidate.snapshot.published_at,
        "accessed_at": candidate.snapshot.fetched_at,
    })
    evidence_id = new_id("EV")
    db.insert(conn, "evidence_item", {
        "id": evidence_id, "case_id": case_id, "entity_id": case["entity_id"],
        "kind": "event", "claim_text": candidate.title or candidate.url,
        "verbatim_quote": candidate.passage, "source_ref_id": source_ref_id,
        "source_tier": tier,
        "doc_type": DOC_TYPE_BY_TIER.get(tier, "reputable_news"),
        "observed_date": candidate.snapshot.published_at,
        "admissible": 1, "admissibility_reason": candidate.admissibility.reason,
        "extraction_run_id": "web:" + snapshot_id, "created_at": now,
    })
    return evidence_id


def _candidate_payload(candidate) -> dict:
    return {
        "url": candidate.url, "title": candidate.title,
        "verdict": candidate.verdict, "reason":
            candidate.admissibility.reason if candidate.admissibility else "",
        "tier": int(candidate.admissibility.tier) if candidate.admissibility else None,
        "corroborators": [c.value for c in candidate.admissibility.corroborators]
        if candidate.admissibility else [],
        "passage": candidate.passage, "error": candidate.error,
        "intent": candidate.intent, "query": candidate.query,
        "published_at": candidate.snapshot.published_at if candidate.snapshot else None,
        "content_hash": candidate.snapshot.content_hash if candidate.snapshot else None,
    }


def candidates_for(conn, case_id: str) -> List[dict]:
    rows = db.rows(conn, """
        SELECT * FROM web_candidate WHERE case_id = ?
        ORDER BY parameter_code, created_at, rowid
    """, (case_id,))
    for row in rows:
        row["corroborators"] = json.loads(row.pop("corroborators_json"))
    return rows


# ── filling the gaps ─────────────────────────────────────────────────────────
def unanswered_codes(conn, case_id: str, config, raw_config) -> List[dict]:
    """Parameters the latest run could not answer, with whether the web can help.

    "Unanswered" means the model returned insufficient_evidence, which in this
    system is a real answer rather than a failure -- it is what the validation
    chain produces when a quote cannot be verified or nothing in the documents
    reaches the question. Those are precisely the questions worth taking to the
    web. A parameter answered `not_applicable` is NOT unanswered: the model
    decided the question does not apply, and searching would be looking for an
    answer to a question that was asked and dismissed.

    An analyst's own decision wins over the run. Once a person has recorded an
    answer, the gap is closed by a human and there is nothing for a search to
    add; re-searching it would spend a query to argue with them.

    Returns every unanswered parameter, including the ones web search cannot
    help with, each with `searchable` and a reason. The screen shows the whole
    list: "13 unanswered, 6 of them searchable" is the honest count, and hiding
    the other 7 would make the gap look smaller than it is.
    """
    run = repo.latest_run(conn, case_id)
    if run is None:
        return []
    assessed = repo.parameter_assessments(conn, case_id, run["id"])
    # Supersession is forward-only here: a decision is current when nothing
    # points at it as its predecessor. repo owns that query, so this reads it
    # rather than writing a second version that could drift -- the first
    # attempt invented a `superseded_by` column that does not exist.
    decided = set(repo.current_decisions(conn, case_id))
    evidence_blocks = {
        p["parameter_code"]: (p.get("evidence") or {})
        for silo in raw_config["silos"] for p in silo["parameters"]}

    out = []
    for _, param in config.all_parameters:
        code = param.parameter_code
        row = assessed.get(code)
        if row is None or row["state"] != "insufficient_evidence":
            continue
        if code in decided:
            continue
        block = evidence_blocks.get(code) or {}
        if param.kind.value == "numeric_derived":
            searchable, why = False, (
                "answered by the engine from confirmed financials, so there is "
                "no question for a search to answer")
        elif not block.get("web_search_enabled"):
            searchable, why = False, (
                "web search is not enabled for this parameter. It is opt-in "
                "per parameter, and the ones it is off for are the ones whose "
                "answer is not a matter of public record -- adjusted "
                "financials, account conduct, internal management questions")
        elif not queries.intents_for(code, block):
            searchable, why = False, (
                "web search is enabled but no query intent is declared, so "
                "there is nothing to ask")
        else:
            searchable, why = True, "%s" % ", ".join(
                queries.intents_for(code, block))
        out.append({
            "parameter_code": code,
            "parameter_name": param.parameter_name,
            "kind": param.kind.value,
            "searchable": searchable,
            "reason": why,
        })
    return out


def run_for_unanswered(conn, case_id: str, actor: str, now: str,
                       search_client=None, fetcher=None,
                       budget: Optional[QueryBudget] = None,
                       assess_client=None, reassess: bool = True) -> dict:
    """Search the web for every parameter the run could not answer, then re-assess.

    This is the whole point of the integration and it is deliberately BOUNDED
    at both ends. Before: only unanswered, only opted-in, only after the
    identity is confirmed. After: new material is evidence in the ledger, which
    the assessment reads -- it is never an answer by itself. A search that finds
    nothing admissible leaves the parameter unanswered, which is the correct
    outcome and not an error.

    `reassess` re-runs Call B for the parameters that GAINED admissible
    evidence, one at a time so a model failure on one does not lose the others.
    Nothing is re-assessed when the search added nothing: a second identical
    call to the model would cost money to produce the same answer.
    """
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    service._refuse_if_published(case, "running research")

    config, raw_config = service.frozen(conn, case_id)
    gaps = unanswered_codes(conn, case_id, config, raw_config)
    targets = [g for g in gaps if g["searchable"]]

    report = {
        "case_id": case_id,
        "unanswered": len(gaps),
        "searchable": len(targets),
        "searched": [],
        "skipped": [{"parameter_code": g["parameter_code"],
                     "reason": g["reason"]} for g in gaps if not g["searchable"]],
        "reassessed": [],
        "notes": [],
    }
    if not gaps:
        report["notes"].append(
            "nothing is unanswered, so there is nothing to search for.")
        return report
    if not targets:
        report["notes"].append(
            "%d parameter(s) are unanswered but none of them can be answered "
            "from the public web. See the reason against each."
            % len(gaps))
        return report

    if search_client is None or fetcher is None:
        raise ServiceError(
            501, "no_search_provider",
            "No search provider is configured in this deployment. Start the "
            "server with --serpapi and SERPAPI_API_KEY set, or with "
            "--web-fixtures for the offline fixtures.")

    identity = get_identity(conn, case_id)
    if identity is None or not identity.confirmed:
        raise ServiceError(
            409, "identity_unconfirmed",
            "The borrower identity must be resolved and confirmed before any "
            "web search runs. Without it a candidate cannot be tied to this "
            "company, and a similarly named borrower's litigation would be "
            "indistinguishable from this one's.")

    gained = []
    for target in targets:
        code = target["parameter_code"]
        try:
            outcome = run_for_parameter(
                conn, case_id, code, actor, now,
                search_client=search_client, fetcher=fetcher, budget=budget)
        except BudgetExceeded as exc:
            # A spent budget stops the loop rather than failing the request:
            # what already ran is real and stored, and the report says where
            # it stopped.
            report["notes"].append(
                "stopped after %d parameter(s): %s"
                % (len(report["searched"]), exc))
            break
        except ServiceError as exc:
            report["searched"].append({
                "parameter_code": code, "error": exc.code,
                "message": str(exc), "admissible": 0})
            continue
        admissible = int(outcome["counts"].get("admissible", 0))
        report["searched"].append({
            "parameter_code": code,
            "queries": len(outcome["queries"]),
            "admissible": admissible,
            "candidates": int(outcome["counts"].get("candidate", 0)),
            "excluded": int(outcome["counts"].get("excluded", 0)),
            "notes": outcome["notes"],
        })
        if admissible:
            gained.append(code)

    if not gained:
        report["notes"].append(
            "no parameter gained admissible evidence, so nothing was "
            "re-assessed. The searches and every candidate are recorded.")
        return report

    if not reassess:
        report["notes"].append(
            "%d parameter(s) gained evidence; re-assessment was not "
            "requested." % len(gained))
        return report
    if assess_client is None:
        report["notes"].append(
            "%d parameter(s) gained admissible evidence, but no model provider "
            "is configured, so they were not re-assessed. Re-run the "
            "assessment once one is." % len(gained))
        return report

    for code in gained:
        try:
            out = assessment_service.assess(
                conn, case_id, actor, now, client=assess_client,
                parameter_code=code)
        except ServiceError as exc:
            report["reassessed"].append({
                "parameter_code": code, "error": exc.code, "message": str(exc)})
            continue
        # Read the state back from the PERSISTED run rather than from the
        # return value: assess() reports which parameters it ran, not what it
        # concluded, and the first version of this read a key that was never
        # there -- so every re-assessment reported `state: null` and looked
        # like a failure when it had worked.
        stored_run = repo.parameter_assessments(conn, case_id, out["run_id"])
        row = stored_run.get(code) or {}
        state = row.get("state")
        report["reassessed"].append({
            "parameter_code": code,
            "state": state,
            "option": row.get("recommended_option"),
            "answered": state == "answered",
        })

    answered = len([r for r in report["reassessed"] if r.get("answered")])
    report["notes"].append(
        "%d of %d searched parameter(s) gained evidence; %d of those now have "
        "an answer. The rest stayed unanswered, which is the correct outcome "
        "when nothing admissible reached the question."
        % (len(gained), len(report["searched"]), answered))
    return report
