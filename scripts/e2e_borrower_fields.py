#!/usr/bin/env python3
"""
Borrower basic-details capture — e2e (round-4 Wave 4C).

The counterparty create screen collects an owning Relationship Manager (RM) and an optional
borrower-GROUP tag. Both used to be dropped on the direct-create path (the DTO had no field for
them); this proves they now persist end-to-end:

  1. Creating a borrower WITH rmId + groupTag persists the RM and find-or-creates + tags the group
     (GET returns rmId == supplied and a non-null groupId).
  2. Omitting rmId defaults the owning RM to the creating actor (the maker owns coverage).
  3. Re-using the SAME group tag (case-insensitively) re-uses the SAME group id — find-or-create,
     not a duplicate group per borrower.

Against the gateway on :8080. Self-contained (creates its own borrowers).
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def base(name, extra):
    d = {"legalName": name, "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
         "sector": "MANUFACTURING", "country": "IN"}
    d.update(extra)
    return d


print("== 1. Create WITH rmId + groupTag: both persist ==")
st, cp1 = call("POST", "/counterparty/api/counterparties",
               base("Borrower Fields One Ltd", {"rmId": "rm.head", "groupTag": "MERIDIAN_GROUP"}),
               actor="rm.user")
cp1 = must(st, cp1, "create cp1")
check("create response carries the supplied RM", cp1.get("rmId") == "rm.head", str(cp1.get("rmId")))
check("create response carries a tagged group id", cp1.get("groupId") is not None, str(cp1.get("groupId")))

st, got1 = call("GET", f"/counterparty/api/counterparties/{cp1['id']}")
got1 = must(st, got1, "get cp1")
check("GET persists the RM", got1.get("rmId") == "rm.head", str(got1.get("rmId")))
check("GET persists the group id", got1.get("groupId") is not None, str(got1.get("groupId")))
group_id = got1.get("groupId")

print("== 2. Omit rmId: owning RM defaults to the creating actor ==")
st, cp2 = call("POST", "/counterparty/api/counterparties",
               base("Borrower Fields Two Ltd", {}), actor="rm.senior")
cp2 = must(st, cp2, "create cp2")
check("rmId defaults to the creating actor when blank", cp2.get("rmId") == "rm.senior", str(cp2.get("rmId")))
check("no group when no tag supplied", cp2.get("groupId") is None, str(cp2.get("groupId")))

print("== 3. Same group tag (case-insensitive) re-uses the same group ==")
st, cp3 = call("POST", "/counterparty/api/counterparties",
               base("Borrower Fields Three Ltd", {"rmId": "rm.head", "groupTag": "meridian_group"}),
               actor="rm.user")
cp3 = must(st, cp3, "create cp3")
check("re-using the group tag re-uses the same group id (find-or-create, not duplicate)",
      cp3.get("groupId") == group_id, f"{cp3.get('groupId')} vs {group_id}")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
