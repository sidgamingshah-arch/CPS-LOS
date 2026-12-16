"""The knowledge base's work (spec §2, §5 to §8): an upload's checks and its
background job, review and acceptance, the guides' own writes, and the block.

An upload's bytes, its text, its filename and the names an admin listed are
held in memory only, and only for as long as the work needs them: the text
lives in the job's arguments until the notes are written, the names in the
job's name index until it ends. Neither is ever stored, logged or put in an
event (spec §1.5). What analysts changed in a memo is held the same way: it
lives in the job's arguments until the notes are written, and only its counts
are kept (spec "analysts' edits" §4).

Every audit event here is in the `settings.` family, which the audit service
files under configuration, and none carries a case, run or memo id, so none
appears in a case's own view. A memo's id travels in the detail as
`source_cam_id` (spec §13.6).
"""
from __future__ import annotations

import difflib
import hashlib
import logging
import re
import threading
from pathlib import PurePath

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from cam.common import audit
from cam.common.config import get_settings
from cam.common.db import ensure_columns, iso, utcnow
from cam.common.errors import ApiError
from cam.common.failures import safe_code, upstream_fields
from cam.common.tokens import heuristic_count

from .. import av, vaf
from ..extraction import extract_with_pages
from ..models import Case, Party
from . import block, clients, edits, extract, screen
from .models import LIVE_STATUSES, KnowledgeGuide, KnowledgeGuideVersion, KnowledgeUpload

settings = get_settings("document")
log = logging.getLogger("cam.document.knowledge")

GENERAL = "general"
GENERAL_NAME = "General guide"
OVERVIEW = block.OVERVIEW
# what the notes call is told the general guide is about
GENERAL_LABEL = "All sectors"
UPLOAD_KINDS = ("past_proposal", "sector_study", "note", "other")
MEMO_KIND = "finalised_memo"
# what analysts changed in a finalised memo's first draft: a kind and a source
EDITS_KIND = "analyst_edits"
# the counts an edits upload keeps, beside what triggered it
EDIT_SUMMARY_KEYS = ("sections_total", "sections_changed", "sections_sent", "words_changed",
                     "changes_sent", "changes_dropped")
LIVE = LIVE_STATUSES
# Each ends at "\Z", the end of the text: "$" would also take a final line break.
# the general guide, an industry's (a sector's) or a sub-industry's (an
# industry master's), D-24
GUIDE_ID = re.compile(r"^(general|sector-[a-z0-9_]{1,64}|sub-[a-z0-9_]{1,64})\Z")
SUB_INDUSTRY = "sub_industry"
SECTOR_CODE = re.compile(r"^[a-z0-9_]{1,64}\Z")
PRODUCT = re.compile(r"^[A-Za-z0-9_ -]{0,64}\Z")
COUNTRY = re.compile(r"^[A-Z]{2}\Z")
CAM_ID = re.compile(r"^[A-Za-z0-9-]{1,64}\Z")
MAX_NAMES, MAX_NAME_CHARS = 200, 200
MAX_SECTIONS = 100
MAX_BLOCK_SECTORS = 20
# the sections the memo itself generates, which are not the bank's writing
GENERATED_SECTIONS = ("_gaps", "_deviations", "_sources")

_sessions = None


# A guide is read with at most this much text, whatever the case-intake cap
# (D-19): case documents may be longer now, and a guide's chunk and notes-call
# counts must not grow with them.
KNOWLEDGE_MAX_EXTRACT_CHARS = 2_000_000


def read_upload_text(content: bytes, ext: str) -> str | None:
    """A guide upload's text, read in memory: the knowledge base's own Word
    reader, else the shared readers with their 200-row cap a sheet, held to
    the smaller of the intake cap and `KNOWLEDGE_MAX_EXTRACT_CHARS`."""
    cap = min(settings.max_extract_chars, KNOWLEDGE_MAX_EXTRACT_CHARS)
    if ext == ".docx":
        return extract.docx_text(content, cap)
    return extract_with_pages(content, ext, max_chars=cap)[0]


def configure(session_factory) -> None:
    """The document service's own session factory, set by `install`."""
    global _sessions
    _sessions = session_factory


def _db():
    if _sessions is None:
        raise RuntimeError("the knowledge base is not installed")
    return _sessions()


# =================================================================== names
def known_names() -> list[str]:
    """Every party and every borrower on the platform (spec §4.2), read once
    per job: they cover past proposals of borrowers already here."""
    with _db() as db:
        names = set(db.scalars(select(Party.name)).all())
        names |= set(db.scalars(select(Case.borrower_name)).all())
    return sorted(name for name in names if name)


def _index(listed=()) -> screen.NameIndex:
    return screen.NameIndex(listed, known_names())


def _names(text: str | None, field: str = "names_to_remove") -> list[str]:
    """`names_to_remove`, one per line: at most 200 names of at most 200
    characters each. Used for one job's screen, then dropped."""
    names = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if len(names) > MAX_NAMES or any(len(name) > MAX_NAME_CHARS for name in names):
        raise _invalid("bad_field", "List at most 200 names to remove, one per line, "
                                    "each at most 200 characters.", field)
    return list(dict.fromkeys(names))


def _screened(note: str, index: screen.NameIndex) -> str:
    return screen.screen_text(note or "", "note", index)[0]


def _screen_changed(content: dict | None, before: dict | None,
                    index: screen.NameIndex) -> tuple[dict, list[dict]]:
    """`content` with only the fields whose text differs from `before`
    screened, all of them together in one `screen_content` call, so a name
    written in one changed field is learnt for the others (VS-9). A field
    whose text did not change is stored exactly as it was: it was screened
    when it was written, and screening it again only spreads what the screen
    took for a name from the changed fields into it. The removals are the
    changed fields' alone, their offsets into the returned text.

    Both are normalised first, so a field that differs only in what
    normalising removes is not a change."""
    content = block.normalise_content(content)
    before = block.normalise_content(before)
    overview_changed = content["overview"] != before["overview"]
    changed = {code: text for code, text in content["sections"].items()
               if text != before["sections"].get(code, "")}
    screened, removals = screen.screen_content(
        {"overview": content["overview"] if overview_changed else "", "sections": changed},
        index)
    out = {"overview": screened["overview"] if overview_changed else content["overview"],
           "sections": {code: screened["sections"].get(code, "") if code in changed else text
                        for code, text in content["sections"].items()}}
    return block.normalise_content(out), removals


def _listed_left_in(saved: dict, before: dict | None, listed: list[str]) -> list[str]:
    """The fields of `saved` that the save left as they were in `before` and
    that still hold a name the admin listed, as `_overview` or a section code,
    in the guide's order (V3B-1). Such a field is stored exactly as it was
    (VS-9), so the admin is told where the name still stands, rather than
    reading a save that left it there as one that took it out. Only the listed
    names are looked for, as the screen matches them; nothing is changed."""
    if not listed:
        return []
    names = screen.NameIndex(listed, ())
    before = block.normalise_content(before)
    fields = [(OVERVIEW, saved["overview"], before["overview"])]
    fields += [(code, text, before["sections"].get(code, ""))
               for code, text in saved["sections"].items()]
    return [field for field, text, was in fields if text and text == was and names.find(text)]


def _screened_product(product: str, listed: list[str]) -> str:
    """The product an admin typed is free text like a note (§4.6): screened
    with this upload's names before it is stored, listed or sent to the model,
    and kept to its column."""
    if not product:
        return ""
    return _screened(product, _index(listed))[:64]


# ================================================================== errors
def _invalid(reason: str, message: str, field: str | None = None) -> ApiError:
    details = {"reason": reason}
    if field:
        details["field"] = field
    return ApiError(422, "invalid_upload", message, details)


def _unknown_scope() -> ApiError:
    return ApiError(422, "unknown_scope",
                    "Choose the general guide, a published sector or a published industry.")


def _master_unavailable(saving: bool = True) -> ApiError:
    """`saving` is false for a read, which had nothing to save (VD-11)."""
    return ApiError(503, "industry_master_unavailable",
                    "The industry list could not be read, so nothing was saved. "
                    "Try again later." if saving else
                    "The industry list could not be read. Try again later.")


def _guide_changed(base, current) -> ApiError:
    return ApiError(409, "guide_changed",
                    "The guide changed after this was written. Read it again, then make "
                    "the change again.", {"base_version_no": base, "current_version_no": current})


def _template_unavailable() -> ApiError:
    return ApiError(503, "template_unavailable",
                    "The memo template could not be read, so nothing was saved. "
                    "Try again later.")


# =================================================================== scope
def _published() -> list[dict]:
    try:
        return clients.published_industries()
    except Exception:
        raise _master_unavailable()


def _sector_target(code: str, name: str, industry: dict | None = None) -> dict:
    return {"scope": "sector", "sector_code": code,
            "industry_code": (industry or {}).get("industry_code", ""),
            "industry_name": (industry or {}).get("industry_name", "") if industry else "",
            "guide_id": f"sector-{code}", "name": name or code}


def _sub_target(code: str, name: str, sector: str) -> dict:
    """A sub-industry's own guide (D-24): its id is `sub-<code>`, and it is filed
    under its industry, whose code it keeps as `sector_code`."""
    return {"scope": SUB_INDUSTRY, "sector_code": sector, "industry_code": code,
            "industry_name": name or code, "guide_id": f"sub-{code}", "name": name or code}


def _general_target() -> dict:
    return {"scope": GENERAL, "sector_code": "", "industry_code": "", "industry_name": "",
            "guide_id": GENERAL, "name": GENERAL_NAME}


def resolve_scope(value: str, own_guide: bool = True) -> dict:
    """`general`, a published sector code or a published industry code, as
    the guide it files under (spec §2.3). Sector codes are matched first. An
    industry list that cannot be read is a 503, never a guess.

    On screen a sector is an Industry and an industry a Sub-industry (D-24). A
    sub-industry an admin chose files under its own guide; one taken from a
    case (``own_guide=False``: a finalised memo or its edits sent without a
    scope) files under its industry's, as it did before the two levels."""
    value = (value or "").strip()
    if value == GENERAL:
        return _general_target()
    rows = _published()
    sectors = {str(r.get("sector_code")): str(r.get("sector_name") or r.get("sector_code"))
               for r in rows if r.get("sector_code")}
    if value in sectors and SECTOR_CODE.match(value):
        return _sector_target(value, sectors[value])
    for row in rows:
        sector = str(row.get("sector_code") or "")
        if value and row.get("industry_code") == value and SECTOR_CODE.match(sector):
            name = str(row.get("industry_name") or value)
            if own_guide and SECTOR_CODE.match(value):
                return _sub_target(value, name, sector)
            return _sector_target(sector, sectors.get(sector, sector),
                                  {"industry_code": value, "industry_name": name})
    raise _unknown_scope()


def _guide_target(guide_id: str) -> dict:
    """The target of a guide id that has no row yet: the general guide, or a
    published sector's. 422 for any other id, 503 when the master is down."""
    if guide_id == GENERAL:
        return _general_target()
    if not GUIDE_ID.match(guide_id or ""):
        raise _unknown_scope()
    if guide_id.startswith("sub-"):
        code = guide_id[len("sub-"):]
        for row in _published():
            sector = str(row.get("sector_code") or "")
            if row.get("industry_code") == code and SECTOR_CODE.match(sector):
                return _sub_target(code, str(row.get("industry_name") or code), sector)
        raise _unknown_scope()
    code = guide_id[len("sector-"):]
    for row in _published():
        if row.get("sector_code") == code:
            return _sector_target(code, str(row.get("sector_name") or code))
    raise _unknown_scope()


def _ensure_guide(target: dict) -> None:
    with _db() as db:
        if db.get(KnowledgeGuide, target["guide_id"]) is not None:
            return
        db.add(KnowledgeGuide(id=target["guide_id"], scope=target["scope"],
                              sector_code=target["sector_code"], name=target["name"],
                              current_version_no=0))
        try:
            db.commit()
        except IntegrityError:  # made by a request beside this one
            db.rollback()


# ================================================================ template
def _template() -> dict:
    """The knowledge template, or the reason it cannot be used."""
    template = clients.knowledge_template()
    sections = [s for s in template.get("sections") or [] if s.get("code") != OVERVIEW]
    return {**template, "sections": sections}


def _template_now() -> dict:
    """The knowledge template for a write a person is waiting on: 503 when it
    cannot be read."""
    try:
        template = _template()
    except Exception:
        raise _template_unavailable()
    if not template["sections"] or len(template["sections"]) > MAX_SECTIONS:
        raise _template_unavailable()
    return template


def _sections_meta(template_sections: list, previous: list[list], content: dict) -> list[dict]:
    """A new version's sections (spec §6.4): the template's in order, then any
    earlier section that still has text but has left the template, under its
    old name. Text is never dropped quietly when a template changes."""
    sections = (content or {}).get("sections") or {}
    meta, seen = [], set()
    for entry in template_sections or []:
        code = entry.get("code")
        if code and code not in seen:
            meta.append({"code": code, "name": entry.get("name") or code})
            seen.add(code)
    for earlier in previous:
        for entry in earlier or []:
            code = entry.get("code")
            if code and code not in seen and sections.get(code):
                meta.append({"code": code, "name": entry.get("name") or code})
                seen.add(code)
    for code in sorted(set(sections) - seen):
        if sections.get(code):
            meta.append({"code": code, "name": code})
    return meta


# ================================================================== reading
def _version(db, guide_id: str, version_no: int | None) -> KnowledgeGuideVersion | None:
    if not version_no:
        return None
    return db.scalar(select(KnowledgeGuideVersion).where(
        KnowledgeGuideVersion.guide_id == guide_id,
        KnowledgeGuideVersion.version_no == version_no))


def _guide_name(db, guide_id: str) -> str:
    guide = db.get(KnowledgeGuide, guide_id)
    return guide.name if guide else (GENERAL_NAME if guide_id == GENERAL else guide_id)


def _summary(db, row: KnowledgeUpload) -> dict:
    return row.summary(_guide_name(db, row.guide_id))


def upload_summary(upload_id: str) -> dict:
    with _db() as db:
        row = db.get(KnowledgeUpload, upload_id)
        if row is None:
            raise ApiError.not_found("upload")
        return _summary(db, row)


def _guide_full(db, guide: KnowledgeGuide) -> dict:
    current = _version(db, guide.id, guide.current_version_no)
    return {"guide_id": guide.id, "scope": guide.scope, "sector_code": guide.sector_code or "",
            "name": guide.name, "version_no": guide.current_version_no,
            "content": block.normalise_content(current.content if current else None),
            "sections_meta": list(current.sections_meta or []) if current else [],
            "upload_refs": list(current.upload_refs or []) if current else [],
            "chars": current.chars if current else 0,
            "est_tokens": current.est_tokens if current else 0,
            "updated_at": iso(guide.updated_at) if current else None,
            "updated_by": current.created_by if current else None}


# =================================================================== upload
def create_upload(body: bytes, content_type: str, principal) -> tuple[int, dict]:
    """POST /api/knowledge/uploads (spec §2.4), checks in order, each stopping
    the upload: fields, file type and size, scope, duplicates, the virus
    check, text. Answers (status, summary)."""
    parts = extract.parse_multipart(body, content_type)
    if parts is None:
        raise _invalid("not_multipart", "Send the file as a form upload.")
    form = _form(parts)
    content, ext = form.pop("content"), form.pop("extension")
    names = form.pop("names")
    # 2. file type and size, the case documents' own check
    failure = vaf._validation_failure(ext, content, max_mb=settings.knowledge_max_upload_mb)
    if failure:
        reason = ("extension_not_allowed" if failure.startswith("file type")
                  else "empty_file" if failure == "empty file" else "too_large")
        raise _invalid(reason, {
            "extension_not_allowed": "This kind of file is not accepted. Upload a .pdf, "
                                     ".docx, .xlsx, .csv or .txt file.",
            "empty_file": "The file is empty.",
            "too_large": f"The file is larger than {settings.knowledge_max_upload_mb} MB."}[
            reason])
    # 3. scope
    target = resolve_scope(form.pop("scope"))
    # 4. a live upload of the same bytes
    sha256 = hashlib.sha256(content).hexdigest()
    _refuse_duplicate(sha256=sha256)
    fields = {"kind": form["kind"], "source": "upload", "scope": target["scope"],
              "sector_code": target["sector_code"], "industry_code": target["industry_code"],
              "guide_id": target["guide_id"], "product": _screened_product(form["product"],
                                                                           names),
              "country": form["country"], "year": form["year"], "sha256": sha256,
              "size_bytes": len(content), "extension": ext, "created_by": principal.username}
    # 5. the virus check, the bank's own policy, under a neutral name
    verdict = av.scan(content, f"knowledge{ext}")
    if verdict:
        code = ("malware_signature" if verdict.startswith("malware signature")
                else "malware_detected" if verdict.startswith("malware detected")
                else "av_unavailable")
        _ensure_guide(target)
        upload_id = _insert({**fields, "status": "quarantined", "failure_code": code})
        with _db() as db:
            row = db.get(KnowledgeUpload, upload_id)
            summary = _summary(db, row)
        audit.emit(settings, action="settings.knowledge_upload_quarantined",
                   entity_type="knowledge_upload", entity_id=upload_id,
                   entity_label=summary["reference"], principal=principal,
                   detail={"reference": summary["reference"], "sha256": sha256,
                           "size_bytes": len(content), "extension": ext,
                           "failure_code": code})
        return 201, summary
    # 6. the text, read in memory; no OCR, which would send the file elsewhere
    text = read_upload_text(content, ext)
    del content
    return _received(target, fields, text or "", names, principal)


def _form(parts: list[extract.Part]) -> dict:
    """The form's fields, each held to its rule (spec §2.1)."""
    files = [part for part in parts if part.filename]
    named = [part for part in files if part.name == "file"]
    if len(files) > 1:
        raise _invalid("bad_field", "Send exactly one file.", "file")
    if not named:
        raise _invalid("missing_field", "Choose a file to upload.", "file")
    values: dict[str, str] = {}
    for part in parts:
        if part.filename or not part.name or part.name in values:
            continue
        try:
            values[part.name] = part.payload.decode("utf-8")
        except UnicodeDecodeError:
            raise _invalid("bad_field", f"{part.name} could not be read.", part.name)
    for field in ("kind", "scope"):
        if not values.get(field, "").strip():
            raise _invalid("missing_field", f"Choose the {field}.", field)
    kind = values["kind"].strip()
    if kind not in UPLOAD_KINDS:
        raise _invalid("bad_field", "Choose a past proposal, a sector study, a note or "
                                    "another kind of file.", "kind")
    product = values.get("product", "").strip()
    if not PRODUCT.match(product):
        raise _invalid("bad_field", "A product is at most 64 letters, digits, spaces, "
                                    "hyphens or underscores.", "product")
    country = values.get("country", "").strip()
    if country and not COUNTRY.match(country):
        raise _invalid("bad_field", "A country is a two-letter code in capitals.", "country")
    year_text = values.get("year", "").strip()
    year = None
    if year_text:
        if not year_text.isdigit() or not 1950 <= int(year_text) <= 2100:
            raise _invalid("bad_field", "A year is a whole number from 1950 to 2100.", "year")
        year = int(year_text)
    # the extension is the one thing read from the filename
    return {"content": named[0].payload, "extension": PurePath(named[0].filename).suffix.lower(),
            "kind": kind, "scope": values["scope"].strip(), "product": product,
            "country": country, "year": year, "names": _names(values.get("names_to_remove"))}


def _refuse_duplicate(*, sha256: str, cam_id: str = "", source: str = "",
                      other_than: str = "", db=None) -> None:
    """409 when a live upload holds the same file, or the same memo by the same
    source: a memo's own text and its analysts' edits are one upload each."""
    if db is None:
        with _db() as db:
            return _refuse_duplicate(sha256=sha256, cam_id=cam_id, source=source,
                                     other_than=other_than, db=db)
    q = select(KnowledgeUpload).where(KnowledgeUpload.status.in_(LIVE))
    if other_than:
        q = q.where(KnowledgeUpload.id != other_than)
    match = KnowledgeUpload.sha256 == sha256
    if cam_id:
        same_memo = KnowledgeUpload.source_cam_id == cam_id
        if source:
            same_memo = same_memo & (KnowledgeUpload.source == source)
        match = match | same_memo
    live = db.scalar(q.where(match).order_by(KnowledgeUpload.seq).limit(1))
    if live is not None:
        raise ApiError(409, "duplicate_upload",
                       f"This is already in the knowledge base as {live.reference}.",
                       {"reference": live.reference})


def _insert(fields: dict) -> str:
    """A new upload row, numbered max+1; a race for the number is retried once.

    A live row is checked for a duplicate again in the transaction that writes
    it: the first check ran before the virus check and the text, which take a
    while, so a request beside this one may have written the same file since.
    Two writes racing past both are told apart by the index on live files."""
    live = fields.get("status") in LIVE
    duplicate = {"sha256": fields["sha256"], "cam_id": fields.get("source_cam_id") or "",
                 "source": fields.get("source") or ""}
    for attempt in range(2):
        with _db() as db:
            if live:
                _refuse_duplicate(**duplicate, db=db)
            seq = (db.scalar(select(func.max(KnowledgeUpload.seq))) or 0) + 1
            row = KnowledgeUpload(seq=seq, reference=f"KB-{seq:04d}", stage="received",
                                  **fields)
            db.add(row)
            try:
                db.commit()
                return row.id
            except IntegrityError:
                db.rollback()
                if live:
                    _refuse_duplicate(**duplicate)  # the same file got in first
                if attempt:
                    raise
    raise RuntimeError("unreachable")


def _received(target: dict, fields: dict, text: str, names: list[str],
              principal) -> tuple[int, dict]:
    """§2.4 steps 6 and 7, for a file and for a memo alike."""
    _ensure_guide(target)
    if not text.strip():
        upload_id = _insert({**fields, "status": "failed", "failure_code": "no_text"})
        summary = upload_summary(upload_id)
        audit.emit(settings, action="settings.knowledge_upload_failed",
                   entity_type="knowledge_upload", entity_id=upload_id,
                   entity_label=summary["reference"], principal=principal,
                   detail={"reference": summary["reference"], "stage": "received",
                           "failure_code": "no_text", "failure_detail": {},
                           "source": fields["source"], "notes_available": False})
        return 201, summary
    pieces = extract.chunks(text, settings.knowledge_chunk_chars)
    upload_id = _insert({**fields, "status": "processing", "chunks": len(pieces),
                         "chars": len(text)})
    del pieces
    summary = upload_summary(upload_id)
    audit.emit(settings, action="settings.knowledge_upload_received",
               entity_type="knowledge_upload", entity_id=upload_id,
               entity_label=summary["reference"], principal=principal,
               detail=_received_detail(fields, summary, names))
    start(upload_id, text, names, target.get("industry_name", ""))
    return 202, upload_summary(upload_id)


def _received_detail(fields: dict, summary: dict, names: list[str]) -> dict:
    """The received event's detail: the same keys for every source."""
    return {"reference": summary["reference"], "kind": fields["kind"],
            "source": fields["source"], "scope": fields["scope"],
            "sector_code": fields["sector_code"],
            "industry_code": fields["industry_code"], "guide_id": fields["guide_id"],
            "guide_name": summary["guide_name"],
            "sha256": fields["sha256"], "size_bytes": fields["size_bytes"],
            "extension": fields["extension"], "chars": summary["chars"],
            "chunks": summary["chunks"],
            "names_listed": len(names),
            "source_cam_id": fields.get("source_cam_id", "")}


# ================================================================ from memo
def memo_text(memo: dict) -> str:
    """The memo's sections in their order, as the output service assembles a
    memo for its chat: `# <part>` at each new part, then `## <name>` and the
    content. The generated sections are skipped, and so is the title, which
    carries the borrower's name (spec §7.3)."""
    sections = [s for s in memo.get("sections") or [] if isinstance(s, dict)]
    parts: list[str] = []
    current = None
    for section in sorted(sections, key=lambda s: s.get("order") or 0):
        if section.get("section_code") in GENERATED_SECTIONS:
            continue
        part = str(section.get("part") or "").strip()
        if part and part != current:
            parts.append(f"# {part}")
        current = part
        parts.append(f"## {section.get('name') or ''}\n\n{section.get('content') or ''}")
    return "\n\n".join(parts)


def create_from_memo(cam_id: str, scope: str | None, names_text: str | None,
                     principal) -> tuple[int, dict]:
    """POST /api/knowledge/uploads/from-memo (spec §7)."""
    cam_id = (cam_id or "").strip()
    if not CAM_ID.match(cam_id):
        # the route takes the id alone; the SPA reads it out of a pasted link
        raise _invalid("bad_field",
                       "Give the memo's id: letters, digits and hyphens, at most 64.", "cam_id")
    listed = _names(names_text)
    try:
        memo = clients.fetch_memo(cam_id)
    except ApiError as exc:
        if exc.status == 404:
            raise ApiError.not_found("memo")
        raise ApiError(503, "memo_unavailable", "The memo could not be read. Try again later.")
    except Exception:
        raise ApiError(503, "memo_unavailable", "The memo could not be read. Try again later.")
    if memo.get("status") != "final":
        raise ApiError(409, "memo_not_final",
                       "Only a finalised memo can be added to the knowledge base.")
    text = memo_text(memo)
    case_id = memo.get("case_id")
    with _db() as db:
        case = db.get(Case, case_id) if isinstance(case_id, str) and case_id else None
        party_names = [p.name for p in case.parties] + [case.borrower_name] if case else []
        industry = case.industry_code if case else ""
    listed = list(dict.fromkeys([*listed, *(n for n in party_names if n)]))
    if scope and scope.strip():
        target = resolve_scope(scope)
    elif industry:
        target = resolve_scope(industry, own_guide=False)
    else:
        raise _unknown_scope()
    data = text.encode("utf-8")
    sha256 = hashlib.sha256(data).hexdigest()
    _refuse_duplicate(sha256=sha256, cam_id=cam_id, source="finalised_memo")
    fields = {"kind": MEMO_KIND, "source": "finalised_memo", "scope": target["scope"],
              "sector_code": target["sector_code"], "industry_code": target["industry_code"],
              "guide_id": target["guide_id"], "product": "", "country": "", "year": None,
              "sha256": sha256, "size_bytes": len(data), "extension": "",
              "source_cam_id": cam_id, "created_by": principal.username}
    return _received(target, fields, text, listed, principal)


# =============================================================== from edits
# What analysts changed in the model's first draft of a finalised memo (spec
# "analysts' edits"). The output service serves the changed sections; `edits`
# cuts them down; the model writes general lessons from them; the notes, merge
# and screen steps and the admin's review are those of every other upload.
def _edits_id(cam_id: str | None) -> str:
    cam_id = (cam_id or "").strip()
    if not CAM_ID.match(cam_id):
        raise _invalid("bad_field",
                       "Give the memo's id: letters, digits and hyphens, at most 64.", "cam_id")
    return cam_id


def _read_edits(cam_id: str) -> tuple[dict | None, str, int | None]:
    """The memo's edits, or why they could not be read: `memo_not_final`, or
    `memo_unavailable` with the status the read was answered with (None when it
    was not answered). Codes only (D-9)."""
    try:
        memo = clients.fetch_edits(cam_id)
    except ApiError as exc:
        if exc.status == 409:
            return None, "memo_not_final", None
        return None, "memo_unavailable", exc.status
    except Exception:
        return None, "memo_unavailable", None
    if memo.get("status") != "final":
        return None, "memo_not_final", None
    return memo, "", None


def _edits_plan(memo: dict) -> dict:
    return edits.plan(memo, min_words=settings.knowledge_edits_min_words,
                      budget_chars=settings.knowledge_chunk_chars,
                      skip_codes=GENERATED_SECTIONS)


def _case_facts(case_id) -> tuple[list[str], str]:
    """Every party on the memo's case and the case's borrower name, for the
    screen, and the case's industry, as a finalised memo's upload takes them."""
    with _db() as db:
        case = db.get(Case, case_id) if isinstance(case_id, str) and case_id else None
        names = [p.name for p in case.parties] + [case.borrower_name] if case else []
        industry = case.industry_code if case else ""
    return list(dict.fromkeys(name for name in names if name)), industry or ""


def _edits_target(scope: str | None, industry: str) -> dict:
    """The scope given; else the sector of the case's industry; else, with no
    industry or one no published sector holds, the general guide. A master
    that cannot be read is a 503, never a guess."""
    if scope and scope.strip():
        return resolve_scope(scope)
    if industry:
        try:
            return resolve_scope(industry, own_guide=False)
        except ApiError as exc:
            if exc.code != "unknown_scope":
                raise
    return _general_target()


def _edits_fields(target: dict, cam_id: str, plan: dict, trigger: str, principal) -> dict:
    sha256, size = edits.digest(cam_id, plan["sections"])
    counts = plan["counts"]
    return {"kind": EDITS_KIND, "source": EDITS_KIND, "scope": target["scope"],
            "sector_code": target["sector_code"], "industry_code": target["industry_code"],
            "guide_id": target["guide_id"], "product": "", "country": "", "year": None,
            "sha256": sha256, "size_bytes": size, "extension": "", "source_cam_id": cam_id,
            "created_by": principal.username,
            "edit_summary": {"trigger": trigger,
                             **{key: counts[key] for key in EDIT_SUMMARY_KEYS}}}


def create_from_edits(cam_id: str | None, scope: str | None, names_text: str | None,
                      principal) -> tuple[int, dict]:
    """POST /api/knowledge/uploads/from-edits (spec "analysts' edits" §2.3, §2.7):
    an admin asks for a finalised memo's edits to be read, whether or not they
    were read when it was finalised. A refusal stores and records nothing."""
    cam_id = _edits_id(cam_id)
    if not settings.knowledge_block_enabled:
        raise ApiError(409, "knowledge_off",
                       "The knowledge base is switched off, so the edits were not read.")
    listed = _names(names_text)
    memo, reason, status = _read_edits(cam_id)
    if memo is None:
        if reason == "memo_not_final":
            raise ApiError(409, "memo_not_final",
                           "Only the edits to a finalised memo can be added.")
        if status == 404:
            raise ApiError.not_found("memo")
        raise ApiError(503, "memo_unavailable", "The memo could not be read. Try again later.")
    plan = _edits_plan(memo)
    counts = plan["counts"]
    if plan["outcome"] == "no_edits":
        raise ApiError(409, "no_edits",
                       "No analyst changed the model's draft of this memo enough to learn from.",
                       {"sections_total": counts["sections_total"]})
    if plan["outcome"] == "below_threshold":
        raise ApiError(409, "edits_below_threshold",
                       "The analysts changed too little in this memo to learn from.",
                       {"words_changed": counts["words_changed"],
                        "sections_changed": counts["sections_changed"],
                        "threshold_words": settings.knowledge_edits_min_words})
    party_names, industry = _case_facts(memo.get("case_id"))
    listed = list(dict.fromkeys([*listed, *party_names]))
    target = _edits_target(scope, industry)
    fields = _edits_fields(target, cam_id, plan, "admin", principal)
    _refuse_duplicate(sha256=fields["sha256"], cam_id=cam_id, source=EDITS_KIND)
    return _received_edits(target, fields, plan, listed, principal)


def _edits_reference(cam_id: str) -> str:
    """The newest edits upload of this memo, in any status."""
    with _db() as db:
        return db.scalar(select(KnowledgeUpload.reference).where(
            KnowledgeUpload.source == EDITS_KIND, KnowledgeUpload.source_cam_id == cam_id)
            .order_by(KnowledgeUpload.seq.desc()).limit(1)) or ""


def _skip(cam_id: str, reason: str, principal, **detail) -> tuple[int, dict]:
    """No suggestion from this memo's edits: one event, naming the memo by its
    id, with codes and counts only (spec §5.3)."""
    log.info("no suggestion from the edits to memo %s: %s", cam_id, reason)
    audit.emit(settings, action="settings.knowledge_edits_skipped", entity_type="cam",
               entity_id=cam_id, principal=principal,
               detail={"source_cam_id": cam_id, "trigger": "finalise", "reason": reason,
                       **detail})
    answer = {"outcome": "skipped", "reason": reason}
    if reason == "duplicate":
        answer["reference"] = detail.get("reference", "")
    return 200, answer


def offer_edits(cam_id: str | None, principal) -> tuple[int, dict]:
    """POST /api/knowledge/edits (spec §2.2, §2.7): a memo was finalised. At most
    one suggestion per memo, whatever became of an earlier one; every skip but
    `off` is recorded. Nothing here can change the memo, which is already
    signed."""
    cam_id = _edits_id(cam_id)
    if not (settings.knowledge_block_enabled and settings.knowledge_edits_auto):
        return 200, {"outcome": "skipped", "reason": "off"}
    earlier = _edits_reference(cam_id)
    if earlier:
        return _skip(cam_id, "duplicate", principal, reference=earlier)
    memo, reason, status = _read_edits(cam_id)
    if memo is None:
        if reason == "memo_not_final":
            return _skip(cam_id, reason, principal)
        return _skip(cam_id, reason, principal, http_status=status)
    plan = _edits_plan(memo)
    counts = plan["counts"]
    if plan["outcome"] == "no_edits":
        return _skip(cam_id, "no_edits", principal, sections_total=counts["sections_total"])
    if plan["outcome"] == "below_threshold":
        return _skip(cam_id, "below_threshold", principal,
                     sections_changed=counts["sections_changed"],
                     words_changed=counts["words_changed"],
                     threshold_words=settings.knowledge_edits_min_words)
    party_names, industry = _case_facts(memo.get("case_id"))
    try:
        target = _edits_target(None, industry)
    except ApiError:
        return _skip(cam_id, "industry_master_unavailable", principal)
    fields = _edits_fields(target, cam_id, plan, "finalise", principal)
    try:
        _refuse_duplicate(sha256=fields["sha256"], cam_id=cam_id, source=EDITS_KIND)
        _status, summary = _received_edits(target, fields, plan, party_names, principal)
    except ApiError as exc:
        if exc.code != "duplicate_upload":
            raise
        # a request beside this one got in first
        return _skip(cam_id, "duplicate", principal,
                     reference=(exc.details or {}).get("reference", ""))
    return 202, {"outcome": "suggested", "upload_id": summary["id"],
                 "reference": summary["reference"]}


def _received_edits(target: dict, fields: dict, plan: dict, names: list[str],
                    principal) -> tuple[int, dict]:
    """§2.7 step 10: the row, the received event, and the job. The changes go
    to the job alone; the row and the event keep their counts."""
    _ensure_guide(target)
    upload_id = _insert({**fields, "status": "processing", "chunks": 1,
                         "chars": plan["counts"]["chars"]})
    summary = upload_summary(upload_id)
    counts = fields["edit_summary"]
    audit.emit(settings, action="settings.knowledge_upload_received",
               entity_type="knowledge_upload", entity_id=upload_id,
               entity_label=summary["reference"], principal=principal,
               detail={**_received_detail(fields, summary, names),
                       "trigger": counts["trigger"],
                       "sections_changed": counts["sections_changed"],
                       "words_changed": counts["words_changed"],
                       "changes_sent": counts["changes_sent"],
                       "changes_dropped": counts["changes_dropped"]})
    log.info("the edits to memo %s were added as %s", fields["source_cam_id"],
             summary["reference"])
    start_edits(upload_id, plan["sections"], names, target.get("industry_name", ""))
    return 202, upload_summary(upload_id)


# ============================================================ the background
def start(upload_id: str, text: str, names: list[str], industry_label: str = "") -> None:
    """The notes and merge work for one upload (spec §2.5): on a thread of its
    own, or inline when `knowledge_run_inline`. The text and the names live
    only in the job's arguments, and the job gives them up as it starts."""
    _launch(_run_upload, upload_id, {"text": text, "names": list(names),
                                     "industry_label": industry_label})


def start_edits(upload_id: str, changes: list[dict], names: list[str],
                industry_label: str = "") -> None:
    """The edit-notes and merge work for one memo's edits ("analysts' edits"
    §3.4), as `start` runs a file's: the changes and the names live only in the
    job's arguments, and the job gives them up as it starts."""
    _launch(_run_edits, upload_id, {"edits": changes, "names": list(names),
                                    "industry_label": industry_label})


def start_merge(upload_id: str) -> None:
    """Step 2 alone, against the guide's current version (spec §5.4)."""
    _launch(_run_merge, upload_id, {})


def _launch(target, upload_id: str, job: dict) -> None:
    if settings.knowledge_run_inline:
        target(upload_id, job)
        return
    _spawn(target, upload_id, job)


def _spawn(target, upload_id: str, job: dict) -> None:
    threading.Thread(target=target, args=(upload_id, job), daemon=True,
                     name=f"knowledge-{upload_id[:8]}").start()


class _Failure(Exception):
    def __init__(self, code: str, detail: dict | None = None):
        super().__init__(code)
        self.code, self.detail = code, detail or {}


def _write(upload_id: str, **values) -> bool:
    """One write of the job's, made only while the upload is still processing:
    a discard wins over the job (spec §2.5)."""
    values.setdefault("updated_at", utcnow())
    with _db() as db:
        done = db.execute(update(KnowledgeUpload)
                          .where(KnowledgeUpload.id == upload_id,
                                 KnowledgeUpload.status == "processing")
                          .values(**values)
                          .execution_options(synchronize_session=False)).rowcount
        db.commit()
    return bool(done)


def _fail(upload_id: str, stage: str, code: str, detail: dict | None = None) -> None:
    detail = detail or {}
    if not _write(upload_id, status="failed", stage=stage, failure_code=code,
                  failure_detail=detail):
        return
    with _db() as db:
        row = db.get(KnowledgeUpload, upload_id)
        reference, source, kept = row.reference, row.source, row.notes is not None
    log.warning("knowledge upload %s failed at %s: %s", reference, stage, code)
    # what it was and whether its notes are kept: the words for the failure
    # depend on both (merge again, upload the file again, add the memo again)
    audit.emit(settings, action="settings.knowledge_upload_failed",
               entity_type="knowledge_upload", entity_id=upload_id, entity_label=reference,
               detail={"reference": reference, "stage": stage, "failure_code": code,
                       "failure_detail": detail, "source": source, "notes_available": kept})


def _ask(call, request: dict) -> dict:
    """One genai call. A failure is recorded by its status and codes, never by
    its message, which `raise_for_error` fills with genai's own (D-9)."""
    try:
        reply = call(request)
    except ApiError as exc:
        raise _Failure("model_error", {"http_status": exc.status,
                                       "error_code": safe_code(exc.code),
                                       "upstream": upstream_fields(exc.details)})
    except Exception:
        raise _Failure("model_error", {"http_status": None, "error_code": None,
                                       "upstream": None})
    if not isinstance(reply, dict) or reply.get("parse_ok") is not True:
        raise _Failure("model_reply_unusable")
    return reply


def _run_upload(upload_id: str, job: dict) -> None:
    text, listed = job.pop("text", ""), job.pop("names", [])
    industry_label = job.pop("industry_label", "")
    stage = "notes"
    try:
        index = _index(listed)
        del listed
        if not _write(upload_id, stage="notes"):
            return
        notes_calls = _notes(upload_id, text, index, industry_label)
        del text  # gone before the merge: the notes are all that is left of it
        if notes_calls is None:
            return
        stage = "merging"
        _merge(upload_id, index, notes_calls)
    except _Failure as failure:
        _fail(upload_id, stage, failure.code, failure.detail)
    except Exception as exc:  # never left processing: a restart would say "interrupted"
        log.error("knowledge upload %s stopped at %s (%s)", upload_id, stage,
                  type(exc).__name__)
        _fail(upload_id, stage, "interrupted")


def _run_merge(upload_id: str, job: dict) -> None:
    try:
        _merge(upload_id, _index(), 0)
    except _Failure as failure:
        _fail(upload_id, "merging", failure.code, failure.detail)
    except Exception as exc:
        log.error("knowledge upload %s stopped at merging (%s)", upload_id, type(exc).__name__)
        _fail(upload_id, "merging", "interrupted")


def _run_edits(upload_id: str, job: dict) -> None:
    changes, listed = job.pop("edits", []), job.pop("names", [])
    industry_label = job.pop("industry_label", "")
    stage = "notes"
    try:
        index = _index(listed)
        del listed
        if not _write(upload_id, stage="notes"):
            return
        notes_calls = _edit_notes(upload_id, changes, index, industry_label)
        del changes  # gone before the merge: the notes are all that is left of them
        if notes_calls is None:
            return
        stage = "merging"
        _merge(upload_id, index, notes_calls)
    except _Failure as failure:
        _fail(upload_id, stage, failure.code, failure.detail)
    except Exception as exc:  # never left processing: a restart would say "interrupted"
        log.error("knowledge upload %s stopped at %s (%s)", upload_id, stage,
                  type(exc).__name__)
        _fail(upload_id, stage, "interrupted")


def _edit_notes(upload_id: str, changes: list[dict], index: screen.NameIndex,
                industry_label: str) -> int | None:
    """Step 1 for the analysts' edits: the template, one edit-notes call, the
    notes screened and stored. 1, or None when the upload is no longer
    processing. When the model finds nothing that would hold for other memos,
    or nothing is left once the notes are cut and screened, no guide changes."""
    try:
        template = _template()
    except Exception:
        raise _Failure("template_unavailable")
    sections = template["sections"]
    if not sections:
        raise _Failure("template_unavailable")
    if len(sections) > MAX_SECTIONS:
        raise _Failure("template_too_large")
    if not _write(upload_id, template_key=str(template.get("template_key") or ""),
                  template_version=template.get("template_version"),
                  template_sections=sections):
        return None
    with _db() as db:
        row = db.get(KnowledgeUpload, upload_id)
        sector_label = _sector_label(db.get(KnowledgeGuide, row.guide_id))
    reply = _ask(clients.knowledge_edit_notes, {
        "edits": changes, "sections": sections, "sector_label": sector_label,
        "industry_label": industry_label})
    if reply.get("nothing_to_add") is True:
        raise _Failure("nothing_to_add")
    joined = block.normalise_content(_joined([reply], [s["code"] for s in sections]))
    notes, removals = screen.screen_content(joined, index)
    if not notes["overview"] and not notes["sections"]:
        raise _Failure("nothing_to_add")
    if not _write(upload_id, notes=notes, notes_removals=removals):
        return None
    return 1


def _notes(upload_id: str, text: str, index: screen.NameIndex,
           industry_label: str) -> int | None:
    """Step 1: the template, a notes call per chunk, the notes joined and
    screened and stored. The number of calls, or None when the upload is no
    longer processing."""
    try:
        template = _template()
    except Exception:
        raise _Failure("template_unavailable")
    sections = template["sections"]
    if not sections:
        raise _Failure("template_unavailable")
    if len(sections) > MAX_SECTIONS:
        raise _Failure("template_too_large")
    if not _write(upload_id, template_key=str(template.get("template_key") or ""),
                  template_version=template.get("template_version"),
                  template_sections=sections):
        return None
    with _db() as db:
        row = db.get(KnowledgeUpload, upload_id)
        context = {"kind": row.kind, "product": row.product or "", "country": row.country or "",
                   "year": row.year}
        sector_label = _sector_label(db.get(KnowledgeGuide, row.guide_id))
    replies = []
    for piece in extract.chunks(text, settings.knowledge_chunk_chars):
        replies.append(_ask(clients.knowledge_notes, {
            "text": piece, "sections": sections, "sector_label": sector_label,
            "industry_label": industry_label, **context}))
    joined = block.normalise_content(_joined(replies, [s["code"] for s in sections]))
    notes, removals = screen.screen_content(joined, index)
    if not notes["overview"] and not notes["sections"]:
        raise _Failure("notes_empty")
    if not _write(upload_id, notes=notes, notes_removals=removals):
        return None
    return len(replies)


def _sector_label(guide: KnowledgeGuide | None) -> str:
    if guide is None or guide.scope == GENERAL:
        return GENERAL_LABEL
    return guide.name


def _joined(replies: list[dict], codes: list[str]) -> dict:
    """The chunks' notes per field in chunk order, an exact repeat of a line
    kept once. Only the requested sections are kept."""
    fields: dict[str, list[str]] = {OVERVIEW: [], **{code: [] for code in codes}}
    for reply in replies:
        notes = reply.get("notes") if isinstance(reply.get("notes"), dict) else {}
        if isinstance(notes.get("overview"), str):
            fields[OVERVIEW].append(notes["overview"])
        sections = notes.get("sections") if isinstance(notes.get("sections"), dict) else {}
        for code, text in sections.items():
            if code in fields and code != OVERVIEW and isinstance(text, str):
                fields[code].append(text)
    out: dict[str, str] = {}
    for field, texts in fields.items():
        lines, seen = [], set()
        for text in texts:
            for line in text.splitlines():
                if line.strip():
                    if line in seen:
                        continue
                    seen.add(line)
                lines.append(line)
        out[field] = "\n".join(lines)
    return {"overview": out.pop(OVERVIEW), "sections": out}


def _merge(upload_id: str, index: screen.NameIndex, notes_calls: int) -> None:
    """Step 2: each field with notes merged into the guide's current text, or
    taken as it is where the guide has none, and screened again."""
    if not _write(upload_id, stage="merging"):
        return
    with _db() as db:
        row = db.get(KnowledgeUpload, upload_id)
        notes = block.normalise_content(row.notes)
        notes_removals = list(row.notes_removals or [])
        purposes = {s["code"]: s for s in row.template_sections or []}
        guide = db.get(KnowledgeGuide, row.guide_id)
        base_no = guide.current_version_no if guide else 0
        current = _version(db, row.guide_id, base_no)
        base = block.normalise_content(current.content if current else None)
        sector_label = _sector_label(guide)
        reference = row.reference
    proposal = {"overview": base["overview"], "sections": dict(base["sections"])}
    merge_calls = 0
    fields = ([(OVERVIEW, notes["overview"])] if notes["overview"] else []) + \
        list(notes["sections"].items())
    # every field the merge writes, normalised first so each removal's
    # offsets point into the stored text, then screened together below
    written: dict = {"overview": "", "sections": {}}
    for field, text in fields:
        existing = base["overview"] if field == OVERVIEW else base["sections"].get(field, "")
        if existing:
            section = ({"code": OVERVIEW, "name": "Overview", "purpose": ""} if field == OVERVIEW
                       else {"code": field,
                             "name": (purposes.get(field) or {}).get("name") or field,
                             "purpose": (purposes.get(field) or {}).get("purpose") or ""})
            reply = _ask(clients.knowledge_merge, {"section": section,
                                                   "sector_label": sector_label,
                                                   "current": existing, "notes": text})
            merge_calls += 1
            merged = reply.get("text")
            if not isinstance(merged, str) or not merged.strip():
                raise _Failure("model_reply_unusable")
        else:
            merged = text
        if field == OVERVIEW:
            written["overview"] = block.normalise_text(merged)
        else:
            written["sections"][field] = block.normalise_text(merged)
    # One screen over every field the merge wrote, as the notes were screened
    # (VS-16): a name the merge writes with its suffix in one section is learnt
    # for all of them, so its bare mention in another goes too. Each removal
    # names its own field. What the screen removes here is from what the merge
    # wrote; a placeholder the guide or the notes already hold was removed at
    # an earlier write.
    screened, removals = screen.screen_content(written, index)
    if notes["overview"]:
        proposal["overview"] = screened["overview"]
    for field in written["sections"]:
        proposal["sections"][field] = screened["sections"].get(field, "")
    proposal = block.normalise_content(proposal)
    changed = [OVERVIEW] if proposal["overview"] != base["overview"] else []
    changed += sorted(code for code in set(proposal["sections"]) | set(base["sections"])
                      if proposal["sections"].get(code, "") != base["sections"].get(code, ""))
    if not _write(upload_id, proposal=proposal, proposal_removals=removals,
                  base_version_no=base_no, status="ready", stage="done"):
        return
    audit.emit(settings, action="settings.knowledge_upload_ready",
               entity_type="knowledge_upload", entity_id=upload_id, entity_label=reference,
               detail={"reference": reference, "guide_id": guide.id if guide else "",
                       "guide_name": guide.name if guide else "",
                       "base_version_no": base_no, "sections_changed": changed,
                       "removal_counts": screen.counts(notes_removals + removals),
                       "notes_calls": notes_calls, "merge_calls": merge_calls})


def add_columns() -> None:
    """At startup, before `fail_interrupted` reads the table: the column this
    build adds to an upload table made before it ("analysts' edits" §5.2).
    `create_all` builds a new table whole but never alters one."""
    try:
        ensure_columns(_sessions.kw["bind"], "knowledge_uploads", {"edit_summary": "JSON"})
    except Exception as exc:
        log.error("could not add the knowledge upload columns (%s)", type(exc).__name__)


def fail_interrupted() -> None:
    """At startup: an upload still `processing` was being read on a thread
    that no longer exists, and its text was in memory and is gone. It fails
    as `interrupted`; notes already stored can still be merged again."""
    try:
        with _db() as db:
            rows = db.scalars(select(KnowledgeUpload).where(
                KnowledgeUpload.status == "processing")).all()
            stale = [(row.id, row.reference, row.stage, row.source, row.notes is not None)
                     for row in rows]
            for row in rows:
                row.status, row.failure_code, row.failure_detail = "failed", "interrupted", {}
                row.updated_at = utcnow()
            if rows:
                db.commit()
    except Exception as exc:
        log.error("could not check for interrupted knowledge uploads (%s)", type(exc).__name__)
        return
    for upload_id, reference, stage, source, kept in stale:
        audit.emit(settings, action="settings.knowledge_upload_failed",
                   entity_type="knowledge_upload", entity_id=upload_id, entity_label=reference,
                   detail={"reference": reference, "stage": stage,
                           "failure_code": "interrupted", "failure_detail": {},
                           "source": source, "notes_available": kept})
    if stale:
        log.warning("marked %d interrupted knowledge upload(s) failed", len(stale))


# ================================================================== review
def list_uploads(status: str | None) -> list[dict]:
    """Upload summaries, newest first; no notes and no proposal."""
    with _db() as db:
        q = select(KnowledgeUpload)
        wanted = [s for s in (status or "").split(",") if s.strip()]
        if wanted:
            q = q.where(KnowledgeUpload.status.in_([s.strip() for s in wanted]))
        rows = db.scalars(q.order_by(KnowledgeUpload.created_at.desc(),
                                     KnowledgeUpload.seq.desc()).limit(500)).all()
        names = {g.id: g.name for g in db.scalars(select(KnowledgeGuide)).all()}
        return [row.summary(names.get(row.guide_id, row.guide_id)) for row in rows]


def _diff(before: str, after: str, from_label: str, to_label: str) -> str:
    """As the output service writes a section's diff."""
    return "\n".join(difflib.unified_diff((before or "").splitlines(),
                                          (after or "").splitlines(),
                                          fromfile=from_label, tofile=to_label, lineterm=""))


def upload_detail(upload_id: str) -> dict:
    """The summary, and the guide before and after (spec §5.2)."""
    with _db() as db:
        row = db.get(KnowledgeUpload, upload_id)
        if row is None:
            raise ApiError.not_found("upload")
        out = _summary(db, row)
        guide = db.get(KnowledgeGuide, row.guide_id)
        current_no = guide.current_version_no if guide else 0
        base_no = row.base_version_no
        base = _version(db, row.guide_id, base_no)
        before = block.normalise_content(base.content if base else None)
        meta = _sections_meta(row.template_sections or [],
                              [base.sections_meta if base else []], row.proposal or {})
        proposal = row.proposal
        # what the screen removed from this upload: from its notes, then from
        # what the merge wrote. Not the placeholders the guide already held.
        removals = list(row.notes_removals or []) + list(row.proposal_removals or [])
        notes_available = row.notes is not None
    sections = []
    if proposal is not None:
        after = block.normalise_content(proposal)
        names = [(OVERVIEW, "Overview")] + [(m["code"], m["name"]) for m in meta]
        for code, name in names:
            was = before["overview"] if code == OVERVIEW else before["sections"].get(code, "")
            now = after["overview"] if code == OVERVIEW else after["sections"].get(code, "")
            if code != OVERVIEW and not was and not now:
                continue
            sections.append({"code": code, "name": name, "before": was, "after": now,
                             "changed": was != now,
                             "diff": _diff(was, now, f"version {base_no or 0}", "proposal")})
    else:
        removals = []
    return {**out, "current_version_no": current_no,
            "guide_changed": base_no is not None and current_no != base_no,
            "notes_available": notes_available, "sections": sections,
            "removals": removals, "removal_counts": screen.counts(removals)}


def _write_version(db, guide: KnowledgeGuide, *, content: dict, meta: list, source: str,
                   template_key: str, template_version, upload_id, upload_refs: list,
                   note: str, removals: list, base_version_no,
                   principal) -> KnowledgeGuideVersion:
    """`removals` is what the screen removed at this write (spec §1.4): from an
    admin's edit, and nothing for text that was not screened again."""
    rendered = block.render_guide(block.name_line(guide.scope, guide.name), content, meta)
    version = KnowledgeGuideVersion(
        guide_id=guide.id, version_no=guide.current_version_no + 1, content=content,
        sections_meta=meta, template_key=template_key or "", template_version=template_version,
        source=source, upload_id=upload_id, upload_refs=upload_refs, change_note=note,
        removals=removals, base_version_no=base_version_no,
        sha256=block.content_sha256(content), chars=len(rendered),
        est_tokens=heuristic_count(rendered), created_by=principal.username)
    db.add(version)
    guide.current_version_no = version.version_no
    guide.updated_at = utcnow()
    return version


def accept(upload_id: str, content: dict | None, note: str, principal) -> dict:
    """POST .../accept (spec §5.3)."""
    with _db() as db:
        row = db.get(KnowledgeUpload, upload_id)
        if row is None:
            raise ApiError.not_found("upload")
        if row.status != "ready" or row.proposal is None:
            raise ApiError(409, "not_ready", "Only a proposal that is ready can be accepted.")
        guide = db.get(KnowledgeGuide, row.guide_id)
        if guide is None or guide.current_version_no != (row.base_version_no or 0):
            raise _guide_changed(row.base_version_no,
                                 guide.current_version_no if guide else 0)
        template_sections = list(row.template_sections or [])
        current = _version(db, guide.id, guide.current_version_no)
        previous_meta = list(current.sections_meta or []) if current else []
        proposed = block.normalise_content(row.proposal)
    allowed = {m.get("code") for m in previous_meta} | {s.get("code") for s in template_sections}
    index = _index()
    if content is not None:
        unknown = sorted(set((content.get("sections") or {})) - allowed)
        if unknown:
            raise ApiError(422, "unknown_section",
                           "A section is not in this guide or the memo template.",
                           {"codes": unknown})
        # only the fields the admin changed from the proposal, which was
        # screened when it was written, are screened again (VS-9)
        saved, removals = _screen_changed(content, proposed, index)
    else:
        # the proposal as it was screened: nothing is screened, or removed, here
        saved, removals = None, []
    note = _screened(note, index)
    with _db() as db:
        row = db.get(KnowledgeUpload, upload_id)
        guide = db.get(KnowledgeGuide, row.guide_id)
        proposal = block.normalise_content(row.proposal)
        edited = saved is not None and saved != proposal
        saved = proposal if saved is None else saved
        if guide.current_version_no != (row.base_version_no or 0):
            raise _guide_changed(row.base_version_no, guide.current_version_no)
        current = _version(db, guide.id, guide.current_version_no)
        sha256 = block.content_sha256(saved)
        unchanged = current is not None and current.sha256 == sha256
        if unchanged:
            version_no = current.version_no
        else:
            meta = _sections_meta(template_sections, [previous_meta], saved)
            version_no = _write_version(
                db, guide, content=saved, meta=meta,
                source=(row.source if row.source in ("finalised_memo", EDITS_KIND)
                        else "upload"),
                template_key=row.template_key, template_version=row.template_version,
                upload_id=row.id,
                upload_refs=[*((current.upload_refs or []) if current else []),
                             row.reference],
                note=note, removals=removals, base_version_no=row.base_version_no,
                principal=principal).version_no
        moved = db.execute(update(KnowledgeUpload)
                           .where(KnowledgeUpload.id == upload_id,
                                  KnowledgeUpload.status == "ready")
                           .values(status="accepted", decision="accepted", decision_note=note,
                                   accepted_version_no=version_no, notes=None, proposal=None,
                                   decided_by=principal.username, decided_at=utcnow(),
                                   updated_at=utcnow())
                           .execution_options(synchronize_session=False)).rowcount
        if not moved:
            db.rollback()
            raise ApiError(409, "not_ready", "Only a proposal that is ready can be accepted.")
        try:
            db.commit()
        except IntegrityError:  # two accepts raced for the same version number
            db.rollback()
            raise _guide_changed(row.base_version_no, guide.current_version_no)
        # the upload moved by a statement of its own: read both rows again
        db.expire_all()
        guide = db.get(KnowledgeGuide, row.guide_id)
        out = {"upload": _summary(db, db.get(KnowledgeUpload, upload_id)),
               "guide": _guide_full(db, guide), "version_no": version_no,
               "unchanged": unchanged, "removals": removals}
        reference, base_version_no = row.reference, row.base_version_no
    audit.emit(settings, action="settings.knowledge_upload_accepted",
               entity_type="knowledge_upload", entity_id=upload_id, entity_label=reference,
               principal=principal,
               detail={"reference": reference, "guide_id": out["guide"]["guide_id"],
                       "guide_name": out["guide"]["name"],
                       "version_no": version_no, "base_version_no": base_version_no,
                       "sha256": sha256, "unchanged": unchanged, "edited": edited,
                       "removal_counts": screen.counts(out["removals"])})
    return out


def remerge(upload_id: str, principal) -> dict:
    """POST .../remerge (spec §5.4): allowed when ready or failed with notes."""
    with _db() as db:
        row = db.get(KnowledgeUpload, upload_id)
        if row is None:
            raise ApiError.not_found("upload")
        if row.status not in ("ready", "failed") or row.notes is None:
            raise ApiError(409, "not_remergeable",
                           "This upload has no notes to merge again.")
        # a failed upload is not live, so the same file may have come in again
        # since: merging this one again would make two live copies of it
        duplicate = {"sha256": row.sha256, "cam_id": row.source_cam_id or "",
                     "source": row.source, "other_than": upload_id}
        _refuse_duplicate(**duplicate, db=db)
        try:
            moved = db.execute(update(KnowledgeUpload)
                               .where(KnowledgeUpload.id == upload_id,
                                      KnowledgeUpload.status == row.status)
                               .values(status="processing", stage="merging", failure_code="",
                                       failure_detail={}, proposal=None,
                                       proposal_removals=[], base_version_no=None,
                                       updated_at=utcnow())
                               .execution_options(synchronize_session=False)).rowcount
            db.commit()
        except IntegrityError:  # the same file got in beside this request
            db.rollback()
            _refuse_duplicate(**duplicate)
            raise
    if not moved:
        raise ApiError(409, "not_remergeable", "This upload has no notes to merge again.")
    start_merge(upload_id)
    return upload_summary(upload_id)


def discard(upload_id: str, note: str, principal) -> dict:
    """POST .../discard (spec §5.5): any status but accepted and discarded. A
    job still running sees the new status and writes nothing."""
    note = _screened(note, _index())
    for _attempt in range(2):
        with _db() as db:
            row = db.get(KnowledgeUpload, upload_id)
            if row is None:
                raise ApiError.not_found("upload")
            previous, failure_code = row.status, row.failure_code or ""
            if previous in ("accepted", "discarded"):
                # `reason` tells this refusal from the race below (V3B-7)
                raise ApiError(409, "not_discardable",
                               "This upload was already accepted or discarded.",
                               {"reason": "decided", "status": previous})
            moved = db.execute(update(KnowledgeUpload)
                               .where(KnowledgeUpload.id == upload_id,
                                      KnowledgeUpload.status == previous)
                               .values(status="discarded", decision="discarded",
                                       decision_note=note, notes=None, proposal=None,
                                       decided_by=principal.username, decided_at=utcnow(),
                                       updated_at=utcnow())
                               .execution_options(synchronize_session=False)).rowcount
            db.commit()
            reference = row.reference
        if moved:
            break
    else:
        raise ApiError(409, "not_discardable",
                       "This upload changed while it was being discarded. "
                       "Reload it and try again.", {"reason": "changed"})
    # the code it had stopped on, so the trail can tell a file the virus check
    # refused from one it could not reach the check for (V3B-4)
    audit.emit(settings, action="settings.knowledge_upload_discarded",
               entity_type="knowledge_upload", entity_id=upload_id, entity_label=reference,
               principal=principal,
               detail={"reference": reference, "previous_status": previous,
                       "failure_code": failure_code, "note": note})
    return upload_summary(upload_id)


# ================================================================== guides
def _guide_entry(guide_id, scope, sector_code, name, version=None, updated_at=None) -> dict:
    return {"guide_id": guide_id, "scope": scope, "sector_code": sector_code, "name": name,
            "version_no": version.version_no if version else 0,
            "chars": version.chars if version else 0,
            "est_tokens": version.est_tokens if version else 0,
            "updated_at": iso(updated_at) if version else None}


def list_guides() -> dict:
    """The general guide, each published sector's in code order with its
    sub-industries' stored guides after it, then any stored guide whose sector
    is no longer published (spec §6.1). A sub-industry's guide is listed once
    something is filed under it (D-24): seventy empty guides would bury the
    seventeen that every memo reads."""
    try:
        rows = clients.published_industries()
        unavailable = False
    except Exception:
        rows, unavailable = [], True
    sectors: dict[str, str] = {}
    for row in rows:
        code = str(row.get("sector_code") or "")
        if SECTOR_CODE.match(code):
            sectors.setdefault(code, str(row.get("sector_name") or code))
    with _db() as db:
        stored = {g.id: g for g in db.scalars(select(KnowledgeGuide)).all()}

        def entry(guide_id: str, scope: str, code: str, name: str) -> dict:
            guide = stored.get(guide_id)
            if guide is None:
                return _guide_entry(guide_id, scope, code, name)
            return _guide_entry(guide.id, guide.scope, guide.sector_code or "", guide.name,
                                _version(db, guide.id, guide.current_version_no),
                                guide.updated_at)

        out = [entry(GENERAL, GENERAL, "", GENERAL_NAME)]
        listed = {GENERAL}
        for code in sorted(sectors):
            out.append(entry(f"sector-{code}", "sector", code, sectors[code]))
            listed.add(f"sector-{code}")
            for guide_id in sorted(g for g, row in stored.items()
                                   if row.scope == SUB_INDUSTRY and row.sector_code == code):
                guide = stored[guide_id]
                out.append(entry(guide.id, guide.scope, code, guide.name))
                listed.add(guide_id)
        for guide_id in sorted(set(stored) - listed):
            guide = stored[guide_id]
            out.append(entry(guide.id, guide.scope, guide.sector_code or "", guide.name))
    return {"guides": out, "sectors_unavailable": unavailable}


def get_guide(guide_id: str) -> dict:
    with _db() as db:
        guide = db.get(KnowledgeGuide, guide_id)
        if guide is not None and guide.current_version_no:
            return _guide_full(db, guide)
    target = _readable_target(guide_id)
    try:
        meta = [{"code": s["code"], "name": s["name"]} for s in _template()["sections"]]
    except Exception:
        meta = []
    return {"guide_id": target["guide_id"], "scope": target["scope"],
            "sector_code": target["sector_code"],
            "name": guide.name if guide is not None else target["name"], "version_no": 0,
            "content": {"overview": "", "sections": {}}, "sections_meta": meta,
            "upload_refs": [], "chars": 0, "est_tokens": 0, "updated_at": None,
            "updated_by": None}


def _readable_target(guide_id: str) -> dict:
    """A guide id a person may read: a stored guide, the general guide, or a
    published sector's. 404 for anything else."""
    with _db() as db:
        guide = db.get(KnowledgeGuide, guide_id)
        if guide is not None:
            return {"guide_id": guide.id, "scope": guide.scope,
                    "sector_code": guide.sector_code or "", "name": guide.name}
    if not GUIDE_ID.match(guide_id or ""):
        raise ApiError.not_found("guide")
    try:
        return _guide_target(guide_id)
    except ApiError as exc:
        if exc.status == 422:
            raise ApiError.not_found("guide")
        if exc.code == "industry_master_unavailable":
            raise _master_unavailable(saving=False)
        raise


def list_versions(guide_id: str) -> list[dict]:
    _readable_target(guide_id)
    with _db() as db:
        rows = db.scalars(select(KnowledgeGuideVersion)
                          .where(KnowledgeGuideVersion.guide_id == guide_id)
                          .order_by(KnowledgeGuideVersion.version_no.desc())).all()
        return [row.summary() for row in rows]


def get_version(guide_id: str, version_no: int) -> dict:
    with _db() as db:
        version = _version(db, guide_id, version_no)
        if version is None:
            raise ApiError.not_found("version")
        return version.full()


def diff_versions(guide_id: str, from_version: int | None, to_version: int | None) -> dict:
    """The changed fields between two versions (spec §6.1); version 0 is the
    empty guide before the first."""
    with _db() as db:
        guide = db.get(KnowledgeGuide, guide_id)
        if guide is None:
            raise ApiError.not_found("guide")
        to_no = guide.current_version_no if to_version is None else to_version
        from_no = max(0, to_no - 1) if from_version is None else from_version
        versions = {}
        for number in (from_no, to_no):
            if number < 0 or number > guide.current_version_no:
                raise ApiError.not_found("version")
            version = _version(db, guide_id, number)
            if number and version is None:
                raise ApiError.not_found("version")
            versions[number] = version
        older, newer = versions[from_no], versions[to_no]
    before = block.normalise_content(older.content if older else None)
    after = block.normalise_content(newer.content if newer else None)
    names: dict[str, str] = {}
    for version in (newer, older):
        for entry in (version.sections_meta if version else None) or []:
            names.setdefault(entry.get("code"), entry.get("name") or entry.get("code"))
    order = [code for code in names if code] + sorted(
        (set(before["sections"]) | set(after["sections"])) - set(names))
    sections = []
    if before["overview"] != after["overview"]:
        sections.append({"code": OVERVIEW, "name": "Overview",
                         "diff": _diff(before["overview"], after["overview"],
                                       f"version {from_no}", f"version {to_no}")})
    for code in order:
        was, now = before["sections"].get(code, ""), after["sections"].get(code, "")
        if was != now:
            sections.append({"code": code, "name": names.get(code) or code,
                             "diff": _diff(was, now, f"version {from_no}", f"version {to_no}")})
    return {"from_version": from_no, "to_version": to_no, "sections": sections}


def edit_guide(guide_id: str, content: dict, note: str, base_version_no: int,
               names_text: str | None, principal) -> dict:
    """PUT /api/knowledge/guides/{guide_id} (spec §6.2)."""
    listed = _names(names_text)
    with _db() as db:
        guide = db.get(KnowledgeGuide, guide_id)
        stored = guide is not None
        current_no = guide.current_version_no if guide else 0
        current = _version(db, guide_id, current_no)
        previous_meta = list(current.sections_meta or []) if current else []
        # the version the edit was made against, as base_version_no says below
        read_at = block.normalise_content(current.content if current else None)
    target = None if stored else _guide_target(guide_id)
    if base_version_no != current_no:
        raise _guide_changed(base_version_no, current_no)
    template = _template_now()
    allowed = {m.get("code") for m in previous_meta} | \
        {s.get("code") for s in template["sections"]}
    unknown = sorted(set((content or {}).get("sections") or {}) - allowed)
    if unknown:
        raise ApiError(422, "unknown_section",
                       "A section is not in this guide or the memo template.",
                       {"codes": unknown})
    index = _index(listed)
    # the SPA sends every field: only those whose text the admin changed are
    # screened, together, with the names the admin listed (VS-9); a field left
    # as it was that still holds a listed name is named in the answer (V3B-1)
    saved, removals = _screen_changed(content, read_at, index)
    left_in = _listed_left_in(saved, read_at, listed)
    note = _screened(note, index)
    if target is not None:
        _ensure_guide(target)
    with _db() as db:
        guide = db.get(KnowledgeGuide, guide_id)
        if guide.current_version_no != base_version_no:
            raise _guide_changed(base_version_no, guide.current_version_no)
        current = _version(db, guide_id, guide.current_version_no)
        previous_meta = list(current.sections_meta or []) if current else []
        sha256 = block.content_sha256(saved)
        unchanged = current is not None and current.sha256 == sha256
        if unchanged:
            version_no = current.version_no
        else:
            version_no = _write_version(
                db, guide, content=saved,
                meta=_sections_meta(template["sections"], [previous_meta], saved),
                source="manual_edit", template_key=str(template.get("template_key") or ""),
                template_version=template.get("template_version"), upload_id=None,
                upload_refs=list(current.upload_refs or []) if current else [], note=note,
                removals=removals, base_version_no=base_version_no,
                principal=principal).version_no
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                raise _guide_changed(base_version_no, guide.current_version_no)
        guide = db.get(KnowledgeGuide, guide_id)
        db.refresh(guide)
        out = {"guide": _guide_full(db, guide), "version_no": version_no,
               "unchanged": unchanged, "removals": removals,
               "listed_names_left_in": left_in}
    audit.emit(settings, action="settings.knowledge_guide_edited",
               entity_type="knowledge_guide", entity_id=guide_id,
               entity_label=out["guide"]["name"], principal=principal,
               detail={"guide_id": guide_id, "version_no": version_no,
                       "base_version_no": base_version_no, "sha256": sha256,
                       "unchanged": unchanged,
                       "removal_counts": screen.counts(out["removals"]), "note": note})
    return out


def rollback(guide_id: str, version_no: int, note: str, base_version_no: int,
             principal) -> dict:
    """POST .../rollback (spec §6.3): an older version's content copied into a
    new version. History is never rewritten."""
    with _db() as db:
        guide = db.get(KnowledgeGuide, guide_id)
        if guide is None:
            raise ApiError.not_found("guide")
        if base_version_no != guide.current_version_no:
            raise _guide_changed(base_version_no, guide.current_version_no)
        if _version(db, guide_id, version_no) is None:
            raise ApiError.not_found("version")
    template = _template_now()
    note = _screened(note, _index())
    with _db() as db:
        guide = db.get(KnowledgeGuide, guide_id)
        if base_version_no != guide.current_version_no:
            raise _guide_changed(base_version_no, guide.current_version_no)
        source = _version(db, guide_id, version_no)
        current = _version(db, guide_id, guide.current_version_no)
        content = block.normalise_content(source.content)
        new = _write_version(
            db, guide, content=content,
            meta=_sections_meta(template["sections"],
                                [current.sections_meta if current else [],
                                 source.sections_meta], content),
            source="rollback", template_key=str(template.get("template_key") or ""),
            template_version=template.get("template_version"), upload_id=None,
            upload_refs=list(source.upload_refs or []), note=note, removals=[],
            base_version_no=base_version_no, principal=principal)
        new_no, sha256 = new.version_no, new.sha256
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise _guide_changed(base_version_no, guide.current_version_no)
        guide = db.get(KnowledgeGuide, guide_id)
        db.refresh(guide)
        out = {"guide": _guide_full(db, guide), "version_no": new_no,
               "from_version_no": version_no}
    audit.emit(settings, action="settings.knowledge_guide_rolled_back",
               entity_type="knowledge_guide", entity_id=guide_id,
               entity_label=out["guide"]["name"], principal=principal,
               detail={"guide_id": guide_id, "version_no": new_no,
                       "from_version_no": version_no, "base_version_no": base_version_no,
                       "sha256": sha256, "note": note})
    return out


# =================================================================== block
def _block_codes(raw_codes: str | None, field: str) -> list[str]:
    codes: list[str] = []
    for raw in (raw_codes or "").split(","):
        code = raw.strip()
        if not code:
            continue
        if not SECTOR_CODE.match(code):
            what = "a sector code" if field == "sectors" else "an industry code"
            raise ApiError.validation(f"{field}: '{code[:64]}' is not {what}")
        if code not in codes:
            codes.append(code)
    if len(codes) > MAX_BLOCK_SECTORS:
        kind = "sector" if field == "sectors" else "industry"
        raise ApiError.validation(f"{field}: at most {MAX_BLOCK_SECTORS} {kind} codes")
    return codes


def knowledge_block(sectors: str | None, industries: str | None = None) -> dict:
    """GET /api/knowledge/block (spec §8): the general guide, then each sector
    asked for in the order given, then each industry's own guide (a
    sub-industry's, D-24), as one canonical text. A guide not yet written adds
    nothing. Nothing is screened again here: the text was screened when it was
    written. No cap."""
    codes = _block_codes(sectors, "sectors")
    subs = _block_codes(industries, "industries")
    entries = []
    with _db() as db:
        for guide_id, scope, code in [(GENERAL, GENERAL, "")] + \
                [(f"sector-{c}", "sector", c) for c in codes] + \
                [(f"sub-{c}", SUB_INDUSTRY, c) for c in subs]:
            guide = db.get(KnowledgeGuide, guide_id)
            version = _version(db, guide_id, guide.current_version_no) if guide else None
            # a sub-industry's guide is filed under its industry's code
            entries.append({"guide_id": guide_id, "scope": guide.scope if guide else scope,
                            "sector_code": (guide.sector_code or code) if guide else code,
                            "name": guide.name if guide else (GENERAL_NAME if scope == GENERAL
                                                              else code),
                            "version_no": guide.current_version_no if guide else 0,
                            "content": version.content if version else None,
                            "sections_meta": version.sections_meta if version else []})
    return block.assemble(entries)
