#!/usr/bin/env python3
"""
e2e_arabic_rtl — Theme O, Arabic and right to left (docs/ARABIC-RTL.md). Gateway-driven against the running stack.

  1. LANGUAGE master: the seeded en (default, ltr) / ar (rtl, ARABIC); LanguageMasterValidator refuses a bad code,
     direction or script, a second active default, and retiring the default. Every refusal is 400 naming the record
     (type and key); the maker approving their own record is 403 and it stays PENDING (LANGUAGE, UI_TRANSLATION, an
     _AR template, a DECLINE_REASON with customerTexts).
  2. UI_TRANSLATION master: the four seeded ar namespaces (illustrative); refused — the default or an unknown
     language, a key that is not <language>:<namespace>, markup / a placeholder, a text not in the language's script
     (unless it equals its key), more than 500 entries, a source text another active record already translates; two
     pending records translating one text, approved at the same moment, leave ONE active (the check runs under the
     approval's lock); each refused one is then rejected, none left pending.
  3. Applicant wording: an *_APPLICANT_<LANG> EMAIL_TEMPLATE must be in the language's script with only the applicant
     variables; DECLINE_REASON customerTexts names an active non-default language in its script, without markup;
     APPLICANT_CHANNEL_PREFERENCE.language must be an active language.
  3b. A retired language (the probe zz): its UI_TRANSLATION and DECLINE_REASON can still be retired, its applicant
     template still corrected (each text still in its script), but a new translation for it is refused. Whatever
     fails, zz, its translation and its reason code are left retired (try / finally).
  4. The person's preference GET / PUT /config/api/preferences/me: X-Actor 400; a service principal by name, an
     AI_AGENT holder and an identity declared principalKind SERVICE 403; a retired and an unknown language 400 naming
     the active list; USER_LANGUAGE_SET audited; concurrent PUTs leave ONE row (counted in config.db, else SKIPPED).
  5. Notices: a counterparty preferring ar is told APPROVED and DECLINED (with a reason code) in Arabic: subject and
     body equal, byte for byte, the _AR template rendered with the reference and the reason's customerTexts.ar; a
     DECLINE with a reason code that has NO Arabic text gets exactly one default-language notice carrying the English
     customerText, the fallback stated on the row and one LIFECYCLE_NOTICE_LANGUAGE_FALLBACK by the engine (a DECLINE
     with no code falls back the same way); a counterparty with no language is unchanged; the internal notice stays in
     the default language; a re-sweep sends nothing twice.
  6. H.4: an automated decline for an Arabic-preferring counterparty is HELD, then released in Arabic (byte for byte).
  7. Nothing here moves a figure of record, and no AI event is written.

With HELIX_I18N_UI=1 it also runs the browser suite frontend/e2e/arabic_rtl_ui.mjs (needs Vite on :5173).
"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF, q  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data")
MAKER, CHECKER = "o.maker.cfg", "o.checker.cfg"
PROBE_LANG = "zz"   # a probe LANGUAGE (no ISO 639-1 language has this code): authored, then retired, in section 3b
TOKEN = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*}}")   # NotificationService's placeholder rule
ARABIC_GRADE_TEXT = "لا يتوافق التقييم الائتماني مع مستوى المخاطر الذي يقبله البنك حاليًا لهذا المنتج."


def submit(type_, key, payload, actor=MAKER):
    return call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                actor=actor)


def author(type_, key, payload):
    rec = must(*submit(type_, key, payload), f"submit {type_}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER), f"approve {type_}/{key}")


def refused(label, type_, key, payload, want=400, needle=None):
    st, b = submit(type_, key, payload)
    # The refusal names the record it refuses: "<TYPE> '<key>': <why>" (every validator's prefix).
    named = f"{type_} '{key}'" in msg(b)
    ok = st == want and named and (needle is None or needle.lower() in msg(b).lower())
    check(f"{type_}: {label} is {want}, naming the record" + (f" ({needle})" if needle else ""), ok, (st, msg(b)[:300]))
    if st == 200 and isinstance(b, dict) and b.get("id"):
        call("POST", f"/config/api/masters/records/{b['id']}/reject", {"reason": "test record"}, actor=CHECKER)


def pending_ids():
    st, rows = call("GET", "/config/api/masters/queue/pending")
    return {r.get("id") for r in (rows if st == 200 and isinstance(rows, list) else [])}


def pending_rows_strict():
    """The pending queue, or None when it could not be read (a cleanup check must not read an outage as 'none left')."""
    st, rows = call("GET", "/config/api/masters/queue/pending")
    return rows if st == 200 and isinstance(rows, list) else None


def master_rows_strict(type_):
    """Every record of `type_`, or None when the listing could not be read."""
    st, rows = call("GET", f"/config/api/masters/{type_}")
    return rows if st == 200 and isinstance(rows, list) else None


def self_approval_refused(type_, key, payload):
    """Maker ≠ checker: the maker approving their own (valid) record is 403 and it stays PENDING; then rejected."""
    st, rec = submit(type_, key, payload)
    if not (st == 200 and isinstance(rec, dict) and rec.get("id")):
        check(f"{type_}: a well-formed record is accepted for approval (to try a self-approval)", False, (st, msg(rec)[:300]))
        return
    st2, b = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=MAKER)
    still = rec["id"] in pending_ids()
    check(f"{type_}: the maker approving their own record is 403 and it stays PENDING", st2 == 403 and still,
          (st2, msg(b)[:200], still))
    call("POST", f"/config/api/masters/records/{rec['id']}/reject", {"reason": "test record"}, actor=CHECKER)


def active(type_):
    st, rows = call("GET", f"/config/api/masters/{type_}")
    return [r for r in (rows if st == 200 and isinstance(rows, list) else []) if r.get("status", "ACTIVE") == "ACTIVE"]


def render(text, values):
    """A template as NotificationService renders it ({{ var }}, whitespace allowed), or None when it names a variable
    the caller does not predict."""
    text = str(text or "")
    if any(m.group(1) not in values for m in TOKEN.finditer(text)):
        return None
    return TOKEN.sub(lambda m: str(values[m.group(1)]), text)


def template(key):
    """The ACTIVE default-jurisdiction EMAIL_TEMPLATE payload of `key` (the one a notice for this stack resolves)."""
    for r in active("EMAIL_TEMPLATE"):
        if r.get("recordKey") == key and not r.get("jurisdiction"):
            return r.get("payload") or {}
    return {}


def reason_text(code, lang=None):
    """A DECLINE_REASON's customer text as governed now: customerTexts.<lang>, or customerText with no lang."""
    st, r = call("GET", f"/config/api/masters/DECLINE_REASON/{q(code)}")
    p = (r.get("payload") or {}) if st == 200 and isinstance(r, dict) else {}
    return (p.get("customerTexts") or {}).get(lang) if lang else p.get("customerText")


def rendered_as(mail, key, values):
    """(ok, detail): one mail whose subject and body EQUAL template `key` rendered with `values`, byte for byte."""
    tpl = template(key)
    want = [render(tpl.get("subject"), values), render(tpl.get("body"), values)]
    if len(mail) != 1:
        return False, {"mails": [(n.get("templateKey"), n.get("renderedSubject")) for n in mail], "want": want}
    got = [mail[0].get("renderedSubject"), mail[0].get("renderedBody")]
    return None not in want and got == want and mail[0].get("templateKey") == key, \
        {"templateKey": mail[0].get("templateKey"), "got": got, "want": want}


def notices(ref):
    st, rows = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={q(ref)}")
    return rows if st == 200 and isinstance(rows, list) else []


def wait_notice(ref, event, timeout=40):
    rows = []
    for _ in range(timeout * 2):
        rows = [r for r in notices(ref) if r.get("eventType") == event]
        if rows and all(r.get("status") == "ENQUEUED" for r in rows):
            return rows
        time.sleep(0.5)
    return rows


def outbox(ref, event):
    st, rows = call("GET", f"/decision/api/notifications?subjectRef={q(ref)}&eventType={q(event)}")
    return rows if st == 200 and isinstance(rows, list) else []


def applicant(rows):
    return [n for n in rows if "APPLICANT" in (n.get("recipientRoles") or [])]


def internal(rows):
    return [n for n in rows if "APPLICANT" not in (n.get("recipientRoles") or [])]


def arabic(text):
    # A {{placeholder}} name is not wording (week 4: the servicing templates carry several), so it is not counted.
    letters = [c for c in re.sub(r"\{\{[^}]*\}\}", "", str(text or "")) if c.isalpha()]
    return bool(letters) and sum(1 for c in letters if "\u0600" <= c <= "\u06ff") * 2 > len(letters)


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
    return out


def figures(ref):
    f = H.figures_of_record(ref)
    return {k: f[k] for k in ("rating", "pricing", "capital", "covenants", "limits")}


def no_ai(ref):
    events = H.audit("decision", "CreditDecision", ref) + H.audit("decision", "LifecycleNotice", ref)
    _, all_ = call("GET", f"/decision/api/audit?subjectId={q(ref)}")
    rows = events + (all_ if isinstance(all_, list) else [])
    return not any(str(e.get("actorType")) == "AI" for e in rows)


# ---------------------------------------------------------------- 1. LANGUAGE
def languages_section():
    print("\n== 1. LANGUAGE master ==")
    langs = {r["recordKey"]: r["payload"] for r in active("LANGUAGE")}
    check("the seeded languages are en (default, ltr) and ar (rtl, ARABIC)",
          langs.get("en", {}).get("default") is True and langs.get("en", {}).get("direction") == "ltr"
          and langs.get("ar", {}).get("direction") == "rtl" and langs.get("ar", {}).get("script") == "ARABIC"
          and langs.get("ar", {}).get("default") is False, langs)
    base = {"label": "French", "nativeLabel": "Français", "direction": "ltr", "script": "LATIN", "default": False,
            "active": True}
    refused("an upper-case key", "LANGUAGE", "FR", base)
    refused("a three-letter key", "LANGUAGE", "fra", base)
    refused("an unknown direction", "LANGUAGE", "fr", dict(base, direction="ttb"), needle="direction")
    refused("an unknown script", "LANGUAGE", "fr", dict(base, script="KLINGON"), needle="script")
    refused("markup in a label", "LANGUAGE", "fr", dict(base, nativeLabel="<b>Français</b>"))
    refused("a second active default", "LANGUAGE", "fr", dict(base, default=True), needle="default")
    refused("retiring the default", "LANGUAGE", "en", dict(langs.get("en") or {}, active=False), needle="default")
    refused("a default that is not active", "LANGUAGE", "fr", dict(base, default=True, active=False), needle="default")
    self_approval_refused("LANGUAGE", PROBE_LANG, dict(base, label="Probe", nativeLabel="Probe", active=False))


# The seeded sets are read from the seed sources themselves (week 4), so a namespace or an _AR template a later
# week seeds is asserted without editing this suite: the namespaces from config-service's ui-translation-ar.json,
# the templates from LanguageSeeder's template("..._AR", ...) calls.
SEED_AR_NAMESPACES = sorted("ar:" + n for n in json.load(open(os.path.join(
    ROOT, "config-service/src/main/resources/i18n/ui-translation-ar.json"), encoding="utf-8"))["namespaces"])
SEED_AR_TEMPLATES = sorted(set(re.findall(r'template\("([A-Z_]+_APPLICANT_AR)"', open(os.path.join(
    ROOT, "config-service/src/main/java/com/helix/config/seed/LanguageSeeder.java"), encoding="utf-8").read())))


# ---------------------------------------------------------------- 2. UI_TRANSLATION
def translations_section():
    print("\n== 2. UI_TRANSLATION master ==")
    recs = {r["recordKey"]: r["payload"] for r in active("UI_TRANSLATION")}
    check(f"the {len(SEED_AR_NAMESPACES)} seeded Arabic namespaces (read from the seed file) are present and illustrative",
          {"ar:shell", "ar:common", "ar:onboarding", "ar:pipeline"} <= set(SEED_AR_NAMESPACES)
          and set(SEED_AR_NAMESPACES) <= set(recs)
          and all(recs[k].get("illustrative") is True for k in SEED_AR_NAMESPACES),
          f"seed {SEED_AR_NAMESPACES} / active {sorted(recs)}")
    shell = (recs.get("ar:shell") or {}).get("entries") or {}
    check("the shell namespace translates the navigation and the shell strings",
          shell.get("Logout") == "تسجيل الخروج" and shell.get("Deal Pipeline") and shell.get("Quick access")
          and all(arabic(v) for v in shell.values()), len(shell))
    pipe = (recs.get("ar:pipeline") or {}).get("entries") or {}
    check("the pipeline namespace translates the Deal Pipeline headers",
          {"Reference", "Counterparty", "Facility", "Requested amount", "Status"} <= set(pipe), pipe)
    ok = {"language": "ar", "namespace": f"t{SUF}", "entries": {f"Probe text {SUF}": "نص تجريبي"}, "illustrative": True}
    refused("the default language", "UI_TRANSLATION", f"en:t{SUF}", dict(ok, language="en"))
    refused("an unknown language", "UI_TRANSLATION", f"fr:t{SUF}", dict(ok, language="fr"))
    refused("a key that is not <language>:<namespace>", "UI_TRANSLATION", f"ar:other{SUF}", ok)
    refused("markup in a text", "UI_TRANSLATION", f"ar:t{SUF}", dict(ok, entries={f"Probe {SUF}": "<b>نص</b>"}))
    refused("a placeholder in a text", "UI_TRANSLATION", f"ar:t{SUF}", dict(ok, entries={f"Probe {SUF}": "نص {{x}}"}))
    refused("a text not in Arabic script", "UI_TRANSLATION", f"ar:t{SUF}", dict(ok, entries={f"Probe {SUF}": "Not Arabic"}),
            needle="script")
    refused("a text over 200 characters", "UI_TRANSLATION", f"ar:t{SUF}", dict(ok, entries={f"Probe {SUF}": "ن" * 201}))
    refused("more than 500 entries", "UI_TRANSLATION", f"ar:t{SUF}",
            dict(ok, entries={f"Probe {SUF} {i}": "نص" for i in range(501)}))
    refused("a source text another active record translates", "UI_TRANSLATION", f"ar:t{SUF}",
            dict(ok, entries={"Logout": "خروج"}), needle="Logout")
    st, b = submit("UI_TRANSLATION", f"ar:t{SUF}", dict(ok, entries={f"Probe {SUF}": "نص تجريبي", "CIN2": "CIN2"}))
    check("a well-formed new namespace is accepted (a text equal to its key is kept as is)", st == 200, (st, msg(b)[:300]))
    if st == 200 and isinstance(b, dict):
        call("POST", f"/config/api/masters/records/{b['id']}/reject", {"reason": "test record"}, actor=CHECKER)
    self_approval_refused("UI_TRANSLATION", f"ar:t{SUF}", ok)

    # One text, one translation per language, is a check-then-act across records (G1): pairs of PENDING records that
    # translate the same text, approved at the same moment, must leave exactly ONE of each pair active.
    pairs = []
    for n in range(3):
        text = f"Race text {SUF} {n}"
        ids = []
        for side in ("a", "b"):
            ns = f"race{n}{side}{SUF}"
            st, b = submit("UI_TRANSLATION", f"ar:{ns}", {"language": "ar", "namespace": ns, "entries": {text: "نص السباق"},
                                                            "illustrative": True})
            ids.append(b.get("id") if st == 200 and isinstance(b, dict) else None)
        pairs.append((text, ids))
    check("three pairs of pending records translating one text each are accepted for approval",
          all(None not in ids for _, ids in pairs), pairs)
    answers = {}
    gate = threading.Barrier(6)

    def approve(rid):
        gate.wait()
        answers[rid] = call("POST", f"/config/api/masters/records/{rid}/approve", actor=CHECKER)

    racers = [threading.Thread(target=approve, args=(rid,)) for _, ids in pairs for rid in ids if rid is not None]
    if len(racers) == 6:
        for t in racers:
            t.start()
        for t in racers:
            t.join()
    held = {text: [r["recordKey"] for r in active("UI_TRANSLATION") if (r.get("payload") or {}).get("active") is not False
                   and text in ((r.get("payload") or {}).get("entries") or {})] for text, _ in pairs}
    outcome = [sorted(answers.get(rid, (0, None))[0] for rid in ids) for _, ids in pairs]
    refusals = [msg(b) for st, b in answers.values() if st != 200]
    check("...approved at the same moment, each pair leaves ONE active translation; the other is refused 400 naming"
          " the record that holds the text", all(o == [200, 400] for o in outcome) and all(len(v) == 1 for v in held.values())
          and len(refusals) == 3 and all("is already translated by record" in m for m in refusals),
          {"statuses": outcome, "active": held, "refusals": [m[:160] for m in refusals]})
    # A refused approval leaves its record PENDING: reject every one not approved (before the winners are retired), so
    # a later approval can never make a probe translation active.
    losers = {rid for _, ids in pairs for rid in ids if rid is not None and answers.get(rid, (0, None))[0] != 200}
    rejects = {rid: call("POST", f"/config/api/masters/records/{rid}/reject", {"reason": "test record"}, actor=CHECKER)
               for rid in losers}
    not_rejected = sorted(rid for rid, (st, b) in rejects.items()
                          if not (st == 200 and isinstance(b, dict) and b.get("status") == "REJECTED"))
    queue = pending_rows_strict()
    left = sorted(losers & {r.get("id") for r in queue}) if queue is not None else None
    # Honest: each reject must answer 200 REJECTED AND the pending queue must be readable; an unreadable queue is a
    # FAIL naming the ids that could not be verified, never "none left".
    check("...and every record whose approval was refused is rejected (200 REJECTED), none left pending",
          bool(losers) and not not_rejected and left == [],
          {"refused": sorted(losers), "reject not confirmed": not_rejected,
           "still pending": left if left is not None else f"pending queue unreadable; unverified: {sorted(losers)}"})
    for text, keys in held.items():   # retire the probes (a retirement is a record like any other)
        for k in keys:
            author("UI_TRANSLATION", k, {"language": "ar", "namespace": k.split(":", 1)[1], "entries": {text: "نص السباق"},
                                         "illustrative": True, "active": False})


# ---------------------------------------------------------------- 3. applicant wording
def wording_section():
    print("\n== 3. applicant templates, reason texts, channel preference ==")
    tpl = {t["recordKey"]: t["payload"] for t in active("EMAIL_TEMPLATE")}
    check(f"the {len(SEED_AR_TEMPLATES)} seeded _AR applicant templates (read from LanguageSeeder) are in Arabic and"
          " illustrative",
          {"LIFECYCLE_APPROVED_APPLICANT_AR", "LIFECYCLE_CONDITIONALLY_APPROVED_APPLICANT_AR",
           "LIFECYCLE_DECLINED_APPLICANT_AR"} <= set(SEED_AR_TEMPLATES)
          and all(k in tpl and arabic(tpl[k].get("body")) and tpl[k].get("illustrative") is True
                  for k in SEED_AR_TEMPLATES), f"seed {SEED_AR_TEMPLATES} / active {sorted(k for k in tpl if k.endswith('_AR'))}")
    good = dict(tpl.get("LIFECYCLE_APPROVED_APPLICANT_AR") or {})
    refused("an _AR template in Latin script", "EMAIL_TEMPLATE", "LIFECYCLE_RETURNED_APPLICANT_AR",
            dict(good, body="Your application {{reference}} was returned."), needle="script")
    refused("an _AR template quoting an internal variable", "EMAIL_TEMPLATE", "LIFECYCLE_RETURNED_APPLICANT_AR",
            dict(good, body="أعيد طلبكم {{reference}} {{rationale}}"), needle="rationale")
    refused("an applicant template for a language that is not active", "EMAIL_TEMPLATE",
            "LIFECYCLE_APPROVED_APPLICANT_FR", dict(good))
    self_approval_refused("EMAIL_TEMPLATE", "LIFECYCLE_RETURNED_APPLICANT_AR",
                          dict(good, body="أعيد طلبكم {{reference}} لاستكمال بعض المعلومات."))
    reasons = {r["recordKey"]: r["payload"] for r in active("DECLINE_REASON")}
    g = reasons.get("DR_GRADE_BELOW_APPETITE") or {}
    check("the seeded decline reasons carry customerTexts.ar in Arabic",
          (g.get("customerTexts") or {}).get("ar") == ARABIC_GRADE_TEXT
          # active codes only: section 3b's probe codes (customerTexts in its probe language) are retired, not deleted
          and all(arabic((p.get("customerTexts") or {}).get("ar")) for p in reasons.values()
                  if p.get("customerTexts") and p.get("active") is not False),
          g)
    base = {"label": f"Probe {SUF}", "customerText": "A probe reason.", "active": True}
    refused("customerTexts in a language that is not active", "DECLINE_REASON", f"DR_PROBE_{SUF}",
            dict(base, customerTexts={"fr": "Une raison."}))
    refused("customerTexts.ar not in Arabic", "DECLINE_REASON", f"DR_PROBE_{SUF}",
            dict(base, customerTexts={"ar": "Not Arabic at all"}))
    refused("customerTexts with markup", "DECLINE_REASON", f"DR_PROBE_{SUF}",
            dict(base, customerTexts={"ar": "<i>سبب</i>"}))
    refused("customerTexts keyed by something that is not a language code", "DECLINE_REASON", f"DR_PROBE_{SUF}",
            dict(base, customerTexts={"arabic": "سبب"}))
    self_approval_refused("DECLINE_REASON", f"DR_PROBE_{SUF}", dict(base, customerTexts={"ar": "سبب تجريبي"}))
    refused("a channel preference naming an inactive language", "APPLICANT_CHANNEL_PREFERENCE", f"CP-PROBE-{SUF}",
            {"channels": ["EMAIL"], "email": "x@applicant.invalid", "language": "fr", "active": True})


# ---------------------------------------------------------------- 3b. a retired language
def retired_language_section():
    print("\n== 3b. a retired language: its dependents are still retired or corrected, never newly translated ==")
    probe = {"label": "Probe", "nativeLabel": "Probe", "direction": "ltr", "script": "LATIN", "default": False,
             "active": True}
    ns = f"t{SUF}"
    ui = {"language": PROBE_LANG, "namespace": ns, "entries": {f"Probe text {SUF}": "Texte sonde"}, "illustrative": True,
          "active": True}
    code = f"DR_O_ZZ_{SUF}"
    reason = {"label": f"Theme O retired-language probe {SUF}", "customerText": "A probe reason.",
              "customerTexts": {PROBE_LANG: "Une raison sonde."}, "active": True}
    try:
        author("LANGUAGE", PROBE_LANG, probe)   # inside the try: an abort in its own approval is cleaned up too
        retired_language_steps(probe, ns, ui, code, reason)
    finally:
        # Whatever happened above, the probe language must not stay ACTIVE on the shared stack (it would be offered in
        # every account menu), nor its translation or reason code live or pending: reject what is still pending, then
        # retire what is still live, dependents first. Every read is strict: an unreadable listing is a FAIL naming
        # what could not be verified, never "not live".
        probes = (("UI_TRANSLATION", f"{PROBE_LANG}:{ns}", dict(ui, active=False)),
                  ("DECLINE_REASON", code, dict(reason, active=False)),
                  ("LANGUAGE", PROBE_LANG, dict(probe, active=False)))
        keys = {(t, k) for t, k, _ in probes}
        unverified = []
        queue = pending_rows_strict()
        if queue is None:
            unverified.append("pending queue")
        else:
            for r in queue:
                if (r.get("masterType"), r.get("recordKey")) in keys and r.get("id"):
                    call("POST", f"/config/api/masters/records/{r['id']}/reject", {"reason": "test record"},
                         actor=CHECKER)

        def live(type_, key):
            rows = master_rows_strict(type_)
            if rows is None:
                return None
            return any(r.get("recordKey") == key and r.get("status", "ACTIVE") == "ACTIVE"
                       and (r.get("payload") or {}).get("active") is not False for r in rows)

        for type_, key, payload in probes:
            if live(type_, key):
                st, b = submit(type_, key, payload)
                if st == 200 and isinstance(b, dict) and b.get("id") and \
                        call("POST", f"/config/api/masters/records/{b['id']}/approve", actor=CHECKER)[0] != 200:
                    call("POST", f"/config/api/masters/records/{b['id']}/reject", {"reason": "test record"}, actor=CHECKER)
        still, after = [], pending_rows_strict()
        for t, k, _ in probes:
            state = live(t, k)
            if state is None:
                unverified.append(f"{t}/{k} (listing unreadable)")
            elif state:
                still.append(f"{t}/{k}")
        if after is None:
            unverified.append("pending queue (after cleanup)")
        else:
            still += [f"{r.get('masterType')}/{r.get('recordKey')} PENDING" for r in after
                      if (r.get("masterType"), r.get("recordKey")) in keys]
        check(f"the probe language ({PROBE_LANG}), its translation and its reason code are left retired, none pending",
              not still and not unverified, {"still live or pending": still, "could not be verified": unverified})


def retired_language_steps(probe, ns, ui, code, reason):
    author("UI_TRANSLATION", f"{PROBE_LANG}:{ns}", ui)
    author("DECLINE_REASON", code, reason)
    author("LANGUAGE", PROBE_LANG, dict(probe, active=False))
    check(f"a non-default language ({PROBE_LANG}) can be retired",
          any(r["recordKey"] == PROBE_LANG and (r.get("payload") or {}).get("active") is False for r in active("LANGUAGE")))

    def accepted(label, type_, key, payload):
        st, b = submit(type_, key, payload)
        st2, b2 = (call("POST", f"/config/api/masters/records/{b['id']}/approve", actor=CHECKER)
                   if st == 200 and isinstance(b, dict) and b.get("id") else (None, None))
        check(f"{type_}: {label} is accepted and approved", st == 200 and st2 == 200, (st, msg(b)[:240], st2, msg(b2)[:240]))

    accepted("retiring a translation of the retired language", "UI_TRANSLATION", f"{PROBE_LANG}:{ns}", dict(ui, active=False))
    accepted("retiring a reason code that keeps its text in the retired language", "DECLINE_REASON", code,
             dict(reason, active=False))
    st, b = submit("EMAIL_TEMPLATE", f"LIFECYCLE_RETURNED_APPLICANT_{PROBE_LANG.upper()}",
                   {"subject": "Votre demande {{reference}}", "body": "Votre demande {{reference}} est retournée.",
                    "illustrative": True})
    check("EMAIL_TEMPLATE: the retired language's applicant wording can still be corrected (it has no retirement of its"
          " own; it is used only while its language is active)", st == 200, (st, msg(b)[:240]))
    if st == 200 and isinstance(b, dict) and b.get("id"):
        call("POST", f"/config/api/masters/records/{b['id']}/reject", {"reason": "test record"}, actor=CHECKER)
    refused("a retirement whose text is not in the retired language's script", "UI_TRANSLATION",
            f"{PROBE_LANG}:x{SUF}", dict(ui, namespace=f"x{SUF}", entries={f"Probe text {SUF} x": "نص"}, active=False),
            needle="script")
    refused("a NEW translation for the retired language", "UI_TRANSLATION", f"{PROBE_LANG}:n{SUF}",
            dict(ui, namespace=f"n{SUF}", entries={f"Probe text {SUF} n": "Texte neuf"}), needle="not an active")
    refused("a reason code (not a retirement) with a text in the retired language", "DECLINE_REASON",
            f"DR_O_ZZ2_{SUF}", reason, needle="not an active")


# ---------------------------------------------------------------- 4. the person's preference
def preference_section():
    print("\n== 4. the person's language preference ==")
    who = f"o.person.{SUF}"
    H.seed_actor(who, "Theme O person", ["ANALYST"])
    st, b = call("GET", "/config/api/preferences/me", actor=None)
    check("GET with no X-Actor is 400", st == 400, (st, msg(b)[:200]))
    st, b = call("PUT", "/config/api/preferences/me", {"language": "ar"}, actor=None)
    check("PUT with no X-Actor is 400", st == 400, (st, msg(b)[:200]))
    st, b = call("PUT", "/config/api/preferences/me", {"language": "ar"}, actor="system.decision-service")
    check("PUT by a service principal (by its name) is 403", st == 403, (st, msg(b)[:200]))
    agent = f"o.agent.{SUF}"
    H.seed_actor(agent, "Theme O AI agent", ["AI_AGENT"])
    st, b = call("PUT", "/config/api/preferences/me", {"language": "ar"}, actor=agent)
    check("PUT by an AI_AGENT holder is 403", st == 403 and "AI_AGENT" in msg(b), (st, msg(b)[:200]))
    svc = f"o.svc.{SUF}"
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": svc, "jurisdiction": None, "payload": {
        "displayName": "Theme O declared service", "roles": ["ANALYST"], "principalKind": "SERVICE"}}, actor="config.admin")
    rec = must(st, rec, f"submit ACTOR_ROLE {svc}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"), f"approve ACTOR_ROLE {svc}")
    st, b = call("PUT", "/config/api/preferences/me", {"language": "ar"}, actor=svc)
    check("PUT by an identity DECLARED principalKind SERVICE (an ordinary dotted name) is 403", st == 403
          and "SERVICE" in msg(b), (st, msg(b)[:200]))

    def named_active(b):
        m = re.search(r"\(active: ([^)]*)\)", msg(b))
        return [c.strip() for c in m.group(1).split(",")] if m else []

    st, b = call("PUT", "/config/api/preferences/me", {"language": PROBE_LANG}, actor=who)
    check(f"PUT of a retired language ({PROBE_LANG}, a LANGUAGE record with active: false) is 400 naming the active"
          " ones, which leave it out", st == 400 and {"ar", "en"} <= set(named_active(b))
          and PROBE_LANG not in named_active(b), (st, msg(b)[:200]))
    st, b = call("PUT", "/config/api/preferences/me", {"language": "fr"}, actor=who)
    check("PUT of an unknown language (no LANGUAGE record) is 400 naming the active ones",
          st == 400 and {"ar", "en"} <= set(named_active(b)), (st, msg(b)[:200]))
    st, b = call("GET", "/config/api/preferences/me", actor=who)
    check("with no preference the person reads the default language", st == 200 and b.get("language") == "en"
          and b.get("direction") == "ltr", b)
    st, b = call("PUT", "/config/api/preferences/me", {"language": "ar"}, actor=who)
    check("PUT ar is 200", st == 200 and b.get("language") == "ar" and b.get("direction") == "rtl", (st, b))
    st, b = call("GET", "/config/api/preferences/me", actor=who)
    check("GET returns ar, right to left, as the person's own choice", st == 200 and b.get("language") == "ar"
          and b.get("direction") == "rtl", b)
    ev = [e for e in H.audit("config", "UserPreference", who) if e.get("eventType") == "USER_LANGUAGE_SET"]
    check("the choice is audited USER_LANGUAGE_SET by the person", ev and ev[-1].get("actor") == who
          and str(ev[-1].get("actorType")) == "HUMAN", ev[-1:] if ev else ev)
    racer = f"o.racer.{SUF}"
    H.seed_actor(racer, "Theme O racer", ["ANALYST"])
    results = []

    def put(lang):
        results.append(call("PUT", "/config/api/preferences/me", {"language": lang}, actor=racer)[0])

    threads = [threading.Thread(target=put, args=("ar" if i % 2 else "en",)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check("eight concurrent PUTs all answer 200", results.count(200) == 8, results)
    db = os.path.join(DATA, "config.db")
    if os.path.exists(db):
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
        try:
            n = conn.execute("SELECT count(*) FROM user_preferences WHERE actor = ?", (racer,)).fetchone()[0]
        finally:
            conn.close()
        check("...and leave ONE preference row for the person", n == 1, n)
    else:
        # No API counts preference rows, and a GET answers one row however many exist: say so rather than pass.
        print(f"  SKIP  ...and leave ONE preference row: {db} is not on this machine (another data dir, or the"
              " PostgreSQL profile), so the rows cannot be counted here; uq_user_preferences_actor and"
              " e2e_postgres_profile's schema pass hold the invariant there")


# ---------------------------------------------------------------- 5. notices
def notices_section():
    print("\n== 5. language-aware applicant notices ==")
    cpA = H.make_cp("OAr", "rm.user")
    author("APPLICANT_CHANNEL_PREFERENCE", cpA["reference"],
           {"channels": ["EMAIL"], "email": f"ar.{SUF}@applicant.invalid", "language": "ar", "active": True})
    cpE = H.make_cp("OEn", "rm.user")
    author("APPLICANT_CHANNEL_PREFERENCE", cpE["reference"],
           {"channels": ["EMAIL"], "email": f"en.{SUF}@applicant.invalid", "active": True})
    # A reason code with NO Arabic text (customerText only): what an upgraded deployment's codes look like until a
    # person authors their customerTexts.
    noar = f"DR_O_NOAR_{SUF}"
    noar_text = f"The application falls outside a probe criterion of this product ({SUF})."
    author("DECLINE_REASON", noar, {"label": f"Theme O probe with no Arabic text {SUF}", "customerText": noar_text,
                                    "active": True})
    time.sleep(11)   # the notice reader's master cache (10 s) sees the new preferences and the new code

    refA = H.make_deal(cpA)
    before = figures(refA)
    decide(refA, "APPROVE", "Within appetite.")
    rows = wait_notice(refA, "LIFECYCLE_APPROVED")
    mail = applicant(outbox(refA, "LIFECYCLE_APPROVED"))
    ok, det = rendered_as(mail, "LIFECYCLE_APPROVED_APPLICANT_AR", {"reference": refA})
    check("APPROVED: one applicant e-mail through LIFECYCLE_APPROVED_APPLICANT_AR, its subject and body the Arabic"
          " template rendered with the reference, byte for byte", ok and arabic(mail[0].get("renderedBody")), det)
    check("...the notice row says the language it used", rows and "language: ar" in str(rows[0].get("applicantOutcome")),
          rows[:1])
    inn = internal(outbox(refA, "LIFECYCLE_APPROVED"))
    check("...the internal notice stays in the default language", inn and all(
        n.get("templateKey") == "LIFECYCLE_APPROVED" and not arabic(n.get("renderedBody")) for n in inn),
        [(n.get("templateKey"), str(n.get("renderedBody"))[:60]) for n in inn])
    check("...and moved no figure of record", figures(refA) == before)
    check("...and no AI event is on the decision's trail", no_ai(refA))

    refD = H.make_deal(cpA)
    before = figures(refD)
    decide(refD, "DECLINE", "Grade below appetite.", reason_code="DR_GRADE_BELOW_APPETITE")
    rows = wait_notice(refD, "LIFECYCLE_DECLINED")
    mail = applicant(outbox(refD, "LIFECYCLE_DECLINED"))
    ar_text = reason_text("DR_GRADE_BELOW_APPETITE", "ar")
    ok, det = rendered_as(mail, "LIFECYCLE_DECLINED_APPLICANT_AR", {"reference": refD, "customerReasonText": ar_text})
    check("DECLINED with a reason code: one applicant e-mail through LIFECYCLE_DECLINED_APPLICANT_AR, subject and body"
          " EQUAL to the Arabic template rendered with the reason's customerTexts.ar and the reference, byte for byte",
          ok and bool(ar_text), det)
    en_text = reason_text("DR_GRADE_BELOW_APPETITE")
    check("...and never the English customer text", mail and en_text and en_text.rstrip(".") not in
          str(mail[0].get("renderedSubject")) + str(mail[0].get("renderedBody")), en_text)
    check("...the decline moved no figure of record", figures(refD) == before)

    refN = H.make_deal(cpA)
    decide(refN, "DECLINE", "Outside a probe criterion.", reason_code=noar)
    rows = wait_notice(refN, "LIFECYCLE_DECLINED")
    mail = applicant(outbox(refN, "LIFECYCLE_DECLINED"))
    ok, det = rendered_as(mail, "LIFECYCLE_DECLINED_APPLICANT", {"reference": refN, "customerReasonText": noar_text})
    check("DECLINED with a reason code that has NO Arabic text: exactly one applicant e-mail, in the default language"
          " (LIFECYCLE_DECLINED_APPLICANT with the code's English customerText, byte for byte — never the _AR template"
          " with English inside)", ok, det)
    check("...the row says it fell back, naming the code that has no customerTexts.ar", rows
          and f"language fallback: no customerTexts.ar on {noar}" in str(rows[0].get("applicantOutcome")), rows[:1])
    stamp = [e for e in H.audit("decision", (rows[0].get("subjectType") if rows else "CreditDecision"), refN)
             if e.get("eventType") == "LIFECYCLE_NOTICE_LANGUAGE_FALLBACK"]
    check("...and ONE LIFECYCLE_NOTICE_LANGUAGE_FALLBACK, stamped by the engine", len(stamp) == 1
          and str(stamp[0].get("actorType")) == "SYSTEM", stamp)

    refF = H.make_deal(cpA)
    decide(refF, "DECLINE", "Outside appetite.")
    rows = wait_notice(refF, "LIFECYCLE_DECLINED")
    mail = applicant(outbox(refF, "LIFECYCLE_DECLINED"))
    check("DECLINED with no reason code: the default-language template (no Arabic reason text to quote)",
          len(mail) == 1 and mail[0].get("templateKey") == "LIFECYCLE_DECLINED_APPLICANT",
          [(n.get("templateKey")) for n in mail])
    check("...the row says it fell back and why", rows and "language fallback:" in str(rows[0].get("applicantOutcome")),
          rows[:1])
    stamp = [e for e in H.audit("decision", (rows[0].get("subjectType") if rows else "CreditDecision"), refF)
             if e.get("eventType") == "LIFECYCLE_NOTICE_LANGUAGE_FALLBACK"]
    check("...and LIFECYCLE_NOTICE_LANGUAGE_FALLBACK is stamped, by the engine", stamp
          and str(stamp[0].get("actorType")) == "SYSTEM", stamp[:1])

    refE = H.make_deal(cpE)
    decide(refE, "APPROVE", "Within appetite.")
    rows = wait_notice(refE, "LIFECYCLE_APPROVED")
    mail = applicant(outbox(refE, "LIFECYCLE_APPROVED"))
    check("a counterparty with no language is told exactly as before (default template, no language note)",
          len(mail) == 1 and mail[0].get("templateKey") == "LIFECYCLE_APPROVED_APPLICANT"
          and rows and "language" not in str(rows[0].get("applicantOutcome")),
          ([n.get("templateKey") for n in mail], rows[:1]))

    for _ in range(2):
        call("POST", "/decision/api/notifications/lifecycle-notices/sweep", actor="o.ops")
    check("two re-sweeps send nothing twice (one applicant leg per decision)",
          len(applicant(outbox(refA, "LIFECYCLE_APPROVED"))) == 1 and len(applicant(outbox(refD, "LIFECYCLE_DECLINED"))) == 1
          and len(applicant(outbox(refN, "LIFECYCLE_DECLINED"))) == 1
          and len(applicant(outbox(refF, "LIFECYCLE_DECLINED"))) == 1)
    author("DECLINE_REASON", noar, {"label": f"Theme O probe with no Arabic text {SUF}", "customerText": noar_text,
                                    "active": False})   # retire the probe code


# ---------------------------------------------------------------- 6. H.4 release in Arabic
def automated_section():
    print("\n== 6. an automated decline, held, released in Arabic ==")
    import e2e_auto_decision_override as AO
    H.seed_actor(AO.AUTHOR, "W2 lane A policy author", ["CREDIT_POLICY_AUTHOR"])
    H.seed_actor(AO.POLICY_SIGNER, "W2 lane A policy signer with credit authority", ["POLICY_APPROVER", "CRO"])
    H.invalidate_rbac()
    pack = AO.activate(AO.policy(), "DECLINE_ONLY")
    try:
        check("a DECLINE_ONLY automated-decision pack is active", pack.get("active"), pack)
        cp = H.make_cp("OAuto", AO.RM, segment="SME")
        author("APPLICANT_CHANNEL_PREFERENCE", cp["reference"],
               {"channels": ["EMAIL"], "email": f"auto.{SUF}@applicant.invalid", "language": "ar", "active": True})
        time.sleep(11)
        AO.CPS["OAuto"] = cp
        _, ref, _auto = AO.auto_decline("OAuto")
        rows = AO.notice(ref)
        check("the applicant leg is HELD", rows and str(rows[0].get("applicantOutcome", "")).startswith("HELD:"), rows[:1])
        check("nothing reached the applicant before the release", not AO.applicant_mail(ref))
        before = figures(ref)
        st, out = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice",
                       {"reason": "Reviewed the automated decline; the customer text is accurate."}, actor="credit.officer")
        check("the release by a named person is 200", st == 200, (st, msg(out)[:300]))
        mail = []
        for _ in range(30):
            mail = AO.applicant_mail(ref)
            if mail:
                break
            time.sleep(0.5)
        ar_text = reason_text("DR_PD_ABOVE_APPETITE", "ar")   # the pack's decline rule names this code
        ok, det = rendered_as(mail, "LIFECYCLE_DECLINED_APPLICANT_AR", {"reference": ref, "customerReasonText": ar_text})
        check("one applicant notice, through LIFECYCLE_DECLINED_APPLICANT_AR, its subject and body the Arabic template"
              " rendered with the code's customerTexts.ar and the reference, byte for byte", ok and bool(ar_text), det)
        check("the release moved no figure of record", figures(ref) == before)
    finally:
        off = AO.activate(AO.policy(mode="OFF"), "restore OFF")
        check("the jurisdiction's AUTO_DECISION_POLICY is OFF again", off.get("active") and off["payload"]["mode"] == "OFF", off)


def browser_suite():
    if os.environ.get("HELIX_I18N_UI") != "1":
        print("\n(browser suite skipped: set HELIX_I18N_UI=1 with Vite on :5173 to run frontend/e2e/arabic_rtl_ui.mjs)")
        return
    print("\n== 8. browser suite (frontend/e2e/arabic_rtl_ui.mjs --stack) ==")
    r = subprocess.run(["node", "e2e/arabic_rtl_ui.mjs", "--stack"], cwd=os.path.join(ROOT, "frontend"),
                       capture_output=True, text=True, timeout=900)
    print(r.stdout[-4000:])
    check("the browser suite passes", r.returncode == 0, r.stderr[-1500:])


def run(_provider):
    languages_section()
    translations_section()
    wording_section()
    retired_language_section()
    preference_section()
    notices_section()
    automated_section()
    browser_suite()


if __name__ == "__main__":
    H.main_with("e2e_arabic_rtl", run)
