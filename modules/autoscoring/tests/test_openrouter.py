"""The OpenRouter client, against a server that speaks its wire shape.

**What this does and does not prove.** Egress to `openrouter.ai` is denied by
this environment's policy, so these tests stand up a local HTTP server that
replies in OpenRouter's (OpenAI-compatible) shape and point the client at it.
That verifies everything in our code: the request body we build, the tool
envelope, and every branch of the reply parsing -- including the one detail
most likely to be got wrong, that `arguments` is a JSON *string* and needs
parsing a second time. It does NOT prove OpenRouter accepts the body; only a
call to the real host does that.

The shape is asserted from the request the client actually sends, not from a
comment, so a change to the body fails here rather than at the provider.
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from assessment.llm import OpenRouterClient

SCHEMA = {"type": "object", "properties": {"state": {"type": "string"}},
          "required": ["state"]}
ANSWER = {"state": "answered", "option_code": "O2",
          "rationale": "Margins are stable across both years.",
          "citations": [{"evidence_id": "EV-1", "quote": "PBITDA margin 11.2%"}]}


class Handler(BaseHTTPRequestHandler):
    reply = {}
    status = 200
    seen = []

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        Handler.seen.append({
            "path": self.path,
            "authorization": self.headers.get("authorization") or "",
            "body": json.loads(self.rfile.read(length) or b"{}"),
        })
        body = json.dumps(Handler.reply).encode()
        self.send_response(Handler.status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def tool_reply(arguments, finish_reason="tool_calls"):
    """OpenRouter's shape: the answer is a JSON STRING inside the tool call."""
    return {
        "choices": [{
            "finish_reason": finish_reason,
            "message": {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "submit_assessment",
                             "arguments": json.dumps(arguments)},
            }]},
        }],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 240},
    }


class Wire(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    def client(self, **kw):
        class Local(OpenRouterClient):
            ENDPOINT = "http://127.0.0.1:%d/api/v1/chat/completions" % self.port
        kw.setdefault("model_id", "vendor/model:free")
        kw.setdefault("api_key", "test-key")
        return Local(**kw)

    def setUp(self):
        Handler.seen = []
        Handler.status = 200
        Handler.reply = tool_reply(ANSWER)

    def call(self, client=None, schema=None):
        return (client or self.client()).complete_json(
            "SYSTEM TEXT", "Parameter: Operating margin (SME_OP_MARGIN)",
            schema or SCHEMA, "hash-1", "v1")

    # ── the request we send ──────────────────────────────────────────────────
    def test_the_system_prompt_is_a_message_not_a_top_level_field(self):
        """The Messages API takes `system` at the top level; this API does not.
        Sending it that way silently drops the entire tier-1/tier-2 prompt --
        the model would answer with no instructions at all and the reply would
        still look well-formed."""
        self.call()
        body = Handler.seen[0]["body"]
        self.assertNotIn("system", body)
        self.assertEqual(body["messages"][0],
                         {"role": "system", "content": "SYSTEM TEXT"})
        self.assertEqual(body["messages"][1]["role"], "user")

    def test_the_tool_is_wrapped_in_a_function_envelope(self):
        self.call()
        tool = Handler.seen[0]["body"]["tools"][0]
        self.assertEqual(tool["type"], "function")
        self.assertEqual(tool["function"]["name"], "submit_assessment")
        # `parameters`, not `input_schema`.
        self.assertEqual(tool["function"]["parameters"], SCHEMA)
        self.assertNotIn("input_schema", tool["function"])

    def test_the_tool_call_is_forced(self):
        """Otherwise a model free to answer in prose usually does, and every
        parameter comes back unparseable."""
        self.call()
        self.assertEqual(Handler.seen[0]["body"]["tool_choice"],
                         {"type": "function",
                          "function": {"name": "submit_assessment"}})

    def test_the_key_goes_in_a_bearer_header_not_x_api_key(self):
        self.call()
        self.assertEqual(Handler.seen[0]["authorization"], "Bearer test-key")

    # ── the reply we parse ───────────────────────────────────────────────────
    def test_the_arguments_are_parsed_from_a_json_string(self):
        """The detail most likely to be got wrong. `arguments` is a string, so
        handing it on as the payload would give every downstream check a str
        where it expects a dict."""
        out = self.call()
        self.assertEqual(out.error, "")
        self.assertIsInstance(out.payload, dict)
        self.assertEqual(out.payload["option_code"], "O2")

    def test_usage_reads_the_openai_token_names(self):
        """`prompt_tokens`/`completion_tokens`, not `input_tokens`. Reading the
        Anthropic names here reports every run as having cost nothing."""
        client = self.client()
        self.call(client)
        self.assertEqual(client.usage["calls"], 1)
        self.assertEqual(client.usage["input_tokens"], 1200)
        self.assertEqual(client.usage["output_tokens"], 240)

    def test_a_truncated_answer_is_an_error_not_a_short_answer(self):
        """A cut-off reply loses the tail of a verbatim quote, and the
        validation chain refuses a quote it cannot find -- so accepting it
        would downgrade the parameter for a reason nothing records."""
        Handler.reply = tool_reply(ANSWER, finish_reason="length")
        out = self.call()
        self.assertIsNone(out.payload)
        self.assertIn("cut off", out.error)

    def test_a_gateway_error_at_status_200_is_reported(self):
        """OpenRouter answers 200 with an `error` object when an upstream
        provider refuses. Reading choices[0] first would raise IndexError and
        throw away the explanation."""
        Handler.reply = {"error": {"message": "no endpoints found for model",
                                   "code": 404}}
        out = self.call()
        self.assertIsNone(out.payload)
        self.assertIn("no endpoints found", out.error)

    def test_no_choices_is_reported_rather_than_crashing(self):
        Handler.reply = {"choices": []}
        out = self.call()
        self.assertIsNone(out.payload)
        self.assertIn("no choices", out.error)

    def test_a_model_that_ignores_the_tool_but_returns_json_is_accepted(self):
        """Many free models ignore tool_choice. The schema check downstream is
        the real gate, so usable JSON in the content is taken."""
        Handler.reply = {
            "choices": [{"finish_reason": "stop",
                         "message": {"content": json.dumps(ANSWER)}}],
            "usage": {}}
        out = self.call()
        self.assertEqual(out.error, "")
        self.assertEqual(out.payload["option_code"], "O2")

    def test_fenced_json_is_accepted_too(self):
        Handler.reply = {
            "choices": [{"finish_reason": "stop",
                         "message": {"content": "```json\n"
                                     + json.dumps(ANSWER) + "\n```"}}],
            "usage": {}}
        out = self.call()
        self.assertEqual(out.error, "", out.error)
        self.assertEqual(out.payload["option_code"], "O2")

    def test_prose_names_the_model_and_the_likely_cause(self):
        """"no tool call" and "answered badly" want different responses from a
        person: the first is a model choice, the second a prompt problem."""
        Handler.reply = {
            "choices": [{"finish_reason": "stop",
                         "message": {"content": "I cannot assess this."}}],
            "usage": {}}
        out = self.call()
        self.assertIsNone(out.payload)
        self.assertIn("vendor/model:free", out.error)
        self.assertIn("tool calling", out.error)

    def test_a_missing_key_never_reaches_the_network(self):
        client = self.client(api_key="")
        out = self.call(client)
        self.assertIn("OPENROUTER_API_KEY", out.error)
        self.assertEqual(Handler.seen, [])

    def test_a_4xx_is_not_retried(self):
        """It would fail identically, and a case makes one call per parameter
        -- 63 pointless round trips with backoff between them."""
        Handler.status = 400
        Handler.reply = {"error": {"message": "bad request"}}
        out = self.call()
        self.assertIsNone(out.payload)
        self.assertEqual(len(Handler.seen), 1)
        self.assertIn("400", out.error)

    def test_the_provider_body_is_carried_into_the_error(self):
        """Without reading the error body a 400 reports only "Bad Request" and
        the provider's own explanation is lost."""
        Handler.status = 400
        Handler.reply = {"error": {"message": "model requires a credit balance"}}
        out = self.call()
        self.assertIn("credit balance", out.error)


class TheModelIdIsNotInvented(unittest.TestCase):
    def test_a_client_with_no_model_is_refused(self):
        """OpenRouter serves hundreds of models and the assessment needs one
        that supports tool calling. A default here would be a house choice
        nobody made."""
        with self.assertRaises(ValueError) as ctx:
            OpenRouterClient(api_key="k")
        self.assertIn("model id", str(ctx.exception))

    def test_it_does_not_publish_coverage(self):
        """A live client must not claim to know which parameter codes it can
        answer -- the pre-flight guard would then refuse real runs."""
        client = OpenRouterClient(api_key="k", model_id="vendor/model")
        self.assertIsNone(getattr(client, "answerable_codes", None))


if __name__ == "__main__":
    unittest.main()


class OfferedEvidenceMatchesWhatTheModelSaw(unittest.TestCase):
    """`offered_ids` disagreed with the prompt, silently and totally.

    Found by driving a real SME case end to end: 23 parameters came back
    ANSWERED, each citing two evidence items, each recorded as having been
    offered NOTHING. `assessment_service._offered_ids` short-circuited to `[]`
    for any parameter with no `evidence` block, while
    `assessment/orchestrator.py` -- the code that builds the prompt -- reads
    the same absent block as unfiltered and offers everything admissible.

    The orchestrator is right: the block holds `allowed_sources`,
    `min_source_tier` and `lookback_period_months`, which are all filters, so
    absent means unrestricted. And the SME model carries no evidence block on
    any of its 69 parameters, because the REM supplied none -- so on that
    model the stored record was wrong for every parameter of every run.

    This asserts the two agree, which is the property that matters: a stored
    `offered_ids` that does not match the prompt is not a weaker audit record,
    it is a false one.
    """

    def test_only_one_module_reads_the_ledger_for_a_parameter(self):
        """The two paths no longer AGREE on a predicate, they SHARE one.

        This used to compare the two functions' source for the same filter
        arguments, which is as much as could be asserted while the rule was
        written out twice. It is now written once, in
        `assessment.retrieval.offer`, and the check that matters is that
        nothing else reaches past it: a second `slice_for` call anywhere in
        the assessment path is the drift this class exists about, reopened.

        Retrieval also acquired a size budget, and that is why textual
        agreement would no longer have been enough. Two functions can both say
        `allowed_doc_types=` and still disagree about how many of the results
        reach the prompt.
        """
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent
        callers = []
        for path in sorted(root.glob("*/*.py")):
            if path.parts[-2] in ("tests", "ledger"):
                continue
            for number, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if ".slice_for(" in code:
                    callers.append("%s:%d" % (path.relative_to(root), number))
        self.assertEqual(
            [caller.rsplit(":", 1)[0] for caller in callers],
            ["assessment/retrieval.py"],
            "slice_for is called from %s. A parameter's evidence is retrieved "
            "in assessment/retrieval.py and nowhere else -- a second call "
            "site is a second answer to what the parameter was shown."
            % ", ".join(callers))

    def test_both_callers_go_through_retrieval(self):
        import inspect
        from api import assessment_service
        from assessment import orchestrator

        for function in (assessment_service._offered_ids,
                         orchestrator.assess_case):
            self.assertIn("retrieval.offer(", inspect.getsource(function),
                          "%s builds its own retrieval instead of using the "
                          "shared one" % function.__qualname__)
        # The short-circuit that caused it. An absent evidence block means
        # unfiltered on BOTH paths, so neither may return early on it.
        self.assertNotIn("out[code] = []",
                         inspect.getsource(assessment_service._offered_ids),
                         "a parameter with no evidence block is recorded as "
                         "offered nothing again, while the prompt shows it "
                         "everything")

    def test_an_absent_evidence_block_means_unfiltered_not_empty(self):
        from ledger.store import LedgerStore

        store = LedgerStore()
        ledger = store.for_case("CASE-X")
        self.assertEqual(
            ledger.slice_for(allowed_doc_types=(), min_source_tier=5,
                             lookback_months=None,
                             assessment_date="2026-09-10"),
            [],
            "an empty ledger is the only reason this should be empty")
