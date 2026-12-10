#!/usr/bin/env python3
"""A local, OpenAI-compatible provider that answers from a SCRIPT, for recording the product walkthrough video.

It serves POST /chat/completions (and /v1/chat/completions) on 127.0.0.1. Each request is matched to a scripted
answer by its system prompt (see ANSWERS in scripted_answers.py); a request no rule matches gets a short neutral
answer and is logged. With --capture <file> every request (system + user prompt) is appended to a JSONL file, so the
answers can be written against the exact prompts the services send.

No model produces any of this: the answers are written by hand for the one walkthrough case (docs/demo-case).
It binds 127.0.0.1 only; pick a port outside 8080-8093 and 8101-8110.

    python3 scripts/video/scripted_llm.py --port 18995 [--capture prompts.jsonl]
"""
import argparse
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scripted_answers  # noqa: E402

LOCK = threading.Lock()
CAPTURE = [None]
MODEL = [os.environ.get("SCRIPTED_LLM_MODEL", "credit-llm")]


def prompts(body):
    system, user = "", ""
    for m in body.get("messages", []) or []:
        content = m.get("content")
        if isinstance(content, list):
            content = "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
        if m.get("role") == "system":
            system += (content or "")
        elif m.get("role") == "user":
            user += (content or "")
    if not system and isinstance(body.get("system"), str):   # an Anthropic-shaped body
        system = body["system"]
    return system, user


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        """The request body, whether sent with a Content-Length or chunked (Spring's RestClient chunks)."""
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            out = b""
            while True:
                size = int(self.rfile.readline().strip().split(b";")[0] or b"0", 16)
                if size == 0:
                    self.rfile.readline()
                    return out
                out += self.rfile.read(size)
                self.rfile.readline()
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        self._send(200, {"ok": True, "model": MODEL[0]})

    def do_POST(self):
        try:
            body = json.loads(self._body().decode() or "{}")
        except Exception:
            body = {}
        system, user = prompts(body)
        key, content = scripted_answers.answer(system, user)
        if CAPTURE[0]:
            with LOCK, open(CAPTURE[0], "a", encoding="utf-8") as f:
                f.write(json.dumps({"rule": key, "system": system, "user": user, "answer": content}) + "\n")
        words = max(1, len(content.split()))
        self._send(200, {
            "id": "chatcmpl-scripted", "object": "chat.completion", "model": MODEL[0],
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": max(1, (len(system) + len(user)) // 4), "completion_tokens": words * 4 // 3,
                      "total_tokens": max(1, (len(system) + len(user)) // 4) + words * 4 // 3},
        })


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18995)
    ap.add_argument("--capture")
    a = ap.parse_args()
    CAPTURE[0] = a.capture
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"scripted provider on 127.0.0.1:{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
