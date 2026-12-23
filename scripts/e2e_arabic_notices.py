#!/usr/bin/env python3
"""e2e_arabic_notices — Theme O week 4 (BDB w4 lane c): Arabic applicant notices for the servicing events, and the
spaced customer-reason placeholder, through the gateway.

  1. Seeded: LIFECYCLE_WITHDRAWN / DISBURSED / CLOSED / SETTLED _APPLICANT_AR, each in Arabic script, each naming
     exactly its English counterpart's placeholders, field by field. SETTLED is asserted as seeded only (no act records
     LIFECYCLE_SETTLED on this stack).
  2. Driven live for an ar-preferring counterparty (drivers copied minimally from e2e_lifecycle_notifications §4 / §5,
     never imported): WITHDRAWN (origination), CLOSED (counterparty), DISBURSED (decision). Each applicant e-mail is
     the _AR template rendered with the notice's own variables, byte for byte; the internal notice stays English; a
     re-sweep sends nothing twice.
  3. The spaced placeholder. A probe language `zy` (never `zz`, which e2e_arabic_rtl retires) with a probe
     LIFECYCLE_DECLINED_APPLICANT_ZY that quotes `{{ customerReasonText }}` WITH spaces:
       a. a reason code with customerTexts.zy: its text stands in the placeholder's place, no `{{` left;
       b. a code without one: the shipped language (en), `; language fallback: …; language: en`,
          LIFECYCLE_NOTICE_LANGUAGE_FALLBACK naming the shipped language;
       c. no reason code: the "quotes a reason but the notice names no reason code" fallback (fails if
          REASON_PLACEHOLDER loses its \\s*).
     Then the same three with an UNSPACED control template.
  The probe language is retired in a strict finally (a loud FAIL if it cannot be).
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF, q  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAKER, CHECKER = "o.maker.cfg", "o.checker.cfg"
PROBE = "zy"
TOKEN = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*}}")
EVENTS = ("LIFECYCLE_WITHDRAWN", "LIFECYCLE_DISBURSED", "LIFECYCLE_CLOSED", "LIFECYCLE_SETTLED")


# ---------------------------------------------------------------- helpers
def submit(type_, key, payload, actor=MAKER):
    return call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                actor=actor)


def author(type_, key, payload):
    rec = must(*submit(type_, key, payload), f"submit {type_}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER), f"approve {type_}/{key}")


def active(type_):
    st, rows = call("GET", f"/config/api/masters/{type_}")
    return [r for r in (rows if st == 200 and isinstance(rows, list) else []) if r.get("status", "ACTIVE") == "ACTIVE"]


def template(key):
    for r in active("EMAIL_TEMPLATE"):
        if r.get("recordKey") == key and not r.get("jurisdiction"):
            return r.get("payload") or {}
    return {}


def render(text, values):
    text = str(text or "")
    if any(m.group(1) not in values for m in TOKEN.finditer(text)):
        return None
    return TOKEN.sub(lambda m: str(values[m.group(1)]), text)


def names(text):
    return sorted({m.group(1) for m in TOKEN.finditer(str(text or ""))})


def arabic(text):
    letters = [c for c in str(text or "") if c.isalpha()]
    return bool(letters) and sum(1 for c in letters if "\u0600" <= c <= "\u06ff") * 2 > len(letters)


def notices(svc, ref):
    st, rows = call("GET", f"/{svc}/api/notifications/lifecycle-notices?subjectRef={q(ref)}")
    return rows if st == 200 and isinstance(rows, list) else []


def wait_notice(svc, ref, event, timeout=60):
    rows = []
    for _ in range(timeout * 2):
        rows = [r for r in notices(svc, ref) if r.get("eventType") == event]
        if rows and all(r.get("status") == "ENQUEUED" for r in rows):
            return rows
        time.sleep(0.5)
    return rows


def outbox(svc, ref, event):
    st, rows = call("GET", f"/{svc}/api/notifications?subjectRef={q(ref)}&eventType={q(event)}")
    return rows if st == 200 and isinstance(rows, list) else []


def applicant(rows):
    return [n for n in rows if "APPLICANT" in (n.get("recipientRoles") or [])]


def internal(rows):
    return [n for n in rows if "APPLICANT" not in (n.get("recipientRoles") or [])]


def vars_of(mail):
    v = mail.get("vars")
    return v if isinstance(v, dict) else {}


def prefer(cp, language):
    payload = {"channels": ["EMAIL"], "email": f"an.{SUF}.{cp['reference'][-6:]}@applicant.invalid", "active": True}
    if language:
        payload["language"] = language
    author("APPLICANT_CHANNEL_PREFERENCE", cp["reference"], payload)


def decide(ref, outcome, rationale, reason_code=None):
    d = must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), f"route {ref}")
    body = {"outcome": outcome, "role": d.get("requiredAuthority"), "rationale": rationale, "conditions": []}
    if reason_code:
        body["reasonCode"] = reason_code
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


# ---------------------------------------------------------------- 1. seeded
def section_seeded():
    print("== 1. The four servicing _AR applicant templates are seeded ==")
    for ev in EVENTS:
        ar, en = template(f"{ev}_APPLICANT_AR"), template(f"{ev}_APPLICANT")
        check(f"{ev}_APPLICANT_AR is seeded, illustrative, language ar", ar and ar.get("language") == "ar"
              and ar.get("illustrative") is True, ar)
        check(f"...its subject and body are Arabic script (placeholders aside)",
              arabic(TOKEN.sub("", str(ar.get("subject")))) and arabic(TOKEN.sub("", str(ar.get("body")))), ar)
        check(f"...naming exactly {ev}_APPLICANT's placeholders, field by field",
              bool(en) and names(ar.get("subject")) == names(en.get("subject"))
              and names(ar.get("body")) == names(en.get("body")),
              {f: (names(ar.get(f)), names(en.get(f))) for f in ("subject", "body")})
        check("...plain text (no markup)", "<" not in str(ar.get("body")) and ">" not in str(ar.get("body")))


def assert_ar_mail(svc, ref, event, label, expect_vars):
    rows = wait_notice(svc, ref, event)
    box = outbox(svc, ref, event)
    mail = applicant(box)
    key = f"{event}_APPLICANT_AR"
    tpl = template(key)
    v = vars_of(mail[0]) if len(mail) == 1 else {}
    want = [render(tpl.get("subject"), v), render(tpl.get("body"), v)]
    got = [mail[0].get("renderedSubject"), mail[0].get("renderedBody")] if len(mail) == 1 else None
    check(f"{label}: one applicant e-mail through {key}, byte for byte the template rendered with its variables",
          len(mail) == 1 and mail[0].get("templateKey") == key and None not in want and got == want
          and arabic(got[1]), {"keys": [m.get("templateKey") for m in mail], "got": got, "want": want})
    check(f"...its variables are the act's ({', '.join(sorted(expect_vars))})",
          all(str(v.get(k)) == str(val) for k, val in expect_vars.items()), {k: v.get(k) for k in expect_vars})
    check("...the row says the language it used", rows and "language: ar" in str(rows[0].get("applicantOutcome")), rows[:1])
    inn = internal(box)
    check("...the internal notice stays in English", inn and all(n.get("templateKey") == event
                                                                 and not arabic(n.get("renderedBody")) for n in inn),
          [(n.get("templateKey"), str(n.get("renderedBody"))[:60]) for n in inn])
    return len(mail)


# ---------------------------------------------------------------- 2. live servicing events
def section_live():
    print("== 2. WITHDRAWN, CLOSED and DISBURSED in Arabic ==")
    cpW = H.make_cp("ANW", "rm.user")
    cpX = H.make_cp("ANX", "rm.user")
    cpP = H.make_cp("ANP", "rm.user")
    for c in (cpW, cpX, cpP):
        prefer(c, "ar")
    refW = H.make_deal(cpW, rated=False)
    refP = H.make_deal(cpP)
    time.sleep(11)   # the notice reader's master cache (10 s) sees the new preferences

    # WITHDRAWN (e2e_lifecycle_notifications §4): the deal's RM withdraws it.
    must(*call("PATCH", f"/origination/api/applications/{refW}/status", {"status": "WITHDRAWN"}, actor="rm.user"),
         "withdraw")
    counts = {("origination", refW, "LIFECYCLE_WITHDRAWN"): assert_ar_mail("origination", refW, "LIFECYCLE_WITHDRAWN",
                                                                           "WITHDRAWN", {"reference": refW})}
    # CLOSED (§4): the relationship is closed.
    must(*call("POST", f"/counterparty/api/counterparties/{cpX['id']}/close", {"reason": "relationship exited"},
               actor="rm.user"), "close")
    counts[("counterparty", cpX["reference"], "LIFECYCLE_CLOSED")] = assert_ar_mail(
        "counterparty", cpX["reference"], "LIFECYCLE_CLOSED", "CLOSED", {"counterpartyRef": cpX["reference"]})
    # DISBURSED (§5): limit tree, CPs cleared, a tranche requested, authorised and released.
    st, facs = call("GET", f"/origination/api/applications/{refP}/facilities")
    fref = must(st, facs, "facilities")[0]["reference"]
    must(*call("POST", f"/limits/api/limits/build/{refP}", actor="credit.ops"), "limit tree")
    call("POST", f"/decision/api/cps/{refP}/seed", actor="credit.ops")
    st, reg = call("GET", f"/decision/api/cps/{refP}")
    for c in (reg or []):
        if c.get("mandatory") and c.get("status") == "OPEN":
            call("POST", f"/decision/api/cps/{c['id']}/clear", {"evidenceRef": "DOC-" + c["code"]}, actor="cad.maker")
    d1 = must(*call("POST", f"/decision/api/disbursement/{refP}/request",
                    {"facilityRef": fref, "amount": 20_000_000, "currency": "INR", "purpose": "tranche 1"},
                    actor="credit.ops"), "request disbursement")
    call("POST", f"/decision/api/disbursement/{d1['id']}/authorize", {}, actor="credit.officer")
    must(*call("POST", f"/decision/api/disbursement/{d1['id']}/release", actor="treasury.ops"), "release")
    counts[("decision", refP, "LIFECYCLE_DISBURSED")] = assert_ar_mail(
        "decision", refP, "LIFECYCLE_DISBURSED", "DISBURSED",
        {"reference": refP, "facilityRef": fref, "amount": 20000000, "currency": "INR"})
    for svc in ("origination", "counterparty", "decision"):
        for _ in range(2):
            call("POST", f"/{svc}/api/notifications/lifecycle-notices/sweep", actor="o.ops")
    again = {k: len(applicant(outbox(*k))) for k in counts}
    check("two re-sweeps in each service send nothing twice", again == counts, (again, counts))


# ---------------------------------------------------------------- 3. the spaced placeholder
def probe_case(cp, label, key_tpl, code, want_text):
    ref = H.make_deal(cp)
    decide(ref, "DECLINE", "Outside a probe criterion.", reason_code=code)
    rows = wait_notice("decision", ref, "LIFECYCLE_DECLINED")
    mail = applicant(outbox("decision", ref, "LIFECYCLE_DECLINED"))
    out = str(rows[0].get("applicantOutcome")) if rows else ""
    stamp = [e for e in H.audit("decision", (rows[0].get("subjectType") if rows else "CreditDecision"), ref)
             if e.get("eventType") == "LIFECYCLE_NOTICE_LANGUAGE_FALLBACK"]
    return ref, mail, out, stamp


def section_placeholder():
    print("== 3. The spaced {{ customerReasonText }} placeholder ==")
    with_zy = f"DR_ZY_{SUF}"
    without = f"DR_ZYN_{SUF}"
    zy_text = f"Probe reason in the probe language {SUF}"
    en_text = f"A probe reason with no probe-language text {SUF}."
    author("LANGUAGE", PROBE, {"label": "Probe Z", "nativeLabel": "Probe Z", "direction": "ltr", "script": "LATIN",
                               "default": False, "active": True})
    try:
        author("DECLINE_REASON", with_zy, {"label": f"Probe zy {SUF}", "customerText": f"Probe reason {SUF}.",
                                           "customerTexts": {PROBE: zy_text}, "active": True})
        author("DECLINE_REASON", without, {"label": f"Probe no zy {SUF}", "customerText": en_text, "active": True})
        cp = H.make_cp("ANZ", "rm.user")
        prefer(cp, PROBE)
        key = "LIFECYCLE_DECLINED_APPLICANT_ZY"
        for variant, placeholder in (("spaced", "{{ customerReasonText }}"), ("unspaced control", "{{customerReasonText}}")):
            author("EMAIL_TEMPLATE", key, {"subject": "Probe decision on {{reference}}", "language": PROBE,
                                           "body": f"Probe decline of {{{{reference}}}}: {placeholder} (probe).",
                                           "illustrative": True})
            check(f"[{variant}] the probe template holds the placeholder as written",
                  placeholder in str(template(key).get("body")), template(key))
            time.sleep(11)
            ref, mail, out, stamp = probe_case(cp, variant, key, with_zy, zy_text)
            body = str(mail[0].get("renderedBody")) if len(mail) == 1 else ""
            check(f"[{variant}] a. a code with customerTexts.zy: one mail through {key}, its text in the placeholder's"
                  " place, no {{ left", len(mail) == 1 and mail[0].get("templateKey") == key
                  and body == f"Probe decline of {ref}: {zy_text} (probe)." and "{{" not in body,
                  {"keys": [m.get("templateKey") for m in mail], "body": body})
            ref, mail, out, stamp = probe_case(cp, variant, key, without, en_text)
            check(f"[{variant}] b. a code without customerTexts.zy: the shipped-language template",
                  len(mail) == 1 and mail[0].get("templateKey") == "LIFECYCLE_DECLINED_APPLICANT",
                  [m.get("templateKey") for m in mail])
            check(f"[{variant}] ...the row says '; language fallback: no customerTexts.zy on' the code, then names en",
                  f"language fallback: no customerTexts.{PROBE} on {without}" in out and out.endswith("; language: en"),
                  out)
            check(f"[{variant}] ...and LIFECYCLE_NOTICE_LANGUAGE_FALLBACK, by the engine, naming the shipped language",
                  len(stamp) == 1 and str(stamp[0].get("actorType")) == "SYSTEM"
                  and "told in the shipped language (en)" in str(stamp[0].get("summary")), stamp)
            ref, mail, out, stamp = probe_case(cp, variant, key, None, None)
            check(f"[{variant}] c. no reason code: the shipped-language template", len(mail) == 1
                  and mail[0].get("templateKey") == "LIFECYCLE_DECLINED_APPLICANT", [m.get("templateKey") for m in mail])
            check(f"[{variant}] ...because the template quotes a reason but the notice names no reason code",
                  f"{key} quotes a reason but the notice names no reason code" in out, out)
    finally:
        print("== restore: retire the probe codes and the probe language ==")
        for code in (with_zy, without):
            r = [x for x in active("DECLINE_REASON") if x.get("recordKey") == code]
            if r and r[0]["payload"].get("active") is not False:
                st, rec = submit("DECLINE_REASON", code, dict(r[0]["payload"], active=False))
                if st == 200:
                    call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER)
        z = [x for x in active("LANGUAGE") if x.get("recordKey") == PROBE]
        if z and z[0]["payload"].get("active") is not False:
            st, rec = submit("LANGUAGE", PROBE, dict(z[0]["payload"], active=False))
            if st == 200:
                call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER)
        z = [x for x in active("LANGUAGE") if x.get("recordKey") == PROBE]
        check("restore: the probe language zy is retired", not z or z[0]["payload"].get("active") is False, z)


def run(_provider):
    check("before: the probe language zy is not active",
          not [x for x in active("LANGUAGE") if x.get("recordKey") == PROBE and x["payload"].get("active") is not False])
    section_seeded()
    section_live()
    section_placeholder()


if __name__ == "__main__":
    H.main_with("e2e_arabic_notices", run)
