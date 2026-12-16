"""VAF intake pipeline (FR-C02, FR-C03, FR-C07, NFR-07) — STRICTLY one file
per request.

Steps (synchronous): validate (extension/size/empty) → AV scan → sha256 +
duplicate check → store blob → extract text → auto-tag via tagging service.
Any validation/AV failure persists the Document as ``quarantined`` (the user
must see the reason) but the file content is never stored.
"""
from __future__ import annotations

import hashlib
import logging
import mimetypes
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from cam.common import audit
from cam.common.config import get_settings
from cam.common.db import new_id
from cam.common.http import gateway_client, gateway_headers
from cam.common.security import Principal

from . import av, azure_search, chunking, embedding, extraction, ocr, storage
from .extraction import extract_with_pages  # noqa: F401  (kept importable from here)
from .models import Case, Document, DocumentChunk, DocumentTag

settings = get_settings("document")

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".csv", ".txt"}

# AV scanning lives in `av`: a built-in EICAR test-signature check (always on)
# plus an optional real ICAP scan (CAM_AV_ICAP_ENABLED). Re-exported so existing
# callers/tests keep importing `vaf.EICAR_SIGNATURE`.
EICAR_SIGNATURE = av.EICAR_SIGNATURE


def classify_document(filename: str, text: str, parties: list[dict] | None = None) -> dict | None:
    """POST /api/tagging/classify via the gateway. Fail-open: returns None on
    any error so intake never fails because tagging is down (monkeypatched in
    tests).

    ``parties`` are the transaction's named entities, so the classifier can also
    segregate the document to the obligor, guarantor or insurer it belongs to.
    """
    try:
        with gateway_client(settings, timeout=30.0) as client:
            resp = client.post("/api/tagging/classify",
                               json={"filename": filename, "text": text,
                                     "parties": parties or []},
                               headers=gateway_headers(settings))
            if resp.status_code >= 400:
                return None
            return resp.json()
    except Exception:
        return None


def resolve_rag_mode(s: dict) -> str:
    """Normalise the retrieval mode from a master-settings dict. rag_mode
    (off|keyword|embedding) wins; the legacy boolean rag_enabled maps True ->
    'embedding' for back-compat."""
    mode = s.get("rag_mode")
    if mode in ("off", "keyword", "embedding"):
        return mode
    return "embedding" if s.get("rag_enabled") else "off"


def fetch_rag_mode() -> str:
    """Current retrieval mode from master settings (off|keyword|embedding).
    Fail-open to the deployment default so intake never breaks if master-config
    is unreachable (monkeypatched in tests)."""
    env_default = {"rag_mode": settings.rag_mode, "rag_enabled": settings.rag_enabled}
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.get("/api/masters/settings", headers=gateway_headers(settings))
            if resp.status_code >= 400:
                return resolve_rag_mode(env_default)
            return resolve_rag_mode(resp.json())
    except Exception:
        return resolve_rag_mode(env_default)


def index_document_chunks(db: Session, doc: Document, text: str, mode: str = "embedding") -> int:
    """Chunk a document and (re)store it for retrieval, returning the chunk count.
    mode 'embedding' stores vectors (via the embedding egress); mode 'keyword'
    stores chunk text only (no embedding model needed). Idempotent — existing
    chunks are replaced. Fail-open: on any error (or when embedding is
    unavailable) nothing is stored and 0 is returned, so intake proceeds and a
    run ranks the document by the built-in ranking alone (ADR-0049)."""
    try:
        chunks = chunking.chunk_text(text, size=settings.rag_chunk_size,
                                     overlap=settings.rag_chunk_overlap)
        if len(chunks) > settings.rag_max_chunks:
            logging.getLogger("cam.document").warning(
                "document %s produced %d chunks; capping at %d (tail not indexed)",
                doc.id, len(chunks), settings.rag_max_chunks)
            chunks = chunks[: settings.rag_max_chunks]
        if not chunks:
            return 0
        vectors = None
        if mode == "embedding":
            with embedding.caller_timeout(embedding.INTAKE_TIMEOUT_SECONDS):
                vectors = embedding.embed_texts([c["text"] for c in chunks])
            if not vectors or len(vectors) != len(chunks):
                return 0  # embedding unavailable -> store nothing (fail-open)
        # Managed Azure AI Search index: push chunks there instead of the local
        # DocumentChunk table (keeps a single source of truth per backend).
        if azure_search.enabled():
            payload = [{"ordinal": c["ordinal"], "text": c["text"],
                        "char_start": c["char_start"], "char_end": c["char_end"],
                        **({"vector": vectors[i]} if vectors else {})}
                       for i, c in enumerate(chunks)]
            return azure_search.upsert_chunks(doc.id, doc.case_id, payload)
        db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
        rows = []
        for i, c in enumerate(chunks):
            vec = vectors[i] if vectors else None
            rows.append(DocumentChunk(
                document_id=doc.id, chunk_index=c["ordinal"],
                char_start=c["char_start"], char_end=c["char_end"], text=c["text"],
                embedding=vec, dim=len(vec) if isinstance(vec, list) else 0))
        db.add_all(rows)
        db.commit()
        return len(rows)
    except Exception:
        logging.getLogger("cam.document").exception(
            "chunk/index failed for document %s; proceeding without retrieval index", doc.id)
        db.rollback()
        return 0


def remove_stored_files(doc: Document) -> None:
    """Delete a document's blob and extract from the store (used by DELETE)."""
    storage.delete_doc(doc.id, Path(doc.filename).suffix.lower())


def _validation_failure(ext: str, content: bytes, max_mb: int | None = None) -> str | None:
    if ext not in ALLOWED_EXTENSIONS:
        allowed = " ".join(sorted(ALLOWED_EXTENSIONS))
        return f"file type '{ext or '(none)'}' not allowed; accepted: {allowed}"
    if not content:
        return "empty file"
    limit_mb = settings.max_upload_mb if max_mb is None else max_mb
    if len(content) > limit_mb * 1024 * 1024:
        return f"file exceeds {limit_mb} MB limit"
    return None


# The doctype a report on an industry is filed as: it belongs to no party.
INDUSTRY_REPORT_DOCTYPE = "industry_report"


def untie_inferred_party(db: Session, doc, doctype_code: str, principal: Principal) -> None:
    """A document tagged an industry report by the analyst gives back a party
    that was only INFERRED for it (ruling R3: an industry report has no party).
    A party the analyst chose is the analyst's word, and is kept."""
    if doctype_code != INDUSTRY_REPORT_DOCTYPE or not doc.party_inferred or doc.party_id is None:
        return
    before = doc.party_id
    doc.party_id, doc.party_inferred = None, False
    db.commit()
    audit.emit(settings, action="document.reattributed", entity_type="document",
               entity_id=doc.id, principal=principal, case_id=doc.case_id,
               detail={"before": before, "after": None,
                       "reason": "tagged an industry report, which belongs to no party; the "
                                 "party had been inferred from its text, not chosen"})


# Why a PDF page gave no usable text, by the kind the reader gave it, when OCR
# is off (D-19, build spec 3.9).
_PAGE_REASONS = {"empty": "no_text_layer", "image_like": "low_text", "garbled": "low_text",
                 "failed": "extract_failed"}


def extract_sha256(text: str | None) -> str | None:
    """The sha256 of a stored extract, as UTF-8: what a reading of the document
    is tied to, so it is never paired with another extract."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text is not None else None


def _read_pdf(content: bytes, ctype: str) -> dict:
    """A PDF read page by page. A page with no usable text layer goes to OCR
    when OCR is on (every page at once when no page has text), and its text
    takes the page's place; a page OCR does not return keeps its layer text and
    is recorded `ocr_failed`. With OCR off every page keeps its layer text and a
    page that gave none is recorded with its reason. A file locked by a
    password is never sent to OCR. A file that cannot be opened goes to OCR
    whole, as it always did."""
    pdf = extraction.pdf_pages(content)
    out = {"text": None, "page_map": [], "cuts": [], "empty_pages": [], "ocr_used": False,
           "no_text_reason": pdf.reason}
    cap = settings.max_extract_chars
    if pdf.reason == "password":
        return out
    if pdf.reason == "parse_error":
        recovered = ocr.ocr_text(content, ctype) if ocr.enabled() else None
        if recovered and recovered.strip():
            out["text"], _pages, out["cuts"] = extraction.cut_chars(recovered, [], cap)
            out["ocr_used"], out["no_text_reason"] = True, None
        return out
    texts = list(pdf.texts)
    missing = [n for n, kind in enumerate(pdf.kinds, start=1) if kind != "text"]
    if missing and ocr.enabled():
        asked = None if len(missing) == len(pdf.kinds) else missing
        read = ocr.ocr_pages(content, ctype, asked) or {}
        for n in missing:
            piece = read.get(n)
            if isinstance(piece, str) and piece.strip():
                texts[n - 1] = piece
                out["ocr_used"] = True
            else:
                out["empty_pages"].append({"page": n, "reason": "ocr_failed"})
        out["no_text_reason"] = "ocr_failed"
    else:
        out["empty_pages"] = [{"page": n, "reason": _PAGE_REASONS[pdf.kinds[n - 1]]}
                              for n in missing]
        out["no_text_reason"] = "no_text_layer"
    out["text"], out["page_map"], out["cuts"] = extraction.join_pages(texts, cap)
    return out


def read_file(content: bytes, ext: str, ctype: str) -> dict:
    """Everything intake keeps of a file's text: `text` (None when nothing could
    be read), `page_map`, `cuts`, `empty_pages`, `ocr_used`, and the
    `no_text_reason` that applies when the file turns out to hold no text."""
    if ext == ".pdf":
        return _read_pdf(content, ctype)
    full = extraction.extract_full(content, ext, max_chars=settings.max_extract_chars,
                                   max_rows=settings.xlsx_max_rows_per_sheet)
    return {"text": full.text, "page_map": full.pages, "cuts": full.cuts, "empty_pages": [],
            "ocr_used": False, "no_text_reason": full.no_text_reason or "no_text"}


# Old extracts: the lengths the intake cap cut a file at before the cut was
# recorded, and the line the old 200-row cap ended a sheet with.
_OLD_EXTRACT_CAP = 2_000_000
_OLD_ROWS_LINE = "... (rows truncated)"


def backfill_extract_meta(doc: Document) -> bool:
    """Fill in, once, what an extract stored before D-19 shows about itself: its
    length and hash, a cut at the intake cap or at the old 200-row cap, the
    pages a PDF's page map skips, and why a file holds no text. Pages after the
    last page with text cannot be known for such a PDF. Returns whether the row
    changed; the caller saves it."""
    if doc.text_chars is not None:
        return False
    try:
        text = storage.read_extract(doc.id) if doc.status != "quarantined" else ""
    except Exception:
        # an extract that cannot be read (a key or storage fault) must not stop
        # the case listing; the next listing tries again
        logging.getLogger("cam.document").warning(
            "extract of document %s could not be read to record its length", doc.id,
            exc_info=True)
        return False
    text = text or ""
    doc.text_chars = len(text)
    doc.extract_sha256 = extract_sha256(text) if text else None
    cuts: list[dict] = []
    if text and len(text) in {_OLD_EXTRACT_CAP, settings.max_extract_chars}:
        cuts.append({"kind": "chars", "kept": len(text), "total": None})
    if _OLD_ROWS_LINE in text:
        cuts.append({"kind": "rows_old", "kept": 200, "total": None})
    doc.extract_cuts = cuts
    empty: list[dict] = []
    if doc.filename.lower().endswith(".pdf"):
        mapped = {e.get("n") for e in doc.page_map or [] if isinstance(e, dict)}
        numbers = [n for n in mapped if isinstance(n, int) and not isinstance(n, bool)]
        if numbers:
            empty = [{"page": n, "reason": "no_text_layer"}
                     for n in range(1, max(numbers) + 1) if n not in mapped]
    doc.empty_pages = empty
    if doc.status == "no_text":
        doc.no_text_reason = "parse_error" if doc.extraction == "unsupported" else "no_text"
    return True


def process_file(db: Session, *, case: Case, filename: str, content: bytes,
                 content_type: str | None, origin: str, period_label: str | None,
                 principal: Principal, action: str,
                 party_id: str | None = None,
                 extra_detail: dict | None = None,
                 known_doctype: str | None = None,
                 max_mb: int | None = None,
                 infer_party: bool = True) -> Document:
    """Run the full intake pipeline for exactly one file and return the
    persisted Document. ``action`` is the success audit action
    (``document.uploaded`` | ``document.pulled`` | ``document.retrieved``).

    ``known_doctype`` is a document type the CALLER established, and it takes
    the classifier's place rather than sitting beside it: a file that arrives
    with two tags is counted under both on the completeness panel. ``max_mb``
    replaces the upload size limit for a caller held to a different one.
    ``infer_party`` False files the document with the party it was given and
    no other: for a document that belongs to no party by its nature."""
    ext = Path(filename).suffix.lower()
    ctype = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    sha256 = hashlib.sha256(content).hexdigest()

    # Validation and the AV scan come first for EVERY origin. A file the
    # platform fetched itself is no more trustworthy than one a person chose:
    # it came from a website nobody here controls.
    reason = _validation_failure(ext, content, max_mb) or av.scan(content, filename)
    if reason:
        # Persist the record so the analyst sees why — content is NOT stored.
        doc = Document(id=new_id(), case_id=case.id, filename=filename,
                       content_type=ctype, size_bytes=len(content), sha256=sha256,
                       status="quarantined", quarantine_reason=reason, origin=origin,
                       extraction="unsupported", uploaded_by=principal.username,
                       party_id=party_id)
        db.add(doc)
        db.commit()
        audit.emit(settings, action="document.quarantined", entity_type="document",
                   # A quarantined file is the document an auditor is MOST likely
                   # to come looking for, and it has no other labelled event —
                   # the upload it would have got never happened (ADR-0029).
                   entity_label=filename,
                   entity_id=doc.id, principal=principal, case_id=case.id,
                   detail={"filename": filename, "reason": reason, "sha256": sha256,
                           "size_bytes": len(content), **(extra_detail or {})})
        return doc

    # FR-C07: same content already in the case → warn (duplicate_of) and proceed.
    earlier = db.scalar(
        select(Document)
        .where(Document.case_id == case.id, Document.sha256 == sha256,
               Document.status != "quarantined")
        .order_by(Document.uploaded_at.asc())
        .limit(1))

    doc = Document(id=new_id(), case_id=case.id, filename=filename, content_type=ctype,
                   size_bytes=len(content), sha256=sha256, origin=origin,
                   duplicate_of=earlier.id if earlier else None,
                   uploaded_by=principal.username, party_id=party_id)

    storage.write_blob(doc.id, ext, content)

    read = read_file(content, ext, ctype)
    text, page_map = read["text"], read["page_map"]
    if text is None:
        doc.extraction, doc.status = "unsupported", "no_text"
    elif text.strip():
        doc.extraction, doc.status = ("ocr" if read["ocr_used"] else "ok"), "ready"
    else:
        # scanned/image-only file, no text layer and OCR off or unable to read it
        doc.extraction, doc.status = "empty", "no_text"
    if text is not None:
        storage.write_extract(doc.id, text)
    # Offsets into the extract that was just stored, so a section drafted from
    # this document can cite the pages it used. A page OCR read is mapped like
    # any other; text OCR recovered from a file that could not be opened keeps
    # an empty map, because it carries no offsets back to the scan's pages.
    doc.page_map = page_map or None
    # What the extract records about itself (D-19): its length and hash, every
    # cut made on the way, the pages that gave no usable text, and why a file
    # has no text, so every use of the document can say what was not read.
    doc.text_chars = len(text) if text is not None else 0
    doc.extract_sha256 = extract_sha256(text)
    doc.extract_cuts = read["cuts"]
    doc.empty_pages = read["empty_pages"]
    doc.no_text_reason = (read["no_text_reason"] if doc.status == "no_text" else None)

    db.add(doc)
    db.commit()

    # The passage index: chunk and index the extract for the hybrid ranking,
    # which only picks which pages of a long document are sent in full
    # (ADR-0049). Gated on the stored passage ranking and fail-open; with it
    # off nothing is indexed, and the built-in ranking needs no index.
    rag_mode = fetch_rag_mode()
    if text and text.strip() and rag_mode != "off":
        indexed = index_document_chunks(db, doc, text, rag_mode)
        if indexed:
            audit.emit(settings, action="document.indexed", entity_type="document",
                       entity_id=doc.id, principal=principal, case_id=case.id,
                       detail={"chunks": indexed, "mode": rag_mode, "chars": len(text)})

    # Auto-tag (fail-open): filename still carries signal even when no text.
    # Called even when the type is known, because the same call infers the party.
    result = classify_document(filename, text or "",
                               [p.to_dict() for p in case.parties])
    best = (result or {}).get("best") or None
    if known_doctype:
        # The caller's evidence is stronger than a bag of words over the first
        # 6,000 characters: it went looking for this kind of document and
        # confirmed the year, the entity and that it is the full report. So it
        # is recorded as confirmed, and the classifier's guess is not recorded.
        best = {"doctype_code": known_doctype, "confidence": None,
                "needs_review": False, "method": "retrieval"}

    # Party segregation (FR-C04a). An explicit attribution from the analyst always
    # wins — the classifier only fills a blank, and only when the match is
    # unambiguous, because a wrongly pre-filled party is never reviewed. Never
    # for an INDUSTRY REPORT, whoever said it is one (ruling R3): it is the
    # transaction's, not an obligor's, and an analyst's upload of one that named
    # an obligor was given that obligor and left the other obligors' blocks of
    # the per-entity sections — its market figures read as one company's facts.
    party_match = ((result or {}).get("party") or {}).get("best") or None
    industry = (best or {}).get("doctype_code") == INDUSTRY_REPORT_DOCTYPE
    if infer_party and not industry and doc.party_id is None and party_match and \
            party_match.get("party_id"):
        doc.party_id = party_match["party_id"]
        doc.party_inferred = True
        db.commit()
        audit.emit(settings, action="document.party_inferred", entity_type="document",
                   entity_id=doc.id, principal=principal, case_id=case.id,
                   detail={"party_id": party_match["party_id"],
                           "party_name": party_match.get("name"),
                           "kind": party_match.get("kind"),
                           "confidence": party_match.get("confidence"),
                           "rationale": party_match.get("rationale"),
                           "method": "name_match"})
    tag = None
    if best and best.get("doctype_code"):
        tag = DocumentTag(document_id=doc.id, doctype_code=best["doctype_code"],
                          confidence=best.get("confidence"), source="auto",
                          needs_review=bool(best.get("needs_review")),
                          period_label=period_label)
        db.add(tag)
        db.commit()

    # FR-F01: lineage depends on this detail carrying the content hash.
    audit.emit(settings, action=action, entity_type="document", entity_id=doc.id,
               # what a person calls this document: its filename (ADR-0029)
               entity_label=filename, principal=principal, case_id=case.id,
               detail={"filename": filename, "sha256": sha256, "size_bytes": len(content),
                       "doctype": best.get("doctype_code") if best else None,
                       "extraction": doc.extraction,
                       **(extra_detail or {})})
    if tag is not None:
        audit.emit(settings, action="tag.auto_applied", entity_type="tag",
                   entity_id=tag.id, principal=principal, case_id=case.id,
                   detail={"document_id": doc.id, "doctype_code": tag.doctype_code,
                           "confidence": tag.confidence, "needs_review": tag.needs_review,
                           "method": best.get("method", "keyword")})
    return doc
