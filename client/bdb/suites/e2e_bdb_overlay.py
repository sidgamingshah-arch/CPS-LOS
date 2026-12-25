#!/usr/bin/env python3
"""
e2e_bdb_overlay — the BDB overlay (client/bdb/overlay/manifest.json) applied to a PRIVATE ENFORCED stack.

The shape is scripts/e2e_overlay_applier.py's: `_ai_safety_harness.Stack` on OS-assigned ports with every
*_SERVICE_URL pinned, a private gateway with HELIX_AUTH_MODE=ENFORCED (HELIX_AUTH_ALLOW_DEV_SECRET=true), each person
signed in with their own bearer, `scripts/apply_overlay.py` run as a subprocess per role. The shared stack is never
touched, and the overlay is never applied to it.

People (seeded personas, password from UserSeeder):
  maker              config.admin        ACCESS_ADMIN
  master-checker     config.checker      ACCESS_ADMIN
  policy-signer      policy.officer      POLICY_APPROVER
  model-risk-signer  model.risk.officer  MODEL_RISK
  treasury-maker     treasury.ops        TREASURY_OPS
  treasury-checker   finance.ops         TREASURY_OPS
  deal actors        rm.user, analyst.user, credit.officer, credit.ops, compliance.officer
  scholars           legal.counsel, lie.engineer (SHARIA_BOARD granted here as the bank's ACCESS_ADMIN act,
                     a fixture: people are never in the manifest)

Assertions (client/bdb/handoff/authoring-brief.md item 5): S1, S2, 1-6, 8-11 (Tier 1), 7 and 12 (Tier 2), 13 (Tier 3:
the broker and the three Bahrain data providers at uat, on scripts/commodity_broker_stub.py and
scripts/external_data_stub.py, each on an OS-assigned port) and 14
(Tier 3: client/bdb/deploy/bdb.properties loads, on a second short boot after the main stack has stopped).
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import _ai_safety_harness as H  # noqa: E402
import _islamic_fixture as F  # noqa: E402
import apply_overlay as AO  # noqa: E402
import commodity_broker_stub as BROKER_STUB  # noqa: E402
import external_data_stub as DATA_STUB  # noqa: E402

CLIENT = os.path.join(ROOT, "client", "bdb")
MANIFEST = os.path.join(CLIENT, "overlay", "manifest.json")
SCHEMA = os.path.join(CLIENT, "overlay", "inputs.schema.json")
REGRESSION = os.path.join(CLIENT, "regression.json")
PERF = os.path.join(CLIENT, "perf-targets.json")
PROPERTIES = os.path.join(CLIENT, "deploy", "bdb.properties")
TOOL = os.path.join(ROOT, "scripts", "apply_overlay.py")
PASSWORD = "Helix@2026"
BH = "BH-CBB"
ROLES = {"maker": "config.admin", "master-checker": "config.checker", "policy-signer": "policy.officer",
         "model-risk-signer": "model.risk.officer", "treasury-maker": "treasury.ops", "treasury-checker": "finance.ops"}
DEAL_PEOPLE = ["rm.user", "analyst.user", "credit.officer", "credit.ops", "compliance.officer"]
SCHOLARS = ["legal.counsel", "lie.engineer"]
# The pack types RulePackSeeder seeds for IN-RBI and AE-CBUAE (seedRbi / seedCbuae), whose every version must not
# move. Round 2 (bdb-suite-2): e2e_overlay_applier's PACK_TYPES names RATING_LGD, KYC_CDD and REPORTING, which are
# not seeded types, and misses SCORECARD, LGD_MAP, GROUP_GRADE and CDD_TIERS; this list is the seeder's.
CANON_TYPES = ["CAPITAL_SA", "ECRA_MAPPING", "RATING_PD_MAP", "SCORECARD", "LGD_MAP", "PROVISIONING", "NPA_STAGING",
               "DOA_MATRIX", "GROUP_GRADE", "CDD_TIERS", "EXPOSURE_LIMITS", "CONCENTRATION_LIMITS", "PRICING",
               "WORKFLOW_DEFINITION", "ASSESSMENT_METHOD", "AUTO_DECISION_POLICY"]
CANON_JURISDICTIONS = ("IN-RBI", "AE-CBUAE")
HISTORY_KEYS = ("id", "code", "version", "active", "basedOnVersion", "policySignedOffBy", "modelRiskSignedOffBy",
                "payload")
AUDITED = ["config", "limits", "risk", "portfolio", "decision"]
KEPT = {"ECRA_MAPPING": "cbb_ecra_illustrative", "RATING_PD_MAP": "cbb_rating_pd_illustrative",
        "SCORECARD": "cbb_scorecard_illustrative", "LGD_MAP": "cbb_lgd_illustrative",
        "PROVISIONING": "cbb_ifrs_9_sicr_illustrative", "NPA_STAGING": "cbb_npa_staging_illustrative",
        "DOA_MATRIX": "cbb_doa_matrix_illustrative", "GROUP_GRADE": "cbb_group_grade_illustrative",
        "CDD_TIERS": "cbb_aml_tiers_illustrative", "CONCENTRATION_LIMITS": "cbb_concentration_limits_illustrative",
        "ASSESSMENT_METHOD": "cbb_assessment_methods_illustrative"}
PATCHED = {"WORKFLOW_DEFINITION": "workflow_mid_corp_cbb_illustrative", "PRICING": "cbb_pricing_illustrative",
           "CAPITAL_SA": "cbb_sa_basel3_illustrative", "EXPOSURE_LIMITS": "cbb_large_exposure_illustrative"}
UAT_ONLY_PREFIXES = ("sign-", "ack-", "patch-", "broker-", "data-")
UAT_ONLY = {"sharia-review-policy", "doc-language-ar", "onboarding-bh", "approve-onboarding", "approve-uat-connectors",
            "approve-data-routing"}
DATA_DOMAINS = ["BH_CR_REGISTRY", "BH_CREDIT_BUREAU", "BH_EKYC"]
# The data stub listens on 127.0.0.2, which is not on any service's loopback boot list (localhost, 127.0.0.1, ::1),
# so the overlay's DATA egress record is what opens it. The broker stub is reached as localhost, which decision's
# BROKER boot list is narrowed to exclude on this private boot (as e2e_commodity_murabaha does). The two hosts
# differ because an egress record's key is its host: one record per host.
DATA_HOST = "127.0.0.2"
DATA_PREFIX = "bdbuat"
PRODUCTION_STEPS = ["fx-bhd", "facility-types-islamic", "approve-content"]

R = H.Results()
check = R.check


class Abort(Exception):
    """The suite cannot go on: reported as a FAIL ("the suite ran to completion"), never a silent exit."""


class Ctx:
    shipped_reporting = None
    data_stub = None
    broker_stub = None
    gw = None
    stack = None
    tokens = {}
    work = None


# ------------------------------------------------------------------------------------------------ HTTP (bearer)

def call(method, path, body=None, who=None, timeout=180):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(Ctx.gw + path, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if who:
        req.add_header("Authorization", "Bearer " + Ctx.tokens[who])
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except ValueError:
            return e.code, {"raw": txt}
    except Exception as e:  # noqa: BLE001 - a connection failure is a status 0 the caller reports
        return 0, {"error": str(e)}


def must(st, b, what):
    if st != 200:
        raise Abort(f"{what}: HTTP {st} {str(b)[:300]}")
    return b


def login(user):
    st, b = call("POST", "/config/api/auth/login", {"username": user, "password": PASSWORD})
    tok = (must(st, b, f"login {user}") or {}).get("token")
    if not tok:
        raise Abort(f"login {user}: no token")
    return tok


def bearer_g(method, path, body=None, actor="analyst.user"):
    """The Islamic fixture's g(), through the private ENFORCED gateway with the named person's own bearer (an
    ENFORCED gateway strips a client X-Actor). None means analyst.user, as the fixture's default."""
    return call(method, path, body, who=actor or "analyst.user", timeout=120)


# ------------------------------------------------------------------------------------------------ the tool

def tool(*args, who=None, manifest=MANIFEST):
    env = {k: v for k, v in os.environ.items() if k not in ("HELIX_TOKEN", "HELIX_GATEWAY")}
    env["HELIX_GATEWAY"] = Ctx.gw
    if who:
        env["HELIX_TOKEN"] = Ctx.tokens[who]
    cmd = [sys.executable, TOOL] + ([manifest] if manifest else []) + list(args)
    t0 = time.monotonic()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600, cwd=ROOT)
    out = p.stdout + p.stderr
    shown = " ".join(a if not a.startswith("/") else os.path.basename(a) for a in args)
    print(f"    $ apply_overlay {shown} [{who or '-'}] -> {p.returncode} ({time.monotonic() - t0:.1f} s)", flush=True)
    for ln in out.strip().splitlines()[-60:]:
        print("      | " + ln)
    return p.returncode, out


def role_run(role, receipt, inputs, *extra):
    return tool("--role", role, "--inputs", inputs, "--receipt", receipt, *extra, who=ROLES[role])


def step_line(out, sid):
    for ln in out.splitlines():
        if ln.strip().startswith(f"{sid} ["):
            return ln.strip()
    return ""


def done_counts(out):
    """The tool's `done:` line as {outcome: count}; None when there is no such line."""
    for ln in out.splitlines():
        if ln.startswith("done: "):
            out_ = {}
            for part in ln[len("done: "):].split(", "):
                bits = part.rsplit(" ", 1)
                if len(bits) == 2 and bits[1].isdigit():
                    out_[bits[0]] = int(bits[1])
                else:
                    out_[part] = None
            return out_
    return None


# ------------------------------------------------------------------------------------------------ reads

def audit_marks():
    """The newest audit id of every audited service. An unreadable trail aborts: a writes-nothing check never passes
    because two reads failed the same way."""
    out = {}
    for svc in AUDITED:
        st, b = call("GET", f"/{svc}/api/audit?limit=1", who="config.admin")
        if st != 200 or not isinstance(b, list) or (b and not isinstance(b[0].get("id"), int)):
            raise Abort(f"the {svc} audit trail could not be read (HTTP {st}); a writes-nothing check cannot be made")
        out[svc] = b[0]["id"] if b else 0
    return out


def line(jur, typ):
    b = must(*call("GET", f"/config/api/rulepacks/history?jurisdiction={jur}&type={typ}", who="config.admin"),
             f"history {jur} {typ}")
    return b if isinstance(b, list) else []


def active_master(typ, key):
    st, b = call("GET", f"/config/api/masters/{typ}/{key}", who="config.admin")
    return b if st == 200 and isinstance(b, dict) else None


def pending_for(typ, key):
    b = must(*call("GET", "/config/api/masters/queue/pending", who="config.admin"), "pending queue")
    return [r for r in (b or []) if r.get("masterType") == typ and r.get("recordKey") == key]


def fx_rates():
    return (must(*call("GET", "/limits/api/limits/eod/fx", who="config.admin"), "fx") or {}).get("rates") or {}


def canon_snapshot():
    """Every version of every seeded IN-RBI / AE-CBUAE line, as {jur/type: [canonical version, ...]} (round 2,
    bdb-suite-2: the history, not one active head per type, since IN-RBI holds two WORKFLOW_DEFINITION lines and
    inactive drafts)."""
    out = {}
    for jur in CANON_JURISDICTIONS:
        for t in CANON_TYPES:
            vs = sorted(line(jur, t), key=lambda p: (str(p.get("code")), p.get("version") or 0))
            out[f"{jur}/{t}"] = [H.canon({k: p.get(k) for k in HISTORY_KEYS}) for p in vs]
    return out


def expected_v2(typ, v1, content):
    """A patched line's v2 payload, built from v1 and the COPIED content alone (never from the manifest's ops), so a
    stray op in the manifest shows as a difference (round 2, bdb-suite-4)."""
    v1 = json.loads(json.dumps(v1))
    if typ == "WORKFLOW_DEFINITION":
        stages = list(v1.get("stages") or [])
        at = [x.get("key") for x in stages].index("CREDIT_PROPOSAL") + 1
        return {**v1, "stages": stages[:at] + [content["packs"][0]["stage"]] + stages[at:]}
    if typ == "PRICING":
        return {**v1, "islamic": content["packs"][1]["value"]}
    if typ == "CAPITAL_SA":
        return {**v1, "islamic": content["packs"][2]["value"]}
    if typ == "EXPOSURE_LIMITS":
        return {**v1, "release_required_for_utilisation": content["recommendations"][0]["value"]}
    raise Abort(f"no expectation for {typ}")


def probe_step(st, b, what):
    """A probe deal's step that must succeed: a refusal is an Abort naming it, never a silently all-null snapshot."""
    if st != 200:
        raise Abort(f"the IN-RBI probe deal: {what} was refused: HTTP {st} {str(b)[:300]}")
    return b


def make_probe_deal(cp, amount, confirmer="credit.officer"):
    """H.make_deal's steps, each status-checked (round 2, bdb-suite-1: H.make_deal ignores the status of the
    confirms, the rate, capital and pricing, so a refused step left two identical all-null snapshots)."""
    orig, risk = Ctx.stack.url("origination"), Ctx.stack.url("risk")
    app = probe_step(*H.call(orig, "POST", "/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR", "tenorMonths": 60, "purpose": "IN-RBI probe for the BDB overlay",
        "collateralType": "PROPERTY", "collateralValue": int(amount * 0.8), "secured": True}, actor="rm.user"),
        "create application")
    ref = app["reference"]
    probe_step(*H.call(orig, "POST", f"/api/applications/{ref}/spread", {"periods": H.periods()},
                       actor="analyst.user"), "spread")
    probe_step(*H.call(orig, "POST", f"/api/applications/{ref}/spread/confirm", actor="credit.officer"),
               "spread confirm")
    probe_step(*H.call(risk, "POST", f"/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    probe_step(*H.call(risk, "POST", f"/api/risk/{ref}/rating/confirm", actor=confirmer), "rating confirm")
    probe_step(*H.call(risk, "POST", f"/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    probe_step(*H.call(risk, "POST", f"/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    return ref


def probe_values(ref):
    rs = probe_step(*H.call(Ctx.stack.url("risk"), "GET", f"/api/risk/{ref}"), "risk summary") or {}
    rating, pricing, capital = rs.get("rating") or {}, rs.get("pricing") or {}, rs.get("capital") or {}
    return {"finalGrade": rating.get("finalGrade"), "confirmed": rating.get("confirmed"),
            "recommendedRate": pricing.get("recommendedRate"), "rwa": capital.get("rwa")}


def settled(db_path, quiet=3.0, budget=120.0):
    """Copied from scripts/e2e_base_posture.py (settled): wait until config-service's seeders are done writing. Health
    answers before the CommandLineRunners run, and RulePackSeeder runs last. Settled = the row counts and highest ids
    of master_records and rule_packs unchanged for `quiet` seconds. Seconds waited, or None after `budget`."""
    if not os.path.isfile(db_path):
        return None
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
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
    finally:
        db.close()


def tree_state():
    p = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=ROOT, capture_output=True,
                       text=True)
    return p.stdout


def files_under(d):
    return sorted(os.path.relpath(os.path.join(a, f), d) for a, _, fs in os.walk(d) for f in fs)


# ------------------------------------------------------------------------------------------------ static checks

def input_keys(v, out):
    if isinstance(v, dict):
        if "$input" in v:
            out.add(v["$input"])
        for x in v.values():
            input_keys(x, out)
    elif isinstance(v, list):
        for x in v:
            input_keys(x, out)
    return out


def file_refs(v, out):
    if isinstance(v, dict):
        if "$file" in v:
            out.add(v["$file"])
        for x in v.values():
            file_refs(x, out)
    elif isinstance(v, list):
        for x in v:
            file_refs(x, out)
    return out


def schema_leaves(node, prefix=""):
    props = (node or {}).get("properties")
    if not isinstance(props, dict) or node.get("type") != "object":
        return {prefix} if prefix else set()
    out = set()
    for k, sub in props.items():
        out |= schema_leaves(sub, f"{prefix}.{k}" if prefix else k)
    return out


def waiting_on(out, sid):
    """The ids a step's `WAITING on a, b, …` line names, as a set (None when the step is not WAITING)."""
    for ln in out.splitlines():
        ln = ln.strip()
        if ln.startswith(f"{sid} [") and ": WAITING on " in ln:
            return {x.strip() for x in ln.split(": WAITING on ", 1)[1].split(",") if x.strip()}
    return None


def shape_problems(m):
    """The manifest's safety nets (round 2, bdb-suite-3; the brief: never cut `after` on onboarding-bh or on the doa
    sign-offs). Returns the list of what is wrong; empty when every net is in place."""
    by_id = {s["id"]: s for s in m["steps"]}
    signs = {s["id"] for s in m["steps"] if s["kind"] == "signoff"}
    out = []
    if len(signs) != 30:
        out.append(f"expected 30 signoff steps, found {len(signs)}")
    if set((by_id.get("onboarding-bh") or {}).get("after") or []) != signs:
        out.append("onboarding-bh.after is not exactly every signoff step")
    for sid in ("sign-doa-policy", "sign-doa-model-risk"):
        if (by_id.get(sid) or {}).get("after") != ["fx-bhd"]:
            out.append(f"{sid}.after is not ['fx-bhd']")
    patches = [s for s in m["steps"] if s["kind"] == "pack-patch"]
    if {s.get("type") for s in patches} != set(PATCHED):
        out.append(f"the pack-patch types are {sorted(s.get('type') for s in patches)}, not {sorted(PATCHED)}")
    for s in patches:
        if s.get("base") != {"code": PATCHED.get(s.get("type")), "version": 1}:
            out.append(f"{s['id']}.base is {s.get('base')}, not {{code: {PATCHED.get(s.get('type'))}, version: 1}}")
    return out


def whole_payload_collisions(resolved):
    """Two whole-payload `master` steps of one stage resolving to the same (type, recordKey, jurisdiction) supersede
    each other and never converge (round 2, cba-content-2). Returns [(stage, key, [ids])]."""
    groups = {}
    for s in resolved["steps"]:
        if s.get("kind") != "master":
            continue
        for stage in s.get("stages", AO.STAGES):
            groups.setdefault((stage, s.get("type"), str(s.get("recordKey")), s.get("jurisdiction")), []).append(s["id"])
    return [(k[0], k[1:], ids) for k, ids in groups.items() if len(ids) > 1]


def test_inputs(broker_host="localhost", data_host=DATA_HOST):
    return {"fx": {"bhd": 221.0},
            "broker": {"baseUrl": f"http://{broker_host}:1", "host": broker_host, "buyerId": "BDB-UAT-BUYER-1"},
            "data": {"baseUrl": f"http://{data_host}:1/{DATA_PREFIX}", "host": data_host}}


def static_checks():
    print("== S1. the manifest validates, the perf targets are valid, the regression entry is one script ==")
    c, o = tool("--validate", MANIFEST, manifest=None)
    check("S1. apply_overlay --validate on the manifest exits 0", c == 0, o[-300:])
    p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "perf_load_suite.py"), "--selftest",
                        "--targets", PERF], cwd=ROOT, capture_output=True, text=True, timeout=300)
    check("S1. perf_load_suite --selftest --targets client/bdb/perf-targets.json exits 0", p.returncode == 0,
          (p.stdout + p.stderr)[-300:])
    try:
        reg = json.load(open(REGRESSION, encoding="utf-8"))
    except (OSError, ValueError) as e:
        reg = str(e)
    check("S1. regression.json is one entry {name, script, description} whose script exists",
          isinstance(reg, list) and len(reg) == 1 and set(reg[0]) == {"name", "script", "description"}
          and reg[0]["name"] == "e2e_bdb_overlay" and os.path.isfile(os.path.join(ROOT, reg[0]["script"]))
          and reg[0]["script"].startswith("client/bdb/"), reg)

    print("== S2. every $input is declared, every $file is under content/ ==")
    m = json.load(open(MANIFEST, encoding="utf-8"))
    schema = json.load(open(SCHEMA, encoding="utf-8"))
    used, declared = input_keys(m, set()), schema_leaves(schema)
    check("S2. the manifest's $input keys equal the leaf keys inputs.schema.json declares", used == declared,
          {"used": sorted(used), "declared": sorted(declared)})
    refs = file_refs(m, set())
    check("S2. every $file names content/… and exists", refs and all(
        r.startswith("content/") and os.path.isfile(os.path.join(CLIENT, "overlay", r)) for r in refs), sorted(refs))

    probs = shape_problems(m)
    check("S2. the safety nets are in place: onboarding-bh after every signoff, both doa sign-offs after fx-bhd, every "
          "pack-patch based on its line's v1", not probs, probs)
    # The mutation proof, kept in the suite: each cut net must be reported.
    for label, mutate in (
            ("onboarding-bh.after cut to ['fx-bhd']", lambda x: x["onboarding-bh"].__setitem__("after", ["fx-bhd"])),
            ("sign-doa-model-risk.after removed", lambda x: x["sign-doa-model-risk"].pop("after")),
            ("patch-pricing-islamic based on v2", lambda x: x["patch-pricing-islamic"]["base"].__setitem__("version", 2))):
        mm = json.loads(json.dumps(m))
        mutate({s["id"]: s for s in mm["steps"]})
        check(f"S2. mutation proof: a manifest with {label} fails the safety-net check", bool(shape_problems(mm)),
              shape_problems(mm))

    try:
        ok = whole_payload_collisions(AO.load(MANIFEST, test_inputs()))
        same = whole_payload_collisions(AO.load(MANIFEST, test_inputs("127.0.0.1", "127.0.0.1")))
    except AO.Invalid as e:
        ok = same = str(e)
    check("S2. with distinct broker / data hosts no two whole-payload master steps of a stage write one record",
          ok == [], ok)
    check("S2. with broker.host == data.host the two egress steps collide (why the schema says the hosts must differ)",
          isinstance(same, list) and any(set(ids) == {"broker-egress-uat", "data-egress-uat"} for _, _, ids in same),
          same)
    return m


# ------------------------------------------------------------------------------------------------ the run

def run():
    t_start = time.monotonic()
    manifest = static_checks()
    sign_ids = [s["id"] for s in manifest["steps"] if s["kind"] == "signoff"]
    receipt = os.path.join(Ctx.work, "receipts", "uat.json")
    os.makedirs(os.path.dirname(receipt))
    rates = fx_rates()
    usd = rates.get("USD")
    bhd = round(usd * 2.6596, 4) if isinstance(usd, (int, float)) and usd > 0 else 221.0
    inputs = os.path.join(Ctx.work, "inputs.json")
    broker_port = Ctx.broker_stub.server.server_address[1]
    with open(inputs, "w") as fh:
        json.dump({"fx": {"bhd": bhd},
                   "broker": {"baseUrl": f"http://localhost:{broker_port}", "host": "localhost",
                              "buyerId": "BDB-UAT-BUYER-1"},
                   "data": {"baseUrl": f"http://{DATA_HOST}:{Ctx.data_stub.port}/{DATA_PREFIX}",
                            "host": DATA_HOST}}, fh)

    print("== before: the state the overlay must change, and what it must not ==")
    canon_before = canon_snapshot()
    cp = H.make_counterparty(Ctx.stack, f"Overlay Probe Steel {int(time.time()) % 100000}",
                             f"U{int(time.time()) % 10**8:08d}")
    probe = make_probe_deal(cp, 25_000_000)
    # The mutation proof: a planted refusal (the rating confirmed by rm.user, who holds no confirming authority)
    # must abort the probe, never pass as an all-null snapshot.
    try:
        make_probe_deal(cp, 1_000_000, confirmer="rm.user")
        planted = "no refusal"
    except Abort as e:
        planted = str(e)
    check("8. mutation proof: a probe deal whose rating confirm is refused aborts naming the step",
          "rating confirm was refused" in planted, planted)
    probe_before = H.figures_of_record(Ctx.stack, probe)
    pv = probe_values(probe)
    check("8. the IN-RBI probe deal is rated (a grade, confirmed), capitalised (an RWA) and priced (a rate) before "
          "the run", pv["finalGrade"] is not None and pv["confirmed"] is True and pv["recommendedRate"] is not None
          and pv["rwa"] is not None, pv)
    for jur in CANON_JURISDICTIONS:
        empty = [t for t in CANON_TYPES if not canon_before[f"{jur}/{t}"]]
        check(f"8. every canon type answers at least one version for {jur} (a misspelt type would answer none)",
              not empty, empty)
    ft_before = (active_master("CODE_VALUE", "FACILITY_TYPE") or {}).get("payload") or {}
    dl_before = active_master("DOCUMENT_LANGUAGE", "ar")
    srp_before = active_master("SHARIA_REVIEW_POLICY", BH)
    ja = active_master("JURISDICTION_AVAILABILITY", BH)
    check("3. before any run JURISDICTION_AVAILABILITY/BH-CBB reads {onboarding: false}",
          ja is not None and ja.get("payload") == {"onboarding": False}, ja)
    check("11. before the run DOCUMENT_LANGUAGE/ar reads active: false",
          dl_before is not None and (dl_before.get("payload") or {}).get("active") is False, dl_before)
    check("12. before the run there is no SHARIA_REVIEW_POLICY/BH-CBB (decision reads its built-in default)",
          srp_before is None, srp_before)
    check("5. before the run BHD is not on the FX table", "BHD" not in rates, sorted(rates))
    provs = must(*call("GET", "/counterparty/api/external-data/providers", who="config.admin"), "provider registry")
    check("13. before the run no BDB_UAT_ data provider is in the registry, and no BH domain's provider is callable",
          not any(str(p.get("providerCode", "")).startswith("BDB_UAT_") for p in provs)
          and not any(p.get("callable") for p in provs if p.get("domain") in DATA_DOMAINS),
          [(p.get("providerCode"), p.get("callable")) for p in provs if p.get("domain") in DATA_DOMAINS])

    print("== 1. --plan writes nothing; the receipt is the only file it writes ==")
    marks, tree, files = audit_marks(), tree_state(), files_under(Ctx.work)
    c, o = tool("--plan", "--inputs", inputs, "--receipt", receipt, who="config.admin")
    check("1. --plan exits 0", c == 0, o[-300:])
    check("1. --plan leaves every audit trail unchanged", audit_marks() == marks, marks)
    check("1. the receipt is the only file --plan wrote", tree_state() == tree
          and files_under(Ctx.work) == sorted(files + [os.path.join("receipts", "uat.json")]), files_under(Ctx.work))
    r = json.load(open(receipt))
    check("1. the receipt records each pack-patch's base v1 with head 0", all(
        (r["steps"].get(s, {}).get("base") or {}).get("version") == 1 and r["steps"][s].get("head") == 0
        for s in ("patch-workflow-sharia", "patch-pricing-islamic", "patch-capital-islamic",
                  "patch-exposure-release")), {k: v for k, v in r["steps"].items() if k.startswith("patch-")})

    print("== the treasury-maker proposes BHD ==")
    c, o = role_run("treasury-maker", receipt, inputs)
    check("the treasury-maker's run exits 0 and proposes BHD", c == 0 and "PROPOSED" in step_line(o, "fx-bhd"),
          step_line(o, "fx-bhd"))

    print("== the maker's first run ==")
    c, o = role_run("maker", receipt, inputs)
    check("the maker's first run exits 0", c == 0, o[-400:])
    check("2/3. onboarding-bh is WAITING on exactly every signoff step in the maker's first run",
          waiting_on(o, "onboarding-bh") == set(sign_ids), sorted((waiting_on(o, "onboarding-bh") or set())
                                                              ^ set(sign_ids)))
    ja = active_master("JURISDICTION_AVAILABILITY", BH)
    check("3. after the maker's first run BH-CBB still reads {onboarding: false}, nothing pending for it",
          ja is not None and ja.get("payload") == {"onboarding": False}
          and not pending_for("JURISDICTION_AVAILABILITY", BH), ja)
    c, o = tool("--check", "--inputs", inputs, "--receipt", receipt, who="config.admin")
    check("2. --check exits 3 after the maker's first run (onboarding-bh WAITING, records pending, packs unsigned)",
          c == 3 and "onboarding-bh [master]: DRIFT" in o, o[-300:])

    print("== 5. the first policy-signer run, with the FX proposal still pending ==")
    c, o = role_run("policy-signer", receipt, inputs)
    check("the policy signer's first run exits 0", c == 0, o[-400:])
    check("5. sign-doa-policy is WAITING on fx-bhd", step_line(o, "sign-doa-policy").endswith("WAITING on fx-bhd"),
          step_line(o, "sign-doa-policy"))
    doa = {p["version"]: p for p in line(BH, "DOA_MATRIX")}.get(1, {})
    check("5. the DOA_MATRIX v1 carries no policy signature", not doa.get("policySignedOffBy"),
          doa.get("policySignedOffBy"))
    others = [s for s in sign_ids if s.endswith("-policy") and s != "sign-doa-policy"]
    check("5. every other policy sign-off is recorded", all("SIGNED" in step_line(o, s) for s in others),
          [step_line(o, s) for s in others if "SIGNED" not in step_line(o, s)])

    print("== the treasury-checker approves BHD ==")
    c, o = role_run("treasury-checker", receipt, inputs)
    check("the treasury-checker's run exits 0 and approves the proposal",
          c == 0 and "APPROVED" in step_line(o, "fx-bhd"), step_line(o, "fx-bhd"))
    got = fx_rates().get("BHD")
    check("5. BHD is on GET /limits/api/limits/eod/fx at the input rate",
          isinstance(got, (int, float)) and abs(got - bhd) < 1e-6, (got, bhd))

    print("== the second policy-signer run ==")
    c, o = role_run("policy-signer", receipt, inputs)
    check("the policy signer's second run exits 0 and signs DOA_MATRIX",
          c == 0 and "SIGNED" in step_line(o, "sign-doa-policy"), step_line(o, "sign-doa-policy"))
    doa = {p["version"]: p for p in line(BH, "DOA_MATRIX")}.get(1, {})
    check("5. the DOA_MATRIX policy signature is recorded after BHD", doa.get("policySignedOffBy") == "policy.officer",
          doa.get("policySignedOffBy"))

    print("== the model-risk signer: previews, acks and the activating sign-offs ==")
    c, o = role_run("model-risk-signer", receipt, inputs)
    check("the model-risk signer's run exits 0", c == 0, o[-600:])
    for a in ("ack-rating-pd", "ack-npa-staging"):
        check(f"{a} is ACKNOWLEDGED before its model-risk sign-off", "ACKNOWLEDGED" in step_line(o, a),
              step_line(o, a))

    print("== the master-checker's first run ==")
    c, o = role_run("master-checker", receipt, inputs)
    check("the master-checker's first run exits 0 and approves the content", c == 0
          and "APPROVED" in step_line(o, "approve-content"), step_line(o, "approve-content"))

    print("== the maker's second run: onboarding is submitted ==")
    c, o = role_run("maker", receipt, inputs)
    check("the maker's second run exits 0 and submits onboarding-bh",
          c == 0 and "SUBMITTED" in step_line(o, "onboarding-bh"), step_line(o, "onboarding-bh"))
    ja = active_master("JURISDICTION_AVAILABILITY", BH)
    check("3. after the maker's second run the record is pending, not active (still {onboarding: false})",
          ja is not None and ja.get("payload") == {"onboarding": False}
          and len(pending_for("JURISDICTION_AVAILABILITY", BH)) == 1, (ja, pending_for("JURISDICTION_AVAILABILITY", BH)))

    print("== the master-checker's second run: onboarding opens ==")
    c, o = role_run("master-checker", receipt, inputs)
    check("the master-checker's second run exits 0 and approves onboarding",
          c == 0 and "APPROVED" in step_line(o, "approve-onboarding"), step_line(o, "approve-onboarding"))
    ja = active_master("JURISDICTION_AVAILABILITY", BH)
    check("3. JURISDICTION_AVAILABILITY/BH-CBB reads {onboarding: true} with no jurisdiction",
          ja is not None and ja.get("payload") == {"onboarding": True} and not ja.get("jurisdiction")
          and ja.get("status") in (None, "ACTIVE"), ja)
    ae = active_master("JURISDICTION_AVAILABILITY", "AE-CBUAE")
    check("3. AE-CBUAE still reads {onboarding: false}", ae is not None and ae.get("payload") == {"onboarding": False},
          ae)

    print("== 2 / 12. --check exits 0 ==")
    c, o = tool("--check", "--inputs", inputs, "--receipt", receipt, who="config.admin")
    check("2. --check exits 0 after the full run", c == 0, o[-600:])
    check("12. --check covers sharia-review-policy (IN FORCE)", "sharia-review-policy [master]: IN FORCE" in o,
          step_line(o, "sharia-review-policy"))
    connectors()

    print("== 4. the 15 BH-CBB lines ==")
    content = json.load(open(os.path.join(CLIENT, "overlay", "content", "islamic-finance.json"), encoding="utf-8"))
    for typ, code in KEPT.items():
        h = {p["version"]: p for p in line(BH, typ)}
        v1 = h.get(1, {})
        act = [p for p in h.values() if p.get("active")]
        check(f"4. {typ}: {code} v1 is the one active version, signed by policy.officer and model.risk.officer",
              v1.get("code") == code and v1.get("active") is True and len(act) == 1
              and v1.get("policySignedOffBy") == "policy.officer"
              and v1.get("modelRiskSignedOffBy") == "model.risk.officer",
              {k: v1.get(k) for k in ("code", "active", "policySignedOffBy", "modelRiskSignedOffBy")})
    for typ, code in PATCHED.items():
        h = {p["version"]: p for p in line(BH, typ)}
        v1, v2 = h.get(1, {}), h.get(2, {})
        exp = expected_v2(typ, v1.get("payload") or {}, content)
        check(f"4. {typ}: the v2 payload is v1 plus exactly the copied patch, nothing else moved",
              H.canon(v2.get("payload")) == H.canon(exp),
              AO.diff(exp, v2.get("payload") or {}))
        # The mutation proof: a stray op in the step (another key of the same pack moved) must fail that comparison.
        step = next(x for x in manifest["steps"] if x.get("kind") == "pack-patch" and x.get("type") == typ)
        resolved = next(x for x in AO.load(MANIFEST, test_inputs())["steps"] if x["id"] == step["id"])
        stray = json.loads(json.dumps(resolved["ops"])) + [{"op": "set-key", "path": "/bdb_round2_stray",
                                                           "value": 1}]
        check(f"4. {typ}: mutation proof: v1 under the step's ops equals the expectation, and with a stray op it does "
              "not", H.canon(AO.apply_pack_ops(json.loads(json.dumps(v1.get("payload") or {})), resolved["ops"]))
              == H.canon(exp) and H.canon(AO.apply_pack_ops(json.loads(json.dumps(v1.get("payload") or {})), stray))
              != H.canon(exp))
        check(f"4. {typ}: v2 is active, basedOnVersion 0, dual-signed by two different named people, and holds the "
              "patch", v2.get("active") is True and v2.get("basedOnVersion") == 0 and v2.get("code") == code
              and v2.get("policySignedOffBy") == "policy.officer"
              and v2.get("modelRiskSignedOffBy") == "model.risk.officer" and v2.get("createdBy") == "config.admin",
              {k: v2.get(k) for k in ("version", "code", "active", "basedOnVersion", "policySignedOffBy",
                                      "modelRiskSignedOffBy", "createdBy")})
        check(f"4. {typ}: v1 is unsigned and inactive", v1.get("code") == code and not v1.get("active")
              and not v1.get("policySignedOffBy") and not v1.get("modelRiskSignedOffBy") and len(h) == 2,
              {k: v1.get(k) for k in ("active", "policySignedOffBy", "modelRiskSignedOffBy")})
    ad = line(BH, "AUTO_DECISION_POLICY")
    check("4. AUTO_DECISION_POLICY has no active version (never signed by the overlay)",
          ad and not any(p.get("active") for p in ad)
          and not any(p.get("policySignedOffBy") or p.get("modelRiskSignedOffBy") for p in ad),
          [(p.get("version"), p.get("active")) for p in ad])

    print("== 6. the Islamic facility types ==")
    ft = (active_master("CODE_VALUE", "FACILITY_TYPE") or {}).get("payload") or {}
    before_vals, after_vals = ft_before.get("values") or [], ft.get("values") or []
    check("6. every value FACILITY_TYPE held before the run is still there, unchanged, in its order",
          before_vals and after_vals[:len(before_vals)] == before_vals, [v.get("code") for v in after_vals])
    added = {v.get("code"): v for v in after_vals[len(before_vals):]}
    check("6. MURABAHA, IJARA and MUSHARAKA are added, each jurisdictions [\"BH-CBB\"]",
          set(added) == {"MURABAHA", "IJARA", "MUSHARAKA"}
          and all(v.get("jurisdictions") == [BH] for v in added.values()), list(added.values()))
    check("6. every other key of the record is unchanged",
          {k: v for k, v in ft.items() if k != "values"} == {k: v for k, v in ft_before.items() if k != "values"})

    print("== 11 / 12. Arabic documents and the re-review rule ==")
    dl = active_master("DOCUMENT_LANGUAGE", "ar")
    dlp, dlb = (dl or {}).get("payload") or {}, (dl_before or {}).get("payload") or {}
    check("11. DOCUMENT_LANGUAGE/ar reads active: true", dlp.get("active") is True, dlp.get("active"))
    check("11. every other key of DOCUMENT_LANGUAGE/ar is unchanged",
          {k: v for k, v in dlp.items() if k != "active"} == {k: v for k, v in dlb.items() if k != "active"})
    srp = active_master("SHARIA_REVIEW_POLICY", BH)
    check("12. SHARIA_REVIEW_POLICY/BH-CBB is ACTIVE with the copied payload",
          srp is not None and srp.get("payload") == content["masters"][1]["payload"]
          and srp.get("status") in (None, "ACTIVE"), srp)

    print("== 1 (second half). a re-apply of each of the six roles is all SKIPPED ==")
    marks = audit_marks()
    for role in ROLES:
        c, o = role_run(role, receipt, inputs)
        counts = done_counts(o) or {}
        check(f"1. the {role}'s re-run exits 0 and its done: line counts only SKIPPED / SKIPPED_BY_STAGE",
              c == 0 and counts and set(counts) <= {"SKIPPED", "SKIPPED_BY_STAGE"}, counts or o[-200:])
    check("1. the re-runs wrote no audit event", audit_marks() == marks, (marks, audit_marks()))

    print("== 10. the production plan ==")
    marks = audit_marks()
    prod_receipt = os.path.join(Ctx.work, "receipts", "production.json")
    c, o = tool("--plan", "--stage", "production", "--inputs", inputs, "--receipt", prod_receipt, who="config.admin")
    check("10. --plan --stage production exits 0", c == 0, o[-400:])
    check("10. it prints no production refusal", "production refuses" not in o and "SEEDED illustrative" not in o)
    uat_only = [s["id"] for s in manifest["steps"] if s.get("stages") == ["uat"]]
    check("10. every uat-only step is SKIPPED_BY_STAGE (steps 2, 3, 5, 10, 12)",
          uat_only and all("SKIPPED_BY_STAGE" in step_line(o, s) for s in uat_only)
          and set(uat_only) == {s["id"] for s in manifest["steps"]
                                if s["id"].startswith(UAT_ONLY_PREFIXES) or s["id"] in UAT_ONLY},
          [s for s in uat_only if "SKIPPED_BY_STAGE" not in step_line(o, s)])
    prod = [s["id"] for s in manifest["steps"] if "production" in s.get("stages", ["uat", "production"])]
    check("10. its production steps are exactly fx-bhd, facility-types-islamic and approve-content, each SAME",
          prod == PRODUCTION_STEPS and all(step_line(o, s).split(": ", 1)[-1].startswith("SAME") for s in prod),
          [step_line(o, s) for s in prod])
    check("10. no DOCUMENT_LANGUAGE step runs at production",
          not any(s.get("type") == "DOCUMENT_LANGUAGE" and "production" in s.get("stages", ["uat", "production"])
                  for s in manifest["steps"]))
    check("10. the production plan wrote nothing to the stack", audit_marks() == marks)
    prod_inputs = os.path.join(Ctx.work, "production-inputs.json")
    with open(prod_inputs, "w") as fh:
        json.dump({"fx": {"bhd": bhd}}, fh)
    c, o = tool("--plan", "--stage", "production", "--inputs", prod_inputs, "--receipt",
                os.path.join(Ctx.work, "receipts", "production-only-fx.json"), who="config.admin")
    # KNOWN BASE LIMITATION (round 2, cba-content-1): apply_overlay resolves every $input before the stage filter,
    # so a production-shaped inputs file (fx only) is refused. Flip this to exit 0 when base resolves $input by stage.
    check("10. known base limitation: --plan --stage production with an fx-only inputs file exits 2 naming "
          "broker.baseUrl (a production inputs file must carry broker.* / data.* placeholders until base changes)",
          c == 2 and "broker.baseUrl" in o, (c, o[-300:]))
    check("10. the fx-only plan wrote nothing to the stack", audit_marks() == marks)

    print("== 7. a BHD Murabaha probe through the Sharia gate (Tier 2) ==")
    murabaha_probe()

    print("== 8. the IN-RBI / AE-CBUAE canon and the IN-RBI probe are unchanged ==")
    now = canon_snapshot()
    check("8. IN-RBI / AE-CBUAE pack heads byte-identical before and after the whole run", now == canon_before,
          [k for k, v in now.items() if canon_before.get(k) != v])
    probe_after = H.figures_of_record(Ctx.stack, probe)
    check("8. the IN-RBI probe deal's figures of record are byte-identical", probe_after == probe_before,
          [k for k in probe_before if probe_before[k] != probe_after.get(k)])

    print("== 9. the branch guards ==")
    for name, cmd in (("check_client_content", ["scripts/check_client_content.py", "--ref", "client/bdb"]),
                      ("check_overlay_thin", ["scripts/check_overlay_thin.py", "--ref", "client/bdb", "--base",
                                              "origin/product/base"])):
        p = subprocess.run([sys.executable] + cmd, cwd=ROOT, capture_output=True, text=True, timeout=300)
        out = (p.stdout + p.stderr).strip()
        hint = " (exit 2: a ref does not resolve or the clone is shallow; run git fetch origin product/base " \
               "client/bdb)" if p.returncode == 2 else ""
        check(f"9. {name} exits 0", p.returncode == 0, out[-300:] + hint)
    st, summ = H.call(Ctx.stack.url("portfolio"), "GET", "/api/portfolio/summary", actor="portfolio.manager")
    Ctx.shipped_reporting = (summ or {}).get("reportingCurrency") if st == 200 else None
    check("14. without the properties file the book summary states the shipped reporting currency (INR)",
          Ctx.shipped_reporting == "INR", (st, Ctx.shipped_reporting))
    print(f"   suite body wall time: {time.monotonic() - t_start:.0f} s")


def properties_proof():
    """Assertion 14 (Tier 3): a second short boot of config, limit, portfolio and decision, each loading
    client/bdb/deploy/bdb.properties through SPRING_CONFIG_ADDITIONAL_LOCATION. Each boots, and the book summary
    states its reporting currency as BHD. Nothing else is asserted."""
    print("== 14. deploy/bdb.properties loads on a second boot ==")
    env = {"SPRING_CONFIG_ADDITIONAL_LOCATION": "file:" + os.path.abspath(PROPERTIES)}
    stack2 = H.Stack(["limit", "portfolio", "decision"], {}, "client-overlay-props",
                     per_service_env={s: dict(env) for s in ("config", "limit", "portfolio", "decision")})
    try:
        try:
            stack2.start()
            booted = True
        except RuntimeError as e:
            booted = str(e)
        check("14. config, limit, portfolio and decision each boot with the properties file loaded", booted is True,
              booted)
        if booted is True:
            st, summ = H.call(stack2.url("portfolio"), "GET", "/api/portfolio/summary", actor="portfolio.manager")
            check("14. the book summary states its reporting currency as BHD",
                  st == 200 and (summ or {}).get("reportingCurrency") == "BHD", (st, (summ or {}).get("reportingCurrency")))
    finally:
        stack2.stop()


def connectors():
    """Assertion 13 (Tier 3): the broker and the three Bahrain data providers, on the contract stubs."""
    print("== 13. the broker and the Bahrain data providers (uat, on the stubs) ==")
    br = active_master("COMMODITY_BROKER", "BDB_UAT_BROKER")
    eg = active_master("LLM_EGRESS_ALLOWLIST", "localhost")
    check("13. COMMODITY_BROKER/BDB_UAT_BROKER is ACTIVE and approved, and localhost is on the BROKER channel",
          br is not None and (br.get("payload") or {}).get("approved") is True
          and "BROKER" in ((eg or {}).get("payload") or {}).get("channels", []), (br, eg))
    deadline, provs = time.monotonic() + 40, {}
    while time.monotonic() < deadline:   # the egress approvals reach each service within its 10 s cache TTL
        provs = {p.get("providerCode"): p for p in must(*call("GET", "/counterparty/api/external-data/providers",
                                                              who="config.admin"), "provider registry")}
        if all(provs.get(f"BDB_UAT_{d}", {}).get("callable") is True for d in DATA_DOMAINS):
            break
        time.sleep(2)
    for d in DATA_DOMAINS:
        p = provs.get(f"BDB_UAT_{d}", {})
        check(f"13. the registry lists BDB_UAT_{d} approved, egress allowed by the overlay's record, no blocker",
              p.get("approved") is True and not p.get("blockers") and p.get("callable") is True
              and (p.get("egress") or {}).get("allowed") is True and (p.get("egress") or {}).get("source") == "MASTER",
              {k: p.get(k) for k in ("approved", "blockers", "callable", "egress")})
    for d in DATA_DOMAINS:
        rt = active_master("EXTERNAL_DATA_ROUTING", d)
        check(f"13. EXTERNAL_DATA_ROUTING/{d} routes to BDB_UAT_{d} only",
              ((rt or {}).get("payload") or {}).get("order") == [f"BDB_UAT_{d}"], rt)
    suf = int(time.time()) % 99999 + 1
    body = {"legalName": f"Overlay CR Probe {suf} W.L.L.", "legalForm": "PRIVATE_LTD", "registrationNo": f"{suf}-1",
            "jurisdiction": BH, "segment": "MID_CORPORATE", "sector": "STEEL", "country": "BH",
            "presentationCurrency": "BHD", "listedEntity": False, "regulatedFi": False, "pep": False,
            "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": "rm.user"}
    cp = must(*call("POST", "/counterparty/api/counterparties", body, who="rm.user"), "the CR probe counterparty")
    before = len(Ctx.data_stub.hits(prefix=DATA_PREFIX))
    st, b = call("POST", f"/counterparty/api/external-data/counterparties/{cp['id']}/BH_CR_REGISTRY/fetch", {},
                 who="analyst.user")
    rec = (b or {}).get("record") or {}
    check("13. one BH_CR_REGISTRY fetch for a BH-CBB counterparty lands a record from the UAT provider",
          st == 200 and (b or {}).get("outcome") == "LANDED" and rec.get("providerCode") == "BDB_UAT_BH_CR_REGISTRY",
          (st, json.dumps(b, default=str)[:400]))
    check("13. the stub received exactly that one call", len(Ctx.data_stub.hits(prefix=DATA_PREFIX)) == before + 1,
          Ctx.data_stub.hits(prefix=DATA_PREFIX)[-1:])


GRADES = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]      # decision Authorities' grade order
AUTHORITIES = ["RM_HEAD", "CREDIT_OFFICER", "CREDIT_COMMITTEE", "BOARD_COMMITTEE"]   # and its authority order
COMMITTEE_CLASS = {"CREDIT_COMMITTEE", "BOARD_COMMITTEE"}


def routing_on_ladder(d):
    """Round 2 (bdb-suite-6): the BHD Murabaha's route is pinned to the seeded BH-CBB ladder, so a routing change
    (for example U2 lane a's DoA org placement after a forward merge) shows here, not only a refusal would."""
    basis = d.get("routingBasis") or {}
    if isinstance(basis, str):
        basis = json.loads(basis)
    check("7. the route used the overlay-signed BH-CBB DOA_MATRIX cbb_doa_matrix_illustrative v1",
          d.get("doaPackCode") == KEPT["DOA_MATRIX"] and d.get("doaPackVersion") == 1,
          (d.get("doaPackCode"), d.get("doaPackVersion")))
    check("7. the route is on the deal's 2,000,000 BHD in the matrix's own currency, with no FX conversion (a BHD deal "
          "under a BHD matrix pins no fxSnapshot)",
          d.get("routedExposure") == 2_000_000 and basis.get("matrixCurrency") == "BHD"
          and basis.get("dealCurrency") == "BHD" and "fxSnapshot" not in basis,
          (d.get("routedExposure"), {k: basis.get(k) for k in ("matrixCurrency", "dealCurrency", "fxSnapshot")}))
    doa = {p["version"]: p for p in line(BH, "DOA_MATRIX")}.get(1, {})
    levels = (doa.get("payload") or {}).get("levels") or []
    grade, amount = d.get("finalGrade"), d.get("routedExposure")
    base = "BOARD_COMMITTEE"
    for lv in levels:
        if lv.get("sectors") or lv.get("segments") or lv.get("min_amount_band") or lv.get("max_amount_band"):
            continue   # a scoped level (none is seeded); the ladder below is the unscoped one
        if amount is not None and grade in GRADES and amount <= lv["max_amount"] \
                and GRADES.index(grade) <= GRADES.index(lv["min_grade"]):
            base = lv["authority"]
            break
    escalated = bool(d.get("deviations")) or d.get("belowHurdle") or d.get("ratingEscalated") \
        or ((basis.get("exposureNorms") or {}).get("escalation") or {}).get("lifted") is True
    got = d.get("requiredAuthority")
    check(f"7. the required authority is the seeded ladder's for {amount} BHD at grade {grade} ({base}), or above it "
          "only with a stated escalation",
          got == base if not escalated else (got in AUTHORITIES and AUTHORITIES.index(got) > AUTHORITIES.index(base)),
          {"requiredAuthority": got, "ladder": base, "escalated": escalated, "ruleApplied": d.get("ruleApplied")})
    check("7. the decision mode follows the authority (COMMITTEE for a committee-class tier, else SINGLE_SIGNATORY)",
          d.get("decisionMode") == ("COMMITTEE" if got in COMMITTEE_CLASS else "SINGLE_SIGNATORY"),
          (got, d.get("decisionMode")))


def murabaha_probe():
    st, roles = call("GET", "/config/api/masters/ACTOR_ROLE", who="config.admin")
    holders = [x.get("recordKey") for x in (roles or []) if isinstance(x, dict)
               and "SHARIA_BOARD" in ((x.get("payload") or {}).get("roles") or [])]
    check("7. the seed gives no one SHARIA_BOARD", st == 200 and not holders, holders)
    for who in SCHOLARS:
        rec = active_master("ACTOR_ROLE", who)
        if rec is None:
            raise Abort(f"ACTOR_ROLE/{who} could not be read")
        payload = json.loads(json.dumps(rec.get("payload") or {}))
        payload["roles"] = list(payload.get("roles") or []) + ["SHARIA_BOARD"]
        made = must(*call("POST", "/config/api/masters/ACTOR_ROLE",
                          {"recordKey": who, "jurisdiction": rec.get("jurisdiction"), "payload": payload,
                           "comment": "the bank's ACCESS_ADMIN grants SHARIA_BOARD (suite fixture)"},
                          who="config.admin"), f"grant SHARIA_BOARD to {who}")
        must(*call("POST", f"/config/api/masters/records/{made['id']}/approve?comment=scholar", who="config.checker"),
             f"approve the SHARIA_BOARD grant of {who}")
        after = (active_master("ACTOR_ROLE", who) or {}).get("payload") or {}
        check(f"7. {who}'s ACTOR_ROLE keeps every key it held and gains SHARIA_BOARD",
              after == payload and {k: v for k, v in after.items() if k != "roles"}
              == {k: v for k, v in (rec.get("payload") or {}).items() if k != "roles"}, after)
    for svc in ("decision", "workflow"):
        H.call(Ctx.stack.url(svc), "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")

    F.g = bearer_g
    F.bind(Ctx.stack, check)
    cp = F.make_party("OverlayProbe")
    ref = F.make_app(cp, "MURABAHA", 2_000_000, tenor=12)
    F.rate_and_capital(ref)
    F.price_accept(ref)
    st, b = F.route(ref)
    check("7. routing the BHD Murabaha before its Sharia review is 409 SHARIA_APPROVAL_REQUIRED",
          st == 409 and "SHARIA_APPROVAL_REQUIRED" in F.msg(b), (st, F.msg(b)[:300]))
    figs = F.figures(ref)
    st, b = F.convene(ref, actor="credit.ops")
    check("7. credit.ops convenes the Sharia board", st == 200, (st, F.msg(b)[:300]))
    st, b = F.opine(ref, SCHOLARS[0])
    check(f"7. {SCHOLARS[0]} gives the first opinion", st == 200, (st, F.msg(b)[:300]))
    st, b = F.route(ref)
    v = F.verdict(ref)
    check("7. after ONE opinion routing is still 409 and the verdict IN_REVIEW",
          st == 409 and "SHARIA" in F.msg(b) and v.get("status") == "IN_REVIEW", (st, F.msg(b)[:200], v.get("status")))
    st, b = F.opine(ref, SCHOLARS[1])
    check(f"7. {SCHOLARS[1]} gives the second opinion", st == 200, (st, F.msg(b)[:300]))
    v = F.verdict(ref)
    check("7. after the second opinion the verdict is APPROVED", v.get("status") == "APPROVED", v.get("status"))
    st, d = F.route(ref)
    sb = F.sharia_basis(d) if st == 200 else {}
    approvers = sorted(str(a).lower() for a in (sb.get("approvers") or []))
    check("7. the route is then 200 with routingBasis.sharia APPROVED, approved by the two scholars",
          st == 200 and sb.get("status") == "APPROVED" and approvers == sorted(SCHOLARS),
          (st, F.msg(d)[:400] if st != 200 else sb))
    if st != 200:
        print(f"   FINDING: the uat stage does not route a BHD Murabaha: {st} {F.msg(d)[:400]}")
    else:
        routing_on_ladder(d)
    check("7. the probe's rating, pricing and capital are byte-identical from before the convene to after the route",
          F.figures(ref) == figs)


def main():
    t0 = time.monotonic()
    Ctx.work = tempfile.mkdtemp(prefix="client-overlay-")
    stack = None
    try:
        Ctx.data_stub = DATA_STUB.Stub(host=DATA_HOST)
        Ctx.broker_stub = BROKER_STUB.Stub()
        stack = H.Stack(["counterparty", "origination", "risk", "decision", "portfolio", "limit", "workflow",
                         "gateway"], {}, "client-overlay",
                        per_service_env={"gateway": {"HELIX_AUTH_MODE": "ENFORCED",
                                                     "HELIX_AUTH_ALLOW_DEV_SECRET": "true"},
                                         "decision": {"HELIX_BROKER_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}})
        Ctx.stack = stack
        stack.start()
        Ctx.gw = stack.url("gateway")
        st, mode = call("GET", "/auth/mode")
        if not (st == 200 and (mode or {}).get("mode") == "ENFORCED"):
            raise Abort(f"the private gateway is not ENFORCED: {st} {mode}")
        print(f"== e2e_bdb_overlay: private ENFORCED gateway {Ctx.gw} ==", flush=True)
        waited = settled(os.path.join(stack.data_dir, "config.db"))
        if waited is None:
            raise Abort("config-service's store was still moving after 120 s (the seeders did not settle)")
        check("config-service's store settled before the first read", True, waited)
        for user in sorted(set(ROLES.values()) | set(DEAL_PEOPLE) | set(SCHOLARS)):
            Ctx.tokens[user] = login(user)
        run()
    except Abort as e:
        print(f"ERROR: {e}")
        check("the suite ran to completion", False, str(e))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        if stack:
            stack.stop()
        for stub in (Ctx.data_stub, Ctx.broker_stub):
            if stub:
                stub.stop()
    try:
        if stack and Ctx.shipped_reporting is not None:
            properties_proof()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the properties boot ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        shutil.rmtree(Ctx.work, ignore_errors=True)
    print(f"   wall time: {time.monotonic() - t0:.0f} s")
    print(f"\n== e2e_bdb_overlay: {R.passed} passed, {R.failed} failed ==")
    return 0 if R.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
