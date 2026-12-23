#!/usr/bin/env python3
"""
e2e_jurisdiction_availability — U1a, the JURISDICTION_AVAILABILITY master (the governed onboarding flag).

One GLOBAL record per jurisdiction profile, key the profile code, payload exactly {onboarding: boolean}. A profile whose
ACTIVE record says onboarding:false is not offered on the onboarding screens (frontend onboarding-shared.tsx); a profile
with no record is offered. It blocks nothing at the API. Gateway-driven against the running stack:

  1. The validator's 400s: a key naming no profile, a non-boolean onboarding, an extra key, a missing key.
  2. A submit carrying a jurisdiction is 400, through /masters/{type} and through /masters/{type}/bulk.
  3. Maker = checker is 403 (the record stays PENDING; then rejected).
  4. The seeded posture: AE-CBUAE and BH-CBB {onboarding:false}, ACTIVE, global, seeded (seed.maker); no IN-RBI record.
  5. A maker-checker toggle of BH-CBB to true appears in the list; restored to false in finally.
  6. The seeded payloads, re-submitted through the API, pass the validator (then rejected; nothing left pending).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, msg  # noqa: E402

TYPE = "JURISDICTION_AVAILABILITY"
MAKER, CHECKER = "u1a.maker.cfg", "u1a.checker.cfg"


def submit(key, payload, jurisdiction=None, actor=MAKER):
    return call("POST", f"/config/api/masters/{TYPE}", {"recordKey": key, "jurisdiction": jurisdiction,
                                                        "payload": payload}, actor=actor)


def reject(rec_id):
    return call("POST", f"/config/api/masters/records/{rec_id}/reject", {"reason": "test record"}, actor=CHECKER)


def approve(rec_id, actor=CHECKER):
    return call("POST", f"/config/api/masters/records/{rec_id}/approve", actor=actor)


def refused(label, key, payload, jurisdiction=None, needle=None):
    st, b = submit(key, payload, jurisdiction)
    ok = st == 400 and f"{TYPE} '{key}'" in msg(b) and (needle is None or needle.lower() in msg(b).lower())
    check(f"{label} is 400, naming the record" + (f" ({needle})" if needle else ""), ok, (st, msg(b)[:300]))
    if st == 200 and isinstance(b, dict) and b.get("id"):
        reject(b["id"])


def records():
    st, rows = call("GET", f"/config/api/masters/{TYPE}")
    return {r["recordKey"]: r for r in rows} if st == 200 and isinstance(rows, list) else None


def pending_mine():
    st, rows = call("GET", "/config/api/masters/queue/pending")
    if st != 200 or not isinstance(rows, list):
        return None
    return [r for r in rows if r.get("masterType") == TYPE]


def run(_provider=None):
    st, profiles = call("GET", "/config/api/jurisdictions")
    codes = sorted(p["code"] for p in profiles) if st == 200 and isinstance(profiles, list) else []
    check("the jurisdiction profiles are readable (IN-RBI, AE-CBUAE and BH-CBB among them)",
          {"IN-RBI", "AE-CBUAE", "BH-CBB"} <= set(codes), codes)

    print("\n== 1. the validator ==")
    refused("a key that names no jurisdiction profile", "ZZ-NOWHERE", {"onboarding": True}, needle="not a jurisdiction profile")
    refused("a key padded with spaces (the screens match the key exactly)", "BH-CBB ", {"onboarding": False},
            needle="spaces around it")
    refused("a non-boolean onboarding", "BH-CBB", {"onboarding": "yes"}, needle="true or false")
    refused("an extra key", "BH-CBB", {"onboarding": True, "note": "x"}, needle="exactly {onboarding}")
    refused("a missing onboarding key", "BH-CBB", {}, needle="onboarding")

    print("\n== 2. global only ==")
    refused("a record for a jurisdiction (/masters/{type})", "BH-CBB", {"onboarding": True}, jurisdiction="BH-CBB",
            needle="no jurisdiction")
    st, b = call("POST", f"/config/api/masters/{TYPE}/bulk",
                 [{"recordKey": "BH-CBB", "jurisdiction": "IN-RBI", "payload": {"onboarding": True}}], actor=MAKER)
    check("a bulk row for a jurisdiction is 400, naming the record", st == 400 and f"{TYPE} 'BH-CBB'" in msg(b),
          (st, msg(b)[:300]))
    if st == 200 and isinstance(b, list):
        for r in b:
            reject(r.get("id"))

    print("\n== 3. maker = checker ==")
    st, rec = submit("BH-CBB", {"onboarding": False})
    if check("a well-formed record is accepted for approval", st == 200 and isinstance(rec, dict) and rec.get("id"),
             (st, msg(rec)[:200])):
        st2, b2 = approve(rec["id"], actor=MAKER)
        mine = pending_mine() or []
        check("the maker approving their own record is 403 and it stays PENDING",
              st2 == 403 and any(r.get("id") == rec["id"] for r in mine), (st2, msg(b2)[:200]))
        reject(rec["id"])

    print("\n== 4. the seeded posture ==")
    recs = records()
    check("the records are readable", recs is not None)
    recs = recs or {}
    for code in ("AE-CBUAE", "BH-CBB"):
        r = recs.get(code) or {}
        check(f"{code}: seeded ACTIVE, global, {{onboarding: false}}",
              r.get("status") == "ACTIVE" and r.get("jurisdiction") is None and r.get("payload") == {"onboarding": False},
              {k: r.get(k) for k in ("status", "jurisdiction", "payload", "maker", "version")})
        st, hist = call("GET", f"/config/api/masters/{TYPE}/{code}/history")
        first = min(hist, key=lambda x: x.get("version", 0)) if st == 200 and isinstance(hist, list) and hist else {}
        check(f"{code}: its first version was seeded (seed.maker) with {{onboarding: false}}",
              first.get("maker") == "seed.maker" and first.get("payload") == {"onboarding": False},
              (st, {k: first.get(k) for k in ("maker", "payload", "version")}))
    check("IN-RBI has no record (an absent record means the jurisdiction is offered)", "IN-RBI" not in recs,
          sorted(recs))

    print("\n== 5. a maker-checker toggle of BH-CBB ==")
    toggled = False
    try:
        st, rec = submit("BH-CBB", {"onboarding": True})
        st2, b2 = approve(rec["id"]) if st == 200 and isinstance(rec, dict) and rec.get("id") else (None, None)
        toggled = st2 == 200
        check("BH-CBB {onboarding: true}: submitted by one person and approved by another", st == 200 and st2 == 200,
              (st, msg(rec)[:200], st2, msg(b2)[:200]))
        now = (records() or {}).get("BH-CBB") or {}
        check("the list now shows BH-CBB {onboarding: true}", now.get("payload") == {"onboarding": True}, now.get("payload"))
    finally:
        if toggled or ((records() or {}).get("BH-CBB") or {}).get("payload") != {"onboarding": False}:
            st, rec = submit("BH-CBB", {"onboarding": False})
            st2 = approve(rec["id"])[0] if st == 200 and isinstance(rec, dict) and rec.get("id") else None
        back = (records() or {}).get("BH-CBB") or {}
        check("BH-CBB is restored to {onboarding: false}", back.get("payload") == {"onboarding": False}, back.get("payload"))

    print("\n== 6. the seeded payloads pass the validator ==")
    for code in ("AE-CBUAE", "BH-CBB"):
        st, rec = submit(code, {"onboarding": False})
        check(f"{code}: the seeded payload, re-submitted through the API, is accepted", st == 200, (st, msg(rec)[:200]))
        if st == 200 and isinstance(rec, dict) and rec.get("id"):
            reject(rec["id"])
    left = pending_mine()
    check("nothing of this type is left pending", left == [], left)


if __name__ == "__main__":
    H.main_with("e2e_jurisdiction_availability", run)
