"""Outbound HTTP: every service-to-service call goes through the gateway
(APIM stand-in) with a service token and the current correlation id (NFR-04).
"""
from __future__ import annotations

import httpx

from .config import Settings
from .correlation import CORRELATION_HEADER, get_correlation_id
from .errors import ApiError
from .security import create_service_token


def gateway_client(settings: Settings, timeout: float = 120.0) -> httpx.Client:
    return httpx.Client(base_url=settings.gateway_url, timeout=timeout)


def gateway_headers(settings: Settings) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {create_service_token(settings)}"}
    cid = get_correlation_id()
    if cid:
        headers[CORRELATION_HEADER] = cid
    return headers


# How long a caller will wait for a model call, in seconds, sent with the call
# (ADR-0043). genai stops retrying in time to answer inside it, so a caller that
# gives up at 30 s is not still being billed for attempts at 90 s. The gateway
# forwards it like any other header.
CALLER_TIMEOUT_HEADER = "X-CAM-Timeout-Seconds"


def caller_margin(timeout: float) -> float:
    """What genai keeps back from a caller's wait for its own reply: a fifth of
    it, between 1 and 10 s. Proportional because a fixed 10 s left a caller
    waiting 20 s one attempt where it could have had two."""
    return min(10.0, max(1.0, 0.2 * timeout))


def genai_headers(settings: Settings, timeout: float | None) -> dict[str, str]:
    """`gateway_headers`, plus how long this caller waits for genai. None sends
    no wait, and genai's own deadline setting applies."""
    headers = gateway_headers(settings)
    if timeout is not None:
        headers[CALLER_TIMEOUT_HEADER] = f"{timeout:g}"
    return headers


def raise_for_error(resp: httpx.Response, what: str = "upstream call") -> None:
    if resp.status_code < 400:
        return
    try:
        err = resp.json().get("error", {})
        raise ApiError(resp.status_code, err.get("code", "upstream_error"),
                       f"{what}: {err.get('message', resp.text[:200])}", err.get("details"))
    except ApiError:
        raise
    except Exception:
        raise ApiError(resp.status_code, "upstream_error", f"{what} failed ({resp.status_code})")
