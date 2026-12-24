#!/usr/bin/env python3
"""
U2c — the Indic glossary pairs: Tamil, Bengali, Telugu, Gujarati, Kannada, Malayalam, Punjabi and Odia, each to and
from English, shipped as 16 INACTIVE, ILLUSTRATIVE TRANSLATION_GLOSSARY records (helix-common IndicGlossarySeeds,
seeded by config-service's DocumentAiDepthSeeder) — never in TranslationGlossary.defaults(), which origination falls
back to on a config outage without reading `active`.

SELF-CONTAINED: a private stack (config, counterparty, origination, risk, decision) on OS-assigned ports over its own
temp HELIX_DATA_DIR, every *_SERVICE_URL pinned (the Theme C `Stack` harness, wrapped). The model is a SCRIPTED
OpenAI-compatible provider in this process that records every prompt it receives.

What is asserted:
  0. Stack-free (scripts/ocr/OcrLanguagesSelfCheck.java, mode glossary, against the helix-common embedded in
     origination-service.jar): defaults() is exactly the shipped five pairs; the 16 Indic pairs are inactive,
     illustrative, valid as the version a bank would activate, mirrored, and their terms detect as their language.
  1. The 16 records are seeded active:false, illustrative:true, 8 terms each. Each payload re-submitted with
     active:true passes the payload gate (PENDING_APPROVAL), and is rejected by a checker: the store is unchanged.
  2. /api/doc-intel/languages lists no Indic pair (to en, or from en to any Indic language).
  3. A UTF-8 page in each of the 8 scripts is detected in its language (/pages).
  4. An inactive ta-en reads NONE on a translation: no required rendering reaches the prompt. After a maker-checker
     activation (and the 5-s glossary cache) it reads MASTER with its renderings; the pair is then restored inactive.
  5. Safety contract: the rating, PD, LGD, capital, pricing, spread and the deal / counterparty state are byte-identical.

Run:  python3 scripts/e2e_indic_documents.py        (needs: mvn -DskipTests clean package)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

R = H.Results()
check = R.check

INDIC = ["ta", "bn", "te", "gu", "kn", "ml", "pa", "or"]
PAIRS = [k for lang in INDIC for k in (f"{lang}-en", f"en-{lang}")]

# One page per script: ordinary running text holding two of the pair's terms (term loan, interest rate).
PAGES = {
    "ta": "இந்த நிறுவனத்தின் கால கடன் மீதான வட்டி விகிதம் ஆண்டுதோறும் மறுபரிசீலனை செய்யப்படும் என்று வங்கி தெரிவித்துள்ளது.",
    "bn": "এই প্রতিষ্ঠানের মেয়াদি ঋণ এর সুদের হার প্রতি বছর পর্যালোচনা করা হবে বলে ব্যাংক জানিয়েছে।",
    "te": "ఈ సంస్థ యొక్క కాలపరిమితి రుణం పై వడ్డీ రేటు ప్రతి సంవత్సరం సమీక్షించబడుతుందని బ్యాంకు తెలిపింది.",
    "gu": "આ કંપનીની મુદતી લોન પરનો વ્યાજ દર દર વર્ષે સમીક્ષા કરવામાં આવશે એમ બેંકે જણાવ્યું છે.",
    "kn": "ಈ ಸಂಸ್ಥೆಯ ಅವಧಿ ಸಾಲ ದ ಮೇಲಿನ ಬಡ್ಡಿ ದರ ವನ್ನು ಪ್ರತಿ ವರ್ಷ ಪರಿಶೀಲಿಸಲಾಗುವುದು ಎಂದು ಬ್ಯಾಂಕ್ ತಿಳಿಸಿದೆ.",
    "ml": "ഈ സ്ഥാപനത്തിന്റെ കാലാവധി വായ്പ യുടെ പലിശ നിരക്ക് എല്ലാ വർഷവും പുനഃപരിശോധിക്കുമെന്ന് ബാങ്ക് അറിയിച്ചു.",
    "pa": "ਇਸ ਕੰਪਨੀ ਦੇ ਮਿਆਦੀ ਕਰਜ਼ਾ ਉੱਤੇ ਵਿਆਜ ਦਰ ਦੀ ਹਰ ਸਾਲ ਸਮੀਖਿਆ ਕੀਤੀ ਜਾਵੇਗੀ, ਬੈਂਕ ਨੇ ਦੱਸਿਆ ਹੈ।",
    "or": "ଏହି ସଂସ୍ଥାର ମିଆଦି ଋଣ ଉପରେ ସୁଧ ହାର ପ୍ରତିବର୍ଷ ସମୀକ୍ଷା କରାଯିବ ବୋଲି ବ୍ୟାଙ୍କ ଜଣାଇଛି।",
}
TA_TERM_LOAN, TA_RATE = "கால கடன்", "வட்டி விகிதம்"
TA_EN = "The bank has stated that the interest rate on this company's term loan will be reviewed every year."


class IndicProvider(H.ScriptedProvider):
    def answer(self, shape, cap, system, user):
        if cap in ("doc-translation", "translation"):
            return TA_EN
        return super().answer(shape, cap, system, user)


def jar_libs():
    jar = os.path.join(H.ROOT, "origination-service", "target", "origination-service.jar")
    if not os.path.exists(jar):
        return None
    libs = tempfile.mkdtemp(prefix="helix-u2c-libs-")
    with zipfile.ZipFile(jar) as z:
        for n in z.namelist():
            if n.startswith("BOOT-INF/lib/") and n.endswith(".jar"):
                with open(os.path.join(libs, os.path.basename(n)), "wb") as f:
                    f.write(z.read(n))
    return libs


def selfcheck(mode):
    libs = jar_libs()
    if libs is None:
        check("origination-service.jar built", False, "mvn -DskipTests clean package")
        return
    try:
        src = os.path.join(H.ROOT, "scripts", "ocr", "OcrLanguagesSelfCheck.java")
        proc = subprocess.run(["java", "-cp", os.path.join(libs, "*"), src, mode], capture_output=True, text=True,
                              timeout=300, cwd=H.ROOT)
        out = proc.stdout
        for line in out.splitlines():
            if line.startswith("  FAIL  ") or line.startswith("--"):
                print("  " + line if line.startswith("  ") else line)
        passed = len(re.findall(r"^  PASS  ", out, re.M))
        failed = len(re.findall(r"^  FAIL  ", out, re.M))
        check(f"OcrLanguagesSelfCheck {mode} ran to completion ({passed} passed, {failed} failed)",
              proc.returncode == 0 and failed == 0 and passed >= 50, f"exit {proc.returncode}\n{proc.stderr[-1500:]}")
    finally:
        shutil.rmtree(libs, ignore_errors=True)


def glossary(stack):
    _, recs = H.call(stack.url("config"), "GET", "/api/masters/TRANSLATION_GLOSSARY")
    return {r.get("recordKey"): r for r in (recs or [])}


def snapshot(stack, ref, cp_id):
    out = H.figures_of_record(stack, ref)
    out.update(H.state_of_record(stack, ref, cp_id))
    return out


def main():
    print("== e2e_indic_documents: U2c — the Indic glossary pairs ship inactive; detection; activation by maker-checker ==")
    print("\n-- 0. stack-free: defaults() is the shipped five; the 16 Indic pairs --")
    selfcheck("glossary")
    provider = IndicProvider()
    provider.set("clean")
    env = {"HELIX_LLM_PROVIDER": "openai", "HELIX_LLM_BASE_URL": provider.base, "HELIX_LLM_API_KEY": "unused-scripted"}
    stack = H.Stack(["counterparty", "origination", "risk", "decision"], env, "indic-documents")
    try:
        stack.start()
        run(stack, provider)
    except Exception as e:  # noqa: BLE001
        check("the suite ran to completion", False, repr(e))
    finally:
        stack.stop()
        provider.stop()
    print(f"\n== e2e_indic_documents: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


def run(stack, provider):
    cfg, orig = stack.url("config"), stack.url("origination")
    cp = H.make_counterparty(stack, "Bahubhasha Textiles Pvt Ltd", "U17100TN2016PTC900002")
    ref = H.make_deal(stack, "Bahubhasha Textiles Pvt Ltd", "Working capital", 40_000_000, cp=cp, rated=True)
    before = snapshot(stack, ref, cp["id"])

    print("\n-- 1. the 16 Indic pairs are seeded inactive and illustrative --")
    g = glossary(stack)
    check("all 16 Indic pairs are seeded", all(k in g for k in PAIRS), str(sorted(g)))
    check("...each ACTIVE-status record is active:false and illustrative:true",
          all(g.get(k, {}).get("status") == "ACTIVE" and (g.get(k, {}).get("payload") or {}).get("active") is False
              and (g.get(k, {}).get("payload") or {}).get("illustrative") is True for k in PAIRS),
          str({k: (g.get(k, {}).get("payload") or {}).get("active") for k in PAIRS}))
    check("...each global (no jurisdiction), 8 terms, keyed source-target",
          all(not g.get(k, {}).get("jurisdiction") and len((g.get(k, {}).get("payload") or {}).get("terms") or []) == 8
              and f"{g[k]['payload'].get('sourceLanguage')}-{g[k]['payload'].get('targetLanguage')}" == k
              for k in PAIRS if k in g), "")
    check("...the five shipped pairs are still there and still active",
          all((g.get(k, {}).get("payload") or {}).get("active") is True for k in ("hi-en", "en-hi", "mr-en", "ar-en", "en-ar")),
          str(sorted(g)))
    store_before = H.canon({k: (v.get("version"), v.get("payload")) for k, v in g.items()})
    pending_ids = []
    for k in PAIRS:
        payload = dict((g.get(k) or {}).get("payload") or {}, active=True)
        st, rec = H.call(cfg, "POST", "/api/masters/TRANSLATION_GLOSSARY", {"recordKey": k, "payload": payload},
                         actor="config.admin")
        ok = st == 200 and (rec or {}).get("status") == "PENDING_APPROVAL"
        check(f"{k} re-submitted with active:true passes the payload gate (PENDING_APPROVAL)", ok, f"{st} {rec}")
        if ok:
            pending_ids.append(rec["id"])
    for rid in pending_ids:
        st, rec = H.call(cfg, "POST", f"/api/masters/records/{rid}/reject", actor="config.checker")
        if st != 200 or (rec or {}).get("status") != "REJECTED":
            check(f"record {rid} rejected by a checker", False, f"{st} {rec}")
    check(f"...each of the {len(pending_ids)} submissions is rejected by a checker",
          len(pending_ids) == 16, str(len(pending_ids)))
    st, b = H.call(cfg, "POST", "/api/masters/TRANSLATION_GLOSSARY", {"recordKey": "ta-en", "payload": {
        "sourceLanguage": "ta", "targetLanguage": "en", "terms": [], "active": True}}, actor="config.admin")
    check("a malformed ta-en (no terms) is refused 400", st == 400, f"{st} {b}")
    check("...the glossary store is unchanged", H.canon({k: (v.get("version"), v.get("payload"))
                                                         for k, v in glossary(stack).items()}) == store_before, "")

    print("\n-- 2. /api/doc-intel/languages lists no Indic pair --")
    st, langs = H.call(orig, "GET", "/api/doc-intel/languages?target=en")
    listed = [p.get("pair") for p in (langs or {}).get("glossaryPairs") or []]
    check("to en: the shipped pairs are listed and no Indic pair is", st == 200 and "hi-en" in listed
          and not any(p in listed for p in PAIRS), str(listed))
    for lang in ("ta", "or"):
        st, langs = H.call(orig, "GET", f"/api/doc-intel/languages?target={lang}")
        listed = [p.get("pair") for p in (langs or {}).get("glossaryPairs") or []]
        check(f"to {lang}: en-{lang} is not listed (inactive)", st == 200 and f"en-{lang}" not in listed, str(listed))

    print("\n-- 3. a page in each of the 8 scripts is detected in its language --")
    docs = {}
    for lang, text in PAGES.items():
        st, d = H.upload(orig, ref, f"note_{lang}.txt", text.encode("utf-8"), content_type="text/plain", declared="OTHER")
        docs[lang] = (d or {}).get("id")
        _, v = H.call(orig, "GET", f"/api/doc-intel/documents/{docs[lang]}/pages")
        page = ((v or {}).get("pages") or [{}])[0]
        got = (page.get("language") or {}).get("language")
        check(f"{lang}: the page is detected as {lang} ({(page.get('language') or {}).get('script')})", got == lang,
              json.dumps(page.get("language"))[:200])

    print("\n-- 4. an inactive ta-en is not used; activated by maker-checker it is; then restored --")
    n0 = provider.count()
    st, tr = H.call(orig, "POST", f"/api/doc-intel/documents/{docs['ta']}/translations", {"targetLanguage": "en"},
                    actor="analyst.user")
    blocks = [b for b in (tr or {}).get("blocks") or [] if (b.get("language") or {}).get("language") == "ta"]
    check("the Tamil page is translated with glossary source NONE (the inactive ta-en)",
          st == 200 and blocks and all(b.get("glossarySource") == "NONE" for b in blocks), f"{st} {json.dumps(tr)[:400]}")
    sent = [r["user"] for r in provider.since(n0) if r["cap"] == "doc-translation"]
    check("...no required rendering reaches the prompt", sent and not any("Glossary (required renderings)" in u
                                                                          or "term loan" in u for u in sent), str(len(sent)))
    g_before = glossary(stack)
    current = (g_before.get("ta-en") or {}).get("payload") or {}
    st, pend = H.call(cfg, "POST", "/api/masters/TRANSLATION_GLOSSARY",
                      {"recordKey": "ta-en", "payload": dict(current, active=True)}, actor="config.admin")
    check("ta-en activation submitted (PENDING_APPROVAL)", st == 200 and (pend or {}).get("status") == "PENDING_APPROVAL",
          f"{st} {pend}")
    st, b = H.call(cfg, "POST", f"/api/masters/records/{(pend or {}).get('id')}/approve", actor="config.admin")
    check("...its maker cannot approve it (403)", st == 403, f"{st} {b}")
    st, b = H.approve_master(stack, (pend or {}).get("id"))
    check("...a checker approves it", st == 200 and (b or {}).get("status") == "ACTIVE", f"{st} {b}")
    time.sleep(5.5)  # the origination glossary cache (GLOSSARY_TTL_MS = 5 s)
    n1 = provider.count()
    st, tr = H.call(orig, "POST", f"/api/doc-intel/documents/{docs['ta']}/translations", {"targetLanguage": "en"},
                    actor="analyst.user")
    blocks = [b for b in (tr or {}).get("blocks") or [] if (b.get("language") or {}).get("language") == "ta"]
    check("activated, ta-en reads MASTER on the translation", st == 200 and blocks
          and all(b.get("glossarySource") == "MASTER" for b in blocks), f"{st} {json.dumps(tr)[:400]}")
    sent = [r["user"] for r in provider.since(n1) if r["cap"] == "doc-translation"]
    check("...and its renderings reach the prompt (term loan, interest rate)",
          sent and any("Glossary (required renderings)" in u and "term loan" in u and "interest rate" in u
                       and TA_TERM_LOAN in u and TA_RATE in u for u in sent), (sent or [""])[0][:400])
    outcomes = {a.get("target"): a.get("outcome") for b in blocks for a in b.get("glossary") or []}
    check("...each rendering is met in the translation (PRE)", outcomes.get("term loan") == "PRE"
          and outcomes.get("interest rate") == "PRE", str(outcomes))
    st, langs = H.call(orig, "GET", "/api/doc-intel/languages?target=en")
    listed = {p.get("pair"): p.get("source") for p in (langs or {}).get("glossaryPairs") or []}
    check("...and /languages now lists ta-en from the MASTER", listed.get("ta-en") == "MASTER", str(listed))
    st, rest = H.call(cfg, "POST", "/api/masters/TRANSLATION_GLOSSARY",
                      {"recordKey": "ta-en", "payload": current}, actor="config.admin")
    st2, b = H.approve_master(stack, (rest or {}).get("id"))
    check("ta-en restored inactive (maker-checker)", st == 200 and st2 == 200 and (b or {}).get("status") == "ACTIVE",
          f"{st} {st2} {b}")
    g_after = glossary(stack)
    check("...the restored payload is byte-identical to the seed",
          H.canon((g_after.get("ta-en") or {}).get("payload")) == H.canon(current), "")
    others = sorted(k for k in g_before if k != "ta-en")
    check(f"...every other pair ({len(others)}) is byte-identical across the activation and restore (no learning)",
          len(others) >= 15 and all(H.canon(g_before[k]) == H.canon(g_after.get(k)) for k in others),
          str([k for k in others if H.canon(g_before[k]) != H.canon(g_after.get(k))]))
    time.sleep(5.5)
    n2 = provider.count()
    st, tr = H.call(orig, "POST", f"/api/doc-intel/documents/{docs['ta']}/translations", {"targetLanguage": "en"},
                    actor="analyst.user")
    sent = [r["user"] for r in provider.since(n2) if r["cap"] == "doc-translation"]
    check("...restored, the prompt carries no rendering again", sent and not any("term loan" in u for u in sent), "")

    print("\n-- 5. safety contract --")
    after = snapshot(stack, ref, cp["id"])
    moved = [k for k in before if before[k] != after.get(k)]
    check("the rating, PD, LGD, capital, pricing, spread and the deal / counterparty state are byte-identical",
          not moved, str(moved))


if __name__ == "__main__":
    main()
