"""Embedding egress for the document service.

All embedding goes through the genai gateway's single LLM egress (NFR-10):
``POST /api/genai/embed`` with a service token. Used both at intake (to index
document chunks) and at ranking time (to embed the query). Fail-open — any
error returns ``None``, so intake never fails and a document with no
embedding ranking is ranked by the built-in ranking alone (ADR-0049;
monkeypatched in tests).
"""
from __future__ import annotations

import contextlib
import contextvars

from cam.common.config import get_settings
from cam.common.http import gateway_client, genai_headers

settings = get_settings("document")

# How long each caller waits for the embedding, told to genai so it stops
# retrying in time to answer (ADR-0043). Intake embeds a document's chunks on
# the upload request, inside this client's 120 s; the query embed sits inside
# the worker's 120 s retrieval call, beside the ranking that follows it.
INTAKE_TIMEOUT_SECONDS = 110.0
QUERY_TIMEOUT_SECONDS = 60.0
_caller_timeout: contextvars.ContextVar[float] = contextvars.ContextVar(
    "embed_caller_timeout", default=INTAKE_TIMEOUT_SECONDS)


@contextlib.contextmanager
def caller_timeout(seconds: float):
    """Embed calls made inside this block tell genai they wait `seconds`. A
    context rather than an argument, so `embed_texts` keeps the one-argument
    shape its callers and every test double rely on."""
    token = _caller_timeout.set(seconds)
    try:
        yield
    finally:
        _caller_timeout.reset(token)


def embed_texts(texts: list[str]) -> list[list[float]] | None:
    """Return one vector per input text, or ``None`` on any failure. An empty
    input list returns ``[]`` (no call made)."""
    texts = list(texts or [])
    if not texts:
        return []
    try:
        with gateway_client(settings, timeout=120.0) as client:
            resp = client.post("/api/genai/embed", json={"texts": texts},
                               headers=genai_headers(settings, _caller_timeout.get()))
            if resp.status_code >= 400:
                return None
            data = resp.json()
        vectors = data.get("embeddings") if isinstance(data, dict) else None
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            return None
        return vectors
    except Exception:
        return None
