"""Redaction of sensitive values from log output (NFR-06 / NFR-08).

"Redact everything" at the one layer where it is pure upside — the logs. This
never touches API responses, exports, or the CAM content analysts rely on
(those are protected by RBAC and encryption at rest); it only scrubs what would
otherwise be written to stdout / a log file. It is wired onto the platform's
``cam`` logger (so every service's app logs, request lines and tracebacks are
covered) and the uvicorn access/error loggers.

Patterns are deliberately broad given the bank context — a long run of digits
is assumed to be an account / card / phone number — while staying conservative
about structural identifiers so debugging is not blinded: UUID correlation ids
(hyphenated, contain letters), hex hashes and short numbers (ports, sizes,
counts) are left intact.

Credentials carried in a URL query string are scrubbed too, value only, leaving
the parameter name. Some vendors offer no other auth mechanism — SerpAPI
authenticates by `api_key` parameter (ADR-0027) — so a request URL can itself be
a secret. Platform code never logs one; this covers the lines it did not write.
"""
from __future__ import annotations

import logging
import re

# (replacement, pattern). Order matters: the Bearer rule consumes a token before
# the bare-JWT rule can, and specific formats run before the generic digit run.
_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("Bearer [REDACTED]", re.compile(r"[Bb]earer\s+[A-Za-z0-9._~+/=-]{8,}")),
    ("[REDACTED_JWT]", re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")),
    # Anchored at the start of a run of local-part characters, so a long run
    # with no "@" is tried once, not from every character in it: linear. Not
    # bounded, so it redacts what the unanchored pattern did, a run of any
    # length before the "@" included (a URL-encoded redirect holds 85).
    ("[REDACTED_EMAIL]", re.compile(
        r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("[REDACTED_PAN]", re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")),  # Indian PAN
    ("[REDACTED_CARD]", re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{1,7}\b")),
    ("[REDACTED_AADHAAR]", re.compile(r"\b\d{4}\s\d{4}\s\d{4}\b")),
    ("[REDACTED_NUM]", re.compile(r"\b\d{10,}\b")),  # account/phone (unseparated ≥10 digits)
    # A credential in a URL QUERY STRING. Some vendors have no other auth
    # mechanism — SerpAPI takes `api_key` as a parameter (ADR-0027) — which makes
    # the request URL itself a secret. The platform's own code never logs such a
    # URL, and this is the belt to that braces: an httpx debug line, a library
    # traceback or a proxy error can carry a URL nobody here chose to print.
    # Only the VALUE is replaced, so the line still says which parameter it was.
    # OpenDART's `crtfc_key` and EDINET's `Subscription-Key` are listed because
    # the retrieval service's feeds authenticate that way; its fetcher masks them
    # in its own records, and this covers any other line that quotes such a URL.
    (r"\1=[REDACTED_KEY]",
     re.compile(r"\b(api[_-]?key|apikey|access[_-]?token|auth[_-]?token|crtfc_key"
                r"|subscription[_-]key|secret|password|passwd|pwd|token)=[^&\s\"'\]]+",
                re.IGNORECASE)),
    # NOTE a bare `key=` is deliberately NOT in that list. Master keys are
    # ordinary identifiers on this platform ("key=exec_summary"), and redacting
    # them would blind exactly the debugging the module's docstring promises to
    # leave intact. A vendor that authenticates by `?key=` would need adding
    # here explicitly, with that trade made knowingly.
]

# The same list under a public name, for the knowledge base's screen
# (document/knowledge/screen.py), which removes these from model-written text
# before it is stored. Read there, never copied, so the two cannot drift.
REDACTION_PATTERNS = _PATTERNS


def redact(text: str) -> str:
    """Scrub sensitive substrings from a log line. Idempotent — running it on
    already-redacted text is a no-op (the markers contain no matchable PII)."""
    for repl, pattern in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class RedactingFormatter(logging.Formatter):
    """Formats the record as usual, then redacts the whole line — so message,
    interpolated args AND any exception traceback are all scrubbed."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class RedactingFilter(logging.Filter):
    """Redacts a record in place. Attached to loggers whose handlers we do not
    own (e.g. uvicorn's), where we cannot swap the formatter."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed record, leave it be
            return True
        redacted = redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def install_filters(logger_names: tuple[str, ...]) -> None:
    """Attach a RedactingFilter to each named logger, once (idempotent)."""
    for name in logger_names:
        lg = logging.getLogger(name)
        if not any(isinstance(f, RedactingFilter) for f in lg.filters):
            lg.addFilter(RedactingFilter())
