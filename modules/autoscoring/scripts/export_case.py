#!/usr/bin/env python3
"""Export one case as JSON.

Delegates to api.view.case_payload — the same builder the live app uses. This file
used to contain a second implementation of the payload shape; keeping two in step
by hand is a losing game, and they had already drifted.

  python3 scripts/export_case.py            # writes web/case-data.json
  python3 scripts/export_case.py --stdout
"""
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from build_frontend import snapshot_payload  # noqa: E402


def build(manual: bool = False) -> dict:
    """Kept for the tests that import it; `manual` is no longer meaningful here
    because the payload comes from persisted state rather than a live run."""
    return snapshot_payload()


def main(argv):
    data = build()
    payload = json.dumps(data, indent=2, sort_keys=True)
    if "--stdout" in argv:
        print(payload)
        return 0
    out_dir = os.path.join(ROOT, "web")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "case-data.json")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(payload)
    print("wrote %s (%.1f KB)" % (path, len(payload) / 1024))
    print("what-if probes: %d engine calls"
          % sum(len(v) for v in data["whatif"].values()))
    print("web candidates: %d" % len(data.get("web_candidates") or []))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
