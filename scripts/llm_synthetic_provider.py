#!/usr/bin/env python3
"""
A local, OpenAI-compatible SYNTHETIC provider for the recorded-provider lane's record step
(KNOWN-DEFECTS D5, docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md U3/U4).

No real model credentials exist in this environment, and a cassette must never claim to come from a
model that did not produce it. This server is what a record step can call instead. It serves
POST /chat/completions with e2e_llm's mock content per capability (routed by the `capability=` marker
the services put in their system prompts):

  --shape mock   the bare mock content — exactly what the parsers expect.  Record with
                 HELIX_LLM_CASSETTE_ORIGIN=MOCK.
  --shape real   the same content wrapped the way chat models commonly answer: a lead-in line and a
                 closing caveat around prose, JSON inside a ```json fence after a lead-in sentence, a
                 label with a trailing full stop (scope §8.1). Record with
                 HELIX_LLM_CASSETTE_ORIGIN=SYNTHETIC_REAL_SHAPED and the note it prints.

Neither shape is a model's output, so a lane on either one proves the MECHANISM and exercises the
parsers on those shapes; it never closes D5a, which needs a REAL_PROVIDER recording (U4, the owner's
key and consent). It binds 127.0.0.1 only. Choose a port outside 8080-8093 and 8101-8110.

    python3 scripts/llm_synthetic_provider.py --port 18991 --shape real
"""
import argparse
import os
import sys
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_llm  # noqa: E402  (its __main__ guard keeps the suite from running on import)

RESERVED = set(range(8080, 8094)) | set(range(8101, 8111))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--shape", choices=("mock", "real"), default="real")
    a = ap.parse_args()
    if a.port in RESERVED:
        raise SystemExit(f"port {a.port} belongs to the shared stack or the built-in modules; pick another")
    e2e_llm.MOCK_SHAPE[0] = a.shape
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), e2e_llm.MockLLMHandler)
    origin = "SYNTHETIC_REAL_SHAPED" if a.shape == "real" else "MOCK"
    note = e2e_llm.REAL_SHAPED_NOTE if a.shape == "real" else "mock:llm_synthetic_provider --shape mock"
    print(f"synthetic provider (shape={a.shape}) on http://127.0.0.1:{a.port} — POST /chat/completions")
    print("record against it with:")
    print(f"  HELIX_LLM_PROVIDER=openai HELIX_LLM_BASE_URL=http://127.0.0.1:{a.port} HELIX_LLM_API_KEY=unused \\")
    print("  HELIX_LLM_CASSETTE_ENABLED=true HELIX_LLM_CASSETTE_MODE=record HELIX_LLM_CASSETTE_DIR=<dir> \\")
    print(f"  HELIX_LLM_CASSETTE_ORIGIN={origin} HELIX_LLM_CASSETTE_MODEL_LABEL=synthetic-{a.shape} \\")
    print(f"  HELIX_LLM_CASSETTE_NOTE='{note}'", flush=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        t.join()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
