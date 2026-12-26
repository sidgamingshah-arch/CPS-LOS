"""Stdlib HTTP server for the workbench.

This is a LOCAL, SINGLE-USER dev app and the security posture says so plainly rather
than pretending otherwise:

* Binds 127.0.0.1 by default. It holds borrower financials; it does not listen on
  0.0.0.0 unless someone asks for that explicitly.
* Checks the Host header against a localhost allowlist. Without that, a hostile page
  can use DNS rebinding to reach a service bound to loopback.
* Authenticates every request against a server-issued session (see api/auth.py).
  This replaces the old `X-Actor` header, which was a client-asserted string. The
  consequence worth naming: the four-eyes rule on overrides is a comparison
  between requester and approver, and while the actor was whatever the client
  typed, that rule stopped an accident rather than a person. Now it is enforced.
* Requires a double-submit CSRF token on every mutating request, on top of
  SameSite=Strict. SameSite alone would do, but it is one browser-side control
  and the mutating surface here writes an append-only audit trail that cannot be
  tidied up afterwards.
* Enforces roles in the router rather than in each handler, so a route cannot
  forget the check. Publishing and approving an override require `approver`;
  everything else that writes requires `analyst`.
* Serves static files only from web/, only from an extension allowlist, and only
  after realpath containment -- so `..`, encoded traversal and symlinks all fail.
* Returns structured JSON errors and never a traceback.

CPS EMBEDDED MODE (off unless `--cps-embedded` / `CPS_EMBEDDED=1`) is the one
deliberate exception, and it is opt-in rather than a relaxed default. Inside
CPS this module sits behind the CPS gateway, and every CPS service takes the
acting human from the `X-Actor` header (security mode `none`). When embedded:

* the Host allowlist is a configured list (default localhost, 127.0.0.1, ::1
  and the docker service name `autoscoring`) rather than loopback only;
* a request carrying `X-Actor` is authenticated AS that principal, with no
  session and no CSRF token. Roles come from `X-CPS-Roles` (module role names)
  or default to `analyst`. Everything downstream of the principal is
  unchanged: the router's role check, and the four-eyes comparison in
  service.py, which now compares two CPS principals;
* a request with no `X-Actor` is authenticated by session exactly as above;
* a request whose `X-Actor` disagrees with a valid session cookie is refused,
  and one that agrees is handled as the session (its account roles, its CSRF);
* the routes that mint or change a password credential refuse a header
  principal, so an asserted identity cannot leave a credential behind that
  outlives embedded mode.
See `_cps_principal` below, `cps-run.sh`, and "Running inside CPS" in README.md.
"""
import json
import os
import posixpath
import re
import sys
import threading
import traceback
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import (
    adjudication_service, assessment_service, audit_service, auth,
    config_service, cps_service, db,
    extraction_service,
    index_service,
    eval_service, explain_service, financials_service, intake_service,
    policy_service,
    portfolio_service, repo, research_service, service, shadow_service,
)
from configio.workbook import WorkbookError
from configio.xlsx import XlsxError

from .service import NotFound, ServiceError
from .view import case_payload

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_ROOT = os.path.realpath(os.path.join(ROOT, "web"))

MAX_BODY = 1 << 20                      # 1 MiB; nothing this API accepts is larger
# A parameter workbook is tens of kilobytes. The larger cap is for the one
# route that takes a FILE, and configio.xlsx caps the DECOMPRESSED size
# separately -- a small zip can claim to hold gigabytes.
MAX_UPLOAD = 4 << 20
# One route takes a whole document as pages of text, which is legitimately
# larger than any other JSON body here. Kept in step with
# intake_service.MAX_DOCUMENT_CHARS: this has to be big enough to carry that
# many characters after UTF-8 encoding and JSON escaping, or the character
# limit would be unreachable and the person hitting the wall would see a size
# error that names the wrong number.
MAX_DOCUMENT_BODY = 16 << 20
# A BINARY FILE IS A DIFFERENT SIZE QUESTION, and sharing the JSON cap above
# refused real documents. That cap is derived from a CHARACTER count, which is
# the right basis for pages of text and the wrong one for a PDF: an annual
# report's bytes are mostly photographs, so a 46 MB file can carry less text
# than a 2 MB one. Asian Paints' 2025-26 report is 46 MB and was refused by a
# limit that exists to bound extracted characters.
#
# Set to what the readers themselves accept -- documents.extract.MAX_BYTES and
# documents.pdf.MAX_BYTES are both 64 MiB -- and asserted equal to them in
# tests/test_intake.py, because the failure here was not the number. It was an
# HTTP layer refusing at 16 MiB in front of a reader built for 64, which makes
# the reader's limit decorative and hands the person an error naming a number
# that is not the one that stopped them.
MAX_FILE_BODY = 64 << 20
# How much of an over-long body we are willing to read and throw away so the
# client can actually READ the 413. Without this the server answers and closes
# while the client is still writing, the client gets a broken pipe, and an
# oversized upload looks like the server crashed rather than like a limit.
# Past this, closing is the only sane answer.
DRAIN_LIMIT = 80 << 20
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    # Self-hosted IBM Plex. Served from this origin so the type system does not
    # depend on reaching a third party: see scripts/fetch_fonts.py.
    ".woff2": "font/woff2",
}
ACTOR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")

_write_lock = threading.Lock()          # single-writer: sqlite plus WAL, kept simple


# ── CPS embedded mode ────────────────────────────────────────────────────────
# None is the default and the standalone posture: session auth only, loopback
# hosts only, X-Actor ignored. set_cps_embedded() is called by __main__ when
# --cps-embedded / CPS_EMBEDDED=1 is given, and by the embedded-mode tests.
CPS_ACTOR_HEADER = "X-Actor"
CPS_ROLES_HEADER = "X-CPS-Roles"
#: The gateway does not preserve the caller's Host: it sends the route URI's
#: host (localhost:8093 locally, autoscoring:8093 under docker compose).
CPS_DEFAULT_HOSTS = ("localhost", "127.0.0.1", "::1", "[::1]", "autoscoring")
CPS_DEFAULT_ROLES = (auth.ANALYST,)
#: Names the module itself writes into the trail. A header claiming one would
#: be indistinguishable there from the module's own actions.
CPS_RESERVED_ACTORS = frozenset({"anonymous", "system", "startup"})
#: How the principal was established, carried on the user dict and in the
#: trail, so a reader can tell an asserted identity from a signed-in one.
CPS_AUTH_VIA = "cps-x-actor"


class CpsEmbedded:
    __slots__ = ("allowed_hosts", "default_roles", "_seen")

    def __init__(self, allowed_hosts: Sequence[str],
                 default_roles: Sequence[str]):
        hosts = {str(h).strip().lower() for h in allowed_hosts if str(h).strip()}
        if not hosts:
            raise ValueError("CPS embedded mode needs at least one allowed host")
        roles = sorted({str(r).strip().lower() for r in default_roles
                        if str(r).strip()})
        unknown = sorted(set(roles) - set(auth.ROLES))
        if unknown or not roles:
            raise ValueError("default roles must be a non-empty subset of %s; "
                             "got %r" % (", ".join(auth.ROLES), list(default_roles)))
        self.allowed_hosts = frozenset(hosts)
        self.default_roles = tuple(roles)
        self._seen = set()


CPS_EMBEDDED: Optional[CpsEmbedded] = None


def set_cps_embedded(allowed_hosts: Optional[Sequence[str]] = None,
                     default_roles: Optional[Sequence[str]] = None) -> CpsEmbedded:
    global CPS_EMBEDDED
    CPS_EMBEDDED = CpsEmbedded(
        CPS_DEFAULT_HOSTS if allowed_hosts is None else allowed_hosts,
        CPS_DEFAULT_ROLES if default_roles is None else default_roles)
    return CPS_EMBEDDED


def clear_cps_embedded() -> None:
    """Back to the standalone posture. For tests; the server never calls it."""
    global CPS_EMBEDDED
    CPS_EMBEDDED = None


def session_only(fn):
    """Refuse a CPS header principal on this route, whatever its roles.

    Used on the routes that mint, reset or deactivate a PASSWORD credential.
    An identity asserted by a header must not be able to leave behind a
    credential that keeps working after embedded mode is switched off.
    """
    fn._session_only = True
    return fn

# Search provider. None unless configured, so the research route answers 501 rather
# than silently returning nothing. set_search_provider() wires a live or scripted
# pair in; scripts/seed_db.py uses the fixtures.
SEARCH_CLIENT = None
FETCHER = None
SEARCH_BUDGET = None


def set_search_provider(search_client, fetcher, budget=None) -> None:
    global SEARCH_CLIENT, FETCHER, SEARCH_BUDGET
    SEARCH_CLIENT, FETCHER, SEARCH_BUDGET = search_client, fetcher, budget


# Reads scanned pages. None is the DEFAULT and the documented behaviour: a PDF
# page with no text layer is refused by name, because empty pages would pass
# every check this system has. Wiring one is a decision somebody makes -- see
# documents/ocr.py for why it is not made here.
OCR_PROVIDER = None


def set_ocr_provider(provider) -> None:
    global OCR_PROVIDER
    OCR_PROVIDER = provider


# Call C's model. None means only the deterministic checks run, which is a
# legitimate mode rather than a failure.
ADJUDICATION_CLIENT = None


def set_adjudication_client(client) -> None:
    global ADJUDICATION_CLIENT
    ADJUDICATION_CLIENT = client


# Call B's model. None means an ai_assisted re-assessment is refused with a 501
# rather than producing recommendations from nothing.
ASSESSMENT_CLIENT = None


def set_assessment_client(client) -> None:
    global ASSESSMENT_CLIENT
    ASSESSMENT_CLIENT = client


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Router:
    def __init__(self):
        self.routes = []

    def add(self, method: str, pattern: str, handler: Callable,
            roles: Tuple[str, ...] = (), public: bool = False) -> None:
        regex = "^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$"
        self.routes.append((method, re.compile(regex), handler, roles, public))

    def match(self, method: str, path: str):
        allowed = set()
        for route_method, regex, handler, roles, public in self.routes:
            m = regex.match(path)
            if not m:
                continue
            if route_method == method:
                return handler, m.groupdict(), roles, public
            allowed.add(route_method)
        if allowed:
            raise ServiceError(405, "method_not_allowed",
                               "%s is not allowed here; try %s."
                               % (method, ", ".join(sorted(allowed))))
        return None, {}, (), False


ROUTER = Router()


def route(method: str, pattern: str, roles: Tuple[str, ...] = (),
          public: bool = False):
    """`roles` is checked in the router. `public` opts out of authentication
    entirely and is used only by health and the login endpoint."""
    def wrap(fn):
        ROUTER.add(method, pattern, fn, roles, public)
        return fn
    return wrap


# ── handlers ─────────────────────────────────────────────────────────────────
#: Set at startup by --demo-users. Read by the PUBLIC health endpoint so the
#: sign-in screen can show the credentials, which is the point of a demo: the
#: password is written down in the repository and printed on every boot, so
#: withholding it from the one page that needs it would be theatre. The flag
#: refuses to bind anywhere but loopback, and that is the control -- not the
#: secrecy of a password that was never secret.
DEMO_CREDENTIALS = None


def set_demo_credentials(users, password) -> None:
    global DEMO_CREDENTIALS
    DEMO_CREDENTIALS = {"password": password,
                        "users": [{"username": u, "roles": list(r)}
                                  for u, r in users]}


@route("POST", "/api/cps/answers", roles=(auth.ANALYST,))
def _cps_answers(ctx, params):
    """Answers with evidence for a CPS deal. CPS embedded mode only; called
    server-to-server by CPS's risk-service. See api/cps_service.py."""
    if CPS_EMBEDDED is None:
        raise ServiceError(404, "no_route", "No such endpoint: /api/cps/answers")
    return cps_service.answers(
        ctx.conn, ctx.json_body(limit=MAX_DOCUMENT_BODY), ctx.actor, utcnow(),
        client=ASSESSMENT_CLIENT, write_lock=_write_lock)


@route("GET", "/api/health", public=True)
def _health(ctx, params):
    out = {"status": "ok", "schema_version": db.SCHEMA_VERSION,
           "engine_version": service.ENGINE_VERSION,
           # Absent rather than empty when there are none, so the sign-in
           # screen shows nothing at all on a normal deployment.
           "demo": DEMO_CREDENTIALS}
    if CPS_EMBEDDED is not None:
        # Only when embedded, so the standalone payload is unchanged. Says
        # which model client is wired, because "the assess button answers
        # 501" and "it answers from a five-code fixture" look the same from
        # outside until somebody runs a case.
        out["cps_embedded"] = {
            "actor_header": CPS_ACTOR_HEADER,
            "roles_header": CPS_ROLES_HEADER,
            "default_roles": list(CPS_EMBEDDED.default_roles),
            "assessment_client": getattr(ASSESSMENT_CLIENT, "model_id", None),
            "adjudication_client": getattr(ADJUDICATION_CLIENT, "model_id",
                                           None),
            "search_provider": ("configured" if SEARCH_CLIENT is not None
                                else None),
            # Whether the wired assessment client reaches a MODEL at all. The
            # scripted fixture does not, under any configuration; CPS reads
            # this to label its screen, and reads each run's own record for
            # what that run did.
            "assessment_calls_a_model": getattr(ASSESSMENT_CLIENT,
                                                "calls_a_model", None),
            # The server-to-server route CPS's risk-service calls for answers.
            "answers_endpoint": "/api/cps/answers",
        }
    return out


# ── authentication ───────────────────────────────────────────────────────────
@route("POST", "/api/auth/login", public=True)
def _login(ctx, params):
    """Public by necessity, and the only mutating route exempt from CSRF -- there
    is no session yet to protect."""
    body = ctx.json_body()
    out = auth.login(ctx.conn, str(body.get("username") or ""),
                     str(body.get("password") or ""))
    ctx.handler.queue_cookie(auth.SESSION_COOKIE, out["token"],
                             max_age=out["expires_in"], http_only=True)
    # Readable by script on purpose: the client has to echo it in a header, and
    # a cross-site page cannot read it.
    ctx.handler.queue_cookie(auth.CSRF_COOKIE, out["csrf"],
                             max_age=out["expires_in"], http_only=False)
    return {"user": out["user"], "expires_in": out["expires_in"]}


@route("POST", "/api/auth/logout")
def _logout(ctx, params):
    out = auth.logout(ctx.conn, ctx.token)
    ctx.handler.queue_cookie(auth.SESSION_COOKIE, "", max_age=0)
    ctx.handler.queue_cookie(auth.CSRF_COOKIE, "", max_age=0, http_only=False)
    return out


@route("GET", "/api/auth/me")
def _me(ctx, params):
    return {"user": ctx.user}


@route("GET", "/api/users", roles=(auth.ADMIN,))
def _list_users(ctx, params):
    return {"users": auth.list_users(ctx.conn)}


@route("POST", "/api/users", roles=(auth.ADMIN,))
@session_only
def _create_user(ctx, params):
    body = ctx.json_body()
    roles = body.get("roles") or []
    if not isinstance(roles, list):
        raise ServiceError(400, "bad_roles", "roles must be a list.")
    return {"user": auth.create_user(
        ctx.conn, str(_need(body, "username")), str(_need(body, "password")),
        [str(r) for r in roles], str(body.get("display_name") or ""),
        ctx.actor)}


@route("POST", "/api/users/{user_id}/password", roles=(auth.ADMIN,))
@session_only
def _set_password(ctx, params):
    body = ctx.json_body()
    auth.set_password(ctx.conn, _int(params["user_id"], "user id"),
                      str(_need(body, "password")), ctx.actor)
    return {"changed": True}


@route("POST", "/api/users/{user_id}/active", roles=(auth.ADMIN,))
@session_only
def _set_active(ctx, params):
    body = ctx.json_body()
    if "active" not in body or not isinstance(body["active"], bool):
        raise ServiceError(400, "bad_active", "active must be true or false.")
    return {"user": auth.set_active(ctx.conn, _int(params["user_id"], "user id"),
                                    body["active"], ctx.actor)}


def _int(raw, label):
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ServiceError(400, "bad_id", "%s must be an integer." % label)


@route("GET", "/api/portfolio")
def _portfolio(ctx, params):
    """The dashboard, derived from the cases that exist.

    `threshold` overrides the low-confidence threshold for this read only. It
    is a business rule, so the value that decided a stored flag is the one in
    the audit trail, not whatever a reader passes here.
    """
    return portfolio_service.portfolio(ctx.conn, _threshold(ctx))


@route("GET", "/api/peers/{case_id}")
def _peers(ctx, params):
    return portfolio_service.peers(ctx.conn, params["case_id"],
                                   _threshold(ctx))


@route("GET", "/api/admin/models")
def _model_governance(ctx, params):
    return portfolio_service.model_governance(
        ctx.conn, ctx.query.get("model_code") or None)


def _threshold(ctx) -> float:
    raw = ctx.query.get("threshold")
    if raw in (None, ""):
        return portfolio_service.DEFAULT_LOW_CONFIDENCE
    try:
        value = float(raw)
    except ValueError:
        raise ServiceError(400, "bad_threshold",
                           "threshold must be a number between 0.5 and 0.95.")
    if not 0.5 <= value <= 0.95:
        raise ServiceError(400, "bad_threshold",
                           "threshold must be between 0.5 and 0.95.")
    return value


@route("GET", "/api/models")
def _models(ctx, params):
    """Every model a case can be opened under, for the intake picker."""
    return {"models": intake_service.available_models(ctx.conn)}


@route("GET", "/api/cases")
def _cases(ctx, params):
    return {"cases": repo.list_cases(ctx.conn)}


@route("POST", "/api/cases", roles=(auth.ANALYST,))
def _create_case(ctx, params):
    """Open a case. The config revision in force right now is frozen into it.

    A case id with the CPS prefix is refused: those are opened only by the
    CPS answers endpoint, which trusts a case it finds under such an id only
    because nothing else can create one."""
    body = ctx.json_body()
    if cps_service.is_cps_case(intake_service._text(body.get("case_id"))):
        raise ServiceError(
            400, "reserved_case_id",
            "Case ids starting %s are reserved for cases CPS opens through "
            "POST /api/cps/answers." % cps_service.CPS_CASE_PREFIX)
    with _write_lock:
        return intake_service.create_case(
            ctx.conn, body, ctx.actor, utcnow())


@route("GET", "/api/cases/{case_id}/documents")
def _documents(ctx, params):
    return {"documents": intake_service.documents(ctx.conn,
                                                  params["case_id"])}


@route("POST", "/api/cases/{case_id}/documents/file", roles=(auth.ANALYST,))
def _add_document_file(ctx, params):
    """Upload a FILE and let the server extract its pages.

    The body is the file itself, with the name, type and dates in the query
    string -- the same shape as the workbook upload, so there is no multipart
    boundary to parse on either side. The Content-Type the browser attaches is
    ignored: `documents.sniff` decides the format from the CONTENT, because an
    uploaded file is named by whoever uploaded it.

    A SCAN IS REFUSED here, with the page count and what to do about it. That
    is deliberate and it is the whole reason extraction sits in front of this
    endpoint rather than inside it: empty pages would pass every check this
    system has, and every parameter relying on the document would come back
    unanswered with nothing to say the cause was an image.

    Unless an OCR provider is configured, in which case those pages are read
    off the image and stored MARKED as OCR -- never silently equivalent to a
    text layer, because a quote verified against OCR text is verified against
    a machine's reading of a picture.
    """
    import documents
    data = ctx.raw_body(limit=MAX_FILE_BODY)
    filename = (ctx.query.get("filename") or "")[:200]
    try:
        out = documents.extract(data, filename, ocr=OCR_PROVIDER)
    except documents.ExtractionError as exc:
        raise ServiceError(422, exc.code, exc.message)
    payload = {
        "doc_type": ctx.query.get("doc_type") or "",
        "filename": filename or "upload",
        "pages": out.pages,
    }
    for name in ("reporting_date", "period_start", "period_end",
                 "consolidation"):
        value = ctx.query.get(name)
        if value:
            payload[name] = value
    with _write_lock:
        stored = intake_service.add_document(
            ctx.conn, params["case_id"], payload, ctx.actor, utcnow())
    stored["extraction"] = {
        "kind": out.kind,
        "pagination": out.pagination,
        "pages": len(out.pages),
        "empty_pages": out.empty_pages,
        # Which pages came off an image. Reported per upload rather than left
        # to the row, because the moment to know a page was OCR'd is before
        # somebody scores a case on it.
        "ocr_pages": out.ocr_pages,
        "notes": out.notes,
    }
    return stored


@route("GET", "/api/documents/formats")
def _document_formats(ctx, params):
    """What can be uploaded, so the picker can say so rather than guess."""
    import documents
    return {
        "formats": documents.SUPPORTED,
        "ocr": ({"provider": getattr(OCR_PROVIDER, "name", "configured"),
                 "note": "Pages with no text layer are read by OCR and stored "
                         "MARKED as OCR. A quote verified against such a page "
                         "is verified against a machine's reading of an image, "
                         "not against the document."}
                if OCR_PROVIDER is not None else None),
        "not_available": [
            line for line in [
            ("There is no OCR provider configured. A scanned PDF or an image "
             "has no text layer, so a quote could not be located in it -- "
             "those uploads are refused by name rather than accepted as empty "
             "pages." if OCR_PROVIDER is None else ""),
            "The old binary Office formats (.doc, .xls, .ppt) are not read. "
            "Save as .docx/.xlsx/.pptx or export to PDF.",
            "Table STRUCTURE is not preserved. A table comes through as text "
            "in reading order, which is enough for a quote to be re-findable "
            "and is not a parsed table.",
            ] if line
        ],
    }


@route("POST", "/api/cases/{case_id}/documents", roles=(auth.ANALYST,))
def _add_document(ctx, params):
    """Add a document as pages of already-extracted text.

    Not a PDF: see the note at the top of intake_service. The pages land in
    `doc_page` and a citable `source_ref` is minted for each one.

    The body is read BEFORE the write lock is taken: a caller that sends its
    headers and then trickles or stalls its body would otherwise hold the
    module's one writer for as long as the socket allows, and every other
    write would wait behind it. The refusals a caller can be given for the
    body itself (413, 400 short_body, 400 bad_json) are unchanged, because
    nothing else in this handler runs before the read.
    """
    body = ctx.json_body(limit=MAX_DOCUMENT_BODY)
    with _write_lock:
        return intake_service.add_document(
            ctx.conn, params["case_id"], body, ctx.actor, utcnow())


@route("GET", "/api/cases/{case_id}")
def _case(ctx, params):
    return case_payload(ctx.conn, params["case_id"])


@route("GET", "/api/cases/{case_id}/audit")
def _audit(ctx, params):
    """One case's trail. Unfiltered and ungated, as it always was -- the whole
    point of a case audit view is that the analyst working the case can read
    it."""
    _require_case(ctx.conn, params["case_id"])
    return {"events": repo.audit(ctx.conn, params["case_id"])}


@route("GET", "/api/cases/{case_id}/audit/search")
def _audit_case_search(ctx, params):
    """The same trail, filtered and paged. Locked to this case regardless of
    what the query string says, so it cannot be turned into the cross-case
    endpoint below by adding `scope=all`."""
    _require_case(ctx.conn, params["case_id"])
    query = dict(ctx.query)
    query.pop("scope", None)
    query.pop("case_id", None)
    return audit_service.from_query(
        ctx.conn, dict(query, scope="case", case_id=params["case_id"]))


@route("GET", "/api/audit", roles=(auth.ADMIN,))
def _audit_search(ctx, params):
    """The whole trail, across every case and including the events that belong
    to no case at all -- a policy published, a config drafted, an eval set
    frozen, a login. Those fifteen call sites wrote their events from the
    start; until this route existed nothing could read them, because the only
    query was `WHERE case_id = ?` and that excludes a NULL.

    Admin-gated for the identity events, which exist nowhere else. Everything
    methodological here is also readable at analyst level through its own
    history endpoint, so an analyst loses nothing."""
    return audit_service.from_query(ctx.conn, ctx.query)



@route("GET", "/api/cases/{case_id}/decisions")
def _decision_history(ctx, params):
    _require_case(ctx.conn, params["case_id"])
    return {"decisions": repo.decision_history(ctx.conn, params["case_id"])}


@route("GET", "/api/cases/{case_id}/ratings")
def _ratings(ctx, params):
    _require_case(ctx.conn, params["case_id"])
    return {"ratings": repo.all_ratings(ctx.conn, params["case_id"])}


#: The ONLY routes a CPS case answers. A case CPS opened exists to give CPS
#: answers; CPS's engine holds its grade of record and CPS's named human
#: adopts each answer, so this module's rating, recompute, publish, decision,
#: override, document and re-assessment routes refuse it (409). What is left is
#: reading what happened: the trail, the documents, the (empty) decision and
#: rating history.
CPS_CASE_READS = frozenset({_audit, _audit_case_search, _documents,
                            _decision_history, _ratings})


@route("POST", "/api/cases/{case_id}/decisions", roles=(auth.ANALYST,))
def _record_decision(ctx, params):
    body = ctx.json_body()
    parameter = _need(body, "parameter_code")
    decision = _need(body, "decision")
    with _write_lock:
        return service.record_decision(
            ctx.conn, params["case_id"], parameter, decision,
            body.get("option"), ctx.actor, str(body.get("rationale") or ""),
            utcnow())


@route("POST", "/api/cases/{case_id}/recompute", roles=(auth.ANALYST,))
def _recompute(ctx, params):
    """The authoritative rating for the case's persisted state.

    Returns 200 even when not publishable: the engine returns blockers rather than
    raising, and a not-yet-publishable case is a normal state to display, not a
    client error.
    """
    _require_case(ctx.conn, params["case_id"])
    rating, derivations = service.rate(ctx.conn, params["case_id"])
    return {"rating": rating, "derivations": derivations}


@route("POST", "/api/cases/{case_id}/financials", roles=(auth.ANALYST,))
def _submit_financials(ctx, params):
    """The case's FIRST confirmed financial submission.

    There was no way to create one through the API: `financials/correct`
    supersedes an existing submission and `--seed` wrote one directly to the
    database. So a case opened through New assessment never had financials,
    and the six engine-derived ratios resolved as missing operands forever.

    Goes through the contract, the twelve ingest gates and confirmation in the
    same order as the seed -- a caller cannot skip a gate by posting here.

    The body is read before the write lock, as in `_add_document`.
    """
    body = ctx.json_body()
    with _write_lock:
        return intake_service.submit_financials(
            ctx.conn, params["case_id"], body, ctx.actor, utcnow())


@route("POST", "/api/cases/{case_id}/financials/extract", roles=(auth.ANALYST,))
def _extract_financials(ctx, params):
    """Read the statements off the attached document, for an analyst to confirm.

    THE MISSING HALF of the financial path, and the reason the six
    `numeric_derived` ratios never scored. `POST /financials` could create a
    submission but nothing could produce one from a document, and the front
    end called only `financials/correct`, which supersedes a submission that
    did not exist. So the operating margin, interest coverage, ROCE, debt to
    net worth, NCA to debt and tangible net worth of every case opened in the
    app resolved as missing operands, permanently.

    IT PROPOSES AND STOPS. Nothing is stored, the gates are run so the person
    reviewing sees what confirming will be judged by, and the figures reach
    the engine only when they are posted to `/financials`. A mis-mapped
    TOTAL_DEBT moves the grade without failing any check that exists, so a
    person confirms these.
    """
    body = ctx.json_body() if ctx.handler.headers.get("Content-Length") else {}
    # The model calls are outside the write lock for the same reason
    # extraction's are: it takes it only for its audit line.
    return financials_service.propose(
        ctx.conn, params["case_id"], ctx.actor, utcnow(),
        client=ASSESSMENT_CLIENT,
        document_id=(body or {}).get("document_id"))


@route("GET", "/api/cases/{case_id}/financials/required")
def _financials_required(ctx, params):
    """Which accounts this case's model needs, so a caller knows what to send.

    Derived from the frozen config's `required_accounts`, which is exactly
    what the gates check and what the derived formulas read -- rather than a
    list in the documentation that could drift from either.
    """
    _require_case(ctx.conn, params["case_id"])
    config, _ = service.frozen(ctx.conn, params["case_id"])
    required, by_parameter = set(), {}
    for _, param in config.all_parameters:
        if param.required_accounts:
            by_parameter[param.parameter_code] = list(param.required_accounts)
            required |= set(param.required_accounts)
    return {
        "required_accounts": sorted(required),
        "by_parameter": by_parameter,
        "expected_basis": service.expected_basis(config),
        "note": ("Every one of these is needed for the engine to compute the "
                 "derived ratios. An account that is absent makes its ratio "
                 "resolve as a missing operand, which reads on screen as "
                 "unanswered."),
    }


@route("POST", "/api/cases/{case_id}/financials/correct", roles=(auth.ANALYST,))
def _correct(ctx, params):
    body = ctx.json_body()
    account = _need(body, "account_code")
    if not isinstance(body.get("value"), (int, float)):
        raise ServiceError(400, "bad_value", "value must be a number.")
    with _write_lock:
        return service.correct_financial_line(
            ctx.conn, params["case_id"], account, float(body["value"]),
            ctx.actor, utcnow())


@route("POST", "/api/cases/{case_id}/overrides", roles=(auth.ANALYST,))
def _request_override(ctx, params):
    body = ctx.json_body()
    notches = body.get("notches")
    # isinstance(True, int) is True in Python, so a JSON `true` would sail through
    # a plain int check and be applied as +1 notch.
    if isinstance(notches, bool) or not isinstance(notches, int):
        raise ServiceError(400, "bad_notches",
                           "notches must be a whole number, for example -1 or 2.")
    with _write_lock:
        return service.request_override(
            ctx.conn, params["case_id"], notches,
            str(_need(body, "reason_code")), str(body.get("rationale") or ""),
            ctx.actor, utcnow())


@route("POST", "/api/cases/{case_id}/overrides/{override_id}/approve",
       roles=(auth.APPROVER,))
def _approve_override(ctx, params):
    try:
        override_id = int(params["override_id"])
    except ValueError:
        raise ServiceError(400, "bad_id", "override id must be an integer.")
    with _write_lock:
        return service.approve_override(
            ctx.conn, params["case_id"], override_id, ctx.actor, utcnow())


@route("GET", "/api/cases/{case_id}/identity")
def _get_identity(ctx, params):
    _require_case(ctx.conn, params["case_id"])
    return {"identity": research_service.identity_payload(
        research_service.get_identity(ctx.conn, params["case_id"]))}


@route("PUT", "/api/cases/{case_id}/identity", roles=(auth.ANALYST,))
def _put_identity(ctx, params):
    body = ctx.json_body()
    for key in ("trading_names", "former_names", "director_names"):
        if key in body and not isinstance(body[key], list):
            raise ServiceError(400, "bad_field", "%s must be a list." % key)
    with _write_lock:
        return research_service.resolve_identity(
            ctx.conn, params["case_id"], body, ctx.actor, utcnow())


@route("GET", "/api/cases/{case_id}/research")
def _research_candidates(ctx, params):
    _require_case(ctx.conn, params["case_id"])
    return {"candidates": research_service.candidates_for(ctx.conn,
                                                          params["case_id"])}


@route("POST", "/api/cases/{case_id}/research/{parameter_code}", roles=(auth.ANALYST,))
def _run_research(ctx, params):
    """Runs the §6.4 pipeline for one parameter.

    501 when no provider is configured: this deployment ships without an API key,
    and pretending to have searched would be worse than saying so.
    """
    with _write_lock:
        return research_service.run_for_parameter(
            ctx.conn, params["case_id"], params["parameter_code"], ctx.actor,
            utcnow(), search_client=SEARCH_CLIENT, fetcher=FETCHER,
            budget=SEARCH_BUDGET)


@route("GET", "/api/cases/{case_id}/research/gaps")
def _research_gaps(ctx, params):
    """What is unanswered, and whether the web can help with each.

    A GET so the screen can show the count before anyone spends a query: the
    honest headline is "13 unanswered, 6 of them searchable", and a button that
    costs money should say what it is about to do first.
    """
    _require_case(ctx.conn, params["case_id"])
    config, raw_config = service.frozen(ctx.conn, params["case_id"])
    gaps = research_service.unanswered_codes(
        ctx.conn, params["case_id"], config, raw_config)
    return {
        "gaps": gaps,
        "searchable": len([g for g in gaps if g["searchable"]]),
        "provider": ("configured" if SEARCH_CLIENT is not None else None),
    }


@route("POST", "/api/cases/{case_id}/research", roles=(auth.ANALYST,))
def _run_research_for_gaps(ctx, params):
    """Search the web for every unanswered parameter, then re-assess those that
    gained admissible evidence.

    Held under the same write lock as every other mutating call, which also
    means one of these runs at a time per process -- appropriate for something
    that spends a provider budget.
    """
    body = ctx.json_body()
    with _write_lock:
        return research_service.run_for_unanswered(
            ctx.conn, params["case_id"], ctx.actor, utcnow(),
            search_client=SEARCH_CLIENT, fetcher=FETCHER, budget=SEARCH_BUDGET,
            assess_client=ASSESSMENT_CLIENT,
            reassess=bool(body.get("reassess", True)))


@route("GET", "/api/cases/{case_id}/adjudication")
def _get_adjudication(ctx, params):
    _require_case(ctx.conn, params["case_id"])
    return adjudication_service.payload(ctx.conn, params["case_id"])


@route("POST", "/api/cases/{case_id}/adjudication", roles=(auth.ANALYST,))
def _run_adjudication(ctx, params):
    """Call C. Findings only — this endpoint cannot change an answer."""
    body = ctx.json_body() if ctx.handler.headers.get("Content-Length") else {}
    with _write_lock:
        return adjudication_service.run(
            ctx.conn, params["case_id"], ctx.actor, utcnow(),
            client=ADJUDICATION_CLIENT,
            include_model=bool(body.get("include_model", True)))


@route("POST", "/api/cases/{case_id}/adjudication/findings/{finding_id}/ack", roles=(auth.ANALYST,))
def _ack_finding(ctx, params):
    body = ctx.json_body()
    try:
        finding_id = int(params["finding_id"])
    except ValueError:
        raise ServiceError(400, "bad_id", "finding id must be an integer.")
    with _write_lock:
        return adjudication_service.acknowledge(
            ctx.conn, params["case_id"], finding_id,
            str(_need(body, "disposition")), str(body.get("note") or ""),
            ctx.actor, utcnow())


@route("POST", "/api/cases/{case_id}/extract", roles=(auth.ANALYST,))
def _extract_evidence(ctx, params):
    """Call A: read the attached documents and write the evidence items found.

    THIS STEP DID NOT EXIST, and its absence is why a real case scored
    nothing: uploading a document stored pages and source_refs but produced
    no evidence, so the assessment offered the model an empty list, every
    citation was refused as "not in the evidence supplied", and all 69
    parameters came back insufficient_evidence.

    Every extracted quote is verified against the stored page before the row
    is written, with the same matcher the validation chain uses -- so a
    paraphrase is discarded here rather than quietly supporting a rating. The
    report says how many were discarded, which is the number worth watching.
    """
    body = ctx.json_body() if ctx.handler.headers.get("Content-Length") else {}
    # The write lock is handed DOWN rather than held here: extraction makes one
    # model call per four pages -- eighty of them on a 320-page annual report --
    # and holding the server's single writer across all of them froze every
    # other request for the length of the run. It takes the lock for its
    # writing phase only.
    return extraction_service.extract(
        ctx.conn, params["case_id"], ctx.actor, utcnow(),
        client=ASSESSMENT_CLIENT,
        document_id=(body or {}).get("document_id"),
        write_lock=_write_lock)


@route("POST", "/api/cases/{case_id}/index", roles=(auth.ANALYST,))
def _index_pages(ctx, params):
    """Read every page once and record which questions it bears on.

    What retrieval ranks by afterwards, in place of word overlap: a page the
    model tagged for a question -- with a phrase copied from the page and
    checked -- goes before one that merely shares the question's words. See
    assessment/page_index.py. `missing_only` indexes just the documents that
    have no index yet, which is the call for a case opened before it existed.

    The write lock is handed down, as extraction's is: one model call per
    eight pages, and holding the single writer across forty of them would
    freeze every other request for the length of the build.
    """
    body = ctx.json_body() if ctx.handler.headers.get("Content-Length") else {}
    return index_service.build(
        ctx.conn, params["case_id"], ctx.actor, utcnow(),
        client=ASSESSMENT_CLIENT,
        document_id=(body or {}).get("document_id"),
        missing_only=bool((body or {}).get("missing_only")),
        write_lock=_write_lock)


@route("POST", "/api/cases/{case_id}/assess", roles=(auth.ANALYST,))
def _assess_case(ctx, params):
    """Re-run Call B over the whole case.

    501 when no model provider is configured and the mode is ai_assisted: this
    deployment ships without a key, and inventing recommendations would be worse
    than saying so. `{"mode": "manual"}` runs with no LLM call at all.
    """
    body = ctx.json_body() if ctx.handler.headers.get("Content-Length") else {}
    with _write_lock:
        return assessment_service.assess(
            ctx.conn, params["case_id"], ctx.actor, utcnow(),
            client=ASSESSMENT_CLIENT, mode=str(body.get("mode") or "ai_assisted"))


@route("POST", "/api/cases/{case_id}/assess/{parameter_code}", roles=(auth.ANALYST,))
def _assess_parameter(ctx, params):
    """Re-run Call B for one parameter.

    The other parameters are carried forward from the previous run rather than
    dropped, so the latest run stays a complete picture of the case.
    """
    body = ctx.json_body() if ctx.handler.headers.get("Content-Length") else {}
    with _write_lock:
        return assessment_service.assess(
            ctx.conn, params["case_id"], ctx.actor, utcnow(),
            client=ASSESSMENT_CLIENT, mode=str(body.get("mode") or "ai_assisted"),
            parameter_code=params["parameter_code"])


@route("GET", "/api/cases/{case_id}/explanations")
def _list_explanations(ctx, params):
    """Metadata for every stored explanation. The documents are large."""
    _require_case(ctx.conn, params["case_id"])
    return {"explanations": explain_service.index(ctx.conn, params["case_id"])}


@route("GET", "/api/cases/{case_id}/explanation")
def _get_explanation(ctx, params):
    """The stored document for the latest rating, verbatim.

    Nothing is recomputed and no other table is read: an explanation reassembled
    from live state would change as the code changes, which is the opposite of an
    audit trail.
    """
    _require_case(ctx.conn, params["case_id"])
    return explain_service.read(ctx.conn, params["case_id"])


@route("GET", "/api/cases/{case_id}/explanation/{rating_id}")
def _get_explanation_for_rating(ctx, params):
    _require_case(ctx.conn, params["case_id"])
    try:
        rating_id = int(params["rating_id"])
    except ValueError:
        raise ServiceError(400, "bad_id", "rating id must be an integer.")
    return explain_service.read(ctx.conn, params["case_id"], rating_id)


# ── the tier-2 prompt policy ────────────────────────────────────────────────
# Reading is analyst-visible: an analyst should be able to see the postures a
# recommendation was produced under. Changing it is the methodology owner's act.
def _model_code(ctx, params) -> str:
    return params.get("model_code") or "CORP_V1"


def _file_config(model_code: str) -> dict:
    """The config FILE for a model, which seeds revision 1.

    Read per call rather than cached: the file is the seed for a fresh install
    and the fallback before anything is published, and a process that cached it
    at import would serve a stale seed after a deploy.
    """
    path = os.path.join(ROOT, "config", "models", "%s.json" % model_code.lower())
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _silo_codes(ctx, model_code: str):
    """Silo codes from the effective config, for validating silo_overrides."""
    raw = config_service.effective_config(ctx.conn, model_code,
                                          _file_config(model_code))
    return tuple(s.get("code") for s in (raw.get("silos") or []))


@route("GET", "/api/models/{model_code}/policy", roles=(auth.ANALYST,))
def _get_policy(ctx, params):
    code = _model_code(ctx, params)
    return {"published": policy_service.published(ctx.conn, code),
            "next_version": policy_service.next_version(ctx.conn, code)}


@route("GET", "/api/models/{model_code}/policy/history", roles=(auth.ANALYST,))
def _policy_history(ctx, params):
    return {"versions": policy_service.history(ctx.conn,
                                               _model_code(ctx, params))}


@route("GET", "/api/models/{model_code}/policy/templates", roles=(auth.ANALYST,))
def _policy_templates(ctx, params):
    return {"templates": policy_service.templates(ctx.conn,
                                                  _model_code(ctx, params))}


@route("GET", "/api/prompt-templates/{template_id}", roles=(auth.ANALYST,))
def _prompt_template(ctx, params):
    """The exact composed prompt, verbatim. This is what an auditor asks for."""
    return policy_service.template(ctx.conn, params["template_id"])


@route("GET", "/api/cases/{case_id}/policy", roles=(auth.ANALYST,))
def _case_policy(ctx, params):
    """The policy a case was rated under, from its FROZEN snapshot -- so this
    answer does not move when a new version is published."""
    _require_case(ctx.conn, params["case_id"])
    return policy_service.for_case(ctx.conn, params["case_id"])


@route("POST", "/api/models/{model_code}/policy/drafts", roles=(auth.APPROVER,))
def _create_policy_draft(ctx, params):
    body = ctx.json_body()
    code = _model_code(ctx, params)
    policy = body.get("policy")
    if not isinstance(policy, dict):
        raise ServiceError(400, "bad_policy", "policy must be an object.")
    with _write_lock:
        return policy_service.create_draft(
            ctx.conn, code, policy, str(body.get("notes") or ""), ctx.actor,
            utcnow(), silo_codes=_silo_codes(ctx, code))


@route("GET", "/api/models/{model_code}/policy/drafts/{draft_id}/diff",
       roles=(auth.ANALYST,))
def _policy_diff(ctx, params):
    return policy_service.diff(ctx.conn, _model_code(ctx, params),
                               params["draft_id"])


@route("POST", "/api/models/{model_code}/policy/drafts/{draft_id}/shadow",
       roles=(auth.APPROVER,))
def _shadow_policy(ctx, params):
    """Score the draft against a frozen labelled set. Writes nothing to a case.

    501 when no provider is configured: a shadow run has to actually call the
    model, since that is what it measures.
    """
    body = ctx.json_body()
    with _write_lock:
        return shadow_service.run(
            ctx.conn, str(_need(body, "set_id")), params["draft_id"],
            ctx.actor, utcnow(), client=ASSESSMENT_CLIENT)


@route("POST", "/api/models/{model_code}/policy/drafts/{draft_id}/publish",
       roles=(auth.APPROVER,))
def _publish_policy(ctx, params):
    code = _model_code(ctx, params)
    with _write_lock:
        return policy_service.publish(
            ctx.conn, code, params["draft_id"], ctx.actor, utcnow(),
            silo_codes=_silo_codes(ctx, code))


# ── the tier-3 parameter config, authored as a workbook ─────────────────────
# Reading and downloading are analyst-visible: an analyst should be able to see
# the definitions and guidance a recommendation was produced under. Uploading,
# shadowing and publishing are the methodology owner's act, so they need
# `approver` -- the same split as the tier-2 policy.
WORKBOOK_TYPE = ("application/vnd.openxmlformats-officedocument."
                 "spreadsheetml.sheet")


@route("GET", "/api/models/{model_code}/config", roles=(auth.ANALYST,))
def _get_config(ctx, params):
    code = _model_code(ctx, params)
    current = config_service.published(ctx.conn, code)
    return {"published": None if current is None else
            {k: v for k, v in current.items() if k != "config"},
            "next_revision": config_service.next_revision(ctx.conn, code),
            "file_hash_when_unpublished":
                None if current else
                config_service.config_hash(_file_config(code) or {})}


@route("GET", "/api/models/{model_code}/config/history", roles=(auth.ANALYST,))
def _config_history(ctx, params):
    return {"revisions": config_service.history(ctx.conn,
                                                _model_code(ctx, params))}


@route("GET", "/api/models/{model_code}/config/workbook", roles=(auth.ANALYST,))
def _download_workbook(ctx, params):
    """The published revision as a workbook to edit.

    A GET, so it is reachable from a plain link and carries no CSRF token --
    which is safe precisely because it writes nothing.
    """
    code = _model_code(ctx, params)
    data, meta = config_service.export_workbook(
        ctx.conn, code, utcnow(), config_id=ctx.query.get("revision_id"),
        file_config=_file_config(code))
    return Raw(data, WORKBOOK_TYPE, meta["filename"])


@route("GET", "/api/models/{model_code}/config/{config_id}/upload",
       roles=(auth.ANALYST,))
def _download_uploaded_workbook(ctx, params):
    """The file a person actually uploaded for a revision, verbatim.

    The diff and the stored config are both derived from it. An auditor asking
    "what did they author" is entitled to the artefact, not our reading of it.
    """
    data, filename = config_service.uploaded_workbook(ctx.conn,
                                                      params["config_id"])
    return Raw(data, WORKBOOK_TYPE, filename)


@route("GET", "/api/models/{model_code}/config/{config_id}/cps-calibration",
       roles=(auth.ANALYST,))
def _cps_calibration(ctx, params):
    """A PUBLISHED revision's grade scale and PDs, for CPS's governed import.

    Analyst-visible and read-only, like the other config reads: CPS pulls it
    server-to-server with the acting CPS human's X-Actor and no role header.
    Publishing stays the methodology owner's act here; CPS never publishes.
    """
    return config_service.cps_calibration(ctx.conn, _model_code(ctx, params),
                                          params["config_id"])


def _uploaded(ctx) -> Tuple[bytes, str, str]:
    """The request body as a workbook, plus its name and note.

    The name and the note ride in the query string rather than in a multipart
    body: one file as the whole body needs no parser, and the parser is the part
    of an upload path that goes wrong.
    """
    data = ctx.raw_body()
    filename = (ctx.query.get("filename") or "workbook.xlsx")[:200]
    notes = (ctx.query.get("notes") or "")[:2000]
    return data, filename, notes


@route("POST", "/api/models/{model_code}/config/preview", roles=(auth.APPROVER,))
def _preview_workbook(ctx, params):
    """What an upload would change. Writes nothing, not even a draft.

    Separate from creating a draft on purpose: an author who exported the wrong
    revision wants to see the refusal, not a draft row to clean up afterwards.
    """
    code = _model_code(ctx, params)
    data, _, _ = _uploaded(ctx)
    try:
        return config_service.preview_workbook(ctx.conn, code, data,
                                               _file_config(code))
    except (WorkbookError, XlsxError) as exc:
        raise ServiceError(400, "unreadable_workbook", str(exc))


@route("POST", "/api/models/{model_code}/config/drafts", roles=(auth.APPROVER,))
def _create_config_draft(ctx, params):
    code = _model_code(ctx, params)
    data, filename, notes = _uploaded(ctx)
    with _write_lock:
        try:
            return config_service.create_draft_from_workbook(
                ctx.conn, code, data, filename, notes, ctx.actor, utcnow(),
                _file_config(code))
        except (WorkbookError, XlsxError) as exc:
            raise ServiceError(400, "unreadable_workbook", str(exc))


@route("GET", "/api/models/{model_code}/config/drafts/{draft_id}/diff",
       roles=(auth.ANALYST,))
def _config_diff(ctx, params):
    code = _model_code(ctx, params)
    return config_service.diff(ctx.conn, code, params["draft_id"],
                               _file_config(code))


@route("POST", "/api/models/{model_code}/config/drafts/{draft_id}/shadow",
       roles=(auth.APPROVER,))
def _shadow_config(ctx, params):
    """Score the draft revision against a frozen labelled set.

    501 when no provider is configured, for the same reason as the policy
    shadow: a shadow run has to actually call the model.
    """
    body = ctx.json_body()
    with _write_lock:
        return shadow_service.run_config(
            ctx.conn, str(_need(body, "set_id")), params["draft_id"],
            ctx.actor, utcnow(), client=ASSESSMENT_CLIENT)


@route("POST", "/api/models/{model_code}/config/drafts/{draft_id}/publish",
       roles=(auth.APPROVER,))
def _publish_config(ctx, params):
    code = _model_code(ctx, params)
    with _write_lock:
        return config_service.publish(ctx.conn, code, params["draft_id"],
                                      ctx.actor, utcnow(),
                                      file_config=_file_config(code))


# ── the eval harness ────────────────────────────────────────────────────────
# Reads are analyst-visible; changing a labelled set or running the gate is the
# methodology owner's act, so it needs `approver`.
@route("GET", "/api/evals/sets", roles=(auth.ANALYST,))
def _eval_sets(ctx, params):
    return {"sets": eval_service.list_sets(ctx.conn)}


@route("POST", "/api/evals/sets", roles=(auth.APPROVER,))
def _create_eval_set(ctx, params):
    body = ctx.json_body()
    with _write_lock:
        return eval_service.create_set(
            ctx.conn, str(_need(body, "name")),
            str(body.get("description") or ""), ctx.actor, utcnow())


@route("GET", "/api/evals/sets/{set_id}", roles=(auth.ANALYST,))
def _eval_set(ctx, params):
    return eval_service.get_set(ctx.conn, params["set_id"])


@route("POST", "/api/evals/sets/{set_id}/members", roles=(auth.APPROVER,))
def _add_eval_members(ctx, params):
    body = ctx.json_body()
    codes = body.get("parameter_codes")
    if codes is not None and not isinstance(codes, list):
        raise ServiceError(400, "bad_codes", "parameter_codes must be a list.")
    blind = body.get("blind_reviewed", False)
    if not isinstance(blind, bool):
        raise ServiceError(400, "bad_blind",
                           "blind_reviewed must be true or false.")
    with _write_lock:
        return eval_service.add_members(
            ctx.conn, params["set_id"], str(_need(body, "case_id")), ctx.actor,
            utcnow(), parameter_codes=codes, blind_reviewed=blind,
            reviewed_by=str(body.get("reviewed_by") or ""))


@route("POST", "/api/evals/sets/{set_id}/freeze", roles=(auth.APPROVER,))
def _freeze_eval_set(ctx, params):
    with _write_lock:
        return eval_service.freeze_set(ctx.conn, params["set_id"], ctx.actor,
                                       utcnow())


@route("GET", "/api/evals/sets/{set_id}/runs", roles=(auth.ANALYST,))
def _eval_runs(ctx, params):
    return {"runs": eval_service.list_runs(ctx.conn, params["set_id"]),
            "baseline": (eval_service.baseline(ctx.conn, params["set_id"]) or {}
                         ).get("run_id")}


@route("POST", "/api/evals/sets/{set_id}/runs", roles=(auth.APPROVER,))
def _run_evals(ctx, params):
    body = ctx.json_body() if ctx.handler.headers.get("Content-Length") else {}
    with _write_lock:
        return eval_service.run(
            ctx.conn, params["set_id"], ctx.actor, utcnow(),
            label=str(body.get("label") or ""),
            as_baseline=bool(body.get("as_baseline", False)))


@route("GET", "/api/evals/runs/{run_id}", roles=(auth.ANALYST,))
def _eval_run(ctx, params):
    return eval_service.get_run(ctx.conn, params["run_id"])


@route("POST", "/api/evals/sets/{set_id}/gate", roles=(auth.APPROVER,))
def _eval_gate(ctx, params):
    """The promotion gate. Returns the comparison rather than a 4xx: the caller
    wants the reasons, and CI derives its exit code from `passed`."""
    body = ctx.json_body()
    return eval_service.gate(ctx.conn, params["set_id"],
                             str(_need(body, "candidate_run_id")))


@route("POST", "/api/cases/{case_id}/publish", roles=(auth.APPROVER,))
def _publish(ctx, params):
    with _write_lock:
        return service.publish(ctx.conn, params["case_id"], ctx.actor, utcnow())


def _need(body: dict, key: str):
    if key not in body or body[key] in (None, ""):
        raise ServiceError(400, "missing_field", "%s is required." % key)
    return body[key]


def _require_case(conn, case_id: str) -> dict:
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    return case


MUTATING = {"POST", "PUT", "PATCH", "DELETE"}

# The client-side routes. A GET for one of these serves the app shell so a
# pasted deep link works; anything else keeps 404ing.
APP_ROUTES = ("/portfolio", "/entities", "/runs", "/assessments", "/peers",
              "/scorecards", "/audit", "/admin", "/new", "/evals",
              "/prompt-policy")
# /assessments/{id}/unanswered is covered by the /assessments prefix above.


# Served at / when web/dist is missing. Deliberately not the single-file
# build: see _serve_static. It links to it, so nothing is lost, and it names
# what to run rather than leaving a person to guess why the app looks wrong.
NO_BUNDLE = b"""<!doctype html>
<meta charset="utf-8"><title>Front end not built</title>
<style>
 body{font:14px/1.6 system-ui,sans-serif;color:#14211F;background:#F7F6F3;
      margin:0;padding:60px 24px;display:flex;justify-content:center}
 main{max-width:620px;background:#fff;border:1px solid #E2E0DA;padding:28px 30px}
 h1{font-size:19px;margin:0 0 14px}
 code{font-family:ui-monospace,monospace;background:#F4F2EE;padding:2px 5px}
 pre{background:#F4F2EE;padding:12px 14px;overflow-x:auto}
 p{max-width:62ch}
 .n{border-left:2px solid #FF6B35;background:#FFF6F2;padding:10px 12px;
    font-size:13px}
</style>
<main>
<h1>The front end is not built</h1>
<p><code>web/dist/index.html</code> is missing, so there is no app to serve.
The API itself is running &mdash; <a href="/api/health">/api/health</a>
answers.</p>
<pre>cd frontend &amp;&amp; npm install &amp;&amp; npm run build</pre>
<p class="n">This page is shown instead of the older single-file build at
<a href="/index.html">/index.html</a>. That build still works and still
renders a real case, but it is the <em>previous</em> interface &mdash; a tabbed
layout with no portfolio, peers or model-versions screen. Serving it here
would hand you a different application and let you believe it was this
one.</p>
</main>
"""


def _is_app_route(path: str) -> bool:
    for prefix in APP_ROUTES:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


class Raw:
    """A non-JSON response body, for the one route that returns a file.

    A handler returning this instead of a dict is how a binary download reaches
    _send without every other handler having to care about content types.
    """

    __slots__ = ("body", "content_type", "filename")

    def __init__(self, body: bytes, content_type: str,
                 filename: Optional[str] = None):
        self.body = body
        self.content_type = content_type
        self.filename = filename

    def headers(self) -> List[Tuple[str, str]]:
        if not self.filename:
            return []
        # Only an ASCII filename goes in the header. A header is latin-1 on the
        # wire, so a borrower name in Devanagari would either raise here or
        # arrive as mojibake; RFC 5987's filename* is the fix, and until
        # something actually needs it the safe subset is honest.
        safe = re.sub(r'[^A-Za-z0-9._-]', "_", self.filename) or "download"
        return [("Content-Disposition",
                 'attachment; filename="%s"' % safe)]


class Ctx:
    def __init__(self, handler: "Handler", conn, user: Optional[dict],
                 token: Optional[str] = None):
        self.handler = handler
        self.conn = conn
        self.user = user
        # The actor is derived from the session the server issued, or -- in
        # CPS embedded mode only -- from the X-Actor principal CPS asserted,
        # validated and canonicalised in _cps_principal. Either way it is ONE
        # canonical string, which is what the four-eyes comparison in
        # service.py compares and what every audit event records.
        self.actor = (user or {}).get("username") or "anonymous"
        self.token = token
        self._body: Optional[dict] = None
        self.query: Dict[str, str] = {}

    def has_role(self, role: str) -> bool:
        roles = set((self.user or {}).get("roles") or ())
        return auth.ADMIN in roles or role in roles

    def _length(self, limit: int) -> int:
        raw_length = self.handler.headers.get("Content-Length") or "0"
        try:
            length = int(raw_length)
        except ValueError:
            raise ServiceError(400, "bad_length", "Content-Length is not a number.")
        if length < 0 or length > limit:
            self.handler.drain(length)
            raise ServiceError(413, "body_too_large",
                               "Request bodies are limited to %d bytes here, "
                               "and this one declares %d."
                               % (limit, max(length, 0)))
        return length

    def raw_body(self, limit: int = MAX_UPLOAD) -> bytes:
        """The request body as bytes, for a file upload.

        Deliberately not multipart. A single file posted as the whole body needs
        no parser, and a parser is the part of an upload path that goes wrong --
        the filename and the note ride in the query string instead, where they
        are already URL-encoded and length-capped.
        """
        length = self._length(limit)
        if not length:
            raise ServiceError(400, "empty_body",
                               "This endpoint expects a file as the request "
                               "body, and the body is empty.")
        data = self.handler.rfile.read(length)
        _require_whole(data, length)
        return data

    def json_body(self, limit: int = MAX_BODY) -> dict:
        if self._body is not None:
            return self._body
        length = self._length(limit)
        raw = self.handler.rfile.read(length) if length else b"{}"
        if length:
            _require_whole(raw, length)
        try:
            parsed = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ServiceError(400, "bad_json", "Request body is not valid JSON: %s"
                               % exc)
        if not isinstance(parsed, dict):
            raise ServiceError(400, "bad_json", "Request body must be a JSON object.")
        self._body = parsed
        return parsed


def _require_whole(data: bytes, length: int) -> None:
    """A body shorter than its Content-Length is refused before anything is
    parsed or stored. A complete body always reads whole; only an end of
    stream (a caller or a relay that closed mid-body) reads short, and a short
    read kept would store a truncated document as if it were the upload."""
    if len(data) < length:
        raise ServiceError(400, "short_body",
                           "The request body ended after %d of the %d bytes "
                           "its Content-Length declared; nothing was stored."
                           % (len(data), length))


class Handler(BaseHTTPRequestHandler):
    server_version = "CreditWorkbench/1.0"
    protocol_version = "HTTP/1.1"
    timeout = 30                # a stalled socket must not hold a thread forever
    db_path: Optional[str] = None

    # -- plumbing ---------------------------------------------------------
    def log_message(self, fmt, *args):
        sys.stderr.write("  %s %s\n" % (self.command, self.path.split("?")[0]))

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_OPTIONS(self):
        # No CORS headers, deliberately: a cross-origin page must not be able to
        # send the custom header the mutating routes require.
        self._send(204, b"", "text/plain")

    def _dispatch(self, method: str):
        try:
            self._check_host()
            split = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(split.path)
            if (CPS_EMBEDDED is not None and method == "GET"
                    and path in ("/health", "/actuator/health")):
                # The paths CPS health loops already probe. Embedded only, so
                # the standalone static-file behaviour is unchanged.
                path = "/api/health"

            if not path.startswith("/api/"):
                if method != "GET":
                    raise ServiceError(405, "method_not_allowed",
                                       "Only GET is allowed for static files.")
                return self._serve_static(path)

            handler, params, roles, public = ROUTER.match(method, path)
            if handler is None:
                raise ServiceError(404, "no_route", "No such endpoint: %s" % path)

            conn = self._conn()
            token = self._cookie(auth.SESSION_COOKIE)
            session = None if public else auth.resolve(conn, token)
            user = None if session is None else session["user"]
            if not public:
                # CPS embedded mode only: an X-Actor principal stands in for a
                # session. None back means "no header" or "the header names
                # the session's own user", and the session rules apply.
                principal = (self._cps_principal(conn, session)
                             if CPS_EMBEDDED is not None else None)
                if principal is not None:
                    if getattr(handler, "_session_only", False):
                        raise ServiceError(
                            403, "session_required",
                            "This route mints or changes a password "
                            "credential, so it needs a signed-in session. A "
                            "principal asserted by %s cannot use it."
                            % CPS_ACTOR_HEADER)
                    # No CSRF check: nothing here is an ambient credential a
                    # browser attaches on its own, so there is nothing to
                    # forge. The role check is the same one a session gets.
                    user, token = principal, None
                elif session is None:
                    if CPS_EMBEDDED is not None:
                        raise ServiceError(
                            401, "not_authenticated",
                            "Send the acting CPS principal in %s (CPS "
                            "embedded mode), or sign in at POST "
                            "/api/auth/login." % CPS_ACTOR_HEADER)
                    raise ServiceError(
                        401, "not_authenticated",
                        "Sign in at POST /api/auth/login. This endpoint no "
                        "longer accepts an X-Actor header: the actor is taken "
                        "from the session, so it cannot be asserted by a client.")
                elif method in MUTATING:
                    self._check_csrf(session)
                auth.require_roles(user, roles)

            if (cps_service.is_cps_case(params.get("case_id"))
                    and handler not in CPS_CASE_READS):
                raise ServiceError(
                    409, "cps_answers_only",
                    "Case %s was opened by CPS to obtain answers only. CPS "
                    "holds the grade of record and a named human there adopts "
                    "each answer, so this route does not act on it."
                    % params.get("case_id"))
            ctx = Ctx(self, conn, user, token)
            ctx.query = {k: v[0] for k, v in
                         urllib.parse.parse_qs(split.query).items()}
            payload = handler(ctx, params)
            cookies = getattr(self, "_cookies", None)
            if isinstance(payload, Raw):
                return self._send(200, payload.body, payload.content_type,
                                  cookies=cookies, extra=payload.headers())
            self._send_json(200, payload, cookies=cookies)

        except ServiceError as exc:
            self._send_json(exc.status, {"error": {
                "code": exc.code, "message": exc.message, "detail": exc.detail}})
        except BrokenPipeError:
            pass
        except Exception:
            # Never leak a traceback or a filesystem path to the client.
            traceback.print_exc()
            self._send_json(500, {"error": {
                "code": "internal", "message":
                "The server hit an unexpected error. See the server log."}})

    def _check_host(self):
        host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        if not host:
            return
        if CPS_EMBEDDED is not None:
            # Replaces the loopback set rather than adding to it, so an
            # operator who narrows the list gets exactly the list. The
            # default list contains the loopback names.
            if host not in CPS_EMBEDDED.allowed_hosts:
                raise ServiceError(
                    421, "bad_host",
                    "This server answers only to the configured CPS hosts "
                    "(%s). Refusing a request for host %r."
                    % (", ".join(sorted(CPS_EMBEDDED.allowed_hosts)), host))
            return
        if host not in ALLOWED_HOSTS:
            raise ServiceError(
                421, "bad_host",
                "This server only answers to localhost. Refusing a request for "
                "host %r, which is how a hostile page would try to reach it." % host)

    def _cps_principal(self, conn, session: Optional[dict]) -> Optional[dict]:
        """The CPS principal named by X-Actor, or None to use the session.

        CPS embedded mode only. CPS's own services trust X-Actor for the
        acting human (security mode `none`); this mirrors that and nothing
        more. The name is validated and canonicalised with the same
        `canonical_actor` the four-eyes check compares, so the principal that
        is audited and the principal that is compared are one string.

        None means: no X-Actor on the request, or X-Actor names the user of
        the valid session cookie that came with it -- in which case the
        session is the stronger identity and its rules (account roles, CSRF)
        apply. A header that names somebody ELSE than the session is refused
        rather than resolved either way: honouring it would let a header
        override a sign-in, and ignoring it would hide a caller bug that
        decides who is audited.
        """
        values = self.headers.get_all(CPS_ACTOR_HEADER) or []
        if not values:
            return None
        if len(values) > 1:
            raise ServiceError(400, "bad_actor",
                               "%s was sent %d times. Exactly one acting "
                               "principal is accepted."
                               % (CPS_ACTOR_HEADER, len(values)))
        raw = values[0].strip()
        if not ACTOR_RE.match(raw):
            raise ServiceError(
                400, "bad_actor",
                "%s must be 1-64 characters of letters, digits and . _ @ -, "
                "starting with a letter or digit." % CPS_ACTOR_HEADER)
        actor = service.canonical_actor(raw)
        if actor in CPS_RESERVED_ACTORS:
            raise ServiceError(400, "bad_actor",
                               "%r is a name this module writes into its own "
                               "audit trail and cannot be asserted." % actor)
        if session is not None:
            if service.canonical_actor(session["user"]["username"]) == actor:
                return None
            raise ServiceError(
                400, "actor_conflict",
                "This request carries a session for %r and %s %r. Send one "
                "principal: drop the cookie, or drop the header."
                % (session["user"]["username"], CPS_ACTOR_HEADER, actor))

        roles, source = self._cps_roles()
        principal = {
            "id": None, "username": actor, "display_name": raw,
            "roles": roles, "active": True, "created_at": None,
            "auth": CPS_AUTH_VIA, "roles_source": source,
        }
        self._note_cps_principal(conn, principal)
        return principal

    def _cps_roles(self) -> Tuple[List[str], str]:
        """Roles from X-CPS-Roles, or the configured default (analyst).

        Module role names only (analyst, approver, admin), comma or space
        separated. An unknown name is refused rather than dropped: dropping
        it would turn a typo for `approver` into a silent analyst. A header
        that is present but empty is refused for the same reason -- it is not
        the same statement as no header.
        """
        raw = self.headers.get(CPS_ROLES_HEADER)
        if raw is None:
            return list(CPS_EMBEDDED.default_roles), "default"
        names = [n for n in re.split(r"[\s,]+", raw.strip().lower()) if n]
        if not names:
            raise ServiceError(400, "bad_roles",
                               "%s is present but names no role. Omit it for "
                               "the default (%s)."
                               % (CPS_ROLES_HEADER,
                                  ", ".join(CPS_EMBEDDED.default_roles)))
        unknown = sorted(set(names) - set(auth.ROLES))
        if unknown:
            raise ServiceError(400, "unknown_role",
                               "%s names unknown role(s): %s. Known roles are "
                               "%s." % (CPS_ROLES_HEADER, ", ".join(unknown),
                                        ", ".join(auth.ROLES)))
        return sorted(set(names)), "header"

    def _note_cps_principal(self, conn, principal: dict) -> None:
        """One `auth.cps_principal` audit event per principal and role set,
        per process.

        Every event the principal causes already records its name as the
        actor. What those events cannot say is HOW the name was established,
        and a trail that reads the same for "signed in with a password" and
        "asserted by the CPS gateway" overstates what the module verified.
        This is that statement, written the first time it becomes true rather
        than on every request.
        """
        key = (principal["username"], tuple(principal["roles"]))
        if key in CPS_EMBEDDED._seen:
            return
        with _write_lock:
            if key in CPS_EMBEDDED._seen:
                return
            with db.tx(conn):
                repo.record_audit(
                    conn, None, principal["username"], "auth.cps_principal",
                    "user", principal["username"],
                    after={"via": CPS_ACTOR_HEADER,
                           "roles": principal["roles"],
                           "roles_source": principal["roles_source"]},
                    at=utcnow())
            CPS_EMBEDDED._seen.add(key)

    def _cookie(self, name: str) -> Optional[str]:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return urllib.parse.unquote(value)
        return None

    def _check_csrf(self, session: dict) -> None:
        """Double-submit, on top of SameSite=Strict.

        The token is issued at login in a readable cookie; the client echoes it
        in a header. A cross-site page can cause the cookie to be sent but cannot
        read it, so it cannot produce the header.
        """
        import hmac
        presented = (self.headers.get(auth.CSRF_HEADER) or "").strip()
        if not presented:
            raise ServiceError(
                403, "csrf_missing",
                "Mutating requests must echo the CSRF token from the %s cookie "
                "in the %s header." % (auth.CSRF_COOKIE, auth.CSRF_HEADER))
        import hashlib
        digest = hashlib.sha256(presented.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(digest, session["csrf_hash"]):
            raise ServiceError(403, "csrf_invalid",
                               "The CSRF token does not match this session.")

    def queue_cookie(self, name: str, value: str, max_age: Optional[int] = None,
                     http_only: bool = True) -> None:
        """Cookies are collected and written by _send_json.

        No Secure flag: this app is served over http on localhost and a Secure
        cookie would never be sent. That is a property of the deployment, not a
        judgement that it is safe over the network -- behind TLS the flag has to
        go on.
        """
        parts = ["%s=%s" % (name, urllib.parse.quote(value)), "Path=/",
                 "SameSite=Strict"]
        if http_only:
            parts.append("HttpOnly")
        if max_age is not None:
            parts.append("Max-Age=%d" % max_age)
        if not hasattr(self, "_cookies"):
            self._cookies = []
        self._cookies.append("; ".join(parts))

    def drain(self, length: int) -> None:
        """Read and discard an over-long body, so the error is readable.

        Bounded: past DRAIN_LIMIT we stop and let the connection close, because
        reading gigabytes to be polite about a refusal is the refusal not
        working.
        """
        remaining = min(max(length, 0), DRAIN_LIMIT)
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 1 << 16))
            if not chunk:
                return
            remaining -= len(chunk)

    def _conn(self):
        if not hasattr(self, "_db"):
            self._db = db.open_db(self.db_path)
        return self._db

    # -- static -----------------------------------------------------------
    def _serve_static(self, path: str):
        if path in ("/", "") or _is_app_route(path):
            # The React build, or -- when it is missing -- a page that SAYS
            # so. It used to fall through to web/index.html, the single-file
            # build, and that is no longer a subset of the same app: it
            # carries the old tabbed UI and knows nothing about the nine
            # screens, the portfolio or peers. Substituting it silently would
            # hand somebody a different application and let them believe it
            # was this one. web/dist IS committed, so this path is not taken
            # in a normal clone; it is taken when the bundle has been deleted
            # or a build failed, which is exactly when a person needs to be
            # told rather than shown something plausible.
            #
            # _is_app_route is the SPA fallback. The front end uses real paths
            # (/portfolio, /entities/<id>, /runs/<id>) so an evidence citation
            # can be pasted into an email, and a pasted link arrives here as a
            # first request for a path with no file behind it. Serving the
            # shell lets the client router resolve it. Deliberately a closed
            # PREFIX LIST rather than "anything without an extension": a
            # catch-all would answer 200 for every mistyped URL and turn a
            # missing asset into a silent blank page.
            if not os.path.isfile(os.path.join(WEB_ROOT, "dist",
                                                "index.html")):
                return self._send(200, NO_BUNDLE, "text/html; charset=utf-8")
            path = "/dist/index.html"
        # Normalise on the URL side first, then containment-check the real path.
        rel = posixpath.normpath(path).lstrip("/")
        if "\x00" in rel or rel.startswith("..") or os.path.isabs(rel):
            raise ServiceError(403, "forbidden", "Refused.")
        candidate = os.path.realpath(os.path.join(WEB_ROOT, *rel.split("/")))
        if os.path.commonpath([candidate, WEB_ROOT]) != WEB_ROOT:
            raise ServiceError(403, "forbidden",
                               "Refused: that path escapes the web directory.")
        ext = os.path.splitext(candidate)[1].lower()
        if ext not in STATIC_TYPES:
            raise ServiceError(403, "forbidden",
                               "Only %s are served." % ", ".join(sorted(STATIC_TYPES)))
        if not os.path.isfile(candidate):
            raise ServiceError(404, "not_found", "No such file.")
        with open(candidate, "rb") as fh:
            body = fh.read()
        self._send(200, body, STATIC_TYPES[ext])

    # -- responses --------------------------------------------------------
    def _send_json(self, status: int, payload: Any,
                   cookies: Optional[list] = None):
        body = json.dumps(payload, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8",
                   cookies=cookies)

    def _send(self, status: int, body: bytes, content_type: str,
              cookies: Optional[list] = None,
              extra: Optional[Sequence[Tuple[str, str]]] = None):
        # On 413 the body is never drained, so the connection cannot be reused for a
        # keep-alive request: say so rather than leaving the client writing into a
        # socket that is about to close.
        if status in (413, 421):
            self.close_connection = True
        self.send_response(status)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for name, value in extra or ():
            self.send_header(name, value)
        for cookie in cookies or ():
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if body:
            self.wfile.write(body)


def make_server(host: str = "127.0.0.1", port: int = 8765,
                db_path: Optional[str] = None) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"db_path": db_path})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd


def serve(host: str = "127.0.0.1", port: int = 8765,
          db_path: Optional[str] = None) -> None:
    httpd = make_server(host, port, db_path)
    print("Credit rating workbench")
    print("  http://%s:%d/" % (host, port))
    print("  database: %s" % (db_path or db.DEFAULT_PATH))
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("  WARNING: bound to %s, not loopback. This app holds borrower "
              "financials and serves cookies without the Secure flag, so it "
              "is only safe on a loopback interface as it stands." % host)
    print("  Ctrl-C to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
