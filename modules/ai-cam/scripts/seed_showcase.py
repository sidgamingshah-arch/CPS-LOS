"""Seed ONE showcase transaction with its CAM already drafted, for demonstration.

    python scripts/run_stack.py            # shell 1
    python scripts/seed_cbuae_format.py    # the bank's format
    python scripts/seed_showcase.py        # this script

WHY THIS EXISTS. The workspace, the conversational editor, named versions, the
diff view and the DOCX/PDF export all operate on a *drafted* CAM. Opening the
product on an empty database shows none of them: a first-time viewer has to
create a transaction, find documents to upload and wait for a generation before
there is anything to look at. One transaction that is already drafted makes the
whole downstream half of the product reachable on first load.

WHAT IT IS NOT. It is not a fixture written into the database. It creates a real
transaction, uploads the illustrative source documents, and runs the ordinary
generation pipeline — so the CAM it leaves behind has a real run behind it, a real
`resolution` snapshot, real extracted facts, real figure-level citations, a real
policy assessment and a contiguous audit chain. Hand-writing those rows would put
a memo on screen whose evidence panel, lineage view and gap trailer were all
assertions nobody could stand behind, and whose "Regenerate section" button would
404. The couplings are the argument, not the convenience.

WHAT IS DUMMY is the DATA: the obligor, its group, its documents and its figures
are invented (see ``format_samples``). Everything the platform then says about
them is genuine, including the disclosures — the offline composer identifies
itself as ``mock-cam-composer-v1`` on the run page, the exports carry the model
and provider that wrote them, and the gap trailer names the figures that could
not be traced. A showcase that hid those would be misrepresenting the product.

Idempotent: run it twice and the second run prints the existing links rather than
creating a second copy.
"""
from __future__ import annotations

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import format_samples as fs  # noqa: E402
from format_run import (GenerationFailed, create_transaction,  # noqa: E402
                        generate, upload_and_tag)
from seed_demo import GATEWAY, login  # noqa: E402

# The analyst the showcase belongs to. Own-scoped roles see only their own
# transactions, so the CAM is readable by this user and nobody else — which is the
# product's ordinary behaviour and not a demonstration compromise.
SHOWCASE_ANALYST = "analyst1"


def find_existing(client: httpx.Client, analyst: dict) -> tuple[dict, str] | None:
    """The showcase transaction AND its CAM, if this script has already finished.

    Matched on the borrower name rather than a marker column: a `showcase` flag on
    the case model would be demonstration scaffolding inside the product, which is
    exactly what this script exists to avoid. The name is the identity.

    A case with no CAM does NOT count as done, and that is the whole point of
    returning the pair. Matching on the name alone made every later run print
    "showcase transaction ready" and exit 0 after a generation had failed — the one
    situation where the operator most needs to be told otherwise. It also picked the
    NEWEST same-named case (the list is ordered by creation date), so a second
    attempt adopted the broken one and the drafted one was never found again.
    """
    r = client.get(f"{GATEWAY}/api/cases", headers=analyst)
    r.raise_for_status()
    matches = [c for c in r.json() if c.get("borrower_name") == fs.BORROWER]
    for case in matches:                      # newest first, per the API's ordering
        cam_id = latest_cam_id(client, analyst, case)
        if cam_id:
            return case, cam_id
    return None


def latest_cam_id(client: httpx.Client, analyst: dict, case: dict) -> str:
    r = client.get(f"{GATEWAY}/api/runs", headers=analyst, params={"case_id": case["id"]})
    r.raise_for_status()
    for run in r.json():
        if run.get("cam_id"):
            return run["cam_id"]
    return ""


def links(case: dict, cam_id: str) -> None:
    """The ready banner. Only ever called with a CAM — the no-CAM path is a failure
    and says so, rather than printing "ready" with one line missing."""
    print()
    print("showcase transaction ready:")
    print(f"  transaction   {GATEWAY}/cases/{case['id']}")
    print(f"  drafted CAM   {GATEWAY}/cams/{cam_id}")
    print("                open it to read the memo, edit inline, ask the assistant to "
          "rewrite a section, or export it")
    print()
    print(f"  sign in as {SHOWCASE_ANALYST}. The obligor, its documents and every figure in "
          "them are illustrative.")


def main() -> int:
    with httpx.Client(timeout=180.0) as client:
        try:
            analyst = login(client, SHOWCASE_ANALYST)
        except httpx.ConnectError:
            return _fail("gateway not reachable — start the stack first: "
                         "python scripts/run_stack.py")
        except httpx.HTTPStatusError as exc:
            return _fail(f"could not sign in as {SHOWCASE_ANALYST}: {exc}")

        existing = find_existing(client, analyst)
        if existing:
            case, cam_id = existing
            print(f"showcase transaction already drafted ({case['id']}) — leaving it alone")
            links(case, cam_id)
            return 0

        try:
            case = create_transaction(client, analyst)
            upload_and_tag(client, analyst, case)
            run = generate(client, analyst, case)
        except (httpx.HTTPError, GenerationFailed) as exc:
            return _fail(f"showcase seeding failed: {exc}")
        if not run.get("cam_id"):
            # The transaction and its documents are still worth keeping: the run
            # page shows exactly which sections failed, which is more useful than
            # an empty database and a message. But this is a FAILURE — it must not
            # print the ready banner, and it must exit non-zero so the caller does
            # not record the step as done.
            return _fail(f"generation finished '{run['status']}' with no CAM. The "
                         f"transaction is still there: {GATEWAY}/runs/{run['id']} — "
                         f"delete the case and re-run once the cause is fixed.")
        links(case, run["cam_id"])
        return 0


def _fail(message: str) -> int:
    print(f"!! {message}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
