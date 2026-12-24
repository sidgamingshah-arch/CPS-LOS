import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
FIXTURES = os.path.join(ROOT, "fixtures")
if FIXTURES not in sys.path:
    sys.path.insert(0, FIXTURES)

from config.loader import freeze, load_and_freeze          # noqa: E402
from financials.accounts import ACCOUNTS                    # noqa: E402
from rating_engine.models import ParameterAnswer, ParamState  # noqa: E402

MODEL_PATH = os.path.join(ROOT, "config", "models", "corp_v1.json")


def raw_config():
    with open(MODEL_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def corp_config():
    return load_and_freeze(MODEL_PATH, set(ACCOUNTS))


def answered(**codes):
    """answered(TOL_TNW='B', ...) -> {code: ParameterAnswer}"""
    return {code: ParameterAnswer(ParamState.ANSWERED, opt)
            for code, opt in codes.items()}


def all_answered(config, option="A"):
    return {p.parameter_code: ParameterAnswer(ParamState.ANSWERED, option)
            for _, p in config.all_parameters}


def tiny_config(**overrides):
    """A two-parameter, one-silo config for isolating engine behaviour."""
    raw = {
        "model_code": "TINY", "version": 1,
        "rating_scale": {"grades": [
            {"grade": "A", "min_score": 80, "pd": 0.001},
            {"grade": "B", "min_score": 50, "pd": 0.01},
            {"grade": "C", "min_score": 25, "pd": 0.10},
            {"grade": "D", "min_score": 0, "pd": 1.0}]},
        "aggregation": {"financial_weight": 0.5, "non_financial_weight": 0.5},
        "silos": [
            {"code": "F", "name": "F", "group": "financial", "weight": 1.0,
             "parameters": [
                 {"parameter_code": "F1", "weight": 0.5, "answer_options": [
                     {"code": "A", "description": "", "score": 100},
                     {"code": "B", "description": "", "score": 50},
                     {"code": "C", "description": "", "score": 0}]},
                 {"parameter_code": "F2", "weight": 0.5, "answer_options": [
                     {"code": "A", "description": "", "score": 100},
                     {"code": "B", "description": "", "score": 50},
                     {"code": "C", "description": "", "score": 0}]}]},
            {"code": "N", "name": "N", "group": "non_financial", "weight": 1.0,
             "parameters": [
                 {"parameter_code": "N1", "weight": 1.0, "answer_options": [
                     {"code": "A", "description": "", "score": 100},
                     {"code": "B", "description": "", "score": 50},
                     {"code": "C", "description": "", "score": 0}]}]}],
        "rule_pipeline": [],
        "override_policy": {"max_notches_up": 1, "max_notches_down": 2,
                            "reason_codes": ["POLICY"]},
    }
    raw.update(overrides)
    return freeze(raw)


# ── authenticated HTTP, for the API tests ────────────────────────────────────
# Auth is mandatory, so a test that talks to the server has to hold a session.
# One helper rather than four copies: the login dance is uninteresting and
# getting it subtly different in each file is how a test ends up asserting
# against the wrong role.
import json as _json                                            # noqa: E402
import urllib.error as _urlerror                                # noqa: E402
import urllib.request as _urlrequest                            # noqa: E402

TEST_PASSWORD = "test-password-not-a-secret"

# username -> roles. `analyst` is the default actor; `approver` exists so the
# four-eyes rule has a second person, and `admin` for user management.
TEST_USERS = {
    "analyst.a": ["analyst"],
    "analyst.b": ["analyst"],
    "head.b": ["analyst", "approver"],
    "head.c": ["analyst", "approver"],
    "admin.a": ["admin"],
}


def seed_users(conn):
    """Create the standard test accounts. Idempotent."""
    from api import auth
    for username, roles in TEST_USERS.items():
        if auth.by_username(conn, username) is None:
            auth.create_user(conn, username, TEST_PASSWORD, roles,
                             created_by="tests")


class ApiClient:
    """A logged-in HTTP client. Holds the session and CSRF tokens."""

    def __init__(self, port: int, username: str = "analyst.a"):
        self.port = port
        self.username = username
        self.session = None
        self.csrf = None
        if username:
            self.login(username)

    def login(self, username: str, password: str = TEST_PASSWORD):
        status, body, cookies = self._raw(
            "POST", "/api/auth/login",
            {"username": username, "password": password}, use_session=False)
        if status != 200:
            raise AssertionError("login as %s failed: %s %s"
                                 % (username, status, body))
        from api import auth
        self.session = cookies.get(auth.SESSION_COOKIE)
        self.csrf = cookies.get(auth.CSRF_COOKIE)
        self.username = username
        return body

    def call(self, method, path, body=None, headers=None, csrf=True):
        status, payload, _ = self._raw(method, path, body, headers=headers,
                                       csrf=csrf)
        return status, payload

    def _raw(self, method, path, body=None, headers=None, use_session=True,
             csrf=True):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        data = None if body is None else _json.dumps(body).encode()
        req = _urlrequest.Request(url, data=data, method=method)
        if data:
            req.add_header("Content-Type", "application/json")
        if use_session and self.session:
            from api import auth
            cookie = "%s=%s" % (auth.SESSION_COOKIE, self.session)
            if self.csrf:
                cookie += "; %s=%s" % (auth.CSRF_COOKIE, self.csrf)
            req.add_header("Cookie", cookie)
            if csrf and self.csrf:
                req.add_header(auth.CSRF_HEADER, self.csrf)
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with _urlrequest.urlopen(req, timeout=15) as response:
                raw = response.read().decode()
                cookies = _parse_set_cookie(response.headers.get_all("Set-Cookie"))
                try:
                    return response.status, _json.loads(raw), cookies
                except _json.JSONDecodeError:
                    return response.status, {"raw": raw}, cookies
        except _urlerror.HTTPError as exc:
            raw = exc.read().decode()
            cookies = _parse_set_cookie(exc.headers.get_all("Set-Cookie"))
            try:
                return exc.code, _json.loads(raw), cookies
            except _json.JSONDecodeError:
                return exc.code, {"raw": raw}, cookies


    # -- non-JSON bodies -----------------------------------------------
    # The workbook routes take a file as the whole request body and return one
    # as a binary response, so the JSON path above cannot carry either.
    def upload(self, path, data: bytes,
               content_type="application/vnd.openxmlformats-officedocument."
                            "spreadsheetml.sheet", csrf=True):
        """POST raw bytes. Returns (status, parsed JSON)."""
        status, payload, _ = self._raw_bytes("POST", path, data, content_type,
                                             csrf=csrf)
        return status, payload

    def get_bytes(self, path):
        """GET a binary body. Returns (status, bytes, headers)."""
        return self._raw_bytes("GET", path, None, None, want_bytes=True)

    def _raw_bytes(self, method, path, data, content_type, csrf=True,
                   want_bytes=False):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        req = _urlrequest.Request(url, data=data, method=method)
        if content_type:
            req.add_header("Content-Type", content_type)
        if self.session:
            from api import auth
            cookie = "%s=%s" % (auth.SESSION_COOKIE, self.session)
            if self.csrf:
                cookie += "; %s=%s" % (auth.CSRF_COOKIE, self.csrf)
            req.add_header("Cookie", cookie)
            if csrf and self.csrf:
                req.add_header(auth.CSRF_HEADER, self.csrf)
        try:
            with _urlrequest.urlopen(req, timeout=30) as response:
                raw = response.read()
                if want_bytes:
                    return response.status, raw, dict(response.headers)
                return response.status, _json.loads(raw.decode()), {}
        except _urlerror.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, _json.loads(raw.decode()), dict(exc.headers)
            except (_json.JSONDecodeError, UnicodeDecodeError):
                return exc.code, raw, dict(exc.headers)


def _parse_set_cookie(header_values):
    out = {}
    for value in header_values or ():
        pair = value.split(";")[0]
        name, _, cookie_value = pair.partition("=")
        out[name.strip()] = urllib_unquote(cookie_value.strip())
    return out


def urllib_unquote(value):
    import urllib.parse
    return urllib.parse.unquote(value)


# ── the ONE scripted tool-reply wrapper (U5 lane c) ──────────────────────────
# The module's own GroundedScriptedClient, built exactly as the fixture wiring
# builds it (api/__main__.py), answering an OpenAI-compatible chat request in
# the tool-call shape. tests/test_openai_compatible.py serves it from a local
# stub, and scripts/perf_llm_responder.py's `autoscoring` profile imports it
# from here (lazily, in its own process). Nothing in the module imports from
# scripts/.

def openai_tool_call_body(arguments, finish_reason="tool_calls"):
    """An OpenAI chat-completions reply carrying `arguments` as the JSON STRING
    of a submit_assessment tool call."""
    return {"choices": [{
        "index": 0, "finish_reason": finish_reason,
        "message": {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_1", "type": "function",
            "function": {"name": "submit_assessment",
                         "arguments": _json.dumps(arguments)}}]}}]}


NO_SCRIPTED_ANSWER = "The scripted fixture holds no answer for this request."


def scripted_tool_reply_factory():
    """reply(request_body) -> a reply body, from GroundedScriptedClient over the
    request's system and user messages and tools[0].function.parameters. A code
    the fixture cannot answer gets prose with no tool call, so the client
    reports its usual "no tool call" error."""
    import threading
    import acme_case
    from assessment import GroundedScriptedClient
    client = GroundedScriptedClient(acme_case.MODEL_RESPONSES,
                                    model_id="scripted-fixture")
    lock = threading.Lock()

    def reply(body):
        system, user = "", ""
        for m in (body or {}).get("messages") or ():
            if isinstance(m, dict) and isinstance(m.get("content"), str):
                if m.get("role") == "system":
                    system += m["content"]
                elif m.get("role") == "user":
                    user += m["content"]
        tools = (body or {}).get("tools") or [{}]
        schema = ((tools[0] or {}).get("function") or {}).get("parameters") or {}
        with lock:
            resp = client.complete_json(system, user, schema, "scripted",
                                        "scripted")
        if resp.payload is None:
            return {"choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant",
                                             "content": NO_SCRIPTED_ANSWER}}]}
        return openai_tool_call_body(resp.payload)

    return reply
