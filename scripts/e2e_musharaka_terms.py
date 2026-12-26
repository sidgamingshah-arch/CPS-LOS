#!/usr/bin/env python3
"""
Theme T, week 4 (T6): a Musharaka's profit-sharing ratio as an entered and confirmed term, on a PRIVATE stack
(scripts/_islamic_fixture.py over _ai_safety_harness.Stack, OS-assigned ports), driven through its gateway.

  - entry (`POST /origination/api/applications/{ref}/facilities/{id}/islamic-terms`): X-Actor 400, a principal
    without ISLAMIC_TERM_ENTER or a non-person 403, a facility that is not a MUSHARAKA 409, shares outside (0, 1), over
    four decimals or not summing to 1 400, a loss-sharing key 400, an unknown term 400, no source 400, a source that is
    not a served document of THIS application (another deal's, quarantined, missing) 409 — and nothing is written;
  - confirm: X-Actor 400, the enterer 403, no ISLAMIC_TERM_CONFIRM 403, only the latest ENTERED row (409), a
    confirmed row never re-confirmed (409); a newer confirmed entry SUPERSEDES the earlier one, which keeps its values;
  - the structure lock's own rule: once the deal is routed, entry is 409 STRUCTURE_LOCKED;
  - pricing: before a confirmed term the week-3 NOT_STATED entry stays word for word; after it the ratio is stated
    with its source, and the rate, RAROC and breakdown of the price are byte-identical;
  - the Sharia fingerprint stays `sharia-fingerprint/2` byte-identical (recomputed here) with no confirmed term; a term
    confirmed after the board approved makes the review STALE (the stored pin is /2, the live one /3);
  - with origination stopped, pricing a Musharaka is 502 and nothing is priced;
  - the rating, capital and decision rows of record are untouched by every term act.

Run:  python3 scripts/e2e_musharaka_terms.py        (needs the jars: mvn -DskipTests clean package)
"""
import hashlib
import json
import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _islamic_fixture as F  # noqa: E402
import commodity_broker_stub as B  # noqa: E402
from _islamic_fixture import msg, g, must  # noqa: E402

R = H.Results()
WEEK3_REASON = ("The profit-sharing ratio of a Musharaka is a term of the partnership agreement, and no governed "
                "record holds it, so it is Not stated. The expected profit rate is the profit rate.")


def check(name, cond, detail=""):
    R.check(name, cond, detail)


def facility_id(ref):
    st, fs = g("GET", f"/origination/api/applications/{ref}/facilities")
    return fs[0]["id"] if st == 200 and fs else None


def enter(ref, fid, body, actor="rm.user"):
    return g("POST", f"/origination/api/applications/{ref}/facilities/{fid}/islamic-terms", body, actor=actor)


def confirm(ref, fid, tid, actor="credit.officer"):
    return g("POST", f"/origination/api/applications/{ref}/facilities/{fid}/islamic-terms/{tid}/confirm", actor=actor)


def terms(ref, fid):
    st, b = g("GET", f"/origination/api/applications/{ref}/facilities/{fid}/islamic-terms")
    return b if st == 200 else {"_status": st}


def doc(ref, text="Musharaka partnership agreement: profit shared 60 / 40 between the bank and the customer."):
    st, b = F.upload("origination", "Application", ref, text, actor="rm.user", filename="partnership.txt")
    return must(st, b, "upload the partnership agreement")["id"]


def musharaka_entry(ref):
    st, rs = g("GET", f"/risk/api/risk/{ref}")
    pricing = (rs or {}).get("pricing") or {}
    isl = ((pricing.get("detail") or {}).get("islamic") or {})
    fs = isl.get("facilities") or []
    return pricing, (fs[0] if fs else {})


def records(ref):
    """The rows of record a term act must not move: rating, capital, the decisions."""
    rs = F.risk_summary(ref)
    rating, capital = rs.get("rating") or {}, rs.get("capital") or {}
    st, ds = g("GET", f"/decision/api/decisions/{ref}/history", actor="credit.ops")
    return H.canon({"rating": {k: rating.get(k) for k in ("id", "finalGrade", "pd", "lgd", "ead", "confirmed")},
                    "capital": {k: capital.get(k) for k in ("id", "rwa", "capitalRequired")},
                    "decisions": ds if st == 200 else st})


def plain(x):
    d = Decimal(repr(float(x))).normalize()
    return format(d, "f")


def expected_fingerprint(ref, term_rows=None):
    """sharia-fingerprint/2 (or /3 with confirmed terms), recomputed here from origination's envelope."""
    env = must(*g("GET", f"/origination/api/applications/{ref}/envelope"), "envelope")
    lines = ["sharia-fingerprint/3" if term_rows else "sharia-fingerprint/2"]
    for f in sorted(env.get("facilities") or [], key=lambda x: x["id"]):
        lines.append(f"{f['id']}|{(f.get('facilityType') or '').strip().upper()}|{plain(f['amount'])}|"
                     f"{(f.get('currency') or '').strip().upper()}|{f['tenorMonths']}")
        for sl in sorted(f.get("sublimits") or [], key=lambda x: x["id"]):
            lines.append(f"  sl {sl['id']}|{(sl.get('productType') or '').strip().upper()}|{plain(sl['amount'])}|"
                         f"{(sl.get('currency') or '').strip().upper()}|{sl['tenorMonths']}")
    for t in sorted(term_rows or [], key=lambda x: x["id"]):
        lines.append(f"  term {t['id']}|{t['facilityRef']}|{t['termKey']}|{plain(t['bankShare'])}|"
                     f"{plain(t['customerShare'])}")
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def stored_fingerprint(ref):
    with F.db("decision") as db:
        row = db.execute("SELECT structure_fingerprint FROM sharia_reviews WHERE application_reference = ? "
                         "ORDER BY round_no DESC LIMIT 1", (ref,)).fetchone()
    return row[0] if row else None


def run():
    stack = F.boot("musharaka-terms")
    F.bind(stack, check)
    try:
        F.setup()
        F.sign_islamic_packs()

        print("\n-- [T6] the deals --")
        mus = F.islamic_deal("TermMusharaka", "MUSHARAKA", tenor=36)
        mus2 = F.islamic_deal("TermMusharakaTwo", "MUSHARAKA", tenor=36)
        mur = F.make_app(F.make_party("TermMurabaha"), "MURABAHA", 1_000_000, tenor=12)
        conv = F.make_app(F.make_party("TermConventional"), "TERM_LOAN", 1_000_000, tenor=36)
        other = F.make_app(F.make_party("TermOther"), "MUSHARAKA", 1_000_000, tenor=36)
        fid, fid2 = facility_id(mus), facility_id(mus2)
        fref = F.facility_refs(mus)[0]
        src = doc(mus)
        rec0 = records(mus)

        print("\n-- [T6] pricing before any term: the week-3 NOT_STATED entry, word for word --")
        p0, e0 = musharaka_entry(mus)
        check("[T6] a Musharaka priced with no confirmed term: profitSharingRatio null, NOT_STATED, the week-3 reason "
              "word for word, no source",
              e0.get("contract") == "MUSHARAKA" and e0.get("status") == "NOT_STATED"
              and (e0.get("figures") or {}).get("profitSharingRatio", "x") is None
              and e0.get("notStated") == ["profitSharingRatio"] and e0.get("reason") == WEEK3_REASON
              and "profitSharingRatioSource" not in e0, json.dumps(e0)[:400])

        print("\n-- [T6] the board approves the deal with no term: the pin is sharia-fingerprint/2, byte-identical --")
        v = F.approve_board(mus)
        check("[T6] the board approves the Musharaka deal (two approvals)", v.get("status") == "APPROVED",
              json.dumps(v)[:300])
        check("[T6] the stored pin with no confirmed term equals sharia-fingerprint/2 recomputed here from the envelope",
              stored_fingerprint(mus) == expected_fingerprint(mus), f"{stored_fingerprint(mus)} vs {expected_fingerprint(mus)}")
        check("[T6] ...and so does the service's live fingerprint with no confirmed term",
              F.verdict(mus).get("currentStructureFingerprint") == expected_fingerprint(mus), "")
        v2 = F.approve_board(mus2)
        check("[T6] ...and on the second Musharaka deal", v2.get("status") == "APPROVED"
              and stored_fingerprint(mus2) == expected_fingerprint(mus2), json.dumps(v2)[:200])

        print("\n-- [T6] entry: every refusal, nothing written --")
        good = {"bankShare": 0.6, "customerShare": 0.4, "sourceDocumentId": src, "note": "clause 7.2"}
        st, b = enter(mus, fid, good, actor=None)
        check("[T6] entry without X-Actor is 400", st == 400 and "X-Actor" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = enter(mus, fid, good, actor="analyst.user")
        check("[T6] a principal without ISLAMIC_TERM_ENTER is 403", st == 403, f"{st} {msg(b)[:200]}")
        st, b = enter(mus, fid, good, actor="system.decision-service")
        check("[T6] a SERVICE principal is 403 (a person's act)", st == 403, f"{st} {msg(b)[:200]}")
        st, b = enter(mur, facility_id(mur), dict(good, sourceDocumentId=doc(mur)))
        check("[T6] a Murabaha facility: 409 MUSHARAKA_FACILITY_REQUIRED", st == 409
              and "MUSHARAKA_FACILITY_REQUIRED" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = enter(conv, facility_id(conv), dict(good, sourceDocumentId=doc(conv)))
        check("[T6] a conventional facility: 409 MUSHARAKA_FACILITY_REQUIRED", st == 409
              and "MUSHARAKA_FACILITY_REQUIRED" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = enter(mus, fid2, good)
        check("[T6] another deal's facility id is 404", st == 404, f"{st} {msg(b)[:200]}")
        bad_bodies = (
            ("shares not summing to 1", dict(good, bankShare=0.6, customerShare=0.5)),
            ("a share of 0", dict(good, bankShare=0, customerShare=1)),
            ("a share of 1", dict(good, bankShare=1, customerShare=0)),
            ("a negative share", dict(good, bankShare=-0.2, customerShare=1.2)),
            ("five decimals", dict(good, bankShare=0.60001, customerShare=0.39999)),
            ("a non-numeric share", dict(good, bankShare="sixty")),
            ("a missing share", {"bankShare": 0.6, "sourceDocumentId": src}),
            ("a loss-sharing key", dict(good, lossSharingRatio={"bank": 0.6, "customer": 0.4})),
            ("an unknown term", dict(good, termKey="WAKALA_FEE")),
            ("no source document", {"bankShare": 0.6, "customerShare": 0.4}),
        )
        for label, body in bad_bodies:
            st, b = enter(mus, fid, body)
            check(f"[T6] entry with {label} is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, b = g("POST", f"/origination/api/applications/{mus}/facilities/{fid}/islamic-terms",
                  dict(good, bankLossShare=0.6), actor="rm.user")
        check("[T6] ...the loss refusal says losses follow capital contributions",
              st == 400 and "capital" in msg(b).lower(), f"{st} {msg(b)[:200]}")
        for label, did in (("another deal's document", doc(other)),
                           ("a quarantined document", must(*F.upload("origination", "Application", mus, B.EICAR,
                                                                     actor="rm.user", filename="infected.txt"),
                                                           "upload EICAR")["id"]),
                           ("a document id that is not held", 999999)):
            st, b = enter(mus, fid, dict(good, sourceDocumentId=did))
            check(f"[T6] {label}: 409 ISLAMIC_TERM_SOURCE_NOT_SERVED", st == 409
                  and "ISLAMIC_TERM_SOURCE_NOT_SERVED" in msg(b), f"{st} {msg(b)[:200]}")
        t = terms(mus, fid)
        check("[T6] after every refusal nothing is written: no history, the term NOT_STATED",
              t.get("history") == [] and t.get("termOfRecord") is None and t.get("status") == "NOT_STATED",
              json.dumps(t)[:300])

        print("\n-- [T6] an entry, and the confirm's refusals --")
        st, e1 = enter(mus, fid, good)
        check("[T6] the RM enters 0.6 / 0.4 from the served agreement: ENTERED, the source's sha256 kept",
              st == 200 and e1.get("status") == "ENTERED" and e1.get("enteredBy") == "rm.user"
              and float(e1.get("bankShare")) == 0.6 and float(e1.get("customerShare")) == 0.4
              and e1.get("sourceDocumentId") == src and len(e1.get("sourceSha256") or "") == 64, f"{st} {msg(e1)[:300]}")
        t = terms(mus, fid)
        check("[T6] an ENTERED term counts for nothing: the term of record is still NOT_STATED",
              t.get("termOfRecord") is None and t.get("status") == "NOT_STATED" and len(t.get("history") or []) == 1,
              json.dumps(t)[:200])
        st, b = confirm(mus, fid, e1["id"], actor=None)
        check("[T6] confirm without X-Actor is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, b = confirm(mus, fid, e1["id"], actor="rm.user")
        check("[T6] the enterer cannot confirm (403)", st == 403, f"{st} {msg(b)[:200]}")
        st, b = confirm(mus, fid, e1["id"], actor="analyst.user")
        check("[T6] a principal without ISLAMIC_TERM_CONFIRM cannot confirm (403)", st == 403, f"{st} {msg(b)[:200]}")
        st, e2 = enter(mus, fid, dict(good, bankShare=0.65, customerShare=0.35), actor="credit.ops")
        check("[T6] credit operations enters a second reading (0.65 / 0.35)", st == 200 and e2.get("status") == "ENTERED",
              f"{st} {msg(e2)[:200]}")
        st, b = confirm(mus, fid, e1["id"])
        check("[T6] only the latest ENTERED row is confirmed: 409 ISLAMIC_TERM_NOT_LATEST",
              st == 409 and "ISLAMIC_TERM_NOT_LATEST" in msg(b), f"{st} {msg(b)[:200]}")
        v = F.verdict(mus)
        check("[T6] two ENTERED (unconfirmed) terms move no pin: the review is still APPROVED",
              v.get("status") == "APPROVED", json.dumps(v)[:300])
        recs_before_confirm = records(mus)

        print("\n-- [T6] the confirm: the ratio stated with its source; the review STALE --")
        st, c2 = confirm(mus, fid, e2["id"])
        check("[T6] a credit officer confirms the latest entry: CONFIRMED, confirmedBy named",
              st == 200 and c2.get("status") == "CONFIRMED" and c2.get("confirmedBy") == "credit.officer",
              f"{st} {msg(c2)[:200]}")
        st, b = confirm(mus, fid, e2["id"], actor="credit.head")
        check("[T6] a confirmed term is never confirmed again: 409 ISLAMIC_TERM_NOT_ENTERED",
              st == 409 and "ISLAMIC_TERM_NOT_ENTERED" in msg(b), f"{st} {msg(b)[:200]}")
        t = terms(mus, fid)
        rec = t.get("termOfRecord") or {}
        check("[T6] the term of record is the confirmed 0.65 / 0.35 with its source document",
              t.get("status") == "STATED" and rec.get("id") == e2["id"] and float(rec.get("bankShare")) == 0.65
              and rec.get("sourceDocumentId") == src, json.dumps(t)[:300])
        v = F.verdict(mus)
        live_terms = [rec]
        check("[T6] a term confirmed after the board approved makes the review STALE, naming the term",
              v.get("status") == "STALE" and "Islamic contract term" in json.dumps(v), json.dumps(v)[:400])
        check("[T6] ...the stored pin is still the /2 recomputed here, and a /3 over the confirmed term (recomputed here) "
              "differs from it",
              stored_fingerprint(mus) == expected_fingerprint(mus)
              and expected_fingerprint(mus, live_terms) != stored_fingerprint(mus), "")
        check("[T6] ...and the service's live fingerprint IS that /3 recomputed here over the confirmed term (not just "
              "any value other than the /2)", v.get("currentStructureFingerprint") == expected_fingerprint(mus, live_terms),
              f"{v.get('currentStructureFingerprint')} vs {expected_fingerprint(mus, live_terms)}")
        st, rb = F.route(mus)
        check("[T6] ...so routing the deal is 409 SHARIA_REVIEW_STALE", st == 409 and "SHARIA_REVIEW_STALE" in msg(rb),
              f"{st} {msg(rb)[:200]}")
        p_before, _ = musharaka_entry(mus)
        must(*F.price(mus), "re-price with a confirmed term")
        p1, e = musharaka_entry(mus)
        ratio = (e.get("figures") or {}).get("profitSharingRatio") or {}
        source = e.get("profitSharingRatioSource") or {}
        check("[T6] re-priced: the Musharaka states profitSharingRatio {bank 0.65, customer 0.35}, STATED, with the "
              "term id, the source document and its sha256, the enterer and the confirmer",
              e.get("status") == "STATED" and float(ratio.get("bank")) == 0.65 and float(ratio.get("customer")) == 0.35
              and "notStated" not in e and source.get("termId") == e2["id"] and source.get("sourceDocumentId") == src
              and source.get("sourceSha256") == rec.get("sourceSha256") and source.get("enteredBy") == "credit.ops"
              and source.get("confirmedBy") == "credit.officer", json.dumps(e)[:500])
        check("[T6] ...the price itself is byte-identical: the rate, RAROC and breakdown are the price before the term's",
              all(H.canon(p1.get(k)) == H.canon(p_before.get(k)) for k in ("recommendedRate", "raroc", "breakdown"))
              and p1.get("id") != p_before.get("id"), "")
        check("[T6] the rating, capital and decision rows are byte-identical across every term act",
              records(mus) == recs_before_confirm == rec0, "")

        print("\n-- [T6] a newer confirmed entry supersedes; the earlier one keeps its values --")
        st, e3 = enter(mus, fid, dict(good, bankShare=0.7, customerShare=0.3))
        st2, c3 = confirm(mus, fid, e3["id"], actor="credit.head")
        t = terms(mus, fid)
        hist = {h["id"]: h for h in t.get("history") or []}
        check("[T6] the newer entry confirmed: the term of record is 0.7 / 0.3; the earlier confirmed row is SUPERSEDED "
              "by it with its own shares unchanged; the never-confirmed first entry is still ENTERED",
              st == 200 and st2 == 200 and (t.get("termOfRecord") or {}).get("id") == e3["id"]
              and hist[e2["id"]]["status"] == "SUPERSEDED" and hist[e2["id"]]["supersededBy"] == e3["id"]
              and float(hist[e2["id"]]["bankShare"]) == 0.65 and hist[e1["id"]]["status"] == "ENTERED",
              json.dumps(t)[:500])
        with F.db("origination") as db:
            n = db.execute("SELECT count(*) FROM facility_islamic_terms WHERE application_reference = ?", (mus,)).fetchone()[0]
        check("[T6] three rows are held (a change is a new row, none deleted)", n == 3, str(n))

        print("\n-- [T6] the structure lock's own rule --")
        st, rb = F.route(mus2)
        check("[T6] the second Musharaka (no term, review APPROVED) routes", st == 200, f"{st} {msg(rb)[:200]}")
        st, b = enter(mus2, fid2, dict(good, sourceDocumentId=doc(mus2)))
        check("[T6] once routed, entry is 409 STRUCTURE_LOCKED and nothing is written", st == 409
              and "STRUCTURE_LOCKED" in msg(b) and terms(mus2, fid2).get("history") == [], f"{st} {msg(b)[:200]}")
        check("[T6] a routed deal with no confirmed term keeps its review on the /2 pin", stored_fingerprint(mus2)
              == expected_fingerprint(mus2), "")

        print("\n-- [T6] a conventional deal: no read, no islamic detail --")
        F.rate_and_capital(conv)
        st, pc = F.price(conv)
        check("[T6] a conventional deal prices with no detail.islamic", st == 200
              and "islamic" not in ((pc or {}).get("detail") or {}), f"{st} {msg(pc)[:200]}")

        print("\n-- [T6] the terms read failing on its own: a Musharaka refuses, nothing else reads it --")
        before = (F.risk_summary(mus).get("pricing") or {}).get("id")
        with F.db("origination") as db:
            db.execute("ALTER TABLE facility_islamic_terms RENAME TO facility_islamic_terms_fault")
        try:
            st, b = F.price(mus)
            check("[T6] with only origination's terms read failing, pricing a Musharaka is 502 naming the "
                  "profit-sharing terms, and nothing is priced",
                  st == 502 and "profit-sharing terms" in msg(b)
                  and (F.risk_summary(mus).get("pricing") or {}).get("id") == before, f"{st} {msg(b)[:200]}")
            v = F.verdict(mus)
            check("[T6] ...the Sharia verdict of a Musharaka deal is 502 (a pin is never read as unmoved on doubt)",
                  v.get("_status") == 502, json.dumps(v)[:200])
            st, pc = F.price(conv)
            check("[T6] ...while a conventional deal prices (no terms read is made for it)", st == 200, f"{st} {msg(pc)[:200]}")
        finally:
            with F.db("origination") as db:
                db.execute("ALTER TABLE facility_islamic_terms_fault RENAME TO facility_islamic_terms")

        print("\n-- [T6] risk is 502 with origination stopped --")
        before = (F.risk_summary(mus).get("pricing") or {}).get("id")
        F.stop_service("origination")
        st, b = F.price(mus)
        check("[T6] pricing a Musharaka with origination stopped is 502, and nothing is priced",
              st == 502 and (F.risk_summary(mus).get("pricing") or {}).get("id") == before, f"{st} {msg(b)[:200]}")
    finally:
        stack.stop()


if __name__ == "__main__":
    try:
        run()
    except Exception as e:  # a setup failure is a failure, never a silent pass
        R.check(f"suite ran to the end ({type(e).__name__})", False, str(e)[:600])
    print(f"\n{R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)
