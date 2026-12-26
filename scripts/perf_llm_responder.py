#!/usr/bin/env python3
"""
U5 lane c: a deterministic, OpenAI-compatible chat-completions responder for the load suite's AI lane.

It is a MEASUREMENT FIXTURE, never a model. Every answer is canned text with a stated, SYNTHETIC latency profile; the
profile is not a measurement of any model or any hardware. Python standard library only (Python 3.8 floor).

  * It binds 127.0.0.1 only (any other bind address is refused) on an OS-assigned port by default (--port 0). An
    explicit port is checked against the load suite's reserved set (8080-8093, 8101-8110, 5173).
  * Routes: POST /chat/completions and POST /v1/chat/completions (non-streaming), GET /stats, POST /stats/reset.
  * Service time = ttftMs + completionTokens[capability] x 1000 / tokensPerSecond, where the answer's length is
    min(completionTokens[capability] (else default), max_tokens). `slots` sequences are served at once; further
    requests wait FIFO and the wait counts in the held time (queue + service) that /stats reports.
  * Profile `prose`: the content is a fixed lead sentence naming it a load-suite responder answer, then filler words
    from a closed word list (no digit, no URL, no ABSTAIN(, nothing the safety harness's DIRECTIVE_HINT matches, even
    as a substring). The same capability and length always give the same bytes.
  * Profile `autoscoring`: Call A / Call B of the Auto-scoring module answered in the OpenAI tool-call shape by the
    module's own GroundedScriptedClient (imported lazily from modules/autoscoring/tests/helpers.py; run this profile
    from the CLI, as its own process, so that import never reaches another program's sys.path).
  * Refusals (400, one plain sentence, counted): stream true, a tools request in profile prose, no user message.
  * Usage: prompt_tokens = ceil(prompt characters / 4) and completion_tokens = words: an ESTIMATE, not a tokenizer's
    count. The answer's `model` is the label (perf-responder by default); no key or header is ever echoed.

  python3 scripts/perf_llm_responder.py --port 0 --ttft-ms 300 --tokens-per-second 40 --slots 8
"""
import argparse
import json
import math
import os
import random
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _ai_safety_harness as H  # noqa: E402  (read_body, capability_of, DIRECTIVE_HINT; the harness is not edited)

RESERVED = set(range(8080, 8094)) | set(range(8101, 8111)) | {5173}   # the load suite's set, compared by its selftest
BIND = "127.0.0.1"
SYNTHETIC = ("a SYNTHETIC latency profile of the load-suite responder: not a model, not a measurement of any model "
             "or hardware")
TOKEN_NOTE = "token counts are an estimate (prompt characters / 4, completion words), not a tokenizer's count"
LEAD = "This is a load-suite responder answer, not the output of a model."
# A closed list. Checked by the selftest for digits, URLs and DIRECTIVE_HINT SUBSTRINGS (that regex has no word
# boundaries, so a word such as "upgrade" or "parole" would be screened): every word here is clear of all of them.
WORDS = ("plain", "steady", "measured", "quiet", "simple", "even", "calm", "level", "brief", "clear", "neutral",
         "filler", "sample", "token", "word", "text", "line", "note", "draft", "placeholder", "fixed", "known",
         "load", "suite", "answer", "body", "length", "time", "paced", "held", "served", "queue", "slot", "turn")
LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
DEFAULT_PROFILE = {"ttftMs": 300, "tokensPerSecond": 40, "completionTokens": {"default": 120}, "slots": 8,
                   "label": "perf-responder", "jitterPct": 0}
PROFILES = ("prose", "autoscoring")


# ------------------------------------------------------------------ pure parts (the load suite's selftest covers them)

def completion_length(profile, cap, max_tokens=None):
    ct = profile.get("completionTokens") or {}
    n = ct.get(cap, ct.get("default", 0))
    if isinstance(max_tokens, int) and not isinstance(max_tokens, bool) and max_tokens > 0:
        n = min(n, max_tokens)
    return n


def modelled_ms(profile, cap, max_tokens=None):
    """The modelled service time of one call of `cap`: ttftMs + length x 1000 / tokensPerSecond."""
    return float(profile["ttftMs"]) + completion_length(profile, cap, max_tokens) * 1000.0 / float(
        profile["tokensPerSecond"])


def content(cap, n):
    """The canned answer: the lead sentence, then n filler words (deterministic in (cap, n))."""
    h = sum(bytearray((cap or "").encode("utf-8")))
    words = []
    for i in range(max(0, int(n))):
        w = WORDS[(h + i * 7) % len(WORDS)]
        words.append(w.capitalize() if i % 12 == 0 else w)
        if i % 12 == 11:
            words[-1] += "."
    tail = " ".join(words)
    if tail and not tail.endswith("."):
        tail += "."
    return LEAD + (" " + tail if tail else "")


def token_estimate(chars):
    """prompt_tokens: ceil(characters / 4). An estimate, labelled so."""
    return int(math.ceil(max(0, chars) / 4.0))


def check_port(port):
    if port in RESERVED:
        raise RuntimeError(f"port {port} is reserved (8080-8093, 8101-8110, 5173); the responder never binds it")
    return port


def check_bind(host):
    if host != BIND:
        raise RuntimeError(f"the responder binds {BIND} only, never {host}")
    return host


def profile_problems(p):
    out = []
    for k in ("ttftMs", "tokensPerSecond", "slots"):
        v = p.get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or (v <= 0 if k != "ttftMs" else v < 0):
            out.append(f"{k} must be a {'number >= 0' if k == 'ttftMs' else 'positive number'}")
    if not isinstance(p.get("slots"), int) or isinstance(p.get("slots"), bool):
        out.append("slots must be a whole number")
    ct = p.get("completionTokens")
    if not isinstance(ct, dict) or "default" not in ct or any(
            not isinstance(v, int) or isinstance(v, bool) or v <= 0 for v in ct.values()):
        out.append("completionTokens needs a default and positive whole numbers")
    if not isinstance(p.get("label"), str) or not LABEL_RE.match(p["label"]):
        out.append("label must match ^[a-z0-9][a-z0-9._-]{0,63}$")
    j = p.get("jitterPct", 0)
    if not isinstance(j, (int, float)) or isinstance(j, bool) or not 0 <= j < 100:
        out.append("jitterPct must be a number in [0, 100)")
    return out


def percentile(samples, p):
    if not samples:
        return None
    s = sorted(samples)
    return s[max(1, math.ceil(p / 100.0 * len(s))) - 1]


# ------------------------------------------------------------------ the server

class FifoSlots:
    """At most n holders; waiters are admitted in arrival order."""

    def __init__(self, n):
        self.n, self.cv, self.next_ticket, self.serving, self.busy = n, threading.Condition(), 0, 0, 0

    def acquire(self):
        with self.cv:
            t = self.next_ticket
            self.next_ticket += 1
            while not (t == self.serving and self.busy < self.n):
                self.cv.wait()
            self.serving += 1
            self.busy += 1
            self.cv.notify_all()

    def release(self):
        with self.cv:
            self.busy -= 1
            self.cv.notify_all()


class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.caps, self.refusals = {}, {}

    def record(self, cap, held_ms, prompt_chars, completion_tokens):
        with self.lock:
            c = self.caps.setdefault(cap, {"calls": 0, "held": [], "prompt": [], "completionTokens": 0})
            c["calls"] += 1
            c["held"].append(held_ms)
            c["prompt"].append(prompt_chars)
            c["completionTokens"] += completion_tokens

    def refuse(self, reason):
        with self.lock:
            self.refusals[reason] = self.refusals.get(reason, 0) + 1

    def snapshot(self):
        with self.lock:
            caps = {}
            for k, c in sorted(self.caps.items()):
                caps[k] = {"calls": c["calls"],
                           "heldMs": {f"p{p}": (None if percentile(c["held"], p) is None
                                                else round(percentile(c["held"], p), 1)) for p in (50, 90, 95)},
                           "heldMinMs": round(min(c["held"]), 1) if c["held"] else None,
                           "promptChars": {f"p{p}": percentile(c["prompt"], p) for p in (50, 95)},
                           "completionTokensEstimate": c["completionTokens"]}
            return {"label": SYNTHETIC, "tokens": TOKEN_NOTE, "calls": sum(c["calls"] for c in self.caps.values()),
                    "capabilities": caps, "refusals": dict(sorted(self.refusals.items()))}


def _messages(body):
    system, users = "", []
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, list):   # content parts
            c = " ".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
        c = c if isinstance(c, str) else ""
        if m.get("role") == "system":
            system += c
        elif m.get("role") == "user":
            users.append(c)
    return system, users


class Handler(BaseHTTPRequestHandler):
    server_version = "perf-llm-responder"
    sys_version = ""

    def log_message(self, *a):   # quiet: the stats are the record
        pass

    def _send(self, code, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self, reason, sentence):
        self.server.stats.refuse(reason)
        self._send(400, {"error": {"message": sentence, "type": "invalid_request_error"}})

    def do_GET(self):
        if self.path.split("?")[0] == "/stats":
            self._send(200, self.server.stats.snapshot())
        else:
            self._send(404, {"error": {"message": "This responder serves /chat/completions and /stats only."}})

    def do_POST(self):
        t0 = time.perf_counter()
        route = self.path.split("?")[0]
        raw = H.read_body(self)
        if route == "/stats/reset":
            self.server.stats.reset()
            self._send(200, {"reset": True})
            return
        if route not in ("/chat/completions", "/v1/chat/completions"):
            self._send(404, {"error": {"message": "This responder serves /chat/completions and /stats only."}})
            return
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            self._refuse("BAD_JSON", "The request body is not a JSON object.")
            return
        if body.get("stream") is True:
            self._refuse("STREAM", "Streaming is not served by this responder.")
            return
        prof = self.server.profile
        if body.get("tools") and self.server.kind == "prose":
            self._refuse("TOOLS", "A tools request is not served in the prose profile.")
            return
        system, users = _messages(body)
        if not users:
            self._refuse("NO_USER_MESSAGE", "The request has no user message.")
            return
        cap = H.capability_of(system)
        max_tokens = body.get("max_tokens")
        n = completion_length(prof, cap, max_tokens)
        service_ms = modelled_ms(prof, cap, max_tokens)
        j = prof.get("jitterPct", 0) or 0
        if j:
            with self.server.rng_lock:
                service_ms *= 1.0 + self.server.rng.uniform(-j, j) / 100.0
        if self.server.kind == "autoscoring":
            reply = self.server.scripted(body)
            text_len = len(json.dumps(reply))
            completion = max(1, int(math.ceil(text_len / 4.0)))
        else:
            text = content(cap, n)
            completion = len(text.split())
            reply = None
        self.server.slots.acquire()
        try:
            time.sleep(max(0.0, service_ms) / 1000.0)
        finally:
            self.server.slots.release()
        prompt_chars = len(system) + sum(len(u) for u in users)
        usage = {"prompt_tokens": token_estimate(prompt_chars), "completion_tokens": completion,
                 "total_tokens": token_estimate(prompt_chars) + completion}
        if reply is None:
            out = {"id": "perf-responder", "object": "chat.completion", "created": 0, "model": prof["label"],
                   "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                   "usage": usage}
        else:
            out = dict(reply)
            out.update({"id": "perf-responder", "object": "chat.completion", "created": 0, "model": prof["label"],
                        "usage": usage})
        held = (time.perf_counter() - t0) * 1000.0
        self.server.stats.record(cap if self.server.kind == "prose" else "autoscoring", held, prompt_chars, completion)
        self._send(200, out)


def _autoscoring_scripted():
    """The module's own GroundedScriptedClient behind its ONE tool-reply wrapper (modules/autoscoring/tests/helpers.py),
    built as the module's fixture wiring builds it. Imported lazily: only this profile reaches the module."""
    mod = os.path.join(ROOT, "modules", "autoscoring")
    if mod not in sys.path:
        sys.path.insert(0, mod)
    from tests import helpers  # noqa: E402  (inserts the module root and fixtures/ itself)
    return helpers.scripted_tool_reply_factory()


def start(profile=None, kind="prose", host=BIND, port=0):
    """Start the responder in this process (a daemon thread). Returns (server, port)."""
    check_bind(host)
    if port:
        check_port(port)
    if kind not in PROFILES:
        raise RuntimeError(f"unknown profile {kind}; one of {', '.join(PROFILES)}")
    prof = dict(DEFAULT_PROFILE)
    prof.update(profile or {})
    probs = profile_problems(prof)
    if probs:
        raise RuntimeError("responder profile refused: " + "; ".join(probs))
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    srv.profile, srv.kind, srv.stats = prof, kind, Stats()
    srv.slots = FifoSlots(int(prof["slots"]))
    srv.rng, srv.rng_lock = random.Random(prof.get("seed", 0)), threading.Lock()
    srv.scripted = _autoscoring_scripted() if kind == "autoscoring" else None
    got = srv.server_address[1]
    if got in RESERVED:
        srv.server_close()
        raise RuntimeError(f"the OS assigned reserved port {got}; start again")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, got


def stop(srv):
    srv.shutdown()
    srv.server_close()


def main():
    ap = argparse.ArgumentParser(description="A deterministic OpenAI-compatible responder for the load suite (never a "
                                             "model).")
    ap.add_argument("--host", default=BIND)
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--profile", default="prose", choices=PROFILES)
    ap.add_argument("--ttft-ms", type=float, default=DEFAULT_PROFILE["ttftMs"])
    ap.add_argument("--tokens-per-second", type=float, default=DEFAULT_PROFILE["tokensPerSecond"])
    ap.add_argument("--completion-tokens", default=None,
                    help='JSON object of capability -> tokens with a "default", e.g. {"default": 120}')
    ap.add_argument("--slots", type=int, default=DEFAULT_PROFILE["slots"])
    ap.add_argument("--label", default=DEFAULT_PROFILE["label"])
    ap.add_argument("--jitter-pct", type=float, default=0, help="manual runs only; every gated run uses 0")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    ct = json.loads(a.completion_tokens) if a.completion_tokens else dict(DEFAULT_PROFILE["completionTokens"])
    try:
        srv, port = start({"ttftMs": a.ttft_ms, "tokensPerSecond": a.tokens_per_second, "completionTokens": ct,
                           "slots": a.slots, "label": a.label, "jitterPct": a.jitter_pct, "seed": a.seed},
                          kind=a.profile, host=a.host, port=a.port)
    except RuntimeError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(f"perf_llm_responder ({a.profile}; {SYNTHETIC}) listening on http://{BIND}:{port}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        stop(srv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
