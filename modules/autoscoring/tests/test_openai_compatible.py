"""OpenAICompatibleClient: Call B (and Call A, coherence) on an OpenAI-compatible
chat endpoint the bank runs, behind its own egress allow-list. OFF as shipped.

What these tests pin, against local servers on port 0 (no network):

* the request: the server's model NAME is the body's `model` and appears
  nowhere else; the LABEL is never in the request; the system prompt is a
  message, the function envelope and the forced tool are there, max_tokens is
  sent; a bearer only when a key is set;
* the label everywhere else: model_id, every LLMResponse, every error text,
  the usage counters and repr carry the label and never the name; a label
  equal to the name is refused;
* egress: only an EXACT host on the list (never a suffix), checked at
  construction and before every call; http only to loopback; no proxy; no
  redirect;
* the inherited behaviour (retry on 429, none on 400, tool-call parsing,
  truncation, an error inside a 200, the JSON-content fallback);
* the whole CPS answers flow on this client, served the fixture's own answers
  through the ONE tool-reply wrapper in tests/helpers.py: the answers equal
  cps_probe.EXPECTED, every citation is quote-verified, the run reports a model
  call under the LABEL, the module's llm_call rows say openai-compatible, and
  no rating is stored;
* the launcher's refusals (python -m api --openai-compatible ...).
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import socket
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from tests.helpers import (ROOT, openai_tool_call_body, scripted_tool_reply_factory,
                           seed_users)
from tests.test_cps_embedded import _request

sys.path.insert(0, os.path.join(ROOT, "fixtures"))

import cps_probe                                         # noqa: E402
from api import auth, db, server                         # noqa: E402
from assessment.llm import (LOOPBACK_HOSTS, OpenAICompatibleClient,  # noqa: E402
                            host_allowed, parse_allowed_hosts)

NAME = "bank-internal-model-name-7q"
LABEL = "local-gpu-a"
SCHEMA = {"type": "object", "required": ["recommended_option"],
          "properties": {"recommended_option": {"type": "string"}}}
ANSWER = {"recommended_option": "B", "rationale": "r", "cited_evidence_ids": []}


class Recorder(BaseHTTPRequestHandler):
    """A stub server: records each request and answers from its server's
    `script` (a list of (status, body, headers); the last entry repeats)."""

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b""
        self.server.seen.append({"path": self.path, "headers": dict(self.headers),
                                 "raw": raw})
        i = min(len(self.server.seen) - 1, len(self.server.script) - 1)
        status, body, headers = self.server.script[i]
        if callable(body):
            body = body(json.loads(raw.decode() or "{}"))
        data = json.dumps(body).encode()
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST

    def log_message(self, *args):
        pass


def serve(script=None):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    httpd.seen, httpd.script = [], script or [(200, openai_tool_call_body(ANSWER), None)]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def close(httpd):
    httpd.shutdown()
    httpd.server_close()


class _Stub(unittest.TestCase):
    def setUp(self):
        self.httpd = serve()
        self.port = self.httpd.server_address[1]
        self.base = "http://127.0.0.1:%d/v1" % self.port

    def tearDown(self):
        close(self.httpd)

    def client(self, **kw):
        kw.setdefault("base_url", self.base)
        kw.setdefault("model", NAME)
        kw.setdefault("label", LABEL)
        c = OpenAICompatibleClient(**kw)
        c.BACKOFF_SECONDS = (0.0, 0.0, 0.0)
        return c

    def call(self, client=None):
        return (client or self.client()).complete_json(
            "SYSTEM TEXT", "Parameter: Operating margin (SME_OP_MARGIN)",
            SCHEMA, "hash-1", "v1")

    def script(self, *entries):
        self.httpd.script = list(entries)


class TheRequest(_Stub):
    def test_the_model_name_is_the_body_model_and_the_label_is_never_sent(self):
        resp = self.call()
        self.assertTrue(resp.ok, resp.error)
        self.assertEqual(len(self.httpd.seen), 1)
        seen = self.httpd.seen[0]
        self.assertEqual(seen["path"], "/v1/chat/completions")
        body = json.loads(seen["raw"].decode())
        self.assertEqual(body["model"], NAME)
        self.assertNotIn(LABEL, seen["raw"].decode())
        self.assertNotIn(LABEL, json.dumps(seen["headers"]))

    def test_the_system_prompt_envelope_forced_tool_and_max_tokens(self):
        self.call(self.client(max_tokens=1234))
        body = json.loads(self.httpd.seen[0]["raw"].decode())
        self.assertEqual(body["messages"][0], {"role": "system", "content": "SYSTEM TEXT"})
        self.assertEqual(body["messages"][1]["role"], "user")
        self.assertEqual(body["tools"][0]["type"], "function")
        self.assertEqual(body["tools"][0]["function"]["name"], "submit_assessment")
        self.assertEqual(body["tools"][0]["function"]["parameters"], SCHEMA)
        self.assertEqual(body["tool_choice"], {"type": "function",
                                               "function": {"name": "submit_assessment"}})
        self.assertEqual(body["max_tokens"], 1234)
        self.assertNotIn("system", body)

    def test_no_authorization_without_a_key(self):
        self.call()
        headers = {k.lower(): v for k, v in self.httpd.seen[0]["headers"].items()}
        self.assertNotIn("authorization", headers)
        self.assertNotIn("x-api-key", headers)

    def test_a_bearer_with_a_key(self):
        self.call(self.client(api_key="k-123"))
        headers = {k.lower(): v for k, v in self.httpd.seen[0]["headers"].items()}
        self.assertEqual(headers["authorization"], "Bearer k-123")


class TheLabelEverywhereElse(_Stub):
    def test_model_id_and_every_response_carry_the_label(self):
        c = self.client()
        self.assertEqual(c.model_id, LABEL)
        self.assertTrue(c.calls_a_model)
        self.assertEqual(self.call(c).model_id, LABEL)

    def test_error_texts_carry_the_label_and_never_the_name(self):
        c = self.client()
        cases = [
            (400, {"error": {"message": "model %s does not exist" % NAME}}),
            (200, {"error": {"message": "upstream %s overloaded" % NAME}}),
            (200, {"choices": [{"finish_reason": "stop", "message": {"content": "prose"}}]}),
            (200, {"choices": []}),
        ]
        for status, body in cases:
            self.script((status, body, None))
            self.httpd.seen.clear()
            resp = self.call(c)
            self.assertFalse(resp.ok, body)
            self.assertNotIn(NAME, resp.error, resp.error)
            self.assertEqual(resp.model_id, LABEL)
        self.script((200, {"choices": [{"finish_reason": "stop",
                                        "message": {"content": "prose"}}]}, None))
        self.assertIn(LABEL, self.call(c).error)

    def test_the_name_is_in_no_repr(self):
        c = self.client()
        self.call(c)
        self.assertNotIn(NAME, repr(c))
        self.assertIn(LABEL, repr(c))

    def test_the_raw_body_never_carries_the_name(self):
        # The raw body is stored (llm_call.response_raw); a server echoes its
        # model name in "model" and may name it in an error.
        c = self.client()
        cut = openai_tool_call_body(ANSWER, finish_reason="length")
        cut["model"] = NAME
        cases = [cut,
                 {"model": NAME, "choices": [{"finish_reason": "stop",
                                              "message": {"content": "prose"}}]},
                 {"error": {"message": "model %s is overloaded" % NAME}},
                 {"model": NAME, "choices": []}]
        for body in cases:
            self.script((200, body, None))
            resp = self.call(c)
            self.assertFalse(resp.ok, body)
            self.assertTrue(resp.raw, body)     # the body was kept, scrubbed
            self.assertNotIn(NAME, resp.raw, resp.raw)
            self.assertNotIn(NAME, resp.error)
        ok_body = openai_tool_call_body(ANSWER)
        ok_body["model"] = NAME
        self.script((200, ok_body, None))
        resp = self.call(c)
        self.assertTrue(resp.ok, resp.error)
        self.assertNotIn(NAME, resp.raw or "")

    def test_a_common_name_is_scrubbed_as_a_token_and_never_from_the_models_words(self):
        # u5c-module-3: a served name such as "default" is a common word.
        c = self.client(model="default", label="local-gpu")
        self.script((200, {"model": "default", "choices": [{"finish_reason": "stop",
                     "message": {"content": "the default option applies"}}]}, None))
        resp = self.call(c)
        self.assertEqual(resp.error, "local-gpu returned no tool call and no JSON "
                                     "content. The model behind it must support "
                                     "tool calling.")
        self.assertIn("the default option applies", resp.raw)
        self.assertNotIn('"model": "default"', resp.raw)
        answer = dict(ANSWER, rationale="the default covenant applies")
        self.script((200, openai_tool_call_body(answer), None))
        resp = self.call(c)
        self.assertTrue(resp.ok, resp.error)
        self.assertIn("the default covenant applies", resp.raw)
        self.assertEqual(resp.payload["rationale"], "the default covenant applies")

    def test_a_one_letter_name_never_rewrites_other_words(self):
        c = self.client(model="m", label="local-gpu-a")
        c.ENDPOINT = "http://127.0.0.1:1/v1/chat/completions"   # nothing listens
        resp = self.call(c)
        self.assertFalse(resp.ok)
        self.assertIn("(after %d attempts)" % c.MAX_ATTEMPTS, resp.error)

    def test_a_label_containing_the_name_or_contained_in_it_is_refused(self):
        for label, model in (("local-default-gpu", "default"), ("gpu", "big-gpu-model")):
            with self.assertRaises(ValueError, msg=(label, model)):
                self.client(label=label, model=model)

    def test_a_reserved_label_is_refused(self):
        # u5c-module-4: "none" would make the module write no llm_call row.
        for label in ("none", "unknown", "scripted", "scripted-fixture"):
            with self.assertRaises(ValueError, msg=label) as cm:
                self.client(label=label)
            self.assertIn("reserves", str(cm.exception))

    def test_the_index_rows_name_the_provider(self):
        from api import index_service
        self.assertEqual(index_service._provider(self.client()), "openai-compatible")

    def test_a_label_equal_to_the_name_is_refused(self):
        with self.assertRaises(ValueError):
            self.client(label="same-name", model="Same-Name")

    def test_blank_settings_and_a_bad_label_are_refused_without_the_key(self):
        for kw in ({"base_url": ""}, {"model": ""}, {"label": ""}, {"label": "Has Space"},
                   {"label": "UPPER"}):
            with self.assertRaises(ValueError) as cm:
                self.client(api_key="never-echoed-key", **kw)
            self.assertNotIn("never-echoed-key", str(cm.exception))


class Egress(_Stub):
    def test_an_unlisted_host_is_refused_at_construction(self):
        with self.assertRaises(ValueError) as cm:
            self.client(base_url="https://llm.vendor.example/v1")
        self.assertIn("is not on AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS", str(cm.exception))

    def test_a_suffix_host_is_never_a_match(self):
        with self.assertRaises(ValueError):
            self.client(base_url="https://127.0.0.1.evil.example/v1")
        with self.assertRaises(ValueError):
            self.client(base_url="https://evil-llm.bank.internal/v1",
                        allowed_hosts=("llm.bank.internal",))
        self.assertFalse(host_allowed("127.0.0.1.evil.example", LOOPBACK_HOSTS))
        self.assertFalse(host_allowed("x.llm.bank.internal", ("llm.bank.internal",)))

    def test_plain_http_to_a_non_loopback_host_is_refused(self):
        with self.assertRaises(ValueError) as cm:
            self.client(base_url="http://llm.bank.internal/v1",
                        allowed_hosts=("llm.bank.internal",))
        self.assertIn("Plain http", str(cm.exception))
        c = self.client(base_url="https://llm.bank.internal/v1",
                        allowed_hosts=("llm.bank.internal",))
        self.assertEqual(c.ENDPOINT, "https://llm.bank.internal/v1/chat/completions")

    def test_loopback_spellings_are_accepted(self):
        self.client(base_url="http://LOCALHOST:%d/v1" % self.port)
        self.client(base_url="http://[::1]:%d/v1" % self.port)
        self.assertEqual(parse_allowed_hosts(""), LOOPBACK_HOSTS)
        self.assertEqual(parse_allowed_hosts(" A.Example , [::1] "), ("a.example", "::1"))

    def test_userinfo_query_fragment_and_scheme_are_refused(self):
        for url in ("http://u:p@127.0.0.1/v1", "http://127.0.0.1/v1?x=1",
                    "http://127.0.0.1/v1#f", "ftp://127.0.0.1/v1"):
            with self.assertRaises(ValueError, msg=url):
                self.client(base_url=url)

    def test_an_unreadable_ca_bundle_is_refused(self):
        with self.assertRaises(ValueError):
            self.client(ca_bundle="/nonexistent/ca.pem")
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as fh:
            fh.write("not a certificate")
        try:
            with self.assertRaises(ValueError):
                self.client(ca_bundle=fh.name)
        finally:
            os.unlink(fh.name)

    def test_a_valid_ca_bundle_is_the_context_the_https_handler_uses(self):
        bundle = next((p for p in ("/etc/ssl/certs/ca-certificates.crt",
                                   "/etc/pki/tls/certs/ca-bundle.crt",
                                   "/etc/ssl/cert.pem") if os.path.isfile(p)), None)
        if bundle is None:
            self.skipTest("no system CA bundle on this host to stand in for the bank's")
        c = self.client(base_url="https://llm.bank.internal/v1",
                        allowed_hosts=("llm.bank.internal",), ca_bundle=bundle)
        seen = {}
        real = urllib.request.build_opener

        def spy(*handlers):
            seen["handlers"] = handlers
            raise urllib.error.URLError("stopped by the test before any connection")
        with mock.patch.object(urllib.request, "build_opener", spy):
            resp = self.call(c)
        self.assertIs(urllib.request.build_opener, real)
        self.assertFalse(resp.ok)
        https = [h for h in seen["handlers"] if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1, seen["handlers"])
        self.assertIs(https[0]._context, c._ssl)
        self.assertIsNotNone(c._ssl)
        self.assertTrue(any(isinstance(h, urllib.request.ProxyHandler) and h.proxies == {}
                            for h in seen["handlers"]))

    def test_an_endpoint_moved_after_construction_is_refused_before_any_byte(self):
        # The moved endpoint is REACHABLE (a live server on 127.0.0.1, loopback
        # for the http rule) and only off the list, so a client that sent
        # first and refused after would show up in other.seen (u5c-module-6).
        c = self.client(base_url="http://localhost:%d/v1" % self.port,
                        allowed_hosts=("localhost",))
        other = serve()
        try:
            c.ENDPOINT = "http://127.0.0.1:%d/v1/chat/completions" % other.server_address[1]
            resp = self.call(c)
            self.assertFalse(resp.ok)
            self.assertEqual(resp.error, "EGRESS_REFUSED: 127.0.0.1 is not on "
                                         "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS")
            self.assertEqual(resp.model_id, LABEL)
            self.assertEqual(other.seen, [])
            self.assertEqual(c.usage["retries"], 0)
            c.ENDPOINT = "https://llm.vendor.example/v1/chat/completions"
            resp = self.call(c)
            self.assertEqual(resp.error, "EGRESS_REFUSED: llm.vendor.example is not on "
                                         "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS")
            self.assertEqual(other.seen, [])
            self.assertEqual(self.httpd.seen, [])
        finally:
            close(other)

    def test_a_redirect_is_refused_and_never_followed(self):
        target = serve()
        try:
            loc = "http://127.0.0.1:%d/v1/chat/completions" % target.server_address[1]
            self.script((302, {}, {"Location": loc}))
            resp = self.call()
            self.assertFalse(resp.ok)
            self.assertIn("HTTP 302: redirect refused", resp.error)
            self.assertEqual(target.seen, [])
            self.assertEqual(len(self.httpd.seen), 1)   # not retried
        finally:
            close(target)

    def test_the_proxy_environment_is_never_used(self):
        proxy = serve()
        try:
            purl = "http://127.0.0.1:%d" % proxy.server_address[1]
            env = {"HTTP_PROXY": purl, "HTTPS_PROXY": purl, "http_proxy": purl,
                   "https_proxy": purl, "NO_PROXY": "", "no_proxy": ""}
            with mock.patch.dict(os.environ, env):
                urllib.request.install_opener(None)   # a fresh global opener reads this env
                resp = self.call()
            urllib.request.install_opener(None)
            self.assertTrue(resp.ok, resp.error)
            self.assertEqual(proxy.seen, [])
            self.assertEqual(len(self.httpd.seen), 1)
        finally:
            close(proxy)


class Inherited(_Stub):
    def test_429_is_retried_then_answered(self):
        self.script((429, {"error": {"message": "slow down"}}, None),
                    (200, openai_tool_call_body(ANSWER), None))
        resp = self.call()
        self.assertTrue(resp.ok, resp.error)
        self.assertEqual(len(self.httpd.seen), 2)

    def test_400_is_not_retried(self):
        self.script((400, {"error": {"message": "bad"}}, None))
        resp = self.call()
        self.assertFalse(resp.ok)
        self.assertIn("HTTP 400", resp.error)
        self.assertEqual(len(self.httpd.seen), 1)

    def test_the_tool_call_arguments_are_parsed(self):
        resp = self.call()
        self.assertEqual(resp.payload, ANSWER)

    def test_truncation_is_reported(self):
        self.script((200, openai_tool_call_body(ANSWER, finish_reason="length"), None))
        resp = self.call()
        self.assertFalse(resp.ok)
        self.assertIn("cut off", resp.error)

    def test_an_error_inside_a_200(self):
        self.script((200, {"error": {"message": "overloaded"}}, None))
        self.assertIn("the gateway refused: overloaded", self.call().error)

    def test_the_json_content_fallback(self):
        self.script((200, {"choices": [{"finish_reason": "stop", "message": {
            "content": "```json\n" + json.dumps(ANSWER) + "\n```"}}]}, None))
        resp = self.call()
        self.assertTrue(resp.ok, resp.error)
        self.assertEqual(resp.payload, ANSWER)

    def test_usage_counts_the_openai_names(self):
        body = openai_tool_call_body(ANSWER)
        body["usage"] = {"prompt_tokens": 11, "completion_tokens": 7}
        self.script((200, body, None))
        c = self.client()
        self.call(c)
        self.assertEqual((c.usage["calls"], c.usage["input_tokens"], c.usage["output_tokens"]),
                         (1, 11, 7))


def _tool_args(arguments):
    """A tool-call reply whose `arguments` is exactly `arguments` (any type)."""
    return {"choices": [{"finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": None, "tool_calls": [{
            "id": "c1", "type": "function",
            "function": {"name": "submit_assessment", "arguments": arguments}}]}}]}


class MalformedReplies(_Stub):
    """A shape the bank's server may send fails ONE parameter with an error,
    never the whole case with an exception (u5c-module-2)."""

    def test_arguments_already_an_object_are_the_payload(self):
        self.script((200, _tool_args(ANSWER), None))
        resp = self.call()
        self.assertTrue(resp.ok, resp.error)
        self.assertEqual(resp.payload, ANSWER)
        self.assertIsInstance(resp.payload, dict)

    def test_each_malformed_shape_is_an_exact_error(self):
        no_object = "malformed reply: the tool call arguments are not an object"
        cases = [
            (_tool_args("[1,2]"), no_object),
            ({"choices": [{"finish_reason": "stop", "message": {"content": "[1,2]"}}]},
             LABEL + " returned no tool call and no JSON content. The model behind "
                     "it must support tool calling."),
            ([1, 2], "malformed reply: the body is not a JSON object"),
            ({"choices": ["x"]}, "malformed reply: AttributeError"),
        ]
        for body, error in cases:
            self.script((200, body, None))
            resp = self.call()
            self.assertFalse(resp.ok, body)
            self.assertEqual(resp.error, error, body)

    def test_content_as_a_list_of_parts_is_no_tool_call(self):
        self.script((200, {"choices": [{"finish_reason": "stop", "message": {
            "content": [{"type": "text", "text": json.dumps(ANSWER)}]}}]}, None))
        resp = self.call()
        self.assertFalse(resp.ok)
        self.assertEqual(resp.error, LABEL + " returned no tool call and no JSON "
                                             "content. The model behind it must "
                                             "support tool calling.")

    def test_a_non_numeric_port_is_refused_at_construction(self):
        with self.assertRaises(ValueError) as cm:
            self.client(base_url="http://127.0.0.1:abc/v1")
        self.assertEqual(str(cm.exception), "The base URL is not a URL.")


HEADERS = {"X-Actor": "cps-risk-service"}
MAPPED = ["COMPETITIVE_POSITION", "CUSTOMER_CONCENTRATION", "GOVERNANCE",
          "MANAGEMENT_EXPERIENCE"]


def package():
    return {"cps_reference": "HLX-PROBE-OAI", "entity_ref": "CP-PROBE",
            "model_code": "CORP_V1", "borrower_name": "Probe Chemicals Ltd",
            "industry": "CHEMICALS", "assessment_date": "2026-08-27",
            "requested_by": "risk.analyst", "parameters": MAPPED,
            "documents": [{"cps_document_id": "501", "doc_type": "annual_report",
                           "filename": "probe-annual-report-fy2025.txt",
                           "pages": [{"page_no": 1, "text": cps_probe.PROBE_TEXT}]}]}


class TheCpsAnswersFlow(unittest.TestCase):
    """POST /api/cps/answers on this client, the local model played by the
    fixture's own GroundedScriptedClient through tests/helpers.py's wrapper."""

    @classmethod
    def setUpClass(cls):
        cls.model = serve([(200, scripted_tool_reply_factory(), None)])
        cls.db_path = os.path.join(ROOT, "var", "test_openai_compatible_cps.db")
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        seed_users(conn)
        conn.close()
        auth.reset_throttle()
        server.set_cps_embedded()
        cls.client = OpenAICompatibleClient(
            base_url="http://127.0.0.1:%d/v1" % cls.model.server_address[1],
            model=NAME, label=LABEL)
        server.set_assessment_client(cls.client)
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        status, cls.out = _request(cls.port, "POST", "/api/cps/answers", package(), HEADERS)
        assert status == 200, cls.out
        cls.case_id = cls.out["case_id"]
        cls.answers = {a["parameter_code"]: a for a in cls.out["answers"]}

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.clear_cps_embedded()
        server.set_assessment_client(None)
        close(cls.model)

    def rows(self, sql, args=()):
        conn = db.open_db(self.db_path)
        try:
            return db.rows(conn, sql, args)
        finally:
            conn.close()

    def test_the_answers_are_the_fixture_expectations(self):
        self.assertEqual(sorted(self.answers), MAPPED)
        for code in MAPPED:
            state, option, verified = cps_probe.EXPECTED[code]
            answer = self.answers[code]
            self.assertEqual(answer["state"], state, (code, answer))
            self.assertEqual(answer["option_code"], option, code)
            self.assertEqual(len([c for c in answer["citations"] if c["quote_verified"]]),
                             verified, code)

    def test_every_citation_is_quote_verified(self):
        for answer in self.answers.values():
            for c in answer["citations"]:
                self.assertTrue(c["quote_verified"], c)

    def test_a_model_was_called_under_the_label(self):
        self.assertIs(self.out["model_called"], True)
        self.assertIs(self.out["client_calls_a_model"], True)
        self.assertEqual(self.out["assessment_client"], LABEL)
        self.assertNotIn(NAME, json.dumps(self.out))
        self.assertTrue(self.model.seen)
        for s in self.model.seen:
            self.assertEqual(json.loads(s["raw"].decode())["model"], NAME)

    def test_the_llm_call_rows_name_the_provider_and_the_label(self):
        rows = self.rows("SELECT provider, model_id FROM llm_call WHERE case_id = ?",
                         (self.case_id,))
        self.assertTrue(rows)
        self.assertEqual({r["provider"] for r in rows}, {"openai-compatible"})
        self.assertEqual({r["model_id"] for r in rows}, {LABEL})

    def test_answers_only_no_rating_is_stored(self):
        self.assertEqual(self.rows("SELECT id FROM rating_result WHERE case_id = ?",
                                   (self.case_id,)), [])
        flat = json.dumps(self.out).lower()
        for key in ('"rating"', '"grade"', '"final_grade"', '"base_grade"', '"pd"'):
            self.assertNotIn(key, flat)


class TheLauncher(unittest.TestCase):
    def run_main(self, args, env):
        e = {k: v for k, v in os.environ.items() if not k.startswith("AUTOSCORING_LLM")}
        e.update(env)
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run([sys.executable, "-m", "api", "--db", os.path.join(d, "w.db"),
                                "--port", "0"] + args, cwd=ROOT, env=e,
                               capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr

    def test_beside_the_fixture_it_is_refused(self):
        rc, out = self.run_main(["--openai-compatible", "--fixture-llm"],
                                {"AUTOSCORING_LLM_BASE_URL": "http://127.0.0.1:9/v1"})
        self.assertEqual(rc, 2, out)
        self.assertIn("--openai-compatible and --fixture-llm all wire the assessment client", out)

    def test_no_base_url(self):
        rc, out = self.run_main(["--openai-compatible"], {"AUTOSCORING_LLM_MODEL": NAME,
                                                          "AUTOSCORING_LLM_MODEL_LABEL": LABEL})
        self.assertEqual(rc, 1, out)
        self.assertIn("needs a base URL (AUTOSCORING_LLM_BASE_URL)", out)

    def test_an_unlisted_host(self):
        rc, out = self.run_main(["--openai-compatible"], {
            "AUTOSCORING_LLM_BASE_URL": "https://llm.vendor.example/v1",
            "AUTOSCORING_LLM_MODEL": NAME, "AUTOSCORING_LLM_MODEL_LABEL": LABEL,
            "AUTOSCORING_LLM_API_KEY": "never-printed-key"})
        self.assertEqual(rc, 1, out)
        self.assertIn("llm.vendor.example is not on AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS", out)
        self.assertNotIn("never-printed-key", out)

    def test_a_timeout_that_is_not_a_positive_whole_number_is_refused(self):
        for bad in ("0", "-5", "ten"):
            rc, out = self.run_main(["--openai-compatible"], {
                "AUTOSCORING_LLM_BASE_URL": "http://127.0.0.1:9/v1",
                "AUTOSCORING_LLM_MODEL": NAME, "AUTOSCORING_LLM_MODEL_LABEL": LABEL,
                "AUTOSCORING_LLM_TIMEOUT_SECONDS": bad})
            self.assertEqual(rc, 1, (bad, out))
            self.assertIn("AUTOSCORING_LLM_TIMEOUT_SECONDS must be a positive whole number", out)

    def test_it_wires_both_clients_and_prints_only_the_label_and_host(self):
        # u5c-module-7: a vendor key exported for another tool must not make
        # the banner say the assessment client is none.
        for extra in ({}, {"ANTHROPIC_API_KEY": "x"}, {"OPENROUTER_API_KEY": "x"}):
            with self.subTest(extra=sorted(extra)):
                self._boot_on_the_adapter(extra)

    def _boot_on_the_adapter(self, extra):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        e = {k: v for k, v in os.environ.items() if not k.startswith("AUTOSCORING_LLM")
             and k not in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY")}
        e.update(extra)
        e.update({"AUTOSCORING_LLM_BASE_URL": "http://127.0.0.1:9/v1",
                  "AUTOSCORING_LLM_MODEL": NAME, "AUTOSCORING_LLM_MODEL_LABEL": LABEL,
                  "AUTOSCORING_LLM_API_KEY": "never-printed-key", "PYTHONUNBUFFERED": "1"})
        with tempfile.TemporaryDirectory() as d:
            log = open(os.path.join(d, "out.log"), "w+")
            p = subprocess.Popen([sys.executable, "-m", "api", "--db", os.path.join(d, "w.db"),
                                  "--port", str(port), "--cps-embedded", "--openai-compatible"],
                                 cwd=ROOT, env=e, stdout=log, stderr=subprocess.STDOUT)
            try:
                health = None
                for _ in range(150):
                    try:
                        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                                "http://127.0.0.1:%d/api/health" % port, timeout=2) as r:
                            health = json.loads(r.read().decode())
                        break
                    except (OSError, ValueError):
                        if p.poll() is not None:
                            break
                        time.sleep(0.2)
            finally:
                p.terminate()
                p.wait(timeout=20)
            log.seek(0)
            out = log.read()
            log.close()
        self.assertIsNotNone(health, out)
        emb = health.get("cps_embedded") or {}
        self.assertEqual(emb.get("assessment_client"), LABEL, health)
        self.assertEqual(emb.get("adjudication_client"), LABEL, health)
        self.assertIn("assessment:      OPENAI-COMPATIBLE (%s) at 127.0.0.1" % LABEL, out)
        self.assertIn("coherence:       OPENAI-COMPATIBLE (%s) at 127.0.0.1" % LABEL, out)
        self.assertNotIn("assessment:      none", out)
        for secret in (NAME, "never-printed-key"):
            self.assertNotIn(secret, out)
            self.assertNotIn(secret, json.dumps(health))

    def test_no_label(self):
        rc, out = self.run_main(["--openai-compatible"], {
            "AUTOSCORING_LLM_BASE_URL": "http://127.0.0.1:9/v1", "AUTOSCORING_LLM_MODEL": NAME})
        self.assertEqual(rc, 1, out)
        self.assertIn("needs a label (AUTOSCORING_LLM_MODEL_LABEL)", out)


if __name__ == "__main__":
    unittest.main()
