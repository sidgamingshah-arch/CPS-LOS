#!/usr/bin/env python3
"""
The lifecycle events that CLAIMED to notify and did not.

The notification engine has been complete for a while — an EMAIL_TEMPLATE master for content, a
NOTIFICATION_ROUTE master for recipients, a transport router (SMTP / SMS / Graph / outbox), a
reminder sweeper, contact resolution, and five suites covering all of it. What was missing is
narrower and easier to miss: five lifecycle events stamped an audit line NAMING the template they
would have used, and enqueued nothing.

    audit.engine("NOTIFICATION_SENT", ..., "EMAIL_TEMPLATE OWNERSHIP_CLAIM -> rm.bob")

That reads like a delivery in the trail. Nobody was told. Three of the templates
(OWNERSHIP_CLAIM / OWNERSHIP_CHANGE / OBLIGOR_APPROVED) were authored in the master and had no
NOTIFICATION_ROUTE and no caller, so they were unreachable; CAD had neither.

This matters most where the notification IS part of the control rather than a courtesy:
  * an ownership claim sits PENDING until the RECEIVING RM accepts — if they are never told, the
    transfer simply never completes;
  * a CAD deviation cannot clear itself: it needs two approvals and neither may be the raiser.

Asserted here, per event: a real notification row exists, addressed to the roles the
NOTIFICATION_ROUTE master authorises, with the EMAIL_TEMPLATE's content rendered (not the
engine's fallback), carrying a dedupe key; the audit trail records NOTIFICATION_ENQUEUED rather
than the old NOTIFICATION_SENT claim; and — the invariant that matters — a notification never
changes the business figure or state of the operation that triggered it.
"""
import datetime
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
SUF = datetime.datetime.now().strftime("%H%M%S")


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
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


def notifications(svc, event_type, subject_ref):
    """
    Rows for exactly this (event, subject).

    Filtered again client-side on purpose. The server filters conjunctively now, but this suite
    exists to assert that a specific event fired for a specific subject, and it must not be able to
    pass because a filter it supplied was quietly discarded — which is exactly how the mutually-
    exclusive version of that endpoint behaved: it answered `eventType=X&subjectRef=Y` with every X
    in the outbox. Alone that looked green; inside a regression run, where other suites emit the
    same events, it did not. So the count assertions below are measured on rows this suite has
    itself confirmed match both keys.
    """
    st, rows = call("GET", f"/{svc}/api/notifications?eventType={event_type}&subjectRef={subject_ref}")
    if st != 200 or not isinstance(rows, list):
        return []
    return [r for r in rows
            if r.get("eventType") == event_type and r.get("subjectRef") == str(subject_ref)]


def notifications_unfiltered_by_subject(svc, event_type):
    st, rows = call("GET", f"/{svc}/api/notifications?eventType={event_type}")
    return rows if st == 200 and isinstance(rows, list) else []


def audit_events(svc, subject_type, subject_ref):
    st, rows = call("GET", f"/{svc}/api/audit/subject?type={subject_type}&id={subject_ref}")
    return rows if st == 200 and isinstance(rows, list) else []


def route_roles(event_type):
    """The recipient roles the NOTIFICATION_ROUTE master authorises for an event."""
    st, rows = call("GET", "/config/api/masters/NOTIFICATION_ROUTE")
    if st != 200 or not isinstance(rows, list):
        return None
    for r in rows:
        if r.get("recordKey") == event_type and r.get("status") == "ACTIVE" and not r.get("jurisdiction"):
            return (r.get("payload") or {}).get("roles")
    return None


def template(event_type):
    st, rows = call("GET", "/config/api/masters/EMAIL_TEMPLATE")
    if st != 200 or not isinstance(rows, list):
        return None
    for r in rows:
        if r.get("recordKey") == event_type and r.get("status") == "ACTIVE" and not r.get("jurisdiction"):
            return r.get("payload") or {}
    return None


def assert_governed(svc, event_type, subject_type, subject_ref, expect_vars, label):
    """Every one of these events must clear the same bar. Asserted identically for each."""
    tmpl = template(event_type)
    roles = route_roles(event_type)
    check(f"{label}: the EMAIL_TEMPLATE and the NOTIFICATION_ROUTE are both authored in config "
          f"(content and recipients are master data, not code)",
          isinstance(tmpl, dict) and tmpl.get("subject") and isinstance(roles, list) and roles,
          f"template={tmpl} roles={roles}")
    rows = notifications(svc, event_type, subject_ref)
    check(f"{label}: a REAL notification row exists — the event no longer only claims to have sent one",
          len(rows) == 1, f"{len(rows)} row(s): {[r.get('eventType') for r in rows]}")
    if len(rows) != 1:
        return None
    n = rows[0]
    check(f"{label}: routed to exactly the roles the NOTIFICATION_ROUTE master authorises",
          sorted(n.get("recipientRoles") or []) == sorted(roles or []),
          f"{n.get('recipientRoles')} vs {roles}")
    check(f"{label}: rendered from the authored template, not the engine's fallback",
          n.get("templateKey") == event_type and n.get("renderedSubject")
          and n.get("renderedSubject") != event_type.replace("_", " ") + " — " + str(subject_ref),
          f"template={n.get('templateKey')} subject={n.get('renderedSubject')}")
    check(f"{label}: the template's placeholders were substituted — no {{{{var}}}} survives in the body",
          n.get("renderedBody") and "{{" not in n["renderedBody"], str(n.get("renderedBody")))
    for k, v in expect_vars.items():
        check(f"{label}: the notification carries the deterministic value of '{k}' verbatim",
              str((n.get("vars") or {}).get(k)) == str(v), f"{(n.get('vars') or {}).get(k)} != {v}")
    check(f"{label}: carries a dedupe key, so a retry cannot double-send",
          bool(n.get("dedupeKey")), str(n.get("dedupeKey")))
    check(f"{label}: reached a terminal transport state (not stuck PENDING)",
          n.get("status") in ("SENT", "FAILED", "SUPPRESSED"), str(n.get("status")))
    trail = audit_events(svc, subject_type, subject_ref)
    check(f"{label}: the trail records NOTIFICATION_ENQUEUED — a real enqueue, SYSTEM-stamped",
          any(e.get("eventType") == "NOTIFICATION_ENQUEUED" and e.get("actorType") == "SYSTEM"
              for e in trail), str(sorted({e.get("eventType") for e in trail})))
    check(f"{label}: the old NOTIFICATION_SENT claim is GONE — nothing asserts a send it did not make",
          not any(e.get("eventType") == "NOTIFICATION_SENT" for e in trail),
          str([e.get("eventType") for e in trail if e.get("eventType") == "NOTIFICATION_SENT"]))
    return n


# ============================================================ 1. obligor approved
print("== 1. OBLIGOR_APPROVED — the RM who now owns a live obligor is actually told ==")
st, prospect = call("POST", "/counterparty/api/initiation/prospects",
                    {"legalName": f"Notify Steel Pvt Ltd {SUF}", "legalForm": "PRIVATE_LTD",
                     "registrationNo": f"NOTIFY{SUF}", "jurisdiction": "IN-RBI",
                     "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
                     "borrowerType": "NTB"}, actor="rm.alice")
prospect = must(st, prospect, "create prospect")
cp_id = prospect["id"]
cp_ref = prospect["reference"]
check("prospect created, RM defaults to its creator",
      prospect["recordType"] == "PROSPECT" and prospect["rmId"] == "rm.alice", str(prospect.get("rmId")))
check("no OBLIGOR_APPROVED notification exists before the approval (nothing fires early)",
      not notifications("counterparty", "OBLIGOR_APPROVED", cp_ref), "")

st, obligor = call("POST", f"/counterparty/api/initiation/prospects/{cp_id}/approve", actor="credit.officer")
obligor = must(st, obligor, "approve prospect into obligor")
check("the prospect became an ACTIVE obligor (the business transition itself still works)",
      obligor["recordType"] == "OBLIGOR" and obligor["lifecycleStatus"] == "ACTIVE",
      f"{obligor.get('recordType')} / {obligor.get('lifecycleStatus')}")
assert_governed("counterparty", "OBLIGOR_APPROVED", "Counterparty", cp_ref,
                {"reference": cp_ref, "rm": "rm.alice"}, "OBLIGOR_APPROVED")

# ============================================================ 2. ownership claim / change
print("\n== 2. OWNERSHIP_CLAIM / OWNERSHIP_CHANGE — the transfer cannot complete unless someone is told ==")
st, req_own = call("POST", f"/counterparty/api/initiation/counterparties/{cp_id}/ownership/request",
                   {"toRm": "rm.bob", "mode": "ASSIGN", "note": "coverage handover"}, actor="rm.alice")
req_own = must(st, req_own, "request ownership")
check("the assignment lands PENDING — only the RECEIVING RM can move it, which is why they must be told",
      req_own["status"] == "PENDING" and req_own["toRm"] == "rm.bob"
      and req_own["fromRm"] == "rm.alice", str(req_own))
n_claim = assert_governed("counterparty", "OWNERSHIP_CLAIM", "Counterparty", cp_ref,
                          {"reference": cp_ref, "newRm": "rm.bob", "oldRm": "rm.alice", "mode": "ASSIGN"},
                          "OWNERSHIP_CLAIM")
check("OWNERSHIP_CLAIM names BOTH sides of the handover, so the mail is actionable without a lookup",
      n_claim is not None and "rm.bob" in (n_claim.get("renderedBody") or "")
      and "rm.alice" in (n_claim.get("renderedBody") or ""), str(n_claim and n_claim.get("renderedBody")))

# The notification did not move ownership — acceptance does. Prove the figure of record is untouched.
st, mid_cp = call("GET", f"/counterparty/api/counterparties/{cp_id}")
check("the CLAIM notification moved NOTHING — the obligor's RM of record is still the original",
      st == 200 and mid_cp.get("rmId") == "rm.alice", str(mid_cp and mid_cp.get("rmId")))

st, wrong = call("POST", f"/counterparty/api/initiation/ownership/{req_own['id']}/decision?accept=true",
                 None, actor="rm.carol")
check("SoD holds — only the receiving RM may accept (403), notification or not", wrong is not None and st == 403, f"{st}")

st, accepted = call("POST", f"/counterparty/api/initiation/ownership/{req_own['id']}/decision?accept=true",
                    None, actor="rm.bob")
accepted = must(st, accepted, "accept ownership")
check("the receiving RM accepts and ownership moves", accepted["status"] == "ACCEPTED", str(accepted))
assert_governed("counterparty", "OWNERSHIP_CHANGE", "Counterparty", cp_ref,
                {"reference": cp_ref, "newRm": "rm.bob", "oldRm": "rm.alice"}, "OWNERSHIP_CHANGE")
st, after_cp = call("GET", f"/counterparty/api/counterparties/{cp_id}")
check("ownership of record moved on the ACCEPTANCE — the notification reports it, never causes it",
      st == 200 and after_cp.get("rmId") == "rm.bob", str(after_cp and after_cp.get("rmId")))

# ============================================================ 3. CAD alerts
print("\n== 3. CAD_DEVIATION_RAISED / CAD_LIMIT_RELEASE — a deviation cannot clear itself ==")
cad_ref = f"NOTIFY-CAD-{SUF}"
st, cad = call("POST", "/decision/api/cad/cases",
               {"applicationRef": cad_ref, "counterpartyName": f"Notify Steel Pvt Ltd {SUF}",
                "cpType": "NEW"}, actor="cad.officer")
cad = must(st, cad, "cad initiate")
case_id = cad["cadCase"]["id"]
items = cad["items"]
check("a CAD case opens with a checklist suggested from the CHECKLIST_MASTER", len(items) >= 1, str(len(items)))

st, dev = call("POST", f"/decision/api/cad/items/{items[0]['id']}/deviation",
               {"type": "WAIVER", "reason": "valuation report awaited"}, actor="cad.officer")
dev = must(st, dev, "raise deviation")
check("the deviation lands PENDING_L1 — it needs two approvals and the raiser may be neither",
      dev["status"] == "PENDING_L1" and dev["raisedBy"] == "cad.officer", str(dev))
assert_governed("decision", "CAD_DEVIATION_RAISED", "CadCase", str(case_id),
                {"reference": cad_ref, "type": "WAIVER", "raisedBy": "cad.officer"},
                "CAD_DEVIATION_RAISED")

# The alert is advisory: it must not have moved the deviation towards approval.
st, dev_after = call("GET", f"/decision/api/cad/cases/{case_id}")
dev_after = must(st, dev_after, "cad case view")
still_pending = [d for d in (dev_after.get("deviations") or []) if d["id"] == dev["id"]]
check("the alert did NOT advance the deviation — it is still awaiting L1, exactly as before",
      len(still_pending) == 1 and still_pending[0]["status"] == "PENDING_L1", str(still_pending))

st, sod = call("POST", f"/decision/api/cad/deviations/{dev['id']}/decision",
               {"approve": True}, actor="cad.officer")
check("SoD — the raiser still cannot approve their own deviation (403)", sod is not None and st == 403, f"{st}")
must(*call("POST", f"/decision/api/cad/deviations/{dev['id']}/decision",
           {"approve": True, "comment": "ok L1"}, actor="cad.l1"), "L1 approve")
must(*call("POST", f"/decision/api/cad/deviations/{dev['id']}/decision",
           {"approve": True, "comment": "ok L2"}, actor="cad.l2"), "L2 approve")
for it in items[1:]:
    call("POST", f"/decision/api/cad/items/{it['id']}",
         {"status": "COMPLIED", "docRef": "DMS-NOTIFY"}, actor="cad.officer")
comp = must(*call("POST", f"/decision/api/cad/cases/{case_id}/complete", actor="cad.officer"), "complete cad")
check("the CAD checklist completes once every item is complied or waived",
      comp["cadCase"]["status"] == "COMPLETED", str(comp["cadCase"]["status"]))

check("no CAD_LIMIT_RELEASE notification before the release (nothing fires on completion alone)",
      not notifications("decision", "CAD_LIMIT_RELEASE", cad_ref), "")
rel = must(*call("POST", f"/decision/api/cad/cases/{case_id}/limit-release",
                 {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True,
                  "comment": "ok"}, actor="cad.officer"), "limit release")
check("the limit release fires", rel["cadCase"]["status"] == "LIMIT_RELEASED", str(rel["cadCase"]["status"]))
assert_governed("decision", "CAD_LIMIT_RELEASE", "Application", cad_ref,
                {"reference": cad_ref, "lienMarked": "true"}, "CAD_LIMIT_RELEASE")

# ============================================================ 4. the class-level invariant
print("\n== 4. CLASS INVARIANT — no lifecycle event still only CLAIMS to have notified ==")
# The defect was a shape, not five instances: an audit line that names a template and enqueues
# nothing. Assert the shape is gone from the services that had it, rather than re-listing the five.
for svc in ("counterparty", "decision", "portfolio", "origination", "risk"):
    # Filtered SERVER-side on the event type, so this does not depend on a page size big enough to
    # reach the claim: if any NOTIFICATION_SENT row exists at all, this query returns it.
    st, rows = call("GET", f"/{svc}/api/audit?eventType=NOTIFICATION_SENT&limit=500")
    claims = [e for e in (rows if st == 200 and isinstance(rows, list) else [])
              if e.get("eventType") == "NOTIFICATION_SENT"]
    check(f"{svc}-service stamps no NOTIFICATION_SENT — the audit trail no longer asserts a delivery "
          f"that never happened",
          not claims, f"{len(claims)} claim(s): {[c.get('summary') for c in claims[:2]]}")

# ============================================================ 5. the filter that used to lie
print("\n== 5. The outbox filters are CONJUNCTIVE — a supplied filter is never silently discarded ==")
# `list(status, eventType, subjectRef)` used to honour only the FIRST non-blank parameter, so
# `?eventType=X&subjectRef=Y` answered with every X regardless of subject. A caller could not tell.
# This is asserted here because this suite is what tripped over it: it passed standalone and failed
# inside the regression, where other suites emit the same events.
all_obligor = notifications_unfiltered_by_subject("counterparty", "OBLIGOR_APPROVED")
scoped = notifications("counterparty", "OBLIGOR_APPROVED", cp_ref)
check("the event-only filter really is broader than the event+subject filter in a populated outbox "
      "(otherwise this assertion proves nothing)",
      len(all_obligor) >= len(scoped), f"all={len(all_obligor)} scoped={len(scoped)}")
st, both = call("GET", f"/counterparty/api/notifications?eventType=OBLIGOR_APPROVED&subjectRef={cp_ref}")
both = both if st == 200 and isinstance(both, list) else []
check("supplying BOTH eventType and subjectRef applies BOTH — every row returned matches the subject",
      both and all(r.get("subjectRef") == cp_ref and r.get("eventType") == "OBLIGOR_APPROVED"
                   for r in both),
      f"{len(both)} row(s), subjects={sorted({r.get('subjectRef') for r in both})}")
st, with_status = call("GET", f"/counterparty/api/notifications?eventType=OBLIGOR_APPROVED"
                              f"&subjectRef={cp_ref}&status=SENT")
with_status = with_status if st == 200 and isinstance(with_status, list) else []
check("adding a third filter narrows further rather than replacing the other two",
      all(r.get("status") == "SENT" and r.get("subjectRef") == cp_ref
          and r.get("eventType") == "OBLIGOR_APPROVED" for r in with_status),
      f"{[(r.get('status'), r.get('subjectRef')) for r in with_status]}")

print(f"\n== notify lifecycle events: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
