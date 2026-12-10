"""The calls the knowledge base makes through the gateway (NFR-04), each a
small function so tests can replace it: the published industries, the
knowledge template, a finalised memo, what analysts changed in one, and the
three genai routes.

None of them fails open. A guide filed under a guessed sector would feed the
wrong memos (spec §2.3), so an industry list that cannot be read is an error
the caller answers 503, never an empty list. Every failure reaches the caller
as an exception, and the caller decides what is recorded: codes, never text
(D-9).
"""
from __future__ import annotations

from cam.common.config import get_settings
from cam.common.errors import ApiError
from cam.common.http import gateway_client, gateway_headers, genai_headers, raise_for_error

settings = get_settings("document")

# How long the background job waits on a genai call: longer than the gateway's
# own cut-off, so it hears genai's answer or the gateway's 502 rather than
# giving up first, as the orchestration worker does. It sends no wait of its
# own, so genai's deadline setting applies (ADR-0043).
GENAI_CLIENT_TIMEOUT_SECONDS = 1900.0
# How many characters of a section's prompt describe its purpose to the notes
# call: the rule output/headingmap.purpose_of applies, spelt here because a
# service does not import another service's modules.
MAX_PURPOSE_CHARS = 400


def published_industries() -> list[dict]:
    """`[{sector_code, sector_name, industry_code, industry_name}]` as
    master-config publishes them. Raises when they cannot be read."""
    with gateway_client(settings, timeout=10.0) as client:
        resp = client.get("/api/masters/published/industries",
                          headers=gateway_headers(settings))
    raise_for_error(resp, "published industries")
    rows = resp.json()
    if not isinstance(rows, list):
        raise ValueError("the published industries are not a list")
    return [row for row in rows if isinstance(row, dict)]


def knowledge_template() -> dict:
    """The template the guides follow (spec §3.5): `knowledge_template_key`,
    or the first published template by key when that is empty, resolved to
    `{template_key, template_version, sections: [{code, name, purpose}]}`."""
    key = (settings.knowledge_template_key or "").strip()
    with gateway_client(settings, timeout=15.0) as client:
        if not key:
            resp = client.get("/api/masters/published/templates",
                              headers=gateway_headers(settings))
            raise_for_error(resp, "published templates")
            rows = resp.json()
            keys = sorted(str(row["key"]) for row in rows
                          if isinstance(row, dict) and row.get("key")) \
                if isinstance(rows, list) else []
            if not keys:
                raise ApiError(409, "not_published", "no template is published")
            key = keys[0]
        resp = client.get(f"/api/masters/resolve/template/{key}",
                          headers=gateway_headers(settings))
        raise_for_error(resp, "resolve template")
        body = resp.json()
    sections = []
    for entry in (body.get("sections") or []) if isinstance(body, dict) else []:
        code = entry.get("section_code") if isinstance(entry, dict) else None
        if not code:
            continue
        payload = (entry.get("prompt") or {}).get("payload") or {}
        text = str(payload.get("prompt_text") or "").strip()
        sections.append({"code": str(code), "name": str(payload.get("section_name") or code),
                         "purpose": " ".join(text.split())[:MAX_PURPOSE_CHARS]})
    return {"template_key": key, "template_version": body.get("template_version"),
            "sections": sections}


def fetch_memo(cam_id: str) -> dict:
    """A memo as the output service serves it, read with a service token: the
    route admits `audit:read`, which service tokens hold (spec §7.2)."""
    with gateway_client(settings, timeout=30.0) as client:
        resp = client.get(f"/api/cams/{cam_id}", headers=gateway_headers(settings))
    raise_for_error(resp, "memo")
    body = resp.json()
    if not isinstance(body, dict):
        raise ValueError("the memo is not an object")
    return body


def fetch_edits(cam_id: str) -> dict:
    """What analysts changed in a finalised memo, read with a service token:
    the output service serves it to service tokens alone, and only for a final
    memo (spec "analysts' edits" section 1.2). Raises when it cannot be read."""
    with gateway_client(settings, timeout=30.0) as client:
        resp = client.get(f"/api/cams/{cam_id}/edits", headers=gateway_headers(settings))
    raise_for_error(resp, "memo edits")
    body = resp.json()
    if not isinstance(body, dict):
        raise ValueError("the memo's edits are not an object")
    return body


def knowledge_notes(request: dict) -> dict:
    """POST /api/genai/knowledge-notes: generic notes from one chunk (§3.2)."""
    with gateway_client(settings, timeout=GENAI_CLIENT_TIMEOUT_SECONDS) as client:
        resp = client.post("/api/genai/knowledge-notes", json=request,
                           headers=genai_headers(settings, None))
        raise_for_error(resp, "knowledge notes")
        return resp.json()


def knowledge_merge(request: dict) -> dict:
    """POST /api/genai/knowledge-merge: one field of a guide, merged (§3.3)."""
    with gateway_client(settings, timeout=GENAI_CLIENT_TIMEOUT_SECONDS) as client:
        resp = client.post("/api/genai/knowledge-merge", json=request,
                           headers=genai_headers(settings, None))
        raise_for_error(resp, "knowledge merge")
        return resp.json()


def knowledge_edit_notes(request: dict) -> dict:
    """POST /api/genai/knowledge-edit-notes: notes from what analysts changed
    in one memo's first draft (spec "analysts' edits" section 3.1)."""
    with gateway_client(settings, timeout=GENAI_CLIENT_TIMEOUT_SECONDS) as client:
        resp = client.post("/api/genai/knowledge-edit-notes", json=request,
                           headers=genai_headers(settings, None))
        raise_for_error(resp, "knowledge edit notes")
        return resp.json()
