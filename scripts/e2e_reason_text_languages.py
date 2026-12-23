#!/usr/bin/env python3
"""
e2e_reason_text_languages — U1a, the reason-text language rule (DecisioningMasterValidator.customerTextLanguages).

Before U1a, once a LANGUAGE was retired every edit of a DECLINE_REASON that carried a text in it was refused ("is not
an active Language") unless the edit retired the code — so a bank that retires a language can no longer edit a seeded
reason code (the seeded codes carry customerTexts.ar). The rule now: an EXISTING code may keep, or correct, a text in a
retired language its live ACTIVE record already carries (MasterDataService.findActive); a language key the live record
does not carry, and every key of a NEW code, must still be ACTIVE; the script and shipped-language checks still apply;
an unknown language is still 400. Gateway-driven against the running stack, following e2e_arabic_rtl §3b's probe
pattern with this suite's own probe codes (qx, qy; Latin script) and a run suffix. Maker != checker throughout.

  1. LANGUAGE qx active; DECLINE_REASON DR_TXT_<suffix> with customerTexts {qx: ...}.  Also LANGUAGE qy, then retired.
  2. qx retired.
  3. An edit of DR_TXT_<suffix> that is not a retirement and keeps the qx text: submit and approve both 200 (the
     mutation-proof case).
  4. The qx text corrected (Latin script): accepted and approved.
  5. The same key with a non-Latin text: refused, "script".
  6. A second retired language key (qy), not on the live record: refused, "not an active".
  7. A NEW code carrying qx: refused, "not an active".
  8. An unknown language key: 400.
  9. Read-only: the seeded DECLINE_REASON records carry customerTexts.ar (the trap's precondition).
 10. finally: the probe code and both probe languages are left retired, nothing pending.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF  # noqa: E402

MAKER, CHECKER = "u1a.maker.cfg", "u1a.checker.cfg"
LANG, LANG2, UNKNOWN = "qx", "qy", "qz"   # unassigned two-letter codes: probes only


def submit(type_, key, payload, actor=MAKER):
    return call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                actor=actor)


def approve(rec_id):
    return call("POST", f"/config/api/masters/records/{rec_id}/approve", actor=CHECKER)


def reject(rec_id):
    return call("POST", f"/config/api/masters/records/{rec_id}/reject", {"reason": "test record"}, actor=CHECKER)


def author(type_, key, payload):
    rec = must(*submit(type_, key, payload), f"submit {type_}/{key}")
    return must(*approve(rec["id"]), f"approve {type_}/{key}")


def accepted(label, type_, key, payload):
    st, b = submit(type_, key, payload)
    st2, b2 = approve(b["id"]) if st == 200 and isinstance(b, dict) and b.get("id") else (None, None)
    check(f"{type_}: {label}: submit and approve both 200", st == 200 and st2 == 200,
          (st, msg(b)[:240], st2, msg(b2)[:240]))
    return st == 200 and st2 == 200


def refused(label, type_, key, payload, needle):
    st, b = submit(type_, key, payload)
    ok = st == 400 and f"{type_} '{key}'" in msg(b) and needle.lower() in msg(b).lower()
    check(f"{type_}: {label} is 400, naming the record ({needle})", ok, (st, msg(b)[:300]))
    if st == 200 and isinstance(b, dict) and b.get("id"):
        reject(b["id"])


def live_payload(type_, key):
    st, b = call("GET", f"/config/api/masters/{type_}/{H.q(key)}")
    return b.get("payload") if st == 200 and isinstance(b, dict) else None


def strict_rows(path):
    st, rows = call("GET", path)
    return rows if st == 200 and isinstance(rows, list) else None


def language(code, active):
    return {"label": f"Probe {code}", "nativeLabel": f"Probe {code}", "direction": "ltr", "script": "LATIN",
            "default": False, "active": active}


def run(_provider=None):
    code, new_code = f"DR_TXT_{SUF}", f"DR_TXT_NEW_{SUF}"
    reason = {"label": f"U1a reason-text probe {SUF}", "customerText": "A probe reason.",
              "customerTexts": {LANG: "Une raison sonde."}, "active": True}
    try:
        print("\n== 1-2. a probe language carried by a reason code, then retired ==")
        author("LANGUAGE", LANG, language(LANG, True))
        author("LANGUAGE", LANG2, language(LANG2, True))
        author("DECLINE_REASON", code, reason)
        author("LANGUAGE", LANG2, language(LANG2, False))
        author("LANGUAGE", LANG, language(LANG, False))
        langs = strict_rows("/config/api/masters/LANGUAGE") or []
        retired = {r["recordKey"] for r in langs if (r.get("payload") or {}).get("active") is False}
        check(f"both probe languages ({LANG}, {LANG2}) are retired", {LANG, LANG2} <= retired, sorted(retired))
        check("the reason code's live record carries the retired language's text",
              (live_payload("DECLINE_REASON", code) or {}).get("customerTexts", {}).get(LANG) == "Une raison sonde.")

        print("\n== 3. an edit that is not a retirement keeps the retired language's text ==")
        accepted("an edit (not a retirement) that keeps its text in the retired language", "DECLINE_REASON", code,
                 dict(reason, label=f"U1a reason-text probe {SUF} (edited)"))
        check("the edit is live and still carries the text",
              (live_payload("DECLINE_REASON", code) or {}).get("label", "").endswith("(edited)")
              and (live_payload("DECLINE_REASON", code) or {}).get("customerTexts", {}).get(LANG) == "Une raison sonde.")

        print("\n== 4-8. corrections, refusals ==")
        corrected = dict(reason, customerTexts={LANG: "Une raison sonde corrigée."})
        accepted("correcting the retired language's text (Latin script)", "DECLINE_REASON", code, corrected)
        refused("the retired language's text in another script", "DECLINE_REASON", code,
                dict(reason, customerTexts={LANG: "سبب تجريبي"}), needle="script")
        refused("a second retired language the live record does not carry", "DECLINE_REASON", code,
                dict(corrected, customerTexts={LANG: "Une raison sonde corrigée.", LANG2: "Une autre raison."}),
                needle="not an active")
        refused("a NEW code carrying the retired language", "DECLINE_REASON", new_code, reason, needle="not an active")
        st, b = submit("DECLINE_REASON", code, dict(corrected, customerTexts={UNKNOWN: "Une raison."}))
        check("DECLINE_REASON: an unknown language key is 400", st == 400 and UNKNOWN in msg(b), (st, msg(b)[:240]))
        if st == 200 and isinstance(b, dict) and b.get("id"):
            reject(b["id"])

        print("\n== 9. the trap's precondition: the seeded reason codes carry customerTexts.ar ==")
        rows = strict_rows("/config/api/masters/DECLINE_REASON")
        seeded = [r for r in (rows or []) if r.get("maker") == "seed.maker"]
        with_ar = [r["recordKey"] for r in seeded if "ar" in ((r.get("payload") or {}).get("customerTexts") or {})]
        check("the seeded DECLINE_REASON records carry customerTexts.ar", rows is not None and len(with_ar) > 0,
              {"seeded": [r.get("recordKey") for r in seeded][:20], "with ar": with_ar[:20]})
    finally:
        print("\n== 10. cleanup: the probe code and languages retired, nothing pending ==")
        keys = {("DECLINE_REASON", code), ("DECLINE_REASON", new_code), ("LANGUAGE", LANG), ("LANGUAGE", LANG2)}
        queue = strict_rows("/config/api/masters/queue/pending")
        for r in queue or []:
            if (r.get("masterType"), r.get("recordKey")) in keys and r.get("id"):
                reject(r["id"])
        p = live_payload("DECLINE_REASON", code)
        if p is not None and p.get("active") is not False:
            st, b = submit("DECLINE_REASON", code, dict(p, active=False))
            if st == 200 and isinstance(b, dict) and b.get("id") and approve(b["id"])[0] != 200:
                reject(b["id"])
        for lang in (LANG, LANG2):
            lp = live_payload("LANGUAGE", lang)
            if lp is not None and lp.get("active") is not False:
                st, b = submit("LANGUAGE", lang, language(lang, False))
                if st == 200 and isinstance(b, dict) and b.get("id") and approve(b["id"])[0] != 200:
                    reject(b["id"])
        after = strict_rows("/config/api/masters/queue/pending")
        left = [f"{r.get('masterType')}/{r.get('recordKey')}" for r in (after or [])
                if (r.get("masterType"), r.get("recordKey")) in keys]
        code_live = live_payload("DECLINE_REASON", code)
        langs_live = [lg for lg in (LANG, LANG2) if (live_payload("LANGUAGE", lg) or {}).get("active") is not False]
        check("the probe code and both probe languages are left retired, none pending",
              after is not None and not left and (code_live is None or code_live.get("active") is False)
              and not langs_live, {"pending": left, "code": code_live, "languages live": langs_live})


if __name__ == "__main__":
    H.main_with("e2e_reason_text_languages", run)
