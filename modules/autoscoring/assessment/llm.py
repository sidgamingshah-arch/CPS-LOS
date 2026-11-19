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
import json
import os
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
    def complete_json(self, system: str, user: str, schema: Mapping[str, Any],
                      prompt_hash: str, template_version: str) -> LLMResponse:
        raise NotImplementedError


class ScriptedClient(LLMClient):
    """Replays canned responses keyed by parameter code.

    Used by the demo and the tests. A value may be a dict (returned as the payload),
    a string (returned as raw text, to exercise the schema-violation path), or an
    Exception (to exercise the error path).
    """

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


class AnthropicClient(LLMClient):
    """Minimal Messages API client using a forced tool call for structured output."""

    ENDPOINT = "https://api.anthropic.com/v1/messages"
    API_VERSION = "2023-06-01"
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
                with urllib.request.urlopen(request,
                                            timeout=self.timeout) as resp:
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

    def complete_json(self, system, user, schema, prompt_hash, template_version):
        if not self.api_key:
            return LLMResponse(None, "", self.model_id, template_version,
                               prompt_hash,
                               error="OPENROUTER_API_KEY is not set")
        body = {
            "model": self.model_id,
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
            try:
                payload = json.loads(arguments)
            except json.JSONDecodeError as exc:
                return LLMResponse(None, arguments, self.model_id,
                                   template_version, prompt_hash,
                                   error="the tool call arguments were not "
                                         "JSON: %s" % exc)
            return LLMResponse(payload, arguments, self.model_id,
                               template_version, prompt_hash)

        # No tool call. Some models -- most of the free ones -- ignore
        # `tool_choice` and answer in prose or fenced JSON instead. Try the
        # content, because the schema check downstream is the real gate; if it
        # is not JSON, say that the model did not make the call rather than
        # that it answered badly.
        content = (message.get("content") or "").strip()
        if content:
            text = content
            if text.startswith("```"):
                text = text.split("\n", 1)[-1]
                if text.rstrip().endswith("```"):
                    text = text.rstrip()[:-3]
            try:
                return LLMResponse(json.loads(text), content, self.model_id,
                                   template_version, prompt_hash)
            except json.JSONDecodeError:
                pass
        return LLMResponse(
            None, raw, self.model_id, template_version, prompt_hash,
            error="%s returned no tool call and no JSON content. That model "
                  "probably does not support tool calling on OpenRouter -- "
                  "pick one that does." % self.model_id)


def _parameter_code_from(user_prompt: str) -> str:
    for line in user_prompt.splitlines():
        if line.startswith("Parameter: ") and "(" in line:
            return line.rsplit("(", 1)[1].rstrip(")").strip()
    return ""
