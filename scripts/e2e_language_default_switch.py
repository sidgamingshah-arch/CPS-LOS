#!/usr/bin/env python3
"""e2e_language_default_switch — Theme O week 4 (BDB w4 lane c): the default-language switch, through the gateway.

Shipped and default are two things. The SHIPPED language (en) is the code's own text: never translated, never retired.
The DEFAULT language is governed: what a person with no preference sees and what a counterparty whose preference names
no language is written to. It moves only through POST /config/api/languages/default-switch: one person requests, a
DIFFERENT person approves, and both LANGUAGE records move in one act.

  1. The single-record flip stays refused (400 naming the record and the act).
  2. Request refusals: no X-Actor 400, a system principal 403, a person without the action 403, a short reason 400,
     an inactive target 409 LANGUAGE_NOT_ACTIVE, the default itself 409 LANGUAGE_ALREADY_DEFAULT, a pending LANGUAGE
     record 409 LANGUAGE_SWITCH_PENDING_RECORDS.
  3. Concurrent requests leave exactly one PENDING (409 LANGUAGE_SWITCH_PENDING for the other).
  4. Approve / reject refusals: no X-Actor 400, a system principal 403 (not a person), the requester 403, no role 403,
     a moved pin 409 LANGUAGE_SWITCH_STALE (nothing changes), a pending LANGUAGE record 409, a short reject comment
     400; a decided switch 409 NOT_PENDING.
  5. Apply: two new ACTIVE versions in one act (prior payload with `default` flipped, maker = requester, checker =
     approver), exactly one default, two MASTER_APPROVED naming the switchId, LANGUAGE_DEFAULT_SWITCH_APPLIED.
  6. Under default ar: preferences/me for a person with no preference is ar (DEFAULT); ar texts are still accepted and
     en texts still refused (shipped); en can never be retired; a counterparty preference with no language gets the
     _AR applicant notice, the internal notice in English; a leg that cannot be built in ar (a DECLINE with no reason
     code) is sent through the shipped English template, and the row and LIFECYCLE_NOTICE_LANGUAGE_FALLBACK name en,
     the language actually sent — never "the default language", which is ar now.
  7. The switch back through the act: the LANGUAGE payloads, the preference read and the notice are as before; the
     figures of record are unchanged and no AI event.
The finally restores en as the default through the act (a loud FAIL if it cannot).
"""
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF, q  # noqa: E402

MAKER, CHECKER = "o.maker.cfg", "o.checker.cfg"
REQ, APP = "config.admin", "compliance.officer"
SW = "/config/api/languages/default-switch"
TOKEN = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*}}")


# ---------------------------------------------------------------- helpers (copied minimally from e2e_arabic_rtl)
def submit(type_, key, payload, actor=MAKER):
    return call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                actor=actor)


def author(type_, key, payload):
    rec = must(*submit(type_, key, payload), f"submit {type_}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER), f"approve {type_}/{key}")


def reject_record(rid):
    call("POST", f"/config/api/masters/records/{rid}/reject", {"reason": "test record"}, actor=CHECKER)


def active(type_):
    st, rows = call("GET", f"/config/api/masters/{type_}")
    return [r for r in (rows if st == 200 and isinstance(rows, list) else []) if r.get("status", "ACTIVE") == "ACTIVE"]


def lang_records():
    return {r["recordKey"]: r for r in active("LANGUAGE")}


def default_code():
    d = [k for k, r in lang_records().items() if (r.get("payload") or {}).get("default") is True]
    return d[0] if len(d) == 1 else d


def render(text, values):
    text = str(text or "")
    if any(m.group(1) not in values for m in TOKEN.finditer(text)):
        return None
    return TOKEN.sub(lambda m: str(values[m.group(1)]), text)


def template(key):
    for r in active("EMAIL_TEMPLATE"):
        if r.get("recordKey") == key and not r.get("jurisdiction"):
            return r.get("payload") or {}
    return {}


def outbox(ref, event):
    st, rows = call("GET", f"/decision/api/notifications?subjectRef={q(ref)}&eventType={q(event)}")
    return rows if st == 200 and isinstance(rows, list) else []


def wait_mail(ref, event, timeout=60):
    rows = []
    for _ in range(timeout * 2):
        rows = outbox(ref, event)
        if any("APPLICANT" in (n.get("recipientRoles") or []) for n in rows):
            return rows
        time.sleep(0.5)
    return rows


def arabic(text):
    letters = [c for c in str(text or "") if c.isalpha()]
    return bool(letters) and sum(1 for c in letters if "\u0600" <= c <= "\u06ff") * 2 > len(letters)


def decide(ref, outcome="APPROVE", rationale="Within appetite."):
    d = must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), f"route {ref}")
    body = {"outcome": outcome, "role": d.get("requiredAuthority"), "rationale": rationale, "conditions": []}
    if not d.get("committeeMode"):
        out = must(*call("POST", f"/decision/api/decisions/{ref}/decide", body, actor="cro"), f"decide {ref}")
    else:
        out = d
        for m in H._committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
            st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
            if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
                break
    if not (isinstance(out, dict) and out.get("status") == "DECIDED"):
        raise H.Abort(f"decide {ref}: {str(out)[:300]}")


def applicant_mail(cp, want_key):
    """A deal on `cp` decided APPROVE: (ok, detail) — one applicant mail through `want_key`, byte for byte."""
    ref = H.make_deal(cp)
    decide(ref)
    rows = wait_mail(ref, "LIFECYCLE_APPROVED")
    mail = [n for n in rows if "APPLICANT" in (n.get("recipientRoles") or [])]
    inn = [n for n in rows if "APPLICANT" not in (n.get("recipientRoles") or [])]
    tpl = template(want_key)
    want = [render(tpl.get("subject"), {"reference": ref}), render(tpl.get("body"), {"reference": ref})]
    got = [mail[0].get("renderedSubject"), mail[0].get("renderedBody")] if len(mail) == 1 else None
    ok = len(mail) == 1 and mail[0].get("templateKey") == want_key and None not in want and got == want
    internal_en = bool(inn) and all(n.get("templateKey") == "LIFECYCLE_APPROVED" and not arabic(n.get("renderedBody"))
                                    for n in inn)
    return ok, internal_en, mail, {"templateKey": [m.get("templateKey") for m in mail], "got": got, "want": want}


def notice_rows(ref, event, timeout=60):
    """The lifecycle notice rows of `ref` for `event`, once every one is ENQUEUED (delivered to the outbox)."""
    rows = []
    for _ in range(timeout * 2):
        st, got = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={q(ref)}")
        rows = [r for r in (got if st == 200 and isinstance(got, list) else []) if r.get("eventType") == event]
        if rows and all(r.get("status") == "ENQUEUED" for r in rows):
            return rows
        time.sleep(0.5)
    return rows


def switch_list():
    return must(*call("GET", SW), "list switches")


def request(to, reason="Arabic is the bank's working language for this region.", actor=REQ):
    return call("POST", SW, {"to": to, "reason": reason}, actor=actor)


def approve(sid, actor=APP, comment=None):
    return call("POST", f"{SW}/{sid}/approve", {"comment": comment} if comment else {}, actor=actor)


def reject(sid, comment="Not now: the Arabic catalogue is still illustrative.", actor=APP):
    return call("POST", f"{SW}/{sid}/reject", {"comment": comment}, actor=actor)


def refusal(label, st_b, status, needle):
    st, b = st_b
    check(f"{label} is {status}" + (f" ({needle})" if needle else ""),
          st == status and (needle is None or needle.lower() in msg(b).lower()), (st, msg(b)[:300]))


def clear_pending():
    for s in switch_list().get("switches", []):
        if s.get("status") == "PENDING":
            reject(s["id"], "Cleared by the suite before it starts.", actor=(APP if s["requestedBy"] != APP else REQ))


def restore_en():
    """Back to en as the default, THROUGH THE ACT. True when en is the one active default afterwards."""
    clear_pending()
    if default_code() == "en":
        return True
    st, s = request("en", "Restore the shipped default after the suite.")
    if st != 200:
        return False
    st2, _ = approve(s["id"])
    return st2 == 200 and default_code() == "en"


# ---------------------------------------------------------------- sections
def section_flip():
    print("== 1. The single-record flip stays refused, naming the act ==")
    recs = lang_records()
    for code, val in (("ar", True), ("en", False)):
        p = dict(recs[code]["payload"], default=val)
        st, b = submit("LANGUAGE", code, p)
        check(f"LANGUAGE/{code} default:{str(val).lower()} alone is 400, naming the record and the default-language switch",
              st == 400 and f"LANGUAGE '{code}'" in msg(b) and "default-language switch" in msg(b), (st, msg(b)[:300]))
        if st == 200 and isinstance(b, dict) and b.get("id"):
            reject_record(b["id"])
    st, b = submit("LANGUAGE", "en", dict(recs["en"]["payload"], active=False))
    check("LANGUAGE/en active:false is 400 while en is the default (the default cannot be retired)",
          st == 400 and "default language cannot be retired" in msg(b), (st, msg(b)[:300]))


def section_request_refusals():
    print("== 2. Request refusals ==")
    refusal("no X-Actor", call("POST", SW, {"to": "ar", "reason": "a long enough reason"}, actor=None), 400, "X-Actor")
    refusal("a system principal", request("ar", actor="system.engine"), 403, None)
    refusal("a person without language-default-switch (rm.user)", request("ar", actor="rm.user"), 403,
            "language-default-switch")
    refusal("a reason under 10 characters", request("ar", reason="too short"), 400, "reason")
    refusal("an inactive / unknown language (zy)", request("zy"), 409, "LANGUAGE_NOT_ACTIVE")
    refusal("the default itself (en)", request("en"), 409, "LANGUAGE_ALREADY_DEFAULT")
    recs = lang_records()
    st, rec = submit("LANGUAGE", "ar", dict(recs["ar"]["payload"]))
    try:
        check("a pending LANGUAGE/ar record (to block the switch) is accepted for approval", st == 200, (st, msg(rec)))
        refusal("a request while a LANGUAGE record awaits approval", request("ar"), 409, "LANGUAGE_SWITCH_PENDING_RECORDS")
    finally:
        if st == 200:
            reject_record(rec["id"])
    check("nothing was requested by the refusals", not [s for s in switch_list()["switches"] if s["status"] == "PENDING"])


def section_concurrency():
    print("== 3. Concurrent requests leave one PENDING ==")
    out = []

    def go(actor):
        out.append(request("ar", actor=actor))
    ts = [threading.Thread(target=go, args=(a,)) for a in (REQ, "config.checker")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    oks = [b for st, b in out if st == 200]
    losers = [(st, msg(b)) for st, b in out if st != 200]
    check("exactly one of two concurrent requests is accepted", len(oks) == 1, [st for st, _ in out])
    check("...the other is 409 LANGUAGE_SWITCH_PENDING", len(losers) == 1 and losers[0][0] == 409
          and "LANGUAGE_SWITCH_PENDING" in losers[0][1], losers)
    pend = [s for s in switch_list()["switches"] if s["status"] == "PENDING"]
    check("one PENDING switch is listed", len(pend) == 1, pend)
    return oks[0] if oks else None


def section_decide_refusals(s1):
    print("== 4. Approve / reject refusals; a moved pin is stale ==")
    sid = s1["id"]
    requester = s1["requestedBy"]
    other = APP
    # The decide side refuses an unnamed caller (400) and a non-person (403) exactly as the request side does.
    refusal("approving with no X-Actor", call("POST", f"{SW}/{sid}/approve", {}, actor=None), 400, "X-Actor")
    refusal("rejecting with no X-Actor", call("POST", f"{SW}/{sid}/reject",
                                              {"comment": "Not now: the Arabic catalogue is still illustrative."},
                                              actor=None), 400, "X-Actor")
    refusal("a system principal approving", approve(sid, actor="system.engine"), 403, "not a person")
    refusal("a system principal rejecting", reject(sid, actor="system.engine"), 403, "not a person")
    now = [s for s in switch_list()["switches"] if s["id"] == sid]
    check("...after those refusals the switch is still PENDING and en is still the default",
          len(now) == 1 and now[0].get("status") == "PENDING" and default_code() == "en", (now, default_code()))
    refusal("the requester approving", approve(sid, actor=requester), 403, "different person")
    refusal("the requester rejecting", reject(sid, actor=requester), 403, "different person")
    refusal("a person without the action approving (rm.user)", approve(sid, actor="rm.user"), 403, None)
    refusal("a reject comment under 10 characters", reject(sid, comment="no"), 400, "comment")
    check("the coverage of ar is stated on the request (shown, never a gate)", isinstance(s1.get("coverage"), dict)
          and "applicantTemplatesMissing" in s1["coverage"] and "uiTranslationEntries" in s1["coverage"], s1.get("coverage"))
    before = lang_records()
    author("LANGUAGE", "ar", dict(before["ar"]["payload"]))   # moves ar's version (same payload)
    st, b = approve(sid, actor=other)
    after = lang_records()
    check("approve after the pinned ar version moved is 409 LANGUAGE_SWITCH_STALE", st == 409
          and "LANGUAGE_SWITCH_STALE" in msg(b), (st, msg(b)[:300]))
    check("...and nothing changed (en still the default, en's version unchanged)", default_code() == "en"
          and after["en"]["version"] == before["en"]["version"], (default_code(), after["en"]["version"]))
    st, b = reject(sid, actor=other)
    check("the stale switch is rejected by a different person", st == 200 and b.get("status") == "REJECTED", (st, b))
    refusal("approving a rejected switch", approve(sid, actor=other), 409, "LANGUAGE_SWITCH_NOT_PENDING")
    st, s2 = request("ar")
    s2 = must(st, s2, "request (second)")
    recs = lang_records()
    st, rec = submit("LANGUAGE", "en", dict(recs["en"]["payload"]))
    try:
        refusal("approve while a LANGUAGE record awaits approval", approve(s2["id"]), 409,
                "LANGUAGE_SWITCH_PENDING_RECORDS")
    finally:
        if st == 200:
            reject_record(rec["id"])
    return s2


def section_apply(s2):
    print("== 5. Apply: both records in one act ==")
    before = lang_records()
    st, b = approve(s2["id"], comment="Approved for the regional rollout.")
    check("a different person holding the action approves: APPLIED", st == 200 and b.get("status") == "APPLIED", (st, b))
    after = lang_records()
    check("exactly one active default, and it is ar", default_code() == "ar", default_code())
    for code, want in (("en", False), ("ar", True)):
        a, p = after[code], before[code]
        same = {k: v for k, v in a["payload"].items() if k != "default"} == {k: v for k, v in p["payload"].items()
                                                                               if k != "default"}
        check(f"LANGUAGE/{code}: a new version (a rejected one keeps its number), the prior payload verbatim with default {str(want).lower()}",
              a["version"] > p["version"] and a["payload"].get("default") is want and same,
              (p["version"], a["version"], a["payload"]))
        check(f"LANGUAGE/{code}: maker = the requester, checker = the approver",
              a.get("maker") == s2["requestedBy"] and a.get("checker") == APP, (a.get("maker"), a.get("checker")))
    ev = []
    for code in ("en", "ar"):
        ev += [e for e in H.audit("config", "Master:LANGUAGE", code) if e.get("eventType") == "MASTER_APPROVED"
               and str((e.get("detail") or {}).get("switchId")) == str(s2["id"])]
    check("two MASTER_APPROVED events name the switchId", len(ev) == 2, len(ev))
    ap = [e for e in H.audit("config", "LanguageDefaultSwitch", str(s2["id"]))
          if e.get("eventType") == "LANGUAGE_DEFAULT_SWITCH_APPLIED"]
    check("LANGUAGE_DEFAULT_SWITCH_APPLIED, HUMAN, by the approver", len(ap) == 1 and ap[0].get("actorType") == "HUMAN"
          and ap[0].get("actor") == APP, ap)
    rq = [e for e in H.audit("config", "LanguageDefaultSwitch", str(s2["id"]))
          if e.get("eventType") == "LANGUAGE_DEFAULT_SWITCH_REQUESTED"]
    check("LANGUAGE_DEFAULT_SWITCH_REQUESTED, HUMAN, by the requester", len(rq) == 1 and rq[0].get("actor") == s2["requestedBy"],
          rq)
    refusal("approving it again", approve(s2["id"]), 409, "LANGUAGE_SWITCH_NOT_PENDING")
    return before


def section_under_ar(cp_none):
    print("== 6. Under default ar ==")
    nobody = f"nopref.{SUF}"
    st, me = call("GET", "/config/api/preferences/me", actor=nobody)
    check("preferences/me for a person with no preference: ar, source DEFAULT, rtl",
          st == 200 and me.get("language") == "ar" and me.get("source") == "DEFAULT" and me.get("direction") == "rtl", me)
    st, b = submit("UI_TRANSLATION", f"ar:zzswitch{SUF}", {"language": "ar", "namespace": f"zzswitch{SUF}",
                                                           "entries": {f"Switch probe {SUF}": "نص تجريبي"}, "illustrative": True})
    check("an ar UI_TRANSLATION is still accepted (ar is the default, not the shipped language)", st == 200, (st, msg(b)))
    if st == 200:
        reject_record(b["id"])
    st, b = submit("UI_TRANSLATION", f"en:zzswitch{SUF}", {"language": "en", "namespace": f"zzswitch{SUF}",
                                                           "entries": {f"Switch probe {SUF}": "Switch probe"}})
    check("an en UI_TRANSLATION is still refused: en is the shipped language", st == 400 and "shipped language" in msg(b),
          (st, msg(b)[:300]))
    if st == 200:
        reject_record(b["id"])
    st, b = submit("LANGUAGE", "en", dict(lang_records()["en"]["payload"], active=False))
    check("en (no longer the default) can still never be retired", st == 400 and "shipped language" in msg(b),
          (st, msg(b)[:300]))
    if st == 200:
        reject_record(b["id"])
    st, b = submit("DECLINE_REASON", f"DR_ZZSW_{SUF}", {"label": "probe", "customerText": "A probe.",
                                                        "customerTexts": {"en": "A probe."}, "active": True})
    check("customerTexts.en is still refused: en is the shipped language", st == 400 and "shipped language" in msg(b),
          (st, msg(b)[:300]))
    if st == 200:
        reject_record(b["id"])
    time.sleep(11)   # the notice reader's LANGUAGE cache (10 s) sees the new default
    ok, internal_en, mail, det = applicant_mail(cp_none, "LIFECYCLE_APPROVED_APPLICANT_AR")
    check("a counterparty preference with NO language gets LIFECYCLE_APPROVED_APPLICANT_AR, byte for byte",
          ok and mail and arabic(mail[0].get("renderedBody")), det)
    check("...the internal notice stays in English", internal_en, det)
    # A leg that cannot be built in ar falls back to the SHIPPED language's template (unsuffixed, English), and the
    # record names that language. A DECLINE with no reason code: LIFECYCLE_DECLINED_APPLICANT_AR quotes a reason.
    ref = H.make_deal(cp_none)
    decide(ref, "DECLINE", "Outside appetite.")
    rows = notice_rows(ref, "LIFECYCLE_DECLINED")
    mail = [n for n in wait_mail(ref, "LIFECYCLE_DECLINED") if "APPLICANT" in (n.get("recipientRoles") or [])]
    why = "LIFECYCLE_DECLINED_APPLICANT_AR quotes a reason but the notice names no reason code"
    check("a DECLINE with no reason code under default ar: one applicant mail through the shipped"
          " LIFECYCLE_DECLINED_APPLICANT, in English", len(mail) == 1
          and mail[0].get("templateKey") == "LIFECYCLE_DECLINED_APPLICANT" and not arabic(mail[0].get("renderedBody")),
          [(m.get("templateKey"), str(m.get("renderedBody"))[:80]) for m in mail])
    out = str(rows[0].get("applicantOutcome")) if rows else ""
    check("...the row states the fallback and the language sent: en, the shipped one",
          out.endswith(f"; language fallback: {why}; language: en"), out)
    stamp = [e for e in H.audit("decision", (rows[0].get("subjectType") if rows else "CreditDecision"), ref)
             if e.get("eventType") == "LIFECYCLE_NOTICE_LANGUAGE_FALLBACK"]
    want = f"LIFECYCLE_DECLINED notice for {ref}: the applicant was told in the shipped language (en) — {why}"
    check("...and LIFECYCLE_NOTICE_LANGUAGE_FALLBACK (engine) says the applicant was told in the shipped language (en),"
          " not 'the default language' (ar now)", len(stamp) == 1 and stamp[0].get("summary") == want
          and str(stamp[0].get("actorType")) == "SYSTEM", [(e.get("summary"), e.get("actorType")) for e in stamp])


def section_back(before_payloads, cp_none):
    print("== 7. The switch back through the act ==")
    st, s = request("en", "Back to the shipped default after the trial.")
    s = must(st, s, "request back to en")
    st, b = approve(s["id"])
    check("switching back to en through the act: APPLIED", st == 200 and b.get("status") == "APPLIED", (st, b))
    now = lang_records()
    check("the LANGUAGE payloads are the originals again", all(now[c]["payload"] == before_payloads[c]["payload"]
                                                               for c in ("en", "ar")),
          {c: now[c]["payload"] for c in ("en", "ar")})
    st, me = call("GET", "/config/api/preferences/me", actor=f"nopref2.{SUF}")
    check("preferences/me with no preference: en, DEFAULT, ltr", me.get("language") == "en" and me.get("source") == "DEFAULT"
          and me.get("direction") == "ltr", me)
    time.sleep(11)
    ok, internal_en, mail, det = applicant_mail(cp_none, "LIFECYCLE_APPROVED_APPLICANT")
    check("a preference with no language gets the English LIFECYCLE_APPROVED_APPLICANT again, byte for byte",
          ok and not arabic(mail[0].get("renderedBody")), det)


def run(_provider):
    check("before: en is the one default", default_code() == "en", default_code())
    clear_pending()
    cp_none = H.make_cp("OSwitch", "rm.user")
    author("APPLICANT_CHANNEL_PREFERENCE", cp_none["reference"],
           {"channels": ["EMAIL"], "email": f"sw.{SUF}@applicant.invalid", "active": True})
    probe = H.make_deal(cp_none)
    figs = H.figures_of_record(probe)
    try:
        section_flip()
        section_request_refusals()
        s1 = section_concurrency()
        if not s1:
            raise H.Abort("no switch was requested")
        s2 = section_decide_refusals(s1)
        before = section_apply(s2)
        section_under_ar(cp_none)
        section_back(before, cp_none)
    finally:
        print("== restore: en is the default (through the act) ==")
        check("restore: en is the one active default, no switch pending", restore_en()
              and not [s for s in switch_list()["switches"] if s["status"] == "PENDING"], default_code())
    print("== 8. Invariants ==")
    check("the probe deal's figures of record are byte-identical", H.figures_of_record(probe) == figs)
    ids = [str(x["id"]) for x in switch_list()["switches"]]
    trail = [e for i in ids for e in H.audit("config", "LanguageDefaultSwitch", i)]
    trail += [e for c in ("en", "ar") for e in H.audit("config", "Master:LANGUAGE", c)]
    check("the switches' and LANGUAGE's trails were read", len(trail) > 0, len(trail))
    check("no AI event on any switch or LANGUAGE record", not [e for e in trail if e.get("actorType") == "AI"])


if __name__ == "__main__":
    H.main_with("e2e_language_default_switch", run)
