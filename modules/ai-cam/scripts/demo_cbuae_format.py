"""Generate a CREDIT APPLICATION - FULL REVIEW end to end and show its structure.

Assumes a running stack with the format loaded:

    python scripts/run_stack.py            # shell 1
    python scripts/seed_cbuae_format.py    # the bank's format
    python scripts/demo_cbuae_format.py    # this script

VERIFICATION, not seeding. It drives the same transaction as ``seed_showcase``
through the same code path (``format_run``) and then prints the section structure
so the output can be compared with the bank's format 1:1, and writes the whole
memo to ``format_demo_cam.md`` for reading. Use ``seed_showcase`` to leave a
drafted CAM in place for demonstration; use this to check the shape is right.
"""
from __future__ import annotations

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

from format_run import create_transaction, generate, upload_and_tag  # noqa: E402
from seed_demo import GATEWAY, login  # noqa: E402








def report(client: httpx.Client, analyst: dict, run: dict) -> None:
    if not run.get("cam_id"):
        raise SystemExit(f"no CAM produced (run {run['status']})")
    cam = client.get(f"{GATEWAY}/api/cams/{run['cam_id']}", headers=analyst).json()
    print(f"\n=== {cam['title']} — {len(cam['sections'])} sections ===\n")
    # part headings come off the CAM itself (template configuration carried through
    # the run), which is exactly what the DOCX/PDF exporters render from
    md = [f"# {cam['title']}"]
    part = None
    for s in cam["sections"]:
        label = (s.get("part") or "").strip()
        if label != part:
            if label:
                print(f"\n--- {label} ---")
                md.append(f"# {label}")
            else:
                print("\n--- (no part) ---")
            part = label
        words = len((s.get("content") or "").split())
        print(f"  {s['section_code']:34} {s['name']:48} {words:5} words")
        md.append(f"## {s['name']}\n\n{s.get('content') or ''}")
    print(f"\nmaster versions snapshotted: {run['master_versions']}")
    Path("format_demo_cam.md").write_text("\n\n".join(md) + "\n")
    print("\nfull memo written to format_demo_cam.md")


def main() -> None:
    with httpx.Client(timeout=120.0) as client:
        analyst = login(client, "analyst1")
        case = create_transaction(client, analyst)
        upload_and_tag(client, analyst, case)
        run = generate(client, analyst, case)
        report(client, analyst, run)


if __name__ == "__main__":
    main()
