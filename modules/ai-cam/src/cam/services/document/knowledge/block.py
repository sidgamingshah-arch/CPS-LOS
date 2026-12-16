"""The canonical text of a guide and of the block (spec §8.2). Pure.

D-15 sends the block, unchanged, first in every model call for a memo, so the
provider can cache it. That holds only if the same guides always render to
the same bytes: so each field is normalised the same way every time, the
guides come in the order asked for, no version number is written into the
text, and nothing is ever cut short (spec §8.3: there is no cap).
"""
from __future__ import annotations

import hashlib

from cam.common import audit
from cam.common.tokens import heuristic_count

OVERVIEW = "_overview"
GENERAL_LINE = "# General guide"


def name_line(scope: str, name: str) -> str:
    """`# General guide`, `# Industry guide: <name>` for a sector's, or
    `# Sub-industry guide: <name>` for an industry's (D-24: on screen and in
    the prompt the two levels are Industry and Sub-industry)."""
    if scope == "general":
        return GENERAL_LINE
    if scope == "sub_industry":
        return f"# Sub-industry guide: {name}"
    return f"# Industry guide: {name}"


def normalise_text(text: object) -> str:
    """CR LF and CR become LF, every line loses its trailing whitespace, and the
    blank lines at either end go."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def normalise_content(content: dict | None) -> dict:
    """`{"overview", "sections"}` with each field normalised and the empty
    sections left out: what is stored, hashed and rendered."""
    content = content or {}
    sections = {}
    for code, text in (content.get("sections") or {}).items():
        text = normalise_text(text)
        if text:
            sections[str(code)] = text
    return {"overview": normalise_text(content.get("overview")), "sections": sections}


def content_sha256(content: dict | None) -> str:
    """The hash a version carries: of `audit.canonical`, after normalising."""
    return hashlib.sha256(
        audit.canonical(normalise_content(content)).encode("utf-8")).hexdigest()


def render_guide(line: str, content: dict | None, sections_meta: list | None) -> str:
    """One guide: its name line, `## Overview` when it has one, then
    ``## <name> (`<code>`)`` for each section with text in `sections_meta`
    order, then any section the meta does not name, by code. Headings and
    texts joined by a blank line, no trailing newline; "" when nothing has
    text."""
    content = normalise_content(content)
    parts: list[str] = []
    if content["overview"]:
        parts += ["## Overview", content["overview"]]
    seen: set[str] = set()
    for meta in sections_meta or []:
        code = str((meta or {}).get("code") or "")
        if not code or code in seen:
            continue
        seen.add(code)
        text = content["sections"].get(code)
        if text:
            parts += [f"## {(meta or {}).get('name') or code} (`{code}`)", text]
    for code in sorted(set(content["sections"]) - seen):
        parts += [f"## {code} (`{code}`)", content["sections"][code]]
    return "\n\n".join([line, *parts]) if parts else ""


def render_block(guides) -> str:
    """The guides, each `(name_line, content, sections_meta)`, in the order
    given, the empty ones left out."""
    rendered = (render_guide(line, content, meta) for line, content, meta in guides)
    return "\n\n".join(text for text in rendered if text)


def assemble(entries: list[dict]) -> dict:
    """The block route's answer (spec §8.1), from guide records in block order:
    `{guide_id, scope, sector_code, name, version_no, content, sections_meta}`,
    `content` None for a guide with no version. A guide with no text is listed
    in `skipped` and left out."""
    texts, guides, skipped = [], [], []
    for entry in entries:
        text = render_guide(name_line(entry["scope"], entry["name"]), entry.get("content"),
                            entry.get("sections_meta"))
        if not text:
            skipped.append({"guide_id": entry["guide_id"], "reason": "empty"})
            continue
        texts.append(text)
        guides.append({key: entry[key] for key in
                       ("guide_id", "scope", "sector_code", "name", "version_no")})
    text = "\n\n".join(texts)
    return {"text": text, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "chars": len(text), "est_tokens": heuristic_count(text), "guides": guides,
            "skipped": skipped}
