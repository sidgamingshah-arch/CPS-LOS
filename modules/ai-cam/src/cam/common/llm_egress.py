"""The model egress list, enforced where a model or embedding client is BUILT (CPS U4, lane f).

``CAM_LLM_EGRESS_ALLOWED_HOSTS`` (exact hosts, comma-separated; loopback only when the variable is unset) names
every host the module's model and embedding clients may call. U1 lane d checked it only where the settings API
writes a host; this module is the one rule, and ``providers.make_provider`` / ``make_embedder`` call
:func:`require_listed` FIRST, before any client class is built or any SDK is imported. A refused client raises
``ApiError(500, "model_egress_refused", …)``: a configuration error, never an upstream failure reason, never retried
against the host, and never a fallback to the offline mock. No socket opens.

The hosts a configuration would CALL (:func:`chat_hosts`, :func:`embed_hosts`):

* ``openai``: the host of ``genai_base_url``;
* ``azure``: the host of ``azure_openai_endpoint``;
* ``anthropic``: the host of ``ANTHROPIC_BASE_URL`` when it is set, else the vendor's public default host;
* the embedders: ``genai_embed_base_url or genai_base_url`` (openai), or the Azure endpoint (azure);
* the mock (and any other name): none.

A refusal names the host and the variable, never the URL's path, query, port or credentials.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from .errors import ApiError

HOSTS_ENV = "CAM_LLM_EGRESS_ALLOWED_HOSTS"
DEFAULT_HOSTS = "localhost,127.0.0.1,::1"

ANTHROPIC_BASE_URL_ENV = "ANTHROPIC_BASE_URL"
ANTHROPIC_DEFAULT_BASE_URL = "https://api.anthropic.com"

REFUSED = "model_egress_refused"


def allowed_hosts() -> set[str]:
    """The exact hosts on the list (lower-cased, IPv6 brackets dropped)."""
    raw = os.environ.get(HOSTS_ENV)
    if raw is None:
        raw = DEFAULT_HOSTS
    return {h.strip().strip("[]").lower() for h in raw.split(",") if h.strip()}


def host_of(url: str | None) -> str:
    """The lower-cased host of ``url``; "" when it names none."""
    try:
        return (urlsplit((url or "").strip()).hostname or "").lower()
    except ValueError:
        return ""


def anthropic_base_url() -> str:
    return (os.environ.get(ANTHROPIC_BASE_URL_ENV) or "").strip() or ANTHROPIC_DEFAULT_BASE_URL


def _targets(settings, kind: str) -> list[tuple[str, str]]:
    """(what, url) for each endpoint the effective configuration would call for ``kind`` ("chat" | "embed")."""
    if kind == "chat":
        name = getattr(settings, "llm_provider", "mock")
        if name == "openai":
            return [("genai_base_url", settings.genai_base_url or "")]
        if name == "azure":
            return [("azure_openai_endpoint", settings.azure_openai_endpoint or "")]
        if name == "anthropic":
            what = (f"the host {ANTHROPIC_BASE_URL_ENV} names" if (os.environ.get(ANTHROPIC_BASE_URL_ENV) or "").strip()
                    else f"its public default host, as {ANTHROPIC_BASE_URL_ENV} is not set")
            return [(what, anthropic_base_url())]
        return []
    if kind == "embed":
        name = getattr(settings, "genai_embed_provider", "mock")
        if name == "openai":
            return [("genai_embed_base_url", settings.genai_embed_base_url or settings.genai_base_url or "")]
        if name == "azure":
            return [("azure_openai_endpoint", settings.azure_openai_endpoint or "")]
        return []
    raise ValueError(f"unknown client kind {kind!r}")


def chat_hosts(settings) -> list[str]:
    return [h for h in (host_of(u) for _, u in _targets(settings, "chat")) if h]


def embed_hosts(settings) -> list[str]:
    return [h for h in (host_of(u) for _, u in _targets(settings, "embed")) if h]


def refusal(settings, kind: str) -> str | None:
    """The one sentence a refused ``kind`` client is refused with, or None when every host it would call is listed.

    An endpoint that is not set at all is not judged here (the client's own constructor refuses it as
    ``genai_misconfigured``); one that is set but names no host is refused, since it cannot be held to the list.
    """
    listed = allowed_hosts()
    for what, url in _targets(settings, kind):
        if not (url or "").strip():
            continue
        host = host_of(url)
        label = "model" if kind == "chat" else "embedding"
        if not host:
            return (f"The {label} client's endpoint ({what}) names no host, so it cannot be held to the model "
                    f"egress list ({HOSTS_ENV}); nothing was sent")
        if host not in listed:
            return (f"The {label} client would call {host} ({what}), which is not on the model egress list "
                    f"({HOSTS_ENV}); an operator adds the exact host there first; nothing was sent")
    return None


def require_listed(settings, kind: str) -> None:
    """Raise ``model_egress_refused`` unless every host the ``kind`` client would call is on the list."""
    reason = refusal(settings, kind)
    if reason:
        raise ApiError(500, REFUSED, reason)
