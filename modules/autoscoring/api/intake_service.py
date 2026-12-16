"""Case intake: choose a model, create a case, put documents in the ledger.

The front door. Everything else in this API operates on a case that already
exists, and until now the only thing that created one was `scripts/seed_db.py`.

Three things are worth stating, because each is a decision rather than
plumbing:

1. THE CONFIG IS FROZEN HERE, exactly as the seed path freezes it. A new case
   picks up whatever revision is EFFECTIVE -- a published workbook revision and
   a published prompt policy, falling back to the file -- and copies the result
   into `rating_case.config_json`. So a config edit reaches new cases and cannot
   reach existing ones, which is what "frozen at creation" has to mean.

2. THE ASSESSMENT DATE IS SUPPLIED, NEVER "TODAY". Evidence recency, the
   lookback windows and the stale-evidence signal are all measured against it,
   so a case that quietly meant `now()` would re-date itself on every read. It
   is required, and there is no default.

3. PAGE TEXT IS THE UPLOAD. This takes documents as pages of already-extracted
   text, not as PDFs. That is a real limitation and it is deliberate rather than
   hidden: the whole evidence ledger rests on a quote being re-findable at
   (document, page), and `assessment.validation` fails an answer whose quote
   cannot be located in the stored page. A PDF parser that silently dropped a
   table would therefore not produce a weaker rating, it would produce refused
   evidence -- so the parser belongs behind this seam, feeding it, rather than
   inside it.
"""
import hashlib
import json
import os
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence

from config.loader import freeze, validate
from financials.accounts import ACCOUNTS

from . import config_service, db, policy_service, repo, service
from .service import NotFound, ServiceError, new_id

MODELS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config", "models")

MAX_NAME = 200
MAX_FILENAME = 260
MAX_PAGES = 2000
MAX_PAGE_CHARS = 200_000
# Kept in step with server.MAX_DOCUMENT_BODY, which has to be able to carry
# this many characters once encoded and JSON-escaped. For scale, the extracted
# text of a 500-page annual report is around 1.5 million characters.
MAX_DOCUMENT_CHARS = 4_000_000

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Documents are dated, and a date that is not a date silently disables the
# recency machinery rather than failing.
OPTIONAL_DATES = ("reporting_date", "period_start", "period_end")
CONSOLIDATION = ("standalone", "consolidated")


class Invalid(ServiceError):
    """A refusal with every problem listed, not just the first.

    An intake form that rejects one field at a time makes a person submit five
    times to learn five things.
    """

    def __init__(self, problems: Sequence[str]):
        super().__init__(400, "invalid", "; ".join(problems),
                         detail=list(problems))
        self.problems = list(problems)


# ── the model catalogue ─────────────────────────────────────────────────────
def available_models(conn) -> List[dict]:
    """Every model a case can be opened under.

    The union of what is published in the database and what is on disk, because
    a model whose file has never been seeded is still selectable -- creating the
    first case under it is what seeds it. The database wins where both exist,
    since a published workbook revision is newer than the file it came from.
    """
    out: Dict[str, dict] = {}
    for name in sorted(os.listdir(MODELS_DIR)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(MODELS_DIR, name), encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, ValueError):
            continue
        code = raw.get("model_code")
        if not code:
            continue
        out[code] = _summarise(raw, source="file", revision=None)

    for row in db.rows(conn, """
            SELECT model_code, MAX(revision) AS revision FROM model_config
            WHERE status = 'published' GROUP BY model_code"""):
        record = config_service.published(conn, row["model_code"])
        if not record:
            continue
        raw = record["config"]
        out[row["model_code"]] = _summarise(
            raw, source="published", revision=record["revision"])
    return [out[code] for code in sorted(out)]


def _summarise(raw: Mapping[str, Any], source: str,
               revision: Optional[int]) -> dict:
    """The counts an analyst is choosing between.

    SCORED counts, not file counts: a hidden silo's parameters are in the file
    and are not asked of anybody, so counting them would tell the analyst the
    model does more than it does. The hidden ones are reported separately
    rather than dropped, because an omission nobody can see is worse than one
    they can.
    """
    silos = [s for s in (raw.get("silos") or []) if not s.get("hidden")]
    hidden = [s for s in (raw.get("silos") or []) if s.get("hidden")]
    parameters = [p for s in silos for p in (s.get("parameters") or [])]
    kinds: Dict[str, int] = {}
    for param in parameters:
        kind = param.get("parameter_type", "ai_qualitative")
        kinds[kind] = kinds.get(kind, 0) + 1
    return {
        "model_code": raw.get("model_code"),
        "version": raw.get("version"),
        "revision": revision,
        "source": source,
        "entity_types": list(raw.get("entity_types") or []),
        "silo_count": len(silos),
        "parameter_count": len(parameters),
        "parameter_kinds": kinds,
        "hidden_silos": len(hidden),
        "hidden_parameters": sum(len(s.get("parameters") or [])
                                 for s in hidden),
        "hidden_note": str(raw.get("hidden_note") or ""),
        "grade_count": len((raw.get("rating_scale") or {}).get("grades") or []),
        "doc_types": admissible_doc_types(raw),
        **assumption_status(raw),
    }


def assumption_status(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """How many of this model's assumptions are signed off, and by whom.

    A converted methodology carries assumptions -- choices the source document
    did not make -- and how many are still OPEN is a governance fact, not a
    footnote in a JSON file nobody opens. It belongs on the screen that asks
    "can this model be relied on".

    A SIGN-OFF IS CHECKED, NOT TRUSTED. Each entry pins the config hash it
    covered, computed over the config WITHOUT the sign-off block (a sign-off
    cannot contain the hash of the file it lives in). If the file has moved
    since, the entry is reported as STALE -- it was signed against different
    text, which is exactly the situation a sign-off exists to catch.
    """
    assumptions = list(raw.get("_assumptions") or ())
    entries = list(raw.get("_sign_offs") or ())
    current = _signed_hash(raw)
    signed, stale = [], []
    for entry in entries:
        record = {
            "assumption": entry.get("assumption"),
            "index": entry.get("assumption_index"),
            "by": entry.get("signed_off_by"),
            "at": entry.get("signed_off_at"),
            "scope": entry.get("scope"),
            "covered_hash": entry.get("covers_config_hash_at_signing"),
        }
        if record["covered_hash"] and record["covered_hash"] != current:
            stale.append(record)
        else:
            signed.append(record)
    return {
        "assumption_count": len(assumptions),
        "assumptions_signed_off": signed,
        "assumptions_signed_off_stale": stale,
        "assumptions_open": len(assumptions) - len(signed) - len(stale),
        "signed_hash": current,
    }


def _signed_hash(raw: Mapping[str, Any]) -> str:
    """config_hash over everything except `_sign_offs` -- the same figure the
    converter stamps, so a reviewer can recompute it from the file."""
    from config.loader import config_hash
    return config_hash({k: v for k, v in dict(raw).items()
                        if k != "_sign_offs"})


def admissible_doc_types(raw: Mapping[str, Any]) -> List[str]:
    """The document types this model's parameters will actually read.

    Offered rather than enforced at upload: a document nothing admits is not
    invalid, it is just inert, and refusing it would make an analyst fight the
    form over a file the next config revision may well admit.
    """
    types = set()
    for silo in raw.get("silos") or []:
        if silo.get("hidden"):
            continue        # nothing reads it, so nothing admits its sources
        for param in silo.get("parameters") or []:
            for name in (param.get("evidence") or {}).get(
                    "allowed_sources") or []:
                types.add(str(name))
    return sorted(types)


def model_config(conn, model_code: str, now: str) -> Mapping[str, Any]:
    """The effective raw config for a model, seeding the file on first use."""
    file_config = _file_config(model_code)
    if file_config:
        config_service.seed_from_file(conn, model_code, file_config, now)
        policy_service.seed_from_file(
            conn, model_code, file_config.get("prompt_policy") or {}, now)
    raw = config_service.effective_config(conn, model_code, file_config)
    if not raw:
        raise NotFound("model %s" % model_code)
    raw = dict(raw)
    policy = policy_service.effective_policy(
        conn, model_code, raw.get("prompt_policy"))
    if policy:
        raw["prompt_policy"] = policy
    return raw


def _file_config(model_code: str) -> dict:
    path = os.path.join(MODELS_DIR, "%s.json" % str(model_code).lower())
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


# ── creating a case ─────────────────────────────────────────────────────────
def create_case(conn, payload: Mapping[str, Any], actor: str, now: str,
                commit: bool = True) -> dict:
    """`commit=False` leaves the transaction to the caller: the CPS answers
    endpoint opens a case, adds its documents and records what it received as
    ONE transaction, so a failure part-way cannot leave a case behind that
    holds some of a package and claims none of it."""
    problems: List[str] = []

    borrower = _text(payload.get("borrower_name"))
    if not borrower:
        problems.append("borrower_name is required")
    elif len(borrower) > MAX_NAME:
        problems.append("borrower_name is longer than %d characters" % MAX_NAME)

    model_code = _text(payload.get("model_code")).upper()
    if not model_code:
        problems.append("model_code is required")

    assessment_date = _text(payload.get("assessment_date"))
    problems.extend(_date_problems("assessment_date", assessment_date,
                                   required=True))

    reg_no = _text(payload.get("reg_no")) or None
    if reg_no and len(reg_no) > MAX_NAME:
        problems.append("reg_no is longer than %d characters" % MAX_NAME)
    entity_id = _text(payload.get("entity_id")) or new_id("ENT")

    mode = _text(payload.get("assessment_mode")) or "ai_assisted"
    if mode not in ("ai_assisted", "manual"):
        problems.append("assessment_mode must be ai_assisted or manual")

    # Entity attributes the portfolio and peer views are built on. Optional,
    # because a case must be openable without them -- but an absent industry
    # means this entity has no peer set, which the peer screen says rather
    # than quietly comparing it to everything.
    industry = _text(payload.get("industry")) or None
    if industry and len(industry) > MAX_NAME:
        problems.append("industry is longer than %d characters" % MAX_NAME)
    exposure = payload.get("exposure_cr")
    if exposure in ("", None):
        exposure = None
    else:
        try:
            exposure = float(exposure)
        except (TypeError, ValueError):
            problems.append("exposure_cr must be a number, in crore")
            exposure = None
        else:
            if exposure < 0:
                problems.append("exposure_cr cannot be negative")

    if problems:
        raise Invalid(problems)

    raw = model_config(conn, model_code, now)

    # The same validation the config editor runs before publishing. A model
    # file that does not validate would otherwise fail later, inside compute,
    # on a case somebody has already started entering evidence against.
    config_problems = validate(raw, set(ACCOUNTS))
    if config_problems:
        raise Invalid(["model %s does not validate: %s" % (model_code, p)
                       for p in config_problems[:5]])

    entity_type = _text(payload.get("entity_type"))
    declared = [str(t) for t in (raw.get("entity_types") or [])]
    if entity_type and declared and entity_type not in declared:
        raise Invalid(["model %s covers %s, not %r"
                       % (model_code, ", ".join(declared), entity_type)])

    config = freeze(raw, set(ACCOUNTS))
    case_id = _text(payload.get("case_id")) or new_id("CASE")
    if repo.get_case(conn, case_id) is not None:
        raise Invalid(["case %s already exists" % case_id])

    db.insert(conn, "rating_case", {
        "id": case_id,
        "borrower_name": borrower,
        "reg_no": reg_no,
        "entity_id": entity_id,
        "industry": industry,
        "exposure_cr": exposure,
        "assessment_date": assessment_date,
        "model_code": config.model_code,
        "model_version": config.version,
        "config_hash": config.config_hash,
        # The snapshot, not a file reference. See db.SCHEMA note 3.
        "config_json": json.dumps(raw, sort_keys=True),
        "assessment_mode": mode,
        "status": "in_assessment",
        "created_by": service.canonical_actor(actor),
        "created_at": now,
    })
    # after= and at= by keyword. Positionally the seventh argument is `before`
    # and the eighth is `after`, so passing these two along would have recorded
    # the new case as a PRIOR state, the timestamp as the new one, and left
    # `at` empty.
    repo.record_audit(conn, case_id, actor, "case.created", "case", case_id,
                      after={"industry": industry, "exposure_cr": exposure,
                             "model_code": config.model_code,
                             "model_version": config.version,
                             "config_hash": config.config_hash,
                             "assessment_date": assessment_date,
                             "borrower_name": borrower}, at=now)
    if commit:
        conn.commit()
    return {"case": repo.get_case(conn, case_id),
            "config_hash": config.config_hash,
            "parameter_count": len(list(config.all_parameters))}


# ── putting a document in the ledger ────────────────────────────────────────
def add_document(conn, case_id: str, payload: Mapping[str, Any], actor: str,
                 now: str, commit: bool = True) -> dict:
    """`commit=False`: see create_case."""
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    if case["status"] == "published":
        raise ServiceError(409, "published",
                           "case %s is published; its evidence base is closed"
                           % case_id)

    problems: List[str] = []
    doc_type = _text(payload.get("doc_type"))
    if not doc_type:
        problems.append("doc_type is required")
    elif not re.fullmatch(r"[a-z0-9_]{1,60}", doc_type):
        problems.append("doc_type must be lower-case letters, digits and "
                        "underscores, as the model's allowed_sources are")

    filename = _text(payload.get("filename"))
    if not filename:
        problems.append("filename is required")
    elif len(filename) > MAX_FILENAME:
        problems.append("filename is longer than %d characters" % MAX_FILENAME)

    consolidation = _text(payload.get("consolidation")) or None
    if consolidation and consolidation not in CONSOLIDATION:
        problems.append("consolidation must be one of %s"
                        % ", ".join(CONSOLIDATION))
    dates = {}
    for key in OPTIONAL_DATES:
        value = _text(payload.get(key))
        problems.extend(_date_problems(key, value, required=False))
        dates[key] = value or None

    pages, page_problems = _pages(payload.get("pages"))
    problems.extend(page_problems)
    if problems:
        raise Invalid(problems)

    document_id = new_id("DOC")
    # A real hash of the real text, so two uploads of the same document are
    # visibly the same document. The fixture used the row id, which made the
    # column decorative.
    digest = hashlib.sha256()
    for page in pages:
        digest.update(b"%d\x00" % page["page_no"])
        digest.update(page["text"].encode("utf-8"))
        digest.update(b"\x1e")

    db.insert(conn, "document", {
        "id": document_id, "case_id": case_id, "entity_id": case["entity_id"],
        "doc_type": doc_type, "filename": filename,
        "content_hash": "sha256:%s" % digest.hexdigest(),
        "reporting_date": dates["reporting_date"],
        "period_start": dates["period_start"],
        "period_end": dates["period_end"],
        "consolidation": consolidation, "status": "active",
        "created_at": now,
    })
    # One source_ref per page, up front. Evidence cites a source_ref, so
    # without these there is nothing for an extraction to point at -- and
    # minting them lazily would mean two paths that both have to agree on what
    # a citable location is.
    refs = []
    for page in pages:
        db.insert(conn, "doc_page", {
            "id": "PG-%s-%d" % (document_id, page["page_no"]),
            "document_id": document_id, "page_no": page["page_no"],
            "text": page["text"],
            # Carried from the extractor, not assumed. A page read off an
            # image by OCR is text a machine guessed at, and quote
            # verification against it verifies against that guess -- so the
            # provenance has to survive into the row the ledger reads.
            "source": page["source"],
            "ocr_provider": page.get("ocr_provider") or None,
        })
        ref_id = new_id("SR")
        db.insert(conn, "source_ref", {
            "id": ref_id, "case_id": case_id, "kind": "doc",
            "document_id": document_id, "page_no": page["page_no"],
        })
        refs.append({"source_ref_id": ref_id, "page_no": page["page_no"]})

    repo.record_audit(conn, case_id, actor, "document.added", "document",
                      document_id,
                      after={"doc_type": doc_type, "filename": filename,
                             "pages": len(pages),
                             "content_hash":
                                 "sha256:%s" % digest.hexdigest()}, at=now)
    if commit:
        conn.commit()
    return {"document": _document_row(conn, case_id, document_id),
            "source_refs": refs}


def documents(conn, case_id: str) -> List[dict]:
    """Metadata and page counts. Not the page text, which is the bulk."""
    if repo.get_case(conn, case_id) is None:
        raise NotFound("case %s" % case_id)
    rows = db.rows(conn, """
        SELECT d.*, (SELECT COUNT(*) FROM doc_page p
                      WHERE p.document_id = d.id) AS page_count,
                    (SELECT COUNT(*) FROM source_ref s
                      WHERE s.document_id = d.id) AS source_ref_count
        FROM document d WHERE d.case_id = ? ORDER BY d.created_at, d.id
    """, (case_id,))
    for row in rows:
        row["chars"] = db.one(conn, """
            SELECT COALESCE(SUM(LENGTH(text)), 0) AS n FROM doc_page
            WHERE document_id = ?""", (row["id"],))["n"]
    return rows


def _document_row(conn, case_id: str, document_id: str) -> dict:
    for row in documents(conn, case_id):
        if row["id"] == document_id:
            return row
    raise NotFound("document %s" % document_id)


# ── validation helpers ──────────────────────────────────────────────────────
def _text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _date_problems(field: str, value: str, required: bool) -> List[str]:
    if not value:
        return ["%s is required" % field] if required else []
    if not DATE.match(value):
        return ["%s must be a date as YYYY-MM-DD" % field]
    year, month, day = (int(part) for part in value.split("-"))
    try:
        import datetime
        datetime.date(year, month, day)
    except ValueError:
        return ["%s is not a real date" % field]
    # A typo like 20226 reads as a valid date and would silently make every
    # lookback window meaningless.
    if not 1900 <= year <= 2200:
        return ["%s has an implausible year" % field]
    return []


def _pages(value: Any):
    """Normalise the page list. Returns (pages, problems)."""
    problems: List[str] = []
    if not isinstance(value, list) or not value:
        return [], ["pages must be a non-empty list of {page_no, text}"]
    if len(value) > MAX_PAGES:
        return [], ["a document may have at most %d pages" % MAX_PAGES]

    seen = set()
    pages: List[dict] = []
    total = 0
    for index, entry in enumerate(value, start=1):
        where = "pages[%d]" % index
        if not isinstance(entry, Mapping):
            problems.append("%s must be an object with page_no and text"
                            % where)
            continue
        number = entry.get("page_no", index)
        if isinstance(number, bool) or not isinstance(number, int):
            problems.append("%s.page_no must be an integer" % where)
            continue
        if number < 1:
            problems.append("%s.page_no must be 1 or more" % where)
            continue
        if number in seen:
            problems.append("%s.page_no %d appears twice; a citation names a "
                            "page, so two pages numbered the same would make "
                            "a quote unlocatable" % (where, number))
            continue
        seen.add(number)
        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            problems.append("%s.text is empty. A page with no text cannot "
                            "support a quote, so it is refused rather than "
                            "stored as a page that no evidence can ever cite"
                            % where)
            continue
        if len(text) > MAX_PAGE_CHARS:
            problems.append("%s.text is longer than %d characters"
                            % (where, MAX_PAGE_CHARS))
            continue
        total += len(text)
        # Provenance rides along, normalised here rather than trusted: the
        # payload is a request body, and a client that could set
        # source='text_layer' on a page the server OCR'd would be able to
        # launder a machine's reading of an image into text read off the
        # document. Only the two values mean anything, and anything else is
        # the conservative one.
        source = "ocr" if entry.get("source") == "ocr" else "text_layer"
        page = {"page_no": number, "text": text, "source": source}
        if source == "ocr":
            page["ocr_provider"] = str(entry.get("ocr_provider") or "")[:60]
        pages.append(page)

    if total > MAX_DOCUMENT_CHARS:
        problems.append("the document is %d characters; the limit is %d"
                        % (total, MAX_DOCUMENT_CHARS))
    if not pages and not problems:
        problems.append("pages must be a non-empty list of {page_no, text}")
    pages.sort(key=lambda page: page["page_no"])
    return pages, problems


# ── splitting extracted text into pages ─────────────────────────────────────
# Offered as a helper so the browser and a script agree on what a page break
# is. The form feed is what pdftotext and friends emit between pages.
PAGE_BREAK = "\f"


def split_pages(text: str) -> List[dict]:
    parts = str(text).split(PAGE_BREAK)
    pages = []
    for number, part in enumerate(parts, start=1):
        if part.strip():
            pages.append({"page_no": number, "text": part})
    return pages


# ── the first financial submission ───────────────────────────────────────────
def validate_financials(conn, case_id: str, case: Mapping[str, Any],
                        payload: Mapping[str, Any]):
    """Parse against the contract and run the twelve ingest gates. No writes.

    ONE IMPLEMENTATION, called by `submit_financials` (which then confirms)
    and by the extraction preview (which does not). Written out twice, the
    preview would have shown a person one set of gate findings and the
    submission would have applied another -- and a preview that disagrees with
    what happens on confirm is worse than no preview, because it is trusted.
    This codebase has already paid for that mistake once, in retrieval.

    Returns the parsed submission, the accounts the model requires, the full
    findings report and the REJECT-severity subset. The caller decides what a
    rejection means: refusal for a submission, a warning for a preview.
    """
    from financials.contract import ContractError, parse_submission
    from financials.gates import GateContext, Severity, run_gates

    try:
        proposed = parse_submission(dict(payload))
    except ContractError as exc:
        raise ServiceError(400, "contract_violation",
                           "The submission is malformed.",
                           detail=list(exc.problems))

    config, _ = service.frozen(conn, case_id)
    required = set()
    for _, param in config.all_parameters:
        required |= set(param.required_accounts)
    findings = run_gates(GateContext(
        submission=proposed,
        case_entity={"reg_no": case["reg_no"],
                     "legal_name": case["borrower_name"]},
        required_accounts=required,
        expected_basis=service.expected_basis(config),
        known_source_refs=repo.source_ref_ids(conn, case_id),
        assessment_date=case["assessment_date"]))
    report = [{"gate": f.gate, "severity": f.severity.value,
               "message": f.message, "accounts": list(f.accounts)}
              for f in findings]
    return (proposed, required, report,
            [f for f in findings if f.severity is Severity.REJECT])


def submit_financials(conn, case_id: str, payload: Mapping[str, Any], actor: str,
                      now: str) -> dict:
    """Create the case's FIRST confirmed financial submission.

    WHY THIS DID NOT EXIST. `financials/correct` supersedes a submission, and
    `--seed` inserted one straight into the database, so nothing in the API
    could create the first one. A case opened through New assessment therefore
    had no financials -- ever -- and the six engine-derived ratios resolved as
    missing operands on every run. They came back `insufficient_evidence` with
    the rationale "resolved from confirmed financials", which is technically
    true and completely unhelpful: there were no confirmed financials and no
    way to supply any.

    The path is the one the seed uses, in the same order and with nothing
    skipped: parse against the contract, run the twelve ingest gates, refuse
    on a REJECT, confirm, and write the submission with its lines. A caller
    cannot bypass a gate by posting here.
    """
    from financials.confirm import confirm_submission

    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    if case["status"] == "published":
        raise ServiceError(409, "published",
                           "case %s is published; its financials are closed"
                           % case_id)
    existing = db.one(conn, """
        SELECT id FROM financial_submission
        WHERE case_id = ? AND status = 'confirmed'
          AND NOT EXISTS (SELECT 1 FROM financial_submission n
                          WHERE n.supersedes_id = financial_submission.id)
    """, (case_id,))
    if existing:
        raise ServiceError(
            409, "already_submitted",
            "case %s already has a confirmed submission (%s). A figure is "
            "changed through a CORRECTION, which supersedes the whole "
            "submission and re-runs the gates, not by posting a second one."
            % (case_id, existing["id"]))

    proposed, required, report, rejections = validate_financials(
        conn, case_id, case, payload)
    if rejections:
        raise ServiceError(
            409, "gates_rejected",
            "That submission fails %d ingest gate(s), so it cannot be "
            "confirmed." % len(rejections),
            detail=["%s: %s" % (f.gate, f.message) for f in rejections])

    confirmation = confirm_submission(proposed, actor, {})
    with db.tx(conn):
        db.insert(conn, "financial_submission", {
            "id": proposed.submission_id, "case_id": case_id,
            "document_id": proposed.document_id,
            "extraction_run_id": proposed.extraction_run_id,
            "payload_hash": proposed.payload_hash,
            "payload_json": json.dumps(dict(payload), sort_keys=True),
            "status": "confirmed",
            "validation_report_json": db.as_json(report),
            "confirmed_by": actor, "confirmed_at": now, "created_at": now,
        })
        for line in confirmation.lines:
            db.insert(conn, "financial_line", {
                "submission_id": proposed.submission_id, "case_id": case_id,
                "account_code": line.account_code,
                "period_start": line.period_start,
                "period_end": line.period_end,
                "period_type": line.period_type.value,
                "basis": line.basis.value,
                "audit_status": line.audit_status.value,
                "canonical_value": line.canonical_value,
                "canonical_currency": line.canonical_currency,
                "declared_scale": line.declared_scale,
                "declaration_kind": line.declaration_source.kind.value,
                "declaration_ref": line.declaration_source.source_ref_id,
                "source_ref_id": line.source_ref_id,
                "not_reported_reason": line.not_reported_reason,
                "proposed_value": line.proposed_value,
                "corrected_by": line.corrected_by,
            })
        repo.record_audit(conn, case_id, actor, "financials.submitted",
                          "financial_submission", proposed.submission_id,
                          after={"lines": len(confirmation.lines),
                                 "findings": len(report)}, at=now)
    return {
        "submission_id": proposed.submission_id,
        "lines": len(confirmation.lines),
        "validation_report": report,
        # The accounts the MODEL needs but the submission did not carry. The
        # six derived ratios resolve as missing operands without them, so this
        # is the one thing worth saying back.
        "missing_required_accounts": sorted(
            required - {l.account_code for l in confirmation.lines
                        if l.canonical_value is not None}),
    }
