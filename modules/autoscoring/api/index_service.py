"""Build and read the page index: which pages bear on which question.

The model reads each document once, eight pages a call, against the case's
whole list of questions, and says for every page which questions it holds
evidence for -- with a phrase copied from the page that is checked before the
tag is kept. See `assessment/page_index.py` for why this replaces ranking by
word overlap, and for what it deliberately does not change.

THREE PHASES, as extraction has, for the same reason: read the pages, call the
model with no database access at all, then write under the server's write
lock. A 320-page report is forty calls; holding the lock across them froze the
whole application the last time anything did.

AN INDEX THAT FAILS IS NOT A CASE THAT FAILS. Retrieval falls back to word
overlap for anything the index does not cover, so a build that errors leaves
the case exactly as usable as it was before -- the report says what went wrong
and the intake chain carries on.
"""
import contextlib
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Iterable, List, Mapping, Optional

from assessment import page_index
from assessment.orchestrator import DEFAULT_CONCURRENCY

from . import db, repo, service
from .extraction_service import _pages
from .service import NotFound, ServiceError, new_id

AI_KINDS = ("ai_qualitative", "ai_measurement")


def _questions(config, raw_config) -> List[dict]:
    """The questions a model answers on this case, in scorecard order."""
    raw = {p["parameter_code"]: p
           for silo in raw_config["silos"] for p in silo["parameters"]}
    return page_index.catalogue(
        raw[param.parameter_code] for _, param in config.all_parameters
        if param.kind.value in AI_KINDS and param.parameter_code in raw)


def _provider(client) -> str:
    return {"AnthropicClient": "anthropic",
            "OpenRouterClient": "openrouter",
            "OpenAICompatibleClient": "openai-compatible"}.get(
        type(client).__name__, type(client).__name__.lower())


def build(conn, case_id: str, actor: str, now: str, client=None,
          document_id: Optional[str] = None, missing_only: bool = False,
          max_workers: int = DEFAULT_CONCURRENCY, write_lock=None) -> dict:
    """Index the case's documents. Returns a report per document.

    `missing_only` indexes only documents that have no index yet -- the call
    for a case opened before the index existed, or a document attached later.
    Without it every document is read again and a new run supersedes the old
    one; the old run stays as the record of what earlier answers used.
    """
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    service._refuse_if_published(case, "indexing its pages")
    if client is None:
        raise ServiceError(
            501, "no_model_provider",
            "No model provider is configured, so the pages cannot be read to "
            "build an index. Evidence will be chosen by word overlap.")

    config, raw_config = service.frozen(conn, case_id)
    questions = _questions(config, raw_config)
    if not questions:
        raise ServiceError(
            409, "nothing_to_index",
            "This model has no questions a model answers, so there is nothing "
            "for a page index to point at.")
    codes = {q["code"] for q in questions}

    pages = _pages(conn, case_id, document_id)
    if not pages:
        raise ServiceError(
            409, "no_pages",
            "This case has no document pages to index. Attach a document "
            "first." if not document_id else
            "Document %s has no pages on this case." % document_id)
    skipped: List[str] = []
    if missing_only:
        done = {row["document_id"] for row in db.rows(
            conn, "SELECT DISTINCT document_id FROM page_index_run "
                  "WHERE case_id = ?", (case_id,))}
        skipped = sorted({p["document_id"] for p in pages} & done)
        pages = [p for p in pages if p["document_id"] not in done]
        if not pages:
            return {"runs": [], "skipped": skipped, "pages": 0,
                    "pages_read": 0, "tags": 0, "questions": len(codes),
                    "message": "Every document already has a page index."}

    # A call never spans two documents: the document type is stated once per
    # call, and two documents' page 12 must not be confusable.
    chunks: List[List[dict]] = []
    by_document: Dict[str, List[dict]] = {}
    for page in pages:
        by_document.setdefault(page["document_id"], []).append(page)
    for doc_pages in by_document.values():
        for start in range(0, len(doc_pages), page_index.PAGES_PER_CALL):
            chunks.append(doc_pages[start:start + page_index.PAGES_PER_CALL])

    system = page_index.render_system(questions)

    def read(chunk):
        """One model call. Touches no database and no shared state."""
        user = page_index.render_pages(case["borrower_name"],
                                       chunk[0]["doc_type"], chunk)
        phash = page_index.prompt_hash(system, user)
        return phash, client.complete_json(
            system, user, page_index.SCHEMA, phash, page_index.PROMPT_VERSION)

    workers = max(1, int(max_workers))
    if workers == 1 or len(chunks) <= 1:
        answers = [read(chunk) for chunk in chunks]
    else:
        with ThreadPoolExecutor(max_workers=min(workers, len(chunks))) as pool:
            # In chunk order, so the stored rows -- and anything reading them
            # in rowid order -- do not depend on which call returned first.
            answers = list(pool.map(read, chunks))

    report = {"runs": [], "skipped": skipped, "pages": len(pages),
              "pages_read": 0, "tags": 0, "questions": len(codes)}
    with (write_lock or contextlib.nullcontext()):
        with db.tx(conn):
            for doc_id, doc_pages in by_document.items():
                mine = [(chunk, answer) for chunk, answer
                        in zip(chunks, answers)
                        if chunk[0]["document_id"] == doc_id]
                report["runs"].append(_write_run(
                    conn, case, doc_id, doc_pages, mine, codes, client,
                    actor, now))
    for run in report["runs"]:
        report["pages_read"] += run["pages_read"]
        report["tags"] += run["tags"]
    found = current(conn, case_id)
    report["questions_found"] = sum(1 for c in codes if found.covers(c))
    report["questions_unfound"] = sorted(c for c in codes
                                         if not found.covers(c))
    return report


def _write_run(conn, case, doc_id, doc_pages, answered, codes, client,
               actor, now) -> dict:
    """One document's run, its notes and tags, and the calls that made them.

    A document whose every call failed gets NO run: a run with no tags would
    read as "the model read these pages and found nothing", which is a claim
    about the document, and the truth is a claim about the provider. The
    previous index, if any, stays current.
    """
    notes: List[dict] = []
    tags: List[dict] = []
    discarded: List[dict] = []
    errors: List[dict] = []
    read_pages = 0
    model_id = ""
    calls = []
    for chunk, (phash, answer) in answered:
        model_id = model_id or getattr(answer, "model_id", "") or ""
        calls.append((phash, answer))
        numbers = [p["page_no"] for p in chunk]
        if answer.error or not isinstance(answer.payload, Mapping):
            errors.append({"pages": numbers,
                           "error": answer.error or "no structured answer"})
            continue
        got_notes, got_tags, got_discarded = page_index.validate(
            answer.payload, chunk, codes)
        read_pages += len(chunk)
        notes.extend(got_notes)
        tags.extend(got_tags)
        discarded.extend(dict(d, pages=numbers) if "page_no" not in d else d
                         for d in got_discarded)

    for phash, answer in calls:
        db.insert(conn, "llm_call", {
            "id": new_id("LLM"), "case_id": case["id"],
            "provider": _provider(client),
            "model_id": getattr(answer, "model_id", "") or "unknown",
            "prompt_template_version": page_index.PROMPT_VERSION,
            "prompt_hash": phash,
            "response_raw": (getattr(answer, "raw", "") or "")[:200000],
            "error": getattr(answer, "error", "") or "", "created_at": now,
        })

    out = {"document_id": doc_id, "run_id": None, "pages": len(doc_pages),
           "pages_read": read_pages, "tags": len(tags),
           "discarded": len(discarded), "errors": errors,
           "discarded_sample": discarded[:20]}
    if not read_pages:
        return out

    run_id = new_id("PIX")
    db.insert(conn, "page_index_run", {
        "id": run_id, "case_id": case["id"], "document_id": doc_id,
        "config_hash": case["config_hash"],
        "prompt_version": page_index.PROMPT_VERSION,
        "model_id": model_id or "unknown", "pages": len(doc_pages),
        "pages_read": read_pages, "tags": len(tags),
        "discarded_json": db.as_json(discarded[:500]),
        "errors_json": db.as_json(errors), "created_by": actor,
        "created_at": now,
    })
    for note in notes:
        db.insert(conn, "page_note", {
            "run_id": run_id, "document_id": doc_id,
            "page_no": note["page_no"], "section": note["section"],
            "summary": note["summary"]})
    for tag in tags:
        db.insert(conn, "page_tag", {
            "run_id": run_id, "document_id": doc_id,
            "page_no": tag["page_no"], "parameter_code": tag["code"],
            "grade": tag["grade"], "phrase": tag["phrase"],
            "reason": tag["reason"]})
    repo.record_audit(conn, case["id"], actor, "index.built", "document",
                      doc_id, after={"run_id": run_id, "pages": len(doc_pages),
                                     "pages_read": read_pages,
                                     "tags": len(tags),
                                     "discarded": len(discarded),
                                     "errors": len(errors)}, at=now)
    out["run_id"] = run_id
    return out


def _latest_runs(conn, case_id: str) -> Dict[str, dict]:
    """The current run per document: the last one written, by rowid."""
    latest: Dict[str, dict] = {}
    for row in db.rows(conn, """
        SELECT r.id, r.document_id, r.created_at, r.model_id
          FROM page_index_run r
          JOIN document d ON d.id = r.document_id
         WHERE r.case_id = ? AND d.status = 'active'
         ORDER BY r.rowid""", (case_id,)):
        latest[row["document_id"]] = row
    return latest


def current(conn, case_id: str) -> page_index.PageIndex:
    """The case's index as retrieval reads it. Empty when nothing is indexed."""
    latest = _latest_runs(conn, case_id)
    if not latest:
        return page_index.PageIndex()
    ids = [row["id"] for row in latest.values()]
    marks = ",".join("?" * len(ids))
    tags = [page_index.Tag(row["document_id"], row["page_no"],
                           row["parameter_code"], row["grade"], row["phrase"],
                           row["reason"])
            for row in db.rows(conn, "SELECT * FROM page_tag WHERE run_id IN "
                                     "(%s) ORDER BY id" % marks, ids)]
    notes = db.rows(conn, "SELECT document_id, page_no, section, summary "
                          "FROM page_note WHERE run_id IN (%s) ORDER BY id"
                    % marks, ids)
    return page_index.PageIndex(tags=tags, notes=notes, documents=latest)


def status(conn, case_id: str) -> dict:
    """How much of the case is indexed, for the screen to say so."""
    documents = db.rows(conn, "SELECT id FROM document WHERE case_id = ? AND "
                              "status = 'active'", (case_id,))
    latest = _latest_runs(conn, case_id)
    return {
        "documents": len(documents),
        "indexed": len(latest),
        "built_at": max((row["created_at"] for row in latest.values()),
                        default=None),
        "model_id": next((row["model_id"] for row in latest.values()), None),
    }


def tags_for_pages(index: page_index.PageIndex,
                   pages: Iterable[tuple]) -> Dict[str, dict]:
    """What the index says about each of these (document, page) pairs, keyed
    "DOC#page" -- the shape the screen looks a citation's page up by."""
    out: Dict[str, dict] = {}
    for document_id, page_no in pages:
        if document_id is None or page_no is None:
            continue
        tags = index.tags_for(document_id, page_no)
        note = index.note(document_id, page_no)
        if not tags and not (note or {}).get("section"):
            continue
        out["%s#%s" % (document_id, page_no)] = {
            "section": (note or {}).get("section") or "",
            "tags": {t.code: {"grade": t.grade, "reason": t.reason,
                              "phrase": t.phrase} for t in tags},
        }
    return out

