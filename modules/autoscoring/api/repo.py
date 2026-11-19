"""Case-scoped reads and writes.

Every function takes case_id explicitly and filters on it. The in-memory ledger
prevented cross-case access by exposing only `for_case()`; the SQL equivalent is
that no query here omits the case predicate, and tests/test_api.py asserts it by
behaviour rather than by reading the source.

"Current" state is always a NOT EXISTS query against supersedes_id, never a flag on
the superseded row -- the append-only triggers make writing to an old row impossible,
which is the point.
"""
import json
from typing import Any, Dict, List, Mapping, Optional

from . import db


# ── cases ────────────────────────────────────────────────────────────────────
def get_case(conn, case_id: str) -> Optional[dict]:
    return db.one(conn, "SELECT * FROM rating_case WHERE id = ?", (case_id,))


def list_cases(conn) -> List[dict]:
    return db.rows(conn, """
        SELECT c.id, c.borrower_name, c.assessment_date, c.model_code,
               c.model_version, c.status, c.assessment_mode,
               c.industry, c.exposure_cr, c.reg_no,
               (SELECT final_grade FROM rating_result r WHERE r.case_id = c.id
                 ORDER BY r.id DESC LIMIT 1) AS latest_grade,
               (SELECT publishable FROM rating_result r WHERE r.case_id = c.id
                 ORDER BY r.id DESC LIMIT 1) AS latest_publishable
        FROM rating_case c ORDER BY c.created_at DESC, c.id
    """)


def set_case_status(conn, case_id: str, status: str) -> None:
    conn.execute("UPDATE rating_case SET status = ? WHERE id = ?", (status, case_id))


def frozen_config(conn, case_id: str) -> dict:
    """The snapshot stored with the case, not the file on disk."""
    case = get_case(conn, case_id)
    if case is None:
        raise KeyError(case_id)
    return json.loads(case["config_json"])


# ── documents and evidence ───────────────────────────────────────────────────
def documents(conn, case_id: str) -> List[dict]:
    docs = db.rows(conn, "SELECT * FROM document WHERE case_id = ? ORDER BY id",
                   (case_id,))
    for doc in docs:
        doc["pages"] = db.rows(conn, """
            SELECT page_no, text FROM doc_page WHERE document_id = ? ORDER BY page_no
        """, (doc["id"],))
    return docs


def page_text(conn, case_id: str, source_ref_id: str) -> Optional[str]:
    row = cited_page(conn, case_id, source_ref_id)
    return row["text"] if row else None


def cited_page(conn, case_id: str, source_ref_id: str) -> Optional[dict]:
    """The page a source_ref points at, WITH how its text was obtained.

    `source` and `ocr_provider` travel with the text rather than being looked
    up separately, because they are read together every time: a quote shown
    without saying whether its page came off a text layer or off an image
    invites the reader to assume the former.
    """
    return db.one(conn, """
        SELECT p.text, p.source, p.ocr_provider
        FROM source_ref s
        JOIN doc_page p ON p.document_id = s.document_id AND p.page_no = s.page_no
        WHERE s.id = ? AND s.case_id = ?
    """, (source_ref_id, case_id))


def evidence_horizon(conn, case_id: str) -> int:
    """How far this case's evidence ledger has grown: its highest rowid.

    Read BEFORE a run retrieves anything, and stored with the answers it
    produces, so that "arrived after this answer" can later be answered by
    comparison with a number instead of with a clock. Rowids only ever grow
    (the table is append-only), so everything inserted afterwards is larger.
    """
    row = db.one(conn, "SELECT COALESCE(MAX(rowid), 0) AS horizon "
                       "FROM evidence_item WHERE case_id = ?", (case_id,))
    return int(row["horizon"])


def evidence(conn, case_id: str) -> List[dict]:
    """Current evidence: rows nothing else supersedes."""
    items = db.rows(conn, """
        SELECT e.*, e.rowid AS seq, s.kind AS source_kind, s.document_id,
               s.page_no, s.url AS source_url, s.publisher, s.accessed_at
        FROM evidence_item e
        JOIN source_ref s ON s.id = e.source_ref_id AND s.case_id = e.case_id
        WHERE e.case_id = ?
          AND NOT EXISTS (SELECT 1 FROM evidence_item n
                          WHERE n.supersedes_id = e.id AND n.case_id = e.case_id)
        ORDER BY e.source_tier, e.id
    """, (case_id,))
    for item in items:
        item["admissible"] = bool(item["admissible"])
        # Only a document has a page to show. A web item's provenance is its URL,
        # publisher and access date, which the join above already carries.
        page = (cited_page(conn, case_id, item["source_ref_id"])
                if item["source_kind"] == "doc" else None)
        item["page_text"] = page["text"] if page else None
        # Carried even when it is the ordinary case, so the front end never
        # has to treat "absent" as "text layer" -- a missing field would make
        # an OCR'd page from an older row look like a read one.
        item["page_source"] = page["source"] if page else None
        item["ocr_provider"] = page["ocr_provider"] if page else None
    return items


def source_ref_ids(conn, case_id: str) -> set:
    return {r["id"] for r in
            db.rows(conn, "SELECT id FROM source_ref WHERE case_id = ?", (case_id,))}


# ── financials ───────────────────────────────────────────────────────────────
def current_submission(conn, case_id: str) -> Optional[dict]:
    return db.one(conn, """
        SELECT * FROM financial_submission f
        WHERE f.case_id = ?
          AND NOT EXISTS (SELECT 1 FROM financial_submission n
                          WHERE n.supersedes_id = f.id AND n.case_id = f.case_id)
        ORDER BY f.created_at DESC, f.rowid DESC LIMIT 1
    """, (case_id,))


def financial_lines(conn, case_id: str, submission_id: str) -> List[dict]:
    return db.rows(conn, """
        SELECT * FROM financial_line
        WHERE case_id = ? AND submission_id = ?
        ORDER BY account_code
    """, (case_id, submission_id))


def confirmed_values(conn, case_id: str, submission_id: str, period_end: str,
                     basis: Optional[str] = None) -> Dict[str, Optional[int]]:
    """The confirmed figures for one period, on one consolidation basis.

    `basis` is not optional in practice. A statement set often carries both a
    standalone and a consolidated column for the same period end, and reading
    the period without filtering means whichever row comes last silently wins --
    a rating computed from a mixture of the two columns, with nothing on screen
    to say so. It defaults to None only so a caller with a single-basis
    submission does not have to look it up.
    """
    sql = """
        SELECT account_code, canonical_value FROM financial_line
        WHERE case_id = ? AND submission_id = ? AND period_end = ?
    """
    params = [case_id, submission_id, period_end]
    if basis is not None:
        sql += " AND basis = ?"
        params.append(basis)
    return {r["account_code"]: r["canonical_value"]
            for r in db.rows(conn, sql, tuple(params))}


def basis_for(conn, case_id: str, submission_id: str) -> Optional[str]:
    """The consolidation basis to score on: consolidated when both columns are
    present, otherwise whichever one is.

    Resolved from the persisted lines rather than from the parsed payload, so it
    is the same answer whether the submission was just confirmed or read back
    years later.
    """
    rows = db.rows(conn, """
        SELECT DISTINCT basis FROM financial_line
        WHERE case_id = ? AND submission_id = ?
    """, (case_id, submission_id))
    available = sorted(r["basis"] for r in rows)
    if not available:
        return None
    return "consolidated" if "consolidated" in available else available[0]


# ── assessment ───────────────────────────────────────────────────────────────
def latest_run(conn, case_id: str) -> Optional[dict]:
    return db.one(conn, """
        SELECT * FROM assessment_run WHERE case_id = ?
        ORDER BY started_at DESC, rowid DESC LIMIT 1
    """, (case_id,))


def parameter_assessments(conn, case_id: str, run_id: str) -> Dict[str, dict]:
    out = {}
    for row in db.rows(conn, """
        SELECT * FROM parameter_assessment WHERE case_id = ? AND run_id = ?
    """, (case_id, run_id)):
        row["review_required"] = bool(row["review_required"])
        for key in ("review_reasons", "failures", "signals", "offered_ids"):
            row[key] = json.loads(row.pop(key + "_json"))
        row["cited"] = [r["evidence_item_id"] for r in db.rows(conn, """
            SELECT evidence_item_id FROM assessment_citation
            WHERE parameter_assessment_id = ?
        """, (row["id"],))]
        out[row["parameter_code"]] = row
    return out


# ── decisions ────────────────────────────────────────────────────────────────
def current_decisions(conn, case_id: str) -> Dict[str, dict]:
    """One row per parameter: the decision nothing supersedes."""
    out = {}
    for row in db.rows(conn, """
        SELECT d.* FROM analyst_decision d
        WHERE d.case_id = ?
          AND NOT EXISTS (SELECT 1 FROM analyst_decision n
                          WHERE n.supersedes_id = d.id AND n.case_id = d.case_id)
        ORDER BY d.id
    """, (case_id,)):
        out[row["parameter_code"]] = row
    return out


def decision_history(conn, case_id: str, parameter_code: Optional[str] = None
                     ) -> List[dict]:
    if parameter_code:
        return db.rows(conn, """
            SELECT * FROM analyst_decision WHERE case_id = ? AND parameter_code = ?
            ORDER BY id
        """, (case_id, parameter_code))
    return db.rows(conn, """
        SELECT * FROM analyst_decision WHERE case_id = ? ORDER BY id
    """, (case_id,))


# ── overrides ────────────────────────────────────────────────────────────────
def current_override(conn, case_id: str) -> Optional[dict]:
    return db.one(conn, """
        SELECT o.* FROM override_request o
        WHERE o.case_id = ? AND o.withdrawn = 0
          AND NOT EXISTS (SELECT 1 FROM override_request n
                          WHERE n.supersedes_id = o.id AND n.case_id = o.case_id)
        ORDER BY o.id DESC LIMIT 1
    """, (case_id,))


# ── ratings and audit ────────────────────────────────────────────────────────
def latest_rating(conn, case_id: str) -> Optional[dict]:
    return db.one(conn, """
        SELECT * FROM rating_result WHERE case_id = ? ORDER BY id DESC LIMIT 1
    """, (case_id,))


def all_ratings(conn, case_id: str) -> List[dict]:
    return db.rows(conn, "SELECT * FROM rating_result WHERE case_id = ? ORDER BY id",
                   (case_id,))


def derivations_for(conn, case_id: str, rating_id: int) -> List[dict]:
    return db.rows(conn, """
        SELECT * FROM rating_derivation WHERE case_id = ? AND rating_id = ?
        ORDER BY parameter_code
    """, (case_id, rating_id))


def audit(conn, case_id: str, limit: int = 200) -> List[dict]:
    """One case's events, newest first.

    `case_id = ?` excludes a NULL, so this deliberately does NOT return the
    events that belong to no case. That is not a bug to widen here -- widening
    it would make this the one query in the module that crosses cases. Those
    events are read through api/audit_service.py.
    """
    return db.rows(conn, """
        SELECT * FROM audit_event WHERE case_id = ? ORDER BY id DESC LIMIT ?
    """, (case_id, int(limit)))


def record_audit(conn, case_id: Optional[str], actor: str, action: str,
                 entity_type: str = "", entity_id: str = "",
                 before: Any = None, after: Any = None, *, at: str) -> None:
    """`case_id` is legitimately None for the fifteen events that belong to no
    case -- a policy published, a user created, a login. Those are read through
    api/audit_service.py, not through `audit()` below, whose `case_id = ?`
    predicate excludes a NULL by definition.

    `at` is keyword-only and required. It used to default to `""`, so a caller
    that forgot it wrote an event with no time -- and an audit event with a
    blank timestamp is not a weaker record, it is an unusable one. Every
    existing call site already passed it; this only stops the next one from
    not.
    """
    if not at:
        raise ValueError("record_audit needs the time the event happened")
    db.insert(conn, "audit_event", {
        "case_id": case_id, "actor": actor, "action": action,
        "entity_type": entity_type, "entity_id": entity_id,
        "before_json": None if before is None else db.as_json(before),
        "after_json": None if after is None else db.as_json(after),
        "at": at,
    })


# ── stored explanations ──────────────────────────────────────────────────────
def explanation_for(conn, case_id: str, rating_id: int) -> Optional[dict]:
    return db.one(conn, """
        SELECT * FROM rating_explanation WHERE case_id = ? AND rating_id = ?
    """, (case_id, rating_id))


def explanations(conn, case_id: str) -> List[dict]:
    """Metadata only -- the documents are large and a list view never needs them."""
    return db.rows(conn, """
        SELECT e.id, e.rating_id, e.document_version, e.engine_version,
               e.config_hash, e.created_by, e.created_at,
               r.final_grade, r.base_grade, r.pd, r.reason
        FROM rating_explanation e
        JOIN rating_result r ON r.id = e.rating_id
        WHERE e.case_id = ? ORDER BY e.id DESC
    """, (case_id,))


def llm_calls(conn, case_id: str) -> List[dict]:
    return db.rows(conn, """
        SELECT id, provider, model_id, prompt_template_version, prompt_hash,
               error, created_at
        FROM llm_call WHERE case_id = ? ORDER BY created_at, rowid
    """, (case_id,))
