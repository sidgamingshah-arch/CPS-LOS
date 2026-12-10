#!/usr/bin/env python3
"""Prepares a fresh video stack (scripts/video/run_stack.sh) for record_video.mjs.

1. Two more people for the recording, so every human act in the film is done by an ordinary role-holder: a second
   board-committee member (the second vote) and a credit-administration checker (the second CAD officer). Each is an
   ACTOR_ROLE record through the governed Master-Data engine (config.admin submits, config.checker approves) plus a
   login row in the stack's own config.db, which has no user-admin API (UserSeeder seeds logins at boot only).
2. The book: scripts/seed_demo_data.py, so the workspace, the portfolio and the 360 views are populated.

    python3 scripts/video/prepare_stack.py --data <the run_stack.sh data dir> [--skip-seed]
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PEOPLE = [
    ("board.member", "Board Committee Member", ["BOARD_COMMITTEE", "CREDIT_COMMITTEE"]),
    ("cad.checker", "CAD Checker", ["CAD_OPS", "CREDIT_OPS"]),
]


def call(method, path, body=None, actor="config.admin"):
    req = urllib.request.Request(GW + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Content-Type": "application/json", "X-Actor": actor})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:400]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--skip-seed", action="store_true")
    a = ap.parse_args()

    st, existing = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    have = {r.get("recordKey") for r in existing} if st == 200 and isinstance(existing, list) else set()
    for key, name, roles in PEOPLE:
        if key in have:
            print(f"ACTOR_ROLE {key}: already there")
            continue
        st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                       {"recordKey": key, "jurisdiction": None, "payload": {"displayName": name, "roles": roles}})
        if st not in (200, 201):
            sys.exit(f"submit ACTOR_ROLE {key}: {st} {rec}")
        st, ok = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
        if st not in (200, 201):
            sys.exit(f"approve ACTOR_ROLE {key}: {st} {ok}")
        print(f"ACTOR_ROLE {key}: {', '.join(roles)}")

    db = sqlite3.connect(os.path.join(a.data, "config.db"), timeout=30)
    pw = db.execute("select password_hash from app_users where username='rm.user'").fetchone()
    if not pw:
        sys.exit("config.db holds no rm.user login to copy the shared password from")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    for key, name, _ in PEOPLE:
        if db.execute("select 1 from app_users where username=?", (key,)).fetchone():
            continue
        nid = (db.execute("select coalesce(max(id), 0) + 1 from app_users").fetchone())[0]
        db.execute("insert into app_users (id, active, actor_key, created_at, display_name, password_hash, updated_at, username)"
                   " values (?, 1, ?, ?, ?, ?, ?, ?)", (nid, key, now, name, pw[0], now, key))
        print(f"login {key}")
    db.commit()
    db.close()

    for svc in ("counterparty", "origination", "risk", "decision", "limits", "workflow", "portfolio"):
        call("POST", f"/{svc}/api/governance/rbac/cache/invalidate")

    for key, _, _ in PEOPLE:
        req = urllib.request.Request(GW + "/config/api/auth/login", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"username": key, "password": "Helix@2026"}).encode())
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"sign-in {key}: roles {json.loads(r.read()).get('roles')}")

    if not a.skip_seed:
        subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "seed_demo_data.py")], check=True, cwd=ROOT)

    # The book seeder also queues work items on placeholder subjects (no deal behind them, refs "DEMO-..."): they
    # would sit at the top of every inbox in the film, so they are withdrawn here.
    refs = [f"DEMO-RR-{i}" for i in range(1, 7)] + [f"DEMO-Q-{i}" for i in (1, 2)] + [f"DEMO-DLG-{i}" for i in (1, 2)]
    for ref in refs:
        st, items = call("GET", f"/workflow/api/tasks/subject?ref={ref}", actor="rm.user")
        for it in items if st == 200 and isinstance(items, list) else []:
            if it.get("status") in ("COMPLETED", "WITHDRAWN", "CANCELLED"):
                continue
            st, _ = call("POST", f"/workflow/api/tasks/{it.get('taskRef')}/withdraw", {"reason": "Not part of this book"},
                         actor="workflow.seed")
            print(f"withdrew {it.get('taskRef')} ({ref}): {st}")


if __name__ == "__main__":
    main()
