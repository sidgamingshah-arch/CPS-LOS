#!/usr/bin/env python3
"""
e2e_base_posture — U1a, the base-posture audit. Read-only: it writes nothing to the stack.

Every seeded master record and rule pack is classified by its SEEDED version — the version the seeder's principal
wrote, wherever it now sits in the record's history:
  * a master record: the version whose maker is `seed.maker` (MasterDataService.seedActive);
  * a rule pack: a row whose createdBy is `seed` (RulePackSeeder); it was IN FORCE at seed when it carries the seed
    signers' two signatures (`seed.policy.officer` and `seed.model.risk`), and unsigned otherwise. A signature a person
    added later does not make the SEEDED version in force.
With --live it audits the current ACTIVE state instead (the integrator runs it first on the merged, untouched stack):
the posture checks read every ACTIVE master record (the declarations, each seeded record's ACTIVE version), and every
rule_packs row is read whoever drafted it. An ACTIVE pack a person drafted is in force and needs its declaration like a
seeded one, and the BH-CBB check reads every BH-CBB row; the "16 seeded rule packs" count stays on the seeder's rows.

Classes (the first that applies):
  ILLUSTRATIVE         not in force, and marked illustrative (payload illustrative:true, or a pack code naming it);
  SHIPPED_OFF          not in force (a pack unsigned / inactive; a master whose payload says active, enabled,
                       intakeEnabled or approved false);
  JURISDICTION_SCOPED  in force for one jurisdiction only (a master record with a jurisdiction, every rule pack);
  IN_FORCE             in force everywhere.
IN_FORCE and JURISDICTION_SCOPED are both in force, so BOTH must be declared, with a reason, in
config/base-posture/in-force.d/*.json (contract helix.base-posture/1). A declaration that matches no seed is a FAIL too.

Assertions besides the declarations:
  * LANGUAGE: the active set is {en, ar}, the default is en; DOCUMENT_LANGUAGE/ar and DOCUMENT_LANGUAGE/hi are inactive;
  * no CODE_VALUE/FACILITY_TYPE value classifies as Islamic (MURABAHA / IJARA / MUSHARAKA, directly or by an alias);
  * no seeded ACTOR_ROLE grants SHARIA_BOARD;
  * no COMMODITY_BROKER record, no approved EXTERNAL_DATA_PROVIDER;
  * every BH-CBB rule pack is unsigned and inactive;
  * JURISDICTION_AVAILABILITY hides AE-CBUAE and BH-CBB;
  * the seeded identity policy lists PASSPORT first;
  * every switch CLAUDE.md says ships OFF is off, each read from its own record through the API: CHANNEL_INTAKE_POLICY,
    OPPORTUNITY_SCORING valueChainLeads.enabled, idExpiryReminders, kycSignOffGate (absent), LOGIN_POLICY step-up,
    HYBRID_RETRIEVAL/DEFAULT enabled, AI_GOVERNANCE/retrieval-embedding enabled, no CBS_ENDPOINT, ELIGIBILITY_POLICY
    inactive. A switch that cannot be read is a FAIL, never a pass;
  * no seeded payload matches a deny pattern of scripts/client_content_policy.json.

The seeded records are enumerated from config-service's SQLite store ($HELIX_DATA_DIR/config.db, read-only); a store
that cannot be read is a FAIL. Switches and records are cross-read through the gateway.

--selftest (no stack): builds a scratch config.db and proves the pack loading, the declaration matching and the BH-CBB
check in both modes (a person-drafted ACTIVE BH-CBB pack FAILS under --live), and that the declaration format
config/base-posture/README.md documents is the one this suite accepts.
"""
import glob
import json
import os
import re
import sqlite3
import time
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data")
DECL_DIR = os.path.join(ROOT, "config", "base-posture", "in-force.d")
POLICY = os.path.join(ROOT, "scripts", "client_content_policy.json")
LIVE = "--live" in sys.argv
SEED_MAKER = "seed.maker"
SEED_PACK = "seed"
SEED_SIGNERS = ("seed.policy.officer", "seed.model.risk")
OFF_KEYS = ("active", "enabled", "intakeEnabled", "approved")
ISLAMIC = {"MURABAHA", "IJARA", "MUSHARAKA"}


def store():
    path = os.path.join(DATA, "config.db")
    if not os.path.isfile(path):
        return None, f"config-service's store {path} is not here (set HELIX_DATA_DIR)"
    try:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True), None
    except sqlite3.Error as e:
        return None, f"{path}: {e}"


def load_active(db):
    """Every ACTIVE record, seeded or not: what --live's posture checks read (a record approved through the API
    counts as much as a seeded one)."""
    out = {}
    for t, k, j, v, m, p in db.execute("select master_type, record_key, jurisdiction, version, maker, payload "
                                       "from master_records where status='ACTIVE' order by version").fetchall():
        out[(t, k, j)] = {"version": v, "maker": m, "status": "ACTIVE", "payload": json.loads(p) if p else {}}
    return out


def load_masters(db):
    """(type, key, jurisdiction) -> the version this audit classifies: the seeded one, or the live ACTIVE one."""
    out = {}
    rows = db.execute("select master_type, record_key, jurisdiction, version, maker, status, payload "
                      "from master_records order by version").fetchall()
    seeded_keys = {(t, k, j) for t, k, j, _v, m, _s, _p in rows if m == SEED_MAKER}
    for t, k, j, v, m, s, p in rows:
        if (t, k, j) not in seeded_keys:
            continue
        payload = json.loads(p) if p else {}
        if LIVE:
            if s == "ACTIVE":
                out[(t, k, j)] = {"version": v, "maker": m, "status": s, "payload": payload}
        elif m == SEED_MAKER and (t, k, j) not in out:
            out[(t, k, j)] = {"version": v, "maker": m, "status": "ACTIVE", "payload": payload}
    return out


def load_packs(db, live=None):
    """The rule_packs rows this audit classifies. Seeded mode: the rows the seeder wrote (createdBy `seed`), in force
    when they carry the seed signers' two signatures. --live: EVERY row, whoever drafted it, in force when ACTIVE, so a
    pack a bank's people drafted and activated needs its declaration and is read by the BH-CBB check. `seeded` marks
    the seeder's rows (the "16 seeded rule packs" count and the re-signed exemption read only those)."""
    live = LIVE if live is None else live
    rows = db.execute("select id, jurisdiction, type, code, version, active, created_by, policy_signed_off_by, "
                      "model_risk_signed_off_by, payload from rule_packs order by id").fetchall()
    out = []
    for i, j, t, c, v, a, cb, ps, ms, p in rows:
        seeded = cb == SEED_PACK
        if not seeded and not live:
            continue
        if live:
            in_force = bool(a)
        else:
            in_force = (ps, ms) == SEED_SIGNERS
        out.append({"id": i, "jurisdiction": j, "type": t, "code": c, "version": v, "active": bool(a),
                    "createdBy": cb, "seeded": seeded,
                    "policySigner": ps, "modelRiskSigner": ms, "inForce": in_force,
                    "payload": json.loads(p) if p else {}})
    return out


def master_class(jur, payload):
    off = any(payload.get(k) is False for k in OFF_KEYS)
    if off:
        return "ILLUSTRATIVE" if payload.get("illustrative") is True else "SHIPPED_OFF"
    return "JURISDICTION_SCOPED" if jur else "IN_FORCE"


def pack_class(p):
    if not p["inForce"]:
        return "ILLUSTRATIVE" if "illustrative" in (p["code"] or "") else "SHIPPED_OFF"
    return "JURISDICTION_SCOPED"


def entry_ok(d):
    """One inForce entry of helix.base-posture/1 (the format config/base-posture/README.md documents)."""
    ok = isinstance(d, dict) and d.get("kind") in ("master", "pack") and d.get("type") \
        and isinstance(d.get("reason"), str) and d["reason"].strip()
    if ok and d.get("kind") == "master":
        ok = ok and d.get("key")
    if ok and d.get("kind") == "pack":
        ok = ok and d.get("jurisdiction") and d.get("code")
    if ok and "*" in (str(d.get("key")), str(d.get("type")), str(d.get("jurisdiction")), str(d.get("code"))):
        ok = False
    return bool(ok)


def doc_problems(doc, name):
    """The document-level and entry-level problems of one declaration file, and its well-formed entries."""
    if not isinstance(doc, dict) or doc.get("contract") != "helix.base-posture/1" \
            or not isinstance(doc.get("inForce"), list):
        return [f"{name}: not a helix.base-posture/1 document with an inForce list"], []
    problems, good = [], []
    for i, d in enumerate(doc["inForce"]):
        if not entry_ok(d):
            problems.append(f"{name}: inForce[{i}] needs kind (master | pack), type, a reason and a key "
                            f"(master) or a jurisdiction and code (pack); no wildcard")
            continue
        good.append(dict(d, _file=name, _matched=0))
    return problems, good


def load_declarations(decl_dir=None):
    decl_dir = decl_dir or DECL_DIR
    decls, problems = [], []
    files = sorted(glob.glob(os.path.join(decl_dir, "*.json")))
    if not files:
        problems.append(f"no declaration file under {decl_dir}")
    for f in files:
        name = os.path.relpath(f, ROOT)
        try:
            doc = json.load(open(f, encoding="utf-8"))
        except ValueError as e:
            problems.append(f"{name}: does not parse ({e})")
            continue
        p, good = doc_problems(doc, name)
        problems += p
        decls += good
    return decls, problems


def match(decl, kind, type_, key=None, jur=None, code=None):
    """Exact: one declaration names one seed (no wildcard), so a new seed needs its own reason."""
    if decl["kind"] != kind or decl["type"] != type_:
        return False
    if kind == "master":
        return decl["key"] == key and (decl.get("jurisdiction") or None) == (jur or None)
    return decl["jurisdiction"] == jur and decl["code"] == code


def classify_packs(packs, decls, counts, undeclared):
    """Count each pack's class; an in-force pack no declaration names goes on `undeclared`."""
    for p in packs:
        cls = pack_class(p)
        counts[cls] = counts.get(cls, 0) + 1
        if cls in ("IN_FORCE", "JURISDICTION_SCOPED"):
            hit = [d for d in decls if match(d, "pack", p["type"], jur=p["jurisdiction"], code=p["code"])]
            for d in hit:
                d["_matched"] += 1
            if not hit:
                undeclared.append(f"pack {p['jurisdiction']}/{p['type']} {p['code']} v{p['version']}"
                                  + ("" if p["seeded"] else f" (drafted by {p['createdBy']}, not the seeder)"))


def stale_declarations(decls, packs):
    """Declarations that matched nothing. A seeded, dual-signed pack that a later act re-signed (the regression's
    pricing suites sign the seeded rbi_pricing_v1 again) is no longer signed by the seeder, so the seeded-mode
    classifier reads it as off. Its declaration still names a seed that shipped signed: it is not stale. Only a
    declaration naming no seed row, or a seed row that is unsigned, is stale. A row a person drafted never excuses one."""
    resigned = {(p["jurisdiction"], p["type"], p["code"]) for p in packs
                if p["seeded"] and not p["inForce"] and p["policySigner"] and p["modelRiskSigner"]}
    return [f"{d['_file']}: {d['kind']} {d['type']}/{d.get('key') or d.get('code')}" for d in decls
            if d["_matched"] == 0
            and not (d["kind"] == "pack" and (d["jurisdiction"], d["type"], d["code"]) in resigned)]


def bh_cbb_findings(packs, live=None):
    """(every BH-CBB row read, the seeder's BH-CBB rows, the rows that are signed or active). Under --live every row
    counts, whoever drafted it; seeded mode reads the seeded rows as seeded."""
    live = LIVE if live is None else live
    bh = [p for p in packs if p["jurisdiction"] == "BH-CBB"]
    seeded = [p for p in bh if p["seeded"]]
    if live:
        bad = [f"{p['code']} v{p['version']}" + ("" if p["seeded"] else f" (drafted by {p['createdBy']})")
               for p in bh if p["active"] or p["policySigner"] or p["modelRiskSigner"]]
    else:
        bad = [f"{p['code']} v{p['version']}" for p in bh if p["inForce"] or p["policySigner"] in SEED_SIGNERS
               or p["modelRiskSigner"] in SEED_SIGNERS]
    return bh, seeded, bad


def api_record(type_, key):
    """The record this audit reads for a switch: the seeded version (history), or the live ACTIVE one. None = unreadable,
    {} = no such record."""
    if LIVE:
        st, b = call("GET", f"/config/api/masters/{type_}/{H.q(key)}")
        if st == 404:
            return {}
        return b if st == 200 and isinstance(b, dict) else None
    st, hist = call("GET", f"/config/api/masters/{type_}/{H.q(key)}/history")
    if st != 200 or not isinstance(hist, list):
        return None
    seeded = sorted((h for h in hist if h.get("maker") == SEED_MAKER and not h.get("jurisdiction")),
                    key=lambda h: h.get("version", 0))
    return seeded[0] if seeded else {}


def settled(db, quiet=3.0, budget=120.0):
    """Wait until config-service's seeders are done writing. run-all.sh reports a service UP when its health answers,
    and Spring Boot answers health before it runs the CommandLineRunners; RulePackSeeder (no @Order) runs last, so an
    audit started at once can read the store half-seeded (seen: 9 of BH-CBB's 16 packs). The store is settled when the
    row counts and highest ids of master_records and rule_packs are unchanged for `quiet` seconds. Returns the seconds
    waited, or None when they still moved after `budget` seconds (the audit then runs and states it)."""
    def mark():
        return tuple(db.execute(f"select count(*), coalesce(max(id), 0) from {t}").fetchone()
                     for t in ("master_records", "rule_packs"))
    start = time.monotonic()
    last, since = mark(), time.monotonic()
    while time.monotonic() - start < budget:
        time.sleep(0.5)
        now = mark()
        if now != last:
            last, since = now, time.monotonic()
        elif time.monotonic() - since >= quiet:
            return round(time.monotonic() - start, 1)
    return None


def run(_provider=None):
    mode = "the current ACTIVE state (--live)" if LIVE else "each record's SEEDED version"
    print(f"\n== base posture: auditing {mode} ==")
    db, err = store()
    if not check("config-service's store is readable", db is not None, err):
        return
    waited = settled(db)
    check("config-service's store settled before the audit (no seeder still writing)", waited is not None,
          "master_records / rule_packs still changing after 120 s")
    print(f"  (store settled after {waited} s)")
    masters = load_masters(db)
    packs = load_packs(db)
    seeded_packs = sum(1 for p in packs if p["seeded"])
    check("seeded master records and rule packs were found", len(masters) > 100 and seeded_packs > 10,
          (len(masters), seeded_packs, len(packs)))

    # ---- classification and declarations
    print("\n== classification and in-force declarations ==")
    decls, problems = load_declarations()
    check("every declaration file under config/base-posture/in-force.d is well formed", not problems, problems)
    counts, undeclared = {}, []
    for (t, k, j), rec in sorted(masters.items(), key=lambda x: (x[0][0], x[0][1], x[0][2] or "")):
        cls = master_class(j, rec["payload"])
        counts[cls] = counts.get(cls, 0) + 1
        if cls in ("IN_FORCE", "JURISDICTION_SCOPED"):
            hit = [d for d in decls if match(d, "master", t, k, j)]
            for d in hit:
                d["_matched"] += 1
            if not hit:
                undeclared.append(f"master {t}/{k}" + (f" ({j})" if j else ""))
    classify_packs(packs, decls, counts, undeclared)
    print(f"  classes: {json.dumps(counts, sort_keys=True)}")
    check("every in-force seed" + (" and every ACTIVE pack a person drafted" if LIVE else "")
          + " (IN_FORCE and JURISDICTION_SCOPED) is declared with a reason", not undeclared, undeclared[:40])
    stale = stale_declarations(decls, packs)
    check("every declaration matches an in-force seed (none stale)", not stale, stale[:40])

    # ---- the posture checks below read every ACTIVE record under --live, the seeded versions otherwise
    seeded = masters
    masters = load_active(db) if LIVE else seeded

    # ---- languages
    print("\n== languages ==")
    langs = {k: r["payload"] for (t, k, j), r in masters.items() if t == "LANGUAGE" and not j}
    act = sorted(k for k, p in langs.items() if p.get("active") is not False)
    defaults = sorted(k for k, p in langs.items() if p.get("default") is True and p.get("active") is not False)
    check("LANGUAGE: the active set is {en, ar}", act == ["ar", "en"], act)
    check("LANGUAGE: the default is en", defaults == ["en"], defaults)
    dl = (masters.get(("DOCUMENT_LANGUAGE", "ar", None)) or {}).get("payload")
    check("DOCUMENT_LANGUAGE/ar is inactive", isinstance(dl, dict) and dl.get("active") is False, dl)
    dl_hi = (masters.get(("DOCUMENT_LANGUAGE", "hi", None)) or {}).get("payload")
    check("DOCUMENT_LANGUAGE/hi is inactive (when seeded)", dl_hi is None or (isinstance(dl_hi, dict)
          and dl_hi.get("active") is False), dl_hi)

    # ---- Islamic finance ships off
    print("\n== Islamic finance ships off ==")
    reg = (masters.get(("FACILITY_TYPE_REGISTRY", "DEFAULT", None)) or
           next((r for (t, k, j), r in masters.items() if t == "FACILITY_TYPE_REGISTRY"), {})).get("payload") or {}
    aliases = {str(a).upper(): str(c).upper() for a, c in (reg.get("aliases") or {}).items()}
    ft = [r for (t, k, j), r in masters.items() if t == "CODE_VALUE" and k == "FACILITY_TYPE"]
    values = [str(v.get("code", "")).upper() for r in ft for v in (r["payload"].get("values") or [])]
    islamic = [v for v in values if v in ISLAMIC or aliases.get(v) in ISLAMIC]
    check("CODE_VALUE/FACILITY_TYPE is readable", bool(ft) and bool(values), len(values))
    check("no CODE_VALUE/FACILITY_TYPE value classifies as Islamic", not islamic, islamic)
    sharia = [k for (t, k, j), r in masters.items() if t == "ACTOR_ROLE"
              and "SHARIA_BOARD" in [str(x) for x in (r["payload"].get("roles") or [r["payload"].get("role")])]]
    check("no seeded ACTOR_ROLE grants SHARIA_BOARD", not sharia, sharia)
    brokers = db.execute("select count(*) from master_records where master_type='COMMODITY_BROKER'"
                         + ("" if not LIVE else " and status='ACTIVE'")
                         + ("" if LIVE else " and maker=?"), () if LIVE else (SEED_MAKER,)).fetchone()[0]
    check("there is no COMMODITY_BROKER record", brokers == 0, brokers)
    approved = [k for (t, k, j), r in masters.items() if t == "EXTERNAL_DATA_PROVIDER" and r["payload"].get("approved") is True]
    check("there is no approved EXTERNAL_DATA_PROVIDER", not approved, approved)

    # ---- BH-CBB
    print("\n== BH-CBB ships unsigned, inactive and hidden from onboarding ==")
    bh, bh_seeded, bad = bh_cbb_findings(packs)
    check("BH-CBB has its 16 seeded rule packs", len(bh_seeded) == 16, len(bh_seeded))
    check("every BH-CBB rule pack is unsigned and inactive"
          + (f" (all {len(bh)} rows, whoever drafted them)" if LIVE else " (as seeded)"), bh and not bad, bad)
    for code in ("AE-CBUAE", "BH-CBB"):
        rec = api_record("JURISDICTION_AVAILABILITY", code)
        check(f"JURISDICTION_AVAILABILITY hides {code} (read from its record)",
              isinstance(rec, dict) and (rec.get("payload") or {}).get("onboarding") is False,
              rec if rec is None else rec.get("payload"))

    # ---- identity order
    print("\n== identity policy ==")
    ip = api_record("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT")
    ids = [t.get("code") for t in ((ip or {}).get("payload") or {}).get("idTypes") or []]
    check("the seeded identity policy lists PASSPORT first", ids[:1] == ["PASSPORT"], ids)

    # ---- switches that ship OFF
    print("\n== every switch CLAUDE.md says ships OFF is off ==")

    def switch(label, type_, key, off):
        rec = api_record(type_, key)
        if rec is None:
            return check(f"{label}: off (its record {type_}/{key} could not be read — a FAIL, never a pass)", False)
        payload = rec.get("payload") if rec else None
        if payload is None:
            return check(f"{label}: off (no record {type_}/{key} — the switch cannot be read)", False)
        return check(f"{label}: off", off(payload), payload)

    for ch in ("ONLINE", "PARTNER", "API", "PORTAL"):
        switch(f"CHANNEL_INTAKE_POLICY/{ch} intake and instant decision", "CHANNEL_INTAKE_POLICY", ch,
               lambda p: p.get("intakeEnabled") is False and p.get("instantDecision") is False
               and not p.get("principals"))
    switch("OPPORTUNITY_SCORING valueChainLeads.enabled", "OPPORTUNITY_SCORING", "DEFAULT",
           lambda p: (p.get("valueChainLeads") or {}).get("enabled") is False)
    switch("INDIVIDUAL_IDENTITY_POLICY idExpiryReminders", "INDIVIDUAL_IDENTITY_POLICY", "DEFAULT",
           lambda p: "idExpiryReminders" not in p or (p.get("idExpiryReminders") or {}).get("enabled") is False)
    switch("INDIVIDUAL_IDENTITY_POLICY kycSignOffGate (absent)", "INDIVIDUAL_IDENTITY_POLICY", "DEFAULT",
           lambda p: "kycSignOffGate" not in p)
    switch("LOGIN_POLICY step-up", "LOGIN_POLICY", "DEFAULT",
           lambda p: isinstance(p.get("stepUp"), dict) and p["stepUp"].get("enabled") is False)
    # U5 lane d: hybrid retrieval ships OFF on both keys (the policy record and its own AI capability)
    switch("HYBRID_RETRIEVAL/DEFAULT enabled", "HYBRID_RETRIEVAL", "DEFAULT", lambda p: p.get("enabled") is False)
    switch("AI_GOVERNANCE/retrieval-embedding enabled", "AI_GOVERNANCE", "retrieval-embedding",
           lambda p: p.get("enabled") is False)
    st, cbs = call("GET", "/config/api/masters/CBS_ENDPOINT")
    if LIVE:
        check("no CBS_ENDPOINT record (CBS delivery off)", st == 200 and cbs == [], (st, cbs))
    else:
        n = db.execute("select count(*) from master_records where master_type='CBS_ENDPOINT' and maker=?",
                       (SEED_MAKER,)).fetchone()[0]
        check("no CBS_ENDPOINT record was seeded (CBS delivery off)", st == 200 and isinstance(cbs, list) and n == 0,
              (st, n))
    for jur in ("IN-RBI", "AE-CBUAE"):
        rec = masters.get(("ELIGIBILITY_POLICY", "SME_STANDARD", jur))
        check(f"ELIGIBILITY_POLICY/SME_STANDARD ({jur}) inactive", rec is not None and rec["payload"].get("active") is False,
              None if rec is None else rec["payload"].get("active"))
    st, b = call("GET", "/config/api/masters/ELIGIBILITY_POLICY")
    live_on = [f"{r.get('recordKey')} ({r.get('jurisdiction')})" for r in (b if isinstance(b, list) else [])
               if (r.get("payload") or {}).get("active") is not False]
    if LIVE:
        check("no ELIGIBILITY_POLICY is active (read through the API)", st == 200 and not live_on, (st, live_on))
    else:
        check("ELIGIBILITY_POLICY is readable through the API", st == 200 and isinstance(b, list), st)

    # ---- client content
    print("\n== no seeded payload names a client ==")
    try:
        deny = [re.compile(d["pattern"]) for d in json.load(open(POLICY, encoding="utf-8"))["deny"]]
    except (OSError, ValueError, KeyError) as e:
        check("the content policy is readable", False, e)
        return
    hits = []
    for (t, k, j), r in masters.items():
        text = k + " " + json.dumps(r["payload"], ensure_ascii=False)
        if any(rx.search(text) for rx in deny):
            hits.append(f"master {t}/{k}")
    for p in packs:
        text = (p["code"] or "") + " " + json.dumps(p["payload"], ensure_ascii=False)
        if any(rx.search(text) for rx in deny):
            hits.append(f"pack {p['jurisdiction']}/{p['type']} {p['code']}")
    check(f"no seeded payload matches a deny pattern ({len(deny)} pattern(s))", deny and not hits, hits[:20])


# ---------------------------------------------------------------- --selftest (no stack)

README = os.path.join(ROOT, "config", "base-posture", "README.md")


def selftest():
    """Offline: a scratch config.db (rule_packs only) and in-memory declarations. Each case names what it proves."""
    import tempfile
    results = {"pass": 0, "fail": 0}

    def ok(name, cond, detail=""):
        results["pass" if cond else "fail"] += 1
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond else f"  {str(detail)[:400]}"), flush=True)

    people = ("policy.officer", "model.risk.officer")
    rows = [(i + 1, "BH-CBB", f"T{i:02d}", f"bh_cbb_t{i:02d}_illustrative_v1", 1, 0, SEED_PACK, None, None, "{}")
            for i in range(16)]
    rows += [
        (17, "IN-RBI", "PRICING", "rbi_pricing_v1", 1, 1, SEED_PACK, *SEED_SIGNERS, "{}"),
        # seeded and dual-signed, re-signed later by people (lane a c3587fa): its declaration is not stale
        (18, "IN-RBI", "CAPITAL_SA", "rbi_capital_v1", 1, 1, SEED_PACK, *people, "{}"),
        # a seeded line superseded by a person-drafted v2 that is ACTIVE
        (19, "IN-RBI", "RATING_PD_MAP", "rbi_pd_v1", 1, 0, SEED_PACK, *SEED_SIGNERS, "{}"),
        (20, "IN-RBI", "RATING_PD_MAP", "rbi_pd_v1", 2, 1, "policy.officer", *people, "{}"),
        # a person-drafted, signed, INACTIVE row: never excuses a declaration naming it
        (21, "IN-RBI", "LGD", "person_lgd_v1", 1, 0, "policy.officer", *people, "{}"),
        # THE CASE: a BH-CBB v2 a bank's people drafted, signed and activated
        (22, "BH-CBB", "T03", "bh_cbb_t03_illustrative_v1", 2, 1, "policy.officer", *people, "{}"),
    ]
    tmp = tempfile.mkdtemp(prefix="base-posture-selftest-")
    import atexit, shutil
    atexit.register(shutil.rmtree, tmp, True)  # the scratch store goes, whatever the outcome
    path = os.path.join(tmp, "config.db")
    con = sqlite3.connect(path)
    con.execute("create table rule_packs (id integer primary key, jurisdiction text, type text, code text, "
                "version integer, active integer, created_by text, policy_signed_off_by text, "
                "model_risk_signed_off_by text, payload text)")
    con.executemany("insert into rule_packs values (?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()

    def decls_of(entries):
        problems, good = doc_problems({"contract": "helix.base-posture/1", "lane": "selftest", "inForce": entries},
                                      "selftest.json")
        assert not problems, problems
        return good

    declared = [
        {"kind": "pack", "jurisdiction": "IN-RBI", "type": "PRICING", "code": "rbi_pricing_v1", "reason": "r"},
        {"kind": "pack", "jurisdiction": "IN-RBI", "type": "CAPITAL_SA", "code": "rbi_capital_v1", "reason": "r"},
        {"kind": "pack", "jurisdiction": "IN-RBI", "type": "RATING_PD_MAP", "code": "rbi_pd_v1", "reason": "r"},
    ]

    def audit(db, live, extra=()):
        packs = load_packs(db, live=live)
        decls = decls_of(declared + list(extra))
        counts, undeclared = {}, []
        classify_packs(packs, decls, counts, undeclared)
        bh, bh_seeded, bad = bh_cbb_findings(packs, live=live)
        return packs, undeclared, stale_declarations(decls, packs), bh, bh_seeded, bad

    print("\n== seeded mode: unchanged ==")
    packs, undeclared, stale, bh, bh_seeded, bad = audit(con, False)
    ok("seeded mode reads only the seeder's rows (19 of 22)", len(packs) == 19 and all(p["seeded"] for p in packs),
       len(packs))
    ok("seeded mode: BH-CBB has its 16 seeded rule packs", len(bh_seeded) == 16 and len(bh) == 16, (len(bh_seeded), len(bh)))
    ok("seeded mode: every BH-CBB rule pack is unsigned and inactive (as seeded)", bh and not bad, bad)
    ok("seeded mode: every in-force seed is declared", not undeclared, undeclared)
    ok("seeded mode: a seeded pack re-signed by people keeps its declaration (not stale, c3587fa)", not stale, stale)

    print("\n== --live: every row, whoever drafted it ==")
    packs, undeclared, stale, bh, bh_seeded, bad = audit(con, True)
    ok("--live reads every rule_packs row (22), the person-drafted ones included", len(packs) == 22, len(packs))
    ok("--live: the '16 seeded rule packs' count stays on the seeder's rows", len(bh_seeded) == 16 and len(bh) == 17,
       (len(bh_seeded), len(bh)))
    ok("--live: a person-drafted ACTIVE BH-CBB pack FAILS 'every BH-CBB rule pack is unsigned and inactive'",
       any("v2 (drafted by policy.officer)" in b for b in bad), bad)
    ok("--live: that pack is in force and undeclared, so the declaration check FAILS",
       any(u.startswith("pack BH-CBB/T03 ") and "drafted by policy.officer" in u for u in undeclared), undeclared)
    ok("--live: a person-drafted ACTIVE v2 of a declared line is matched by the line's declaration",
       not any("rbi_pd_v1" in u for u in undeclared) and not stale, (undeclared, stale))
    con.execute("delete from rule_packs where id = 22")
    con.commit()
    packs, undeclared, stale, bh, bh_seeded, bad = audit(con, True)
    ok("--live control: without that row the BH-CBB check and the declarations pass", bh and not bad and not undeclared
       and not stale, (bad, undeclared, stale))

    print("\n== stale declarations ==")
    for live in (False, True):
        tag = "--live" if live else "seeded mode"
        _p, _u, stale, *_ = audit(con, live, extra=[
            {"kind": "pack", "jurisdiction": "IN-RBI", "type": "PRICING", "code": "no_such_pack_v1", "reason": "r"},
            {"kind": "pack", "jurisdiction": "IN-RBI", "type": "LGD", "code": "person_lgd_v1", "reason": "r"}])
        ok(f"{tag}: a declaration naming no pack is stale", any("no_such_pack_v1" in x for x in stale), stale)
        ok(f"{tag}: a signed, inactive row a person drafted never excuses its declaration",
           any("person_lgd_v1" in x for x in stale), stale)
    con.close()

    print("\n== the declaration format (config/base-posture/README.md) ==")
    try:
        text = open(README, encoding="utf-8").read()
    except OSError as e:
        text = ""
        ok("the README is readable", False, e)
    blocks = re.findall(r"```json\n(.*?)```", text, re.S)
    ok("the README carries one JSON example", len(blocks) == 1, len(blocks))
    for b in blocks:
        try:
            doc = json.loads(b)
        except ValueError as e:
            ok("the README's example parses", False, e)
            continue
        problems, good = doc_problems(doc, "README.md")
        ok("the README's example is a well-formed helix.base-posture/1 document (this suite accepts it)",
           not problems and good and len(good) == len(doc["inForce"]), problems)
        ok("the README's example has a lane and both kinds",
           bool(doc.get("lane")) and {d["kind"] for d in good} == {"master", "pack"}, doc.get("lane"))
    refused = {
        "a wildcard key": {"kind": "master", "type": "JURISDICTION_AVAILABILITY", "key": "*", "reason": "r"},
        "a wildcard type": {"kind": "pack", "jurisdiction": "IN-RBI", "type": "*", "code": "c", "reason": "r"},
        "a wildcard jurisdiction": {"kind": "master", "type": "CP_MASTER", "key": "K", "jurisdiction": "*", "reason": "r"},
        "a pack with no code": {"kind": "pack", "jurisdiction": "IN-RBI", "type": "PRICING", "reason": "r"},
        "a master with no key": {"kind": "master", "type": "CP_MASTER", "reason": "r"},
        "a blank reason": {"kind": "master", "type": "CP_MASTER", "key": "K", "reason": "  "},
        "an unknown kind": {"kind": "record", "type": "CP_MASTER", "key": "K", "reason": "r"},
    }
    for label, entry in refused.items():
        ok(f"an entry with {label} is refused", not entry_ok(entry), entry)
    ok("a document with another contract is refused",
       bool(doc_problems({"contract": "helix.base-posture/2", "inForce": []}, "x.json")[0]))

    print(f"\n== e2e_base_posture --selftest: {results['pass']} passed, {results['fail']} failed ==", flush=True)
    return 1 if results["fail"] else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    H.main_with("e2e_base_posture", run)
