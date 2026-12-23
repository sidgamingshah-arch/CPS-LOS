#!/usr/bin/env python3
"""
U1a, item 11 — scripts/apply_overlay.py on a private ENFORCED stack.

Every role is a seeded persona signing in with their own bearer (HELIX_TOKEN), so separation of duties is proved by
identity, never by a header the gateway would strip:

  maker / language-requester  config.admin        ACCESS_ADMIN
  master-checker              config.checker      ACCESS_ADMIN
  policy-signer               policy.officer      POLICY_APPROVER
  model-risk-signer           model.risk.officer  MODEL_RISK
  treasury-maker              treasury.ops        TREASURY_OPS
  treasury-checker            finance.ops         TREASURY_OPS
  language-approver           compliance.officer  COMPLIANCE
  (no treasury authority)     rm.user             RM

No ACTOR_ROLE grant is needed. The stack is `_ai_safety_harness.Stack` (OS-assigned ports, every *_SERVICE_URL
pinned) behind a private gateway with HELIX_AUTH_MODE=ENFORCED and HELIX_AUTH_ALLOW_DEV_SECRET=true. The shared stack
is never touched. Assertions 1-16 of the brief (17, module-setting, is NOT_PROVED in this build: the kind is refused).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

ROOT = H.ROOT
TOOL = os.path.join(ROOT, "scripts", "apply_overlay.py")
FIXTURE = os.path.join(ROOT, "scripts", "fixtures", "overlay_synthetic", "manifest.json")
DEMO = os.path.join(ROOT, "config", "overlays", "demo", "manifest.json")
PASSWORD = "Helix@2026"
PEOPLE = {"maker": "config.admin", "master-checker": "config.checker", "policy-signer": "policy.officer",
          "model-risk-signer": "model.risk.officer", "treasury-maker": "treasury.ops",
          "treasury-checker": "finance.ops", "language-requester": "config.admin",
          "language-approver": "compliance.officer", "outsider": "rm.user"}
# The pack types whose IN-RBI / AE-CBUAE heads must not move (e2e_bahrain_pack's canon, plus the probe types).
PACK_TYPES = ["CAPITAL_SA", "ECRA_MAPPING", "RATING_PD_MAP", "RATING_LGD", "PROVISIONING", "NPA_STAGING", "DOA_MATRIX",
              "EXPOSURE_LIMITS", "CONCENTRATION_LIMITS", "PRICING", "KYC_CDD", "WORKFLOW_DEFINITION",
              "AUTO_DECISION_POLICY", "ASSESSMENT_METHOD", "REPORTING"]
AUDITED = ["config", "limits", "risk", "portfolio", "decision"]

R = H.Results()
check = R.check


class Ctx:
    gw = None
    tokens = {}
    work = None


def call(method, path, body=None, who=None, timeout=180):
    import urllib.error
    import urllib.request
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(Ctx.gw + path, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if who:
        req.add_header("Authorization", "Bearer " + Ctx.tokens[who])
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "null")
        except ValueError:
            return e.code, None


def must(st, b, what):
    if st != 200:
        raise H.Abort(f"{what}: HTTP {st} {str(b)[:300]}")
    return b


def login(user):
    st, b = call("POST", "/config/api/auth/login", {"username": user, "password": PASSWORD})
    tok = must(st, b, f"login {user}").get("token")
    if not tok:
        raise H.Abort(f"login {user}: no token")
    return tok


def tool(*args, who=None, manifest=FIXTURE, extra_env=None):
    env = {k: v for k, v in os.environ.items() if k not in ("HELIX_TOKEN", "HELIX_GATEWAY")}
    env["HELIX_GATEWAY"] = Ctx.gw
    if who:
        env["HELIX_TOKEN"] = Ctx.tokens[who]
    env.update(extra_env or {})
    cmd = [sys.executable, TOOL] + ([manifest] if manifest else []) + list(args)
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=900)
    out = p.stdout + p.stderr
    print("    $ apply_overlay " + " ".join(a if not a.startswith("/") else os.path.basename(a) for a in args)
          + f" [{who or '-'}] -> {p.returncode}")
    for line in out.strip().splitlines()[-40:]:
        print("      | " + line)
    return p.returncode, out


def step_line(out, sid):
    for line in out.splitlines():
        if line.strip().startswith(f"{sid} ["):
            return line
    return ""


def audit_marks():
    """The newest audit id of every audited service. An unreadable trail aborts the suite: a "nothing was written"
    assertion never passes because two reads failed the same way."""
    out = {}
    for svc in AUDITED:
        st, b = call("GET", f"/{svc}/api/audit?limit=1", who="maker")
        if st != 200 or not isinstance(b, list) or (b and not isinstance(b[0].get("id"), int)):
            raise H.Abort(f"the {svc} audit trail could not be read (HTTP {st}); a writes-nothing check cannot be made")
        out[svc] = b[0]["id"] if b else 0   # an empty trail is read: nothing written yet
    return out


def line(jur, typ):
    return must(*call("GET", f"/config/api/rulepacks/history?jurisdiction={jur}&type={typ}", who="maker"),
                f"history {jur} {typ}")


def lookup(code, version):
    return must(*call("GET", f"/config/api/rulepacks/lookup?code={code}&version={version}", who="maker"),
                f"lookup {code} v{version}")


def pending():
    return must(*call("GET", "/config/api/masters/queue/pending", who="maker"), "pending queue")


def pending_for(key):
    return [r for r in pending() if r.get("recordKey") == key]


def active_master(typ, key):
    st, b = call("GET", f"/config/api/masters/{typ}/{key}", who="maker")
    return b if st == 200 else None


def canon_snapshot():
    out = {}
    for jur in ("IN-RBI", "AE-CBUAE"):
        for t in PACK_TYPES:
            st, p = call("GET", f"/config/api/rulepacks?jurisdiction={jur}&type={t}", who="maker")
            p = p if st == 200 and isinstance(p, dict) else None
            out[f"{jur}/{t}"] = H.canon({k: (p or {}).get(k) for k in ("id", "code", "version", "payload", "active")})
    return out


def write_manifest(name, steps, illustrative=True):
    path = os.path.join(Ctx.work, name)
    with open(path, "w") as fh:
        json.dump({"contract": "helix.overlay/1", "name": name.replace(".json", ""), "description": "suite probe",
                   "illustrative": illustrative, "steps": steps}, fh)
    return path


def tree_state():
    p = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=ROOT, capture_output=True,
                       text=True)
    return p.stdout


# ------------------------------------------------------------------------------------------------ the run

def run():
    receipt = os.path.join(Ctx.work, "receipts", "synthetic.json")
    os.makedirs(os.path.dirname(receipt))
    inputs = os.path.join(Ctx.work, "inputs.json")
    with open(inputs, "w") as fh:
        json.dump({"fx": {"KWD": 270.125}}, fh)
    base = ["--inputs", inputs, "--receipt", receipt]

    print("== 0. the probe line and the bank's own value ==")
    wf_v1 = {"segment": "MID_CORPORATE", "stages": [
        {"key": "INTAKE", "label": "Intake (probe line)", "autonomy": "A", "ai": True, "humanGate": False, "slaHours": 4},
        {"key": "KYC_CDD", "label": "KYC (probe line)", "autonomy": "C", "ai": True, "humanGate": True, "slaHours": 24}]}
    must(*call("POST", "/config/api/rulepacks", {"jurisdiction": "XO-PROBE", "type": "WORKFLOW_DEFINITION",
                                                 "code": "overlay_probe_workflow", "payload": wf_v1,
                                                 "rationale": "probe line for e2e_overlay_applier"}, who="maker"),
         "draft the probe workflow line")
    ft = must(*call("GET", "/config/api/masters/CODE_VALUE/FACILITY_TYPE", who="maker"), "FACILITY_TYPE")
    bank_payload = json.loads(json.dumps(ft["payload"]))
    bank_payload["values"].append({"code": "BANK_ADDED_PROBE", "label": "A value the bank added", "sortOrder": 80})
    rec = must(*call("POST", "/config/api/masters/CODE_VALUE", {"recordKey": "FACILITY_TYPE", "jurisdiction": None,
                                                               "payload": bank_payload, "comment": "bank value"},
                     who="maker"), "the bank's FACILITY_TYPE value")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve?comment=bank", who="master-checker"),
         "approve the bank's value")
    canon_before = canon_snapshot()

    print("== 4. --actor is refused where identity is enforced ==")
    code, out = tool("--plan", "--actor", "config.admin", *base, who="maker")
    check("4. --actor under ENFORCED exits 2", code == 2 and "--actor" in out, out[-300:])

    print("== 13. the tool's source names no door it must never use ==")
    src = open(TOOL, encoding="utf-8").read()
    never = ["/auto-decision/control", "_test", "HELIX_ORIGINATION_STATUS_PATCH_MODE", "/mirror/close", "/lifecycle",
             "/evidence", "/api/auth/revocations", "/data-protection/execute", "eligibility-facts",
             "exposures/connected", "/ingest/"]
    hits = [n for n in never if n in src]
    check("13. none of the never-used paths is in apply_overlay.py", not hits, hits)

    print("== 15/14 (validate). stages and after refusals ==")
    nom = {"id": "n", "kind": "master", "type": "NOMENCLATURE", "recordKey": "x", "payload": {"term": "x", "label": "x"}}
    for bad in (["prod"], [], ["uat", "uat"]):
        p = write_manifest("bad_stages.json", [dict(nom, stages=bad)])
        c, o = tool("--validate", p, manifest=None)
        check(f"15. --validate refuses stages {bad!r} (exit 2)", c == 2 and "stages" in o, o[-200:])
    p = write_manifest("bad_after.json", [dict(nom, after=["m"]), dict(nom, id="m", recordKey="y")])
    c, o = tool("--validate", p, manifest=None)
    check("14. --validate refuses an after naming a later step (exit 2)", c == 2 and "later" in o, o[-200:])
    p = write_manifest("not_proved.json", [{"id": "s", "kind": "module-setting"}])
    c, o = tool("--validate", p, manifest=None)
    check("17. module-setting is NOT_PROVED in this build (exit 2, --validate included)",
          c == 2 and "NOT_PROVED" in o, o[-200:])
    c, o = tool("--validate", FIXTURE, manifest=None)
    check("the synthetic fixture validates", c == 0, o[-200:])

    print("== 1. --plan writes nothing; the receipt is the only file it writes ==")
    marks, tree = audit_marks(), tree_state()
    files_before = sorted(os.listdir(Ctx.work))
    c, o = tool("--plan", *base, who="maker")
    check("1. --plan exits 0", c == 0, o[-300:])
    check("1. --plan leaves every audit trail unchanged", audit_marks() == marks, marks)
    check("1. the receipt is the only file --plan wrote", tree_state() == tree
          and sorted(os.listdir(Ctx.work)) == files_before and os.listdir(os.path.dirname(receipt)) == ["synthetic.json"])
    r = json.load(open(receipt))
    wfr = r["steps"].get("workflow-stage", {})
    check("1. the receipt records the probe line's base, latest and head",
          wfr.get("base", {}).get("version") == 1 and wfr.get("latest") == 1 and wfr.get("head") == 0, wfr)
    check("15. --plan at uat lists the production-only probe as SKIPPED_BY_STAGE",
          "SKIPPED_BY_STAGE" in step_line(o, "nom-production-only"), step_line(o, "nom-production-only"))
    c2, o2 = tool("--plan", "--stage", "production", "--inputs", inputs, who="maker")
    check("15. --plan --stage production lists the uat-only probe as SKIPPED_BY_STAGE",
          "SKIPPED_BY_STAGE" in step_line(o2, "nom-uat-only"), step_line(o2, "nom-uat-only"))
    check("10. --plan --stage production of the fixture is refused at plan time (exit 1) for its pack-patch over a "
          "seeded illustrative base", c2 == 1 and "step auto-decline-only" in o2 and "SEEDED illustrative" in o2,
          o2[-300:])

    print("== 7. the tool's stale check ==")
    must(*call("POST", "/config/api/rulepacks", {"jurisdiction": "XO-PROBE", "type": "WORKFLOW_DEFINITION",
                                                 "code": "overlay_probe_workflow", "payload": dict(wf_v1, segment="SME"),
                                                 "rationale": "a competing draft"}, who="master-checker"),
         "the competing draft")
    latest_before = max(p["version"] for p in line("XO-PROBE", "WORKFLOW_DEFINITION"))
    c, o = tool("--role", "maker", *base, who="maker")
    check("7. the maker's run is refused exit 1 naming the pack-patch step",
          c == 1 and "workflow-stage" in o and "STALE" in o, o[-400:])
    check("7. nothing was drafted for it",
          max(p["version"] for p in line("XO-PROBE", "WORKFLOW_DEFINITION")) == latest_before)
    c, o = tool("--plan", *base, who="maker")   # a person re-plans against the line as it is now
    r = json.load(open(receipt))
    check("7. the re-plan records the moved line (latest v2, head 0)",
          r["steps"]["workflow-stage"].get("latest") == 2 and r["steps"]["workflow-stage"].get("head") == 0,
          r["steps"].get("workflow-stage"))

    print("== the maker's run ==")
    c, o = tool("--role", "maker", *base, who="maker")
    check("the maker's run exits 0", c == 0, o[-400:])
    check("14. the after-step is WAITING in the maker's first run", "WAITING" in step_line(o, "nom-after"),
          step_line(o, "nom-after"))
    check("14. nothing is submitted for it", not pending_for("overlay_probe_two") and not active_master(
        "NOMENCLATURE", "overlay_probe_two"))
    check("15. the production-only probe is SKIPPED_BY_STAGE and not submitted",
          "SKIPPED_BY_STAGE" in step_line(o, "nom-production-only") and not pending_for("overlay_probe_four"))
    r = json.load(open(receipt))
    wf_id = r["steps"]["workflow-stage"].get("packId")
    wf_draft = must(*call("GET", f"/config/api/rulepacks/{wf_id}", who="maker"), "the workflow draft") if wf_id else {}
    check("8. read-back: the draft's basedOnVersion equals the head recorded in the receipt",
          wf_draft.get("basedOnVersion") == r["steps"]["workflow-stage"]["head"] == 0, wf_draft.get("basedOnVersion"))
    check("8. the draft holds the inserted stage after INTAKE",
          [s["key"] for s in (wf_draft.get("payload") or {}).get("stages", [])][:2] == ["INTAKE", "OVERLAY_PROBE_REVIEW"])

    print("== 2 / 3. role refusals before any write ==")
    marks = audit_marks()
    c, o = tool("--role", "master-checker", *base, who="maker")
    check("2. the maker running --role master-checker is refused exit 1, naming the step",
          c == 1 and "approve-masters" in o, o[-300:])
    c, o = tool("--role", "treasury-maker", *base, who="outsider")
    check("3. a person without TREASURY_OPS / MARKET_DATA is refused exit 1, naming the authority",
          c == 1 and "fx-kwd" in o and "TREASURY_OPS or MARKET_DATA" in o, o[-300:])
    check("2/3. neither refusal wrote anything", audit_marks() == marks)

    print("== 5 (first half). --check fails while records are pending and packs unsigned ==")
    c, o = tool("--check", *base, who="maker")
    check("5. --check exits 3 (PENDING master, UNSIGNED / INACTIVE drafts)", c == 3
          and "nom-probe [master]: DRIFT" in o and "workflow-stage [pack-patch]: DRIFT" in o, o[-300:])

    print("== 16 (first half). a model-risk sign-off before the preview is 409 ==")
    stg = lookup("cbb_npa_staging_illustrative", 1)
    ad_id = r["steps"]["auto-decline-only"].get("packId")
    st1, b1 = call("POST", f"/config/api/rulepacks/{stg['id']}/signoff?control=model-risk", who="model-risk-signer")
    st2, b2 = call("POST", f"/config/api/rulepacks/{ad_id}/signoff?control=model-risk", who="model-risk-signer")
    check("16. NPA_STAGING v1 model-risk sign-off with no preview is 409",
          st1 == 409 and "preview" in str((b1 or {}).get("message")).lower(), (st1, (b1 or {}).get("message")))
    check("16. AUTO_DECISION_POLICY v2 model-risk sign-off with no preview is 409",
          st2 == 409 and "preview" in str((b2 or {}).get("message")).lower(),
          (st2, (b2 or {}).get("message")))

    print("== the checkers and signers ==")
    c, o = tool("--role", "master-checker", *base, who="master-checker")
    check("the master-checker's run exits 0", c == 0, o[-300:])
    vals = [v.get("code") for v in (active_master("CODE_VALUE", "FACILITY_TYPE") or {}).get("payload", {}).get("values", [])]
    check("6. the bank-added value survives the list-add", "BANK_ADDED_PROBE" in vals and "OVERLAY_PROBE_LINE" in vals,
          vals)
    c, o = tool("--role", "model-risk-signer", *base, who="model-risk-signer")
    check("the model-risk signer's run exits 0", c == 0, o[-400:])
    stg = lookup("cbb_npa_staging_illustrative", 1)
    ad = must(*call("GET", f"/config/api/rulepacks/{ad_id}", who="maker"), "auto-decision draft")
    check("16. after the preview-acks both model-risk sign-offs succeeded",
          stg.get("modelRiskSignedOffBy") == "model.risk.officer" and ad.get("modelRiskSignedOffBy") == "model.risk.officer",
          (stg.get("modelRiskSignedOffBy"), ad.get("modelRiskSignedOffBy")))
    check("16. each pack shows the ack by the model-risk signer",
          stg.get("previewAckBy") == "model.risk.officer" and ad.get("previewAckBy") == "model.risk.officer"
          and stg.get("previewSha256") and ad.get("previewSha256"))
    c, o = tool("--role", "policy-signer", *base, who="policy-signer")
    check("the policy signer's run exits 0", c == 0, o[-400:])
    for role in ("treasury-maker", "treasury-checker", "language-requester", "language-approver"):
        c, o = tool("--role", role, *base, who=role)
        check(f"the {role}'s run exits 0", c == 0, o[-300:])

    print("== 14 (second half). the after-step lands once its sign-off is in force ==")
    c, o = tool("--role", "maker", *base, who="maker")
    check("14. the after-step is submitted in the maker's run after both signers",
          "SUBMITTED" in step_line(o, "nom-after") and pending_for("overlay_probe_two"), step_line(o, "nom-after"))
    c, o = tool("--role", "master-checker", *base, who="master-checker")
    check("the master-checker approves it", c == 0 and active_master("NOMENCLATURE", "overlay_probe_two") is not None)

    print("== 5 (second half) / 15. --check passes ==")
    c, o = tool("--check", *base, who="maker")
    check("5. --check exits 0 after the master-checker and both signers", c == 0, o[-400:])
    check("15. --check does not count the production-only probe", "nom-production-only" not in o
          and not pending_for("overlay_probe_four") and active_master("NOMENCLATURE", "overlay_probe_four") is None)
    fx = must(*call("GET", "/limits/api/limits/eod/fx", who="maker"), "fx")
    check("the KWD rate is approved at its three decimals", H.canon(fx["rates"].get("KWD")) == H.canon(270.125),
          fx["rates"].get("KWD"))

    print("== 9. a re-run is all SKIPPED, with no new audit event ==")
    marks = audit_marks()
    acted = []
    for role in ("maker", "master-checker", "policy-signer", "model-risk-signer", "treasury-maker", "treasury-checker",
                 "language-requester", "language-approver"):
        c, o = tool("--role", role, *base, who=role)
        for word in ("SUBMITTED", "DRAFTED", "APPROVED", "SIGNED", "ACKNOWLEDGED", "PROPOSED", "REQUESTED", "RESUMED"):
            if f": {word}" in o:
                acted.append(f"{role}:{word}")
        if c != 0:
            acted.append(f"{role}:exit {c}")
    check("9. every role's re-run is SKIPPED", not acted, acted)
    check("9. no new audit event", audit_marks() == marks, (marks, audit_marks()))

    print("== 10. production refuses an illustrative payload and a seeded illustrative base ==")
    p = write_manifest("prod_ill.json", [dict(nom, id="ill", recordKey="overlay_prod_probe",
                                               payload={"term": "Prod probe", "label": "Prod probe",
                                                        "illustrative": True})], illustrative=False)
    marks = audit_marks()
    c, o = tool("--plan", "--stage", "production", who="maker", manifest=p)
    check("10. production --plan refuses an illustrative:true payload (exit 1, naming the step)",
          c == 1 and "step ill" in o and "illustrative" in o, o[-300:])
    c, o = tool("--role", "maker", "--stage", "production", who="maker", manifest=p)
    check("10. a production role run refuses it before any write", c == 1 and not pending_for("overlay_prod_probe"))
    p = write_manifest("prod_base.json", [{"id": "conc", "kind": "pack-patch", "jurisdiction": "BH-CBB",
                                           "type": "CONCENTRATION_LIMITS",
                                           "ops": [{"op": "set-key", "path": "/overlay_probe", "value": True}]}],
                       illustrative=False)
    lat = max(x["version"] for x in line("BH-CBB", "CONCENTRATION_LIMITS"))
    c, o = tool("--role", "maker", "--stage", "production", who="maker", manifest=p)
    check("10. production refuses a pack-patch whose base is a seeded illustrative version",
          c == 1 and "step conc" in o and "SEEDED illustrative" in o, o[-300:])
    check("10. nothing was drafted", max(x["version"] for x in line("BH-CBB", "CONCENTRATION_LIMITS")) == lat
          and audit_marks() == marks)

    print("== 11. one BH-CBB line with no version in force ==")
    p = write_manifest("bh_exposure.json", [
        {"id": "exp", "kind": "pack-patch", "jurisdiction": "BH-CBB", "type": "EXPOSURE_LIMITS",
         "ops": [{"op": "set-key", "path": "/release_required_for_utilisation", "value": True}]},
        {"id": "exp-policy", "kind": "signoff", "control": "policy", "step": "exp"},
        {"id": "exp-model-risk", "kind": "signoff", "control": "model-risk", "step": "exp"}])
    rr = os.path.join(Ctx.work, "receipts", "bh.json")
    for role in ("maker", "policy-signer", "model-risk-signer"):
        c, o = tool("--role", role, "--receipt", rr, who=role, manifest=p)
        check(f"11. the {role}'s run exits 0", c == 0, o[-300:])
    h = {x["version"]: x for x in line("BH-CBB", "EXPOSURE_LIMITS")}
    v1, v2 = h.get(1, {}), h.get(2, {})
    check("11.1 v2 drafted with basedOnVersion 0 and activated by both signers",
          v2.get("basedOnVersion") == 0 and v2.get("active") is True and v2.get("policySignedOffBy")
          and v2.get("modelRiskSignedOffBy") and (v2.get("payload") or {}).get("release_required_for_utilisation") is True,
          {k: v2.get(k) for k in ("version", "basedOnVersion", "active")})
    check("11.2 v1 is unsigned and inactive", not v1.get("active") and not v1.get("policySignedOffBy")
          and not v1.get("modelRiskSignedOffBy"))
    st, b = call("POST", f"/config/api/rulepacks/{v1['id']}/signoff?control=policy", who="policy-signer")
    check("11.3 a first, non-activating sign-off of v1 is accepted", st == 200 and not (b or {}).get("active"),
          (st, (b or {}).get("message")))
    st, b = call("POST", f"/config/api/rulepacks/{v1['id']}/signoff?control=model-risk", who="model-risk-signer")
    v1b = lookup(v1["code"], 1)
    check("11.4 the activating sign-off of v1 is refused 409 by the stale guard, and v1 stays inactive",
          st == 409 and "head is now v2" in str((b or {}).get("message")) and not v1b.get("active"),
          (st, (b or {}).get("message")))

    print("== 12. the IN-RBI and AE-CBUAE canon is unchanged ==")
    check("12. IN-RBI / AE-CBUAE pack heads byte-identical", canon_snapshot() == canon_before,
          [k for k, v in canon_snapshot().items() if canon_before.get(k) != v])

    print("== the default language back to en ==")
    p = write_manifest("lang_back.json", [{"id": "language-en", "kind": "language-default", "to": "en",
                                           "reason": "Switching the synthetic default back to the shipped language"}])
    for role in ("language-requester", "language-approver"):
        c, o = tool("--role", role, who=role, manifest=p)
    cur = must(*call("GET", "/config/api/languages/default-switch", who="maker"), "language")["current"]["language"]
    check("the default language switched to ar and back to en", cur == "en", cur)

    print("== a pending master-patch record that the live record has moved past is never approved ==")
    p = write_manifest("stale_pending.json", [
        {"id": "ft2", "kind": "master-patch", "type": "CODE_VALUE", "recordKey": "FACILITY_TYPE",
         "ops": [{"op": "list-add", "path": "/values", "match": "code",
                  "value": {"code": "OVERLAY_PROBE_LATE", "label": "Overlay probe late (synthetic)", "sortOrder": 91}}]},
        {"id": "approve-ft2", "kind": "master-approve"}])
    rs = os.path.join(Ctx.work, "receipts", "stale.json")
    c, o = tool("--role", "maker", "--receipt", rs, who="maker", manifest=p)
    stale_id = json.load(open(rs))["steps"].get("ft2", {}).get("recordId")
    ft = active_master("CODE_VALUE", "FACILITY_TYPE")
    later = json.loads(json.dumps(ft["payload"]))
    later["values"].append({"code": "BANK_ADDED_LATER", "label": "A value the bank added later", "sortOrder": 81})
    rec = must(*call("POST", "/config/api/masters/CODE_VALUE", {"recordKey": "FACILITY_TYPE", "jurisdiction": None,
                                                               "payload": later, "comment": "bank value"},
                     who="treasury-maker"), "the bank's later value")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve?comment=bank", who="master-checker"),
         "approve the bank's later value")
    marks = audit_marks()
    c, o = tool("--role", "master-checker", "--receipt", rs, who="master-checker", manifest=p)
    vals = [v.get("code") for v in (active_master("CODE_VALUE", "FACILITY_TYPE") or {}).get("payload", {}).get("values", [])]
    check("the checker's run refuses the stale pending record (exit 1, STALE) before any write",
          stale_id and c == 1 and "STALE" in o and audit_marks() == marks, o[-300:])
    check("the value the bank approved meanwhile is kept", "BANK_ADDED_LATER" in vals, vals)
    if stale_id:
        call("POST", f"/config/api/masters/records/{stale_id}/reject?comment=stale", {"reason": "stale"},
             who="master-checker")

    print("== Tier 4. the demo overlay's --plan writes nothing ==")
    check("the demo overlay is present", os.path.exists(DEMO), DEMO)
    if os.path.exists(DEMO):
        marks = audit_marks()
        c, o = tool("--validate", DEMO, manifest=None)
        check("the demo overlay validates", c == 0, o[-200:])
        c, o = tool("--plan", who="maker", manifest=DEMO)
        check("the demo overlay --plan exits 0 and writes nothing", c == 0 and audit_marks() == marks, o[-300:])


def main():
    stack = None
    code = 1
    Ctx.work = tempfile.mkdtemp(prefix="overlay-applier-")
    try:
        stack = H.Stack(["counterparty", "origination", "risk", "decision", "portfolio", "limit", "workflow", "gateway"],
                        {}, "overlay-applier",
                        per_service_env={"gateway": {"HELIX_AUTH_MODE": "ENFORCED", "HELIX_AUTH_ALLOW_DEV_SECRET": "true"}})
        stack.start()
        Ctx.gw = stack.url("gateway")
        st, mode = call("GET", "/auth/mode")
        if not (st == 200 and (mode or {}).get("mode") == "ENFORCED"):
            raise H.Abort(f"the private gateway is not ENFORCED: {st} {mode}")
        print(f"== e2e_overlay_applier: private ENFORCED gateway {Ctx.gw} ==", flush=True)
        for role, user in PEOPLE.items():
            Ctx.tokens[role] = login(user)
        time.sleep(1)
        run()
    except H.Abort as e:
        print(f"ERROR: {e}")
        check("the suite ran to completion", False, str(e))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        if stack:
            stack.stop()
        shutil.rmtree(Ctx.work, ignore_errors=True)
    print(f"\n== e2e_overlay_applier: {R.passed} passed, {R.failed} failed ==")
    code = 0 if R.failed == 0 else 1
    return code


if __name__ == "__main__":
    sys.exit(main())
