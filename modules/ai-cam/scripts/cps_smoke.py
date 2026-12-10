"""Smoke test of AI CAM embedded in CPS, through its gateway, as a CPS actor.

    modules/ai-cam/cps-run.sh start
    modules/ai-cam/.venv/bin/python modules/ai-cam/scripts/cps_smoke.py [--gateway URL]
        [--actor analyst.user] [--doc PATH ...]

The reference call sequence of scripts/e2e_demo.py (AC-2), condensed, against the
platform's SHIPPED configuration and the offline model: create a case, upload
documents, start a run, poll it to completion, read the memo's sections. Every
call carries `X-Actor` and no token, as CPS sends it (CPS_EMBEDDED=1). It also
checks what embedding must not change: without X-Actor a call is refused, an
analyst sees only their own case, and the audit trail names the CPS actor.

Exits 0 only when every check holds.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[3]
DEMO_DOCS = REPO / "docs" / "demo-case" / "documents"
DEFAULT_DOCS = [DEMO_DOCS / "01_Audited_Financial_Statements_FY2025.pdf",
                DEMO_DOCS / "06_Facility_Term_Sheet_CPs_and_Covenants.pdf"]
TEMPLATE_KEY = "ca-full-review"     # the shipped CREDIT APPLICATION - FULL REVIEW
RUN_TIMEOUT_SECONDS = 600

_checks: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        print(f"  FAIL {message}")
        sys.exit(1)
    print(f"  ok   {message}")
    _checks.append(message)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--gateway", default=os.environ.get(
        "CAM_BASE_URL", f"http://127.0.0.1:{os.environ.get('CAM_GATEWAY_PORT') or 8092}"))
    parser.add_argument("--actor", default="analyst.user")
    parser.add_argument("--doc", action="append", type=Path, default=None)
    args = parser.parse_args()
    gw, actor = args.gateway.rstrip("/"), args.actor
    docs = args.doc or DEFAULT_DOCS
    me = {"X-Actor": actor}

    # trust_env=False: these calls are to this host, never through a proxy
    with httpx.Client(base_url=gw, timeout=120.0, trust_env=False) as c:
        print(f"AI CAM smoke test through {gw} as X-Actor: {actor}")

        r = c.get("/health")
        check(r.status_code == 200 and r.json()["status"] == "ok",
              f"GET /health -> {r.status_code} {r.json().get('services')}")
        check(r.json().get("cps_embedded") is True, "gateway reports CPS embedded mode")

        r = c.get("/api/cases")
        check(r.status_code == 401, f"GET /api/cases with no X-Actor and no token -> {r.status_code}")

        r = c.get("/api/auth/me", headers=me)
        check(r.status_code == 200 and r.json()["username"] == actor
              and r.json()["roles"] == ["analyst"],
              f"GET /api/auth/me -> {r.status_code} {r.json().get('username')} "
              f"roles={r.json().get('roles')} source={r.json().get('source')}")

        r = c.post("/api/cases", headers=me, json={
            "borrower_name": "Kestrel Auto Forgings Pvt Ltd",
            "segment": "corporate", "relationship": "ntb",
            "industry_code": "auto_components", "review_type": "ntb",
            "products": ["term_loan"]})
        check(r.status_code == 201, f"POST /api/cases -> {r.status_code}"
              + ("" if r.status_code == 201 else f" {r.text[:300]}"))
        case = r.json()
        print(f"       case {case['id']} '{case['borrower_name']}' status={case['status']}")

        for path in docs:
            with open(path, "rb") as fh:
                r = c.post(f"/api/cases/{case['id']}/documents", headers=me,
                           files={"file": (path.name, fh, "application/pdf")},
                           data={"origin": "upload"})
            check(r.status_code == 201, f"POST /api/cases/{{id}}/documents {path.name} -> "
                                        f"{r.status_code}" + ("" if r.status_code == 201
                                                              else f" {r.text[:300]}"))
            doc = r.json()
            tags = [f"{t['doctype_code']}({t.get('confidence')})" for t in doc.get("tags", [])]
            print(f"       document {doc['id']} status={doc['status']} "
                  f"chars={doc.get('char_count', doc.get('extracted_chars'))} tags={tags}")

        r = c.post("/api/runs", headers=me, json={"case_id": case["id"],
                                                  "template_key": TEMPLATE_KEY,
                                                  "proceed_with_gaps": True})
        check(r.status_code == 202, f"POST /api/runs template={TEMPLATE_KEY} -> {r.status_code}"
              + ("" if r.status_code == 202 else f" {r.text[:300]}"))
        run = r.json()
        started = time.monotonic()
        while run["status"] in ("queued", "running"):
            if time.monotonic() - started > RUN_TIMEOUT_SECONDS:
                check(False, f"run {run['id']} still {run['status']} after {RUN_TIMEOUT_SECONDS}s")
            time.sleep(2.0)
            run = c.get(f"/api/runs/{run['id']}", headers=me).json()
        states: dict[str, int] = {}
        for s in run["sections"]:
            states[s["status"]] = states.get(s["status"], 0) + 1
        check(run["status"] in ("complete", "partial") and run.get("cam_id"),
              f"run {run['id']} -> status={run['status']} in "
              f"{time.monotonic() - started:.0f}s, sections {states}, "
              f"model={run.get('model_identity')}")

        r = c.get(f"/api/cams/{run['cam_id']}", headers=me)
        check(r.status_code == 200, f"GET /api/cams/{{cam_id}} -> {r.status_code}")
        cam = r.json()
        sections = cam["sections"]
        drafted = [s for s in sections if (s.get("content") or "").strip()]
        check(len(drafted) > 0, f"memo {cam['id']}: {len(sections)} sections, "
                                f"{len(drafted)} with content")
        sample = next((s for s in drafted if s["section_code"] == "financial_analysis"),
                      drafted[0])
        snippet = " ".join(sample["content"].split())[:400]
        print(f"       section '{sample['section_code']}' ({sample.get('name')}): {snippet}…")

        # identity: own-record scoping and the role mapping hold for CPS actors
        r = c.get(f"/api/cases/{case['id']}", headers={"X-Actor": "analyst.other"})
        check(r.status_code in (403, 404),
              f"another analyst (analyst.other) reading the case -> {r.status_code}")
        r = c.get(f"/api/cases/{case['id']}",
                  headers={"X-Actor": "credit.officer", "X-CPS-Roles": "CREDIT_OFFICER"})
        check(r.status_code == 200,
              f"X-CPS-Roles CREDIT_OFFICER (-> reviewer) reading the case -> {r.status_code}")

        # the audit trail records the CPS actor as the actor of record
        r = c.get("/api/audit/events", headers=me, params={"case_id": case["id"]})
        check(r.status_code == 200, f"GET /api/audit/events?case_id -> {r.status_code}")
        body = r.json()
        events = body if isinstance(body, list) else body.get("items", body.get("events", []))
        mine = [e for e in events if e["actor"] == actor]
        actions = sorted({e["action"] for e in mine})
        check(any(e["action"].startswith("case.") for e in mine)
              and any(e["action"].startswith("run.") for e in mine),
              f"audit: {len(events)} events for the case, {len(mine)} with actor={actor}: "
              f"{actions}")
        roles = sorted({tuple(e.get("actor_roles") or []) for e in mine})
        check(roles == [("analyst",)], f"audit actor_roles for {actor}: {roles}")

        # ADR-0054: CPS's figures of record as a structured run input
        text = ("CPS figures of record for SMOKE-1 (smoke borrower).\n"
                "Revenue INR 6,840,000,000.\nEBITDA INR 1,340,000,000.\n")
        import hashlib
        text_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        reason = "rendered by CPS from its figures of record (deterministic); no model drafts this section"
        r = c.post("/api/runs", headers=me, json={
            "case_id": case["id"], "template_key": TEMPLATE_KEY, "proceed_with_gaps": True,
            "cps_input": {"source": "CPS smoke", "reference": "SMOKE-1", "package_sha256": "0" * 64,
                          "text": text, "text_sha256": text_sha, "package": {},
                          "skip": [{"section_code": "p2_risk_rating", "reason": reason}]}})
        check(r.status_code == 202, f"POST /api/runs with cps_input -> {r.status_code}"
              + ("" if r.status_code == 202 else f" {r.text[:300]}"))
        run = r.json()
        ack = run.get("cps_input") or {}
        check(ack.get("text_sha256") == text_sha and ack.get("package_sha256") == "0" * 64
              and ack.get("skipped") == ["p2_risk_rating"], f"cps_input acknowledged: {ack}")
        started = time.monotonic()
        while run["status"] in ("queued", "running"):
            if time.monotonic() - started > RUN_TIMEOUT_SECONDS:
                check(False, f"cps run {run['id']} still {run['status']} after {RUN_TIMEOUT_SECONDS}s")
            time.sleep(2.0)
            run = c.get(f"/api/runs/{run['id']}", headers=me).json()
        by = {s["section_code"]: s for s in run["sections"]}
        check(by["p2_risk_rating"]["status"] == "skipped" and by["p2_risk_rating"]["skip_reason"] == reason,
              "the listed section is skipped with CPS's reason")
        drafted_cps = [s for s in run["sections"] if s.get("kind") == "initial"
                       and s.get("status") == "complete" and "drafted_offline" in (s.get("cps") or {})]
        check(drafted_cps, f"{len(drafted_cps)} drafted section(s) carry the module's own model record")

    print(f"\nCPS SMOKE PASSED ({len(_checks)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
