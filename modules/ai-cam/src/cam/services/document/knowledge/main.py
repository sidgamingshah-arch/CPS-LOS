"""The knowledge base's HTTP surface (spec §2, §5 to §8), mounted on the
document service by `install`.

Two forms this module keeps, and why (spec §1.3):

  - It does not import `services/document/main.py`, which imports it. It builds
    its own auth dependencies from the same cached settings object, so both
    enforce one matrix.
  - Every route is a plain `def`. The endpoint sweep
    (tests/test_endpoint_authorisation.py) reads route functions of that kind
    and fails any that is not gated. The upload's body is read by an `async`
    dependency instead, listed AFTER the capability gate, so a caller without
    it is refused before a byte of the body is read.

    knowledge:read     the guides, their versions and diffs    business_admin,
                                                               analyst, reviewer,
                                                               auditor
    knowledge:manage   uploads, review, edits and rollbacks,   business_admin
                       and reading a memo's analysts' edits
    require_service    the block a run freezes, and the        service tokens
                       notice that a memo was finalised
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from cam.common.config import get_settings
from cam.common.errors import ApiError
from cam.common.security import Principal, make_auth_dependencies

from . import service

settings = get_settings("document")
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

router = APIRouter()

# the form around a file: its field names, boundaries and headers
FORM_OVERHEAD_BYTES = 1_048_576


def _too_large() -> ApiError:
    return ApiError(422, "invalid_upload",
                    f"The file is larger than {settings.knowledge_max_upload_mb} MB.",
                    {"reason": "too_large"})


async def read_upload_body(request: Request) -> tuple[bytes, str]:
    """The whole request body, in memory and nowhere else (spec §2.2).

    Starlette's form parser writes any file part over 1 MB to a temporary file
    on disk, and D-13 asks for the original to be gone once the notes are
    written. So the body is read here, counted as it arrives and refused past
    the cap, and parsed in memory by `extract.parse_multipart`."""
    cap = settings.knowledge_max_upload_mb * 1024 * 1024 + FORM_OVERHEAD_BYTES
    declared = request.headers.get("content-length")
    if declared and declared.strip().isdigit() and int(declared) > cap:
        raise _too_large()
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > cap:
            raise _too_large()
    return bytes(body), request.headers.get("content-type", "")


class GuideContent(BaseModel):
    overview: str = ""
    sections: dict[str, str] = Field(default_factory=dict)


class AcceptBody(BaseModel):
    content: GuideContent | None = None
    note: str = Field("", max_length=2000)


class NoteBody(BaseModel):
    note: str = Field("", max_length=2000)


class FromMemoBody(BaseModel):
    cam_id: str = ""
    scope: str | None = None
    names_to_remove: str | None = None


class FromEditsBody(BaseModel):
    cam_id: str = ""
    scope: str | None = None
    names_to_remove: str | None = None


class EditsNotice(BaseModel):
    cam_id: str = ""


class GuideEditBody(BaseModel):
    content: GuideContent
    note: str = Field("", max_length=2000)
    base_version_no: int = Field(ge=0)
    names_to_remove: str | None = None


class RollbackBody(BaseModel):
    version_no: int = Field(ge=1)
    note: str = Field("", max_length=2000)
    base_version_no: int = Field(ge=0)


# ================================================================== uploads
@router.post("/api/knowledge/uploads", status_code=202)
def create_upload(response: Response,
                  principal: Principal = Depends(require("knowledge:manage")),
                  upload: tuple[bytes, str] = Depends(read_upload_body)):
    """A file for the knowledge base: 202 while it is read, 201 when it was
    refused by the virus check or holds no text."""
    status, summary = service.create_upload(upload[0], upload[1], principal)
    response.status_code = status
    return summary


@router.post("/api/knowledge/uploads/from-memo", status_code=202)
def create_upload_from_memo(body: FromMemoBody, response: Response,
                            principal: Principal = Depends(require("knowledge:manage"))):
    """A finalised memo for the knowledge base (spec §7). The memo itself stays
    where it is: it is the bank's record, not a copy the knowledge base keeps."""
    status, summary = service.create_from_memo(body.cam_id, body.scope, body.names_to_remove,
                                               principal)
    response.status_code = status
    return summary


@router.post("/api/knowledge/uploads/from-edits", status_code=202)
def create_upload_from_edits(body: FromEditsBody, response: Response,
                             principal: Principal = Depends(require("knowledge:manage"))):
    """What analysts changed in a finalised memo's first draft, read for the
    knowledge base at an admin's request: for a memo finalised earlier, or to
    read a memo's edits again. The edits are read and never kept."""
    status, summary = service.create_from_edits(body.cam_id, body.scope,
                                                body.names_to_remove, principal)
    response.status_code = status
    return summary


@router.post("/api/knowledge/edits", status_code=202)
def offer_edits(body: EditsNotice, response: Response,
                principal: Principal = Depends(require_service)):
    """The output service's notice that a memo was finalised: its analysts'
    edits are read once, and a suggestion waits for an admin. Service tokens
    only; the memo's id is all that travels."""
    status, answer = service.offer_edits(body.cam_id, principal)
    response.status_code = status
    return answer


@router.get("/api/knowledge/uploads")
def list_uploads(status: str | None = None,
                 principal: Principal = Depends(require("knowledge:manage"))):
    return service.list_uploads(status)


@router.get("/api/knowledge/uploads/{upload_id}")
def get_upload(upload_id: str, principal: Principal = Depends(require("knowledge:manage"))):
    return service.upload_detail(upload_id)


@router.post("/api/knowledge/uploads/{upload_id}/accept")
def accept_upload(upload_id: str, body: AcceptBody,
                  principal: Principal = Depends(require("knowledge:manage"))):
    content = body.content.model_dump() if body.content is not None else None
    return service.accept(upload_id, content, body.note, principal)


@router.post("/api/knowledge/uploads/{upload_id}/remerge", status_code=202)
def remerge_upload(upload_id: str, principal: Principal = Depends(require("knowledge:manage"))):
    return service.remerge(upload_id, principal)


@router.post("/api/knowledge/uploads/{upload_id}/discard")
def discard_upload(upload_id: str, body: NoteBody,
                   principal: Principal = Depends(require("knowledge:manage"))):
    return service.discard(upload_id, body.note, principal)


# =================================================================== guides
@router.get("/api/knowledge/guides")
def list_guides(principal: Principal = Depends(require("knowledge:read"))):
    return service.list_guides()


@router.get("/api/knowledge/guides/{guide_id}")
def get_guide(guide_id: str, principal: Principal = Depends(require("knowledge:read"))):
    return service.get_guide(guide_id)


@router.put("/api/knowledge/guides/{guide_id}")
def edit_guide(guide_id: str, body: GuideEditBody,
               principal: Principal = Depends(require("knowledge:manage"))):
    return service.edit_guide(guide_id, body.content.model_dump(), body.note,
                              body.base_version_no, body.names_to_remove, principal)


@router.get("/api/knowledge/guides/{guide_id}/versions")
def list_versions(guide_id: str, principal: Principal = Depends(require("knowledge:read"))):
    return service.list_versions(guide_id)


@router.get("/api/knowledge/guides/{guide_id}/versions/{version_no}")
def get_version(guide_id: str, version_no: int,
                principal: Principal = Depends(require("knowledge:read"))):
    return service.get_version(guide_id, version_no)


@router.get("/api/knowledge/guides/{guide_id}/diff")
def diff_versions(guide_id: str, from_version: int | None = None,
                  to_version: int | None = None,
                  principal: Principal = Depends(require("knowledge:read"))):
    return service.diff_versions(guide_id, from_version, to_version)


@router.post("/api/knowledge/guides/{guide_id}/rollback")
def rollback_guide(guide_id: str, body: RollbackBody,
                   principal: Principal = Depends(require("knowledge:manage"))):
    return service.rollback(guide_id, body.version_no, body.note, body.base_version_no,
                            principal)


# ==================================================================== block
@router.get("/api/knowledge/block")
def get_block(sectors: str = "", industries: str = "",
              principal: Principal = Depends(require_service)):
    """The block a run freezes (spec §8): service tokens only. It writes no
    claim, so the gateway leaves it to this service; what it reads is open to
    every knowledge:read holder anyway. ``industries`` names the sub-industry
    guides to add after the sectors' (D-24)."""
    return service.knowledge_block(sectors, industries)


def install(app, session_factory) -> None:
    """Mount the knowledge base on the document service.

    The tables join the service's metadata on import, so its startup
    `create_all` builds them; that startup is registered at import, before
    this, so it runs first and `fail_interrupted` finds its table there."""
    from . import models  # noqa: F401 - the three tables, for create_all
    service.configure(session_factory)
    app.include_router(router)
    # a table made before a column was added gains it before anything reads it
    app.on_event("startup")(service.add_columns)
    app.on_event("startup")(service.fail_interrupted)
