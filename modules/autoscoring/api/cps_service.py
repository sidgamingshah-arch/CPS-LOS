"""POST /api/cps/answers: per-question answers, with evidence, for a CPS deal.

CPS's risk-service calls this server-to-server behind its rating
questionnaire's auto-score. It sends a PACKAGE -- the deal reference, the
borrower, the model to answer on, the parameter codes it has mapped to its own
questions, and the deal's documents as pages of text -- and receives one answer
per parameter: the option, the module's rationale, and every citation with its
verbatim quote, document and page.

WHAT THIS IS NOT. It is not a rating. Decision of record (CPS, 2026-11-19):
Auto-scoring supplies ANSWERS ONLY; CPS's deterministic rating engine stays the
grade of record, and a named human in CPS adopts each answer. So:

* the run is scoped to the requested parameters, and only those are called;
* NO rating is stored for the case (assessment_service.assess with
  store_rating=False), so the ratings route and the portfolio show no grade for
  it, and the module's own grade and PD never reach CPS;
* the module's rating, recompute, publish and decision routes REFUSE a CPS case
  (api/server.py, `CPS_CASE_READS`): the human gate is CPS's, not this module's;
* only `ai_qualitative` parameters are answerable here. An `ai_measurement`
  parameter has a model extract figures and band a computed ratio, and a
  `numeric_derived` one is a ratio the engine computes from confirmed
  financials: either would put a second, model-derived figure beside one CPS
  computes deterministically. `analyst` and `categorical` are a person's.

IDEMPOTENT AND UNPOISONABLE. The case id is "CPS-" + the package hash, so the
same package on the same day lands on the same case. The first call records
`cps.package_received` (the package hash and the module document ids) in the
same transaction that creates the case and stores its documents, and the
finished call records `cps.answers_issued` (the run ids and what the client
was). A repeat REPLAYS the issued run by its recorded run id -- never "the
latest run", which a later re-assessment could have replaced -- and says so
(`replayed: true`). A case id with the CPS prefix cannot be created through
POST /api/cases, and no other route may write to such a case, so nothing a
browser does can plant evidence a later CPS call would assess.

WHETHER A MODEL WAS CALLED is read off this run, never off configuration: the
client must be one that reaches a model (`calls_a_model`) AND at least one of
its responses must have produced a payload. A run whose every call failed
called no model in any sense that matters, and saying it did would put a false
AI attribution on CPS's trail.
"""
import hashlib
import json
import re
import threading
from typing import Any, Dict, List, Mapping, Optional

from assessment.llm import _parameter_code_from
from config.loader import freeze
from financials.accounts import ACCOUNTS

from . import (assessment_service, db, extraction_service, intake_service,
               repo, service)
from .service import ServiceError

CPS_CASE_PREFIX = "CPS-"
RECEIVED = "cps.package_received"
ISSUED = "cps.answers_issued"
#: The only parameter kind a model may answer for CPS. See the module docstring.
ANSWERABLE_KINDS = frozenset({"ai_qualitative"})

REFERENCE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
ENTITY_REF = re.compile(r"^[A-Za-z0-9._-]{1,60}$")
MODEL_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,39}$")
PARAMETER_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,59}$")
DOC_TYPE = re.compile(r"^[a-z0-9_]{1,60}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
REQUESTER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,79}$")
MAX_DOCUMENTS = 50
MAX_PARAMETERS = 40
RECENCY_UNVERIFIED = "recency_unverified: no reporting date supplied for %s"

#: One lock per CPS case, so two concurrent calls for the same package do not
#: both extract and assess it: the second waits, then finds the first's answers
#: issued and replays them. Not the server's write lock -- other requests keep
#: being served while a case is being read.
_case_locks: Dict[str, threading.Lock] = {}
_case_locks_guard = threading.Lock()


def is_cps_case(case_id: Optional[str]) -> bool:
    return str(case_id or "").startswith(CPS_CASE_PREFIX)


def _case_lock(case_id: str) -> threading.Lock:
    with _case_locks_guard:
        lock = _case_locks.get(case_id)
        if lock is None:
            lock = _case_locks[case_id] = threading.Lock()
        return lock


class _Observed:
    """Wraps the assessment client to see, call by call, whether it answered.

    `LLMResponse.ok` is the one truthful signal that a provider produced
    output on a call; the `llm_call` rows are written for every non-"none"
    client, scripted fixture included, so they cannot be read for this.
    """

    def __init__(self, inner):
        self._inner = inner
        self._lock = threading.Lock()
        self.responses: List[Dict[str, Any]] = []
        self.model_id = getattr(inner, "model_id", None)
        self.calls_a_model = bool(getattr(inner, "calls_a_model", False))
        if hasattr(inner, "answerable_codes"):
            self.answerable_codes = inner.answerable_codes

    def complete_json(self, system, user, schema, prompt_hash, template_version):
        response = self._inner.complete_json(system, user, schema, prompt_hash,
                                             template_version)
        entry = {"parameter_code": _parameter_code_from(user),
                 "extraction": schema is extraction_service.SCHEMA,
                 "ok": bool(response.ok)}
        with self._lock:
            self.responses.append(entry)
        return response

    def ok_count(self, extraction: bool) -> int:
        return len([r for r in self.responses
                    if r["extraction"] is extraction and r["ok"]])

    def answered_parameters(self) -> List[str]:
        return sorted({r["parameter_code"] for r in self.responses
                       if not r["extraction"] and r["ok"] and r["parameter_code"]})


# ── the request ─────────────────────────────────────────────────────────────
def validate(body: Any) -> Dict[str, Any]:
    """The normalised package, or a 400 listing every problem."""
    if not isinstance(body, Mapping):
        raise intake_service.Invalid(["the body must be a JSON object"])
    problems: List[str] = []

    def text(key, pattern=None, required=True, limit=200):
        value = intake_service._text(body.get(key))
        if not value:
            if required:
                problems.append("%s is required" % key)
            return None
        if len(value) > limit:
            problems.append("%s is longer than %d characters" % (key, limit))
        elif pattern is not None and not pattern.match(value):
            problems.append("%s has an invalid format" % key)
        return value

    pkg: Dict[str, Any] = {
        "cps_reference": text("cps_reference", REFERENCE, limit=40),
        "entity_ref": text("entity_ref", ENTITY_REF, required=False, limit=60),
        "model_code": (text("model_code", MODEL_CODE, limit=40) or ""),
        "borrower_name": text("borrower_name"),
        "reg_no": text("reg_no", required=False),
        "industry": text("industry", required=False),
        "requested_by": text("requested_by", REQUESTER, required=False, limit=80),
    }
    assessment_date = intake_service._text(body.get("assessment_date"))
    problems.extend(intake_service._date_problems("assessment_date",
                                                  assessment_date, required=True))
    pkg["assessment_date"] = assessment_date

    parameters = body.get("parameters")
    codes: List[str] = []
    if not isinstance(parameters, list) or not parameters:
        problems.append("parameters must be a non-empty list of parameter codes")
    elif len(parameters) > MAX_PARAMETERS:
        problems.append("at most %d parameters may be asked for" % MAX_PARAMETERS)
    else:
        for index, code in enumerate(parameters, start=1):
            if not isinstance(code, str) or not PARAMETER_CODE.match(code):
                problems.append("parameters[%d] is not a parameter code" % index)
            elif code not in codes:
                codes.append(code)
    pkg["parameters"] = sorted(codes)

    documents = body.get("documents", [])
    docs: List[Dict[str, Any]] = []
    if not isinstance(documents, list):
        problems.append("documents must be a list")
        documents = []
    if len(documents) > MAX_DOCUMENTS:
        problems.append("at most %d documents may be sent" % MAX_DOCUMENTS)
        documents = []
    seen_ids = set()
    for index, doc in enumerate(documents, start=1):
        where = "documents[%d]" % index
        if not isinstance(doc, Mapping):
            problems.append("%s must be an object" % where)
            continue
        cps_id = intake_service._text(doc.get("cps_document_id"))
        if not cps_id or len(cps_id) > 40:
            problems.append("%s.cps_document_id is required (at most 40 characters)"
                            % where)
        elif cps_id in seen_ids:
            problems.append("%s.cps_document_id %s appears twice" % (where, cps_id))
        seen_ids.add(cps_id)
        doc_type = intake_service._text(doc.get("doc_type"))
        if not DOC_TYPE.match(doc_type or ""):
            problems.append("%s.doc_type must be lower-case letters, digits and "
                            "underscores" % where)
        filename = intake_service._text(doc.get("filename"))
        if not filename or len(filename) > intake_service.MAX_FILENAME:
            problems.append("%s.filename is required" % where)
        reporting_date = intake_service._text(doc.get("reporting_date"))
        problems.extend("%s.%s" % (where, p) for p in intake_service._date_problems(
            "reporting_date", reporting_date, required=False))
        sha = intake_service._text(doc.get("sha256")) or None
        if sha is not None and not SHA256.match(sha):
            problems.append("%s.sha256 must be 64 lower-case hex characters" % where)
        pages, page_problems = intake_service._pages(doc.get("pages"))
        problems.extend("%s.%s" % (where, p) for p in page_problems)
        docs.append({
            "cps_document_id": cps_id, "doc_type": doc_type, "filename": filename,
            "reporting_date": reporting_date or None, "sha256": sha,
            "pages": [{"page_no": p["page_no"], "text": p["text"],
                       "source": p["source"],
                       **({"ocr_provider": p["ocr_provider"]}
                          if p.get("ocr_provider") else {})} for p in pages],
        })
    pkg["documents"] = docs
    if problems:
        raise intake_service.Invalid(problems)
    return pkg


def package_sha256(pkg: Mapping[str, Any]) -> str:
    """The hash of what was asked, not of who asked: `requested_by` is left out
    so the same package asked twice is one case."""
    canonical = {key: pkg[key] for key in (
        "cps_reference", "entity_ref", "model_code", "borrower_name", "reg_no",
        "industry", "assessment_date", "parameters", "documents")}
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ── the endpoint ────────────────────────────────────────────────────────────
def answers(conn, body: Any, actor: str, now: str, client=None,
            write_lock=None) -> dict:
    pkg = validate(body)
    if client is None:
        raise ServiceError(
            501, "no_model_provider",
            "No model provider is configured for this deployment, so no "
            "question can be answered. CPS falls back to its built-in "
            "heuristic, labelled as such.")
    digest = package_sha256(pkg)
    case_id = CPS_CASE_PREFIX + digest[:24]
    lock = write_lock or threading.Lock()

    with _case_lock(case_id):
        with lock:
            config = _answerable_config(conn, pkg, client, now)
            case = repo.get_case(conn, case_id)
            if case is not None:
                issued = _event(conn, case_id, ISSUED)
                if issued is not None:
                    return build_payload(conn, case_id, issued, replayed=True)
                received = _event(conn, case_id, RECEIVED)
                _check_resumable(conn, case_id, digest, received)
                documents = received["documents"]
            else:
                documents = _open_case(conn, case_id, pkg, digest, actor, now)

        observed = _Observed(client)
        extraction = None
        if documents and not _has_evidence(conn, case_id):
            # Outside the write lock: the model calls run without it, and
            # extract() takes it for its own writing phase.
            extraction = extraction_service.extract(
                conn, case_id, actor, now, client=observed, write_lock=lock)

        with lock:
            run = assessment_service.assess(
                conn, case_id, actor, now, client=observed, mode="ai_assisted",
                parameter_codes=pkg["parameters"], store_rating=False)
            model_called = observed.calls_a_model and (
                observed.ok_count(True) + observed.ok_count(False)) > 0
            after = {
                "package_sha256": digest,
                "cps_reference": pkg["cps_reference"],
                "requested_by": pkg.get("requested_by"),
                "assessment_run_id": run["run_id"],
                "extraction_run_id": (extraction or {}).get("extraction_run_id"),
                "extraction": None if extraction is None else {
                    "pages": extraction["pages"], "kept": extraction["kept"],
                    "discarded": len(extraction["discarded"]),
                    "errors": len(extraction["errors"])},
                "assessment_client": observed.model_id,
                "client_calls_a_model": observed.calls_a_model,
                "model_called": bool(model_called),
                "model_responses_ok": {"extraction": observed.ok_count(True),
                                       "assessment": observed.ok_count(False)},
                "model_answered_parameters": (
                    observed.answered_parameters() if observed.calls_a_model
                    else []),
                "parameters": pkg["parameters"],
                "documents": documents,
                "model_code": config.model_code,
            }
            with db.tx(conn):
                repo.record_audit(conn, case_id, actor, ISSUED, "case", case_id,
                                  after=after, at=now)
        issued = _event(conn, case_id, ISSUED)
        return build_payload(conn, case_id, issued, replayed=False)


def _answerable_config(conn, pkg, client, now):
    """Refuse an unanswerable request BEFORE anything is written."""
    raw = intake_service.model_config(conn, pkg["model_code"], now)
    config = freeze(raw, set(ACCOUNTS))
    defined = {p.parameter_code: p for _, p in config.all_parameters
               if p.referenced_from is None}
    unknown = [c for c in pkg["parameters"] if c not in defined]
    if unknown:
        raise ServiceError(400, "unknown_parameter",
                           "%s has no parameter(s) %s."
                           % (config.model_code, ", ".join(unknown)),
                           detail=unknown)
    refused = {c: defined[c].kind.value for c in pkg["parameters"]
               if defined[c].kind.value not in ANSWERABLE_KINDS}
    if refused:
        raise ServiceError(
            400, "not_answerable_here",
            "Only qualitative parameters are answered for CPS. %s: a measured "
            "or engine-computed figure is CPS's own, and figures stay "
            "deterministic; an analyst or categorical parameter is a person's."
            % ", ".join("%s is %s" % item for item in sorted(refused.items())),
            detail=refused)
    assessment_service._refuse_a_client_that_cannot_answer(
        client, config, None, parameter_codes=pkg["parameters"])
    return config


def _open_case(conn, case_id, pkg, digest, actor, now) -> List[dict]:
    """Case, documents and the receipt, as ONE transaction."""
    mapping = []
    with db.tx(conn):
        intake_service.create_case(conn, {
            "case_id": case_id,
            "entity_id": CPS_CASE_PREFIX + (pkg.get("entity_ref")
                                            or pkg["cps_reference"]),
            "borrower_name": pkg["borrower_name"],
            "model_code": pkg["model_code"],
            "assessment_date": pkg["assessment_date"],
            "reg_no": pkg.get("reg_no"), "industry": pkg.get("industry"),
        }, actor, now, commit=False)
        for doc in pkg["documents"]:
            payload = {"doc_type": doc["doc_type"], "filename": doc["filename"],
                       "pages": doc["pages"]}
            if doc.get("reporting_date"):
                payload["reporting_date"] = doc["reporting_date"]
            stored = intake_service.add_document(conn, case_id, payload, actor,
                                                 now, commit=False)
            mapping.append({"module_document_id": stored["document"]["id"],
                            "cps_document_id": doc["cps_document_id"],
                            "reporting_date": doc.get("reporting_date"),
                            "filename": doc["filename"]})
        repo.record_audit(conn, case_id, actor, RECEIVED, "case", case_id,
                          after={"package_sha256": digest,
                                 "cps_reference": pkg["cps_reference"],
                                 "requested_by": pkg.get("requested_by"),
                                 "parameters": pkg["parameters"],
                                 "documents": mapping}, at=now)
    return mapping


def _check_resumable(conn, case_id, digest, received) -> None:
    """A case that exists without its answers is resumed only if it is exactly
    the case this endpoint opened: same package, same documents, nothing added."""
    if received is None or received.get("package_sha256") != digest:
        raise ServiceError(
            409, "cps_case_untrusted",
            "Case %s exists but was not opened by the CPS answers endpoint for "
            "this package, so its evidence cannot be trusted as the package's."
            % case_id)
    held = sorted(r["id"] for r in db.rows(
        conn, "SELECT id FROM document WHERE case_id = ?", (case_id,)))
    sent = sorted(d["module_document_id"] for d in received.get("documents") or ())
    if held != sent:
        raise ServiceError(
            409, "cps_case_untrusted",
            "Case %s holds documents the CPS package did not send; it is not "
            "resumed." % case_id)


def _has_evidence(conn, case_id) -> bool:
    return db.one(conn, "SELECT COUNT(*) AS n FROM evidence_item WHERE case_id = ?",
                  (case_id,))["n"] > 0


def _event(conn, case_id, action) -> Optional[dict]:
    row = db.one(conn, """
        SELECT after_json FROM audit_event WHERE case_id = ? AND action = ?
        ORDER BY id DESC LIMIT 1""", (case_id, action))
    if row is None or not row["after_json"]:
        return None
    return json.loads(row["after_json"])


# ── the answer ──────────────────────────────────────────────────────────────
def build_payload(conn, case_id: str, issued: Mapping[str, Any],
                  replayed: bool) -> dict:
    """Read-only. Built from the run the issue event names, never the latest."""
    case = repo.get_case(conn, case_id)
    run_id = issued["assessment_run_id"]
    run = db.one(conn, "SELECT * FROM assessment_run WHERE id = ? AND case_id = ?",
                 (run_id, case_id))
    if run is None:
        raise ServiceError(500, "cps_run_missing",
                           "The run %s issued for %s is missing." % (run_id, case_id))
    config, _ = service.frozen(conn, case_id)
    stored = repo.parameter_assessments(conn, case_id, run_id)
    by_module_doc = {d["module_document_id"]: d for d in issued.get("documents") or ()}
    client_calls = bool(issued.get("client_calls_a_model"))
    model_answered = set(issued.get("model_answered_parameters") or ())

    out_answers = []
    for code in issued.get("parameters") or ():
        row = stored.get(code)
        param = config.parameter(code)
        if row is None:
            out_answers.append({
                "parameter_code": code, "parameter_name": param.parameter_name,
                "kind": param.kind.value, "state": "not_assessed",
                "option_code": None, "option_description": None,
                "rationale": "", "confidence": None, "model_called": False,
                "review_required": True, "review_reasons": ["not assessed"],
                "failures": ["not_assessed"], "signals": [], "citations": []})
            continue
        citations = []
        undated = []
        for c in db.rows(conn, """
            SELECT c.evidence_item_id, c.polarity, c.quote_verified,
                   e.claim_text, e.verbatim_quote, e.doc_type, e.source_tier,
                   e.observed_date, s.document_id, s.page_no, d.filename,
                   d.reporting_date
              FROM assessment_citation c
              JOIN evidence_item e ON e.id = c.evidence_item_id
              JOIN source_ref s ON s.id = e.source_ref_id
              LEFT JOIN document d ON d.id = s.document_id
             WHERE c.parameter_assessment_id = ?
             ORDER BY c.id""", (row["id"],)):
            sent = by_module_doc.get(c["document_id"])
            citations.append({
                "evidence_id": c["evidence_item_id"], "polarity": c["polarity"],
                "quote_verified": bool(c["quote_verified"]),
                "claim": c["claim_text"], "quote": c["verbatim_quote"],
                "doc_type": c["doc_type"], "source_tier": c["source_tier"],
                "observed_date": c["observed_date"],
                "document_id": c["document_id"], "filename": c["filename"],
                "page_no": c["page_no"],
                "cps_document_id": None if sent is None else sent["cps_document_id"],
            })
            if c["document_id"] and not c["reporting_date"] \
                    and c["filename"] not in undated:
                undated.append(c["filename"])
        option = row["recommended_option"]
        description = None
        if option:
            try:
                description = param.option(option).description
            except KeyError:
                description = None
        reasons = list(row["review_reasons"])
        # The lookback and stale-evidence rules measure against a document's
        # reporting date. Without one they cannot run, so the answer says so
        # rather than reading as recent.
        reasons.extend(RECENCY_UNVERIFIED % name for name in undated)
        out_answers.append({
            "parameter_code": code, "parameter_name": param.parameter_name,
            "kind": param.kind.value, "state": row["state"],
            "option_code": option, "option_description": description,
            "rationale": row["rationale"], "confidence": row["model_confidence"],
            "model_called": client_calls and code in model_answered,
            "review_required": bool(row["review_required"]) or bool(undated),
            "review_reasons": reasons, "failures": list(row["failures"]),
            "signals": list(row["signals"]), "citations": citations,
        })
    return {
        "case_id": case_id,
        "package_sha256": issued.get("package_sha256"),
        "replayed": bool(replayed),
        "model_code": case["model_code"],
        "model_version": case["model_version"],
        "config_hash": run["config_hash"],
        "assessment_run_id": run_id,
        "extraction_run_id": issued.get("extraction_run_id"),
        "extraction": issued.get("extraction"),
        "assessment_client": issued.get("assessment_client"),
        "client_calls_a_model": client_calls,
        "model_called": bool(issued.get("model_called")),
        "requested_by": issued.get("requested_by"),
        "answers": out_answers,
    }
