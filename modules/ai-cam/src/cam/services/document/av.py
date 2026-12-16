"""Anti-virus scanning for the VAF intake pipeline (FR-C02).

Two layers:
  * a built-in EICAR test-signature check — always on, harmless, and the basis
    of the demo/e2e quarantine path;
  * an optional real scan against the bank's ICAP AV gateway (RFC 3507 RESPMOD
    — ClamAV/c-icap, Symantec Protection Engine, McAfee, …), enabled with
    ``CAM_AV_ICAP_ENABLED``.

The contract is unchanged: :func:`scan` returns a human-readable quarantine
reason string when a file must be rejected, or ``None`` when it is clean. If the
ICAP scanner is unreachable, ``av_fail_closed`` decides between fail-safe
(quarantine with a reason) and fail-open (proceed) — banks default to
fail-closed. Off by default, so behaviour is identical to before until an admin
points it at an ICAP endpoint.
"""
from __future__ import annotations

import logging
import socket

from cam.common.config import get_settings

settings = get_settings("document")
log = logging.getLogger("cam.document.av")

# Standard EICAR anti-virus test signature (industry-wide harmless test string).
EICAR_SIGNATURE = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"

_MAX_ICAP_RESPONSE = 65536


def icap_enabled() -> bool:
    return bool(settings.av_icap_enabled) and bool(settings.av_icap_host)


def _icap_exchange(host: str, port: int, timeout: float, request: bytes) -> bytes:
    """Send one ICAP request and return the raw response bytes. Factored out so
    tests can substitute a canned server response without a real socket."""
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(request)
        chunks: list[bytes] = []
        total = 0
        while total < _MAX_ICAP_RESPONSE:
            buf = sock.recv(4096)
            if not buf:
                break
            chunks.append(buf)
            total += len(buf)
            # the verdict lives in the ICAP status line + headers; stop once we
            # have the header block (blank line) to avoid draining a block page.
            if b"\r\n\r\n" in b"".join(chunks):
                break
        return b"".join(chunks)


def _build_respmod(content: bytes, filename: str) -> bytes:
    host = settings.av_icap_host
    port = settings.av_icap_port
    service = settings.av_icap_service.lstrip("/")
    http_resp = (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: application/octet-stream\r\n"
        + f"Content-Length: {len(content)}\r\n\r\n".encode()
    )
    body = f"{len(content):x}\r\n".encode() + content + b"\r\n0\r\n\r\n"
    header = (
        f"RESPMOD icap://{host}:{port}/{service} ICAP/1.0\r\n"
        f"Host: {host}:{port}\r\n"
        f"Allow: 204\r\n"
        f"Encapsulated: res-hdr=0, res-body={len(http_resp)}\r\n\r\n"
    ).encode()
    return header + http_resp + body


def _parse_verdict(response: bytes) -> tuple[str, str | None]:
    """(state, threat): 'clean' | ('infected', name) | ('error', msg)."""
    if not response:
        return ("error", "empty ICAP response")
    head = response.split(b"\r\n\r\n", 1)[0].decode("latin-1", "replace")
    lines = head.split("\r\n")
    status_line = lines[0] if lines else ""
    parts = status_line.split(None, 2)
    code = parts[1] if len(parts) >= 2 and parts[1].isdigit() else ""
    # explicit infection header wins regardless of status code
    for ln in lines[1:]:
        low = ln.lower()
        if low.startswith("x-infection-found") or low.startswith("x-virus-name") or low.startswith("x-violations-found"):
            threat = ln.split(":", 1)[1].strip() if ":" in ln else "unknown"
            return ("infected", threat or "unknown")
    if code == "204":
        return ("clean", None)
    if code == "200":
        # 200 with no infection header (Allow:204 not honoured) -> treat as clean
        return ("clean", None)
    return ("error", f"unexpected ICAP status '{status_line.strip()}'")


def _icap_scan(content: bytes, filename: str) -> tuple[str, str | None]:
    try:
        resp = _icap_exchange(settings.av_icap_host, settings.av_icap_port,
                              settings.av_icap_timeout_seconds, _build_respmod(content, filename))
        return _parse_verdict(resp)
    except Exception as exc:  # connection refused/timeout/etc.
        log.warning("ICAP AV scan failed: %s", exc)
        return ("error", str(exc))


def scan(content: bytes, filename: str) -> str | None:
    """Return a quarantine reason if the file must be rejected, else ``None``."""
    if EICAR_SIGNATURE in content:
        return "malware signature detected (EICAR test signature)"
    if icap_enabled():
        state, info = _icap_scan(content, filename)
        if state == "infected":
            return f"malware detected by AV scan ({info})"
        if state == "error":
            if settings.av_fail_closed:
                return "AV scanner unavailable — file rejected (fail-closed policy)"
            log.warning("AV scanner unavailable; proceeding (fail-open policy)")
    return None
