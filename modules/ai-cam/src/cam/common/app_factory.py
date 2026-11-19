"""Standard FastAPI app shell used by every service: correlation middleware,
error envelope, /healthz. Keeps the services uniform and boring.
"""
from __future__ import annotations

import logging
import os

from fastapi import FastAPI

from . import embedded, limits, logredact
from .config import DEV_JWT_SECRET, Settings
from .correlation import CorrelationMiddleware
from .errors import install_error_handlers

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def _configure_logging(settings: Settings | None = None) -> None:
    """Attach a stdout handler to the ``cam`` logger at CAM_LOG_LEVEL so app
    logs (e.g. per-agent token usage) actually surface — uvicorn does not
    configure the root logger, so INFO records would otherwise be dropped by
    the WARNING-level last-resort handler. Unset (as in unit tests) -> no
    handler, unchanged behaviour.

    When log redaction is enabled (default), the ``cam`` handler formats through
    a RedactingFormatter and the uvicorn access/error loggers get a redacting
    filter, so PII/secrets are scrubbed from every log line (NFR-06/NFR-08)."""
    level = os.environ.get("CAM_LOG_LEVEL")
    if not level:
        return
    redaction = getattr(settings, "log_redaction_enabled", True) if settings is not None else True
    cam_log = logging.getLogger("cam")
    if not any(getattr(h, "_cam_handler", False) for h in cam_log.handlers):
        handler = logging.StreamHandler()
        handler._cam_handler = True  # type: ignore[attr-defined]
        handler.setFormatter(logredact.RedactingFormatter(_LOG_FORMAT) if redaction
                             else logging.Formatter(_LOG_FORMAT))
        cam_log.addHandler(handler)
        cam_log.propagate = False
    cam_log.setLevel(level.upper())
    if redaction:
        logredact.install_filters(("uvicorn.access", "uvicorn.error"))


class InsecureConfiguration(RuntimeError):
    """Refusal to start on a configuration that cannot be safe."""


def refuse_insecure_configuration(settings: Settings) -> None:
    """A service must not run on the published signing key outside dev mode.

    This key is written in `common/config.py`, so anyone with the source can mint
    a token for any user and any role. It was the DEFAULT with no guard at all,
    which meant a deployment that simply never set `CAM_JWT_SECRET` came up
    looking healthy and was wide open. Failing at startup is the only honest
    behaviour: a warning in a log nobody reads is not a control.

    PUBLIC, and called by `create_app`. It is also called directly by the gateway,
    which builds its own FastAPI app because it needs a `/healthz` carrying the
    route table — so for a while it was the ONE process not behind this guard, and
    the only one exposed to the network. Any service that does not use
    `create_app` must call this itself; `tests/test_dev_mode.py` imports every
    service app module under an insecure configuration and asserts each one
    refuses, which is the check that does not rely on remembering.

    In CPS embedded mode (CPS_EMBEDDED=1) the gateway mints a user token for
    whoever an X-Actor header names, so the secret is held to a stricter rule
    first, and in dev mode too: no published value, and no short one.
    """
    if embedded.enabled():
        problem = embedded.secret_problem(settings.jwt_secret)
        if problem:
            raise InsecureConfiguration(
                f"refusing to start in CPS embedded mode: {problem}. Let "
                "modules/ai-cam/cps-run.sh generate one, or set CAM_JWT_SECRET to a "
                f"secret of your own of at least {embedded.MIN_SECRET_CHARS} characters.")
    if getattr(settings, "dev_mode", False):
        return
    if settings.jwt_secret == DEV_JWT_SECRET:
        raise InsecureConfiguration(
            "refusing to start: CAM_JWT_SECRET is still the built-in development "
            "key, which is published in the source and signs every user and "
            "service token. Set CAM_JWT_SECRET to a secret of your own, or set "
            "CAM_DEV_MODE=1 if this is a local development stack.")


def refuse_out_of_range_configuration(settings: Settings) -> None:
    """A service must not run on a value outside its limit (ADR-0046).

    A non-number already stopped every service at `Settings()`; an
    out-of-range number started it and was found later, where it was used, if
    it was found at all. The refusal names every offender, with its value and
    its range, so one restart fixes them all.

    Called straight after `refuse_insecure_configuration`, by `create_app` and
    by the gateway, so a deployment that is both insecure and out of range is
    told about the signing key first. Unlike that guard it runs in dev mode too:
    a range is about the value, not about who is running it. The variables a
    service reads straight from the environment were read at import, by
    `limits.env_number`, which notes a bad value there instead of raising.
    """
    offenders = limits.check_settings(settings) + limits.env_problems()
    if offenders:
        raise limits.ConfigurationOutOfRange(
            "refusing to start: " + "; ".join(offenders) + ". Set each to a value "
            "inside its range, or unset it to use the default.")


def create_app(settings: Settings, title: str) -> FastAPI:
    refuse_insecure_configuration(settings)
    refuse_out_of_range_configuration(settings)
    _configure_logging(settings)
    app = FastAPI(title=title, version="0.1.0", docs_url="/docs")
    app.add_middleware(CorrelationMiddleware)
    install_error_handlers(app)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "service": settings.service_name}

    return app
