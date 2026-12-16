"""Uniform error envelope: {"error": {"code", "message", "details"}} (contracts.md)."""
from __future__ import annotations

import math
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details

    @staticmethod
    def not_found(what: str = "resource") -> "ApiError":
        return ApiError(404, "not_found", f"{what} not found")

    @staticmethod
    def forbidden(message: str = "insufficient permissions") -> "ApiError":
        return ApiError(403, "forbidden", message)

    @staticmethod
    def unauthorized(message: str = "authentication required") -> "ApiError":
        return ApiError(401, "unauthorized", message)

    @staticmethod
    def validation(message: str, details: Any = None) -> "ApiError":
        return ApiError(422, "validation_error", message, details)

    @staticmethod
    def conflict(message: str, code: str = "conflict") -> "ApiError":
        return ApiError(409, code, message)


def _envelope(code: str, message: str, details: Any = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details}}


def _serialisable(value: Any) -> Any:
    """Coerce Pydantic's error report into something JSON can render.

    A `ValueError` raised inside a validator arrives in the report under
    `ctx.error` as the EXCEPTION OBJECT, and `json.dumps` cannot render it — so
    the handler for a 422 raised a TypeError and the caller got a 500 on a merely
    malformed request. Found by adding the first such validator; it had been
    latent since the handler was written.

    Anything unrenderable becomes its `str()`, which is what a caller reading the
    error wanted from it anyway. That includes a float that is not finite: JSON
    has no NaN or infinity, so a request that sent one ("NaN", or 1e400, which
    reads as infinite) got a 500 for the input its own 422 handed back. It is
    "nan", "inf" or "-inf".
    """
    if isinstance(value, dict):
        return {k: _serialisable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialisable(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


_VALUE_ERROR_PREFIX = "Value error, "


def _reason(errors: list) -> str:
    """A 422's message, said in the message field rather than only in `details`.

    Every validation failure used to answer the flat string "invalid request",
    with the actual reason buried in `details[0].ctx.error`. Nothing rendered
    `details`, so a caller sending one retired field saw only
    "Invalid request (validation_error)" and had no way to learn which field or
    why — reported from the UI, where it read as the app being broken.

    Pydantic prefixes a validator's own `ValueError` with "Value error, ", which
    is noise in front of a sentence somebody wrote to be read, so it comes off.
    """
    parts: list[str] = []
    for err in errors:
        msg = str(err.get("msg", "")).removeprefix(_VALUE_ERROR_PREFIX)
        loc = ".".join(str(p) for p in err.get("loc", ()) if p not in ("body", "query"))
        parts.append(f"{loc}: {msg}" if loc and loc not in msg else msg)
    parts = [p for p in parts if p]
    if not parts:
        return "invalid request"
    if len(parts) == 1:
        return parts[0]
    return f"{len(parts)} problems with the request — " + "; ".join(parts[:4]) + \
           ("; …" if len(parts) > 4 else "")


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status, content=_envelope(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        errors = exc.errors()
        return JSONResponse(status_code=422,
                            content=_envelope("validation_error", _reason(errors),
                                              _serialisable(errors)))
