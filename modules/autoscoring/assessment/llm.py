"""LLM access.

Two implementations. ScriptedClient replays fixtures, so the whole pipeline runs
offline and in CI with no API key and no network -- which is also what makes the
validation chain testable against deliberately bad model output. AnthropicClient
calls the real API over urllib (no SDK dependency available here).

Every call records the full input surface: model id, prompt template version,
prompt hash, and the raw response. Assessments are not replayable -- LLM calls are
not deterministic -- but they are fully attributable, and the plan is explicit
about which half is which.
"""
import copy
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

# Opus 5 unless a caller names something else. A credit rating is exactly the
# kind of judgement worth the more capable model, and the cost per case is a
# rounding error against an analyst's time.
DEFAULT_MODEL = "claude-opus-5"


@dataclass
class LLMResponse:
    payload: Optional[Mapping[str, Any]]
    raw: str
    model_id: str
    prompt_template_version: str
    prompt_hash: str
    error: str = ""
    latency_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.payload is not None and not self.error


class LLMClient:
    #: Whether a call on this client reaches a MODEL. Read by the CPS answers
    #: endpoint (api/cps_service.py) to report truthfully whether a run was
    #: model-assessed. A class attribute rather than something inferred from
    #: `model_id` or from the `llm_call` rows, because both of those are written
    #: for the scripted fixture too: `llm_call.provider` is recorded as
    #: "anthropic" for every non-"none" client, so neither is a true signal.
    calls_a_model = False

    def complete_json(self, system: str, user: str, schema: Mapping[str, Any],
                      prompt_hash: str, template_version: str) -> LLMResponse:
        raise NotImplementedError


class ScriptedClient(LLMClient):
    """Replays canned responses keyed by parameter code.

    Used by the demo and the tests. A value may be a dict (returned as the payload),
    a string (returned as raw text, to exercise the schema-violation path), or an
    Exception (to exercise the error path).
    """

    #: Replays text from a file. No model is reached, under any configuration.
    calls_a_model = False

    def __init__(self, responses: Mapping[str, Any], model_id: str = "scripted"):
        self._responses = dict(responses)
        self.model_id = model_id
        self.calls: List[Dict[str, Any]] = []

    def answerable_codes(self):
        """The parameter codes this client can answer, so a caller can refuse
        a mismatched model BEFORE spending a call per parameter.

        Only a scripted client can honestly answer this. `AnthropicClient`
        deliberately does not define it: guessing what a real provider can
        answer is the assumption this codebase exists to avoid.
        """
        return frozenset(self._responses)

    def complete_json(self, system, user, schema, prompt_hash, template_version):
        code = _parameter_code_from(user)
        self.calls.append({"parameter_code": code, "prompt_hash": prompt_hash})
        scripted = self._responses.get(code)

        if isinstance(scripted, Exception):
            return LLMResponse(None, "", self.model_id, template_version, prompt_hash,
                               error=str(scripted))
        if isinstance(scripted, str):
            try:
                payload = json.loads(scripted)
            except json.JSONDecodeError as exc:
                return LLMResponse(None, scripted, self.model_id, template_version,
                                   prompt_hash, error="malformed JSON: %s" % exc)
            return LLMResponse(payload, scripted, self.model_id, template_version,
                               prompt_hash)
        if scripted is None:
            return LLMResponse(None, "", self.model_id, template_version, prompt_hash,
                               error="no scripted response for %r" % code)
        raw = json.dumps(scripted)
        return LLMResponse(scripted, raw, self.model_id, template_version, prompt_hash)


#: A Call A prompt lays its pages out as "--- PAGE n ---" followed by the text.
_PAGE_HEADER = re.compile(r"^--- PAGE (\d+) ---$", re.M)
#: A sentence ends at . ! or ? followed by whitespace and a capital, a digit,
#: a quote or a bracket. Deliberately simple: the fixture needs a split that is
#: reproducible, not one that is clever.
_SENTENCE_END = re.compile(r'(?<=[.!?])\s+(?=[A-Z0-9"(])')
#: How the Call B prompt offers an evidence item (assessment/prompts.py).
_OFFERED = re.compile(r'<evidence id="([^"]+)"[^>]*>\n(.*?)\n</evidence>', re.S)
#: Shorter fragments are headings ("Board of Directors."), not facts.
MIN_SENTENCE_WORDS = 6
_POLARITY_LISTS = ("positive_evidence", "negative_evidence", "contradictions")


class GroundedScriptedClient(ScriptedClient):
    """The offline fixture, able to answer a case it was not seeded with.

    ScriptedClient cannot answer a NEW case. Its Call B answers cite the
    evidence ids the seed inserted (EV-01..EV-07), and a new case's evidence
    gets fresh random ids, so every citation is refused as "not in the
    evidence supplied"; and it has no answer at all for Call A, whose prompt
    carries no "Parameter:" line. A case opened through the CPS answers
    endpoint therefore came back with nothing answered, every time.

    This client changes two things and nothing else:

    * CALL A is answered at SENTENCE level: one FACT item per sentence of
      each page, with the sentence itself as both the claim and the quote. A
      quote that is a verbatim span of the page passes the extraction gate for
      the right reason; nothing is paraphrased, so nothing is invented.
    * CALL B returns the same scripted answer, with each cited id that was NOT
      offered in the prompt renamed to the first offered item whose quote
      contains the scripted quote (the validation chain's own matcher). An id
      with no such item is left as it is, and the validation chain refuses it
      exactly as it refuses a model citing evidence it was never shown.

    So it answers a new case only where the case's documents carry the words
    the script quotes -- the Acme probe text in fixtures/cps_probe.py. A real
    deal's documents get answers only from a live model. On the seeded case
    every scripted id is already offered and nothing is renamed, so its run is
    identical to ScriptedClient's (tests/test_grounded_fixture.py).

    No model is called by this client, so `calls_a_model` stays False.
    """

    calls_a_model = False

    def __init__(self, responses: Mapping[str, Any],
                 model_id: str = "scripted-fixture"):
        super().__init__(responses, model_id=model_id)

    def complete_json(self, system, user, schema, prompt_hash, template_version):
        if _is_extraction_schema(schema):
            self.calls.append({"parameter_code": "", "call": "extraction",
                               "prompt_hash": prompt_hash})
            payload = {"items": sentence_items(user)}
            return LLMResponse(payload, json.dumps(payload), self.model_id,
                               template_version, prompt_hash)
        code = _parameter_code_from(user)
        scripted = self._responses.get(code)
        if isinstance(scripted, Mapping):
            self.calls.append({"parameter_code": code, "prompt_hash": prompt_hash})
            payload = ground_citations(copy.deepcopy(dict(scripted)), user)
            return LLMResponse(payload, json.dumps(payload), self.model_id,
                               template_version, prompt_hash)
        return super().complete_json(system, user, schema, prompt_hash,
                                     template_version)


def _is_extraction_schema(schema: Mapping[str, Any]) -> bool:
    """Call A's schema (api/extraction_service.SCHEMA) requires exactly `items`."""
    try:
        return (list(schema.get("required") or ()) == ["items"]
                and "items" in (schema.get("properties") or {}))
    except AttributeError:
        return False


def sentence_items(user_prompt: str) -> List[Dict[str, Any]]:
    """One FACT item per sentence of every page block in a Call A prompt."""
    headers = list(_PAGE_HEADER.finditer(user_prompt))
    items: List[Dict[str, Any]] = []
    for index, header in enumerate(headers):
        end = (headers[index + 1].start() if index + 1 < len(headers)
               else len(user_prompt))
        text = user_prompt[header.end():end].strip()
        page_no = int(header.group(1))
        for sentence in _SENTENCE_END.split(text):
            sentence = sentence.strip()
            if len(sentence.split()) < MIN_SENTENCE_WORDS:
                continue
            items.append({"page_no": page_no, "kind": "fact",
                          "claim": sentence, "quote": sentence})
    return items


def ground_citations(payload: Dict[str, Any], user_prompt: str) -> Dict[str, Any]:
    """Rename cited ids the prompt did not offer to the offered item whose quote
    holds the scripted quote. Unmatched ids are left for validation to refuse."""
    from .validation import _quote_matches   # deferred: validation is a sibling

    offered = _OFFERED.findall(user_prompt)
    offered_ids = {item_id for item_id, _ in offered}
    used = set(offered_ids) & set((payload.get("quotes") or {}).keys())
    renames: Dict[str, str] = {}
    for item_id, claimed in (payload.get("quotes") or {}).items():
        if item_id in offered_ids:
            continue
        for candidate, quote in offered:
            if candidate in used:
                continue
            if _quote_matches(str(claimed or ""), quote):
                renames[item_id] = candidate
                used.add(candidate)
                break
    if not renames:
        return payload
    for key in _POLARITY_LISTS:
        entries = payload.get(key)
        if not isinstance(entries, list):
            continue
        renamed = []
        for entry in entries:
            if isinstance(entry, str):
                renamed.append(renames.get(entry, entry))
            elif isinstance(entry, dict) and entry.get("evidence_item_id"):
                entry = dict(entry)
                entry["evidence_item_id"] = renames.get(
                    entry["evidence_item_id"], entry["evidence_item_id"])
                renamed.append(entry)
            else:
                renamed.append(entry)
        payload[key] = renamed
    payload["quotes"] = {renames.get(k, k): v
                         for k, v in (payload.get("quotes") or {}).items()}
    return payload


class AnthropicClient(LLMClient):
    """Minimal Messages API client using a forced tool call for structured output."""

    ENDPOINT = "https://api.anthropic.com/v1/messages"
    API_VERSION = "2023-06-01"
    #: A live provider. Whether a given CALL produced output is still read off
    #: the response (`LLMResponse.ok`), never assumed from this flag alone: a
    #: run whose every call failed called no model in any sense that matters.
    calls_a_model = True
    # 429 and 5xx are transient. A case makes ONE CALL PER PARAMETER -- 63 of
    # them on the SME model -- so without a retry a single rate-limit reply
    # loses one parameter, that parameter comes back insufficient_evidence, and
    # the rating is quietly worse with nothing on screen to say why. Backoff is
    # capped and jitter-free: it runs inside a request thread holding the write
    # lock, so unbounded waiting is worse than failing.
    RETRY_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504, 529})
    MAX_ATTEMPTS = 4
    BACKOFF_SECONDS = (1.0, 4.0, 10.0)

    def __init__(self, api_key: Optional[str] = None, model_id: str = DEFAULT_MODEL,
                 max_tokens: int = 16000, timeout: int = 180):
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self.model_id = model_id
        # 16k, not 2k. A parameter's answer carries a rationale plus a verbatim
        # quote per cited item, and the validation chain REFUSES a truncated
        # quote -- so a low ceiling does not shorten the answer, it invalidates
        # the evidence and downgrades the parameter.
        self.max_tokens = max_tokens
        self.timeout = timeout
        #: Populated as calls are made, so a caller can report what a run cost.
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                      "retries": 0, "refusals": 0}
        #: The orchestrator assesses parameters concurrently, so every += on
        #: that dict is a read-modify-write from several threads at once.
        #: Python's GIL does not make it atomic, and the failure is silent: the
        #: run still works and simply reports having cost less than it did,
        #: which is the wrong direction for a number somebody bills against.
        self._usage_lock = threading.Lock()

    def _count(self, **deltas) -> None:
        with self._usage_lock:
            for key, delta in deltas.items():
                self.usage[key] += delta

    def complete_json(self, system, user, schema, prompt_hash, template_version):
        if not self.api_key:
            return LLMResponse(None, "", self.model_id, template_version, prompt_hash,
                               error="ANTHROPIC_API_KEY is not set")
        body = {
            "model": self.model_id,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "tools": [{
                "name": "submit_assessment",
                "description": "Return the parameter assessment.",
                "input_schema": schema,
            }],
            "tool_choice": {"type": "tool", "name": "submit_assessment"},
        }
        raw, error = self._post(body)
        if error:
            return LLMResponse(None, raw, self.model_id, template_version,
                               prompt_hash, error=error)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            return LLMResponse(None, raw, self.model_id, template_version,
                               prompt_hash,
                               error="unparseable response: %s" % exc)

        used = parsed.get("usage") or {}
        self._count(calls=1,
                    input_tokens=int(used.get("input_tokens") or 0),
                    output_tokens=int(used.get("output_tokens") or 0))

        # A refusal is an HTTP 200 with no usable content. Checked BEFORE
        # reading the blocks, because reading them first yields "no tool_use
        # block" -- which reads as a malformed reply rather than the model
        # declining, and those want different responses from a person.
        if parsed.get("stop_reason") == "refusal":
            self._count(refusals=1)
            detail = (parsed.get("stop_details") or {}).get("category") or ""
            return LLMResponse(
                None, raw, self.model_id, template_version, prompt_hash,
                error="the model declined to answer this parameter%s"
                      % (" (%s)" % detail if detail else ""))
        if parsed.get("stop_reason") == "max_tokens":
            return LLMResponse(
                None, raw, self.model_id, template_version, prompt_hash,
                error="the answer was cut off at max_tokens (%d). A truncated "
                      "verbatim quote is refused by the validation chain, so "
                      "this is reported rather than partially accepted."
                      % self.max_tokens)

        for block in parsed.get("content") or ():
            if isinstance(block, dict) and block.get("type") == "tool_use":
                return LLMResponse(block.get("input"), raw, self.model_id,
                                   template_version, prompt_hash)
        return LLMResponse(None, raw, self.model_id, template_version,
                           prompt_hash, error="no tool_use block in response")

    def _headers(self):
        return {"content-type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": self.API_VERSION}

    def _open(self, request):
        """One HTTP exchange. A hook so a subclass can choose the transport
        (OpenAICompatibleClient: no proxy, no redirect); this default is the
        plain urlopen every existing client has always used."""
        return urllib.request.urlopen(request, timeout=self.timeout)

    def _post(self, body):
        """(raw, error). Retries a transient status; never retries a 4xx that
        will fail identically next time."""
        payload = json.dumps(body).encode("utf-8")
        last = "no attempt was made"
        for attempt in range(self.MAX_ATTEMPTS):
            request = urllib.request.Request(
                self.ENDPOINT, data=payload, headers=self._headers(),
                method="POST")
            try:
                with self._open(request) as resp:
                    return resp.read().decode("utf-8"), ""
            except urllib.error.HTTPError as exc:
                # READ THE BODY. Without it a 400 reports as "HTTP Error 400:
                # Bad Request" and the API's own explanation -- which names the
                # offending field -- is thrown away. That one line is the
                # difference between a five-minute fix and an afternoon.
                try:
                    detail = exc.read().decode("utf-8", "replace")[:2000]
                except Exception:
                    detail = ""
                last = "HTTP %s: %s" % (exc.code, detail or exc.reason)
                if exc.code not in self.RETRY_STATUS:
                    return "", last
            except (urllib.error.URLError, OSError) as exc:
                last = "transport: %s" % exc
            if attempt + 1 < self.MAX_ATTEMPTS:
                self._count(retries=1)
                time.sleep(self.BACKOFF_SECONDS[
                    min(attempt, len(self.BACKOFF_SECONDS) - 1)])
        return "", "%s (after %d attempts)" % (last, self.MAX_ATTEMPTS)


class OpenRouterClient(AnthropicClient):
    """The same Call B, spoken to OpenRouter's OpenAI-compatible surface.

    Why a second client rather than a base-URL switch: OpenRouter is not the
    Messages API. The request shape differs (the system prompt is a message
    with `role: "system"` rather than a top-level field; `tools` are wrapped in
    a `{"type": "function", "function": {...}}` envelope and the schema key is
    `parameters`, not `input_schema`), and so does the reply (the structured
    answer arrives as `choices[0].message.tool_calls[0].function.arguments`, a
    JSON STRING that has to be parsed a second time, not as a `tool_use`
    content block). Pretending one client covers both would mean a pile of
    branches in every method; inheriting the retry loop and the usage counters
    and overriding the four things that actually differ is smaller and honest
    about which parts are shared.

    What is NOT assumed: that a given model on OpenRouter supports tool calls
    at all. Many free ones do not, and the failure mode is a 200 with prose
    where the tool call should be. That is reported as its own error naming the
    model, because "no tool call in the reply" and "the model answered badly"
    want different responses from a person -- the first is a model choice, the
    second is a prompt problem. A model that returns JSON as plain content is
    accepted as a fallback, since the schema check downstream is the real
    gate either way.
    """

    ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
    #: No default. A provider with hundreds of models and no obvious house
    #: choice should not have one invented here.
    DEFAULT_MODEL = ""

    def __init__(self, api_key=None, model_id: str = "",
                 max_tokens: int = 16000, timeout: int = 180):
        if not model_id:
            raise ValueError(
                "OpenRouterClient needs a model id -- there are hundreds and "
                "no sensible default. Pass --openrouter-model, e.g. "
                "'deepseek/deepseek-chat-v3-0324:free'.")
        self.api_key = api_key or os.environ.get("OPENROUTER_API_KEY", "")
        self.model_id = model_id
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                      "retries": 0, "refusals": 0}
        # Its own __init__, so it needs its own lock -- see AnthropicClient.
        self._usage_lock = threading.Lock()

    def _headers(self):
        return {"content-type": "application/json",
                "authorization": "Bearer %s" % self.api_key}

    def _wire_model(self):
        """The `model` the request body names. A hook: OpenAICompatibleClient
        sends the server's model name here and keeps its label everywhere else."""
        return self.model_id

    def _missing_credentials(self):
        """The error text when a call cannot be made for want of a key, else None."""
        if not self.api_key:
            return "OPENROUTER_API_KEY is not set"
        return None

    def _no_tool_call_error(self):
        return ("%s returned no tool call and no JSON content. That model "
                "probably does not support tool calling on OpenRouter -- "
                "pick one that does." % self.model_id)

    def complete_json(self, system, user, schema, prompt_hash, template_version):
        missing = self._missing_credentials()
        if missing:
            return LLMResponse(None, "", self.model_id, template_version,
                               prompt_hash,
                               error=missing)
        body = {
            "model": self._wire_model(),
            "max_tokens": self.max_tokens,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "tools": [{
                "type": "function",
                "function": {
                    "name": "submit_assessment",
                    "description": "Return the parameter assessment.",
                    "parameters": schema,
                },
            }],
            "tool_choice": {"type": "function",
                            "function": {"name": "submit_assessment"}},
        }
        raw, error = self._post(body)
        if error:
            return LLMResponse(None, raw, self.model_id, template_version,
                               prompt_hash, error=error)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            return LLMResponse(None, raw, self.model_id, template_version,
                               prompt_hash,
                               error="unparseable response: %s" % exc)
        if not isinstance(parsed, Mapping):
            return LLMResponse(None, raw, self.model_id, template_version,
                               prompt_hash,
                               error="malformed reply: the body is not a JSON "
                                     "object")
        # A server answering in a shape nobody listed fails THIS parameter
        # with an error, never the whole case with an exception. The class
        # name only: an exception's message may quote the body.
        try:
            return self._read_reply(parsed, raw, template_version, prompt_hash)
        except (TypeError, AttributeError, ValueError, KeyError,
                IndexError) as exc:
            return LLMResponse(None, raw, self.model_id, template_version,
                               prompt_hash,
                               error="malformed reply: " + type(exc).__name__)

    def _read_reply(self, parsed, raw, template_version, prompt_hash):
        used = parsed.get("usage") or {}
        # OpenAI-shaped names, not Anthropic's.
        self._count(calls=1,
                    input_tokens=int(used.get("prompt_tokens") or 0),
                    output_tokens=int(used.get("completion_tokens") or 0))

        # A gateway error can arrive as a 200 with an `error` object and no
        # choices. Checked first: reading choices[0] would raise IndexError and
        # lose the message that says what went wrong.
        if parsed.get("error"):
            detail = parsed["error"]
            message = (detail.get("message") if isinstance(detail, dict)
                       else str(detail))
            return LLMResponse(None, raw, self.model_id, template_version,
                               prompt_hash,
                               error="the gateway refused: %s" % message)
        choices = parsed.get("choices") or []
        if not choices:
            return LLMResponse(None, raw, self.model_id, template_version,
                               prompt_hash,
                               error="the reply carried no choices")
        choice = choices[0] or {}
        message = choice.get("message") or {}

        if choice.get("finish_reason") == "length":
            return LLMResponse(
                None, raw, self.model_id, template_version, prompt_hash,
                error="the answer hit the %d-token ceiling and was cut off, so "
                      "its quotes cannot be verified" % self.max_tokens)

        calls = message.get("tool_calls") or []
        if calls:
            # `arguments` is a JSON string, not an object.
            arguments = ((calls[0] or {}).get("function") or {}).get(
                "arguments") or ""
            if isinstance(arguments, Mapping):
                # Some servers send the arguments as an object already.
                payload = dict(arguments)
                arguments = json.dumps(payload, ensure_ascii=False)
            else:
                try:
                    payload = json.loads(arguments)
                except (json.JSONDecodeError, TypeError) as exc:
                    return LLMResponse(None, str(arguments), self.model_id,
                                       template_version, prompt_hash,
                                       error="the tool call arguments were not "
                                             "JSON: %s" % exc)
            if not isinstance(payload, Mapping):
                return LLMResponse(None, arguments, self.model_id,
                                   template_version, prompt_hash,
                                   error="malformed reply: the tool call "
                                         "arguments are not an object")
            return LLMResponse(payload, arguments, self.model_id,
                               template_version, prompt_hash)

        # No tool call. Some models -- most of the free ones -- ignore
        # `tool_choice` and answer in prose or fenced JSON instead. Try the
        # content, because the schema check downstream is the real gate; if it
        # is not JSON, say that the model did not make the call rather than
        # that it answered badly.
        content = message.get("content")
        # A content that is not text (a list of parts) counts as none.
        content = content.strip() if isinstance(content, str) else ""
        if content:
            text = content
            if text.startswith("```"):
                text = text.split("\n", 1)[-1]
                if text.rstrip().endswith("```"):
                    text = text.rstrip()[:-3]
            try:
                candidate = json.loads(text)
            except json.JSONDecodeError:
                candidate = None
            # Only a JSON object is a payload; anything else is no call.
            if isinstance(candidate, Mapping):
                return LLMResponse(candidate, content, self.model_id,
                                   template_version, prompt_hash)
        return LLMResponse(
            None, raw, self.model_id, template_version, prompt_hash,
            error=self._no_tool_call_error())


#: The hosts an OpenAICompatibleClient may call when no list is configured.
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
#: Labels the module already gives a meaning: `none` makes persist_run write
#: no llm_call row, and the others name the fixture and the unknown client.
RESERVED_LABELS = frozenset({"none", "unknown", "scripted", "scripted-fixture"})
EGRESS_LIST_NAME = "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS"


def _bare_host(host):
    h = (host or "").strip().lower()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    return h


def parse_allowed_hosts(csv):
    """A comma-separated host list; blank means loopback only."""
    hosts = tuple(_bare_host(h) for h in (csv or "").split(",") if h.strip())
    return hosts or LOOPBACK_HOSTS


def host_allowed(host, allowed):
    """An EXACT, case-insensitive match (IPv6 with or without brackets). Never
    a suffix and never a wildcard: 127.0.0.1.evil.example is not 127.0.0.1."""
    h = _bare_host(host)
    return bool(h) and h in {_bare_host(a) for a in (allowed or ())}


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """Every 3xx is an error, never followed. Raised as an HTTPError so the
    retry loop reports 'HTTP 3xx: redirect refused' and stops (no 3xx is a
    retry status); a URLError would be retried as a transport fault."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused",
                                     headers, None)


class OpenAICompatibleClient(OpenRouterClient):
    """Call B (and Call A, coherence) spoken to an OpenAI-compatible chat
    endpoint the bank runs: a local model server on an approved host.

    OFF as shipped (cps-run.sh defaults to the fixture). What differs from
    OpenRouterClient, and nothing else:

    * The endpoint is the configured base URL + /chat/completions (the base
      URL carries /v1, the Helix convention), and only a host on
      AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS (loopback by default; exact match)
      is ever called -- checked at construction and again before every call.
      http is refused for a non-loopback host; https may name a CA bundle.
    * No proxy is used and no redirect is followed.
    * The LABEL is this client's model_id: every LLMResponse, error text,
      usage counter, /api/health and CPS's run snapshot carry it. The server's
      model NAME goes only into the request body, and the label may not equal
      it.
    * No key is required; a bearer is sent only when one is set.
    """

    #: What the module's llm_call rows record for this client (assess follows
    #: any wrapper to the innermost client before reading it).
    LLM_CALL_PROVIDER = "openai-compatible"
    calls_a_model = True

    def __init__(self, base_url, model, label, api_key=None,
                 allowed_hosts=LOOPBACK_HOSTS, ca_bundle=None,
                 max_tokens=16000, timeout=60):
        import ssl
        base_url = (base_url or "").strip()
        model = (model or "").strip()
        label = (label or "").strip()
        if not base_url:
            raise ValueError("The OpenAI-compatible client needs a base URL "
                             "(AUTOSCORING_LLM_BASE_URL).")
        if not model:
            raise ValueError("The OpenAI-compatible client needs the server's "
                             "model name (AUTOSCORING_LLM_MODEL).")
        if not label:
            raise ValueError("The OpenAI-compatible client needs a label "
                             "(AUTOSCORING_LLM_MODEL_LABEL).")
        if not _LABEL_RE.match(label):
            raise ValueError("The label must be lower case letters, digits, "
                             "dot, underscore or hyphen, at most 64 characters.")
        if label.lower() in RESERVED_LABELS:
            raise ValueError("The label may not be a word the module reserves "
                             "(%s)." % ", ".join(sorted(RESERVED_LABELS)))
        if label.lower() == model.lower():
            raise ValueError("The label may not be the model name: the label "
                             "is what every record carries instead of it.")
        if model.lower() in label.lower() or label.lower() in model.lower():
            raise ValueError("The label may not contain the model name, nor "
                             "the model name the label: the name would be "
                             "scrubbed out of the label's own records.")
        self.allowed_hosts = tuple(allowed_hosts or LOOPBACK_HOSTS)
        self.ENDPOINT = base_url.rstrip("/") + "/chat/completions"
        problem = self._egress_problem(self.ENDPOINT)
        if problem:
            raise ValueError(problem)
        self._ssl = None
        if ca_bundle:
            if not (os.path.isfile(ca_bundle) and os.access(ca_bundle, os.R_OK)):
                raise ValueError("The CA bundle (AUTOSCORING_LLM_CA_BUNDLE) "
                                 "cannot be read.")
            try:
                self._ssl = ssl.create_default_context(cafile=ca_bundle)
            except (ssl.SSLError, OSError):
                raise ValueError("The CA bundle (AUTOSCORING_LLM_CA_BUNDLE) "
                                 "is not a readable certificate file.")
        self.api_key = api_key or ""
        self.model_id = label
        self._wire_name = model
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                      "retries": 0, "refusals": 0}
        self._usage_lock = threading.Lock()

    def __repr__(self):
        return "OpenAICompatibleClient(label=%r)" % self.model_id

    def _egress_problem(self, url):
        import urllib.parse
        try:
            u = urllib.parse.urlsplit(url)
            host = u.hostname or ""
            u.port                  # a non-numeric port raises here, not per call
        except ValueError:
            return "The base URL is not a URL."
        if u.scheme not in ("http", "https"):
            return "The base URL must be http or https."
        if u.username is not None or u.password is not None or "@" in u.netloc:
            return "The base URL may not carry a user name or password."
        if u.query or u.fragment or "?" in url or "#" in url:
            return "The base URL may not carry a query or a fragment."
        if not host:
            return "The base URL names no host."
        if u.scheme == "http" and _bare_host(host) not in LOOPBACK_HOSTS:
            return ("Plain http is allowed only to a loopback host; use https "
                    "for %s." % _bare_host(host))
        if not host_allowed(host, self.allowed_hosts):
            return "%s is not on %s" % (_bare_host(host), EGRESS_LIST_NAME)
        return None

    def _wire_model(self):
        return self._wire_name

    def _missing_credentials(self):
        return None

    def _headers(self):
        h = {"content-type": "application/json"}
        if self.api_key:
            h["authorization"] = "Bearer %s" % self.api_key
        return h

    def _no_tool_call_error(self):
        return ("%s returned no tool call and no JSON content. The model "
                "behind it must support tool calling." % self.model_id)

    def _open(self, request):
        handlers = [urllib.request.ProxyHandler({}), _RefuseRedirect()]
        if self._ssl is not None:
            handlers.append(urllib.request.HTTPSHandler(context=self._ssl))
        return urllib.request.build_opener(*handlers).open(
            request, timeout=self.timeout)

    def complete_json(self, system, user, schema, prompt_hash, template_version):
        problem = self._egress_problem(self.ENDPOINT)
        if problem:
            return LLMResponse(None, "", self.model_id, template_version,
                               prompt_hash, error="EGRESS_REFUSED: " + problem)
        resp = super().complete_json(system, user, schema, prompt_hash,
                                     template_version)
        # A server's body (its "model" field, an error message) may echo the
        # name it was sent. The error text and the raw body are both stored
        # (llm_call.error / llm_call.response_raw), so the name leaves neither:
        # the label is what every record carries. Scrubbed as a whole token
        # and by structure, never a blind replace: the model's own words
        # (a successful answer's raw, which its payload was parsed from) are
        # evidence and are never rewritten.
        if self._wire_name:
            if resp.error:
                resp.error = self._scrub_token(resp.error)
            if not resp.ok and isinstance(resp.raw, str) and resp.raw:
                resp.raw = self._scrub_raw(resp.raw)
        return resp

    _SCRUBBED = "<the configured model>"

    def _scrub_token(self, text):
        pattern = re.compile(r"(?<![A-Za-z0-9._/-])" + re.escape(self._wire_name)
                             + r"(?![A-Za-z0-9._/-])", re.IGNORECASE)
        return pattern.sub(self._SCRUBBED, text)

    def _scrub_raw(self, raw):
        try:
            body = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            body = None
        if not isinstance(body, dict):
            return self._scrub_token(raw)
        changed = False
        model = body.get("model")
        if isinstance(model, str) and model.strip().lower() == self._wire_name.lower():
            body["model"] = self._SCRUBBED
            changed = True
        if "error" in body:
            scrubbed = self._scrub_value(body["error"])
            if scrubbed != body["error"]:
                body["error"] = scrubbed
                changed = True
        return json.dumps(body, ensure_ascii=False) if changed else raw

    def _scrub_value(self, value):
        if isinstance(value, str):
            return self._scrub_token(value)
        if isinstance(value, dict):
            return {k: self._scrub_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._scrub_value(v) for v in value]
        return value


def _parameter_code_from(user_prompt: str) -> str:
    for line in user_prompt.splitlines():
        if line.startswith("Parameter: ") and "(" in line:
            return line.rsplit("(", 1)[1].rstrip(")").strip()
    return ""
