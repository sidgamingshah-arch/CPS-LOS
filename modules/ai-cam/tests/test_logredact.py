"""Log redaction (NFR-06/NFR-08): secrets and PII are scrubbed from log output,
while structural identifiers stay intact so logs remain debuggable."""
from __future__ import annotations

import logging

from cam.common import logredact


# ---- what MUST be redacted ------------------------------------------------

def test_bearer_token_redacted():
    out = logredact.redact("Authorization: Bearer abc123.def456_GHI-789xyz")
    assert "Bearer [REDACTED]" in out
    assert "abc123" not in out


def test_jwt_redacted():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhbmFseXN0MSJ9.c2lnbmF0dXJlX2hlcmU"
    out = logredact.redact(f"minted token {jwt} for user")
    assert "[REDACTED_JWT]" in out and jwt not in out


def test_email_redacted():
    out = logredact.redact("emailing analyst1@bank.example about the run")
    assert "[REDACTED_EMAIL]" in out and "analyst1@bank.example" not in out


def test_an_email_with_a_long_run_before_the_at_sign_is_redacted_whole():
    """The anchored pattern takes the whole run before the "@", as the
    unanchored one did: a URL-encoded redirect, a long local part, a long
    dotted prefix, a long domain and a long last label."""
    redirect = ("GET /login?next=https%3A%2F%2Fapp.contoso.example%2Fadmin%2Fknowledge"
                "%2Fuploads%3Fowner%3Dtest.person@contoso.example HTTP/1.1")
    assert logredact.redact(redirect) == "GET /login?next=[REDACTED_EMAIL] HTTP/1.1"
    for line in ("a" * 65 + "@example.com", "x" * 70 + ".test.person@example.com",
                 "test.person@" + "d" * 250 + ".example.com",
                 "test.person@example." + "c" * 30):
        assert logredact.redact(f"mail {line} now") == "mail [REDACTED_EMAIL] now", line


def test_the_email_pattern_is_linear_on_long_runs():
    import time
    pattern = next(p for m, p in logredact.REDACTION_PATTERNS if m == "[REDACTED_EMAIL]")
    for unit in ("a", "a.", "a@", "@a.", "b" * 64 + "@", "ab "):
        text = unit * (400_000 // len(unit))
        started = time.perf_counter()
        list(pattern.finditer(text))
        assert time.perf_counter() - started < 0.5, unit


def test_pan_redacted():
    out = logredact.redact("borrower PAN ABCDE1234F on file")
    assert "[REDACTED_PAN]" in out and "ABCDE1234F" not in out


def test_card_and_aadhaar_and_account_redacted():
    assert "[REDACTED_CARD]" in logredact.redact("card 4111 1111 1111 1234")
    assert "[REDACTED_AADHAAR]" in logredact.redact("uid 1234 5678 9012 verified")
    account = logredact.redact("credited to account 50100123456789")
    assert "[REDACTED_NUM]" in account and "50100123456789" not in account


# ---- what MUST NOT be redacted (debuggability) ----------------------------

def test_structural_identifiers_survive():
    corr = "corr=1f3a9c2e-4b5d-6e7f-8a9b-0c1d2e3f4a5b"
    assert logredact.redact(corr) == corr                 # UUID correlation id intact
    assert logredact.redact("listening on port 8080") == "listening on port 8080"
    assert logredact.redact("wrote 4096 bytes in 1234 ms") == "wrote 4096 bytes in 1234 ms"
    assert logredact.redact("period 2020 - 2026") == "period 2020 - 2026"  # year range, not an account
    sha = "sha256=" + "a1b2c3d4e5" * 6 + "abcd"           # hex hash keeps its letters
    assert logredact.redact(sha) == sha


def test_a_credential_in_a_url_query_string_is_redacted():
    """Some vendors have no other auth mechanism: SerpAPI authenticates by
    `api_key` PARAMETER, which makes the request URL itself a secret (ADR-0027).

    Platform code never logs such a URL — the connector logs the status and the
    connector kind and nothing else. This is the belt to that braces, for the
    lines the platform did not write: an httpx debug record, a library traceback,
    a proxy error. The parameter NAME survives, so the line still says what was
    removed.
    """
    url = "GET https://serpapi.com/search?api_key=sk-serp-4821xyz&q=steel&num=5"
    out = logredact.redact(url)
    assert "sk-serp-4821xyz" not in out
    assert out == ("GET https://serpapi.com/search?api_key=[REDACTED_KEY]"
                   "&q=steel&num=5")          # the query itself is not a secret
    for variant in ("?apiKey=abc123", "&API-KEY=abc123", "?access_token=abc123",
                    "&auth_token=abc123", "?password=p@ss+w0rd", "&secret=shh",
                    "?token=abc123"):
        assert "abc123" not in logredact.redact(variant), variant
        assert "shh" not in logredact.redact("&secret=shh")
        assert "p@ss+w0rd" not in logredact.redact("?password=p@ss+w0rd")


def test_a_master_key_is_not_mistaken_for_a_credential():
    """A bare `key=` is deliberately NOT redacted. Master keys are ordinary
    identifiers here — `key=exec_summary` is a section prompt — and scrubbing
    them would blind exactly the debugging this module promises to leave intact.
    """
    for benign in ("published prompt key=exec_summary version=4",
                   "sort_key=order asc", "settings key=rag_mode value=off"):
        assert logredact.redact(benign) == benign


def test_redact_is_idempotent():
    once = logredact.redact("token Bearer abcdefghijklmno and a1b2@x.io")
    assert logredact.redact(once) == once


# ---- logging integration --------------------------------------------------

def test_redacting_formatter_scrubs_message_and_args():
    fmt = logredact.RedactingFormatter("%(message)s")
    record = logging.LogRecord("cam.test", logging.INFO, __file__, 1,
                               "login for %s via %s", ("user@bank.example", "Bearer sekrettoken123"),
                               None)
    line = fmt.format(record)
    assert "user@bank.example" not in line and "sekrettoken123" not in line
    assert "[REDACTED_EMAIL]" in line and "Bearer [REDACTED]" in line


def test_redacting_formatter_scrubs_traceback():
    fmt = logredact.RedactingFormatter("%(message)s")
    try:
        raise ValueError("leaked ABCDE1234F in the exception")
    except ValueError:
        import sys
        record = logging.LogRecord("cam.test", logging.ERROR, __file__, 1,
                                   "boom", (), sys.exc_info())
    line = fmt.format(record)
    assert "ABCDE1234F" not in line and "[REDACTED_PAN]" in line


def test_redacting_filter_mutates_record():
    f = logredact.RedactingFilter()
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                               '%s - "GET /x" 200', ("user@bank.example",), None)
    assert f.filter(record) is True
    assert "user@bank.example" not in record.getMessage()
    assert "[REDACTED_EMAIL]" in record.getMessage()


def test_install_filters_is_idempotent():
    name = "cam.test.redact.install"
    logredact.install_filters((name,))
    logredact.install_filters((name,))
    lg = logging.getLogger(name)
    assert sum(isinstance(f, logredact.RedactingFilter) for f in lg.filters) == 1
