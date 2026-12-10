"""Every number an env template sets carries its range beside it (ADR-0046).

`.env.example` says every number in it is checked at startup and that "the
ranges are given beside each below", and nineteen of the numbers it set had
none. The range beside each one is read here against the table of limits, so
the file cannot claim one the startup check does not hold, and a row that
changes cannot leave the file behind. The systemd env file, the other template
an operator copies and edits, is held to the same rule.

Beside a variable means on its own line, after the value, or in the comment
straight above it. A comment shared by several variables assigned straight
after it gives their ranges in the order they are assigned.

The systemd env file gives them only in the comment above. systemd's
`EnvironmentFile=` reads everything after the `=` as the value, a `#` and what
follows it included, so `CAM_WORKER_POOL_SIZE=8   # 1 to 64` reached every
service as a pool size that is not a number, and none of them started. Bash,
compose and python-dotenv, which read `.env.example`, drop a comment that
follows a value, but compose reads one that follows an empty value as the value
itself, so in `.env.example` too a note for a value left empty sits above it.
"""
from __future__ import annotations

import re

import pytest

from cam.common import limits
from cam.common.config import Settings
from tests.test_env_example import ROOT, assignments

SYSTEMD = "deploy/systemd/cam-platform.env.example"
TEMPLATES = (".env.example", SYSTEMD)
# an assignment, or one commented out as an example
ASSIGNED = re.compile(r"#?\s*(CAM_[A-Z0-9_]+)=(.*)")
# any variable's, the provider keys too, as systemd reads every line
ANY_ASSIGNED = re.compile(r"#?\s*([A-Z][A-Z0-9_]*)=(.*)")
NUMBER = r"(-?\d+(?:\.\d+)?)"
# the settings that are true or false, an unset one allowed
BOOLS = {f"CAM_{name.upper()}" for name, f in Settings.model_fields.items()
         if f.annotation in (bool, bool | None)}
BETWEEN = re.compile(rf"{NUMBER}\s+to\s+{NUMBER}")
AT_MOST = re.compile(rf"\b[Aa]t most {NUMBER}")
AT_LEAST = re.compile(rf"\b[Aa]t least {NUMBER}")

# the numeric variables the review found with no range beside them
REVIEWED = ["CAM_GENAI_TEMPERATURE", "CAM_GENAI_EMBED_DIM",
            "CAM_RAG_MAX_CHUNKS", "CAM_RETENTION_DAYS", "CAM_RETENTION_SWEEP_INTERVAL_HOURS",
            "CAM_OCR_TIMEOUT_SECONDS", "CAM_OCR_POLL_MAX_SECONDS", "CAM_AV_ICAP_PORT",
            "CAM_AV_ICAP_TIMEOUT_SECONDS", "CAM_MAX_EXTRACT_CHARS", "CAM_WORKER_CONCURRENCY",
            "CAM_WORKER_POOL_SIZE", "CAM_MAX_CONCURRENT_RUNS", "CAM_MAX_ACTIVE_RUNS_PER_USER",
            "CAM_SMTP_PORT", "CAM_SMTP_TIMEOUT_SECONDS", "CAM_CONNECTOR_MAX_QUERIES_PER_RUN",
            "CAM_RETRIEVAL_RECEIPT_RETENTION_DAYS"]


def _row(name: str) -> limits.Limit | None:
    return limits.SETTINGS.get(name[len("CAM_"):].lower()) or limits.ENV_ONLY.get(name)


def _kind(row: limits.Limit) -> str:
    if row.lo is not None and row.hi is not None:
        return "between"
    return "at_most" if row.lo is None else "at_least"


def _ranges(text: str, kind: str) -> list[tuple]:
    """The ranges `text` gives in the form a row of `kind` is written in:
    "lo to hi" for a closed row, "at most hi" or "at least lo" for an open one."""
    if kind == "between":
        return [(float(lo), float(hi)) for lo, hi in BETWEEN.findall(text)]
    if kind == "at_most":
        return [(None, float(hi)) for hi in AT_MOST.findall(text)]
    return [(float(lo), None) for lo in AT_LEAST.findall(text)]


def _wanted(row: limits.Limit) -> tuple:
    return (None if row.lo is None else float(row.lo), None if row.hi is None else float(row.hi))


def _beside(rel: str, root=ROOT) -> dict[str, tuple]:
    """Each variable with a row that the template sets, by name: the range
    given beside it (None when there is none to read) and its row's."""
    lines = (root / rel).read_text().splitlines()
    assigned = [ASSIGNED.fullmatch(line.strip()) for line in lines]
    found: dict[str, tuple] = {}
    i = 0
    while i < len(lines):
        if not assigned[i]:
            i += 1
            continue
        start = i
        while i < len(lines) and assigned[i]:  # the variables assigned together
            i += 1
        top = start  # and the comment straight above them
        while top > 0 and lines[top - 1].lstrip().startswith("#") and not assigned[top - 1]:
            top -= 1
        shared = " ".join(line.strip().lstrip("#") for line in lines[top:start])
        waiting: dict[str, list[str]] = {}
        for at in range(start, i):
            name, rest = assigned[at].groups()
            row = _row(name)
            if row is None:
                continue
            parts = re.split(r"\s+#", rest, maxsplit=1)
            own = _ranges(parts[1], _kind(row)) if len(parts) > 1 else []
            if own:
                found[name] = (own[0] if len(own) == 1 else None, _wanted(row))
            else:
                waiting.setdefault(_kind(row), []).append(name)
        for kind, names in waiting.items():
            given = _ranges(shared, kind)
            for n, name in enumerate(names):
                # the shared comment must give one range for each, in order
                got = given[n] if len(given) == len(names) else None
                found[name] = (got, _wanted(_row(name)))
    return found


@pytest.mark.parametrize("rel", TEMPLATES)
def test_every_number_a_template_sets_carries_the_range_of_its_row(rel):
    beside = _beside(rel)
    # every variable the template sets that has a row is read, commented ones too
    assert set(beside) == {name for name in assignments(rel) if _row(name)}, rel
    wrong = {name: got for name, (got, want) in beside.items() if got != want}
    assert wrong == {}, (rel, {name: (got, beside[name][1]) for name, got in wrong.items()})


def test_env_example_gives_the_ranges_its_header_promises():
    head = " ".join((ROOT / ".env.example").read_text().splitlines()[:12])
    assert "The ranges are given beside each below" in head
    beside = _beside(".env.example")
    for name in REVIEWED:
        got, want = beside[name]
        assert got == want, (name, got, want)


def test_a_range_that_differs_from_its_row_is_caught(tmp_path):
    """The check itself: a range beside a variable that is not its row's, or no
    range at all, is reported, whichever form the file gives it in."""
    (tmp_path / "t.env").write_text(
        "# How hot a reply may run (0 to 3).\n"
        "CAM_GENAI_TEMPERATURE=0.2\n"
        "\n"
        "CAM_SMTP_PORT=587\n"
        "CAM_RETENTION_DAYS=30              # at most 36500\n"
        "# How long, then how many (1 to 120 s), (1 to 20).\n"
        "CAM_CONNECTOR_TIMEOUT_SECONDS=8\n"
        "CAM_CONNECTOR_MAX_ITEMS=5\n"
        "# Both, with one range between them (1 to 64).\n"
        "CAM_WORKER_POOL_SIZE=8\n"
        "CAM_WORKER_CONCURRENCY=2\n")
    beside = _beside("t.env", root=tmp_path)
    assert beside["CAM_GENAI_TEMPERATURE"] == ((0.0, 3.0), (0.0, 2.0))
    assert beside["CAM_SMTP_PORT"] == (None, (1.0, 65535.0))
    assert beside["CAM_RETENTION_DAYS"] == ((None, 36500.0), (None, 36500.0))
    # a shared comment gives its ranges in the order the variables follow it
    assert beside["CAM_CONNECTOR_TIMEOUT_SECONDS"] == ((1.0, 120.0), (1.0, 120.0))
    assert beside["CAM_CONNECTOR_MAX_ITEMS"] == ((1.0, 20.0), (1.0, 20.0))
    # and one range for two variables names neither
    assert beside["CAM_WORKER_POOL_SIZE"] == (None, (1.0, 64.0))
    assert beside["CAM_WORKER_CONCURRENCY"] == (None, (1.0, 64.0))


def _after_values(rel: str, root=ROOT) -> dict[int, str]:
    """The assignment lines, set or commented out, that carry more than their
    value, by line number: a comment after it or in its place, anything but a
    number after a number the table of limits holds, or anything but true or
    false after a setting that is one or the other. systemd would read any of
    them as part of the value."""
    out: dict[int, str] = {}
    for n, line in enumerate((root / rel).read_text().splitlines(), 1):
        found = ANY_ASSIGNED.fullmatch(line.strip())
        if not found:
            continue
        name, value = found.group(1), found.group(2)
        if name.startswith("CAM_") and _row(name) is not None:
            held = NUMBER
        elif name in BOOLS:
            held = "true|false"
        else:
            held = None
        # the comment is looked for in the value as written, so one where an
        # empty value would be is caught: systemd reads it as the value
        bare = value.strip()
        if re.search(r"(^|\s)#", value) or (held and bare and not re.fullmatch(held, bare)):
            out[n] = line
    return out


def test_no_assignment_in_the_systemd_template_carries_anything_after_its_value():
    """Each range and note sits on its own comment line above the variable, so
    every value reaches the services bare: a set one at once, and a commented
    one once an operator uncomments it."""
    assert _after_values(SYSTEMD) == {}
    # every number it sets still carries its range, found in the comment above
    beside = _beside(SYSTEMD)
    assert {name: got for name, (got, want) in beside.items() if got != want} == {}


def test_a_value_followed_by_a_comment_or_a_note_is_caught(tmp_path):
    """The check itself, on the forms the templates used: a comment after a set
    value or a commented one, a note after a number, a comment where an empty
    value would be, and prose after a true or false. A value with spaces in
    it, a true or false alone, and a range on its own line above, are left
    alone."""
    (tmp_path / "t.env").write_text(
        "CAM_WORKER_POOL_SIZE=8               # 1 to 64\n"
        "# CAM_AV_ICAP_PORT=1344              # 1 to 65535\n"
        "# CAM_OPIK_ENABLED=false                    # optional kill switch\n"
        "CAM_SMTP_PORT=587 (1 to 65535)\n"
        "# 1 to 64\n"
        "CAM_MAX_CONCURRENT_RUNS=4\n"
        "CAM_SMTP_FROM=CAM Studio <cam-studio@bank.example>\n"
        "# CAM_OIDC_SCOPES=openid profile email\n"
        "ANTHROPIC_API_KEY=\n"
        "CAM_SMTP_HOST=                    # empty => logged, not sent\n"
        "CAM_SMTP_USERNAME=# a note with no space before it\n"
        "# CAM_RETENTION_DRY_RUN=false — leave dry-run on first to review what the sweep\n"
        "CAM_DEV_MODE=false\n"
        "# CAM_RETENTION_ENABLED=true\n")
    assert sorted(_after_values("t.env", root=tmp_path)) == [1, 2, 3, 4, 10, 11, 12]


def _empty_with_a_note(rel: str, root=ROOT) -> dict[int, str]:
    """The assignment lines, set or commented out, whose value is empty and
    which carry a comment where the value would be, by line number."""
    out: dict[int, str] = {}
    for n, line in enumerate((root / rel).read_text().splitlines(), 1):
        found = ANY_ASSIGNED.fullmatch(line.strip())
        if found and found.group(2).strip().startswith("#"):
            out[n] = line
    return out


@pytest.mark.parametrize("rel", TEMPLATES)
def test_no_value_left_empty_in_the_env_example_is_followed_by_a_comment(rel):
    """docker compose drops a comment after a value, but reads a comment after
    an empty value as the value itself: `CAM_ENCRYPTION_KEY=   # Fernet key(s)`
    reached the document service as a key reading "# Fernet key(s), ...", and
    `CAM_GENAI_EMBED_BASE_URL=   # empty -> reuse ...` stopped the embedder
    falling back to the chat endpoint. systemd reads it as the value too. So a
    note for a value left empty sits on its own line above it, in `.env.example`
    as in the systemd template."""
    assert _empty_with_a_note(rel) == {}


def test_the_embedding_model_note_names_no_model():
    """The note says what the variable holds, and names no provider's model."""
    lines = (ROOT / ".env.example").read_text().splitlines()
    at = lines.index("CAM_GENAI_EMBED_MODEL=")
    assert lines[at - 1] == "# the embedding model or deployment name (required for openai)"


def test_an_empty_value_followed_by_a_comment_is_caught(tmp_path):
    """The check itself: an empty value with a comment after it, set or
    commented out, is caught; the same note on the line above, a value with a
    comment after it and a value with spaces in it are left alone."""
    (tmp_path / "t.env").write_text(
        "CAM_OCR_ENDPOINT=                    # https://<resource>.example\n"
        "# CAM_OPIK_PROMPT_PREFIX=    # optional prefix\n"
        "# a note above\n"
        "CAM_ENCRYPTION_KEY=\n"
        "CAM_GENAI_EMBED_DIM=256          # 16 to 8192\n"
        "CAM_SMTP_FROM=CAM Studio <cam-studio@bank.example>\n")
    assert sorted(_empty_with_a_note("t.env", root=tmp_path)) == [1, 2]
