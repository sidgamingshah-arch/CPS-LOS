#!/usr/bin/env python3
"""
Theme I — the channel intake's review safeguards (W3 lane a fixes, a1). Needs the shared stack (gateway :8080,
PERMISSIVE as run-all.sh ships it); HELIX_GATEWAY_URL points it at another gateway (a PostgreSQL-profile stack).
Reuses e2e_channel_intake's fixtures: a run-unique ONLINE API client on the ONLINE CHANNEL_INTAKE_POLICY; at exit the
shipped ONLINE policy is restored and the client revoked.

Asserts:
  * the policy schema (a-correctness-4, a-channelsecurity-5): a null decisionLatencyBudgetMs / maxDocuments /
    maxDocumentBytes, a null or blank jurisdiction, and a null, blank or mis-shaped scheme are 400 at submit;
  * the scheme (a-channelsecurity-5): a scheme the policy does not list is 400 with nothing written and the answer does
    not list the allowed ones; a listed one (any case) lands upper-cased; with no schemes[] a channel sets none;
  * the documents verdict (owner decision 2026-12-22, item 14, which reverses a-governance-2): a delivered document
    meets its required type with no person verifying it (complete, no verification split, the basis states the owner's
    rule; a verification does not move it); a document the integrity gate quarantines never meets a type (missing, the
    channel asked for it); the channel is never asked to resend what was accepted;
  * a document's live state (a-r4-4): the bank's verdict read keeps each document's intake-time verdict (what the
    channel was told) and adds its live integrity state from the same read the verdict counts — a statement received
    clean and then REJECTED by a person on a tamper finding reads verdict RECEIVED, liveVerdict NOT_ACCEPTED with the
    reason, the verdict no longer complete, and the channel's receipt lists its documents exactly as it was told;
  * the jurisdiction (a-correctness-7): "in-rbi" lands as the policy's IN-RBI on the application and the prospect;
  * an identifier match outside the policy's jurisdictions (a-channelsecurity-3) is a 200 with a new prospect, the
    match left byte-identical, recorded MATCH_NOT_LINKED on the register, the channel's answer shaped like a clean one;
    one in-scope plus one out-of-scope match links the in-scope one, is not AMBIGUOUS and names the other (a-r2-1);
  * three deliveries of a customer the bank holds only outside the policy's jurisdictions (a-r2-1) are answered exactly
    as three of an unknown customer: 200, 200, 200 — the first creates a prospect, the next two attach to it (before the
    fix the second duplicated it and the third was 409 AMBIGUOUS, telling the channel the bank held the customer);
  * a customer whose relationship the bank CLOSED (a-r3-5, pre-existing; no owner decision rules on it): an identifier
    match to it is linked as before and the channel's answer is shaped exactly like a clean one, while the bank's
    register carries one RELATIONSHIP_CLOSED warning and both internal events say relationshipClosed;
  * a customer ref naming a prospect the bank DROPPED (owner decision 2026-12-22, item 15, which replaces
    a-governance-4) is a 200 that reopens it as a draft and attaches the application to it, the channel's answer shaped
    like a clean one with no closure or reopening word; a dropped prospect under the ref held outside the policy's
    jurisdictions is not reopened (a new prospect, MATCH_OUT_OF_SCOPE, the record byte-identical);
  * the door's customer digest (a-correctness-1), called as origination's service principal: the same intake ref with
    another customer is 409 INTAKE_PAYLOAD_DIFFERS (nothing created), the same customer in another case replays, a door
    call without the policy's jurisdictions is 400, out of them 409; then the intake of that ref with the other customer
    is a neutral 409 with nothing written, and with the first customer a 200 on the door's prospect;
  * a door replay whose record was dropped since (a-r2-2: origination never wrote the application of that ref) is
    resolved afresh, never 409 INTAKE_NOT_RECEIVABLE ("deliver it again" for ever): under its customer ref the prospect
    is reopened (owner decision 15) and the guard then replays it; with no customer ref a new prospect, the dropped one
    named RECORD_CLOSED for bank users and left byte-identical; the intake of the ref is then received;
  * 16 distinct deliveries in parallel (a-correctness-2) are all 200 — no 5xx, no INTAKE_BUSY — with 16 applications;
    on the shared SQLite stack this is a smoke check (one writer); it bites on the PostgreSQL profile (pool 10);
  * every application received has its workflow instance (a-correctness-6: materialised after the commit).

Not asserted here (no fault switch on the shared stack): the negative list read failing at the door (a-correctness-3,
502 with nothing resolved), and a write that fails after the workflow call (a-correctness-6's orphan).
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_channel_intake as CI  # noqa: E402
import e2e_document_integrity as DI  # noqa: E402  (pure-Python PDF builder)

RUN = CI.RUN
JUR, OUT_JUR = "IN-RBI", "AE-CBUAE"
SCHEME_OK = f"CHS{RUN[-5:]}"
RM, REVIEWER, MAKER = "rm.user", "credit.officer", "master.maker"
DOOR = "system.origination-service"
TIPPING = ["scope", "closed", "dropped", "not_linked", "notlinked", "match", "jurisdiction", "ae-cbuae"]
PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:500]}")


def must(st, b, label, status=200):
    global FAIL
    if st != status:
        FAIL += 1
        print(f"  ERROR {label}: HTTP {st} {str(b)[:600]}")
        raise SystemExit(1)
    return b


call, msg, q = CI.call, CI.msg, CI.q

# A PAN unique to this run: five letters (two fixed by the tag, three from the run), four digits, one letter.
_L = "".join(chr(65 + int(d)) for d in RUN[-7:-4])


def pan(tag):
    return f"{tag}{_L}{RUN[-4:]}Z"


def policy(schemes=(SCHEME_OK,)):
    p = CI.policy([CI.ONLINE_P])
    if schemes is not None:
        p["schemes"] = list(schemes)
    return p


SEQ = [0]


def ref(tag):
    SEQ[0] += 1
    return f"CHS-{RUN}-{tag}-{SEQ[0]}"


def register_row(app_ref):
    st, reg = call("GET", "/origination/api/intake", actor=REVIEWER)
    return next((r for r in (reg if isinstance(reg, list) else []) if r.get("applicationRef") == app_ref), {})


def verdict(app_ref):
    return must(*call("GET", f"/origination/api/applications/{q(app_ref)}/intake", actor=REVIEWER), "verdict")


def make_cp(name, jur, country, **ids):
    body = {"legalName": name, "legalForm": "PRIVATE_LTD", "jurisdiction": jur, "segment": "SME", "sector": "TEXTILES",
            "country": country, "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
            "highRiskJurisdiction": False, "complexOwnership": False, "rmId": RM}
    body.update(ids)
    return must(*call("POST", "/counterparty/api/counterparties", body, actor=RM), f"counterparty {name}")


def snapshot(cp_ref):
    cp = dict(CI.cp_by_ref(cp_ref) or {})
    for k in ("updatedAt", "lastActivityAt"):
        cp.pop(k, None)
    return cp


def door(intake_ref, cust, jurisdictions=(JUR,), actor=DOOR):
    body = {"channel": "ONLINE", "intakeRef": intake_ref, "channelPrincipal": CI.ONLINE_P, "customer": cust}
    if jurisdictions is not None:
        body["jurisdictions"] = list(jurisdictions)
    return call("POST", "/counterparty/api/initiation/intake/resolve", body, actor=actor)


def main():
    seeded = (CI.active("CHANNEL_INTAKE_POLICY", "ONLINE") or {}).get("payload")
    try:
        tok = CI.client(CI.ONLINE_ID)
        CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", policy(), "e2e channel intake safeguards")
        time.sleep(1)
        run(tok)
    finally:
        print("== 99. restore ==")
        # Review fix a-r3-7 (the same pattern as the other channel suites): each step robust to any exception.
        if seeded is not None:
            CI.restore_step("the shipped ONLINE policy is restored",
                            lambda: CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", seeded,
                                                  "e2e: restore the shipped policy"))
        CI.restore_step(f"the API client {CI.ONLINE_ID} is revoked", lambda: CI.revoke(CI.ONLINE_ID))
        CI.restore_step("the shipped ONLINE policy is back (read)", lambda: check(
            "the shipped ONLINE policy is back",
            seeded is None or (CI.active("CHANNEL_INTAKE_POLICY", "ONLINE") or {}).get("payload") == seeded))


def run(tok):
    print("== 1. the policy schema refuses nulls, blanks and bad schemes at submit ==")
    base = policy()
    for bad, why in (({**base, "decisionLatencyBudgetMs": None}, "a null decisionLatencyBudgetMs"),
                     ({**base, "maxDocuments": None}, "a null maxDocuments"),
                     ({**base, "maxDocumentBytes": None}, "a null maxDocumentBytes"),
                     ({**base, "jurisdictions": [None]}, "a null jurisdiction"),
                     ({**base, "jurisdictions": ["  "]}, "a blank jurisdiction"),
                     ({**base, "schemes": [None]}, "a null scheme"),
                     ({**base, "schemes": [" "]}, "a blank scheme"),
                     ({**base, "schemes": ["has space"]}, "a scheme that is not 2-80 letters, digits, '_' or '-'"),
                     ({**base, "schemes": ["X"]}, "a one-character scheme")):
        st, b = call("POST", "/config/api/masters/CHANNEL_INTAKE_POLICY", {"recordKey": "ONLINE", "payload": bad},
                     actor=MAKER)
        check(f"the policy refuses {why} (400)", st == 400, f"{st} {msg(b)}")

    print("== 2. a channel sets only a scheme its policy lists ==")
    before = CI.counts()
    st, b = CI.deliver(CI.envelope("ONLINE", ref("SX"), CI.customer(f"Scheme Probe {RUN} Pvt Ltd"),
                                   scheme="NOTLISTED"), token=tok)
    check("a scheme the policy does not list is 400 naming the bank as the one that assigns it",
          st == 400 and "the bank assigns the scheme" in msg(b), f"{st} {msg(b)}")
    check("…the answer does not list the schemes the channel may set", SCHEME_OK not in json.dumps(b), msg(b))
    check("…and nothing was written (applications, counterparties, intakes, documents)", CI.counts() == before,
          f"{before} -> {CI.counts()}")
    st, a = CI.deliver(CI.envelope("ONLINE", ref("SOK"), CI.customer(f"Scheme Listed {RUN} Pvt Ltd"),
                                   scheme=SCHEME_OK.lower()), token=tok)
    a = must(st, a, "a listed scheme")
    check("a listed scheme (sent in lower case) lands upper-cased on the application",
          (CI.app_of(a["channelView"]["applicationRef"]) or {}).get("scheme") == SCHEME_OK, a)
    st, a = CI.deliver(CI.envelope("ONLINE", ref("SNONE"), CI.customer(f"Scheme None {RUN} Pvt Ltd")), token=tok)
    a = must(st, a, "no scheme")
    check("no scheme at all is admitted (the bank tags it)",
          (CI.app_of(a["channelView"]["applicationRef"]) or {}).get("scheme") is None, a)
    CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", policy(schemes=None), "e2e: no schemes[]")
    time.sleep(1)
    before = CI.counts()
    st, b = CI.deliver(CI.envelope("ONLINE", ref("SABS"), CI.customer(f"Scheme Absent {RUN} Pvt Ltd"),
                                   scheme=SCHEME_OK), token=tok)
    check("with no schemes[] on the policy the channel may set none (400, nothing written)",
          st == 400 and "the bank assigns the scheme" in msg(b) and CI.counts() == before, f"{st} {msg(b)}")
    CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", policy(), "e2e: schemes[] back")
    time.sleep(1)

    print("== 3. a channel document counts without a person (owner decision 2026-12-22, item 14) ==")
    # Item 14 reverses review fix a-governance-2: no bank person's verification is needed for a delivered document to
    # meet a required type. Kept from it: a document the integrity gate refuses never meets a type.
    st, a = CI.deliver(CI.envelope("ONLINE", ref("DOC"), CI.customer(f"Verified Looms {RUN} Pvt Ltd")), token=tok)
    a = must(st, a, "a delivery with its financial statement")
    app_ref = a["channelView"]["applicationRef"]
    check("the channel sees RECEIVED with nothing required (it is never asked to resend what it sent)",
          a["channelView"]["status"] == "RECEIVED" and a["channelView"]["documentsRequired"] == [], a["channelView"])
    docs = must(*call("GET", f"/origination/api/applications/{q(app_ref)}/documents", actor=RM), "documents")
    fin = next((d for d in docs if d.get("classifiedType") == "FINANCIAL_STATEMENT"), None)
    check("the delivered statement is held, classified FINANCIAL_STATEMENT, verified by no one",
          fin is not None and not any(d.get("verified") for d in docs), docs)
    v = verdict(app_ref)
    check("the verdict: nothing missing and complete, with no person having verified it (no verification split)",
          v.get("missing") == [] and v.get("complete") is True and "awaitingVerification" not in v
          and "verifiedTypes" not in v and isinstance(v.get("needsReview"), list), v)
    check("…and its basis states the owner's rule (a channel document counts without a person)",
          "counts without a person" in str(v.get("basis")) and "integrity gate" in str(v.get("basis")), v.get("basis"))
    if fin is not None:
        must(*call("POST", f"/origination/api/applications/documents/{fin['id']}/verify", actor="system.batch"),
             "verify as a service")
        v2 = verdict(app_ref)
        check("a verification by anyone (here a SERVICE principal) does not move the verdict",
              v2.get("complete") is True and v2.get("missing") == [], v2)
    eicar = {"fileName": "financial_statements_fy2025.pdf", "declaredType": "FINANCIAL_STATEMENT",
             "contentType": "application/pdf", "contentBase64": CI.b64(CI.EICAR)}
    st, qd = CI.deliver(CI.envelope("ONLINE", ref("DOCQ"), CI.customer(f"Quarantined Looms {RUN} Pvt Ltd"),
                                    docs=[eicar]), token=tok)
    qd = must(st, qd, "a delivery whose only financial statement the integrity scan quarantines")
    vq = verdict(qd["channelView"]["applicationRef"])
    check("a document the integrity gate refuses never meets a type: FINANCIAL_STATEMENT missing, not complete",
          vq.get("complete") is False and vq.get("missing") == ["FINANCIAL_STATEMENT"], vq)
    check("…and the channel is asked for it (INFORMATION_REQUIRED naming FINANCIAL_STATEMENT, the document NOT_ACCEPTED)",
          qd["channelView"]["status"] == "INFORMATION_REQUIRED"
          and qd["channelView"]["documentsRequired"] == ["FINANCIAL_STATEMENT"]
          and [d.get("status") for d in qd["channelView"]["documents"]] == ["NOT_ACCEPTED"], qd["channelView"])
    qdocs = vq.get("documents") or []
    check("…the bank's verdict states the quarantine both as recorded at intake and live (NOT_ACCEPTED, with the reason)",
          len(qdocs) == 1 and qdocs[0].get("verdict") == "NOT_ACCEPTED" and qdocs[0].get("liveVerdict") == "NOT_ACCEPTED"
          and "DOCUMENT_QUARANTINED" in str(qdocs[0].get("liveRefusal")), qdocs)

    print("== 3b. a document's live state beside what the channel was told (a-r4-4) ==")
    # Review fix a-r4-4: the verdict read keeps each document's intake-time verdict (what the channel was told) and adds
    # its LIVE state, from the very integrity read the documents verdict counts. Driven here in the one direction the
    # shared stack can produce: a statement received clean (a PDF with an incremental-update revision: an advisory
    # finding, served) that a person then REJECTS on that finding. (The other direction — a NOT_SCANNED quarantine a
    # person ACCEPTS — needs a scanner that cannot run; the shared stack runs the built-in check, which always runs, and
    # an EICAR match can only be rejected. e2e_document_integrity drives that disposition on its private stack.)
    ipdf = DI.incremental_pdf()[0]
    live_ext = ref("LIVE")
    st, ld = CI.deliver(CI.envelope("ONLINE", live_ext, CI.customer(f"Revised Looms {RUN} Pvt Ltd"), docs=[
        {"fileName": "financial_statements_fy2025.pdf", "declaredType": "FINANCIAL_STATEMENT",
         "contentType": "application/pdf", "contentBase64": CI.b64(ipdf)}]), token=tok)
    ld = must(st, ld, "a delivery whose financial statement carries an incremental-update revision")
    lapp = ld["channelView"]["applicationRef"]
    told = ld["channelView"]["documents"]
    v0 = verdict(lapp)
    d0 = (v0.get("documents") or [{}])[0]
    check("received clean: the channel was told RECEIVED, the verdict is complete, live and recorded both RECEIVED",
          ld["channelView"]["status"] == "RECEIVED" and [d.get("status") for d in told] == ["RECEIVED"]
          and v0.get("complete") is True and len(v0.get("documents") or []) == 1
          and d0.get("verdict") == "RECEIVED" and d0.get("liveVerdict") == "RECEIVED" and d0.get("liveRefusal") is None,
          f"{ld['channelView']} | {v0}")
    sid = d0.get("storedDocId")
    st, rep = call("GET", f"/origination/api/documents/{sid}/integrity", actor=REVIEWER)
    finding = next((f for f in ((rep or {}).get("findings") or []) if f.get("code") == "PDF_INCREMENTAL_UPDATE"), None)
    check("…the integrity check found the incremental update (an advisory finding; the document is still served)",
          st == 200 and finding is not None and finding.get("id") is not None, f"{st} {rep}")
    if finding is not None and finding.get("id") is not None:
        st, b = call("POST", f"/origination/api/documents/integrity/findings/{finding['id']}/disposition",
                     {"decision": "REJECT_DOCUMENT", "reason": "e2e: figures re-typed in a later revision; ask again"},
                     actor="credit.ops")
        check("a person rejects the document on that finding (200, REJECTED)",
              st == 200 and (b or {}).get("status") == "REJECTED", f"{st} {b}")
        v1 = verdict(lapp)
        d1 = (v1.get("documents") or [{}])[0]
        check("…the verdict keeps what the channel was told (RECEIVED) and states the live NOT_ACCEPTED with the reason",
              len(v1.get("documents") or []) == 1 and d1.get("verdict") == "RECEIVED"
              and d1.get("liveVerdict") == "NOT_ACCEPTED" and "DOCUMENT_REJECTED" in str(d1.get("liveRefusal")), d1)
        check("…and the live state agrees with the documents verdict it sits in (FINANCIAL_STATEMENT missing again)",
              v1.get("complete") is False and v1.get("missing") == ["FINANCIAL_STATEMENT"], v1)
        st, reg = call("GET", "/origination/api/intake", actor=REVIEWER)
        rrow = next((x for x in (reg or []) if isinstance(reg, list) and x.get("applicationRef") == lapp), None)
        rdocs = (rrow or {}).get("documents") or []
        check("…and the internal register states the same live NOT_ACCEPTED beside the RECEIVED the channel was told",
              st == 200 and len(rdocs) == 1 and rdocs[0].get("verdict") == "RECEIVED"
              and rdocs[0].get("liveVerdict") == "NOT_ACCEPTED" and "DOCUMENT_REJECTED" in str(rdocs[0].get("liveRefusal")),
              f"{st} {rrow}")
        st, rc = call("GET", f"/origination/api/intake/ONLINE/{q(live_ext)}", token=tok)
        check("…while the channel's receipt still lists its documents exactly as it was told (no live field, no reason)",
              st == 200 and rc.get("documents") == told
              and all(set(d) == {"documentId", "declaredType", "status"} for d in rc.get("documents") or []), f"{st} {rc}")

    print("== 4. the jurisdiction lands in the policy's spelling ==")
    st, a = CI.deliver(CI.envelope("ONLINE", ref("JUR"), CI.customer(f"Lower Case {RUN} Pvt Ltd", jurisdiction="in-rbi")),
                       token=tok)
    a = must(st, a, "a lower-case jurisdiction")
    app = CI.app_of(a["channelView"]["applicationRef"]) or {}
    cp = CI.cp_by_ref(app.get("counterpartyRef")) or {}
    check("the application and the prospect carry IN-RBI, never the channel's 'in-rbi'",
          app.get("jurisdiction") == JUR and cp.get("jurisdiction") == JUR, f"{app.get('jurisdiction')} {cp.get('jurisdiction')}")

    print("== 5. a match outside the policy's jurisdictions is not linked, and the channel cannot tell ==")
    clean_ref = ref("CLEAN")
    st, clean = CI.deliver(CI.envelope("ONLINE", clean_ref, CI.customer(f"Plain Weaves {RUN} Pvt Ltd")), token=tok)
    clean = must(st, clean, "a clean delivery")
    out_cp = make_cp(f"Gulf Spinners {RUN} LLC", OUT_JUR, "AE", pan=pan("ZQ"))
    out_snap = snapshot(out_cp["reference"])
    st, m = CI.deliver(CI.envelope("ONLINE", ref("OOS"), CI.customer(f"Another Name {RUN} Pvt Ltd", pan=pan("ZQ"))),
                       token=tok)
    check("an identifier match held outside the policy's jurisdictions is a 200 (no 409)", st == 200, f"{st} {msg(m)}")
    if st == 200:
        mapp = CI.app_of(m["channelView"]["applicationRef"]) or {}
        row = register_row(mapp.get("reference"))
        check("…a new prospect: the match is not linked", mapp.get("counterpartyRef") != out_cp["reference"]
              and row.get("matchKind") == "NEW_PROSPECT", row)
        check("…recorded MATCH_NOT_LINKED (MATCH_OUT_OF_SCOPE) on the register for bank users",
              any("MATCH_NOT_LINKED" in w and out_cp["reference"] in w and "MATCH_OUT_OF_SCOPE" in w
                  for w in row.get("warnings") or []), row.get("warnings"))
        check("…the answer has exactly the keys of a clean delivery's",
              sorted(m) == sorted(clean) and sorted(m["channelView"]) == sorted(clean["channelView"])
              and m["result"].get("warnings") == clean["result"].get("warnings"), f"{m} | {clean}")
        words = [w for w in TIPPING if w in json.dumps(m).lower()]
        check("…and no word about scope, closure, a match or where the bank holds the customer", not words, words)
        check("…the out-of-scope record is byte-identical", snapshot(out_cp["reference"]) == out_snap)
    in_cp = make_cp(f"Home Spinners {RUN} Ltd", JUR, "IN", pan=pan("ZR"))
    out2 = make_cp(f"Gulf Twin {RUN} LLC", OUT_JUR, "AE", cin=f"U17100MH2011PTC{RUN[-6:]}")
    in_snap, out2_snap = snapshot(in_cp["reference"]), snapshot(out2["reference"])
    before = CI.counts()
    st, m2 = CI.deliver(CI.envelope("ONLINE", ref("MIX"), CI.customer(f"Mixed Match {RUN} Pvt Ltd", pan=pan("ZR"),
                                                                       cin=f"U17100MH2011PTC{RUN[-6:]}")), token=tok)
    check("one in-scope and one out-of-scope identifier match is a 200, not AMBIGUOUS", st == 200, f"{st} {msg(m2)}")
    if st == 200:
        mapp = CI.app_of(m2["channelView"]["applicationRef"]) or {}
        row = register_row(mapp.get("reference"))
        # Review fix a-r2-1: the out-of-scope match counts as no match, so it does not stop the in-scope one linking.
        check("…the in-scope match is linked (IDENTIFIER): one application more, no counterparty more",
              mapp.get("counterpartyRef") == in_cp["reference"] and row.get("matchKind") == "IDENTIFIER"
              and CI.counts()[0] == before[0] + 1 and CI.counts()[1] == before[1], f"{row} {before} {CI.counts()}")
        warns = " | ".join(row.get("warnings") or [])
        check("…the out-of-scope one is recorded MATCH_OUT_OF_SCOPE for bank users, the in-scope one is not 'not linked'",
              f"{out2['reference']} MATCH_OUT_OF_SCOPE" in warns and f"MATCH_NOT_LINKED: {in_cp['reference']}" not in warns,
              warns)
        check("…both records are byte-identical (the door writes no existing counterparty)",
              snapshot(in_cp["reference"]) == in_snap and snapshot(out2["reference"]) == out2_snap)
        check("…and the answer has exactly the keys of a clean delivery's, with no tipping word",
              sorted(m2["channelView"]) == sorted(clean["channelView"])
              and m2["result"].get("warnings") == clean["result"].get("warnings")
              and not [w for w in TIPPING if w in json.dumps(m2).lower()], m2)

    print("== 5b. three deliveries of a customer held only outside the policy's jurisdictions (a-r2-1) ==")
    held = make_cp(f"Gulf Combers {RUN} LLC", OUT_JUR, "AE", pan=pan("ZT"))
    held_snap = snapshot(held["reference"])

    def three(tag, name, p):
        outs = []
        for i in range(3):
            st, b = CI.deliver(CI.envelope("ONLINE", ref(f"{tag}{i}"), CI.customer(name, pan=p)), token=tok)
            outs.append((st, b))
        return outs

    known = three("HELD", f"Gulf Combers India {RUN} Pvt Ltd", pan("ZT"))
    unknown = three("NEW", f"Fresh Combers {RUN} Pvt Ltd", pan("ZU"))
    check("three deliveries of the held customer are 200, 200, 200 — as three of an unknown customer's",
          [s for s, _ in known] == [200, 200, 200] and [s for s, _ in unknown] == [200, 200, 200],
          f"held {[(s, msg(b)) for s, b in known]} unknown {[(s, msg(b)) for s, b in unknown]}")
    if all(s == 200 for s, _ in known + unknown):
        apps_k = [CI.app_of(b["channelView"]["applicationRef"]) or {} for _, b in known]
        apps_u = [CI.app_of(b["channelView"]["applicationRef"]) or {} for _, b in unknown]
        cps_k = [a.get("counterpartyRef") for a in apps_k]
        cps_u = [a.get("counterpartyRef") for a in apps_u]
        check("…for both: the first creates a prospect and the next two attach to that same prospect",
              len(set(cps_k)) == 1 and len(set(cps_u)) == 1 and None not in cps_k + cps_u
              and held["reference"] not in cps_k, f"held {cps_k} unknown {cps_u}")
        rows_k = [register_row(a.get("reference")) for a in apps_k]
        rows_u = [register_row(a.get("reference")) for a in apps_u]
        check("…match kinds NEW_PROSPECT, IDENTIFIER, IDENTIFIER for both (never a duplicate prospect)",
              [r.get("matchKind") for r in rows_k] == ["NEW_PROSPECT", "IDENTIFIER", "IDENTIFIER"]
              and [r.get("matchKind") for r in rows_u] == ["NEW_PROSPECT", "IDENTIFIER", "IDENTIFIER"],
              f"held {[r.get('matchKind') for r in rows_k]} unknown {[r.get('matchKind') for r in rows_u]}")
        check("…each of the held customer's records names the out-of-scope match MATCH_OUT_OF_SCOPE for bank users",
              all(any(f"MATCH_NOT_LINKED: {held['reference']} MATCH_OUT_OF_SCOPE" in w for w in r.get("warnings") or [])
                  for r in rows_k), [r.get("warnings") for r in rows_k])

        def shape(b):
            v = b["channelView"]
            return (sorted(b), sorted(v), v.get("status"), v.get("documentsRequired"),
                    [d.get("status") for d in v.get("documents") or []], b["result"].get("warnings"),
                    b.get("duplicate"))

        check("…each answer has exactly the keys, status, documents and warnings of the unknown customer's",
              [shape(b) for _, b in known] == [shape(b) for _, b in unknown],
              f"{[shape(b) for _, b in known]} | {[shape(b) for _, b in unknown]}")
        check("…and no answer says anything about scope, a match or where the bank holds the customer",
              not [w for _, b in known for w in TIPPING if w in json.dumps(b).lower()])
        check("…the out-of-scope record is byte-identical", snapshot(held["reference"]) == held_snap)

    print("== 5c. a customer whose relationship the bank CLOSED: linked as before, flagged for the bank only (a-r3-5) ==")
    # Pre-existing, unruled by the owner (decision 15 covers only dropped / discarded prospects): a match whose
    # relationship is CLOSED is linked as a live match — kept, so the channel's answer is unchanged — and the bank now
    # sees it: the register's RELATIONSHIP_CLOSED warning and relationshipClosed on both services' internal events.
    gone = make_cp(f"Exited Mills {RUN} Ltd", JUR, "IN", pan=pan("ZV"))
    must(*call("POST", f"/counterparty/api/counterparties/{gone['id']}/close", {"reason": "e2e: relationship exited"},
               actor=RM), "close the relationship")
    gone_snap = snapshot(gone["reference"])
    check("the relationship is CLOSED", gone_snap.get("lifecycleStatus") == "CLOSED", gone_snap)
    gref = ref("GONE")
    st, gc = CI.deliver(CI.envelope("ONLINE", gref, CI.customer(f"Exited Mills Trading {RUN} Pvt Ltd",
                                                                 pan=pan("ZV"))), token=tok)
    check("a delivery whose identifier names the closed relationship is a 200", st == 200, f"{st} {msg(gc)}")
    if st == 200:
        gapp = CI.app_of(gc["channelView"]["applicationRef"]) or {}
        row = register_row(gapp.get("reference"))
        check("…it attaches to the closed relationship as before (IDENTIFIER), the record byte-identical",
              gapp.get("counterpartyRef") == gone["reference"] and row.get("matchKind") == "IDENTIFIER"
              and snapshot(gone["reference"]) == gone_snap, f"{row} {snapshot(gone['reference'])}")
        check("…the register tells the bank: one RELATIONSHIP_CLOSED warning naming the counterparty",
              [w for w in row.get("warnings") or [] if w.startswith("RELATIONSHIP_CLOSED:")
               and gone["reference"] in w] != [] and len([w for w in row.get("warnings") or []
                                                         if w.startswith("RELATIONSHIP_CLOSED:")]) == 1,
              row.get("warnings"))
        acc = CI.events("origination", "Application", gapp.get("reference"), "CHANNEL_INTAKE_ACCEPTED")
        res = [e for e in CI.events("counterparty", "Counterparty", gone["reference"], "INTAKE_COUNTERPARTY_RESOLVED")
               if (e.get("detail") or {}).get("intakeRef") == gref]
        check("…and both internal events say relationshipClosed (origination's accept, counterparty's resolution)",
              len(acc) == 1 and (acc[0].get("detail") or {}).get("relationshipClosed") is True
              and len(res) == 1 and (res[0].get("detail") or {}).get("relationshipClosed") is True, f"{acc} | {res}")
        # Review fix a-r4-3: bind both lists and require exactly the clean delivery's one accept and one resolution
        # before the all(...) — a failed audit read is [] and must FAIL here, never pass without measuring.
        capp = CI.app_of(clean["channelView"]["applicationRef"]) or {}
        c_acc = CI.events("origination", "Application", capp.get("reference"), "CHANNEL_INTAKE_ACCEPTED")
        c_res = [e for e in CI.events("counterparty", "Counterparty", capp.get("counterpartyRef"),
                                      "INTAKE_COUNTERPARTY_RESOLVED")
                 if (e.get("detail") or {}).get("intakeRef") == clean_ref]
        check("…while a clean delivery's events (its one accept, its one resolution) carry no such key",
              len(c_acc) == 1 and len(c_res) == 1
              and all("relationshipClosed" not in (e.get("detail") or {}) for e in c_acc + c_res),
              f"{c_acc} | {c_res}")

        def shape(b):
            v = b["channelView"]
            return (sorted(b), sorted(v), v.get("status"), v.get("documentsRequired"),
                    [d.get("status") for d in v.get("documents") or []], b["result"].get("warnings"),
                    b.get("duplicate"))

        check("…the channel's answer is shaped exactly like a clean delivery's (keys, status, documents, warnings)",
              shape(gc) == shape(clean), f"{shape(gc)} | {shape(clean)}")
        check("…and names no closure, match or relationship", not [w for w in TIPPING + ["relationship"]
                                                                if w in json.dumps(gc).lower()], gc)

    print("== 6. a customer the bank dropped is reopened, and the channel cannot tell (owner decision, item 15) ==")
    # Item 15 replaces review fix a-governance-4: a dropped prospect under the same customer ref is reopened as a fresh
    # draft and the new application attaches to it (e2e_channel_intake §6b asserts the reopening itself and the
    # negative-list refusal). Kept from a-channelsecurity-3: a record under the ref held outside the policy's
    # jurisdictions is never linked, so never reopened.
    cref = f"CHS-CUST-{RUN}"
    st, d1 = CI.deliver(CI.envelope("ONLINE", ref("DROP1"), CI.customer(f"Dropped Dyes {RUN} Pvt Ltd",
                                                                         customerExternalRef=cref)), token=tok)
    d1 = must(st, d1, "the first delivery for the customer ref")
    p1 = CI.cp_by_ref((CI.app_of(d1["channelView"]["applicationRef"]) or {}).get("counterpartyRef")) or {}
    must(*call("POST", f"/counterparty/api/initiation/prospects/{p1.get('id')}/decision",
               {"proceed": False, "reason": "e2e: lead dropped"}, actor=RM), "drop the prospect")
    check("the prospect is DROPPED", snapshot(p1["reference"]).get("lifecycleStatus") == "DROPPED")
    before = CI.counts()
    st, d2 = CI.deliver(CI.envelope("ONLINE", ref("DROP2"), CI.customer(f"Dropped Dyes {RUN} Pvt Ltd",
                                                                         customerExternalRef=cref)), token=tok)
    check("a later delivery for the dropped customer ref is a 200 (no closed-record refusal)", st == 200,
          f"{st} {msg(d2)}")
    if st == 200:
        app2 = CI.app_of(d2["channelView"]["applicationRef"]) or {}
        row = register_row(app2.get("reference"))
        again = snapshot(p1["reference"])
        check("…it attaches to the SAME counterparty, reopened as a draft (no second prospect)",
              app2.get("counterpartyRef") == p1["reference"] and again.get("lifecycleStatus") == "DRAFT"
              and CI.counts()[1] == before[1] and row.get("matchKind") == "CHANNEL_CUSTOMER_REF", f"{again} {row}")
        check("…the answer has exactly the keys of a clean delivery's, with no closure or reopening word",
              sorted(d2["channelView"]) == sorted(clean["channelView"])
              and not [w for w in TIPPING + ["reopen"] if w in json.dumps(d2).lower()], d2)
    # The conservative choice where item 15 meets a-channelsecurity-3 (through the door, as origination's principal):
    # a dropped channel prospect under the customer ref, held in a jurisdiction the channel's policy no longer admits.
    oref = f"CHS-OUT-{RUN}"
    r_out = must(*door(ref("ODOOR1"), CI.customer(f"Gulf Dyes {RUN} LLC", jurisdiction=OUT_JUR, country="AE",
                                                  customerExternalRef=oref), jurisdictions=(JUR, OUT_JUR)),
                 "the door resolves a prospect in a jurisdiction the policy then admitted")
    must(*call("POST", f"/counterparty/api/initiation/prospects/{r_out.get('counterpartyId')}/decision",
               {"proceed": False, "reason": "e2e: lead dropped"}, actor=RM), "drop the out-of-scope prospect")
    out_snap = snapshot(r_out["counterpartyRef"])
    r_in = must(*door(ref("ODOOR2"), CI.customer(f"Gulf Dyes {RUN} LLC", customerExternalRef=oref)),
                "the same customer ref once the policy admits only IN-RBI")
    check("a dropped prospect under the ref held outside the policy's jurisdictions is not reopened: a new prospect,"
          " the record named MATCH_OUT_OF_SCOPE for bank users, left byte-identical",
          r_in.get("created") is True and r_in.get("counterpartyRef") != r_out["counterpartyRef"]
          and f"{r_out['counterpartyRef']} MATCH_OUT_OF_SCOPE" in (r_in.get("notLinked") or [])
          and snapshot(r_out["counterpartyRef"]) == out_snap, f"{r_in} {out_snap}")

    print("== 7. the door keeps the customer it resolved for an intake ref ==")
    dref = ref("DOOR")
    cust_a = CI.customer(f"Door Alpha {RUN} Pvt Ltd")
    cust_b = CI.customer(f"Door Bravo {RUN} Pvt Ltd")
    st, b = door(dref, cust_a, actor=RM)
    check("a person on the door is 403 (origination's service principal only)", st == 403, f"{st} {msg(b)}")
    st, b = door(dref, cust_a, jurisdictions=None)
    check("a door call without the policy's jurisdictions is 400", st == 400, f"{st} {msg(b)}")
    st, b = door(dref, CI.customer(f"Door Gulf {RUN} LLC", jurisdiction=OUT_JUR))
    check("a customer outside the jurisdictions sent is 409 OUT_OF_SCOPE", st == 409 and "OUT_OF_SCOPE" in msg(b),
          f"{st} {msg(b)}")
    r1 = must(*door(dref, cust_a), "the door resolves customer A")
    check("customer A resolves to a new prospect", r1.get("created") is True and r1.get("matchKind") == "NEW_PROSPECT", r1)
    before = CI.counts()
    st, b = door(dref, cust_b)
    check("the same intake ref with customer B is 409 INTAKE_PAYLOAD_DIFFERS, nothing created",
          st == 409 and "INTAKE_PAYLOAD_DIFFERS" in msg(b) and CI.counts() == before, f"{st} {msg(b)}")
    st, r2 = door(dref, {**cust_a, "jurisdiction": "in-rbi"})
    check("customer A again (jurisdiction in another case) replays the same prospect",
          st == 200 and r2.get("replayed") is True and r2.get("counterpartyRef") == r1.get("counterpartyRef"), f"{st} {r2}")
    st, b = CI.deliver(CI.envelope("ONLINE", dref, cust_b), token=tok)
    check("the intake of that ref with customer B is 409 INTAKE_PAYLOAD_DIFFERS, nothing written",
          st == 409 and "INTAKE_PAYLOAD_DIFFERS" in msg(b) and CI.counts() == before, f"{st} {msg(b)}")
    check("…and the refusal names no counterparty and no customer",
          r1.get("counterpartyRef") not in json.dumps(b) and "Door Alpha" not in json.dumps(b), msg(b))
    st, a = CI.deliver(CI.envelope("ONLINE", dref, cust_a), token=tok)
    a = must(st, a, "the intake of that ref with customer A")
    check("with customer A it is received on the door's prospect",
          a["duplicate"] is False and (CI.app_of(a["channelView"]["applicationRef"]) or {}).get("counterpartyRef")
          == r1.get("counterpartyRef"), a)

    print("== 7b. a door replay whose record was dropped since is resolved afresh (a-r2-2) ==")
    # Origination calls the door again for an intake ref only when it never wrote that ref's application (its write
    # failed after the door answered). Before the fix the door then answered 409 INTAKE_NOT_RECEIVABLE, which the channel
    # reads as "deliver it again" — for ever. Driven here through the door itself, as origination's service principal.
    xref = f"CHS-RX-{RUN}"
    rref = ref("RDOOR")
    c_r = CI.customer(f"Replay Dyes {RUN} Pvt Ltd", customerExternalRef=xref)
    r1 = must(*door(rref, c_r), "the door resolves the intake ref to a new prospect under the customer ref")
    must(*call("POST", f"/counterparty/api/initiation/prospects/{r1.get('counterpartyId')}/decision",
               {"proceed": False, "reason": "e2e: lead dropped before the application was written"}, actor=RM),
         "drop the door's prospect")
    before = CI.counts()
    st, r2 = door(rref, c_r)
    check("the same intake ref again, its prospect DROPPED since: a 200, not INTAKE_NOT_RECEIVABLE",
          st == 200 and "NOT_RECEIVABLE" not in json.dumps(r2), f"{st} {msg(r2)}")
    if st == 200:
        check("…resolved afresh (not replayed): the customer ref reopens the SAME prospect as a draft (owner decision 15)",
              r2.get("replayed") is False and r2.get("counterpartyRef") == r1.get("counterpartyRef")
              and r2.get("matchKind") == "CHANNEL_CUSTOMER_REF"
              and snapshot(r1["counterpartyRef"]).get("lifecycleStatus") == "DRAFT" and CI.counts()[1] == before[1],
              f"{r2} {snapshot(r1['counterpartyRef'])}")
        check("…one SYSTEM INTAKE_PROSPECT_REOPENED on its trail",
              [e.get("actorType") for e in CI.events("counterparty", "Counterparty", r1["counterpartyRef"],
                                                     "INTAKE_PROSPECT_REOPENED")] == ["SYSTEM"])
    st, r3 = door(rref, c_r)
    check("…and the guard, re-pointed (one record per intake ref), now replays that resolution",
          st == 200 and r3.get("replayed") is True and r3.get("counterpartyRef") == r1.get("counterpartyRef"),
          f"{st} {r3}")
    st, a = CI.deliver(CI.envelope("ONLINE", rref, c_r), token=tok)
    check("the intake of that ref is then received on the reopened prospect",
          st == 200 and a.get("duplicate") is False
          and (CI.app_of(a["channelView"]["applicationRef"]) or {}).get("counterpartyRef") == r1.get("counterpartyRef"),
          f"{st} {msg(a)}")
    nref = ref("NDOOR")
    c_n = CI.customer(f"Unreferenced Dyes {RUN} Pvt Ltd")
    n1 = must(*door(nref, c_n), "the door resolves an intake ref with no customer ref to a new prospect")
    must(*call("POST", f"/counterparty/api/initiation/prospects/{n1.get('counterpartyId')}/decision",
               {"proceed": False, "reason": "e2e: lead dropped before the application was written"}, actor=RM),
         "drop that prospect")
    n1_snap = snapshot(n1["counterpartyRef"])
    st, n2 = door(nref, c_n)
    check("with no customer ref: a 200 with a NEW prospect; the dropped one named RECORD_CLOSED for bank users only and"
          " left byte-identical",
          st == 200 and n2.get("created") is True and n2.get("counterpartyRef") != n1.get("counterpartyRef")
          and f"{n1['counterpartyRef']} RECORD_CLOSED" in (n2.get("notLinked") or [])
          and snapshot(n1["counterpartyRef"]) == n1_snap, f"{st} {n2}")
    st, n3 = door(nref, c_n)
    check("…and the guard replays the new prospect from then on",
          st == 200 and n3.get("replayed") is True and n3.get("counterpartyRef") == (n2 or {}).get("counterpartyRef"),
          f"{st} {n3}")

    print("== 8. sixteen distinct deliveries in parallel ==")
    before = CI.counts()
    out, lock = [], threading.Lock()
    envs = [CI.envelope("ONLINE", ref(f"PAR{i:02d}"), CI.customer(f"Parallel Yarns {RUN} No {i} Pvt Ltd"))
            for i in range(16)]

    def go(env):
        try:
            r = CI.deliver(env, token=tok)
        except Exception as e:  # noqa: BLE001 - a client-side timeout is a failure to report, not a crash
            r = (None, f"{type(e).__name__}: {e}")
        with lock:
            out.append(r)

    ts = [threading.Thread(target=go, args=(e,)) for e in envs]
    [t.start() for t in ts]
    [t.join() for t in ts]
    statuses = sorted(str(s) for s, _ in out)
    refs = {b["channelView"]["applicationRef"] for s, b in out if s == 200}
    check("all sixteen are 200 (no 5xx, no INTAKE_BUSY)", statuses == ["200"] * 16,
          [(s, msg(b)[:120]) for s, b in out if s != 200])
    after = CI.counts()
    check("…sixteen distinct applications and sixteen prospects",
          len(refs) == 16 and after[0] == before[0] + 16 and after[1] == before[1] + 16, f"{before} -> {after}")

    print("== 9. every received application has its workflow instance (materialised after the commit) ==")
    probe = sorted(refs)[:4] + [app_ref]
    missing = []
    for r in probe:
        st, wf = call("GET", f"/workflow/api/workflow/instances/{q(r)}", actor=RM)
        inst = (wf or {}).get("instance") if isinstance(wf, dict) else None
        if st != 200 or not isinstance(inst, dict) or inst.get("applicationReference") != r:
            missing.append((r, st))
    check("the workflow holds an instance for each probed intake application", not missing, missing)


if __name__ == "__main__":
    # Review fix a-testhonesty-1: an abort in a fixture (CI's must, the client registration's sys.exit) is a FAIL and a
    # non-zero exit, and CI's own checks / musts count here.
    CI.finish(main, sys.modules[__name__], CI)
