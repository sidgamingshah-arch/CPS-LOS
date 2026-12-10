"""Drive one CREDIT APPLICATION - FULL REVIEW transaction through the platform.

Shared by the two callers that need the same transaction for different reasons:
``seed_showcase`` leaves the drafted CAM in place for demonstration, and
``demo_cbuae_format`` reports the section structure so the output can be compared
with the bank's format 1:1. One code path, so what is demonstrated and what is
verified cannot drift apart.

Everything here goes through the PUBLIC APIs as an analyst would — no direct
database writes — which is what makes the resulting CAM's lineage, citations and
audit trail real rather than asserted.
"""
from __future__ import annotations

import io
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import format_samples as fs  # noqa: E402
from seed_demo import GATEWAY  # noqa: E402

TEMPLATE_KEY = "ca-full-review"

# How long to wait for generation. The offline composer drafts the 26-section
# format in about 20 seconds; a hosted model is slower and rate-limited.
GENERATION_TIMEOUT_SECONDS = 900


class GenerationFailed(RuntimeError):
    """A run could not be started or did not finish.

    A plain exception rather than SystemExit: this is a library called by two
    scripts, and SystemExit derives from BaseException, so it walked straight
    through `seed_showcase`'s error handling and out of the process — which is how
    a failed showcase left a case behind with no CAM and no message about it.
    """


def create_transaction(client: httpx.Client, analyst: dict) -> dict:
    r = client.post(f"{GATEWAY}/api/cases", headers=analyst, json={
        "borrower_name": fs.BORROWER,
        "segment": "corporate", "relationship": "etb", "industry_code": "aviation",
        # The transaction's countries of exposure, primary first. This is the
        # ONLY country field there is — no separate primary, stored or derived.
        "exposure_countries": ["ae", "sa", "eg"],
        "products": ["term_loan", "trade_unfunded", "hedging_psr"],
        "group_proposal": True,
        "borrowers": [fs.SUBSIDIARY]})
    r.raise_for_status()
    case = r.json()
    print(f"transaction: {case['borrower_name']} — exposure "
          f"{'+'.join(c.upper() for c in case['exposure_countries']) or 'none stated'}, "
          f"products {'+'.join(case['products'])}, group of {len(case['borrowers'])}")
    return case


def _party_ids(case: dict) -> dict[str, str]:
    """Map the sample corpus's party names onto this case's party ids."""
    borrowers = case["borrowers"]
    return {"primary": next(b["id"] for b in borrowers if b["is_primary"]),
            "subsidiary": next((b["id"] for b in borrowers if not b["is_primary"]), "")}


def _upload(client: httpx.Client, analyst: dict, case: dict, doctype: str,
            filename: str, text: str, party_id: str) -> bool:
    """One document through the ordinary intake, tagged with its true doctype.

    `party_id` is the field the endpoint declares. This used to send the database
    column's historical name instead, which FastAPI silently drops — so every
    attribution fell through to the classifier's name match and two documents were
    attributed to nobody, which pools them into EVERY party's block: the exact
    cross-contamination per-entity drafting exists to prevent.

    An empty `party_id` is deliberate, not a bug: it files the document against the
    TRANSACTION, which is what a consolidated or market document is.
    """
    data = {"origin": "upload"}
    if party_id:
        data["party_id"] = party_id
    r = client.post(f"{GATEWAY}/api/cases/{case['id']}/documents", headers=analyst,
                    files={"file": (filename, io.BytesIO(text.encode()), "text/plain")},
                    data=data)
    r.raise_for_status()
    doc = r.json()
    if doc["status"] == "quarantined":
        print(f"  !! {filename} quarantined: {doc['quarantine_reason']}")
        return False
    # the auto-tagger proposes a type; assert the true one for a clean run
    if not any(t["doctype_code"] == doctype for t in doc.get("tags", [])):
        client.post(f"{GATEWAY}/api/documents/{doc['id']}/tags", headers=analyst,
                    json={"doctype_code": doctype}).raise_for_status()
    return True


def upload_and_tag(client: httpx.Client, analyst: dict, case: dict) -> int:
    """Upload each source document, tagged and filed against the right party."""
    parties = _party_ids(case)
    primary = parties["primary"]
    tagged = 0
    for doctype, (filename, text) in fs.DOCUMENTS.items():
        # Consolidated and market documents belong to the TRANSACTION and reach
        # every party; only an entity-specific document is filed against a party.
        owner = parties.get(fs.DOCUMENT_PARTY.get(doctype, ""), "")
        tagged += _upload(client, analyst, case, doctype, filename, text, owner)

    # documents that exist once PER ENTITY (a trade licence is issued to one legal
    # entity), which is what exercises the per-entity segregation at all
    for doctype, party, filename, text in fs.PARTY_DOCUMENTS:
        tagged += _upload(client, analyst, case, doctype, filename, text,
                          parties.get(party, ""))

    # The risk-acceptance sheets (ADR-0010). Uploaded like any other document,
    # attributed to a party where the sheet governs that obligor specifically —
    # which is what keeps a guarantor off the borrower's sector parameters.
    for _key, party, filename, text in fs.RAC_SHEETS:
        tagged += _upload(client, analyst, case, "rac_criteria", filename, text,
                          primary if party == "primary" else "")
    print(f"uploaded and tagged {tagged} source documents "
          f"({len(fs.RAC_SHEETS)} of them risk-acceptance sheets, "
          f"{len(fs.PARTY_DOCUMENTS) + len(fs.DOCUMENT_PARTY)} filed against a party)")
    return tagged


def generate(client: httpx.Client, analyst: dict, case: dict) -> dict:
    r = client.post(f"{GATEWAY}/api/runs", headers=analyst,
                    json={"case_id": case["id"], "template_key": TEMPLATE_KEY,
                          "proceed_with_gaps": True,
                          # the format offers a currency choice, so the analyst makes
                          # it here; the audited accounts are USD, the appetite AED
                          "presentation_currency": "aed",
                          "exchange_rates": {"usd": "3.6725"}})
    if r.status_code >= 400:
        raise GenerationFailed(f"run rejected: {r.status_code} {r.text}")
    run_id = r.json()["id"]
    print(f"run {run_id} queued against template '{TEMPLATE_KEY}' — generating…")
    deadline = time.time() + GENERATION_TIMEOUT_SECONDS
    while time.time() < deadline:
        time.sleep(5)
        run = client.get(f"{GATEWAY}/api/runs/{run_id}", headers=analyst).json()
        done = sum(1 for s in run["sections"] if s["status"] in ("complete", "failed", "skipped"))
        print(f"  {run['status']}: {done}/{len(run['sections'])} sections", end="\r")
        if run["status"] in ("complete", "partial", "failed"):
            print()
            return run
    raise GenerationFailed(
        f"generation did not finish within {GENERATION_TIMEOUT_SECONDS}s")
