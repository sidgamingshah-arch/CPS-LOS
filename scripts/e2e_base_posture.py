#!/usr/bin/env python3
"""
e2e_base_posture — U1a, the base-posture audit. Read-only: it writes nothing to the stack.

Every seeded master record and rule pack is classified by its SEEDED version — the version the seeder's principal
wrote, wherever it now sits in the record's history:
  * a master record: the version whose maker is `seed.maker` (MasterDataService.seedActive);
  * a rule pack: a row whose createdBy is `seed` (RulePackSeeder); it was IN FORCE at seed when it carries the seed
    signers' two signatures (`seed.policy.officer` and `seed.model.risk`), and unsigned otherwise. A signature a person
    added later does not make the SEEDED version in force.
With --live it audits the current ACTIVE state instead (the integrator runs it first on the merged, untouched stack).

Classes (the first that applies):
  ILLUSTRATIVE         not in force, and marked illustrative (payload illustrative:true, or a pack code naming it);
  SHIPPED_OFF          not in force (a pack unsigned / inactive; a master whose payload says active, enabled,
                       intakeEnabled or approved false);
  JURISDICTION_SCOPED  in force for one jurisdiction only (a master record with a jurisdiction, every rule pack);
  IN_FORCE             in force everywhere.
IN_FORCE and JURISDICTION_SCOPED are both in force, so BOTH must be declared, with a reason, in
config/base-posture/in-force.d/*.json (contract helix.base-posture/1). A declaration that matches no seed is a FAIL too.

Assertions besides the declarations:
  * LANGUAGE: the active set is {en, ar}, the default is en; DOCUMENT_LANGUAGE/ar is inactive;
  * no CODE_VALUE/FACILITY_TYPE value classifies as Islamic (MURABAHA / IJARA / MUSHARAKA, directly or by an alias);
  * no seeded ACTOR_ROLE grants SHARIA_BOARD;
  * no COMMODITY_BROKER record, no approved EXTERNAL_DATA_PROVIDER;
  * every BH-CBB rule pack is unsigned and inactive;
  * JURISDICTION_AVAILABILITY hides AE-CBUAE and BH-CBB;
  * the seeded identity policy lists PASSPORT first;
  * every switch CLAUDE.md says ships OFF is off, each read from its own record through the API: CHANNEL_INTAKE_POLICY,
    OPPORTUNITY_SCORING valueChainLeads.enabled, idExpiryReminders, kycSignOffGate (absent), LOGIN_POLICY step-up,
    no CBS_ENDPOINT, ELIGIBILITY_POLICY inactive. A switch that cannot be read is a FAIL, never a pass;
  * no seeded payload matches a deny pattern of scripts/client_content_policy.json.

The seeded records are enumerated from config-service's SQLite store ($HELIX_DATA_DIR/config.db, read-only); a store
that cannot be read is a FAIL. Switches and records are cross-read through the gateway.
"""
import glob
import json
import os
import re
import sqlite3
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


def load_packs(db):
    rows = db.execute("select id, jurisdiction, type, code, version, active, created_by, policy_signed_off_by, "
                      "model_risk_signed_off_by, payload from rule_packs").fetchall()
    out = []
    for i, j, t, c, v, a, cb, ps, ms, p in rows:
        if cb != SEED_PACK:
            continue
        if LIVE:
            in_force = bool(a)
        else:
            in_force = (ps, ms) == SEED_SIGNERS
        out.append({"id": i, "jurisdiction": j, "type": t, "code": c, "version": v, "active": bool(a),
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


def load_declarations():
    decls, problems = [], []
    files = sorted(glob.glob(os.path.join(DECL_DIR, "*.json")))
    if not files:
        problems.append(f"no declaration file under {DECL_DIR}")
    for f in files:
        name = os.path.relpath(f, ROOT)
        try:
            doc = json.load(open(f, encoding="utf-8"))
        except ValueError as e:
            problems.append(f"{name}: does not parse ({e})")
            continue
        if doc.get("contract") != "helix.base-posture/1" or not isinstance(doc.get("inForce"), list):
            problems.append(f"{name}: not a helix.base-posture/1 document with an inForce list")
            continue
        for i, d in enumerate(doc["inForce"]):
            ok = isinstance(d, dict) and d.get("kind") in ("master", "pack") and d.get("type") \
                and isinstance(d.get("reason"), str) and d["reason"].strip()
            if d.get("kind") == "master":
                ok = ok and d.get("key")
            if d.get("kind") == "pack":
                ok = ok and d.get("jurisdiction") and d.get("code")
            if ok and "*" in (str(d.get("key")), str(d.get("type")), str(d.get("jurisdiction")), str(d.get("code"))):
                ok = False
            if not ok:
                problems.append(f"{name}: inForce[{i}] needs kind (master | pack), type, a reason and a key "
                                f"(master) or a jurisdiction and code (pack); no wildcard")
                continue
            decls.append(dict(d, _file=name, _matched=0))
    return decls, problems


def match(decl, kind, type_, key=None, jur=None, code=None):
    """Exact: one declaration names one seed (no wildcard), so a new seed needs its own reason."""
    if decl["kind"] != kind or decl["type"] != type_:
        return False
    if kind == "master":
        return decl["key"] == key and (decl.get("jurisdiction") or None) == (jur or None)
    return decl["jurisdiction"] == jur and decl["code"] == code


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


def run(_provider=None):
    mode = "the current ACTIVE state (--live)" if LIVE else "each record's SEEDED version"
    print(f"\n== base posture: auditing {mode} ==")
    db, err = store()
    if not check("config-service's store is readable", db is not None, err):
        return
    masters = load_masters(db)
    packs = load_packs(db)
    check("seeded master records and rule packs were found", len(masters) > 100 and len(packs) > 10,
          (len(masters), len(packs)))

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
    for p in packs:
        cls = pack_class(p)
        counts[cls] = counts.get(cls, 0) + 1
        if cls in ("IN_FORCE", "JURISDICTION_SCOPED"):
            hit = [d for d in decls if match(d, "pack", p["type"], jur=p["jurisdiction"], code=p["code"])]
            for d in hit:
                d["_matched"] += 1
            if not hit:
                undeclared.append(f"pack {p['jurisdiction']}/{p['type']} {p['code']} v{p['version']}")
    print(f"  classes: {json.dumps(counts, sort_keys=True)}")
    check("every in-force seed (IN_FORCE and JURISDICTION_SCOPED) is declared with a reason", not undeclared,
          undeclared[:40])
    # A seeded, dual-signed pack that a later act re-signed (the regression's pricing suites sign the seeded
    # rbi_pricing_v1 again) is no longer signed by the seeder, so the seeded-mode classifier reads it as off. Its
    # declaration still names a seed that shipped signed: it is not stale. Only a declaration naming no seed row, or
    # a seed row that is unsigned, is stale.
    resigned = {(p["jurisdiction"], p["type"], p["code"]) for p in packs
                if not p["inForce"] and p["policySigner"] and p["modelRiskSigner"]}
    stale = [f"{d['_file']}: {d['kind']} {d['type']}/{d.get('key') or d.get('code')}" for d in decls
             if d["_matched"] == 0
             and not (d["kind"] == "pack" and (d["jurisdiction"], d["type"], d["code"]) in resigned)]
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
    bh = [p for p in packs if p["jurisdiction"] == "BH-CBB"]
    if LIVE:
        bad = [f"{p['code']} v{p['version']}" for p in bh if p["active"] or p["policySigner"] or p["modelRiskSigner"]]
    else:
        bad = [f"{p['code']} v{p['version']}" for p in bh if p["inForce"] or p["policySigner"] in SEED_SIGNERS
               or p["modelRiskSigner"] in SEED_SIGNERS]
    check("BH-CBB has its 16 seeded rule packs", len(bh) == 16, len(bh))
    check("every BH-CBB rule pack is unsigned and inactive" + ("" if LIVE else " (as seeded)"), bh and not bad, bad)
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

    for ch in ("ONLINE", "PARTNER", "API"):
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


if __name__ == "__main__":
    H.main_with("e2e_base_posture", run)
