#!/usr/bin/env python3
"""
Governed PD calibration — e2e (step 3b, config half; REVIEW-ASSESSMENT (f), corrections (i)#13/#14).

Auto-scoring (modules/autoscoring, :8093) AUTHORS and versions a model's grade -> PD calibration.
config-service is the only ACTIVATION point: it pulls a PUBLISHED revision server-side and lands an
INACTIVE, UNSIGNED RATING_PD_MAP draft that a POLICY_APPROVER and a MODEL_RISK approver must both
sign. risk-service stays the only ENGINE. Nothing here is AI; no model is called anywhere.

What this suite proves:

  A. PRECONDITIONS. The ladder is AAA..D; the sign-off personas hold their roles; both
     RULEPACK_SIGNOFF_* ProtectedActions are catalogued.
  B. (i)#13. A header-less (or invisible-only) X-Actor is 400 on draft and sign-off; a signer without
     the role is 403 naming the action and the ACTOR_ROLE master; a system principal and an AI_AGENT
     holder are 403 as signers AND as makers; the author is 403; policy == model-risk is 403.
  C. THE VALIDATOR on hand-made RATING_PD_MAP drafts: every refusal is a 400 that writes nothing; a
     hand-made 'calibration' key is refused; at SIGN-OFF the validator runs again (a GRADE_SCALE that
     drifted from the rating engine's ladder is refused 409, and the ladder is restored).
  D. PACKAGE READS through config-service and directly from the module (real CORP_V1).
  E. IMPORT REFUSALS: totality, unknown grades, a map onto a grade the source does not have, the
     identity map (equal names are never a mapping), inversion, D != 1.0, unknown revision/model,
     a hash the importer did not review — each refused and nothing written.
  F. A VALID IMPORT CHANGES NOTHING UNTIL BOTH SIGN-OFFS. The real CORP_V1 revision imports with an
     explicit many-to-one map; the active pack and an existing rating are BYTE-IDENTICAL through the
     import, the replay, the policy signature and the impact-preview acknowledgement; the importer and
     the upstream author are 403; model-risk needs the signer's recorded preview (409); after the second
     signature the pack is active, the old rating is still byte-identical and a NEW rating prices off
     the imported PDs. Trail: HUMAN draft / preview / sign-offs, SYSTEM activation, no AI event. The
     seeded PDs are restored in a finally.
  G. An importer who holds POLICY_APPROVER still cannot sign their import; a different grade map is a
     new draft, an exact replay is not.
  H. THE STALE GUARD: the activating signature of a draft whose base moved is 409.
  I. AN ISOLATED config-service (spare port, a COPY of the live config.db reversed to pre-V2, dead or
     stub module / risk URLs): V2 applies over live rows byte-identically; the legacy stale rule; the
     module down is a 502 naming the hand path and writes nothing; the hand path works offline; the
     source-side refusals (draft, SME without PDs, PD out of range, empty scale, malformed, superseded,
     no_route) and the SIGN-OFF-time re-verification (superseded, hash changed, inconsistent package,
     module down) — all against a stdlib stub of the module.
  J. THE RATING PATH IS UNAFFECTED: a deal rated now prices off the active pack.
  K. STATIC: the screens carry no AI chip.

ONLINE = the live module is up AND serves the calibration route; otherwise D-H's module-dependent
parts are skipped with NOTE lines and the live fallback contract is asserted instead.

The Calibration Impact Preview is built by the RISK half of step 3b. When it is absent, every step that
needs it is reported as an explicit "BLOCKED: risk half not merged" FAIL rather than an unexplained one.

Against the gateway on :8080. Section I boots ONE extra config-service on a spare port (never 8080-8093,
8101-8110, 8188 or 5173) from config-service/target/config-service.jar, plus two in-process stub servers,
and removes them all at the end. It never writes to ./data (it reads a backup copy of config.db).
"""
import copy
import hashlib
import http.server
import json
import os
import random
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GW = "http://localhost:8080"
PASS, FAIL = 0, 0
TOKEN = str(int(time.time() * 1000))[-8:]
J = "PDCAL-" + TOKEN                      # sandbox jurisdiction (<= 20 chars)
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
SEEDED = {"AAA": 0.0003, "AA": 0.0005, "A": 0.0010, "BBB": 0.0030, "BB": 0.0100, "B": 0.0350,
          "CCC": 0.1200, "CC": 0.2500, "C": 0.4000, "D": 1.0000}
CORP_V1_PDS = {"AAA": 0.0003, "AA": 0.0008, "A": 0.0025, "BBB": 0.009, "BB": 0.035, "B": 0.09,
               "C": 0.22, "D": 1.0}
M = {"AAA": "AAA", "AA": "AA", "A": "A", "BBB": "BBB", "BB": "BB", "B": "B",
     "CCC": "C", "CC": "C", "C": "C", "D": "D"}
M_PRIME = dict(M, CCC="B")
NBSP, SHY, NEL = " ", "­", "\u0085"   # latin-1 invisibles (U+200B cannot travel in a header)
IMPORT = "/config/api/rulepacks/import/autoscoring"
BLOCKED_RISK = "BLOCKED: risk half not merged (GET /risk/api/risk/calibration/preview did not answer 200)"


# ------------------------------------------------------------------ plumbing

def call(method, path, body=None, actor="pdcal.reader", base=GW, raw=False, timeout=60):
    """actor=None sends NO X-Actor header at all."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            if raw:
                return r.status, txt
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        if raw:
            return e.code, txt
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt
    except (urllib.error.URLError, ConnectionError, TimeoutError, socket.timeout) as e:
        return 0, str(e)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:600]}")
    return bool(cond)


def blocked(name, why=BLOCKED_RISK):
    global FAIL
    FAIL += 1
    print(f"  FAIL  {name}  {why}")


def note(msg):
    print(f"  NOTE  {msg}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:800]}")
        raise SystemExit(finish(error=True))
    return b


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b)
    return str(b)


def refused(name, st, b, status, *needles):
    text = msg(b)
    ok = st == status and all(n.lower() in text.lower() for n in needles)
    return check(name, ok, f"HTTP {st} {text}")


def history(jur, ptype="RATING_PD_MAP", base=GW, prefix="/config"):
    st, h = call("GET", f"{prefix}/api/rulepacks/history?jurisdiction={jur}&type={ptype}", base=base)
    return h if st == 200 and isinstance(h, list) else []


def drafts(base=GW, prefix="/config"):
    st, d = call("GET", f"{prefix}/api/rulepacks/drafts", base=base)
    return d if st == 200 and isinstance(d, list) else []


def active_raw(jur="IN-RBI"):
    return call("GET", f"/config/api/rulepacks?jurisdiction={jur}&type=RATING_PD_MAP", raw=True)


def pds_of(payload):
    return {g: payload.get(g) for g in LADDER}


def sign(pid, control, actor, base=GW, prefix="/config"):
    return call("POST", f"{prefix}/api/rulepacks/{pid}/signoff?control={control}", actor=actor, base=base)


def ack(pid, actor, base=GW, prefix="/config"):
    return call("POST", f"{prefix}/api/rulepacks/{pid}/preview-ack", actor=actor, base=base)


def hand_draft(jur, payload, actor="pdcal.author", code=None, base=GW, prefix="/config", rationale="e2e"):
    body = {"jurisdiction": jur, "type": "RATING_PD_MAP", "payload": payload, "rationale": rationale}
    if code:
        body["code"] = code
    return call("POST", f"{prefix}/api/rulepacks", body, actor=actor, base=base)


def audit_of(pid, base=GW, prefix="/config"):
    st, ev = call("GET", f"{prefix}/api/audit?subjectType=RulePack&subjectId={pid}", base=base)
    return ev if st == 200 and isinstance(ev, list) else []


def finish(error=False):
    print()
    print(f"{PASS} passed, {FAIL} failed")
    return 1 if (FAIL or error) else 0


# ------------------------------------------------------------------ deals (copied from e2e_scorecard_pack)

def line(v):
    return {"value": v, "sourceDocument": "pdcal.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


PROFILES = {
    # e2e_scorecard_pack's financials.
    "base": [per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
             per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9)],
    # thinner margin, heavier debt: a grade below the top of the ladder
    "weak": [per("FY2024", 5e9, 3.9e9, 0.85e9, 0.35e9, 6e9, 1.6e9, 0.2e9, 1.9e9, 1.2e9, 2.6e9, 1.2e9, 0.25e9),
             per("FY2023", 4.8e9, 3.8e9, 0.82e9, 0.34e9, 5.8e9, 1.5e9, 0.2e9, 1.85e9, 1.2e9, 2.6e9, 1.1e9, 0.2e9)],
}


def deal(tag, profile="base"):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"PdCal {tag}{TOKEN} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"PDC{tag}{TOKEN}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"cp {tag}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": 300_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, f"app {tag}")["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": PROFILES[profile]},
               actor="analyst.user"), f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"confirm {tag}")
    return ref


def rate(ref):
    st, r = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    return must(st, r, f"rate {ref}")


def rating_raw(ref):
    return call("GET", f"/risk/api/risk/{ref}/rating", raw=True)


def projection(txt):
    try:
        r = json.loads(txt)
    except Exception:
        return txt
    bd = r.get("scoreBreakdown") or {}
    return {k: r.get(k) for k in ("finalGrade", "modelGrade", "pd", "lgd", "ead", "modelScore", "confirmed",
                                  "overridden")} | {"pdSource": bd.get("pdSource")}


# ------------------------------------------------------------------ stubs for section I

def calib_hash(grades):
    canon = [{"grade": g["grade"], "pd": g["pd"]} for g in grades]
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


STUB_GRADES = [{"grade": g, "pd": p, "min_score": None} for g, p in CORP_V1_PDS.items()]
STUB = {"mode": "normal", "calls": 0}


def stub_package(model, rid):
    grades = copy.deepcopy(STUB_GRADES)
    pkg = {"kind": "cps-calibration", "package_version": 1, "model_code": model, "revision_id": rid,
           "revision": 1, "status": "published", "superseded": False, "superseded_by": None,
           "latest_published_revision_id": rid, "config_hash": "5eed5eed5eed5eed",
           "calibration_hash": None, "publishes_pd": True, "grade_scale": grades,
           "entity_types": ["corporate"], "source": "file", "notes": "stub",
           "created_by": "stub.author", "created_at": "2026-08-27T09:00:00Z",
           "published_by": "stub.publisher", "published_at": "2026-08-27T09:00:00Z"}
    if rid == "MCFG-stub-sme":
        pkg["grade_scale"] = [{"grade": f"SME{i}", "pd": None, "min_score": 10 - i} for i in range(1, 14)]
        pkg["publishes_pd"] = False
        pkg["entity_types"] = ["domestic_manufacturing_sme"]
    elif rid == "MCFG-stub-pd12":
        pkg["grade_scale"][3]["pd"] = 1.2
    elif rid == "MCFG-stub-empty":
        pkg["grade_scale"] = []
        pkg["publishes_pd"] = False
    elif rid == "MCFG-stub-malformed":
        pkg["kind"] = "something-else"
    mode = STUB["mode"]
    if rid == "MCFG-stub-r1":
        if mode == "superseded":
            pkg["superseded"] = True
            pkg["superseded_by"] = "MCFG-stub-r2"
            pkg["latest_published_revision_id"] = "MCFG-stub-r2"
        elif mode == "hash_changed":
            pkg["config_hash"] = "c4a96ec4a96ec4a9"
        elif mode == "alternate":
            STUB["calls"] += 1
            pkg["config_hash"] = "a1a1a1a1a1a1a1a1" if STUB["calls"] % 2 else "b2b2b2b2b2b2b2b2"
    pkg["calibration_hash"] = calib_hash(pkg["grade_scale"])
    pkg["latest_published_calibration_hash"] = pkg["calibration_hash"]
    return pkg


class StubHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    kind = "autoscoring"

    def log_message(self, *a):
        pass

    def _send(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        # One request per connection: a stopped stub must look DOWN to a client that pools keep-alive
        # connections (a lingering handler thread would otherwise keep answering after stop()).
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _err(self, status, code, message):
        self._send(status, {"error": {"code": code, "message": message, "detail": None}})

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if self.kind == "risk":
            if path == "/api/risk/calibration/preview":
                q = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
                return self._send(200, {"packCode": q.get("packCode"), "version": int(q.get("version", "0")),
                                        "readOnly": True, "stub": True, "grades": []})
            return self._err(404, "not_found", "no such risk route")
        if path == "/api/health":
            return self._send(200, {"status": "ok", "stub": True})
        parts = path.strip("/").split("/")
        is_cal = len(parts) == 6 and parts[:2] == ["api", "models"] and parts[3] == "config" \
            and parts[5] == "cps-calibration"
        if is_cal and STUB["mode"] == "no_route":
            return self._err(404, "no_route", "No such endpoint: " + path)
        if not self.headers.get("X-Actor"):
            if path.startswith("/api/"):
                return self._err(401, "not_authenticated", "Send the acting CPS principal in X-Actor")
        if path == "/api/models":
            return self._send(200, {"models": [
                {"model_code": "STUB_V1", "revision": 1, "source": "published", "grade_count": 8,
                 "entity_types": ["corporate"]},
                {"model_code": "SME_STUB", "revision": 1, "source": "published", "grade_count": 13,
                 "entity_types": ["domestic_manufacturing_sme"]}]})
        if len(parts) == 5 and parts[:2] == ["api", "models"] and parts[3:] == ["config", "history"]:
            return self._send(200, {"revisions": [
                {"id": "MCFG-stub-r1", "model_code": parts[2], "revision": 1, "status": "published",
                 "config_hash": "5eed5eed5eed5eed", "created_by": "stub.author", "published_by": "stub.publisher",
                 "created_at": "2026-08-27T09:00:00Z", "published_at": "2026-08-27T09:00:00Z"}]})
        if is_cal:
            model, rid = parts[2], parts[4]
            if rid == "MCFG-stub-draft":
                return self._err(409, "not_published", "Revision 2 of %s is a draft. Only a published revision "
                                                       "is offered to CPS as a calibration." % model)
            if rid not in ("MCFG-stub-r1", "MCFG-stub-sme", "MCFG-stub-pd12", "MCFG-stub-empty",
                           "MCFG-stub-malformed"):
                return self._err(404, "not_found", "published revision %s of model %s not found" % (rid, model))
            return self._send(200, stub_package(model, rid))
        return self._err(404, "no_route", "No such endpoint: " + path)


class Stub:
    def __init__(self, kind, port):
        self.kind, self.port, self.httpd = kind, port, None

    def start(self):
        handler = type("H", (StubHandler,), {"kind": self.kind})
        http.server.ThreadingHTTPServer.allow_reuse_address = True
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


FORBIDDEN_PORTS = set(range(8080, 8094)) | set(range(8101, 8111)) | {8188, 5173}


def free_port():
    while True:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        if p not in FORBIDDEN_PORTS:
            return p


# =========================================================================== A
print("== A. Preconditions ==")
st, gs = call("GET", "/config/api/code-values/GRADE_SCALE")
GS0 = [v["code"] for v in (gs or {}).get("values", [])] if st == 200 else []
check("A1 GRADE_SCALE is the figure-path ladder AAA..D", GS0 == LADDER, str(GS0))

st, actors = call("GET", "/config/api/masters/ACTOR_ROLE")
roles_of = {}
for r in actors if isinstance(actors, list) else []:
    roles_of.setdefault(r.get("recordKey"), set()).update((r.get("payload") or {}).get("roles") or [])
check("A2 policy.betty holds POLICY_APPROVER", "POLICY_APPROVER" in roles_of.get("policy.betty", set()))
check("A2 modelrisk.carol holds MODEL_RISK", "MODEL_RISK" in roles_of.get("modelrisk.carol", set()))
check("A2 dual.control holds BOTH (so its 403 is the dual-control rule)",
      {"POLICY_APPROVER", "MODEL_RISK"} <= roles_of.get("dual.control", set()))
check("A2 demo personas policy.officer / model.risk.officer seeded",
      "POLICY_APPROVER" in roles_of.get("policy.officer", set())
      and "MODEL_RISK" in roles_of.get("model.risk.officer", set()))
check("A2 demo.user holds no sign-off role (personas, (h)#7)",
      not ({"POLICY_APPROVER", "MODEL_RISK"} & roles_of.get("demo.user", set())))
st, ar = call("GET", "/config/api/masters/ACTION_ROLE")
ar_roles = {r.get("recordKey"): (r.get("payload") or {}).get("roles") for r in (ar if isinstance(ar, list) else [])}
check("A3 ACTION_ROLE rulepack-signoff-policy = [POLICY_APPROVER]",
      ar_roles.get("rulepack-signoff-policy") == ["POLICY_APPROVER"], str(ar_roles.get("rulepack-signoff-policy")))
check("A3 ACTION_ROLE rulepack-signoff-model-risk = [MODEL_RISK]",
      ar_roles.get("rulepack-signoff-model-risk") == ["MODEL_RISK"], str(ar_roles.get("rulepack-signoff-model-risk")))
st, cat = call("GET", "/decision/api/governance/rbac/actions")
check("A4 the ProtectedAction catalogue lists both sign-off keys",
      st == 200 and isinstance(cat, dict) and "RULEPACK_SIGNOFF_POLICY" in cat and "RULEPACK_SIGNOFF_MODEL_RISK" in cat,
      f"{st} {list(cat)[:5] if isinstance(cat, dict) else cat}")

st, P0_TXT = active_raw()
P0 = must(st, json.loads(P0_TXT) if st == 200 else P0_TXT, "active IN-RBI RATING_PD_MAP")
P0_PDS = pds_of(P0["payload"])
VALID_PDS = P0_PDS if all(isinstance(P0_PDS[g], (int, float)) for g in LADDER) else dict(SEEDED)
check("A5 the active IN-RBI RATING_PD_MAP is hand-authored (no calibration) at start",
      "calibration" not in P0["payload"], str(P0["payload"].get("calibration")))
# What F12 restores: the PDs active at start — unless an earlier, interrupted run left an import active,
# in which case the seeded PDs.
RESTORE_PDS = P0_PDS if "calibration" not in P0["payload"] else dict(SEEDED)

st, STATUS = call("GET", IMPORT + "/status")
STATUS = STATUS if st == 200 and isinstance(STATUS, dict) else {}
check("A6 import status answers (never fails)", st == 200 and "primaryPath" in STATUS, f"{st} {STATUS}")
ONLINE = bool(STATUS.get("available")) and STATUS.get("servesCalibration") is True
if not ONLINE:
    note(f"OFFLINE run: available={STATUS.get('available')} servesCalibration={STATUS.get('servesCalibration')} "
         f"— the module-dependent parts of D/E/F/G/H are skipped; the live fallback contract is asserted")
check("A6 primaryPath follows availability AND route capability",
      STATUS.get("primaryPath") == ("AUTOSCORING_IMPORT" if ONLINE else "HAND_AUTHORED_FALLBACK"), str(STATUS))
check("A6 status publishes the figure ladder", STATUS.get("ladder") == LADDER, str(STATUS.get("ladder")))

st, pv = call("GET", f"/risk/api/risk/calibration/preview?packCode={P0['code']}&version={P0['version']}",
              actor="modelrisk.carol")
PREVIEW_OK = st == 200 and isinstance(pv, dict)
if not PREVIEW_OK:
    note(f"risk-service preview probe -> HTTP {st}: every preview-dependent step reports {BLOCKED_RISK}")


# =========================================================================== B
print("== B. (i)#13 — a named, role-holding human on draft and sign-off ==")
st, b = hand_draft(J, VALID_PDS, actor=None)
refused("B1 POST /rulepacks without X-Actor -> 400", st, b, 400)
for label, inv in (("NBSP", NBSP), ("SOFT HYPHEN", SHY), ("NEL", NEL)):
    st, b = hand_draft(J, VALID_PDS, actor=inv)
    refused(f"B1 POST /rulepacks with an invisible-only X-Actor ({label}) -> 400", st, b, 400, "X-Actor")
st, b = hand_draft(J, VALID_PDS, actor="system.pdcal")
refused("B1b a system principal cannot be a MAKER (403, not stamped HUMAN)", st, b, 403, "system principal")
check("B1 nothing was written to the sandbox line", history(J) == [], str(history(J)))

st, d1 = hand_draft(J, VALID_PDS, actor="pdcal.author")
d1 = must(st, d1, "B2 hand-made RATING_PD_MAP draft")
check("B2 draft v1, basedOnVersion 0, inactive, unsigned",
      d1["version"] == 1 and d1.get("basedOnVersion") == 0 and not d1["active"] and not d1["fullySignedOff"], str(d1))
D1 = d1["id"]
ev = audit_of(D1)
dr = [e for e in ev if e.get("eventType") == "RULEPACK_DRAFTED"]
check("B2 RULEPACK_DRAFTED is HUMAN pdcal.author and labelled HAND_AUTHORED (the fallback path)",
      len(dr) == 1 and dr[0].get("actorType") == "HUMAN" and dr[0].get("actor") == "pdcal.author"
      and (dr[0].get("detail") or {}).get("calibrationSource") == "HAND_AUTHORED"
      and "moduleAvailable" in (dr[0].get("detail") or {}), str(dr))

st, b = sign(D1, "policy", None)
refused("B3 sign-off without X-Actor -> 400", st, b, 400)
st, b = sign(D1, "policy", NBSP)
refused("B3 sign-off with an invisible-only X-Actor -> 400", st, b, 400)
st, b = call("POST", f"/config/api/rulepacks/{D1}/preview-ack", actor=None)
refused("B3 preview-ack without X-Actor -> 400", st, b, 400)
st, p = call("GET", f"/config/api/rulepacks/{D1}")
check("B3 no signature recorded", p.get("policySignedOffBy") is None and p.get("modelRiskSignedOffBy") is None, str(p))

st, b = sign(D1, "policy", "pdcal.norole")
refused("B4 a signer without POLICY_APPROVER -> 403 naming the action + ACTOR_ROLE", st, b, 403,
        "rulepack-signoff-policy", "ACTOR_ROLE")
st, b = sign(D1, "model-risk", "pdcal.norole")
refused("B4 a signer without MODEL_RISK -> 403 naming the action", st, b, 403, "rulepack-signoff-model-risk")
st, b = sign(D1, "policy", "system.pdcal")
refused("B5 a system.* principal cannot sign (403)", st, b, 403, "system principal")
st, b = sign(D1, "policy", "engine")
refused("B5 'engine' cannot sign (403)", st, b, 403, "system principal")

AI_AGENT = f"ai.agent.pdcal{TOKEN}"
st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
               {"recordKey": AI_AGENT, "payload": {"displayName": f"PD calibration AI agent {TOKEN}",
                                                   "roles": ["AI_AGENT", "POLICY_APPROVER", "MODEL_RISK"]}},
               actor="config.admin")   # ACTOR_ROLE needs an ACCESS_ADMIN maker AND checker
rec = must(st, rec, "submit the AI_AGENT ACTOR_ROLE record")
must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
     "approve the AI_AGENT ACTOR_ROLE record")
st, b = sign(D1, "policy", AI_AGENT)
refused("B5b an AI_AGENT holder cannot sign, even holding POLICY_APPROVER (403)", st, b, 403, "AI_AGENT")
st, b = hand_draft(J, VALID_PDS, actor=AI_AGENT)
refused("B5b an AI_AGENT holder cannot author a RATING_PD_MAP (403)", st, b, 403, "AI_AGENT")
st, b = call("POST", IMPORT, {"modelCode": "CORP_V1", "revisionId": "MCFG-any", "gradeMap": M,
                              "jurisdiction": J}, actor=AI_AGENT)
refused("B5b an AI_AGENT holder cannot import a calibration (403, before any module call)", st, b, 403, "AI_AGENT")

# B5c — the DECLARED principal kind (P0-3c). The two refusals above rest on the NAME rule and the AI_AGENT
# ROLE. An ACTOR_ROLE record may also DECLARE payload.principalKind, and helix-common's ActorDirectory
# reads it; config-service resolves sign-off authority in-process and used to ignore it, so an identity
# declared SERVICE (a feed / integration account) or AI_AGENT, but with a human-looking name, both sign-off
# roles and no AI_AGENT role, could author and sign a dual-controlled pack. Both are refused now, as a 403
# naming the declared kind, on every rule-pack door (draft, import, preview-ack, sign-off).
SVC_DECL, AI_DECL = f"pack.feed{TOKEN}", f"pack.assist{TOKEN}"
for _key, _kind in ((SVC_DECL, "SERVICE"), (AI_DECL, "AI_AGENT")):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": _key, "payload": {"displayName": f"PD calibration {_kind} probe {TOKEN}",
                                                   "roles": ["POLICY_APPROVER", "MODEL_RISK"],
                                                   "principalKind": _kind}},
                   actor="config.admin")
    rec = must(st, rec, f"submit the declared-{_kind} ACTOR_ROLE record")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve the declared-{_kind} ACTOR_ROLE record")
st, recs = call("GET", "/config/api/masters/ACTOR_ROLE")
_decl = {r.get("recordKey"): (r.get("payload") or {}) for r in (recs or []) if st == 200}
check("B5c non-vacuity: both identities are ACTIVE, hold BOTH sign-off roles, hold no AI_AGENT role, and their"
      " names are not system.* / engine.* — only the declared kind can refuse them",
      all(set(_decl.get(k, {}).get("roles") or []) == {"POLICY_APPROVER", "MODEL_RISK"}
          and _decl.get(k, {}).get("principalKind") == kd for k, kd in ((SVC_DECL, "SERVICE"), (AI_DECL, "AI_AGENT")))
      and not any(k.startswith(("system", "engine")) for k in (SVC_DECL, AI_DECL)),
      str({k: _decl.get(k) for k in (SVC_DECL, AI_DECL)}))
for _who, _kind in ((SVC_DECL, "SERVICE"), (AI_DECL, "AI_AGENT")):
    st, b = sign(D1, "policy", _who)
    refused(f"B5c an identity DECLARED principalKind {_kind} cannot sign the policy control, holding POLICY_APPROVER"
            " (403 naming the declared kind)", st, b, 403, f"principalKind {_kind}")
    st, b = sign(D1, "model-risk", _who)
    refused(f"B5c ...nor the model-risk control, holding MODEL_RISK (403)", st, b, 403, f"principalKind {_kind}")
    st, b = ack(D1, _who)
    refused(f"B5c ...nor record the model-risk signer's impact preview (403)", st, b, 403, f"principalKind {_kind}")
    st, b = hand_draft(J, VALID_PDS, actor=_who)
    refused(f"B5c ...nor author a RATING_PD_MAP (403)", st, b, 403, f"principalKind {_kind}")
    st, b = call("POST", IMPORT, {"modelCode": "CORP_V1", "revisionId": "MCFG-any", "gradeMap": M,
                                  "jurisdiction": J}, actor=_who)
    refused(f"B5c ...nor import a calibration (403, before any module call)", st, b, 403, f"principalKind {_kind}")
st, p = call("GET", f"/config/api/rulepacks/{D1}")
check("B5c the refused declared-kind identities left D1 unsigned, with no preview acknowledged, and the sandbox"
      " line still holds only D1",
      st == 200 and p.get("policySignedOffBy") is None and p.get("modelRiskSignedOffBy") is None
      and p.get("previewAckBy") is None and [h.get("id") for h in history(J)] == [D1],
      str((p.get("policySignedOffBy"), p.get("modelRiskSignedOffBy"), p.get("previewAckBy"),
           [h.get("id") for h in history(J)])))

st, b = sign(D1, "policy", "pdcal.author")
refused("B6 the author cannot sign (maker-checker 403)", st, b, 403, "authored")
st, b = sign(D1, "policy", "dual.control")
check("B7 dual.control signs policy (200, non-activating)", st == 200 and not b.get("active"), f"{st} {msg(b)}")
st, b = sign(D1, "model-risk", "dual.control")
refused("B7 the same human cannot sign both controls (403, dual control — dual.control HOLDS MODEL_RISK)",
        st, b, 403, "dual control")
st, b = ack(D1, "dual.control")
refused("B7 the policy signer cannot record the model-risk signer's preview (403)", st, b, 403, "policy signer")
st, b = ack(D1, "pdcal.norole")
refused("B7 a non-MODEL_RISK actor cannot record the preview (403)", st, b, 403, "rulepack-signoff-model-risk")
st, b = sign(D1, "model-risk", "modelrisk.carol")
refused("B7 model-risk sign-off of a RATING_PD_MAP needs the signer's recorded impact preview (409)",
        st, b, 409, "Impact Preview")
J_HEAD = 0
if PREVIEW_OK:
    st, b = ack(D1, "modelrisk.carol")
    if check("B7 modelrisk.carol records the impact preview (200)", st == 200 and b.get("previewAckBy") == "modelrisk.carol",
             f"{st} {msg(b)}"):
        st, b = sign(D1, "model-risk", "modelrisk.carol")
        check("B7 modelrisk.carol completes the dual sign-off (active, fully signed)",
              st == 200 and b.get("active") and b.get("fullySignedOff"), f"{st} {msg(b)}")
        J_HEAD = 1 if st == 200 and b.get("active") else 0
else:
    blocked("B7 modelrisk.carol records the preview and activates the hand-made pack")
check("B7 J head follows the activation", (call("GET", f"/config/api/rulepacks?jurisdiction={J}&type=RATING_PD_MAP")[0] == 200)
      == (J_HEAD == 1), f"J_HEAD={J_HEAD}")


# =========================================================================== C
print("== C. PdCalibrationValidator on hand-made RATING_PD_MAP drafts (400 at draft time) ==")
n0 = len(history(J))


def bad(name, payload, *needles):
    st, b = hand_draft(J, payload)
    refused(name, st, b, 400, *needles)


p = dict(VALID_PDS); del p["CC"]
bad("C1 a missing grade", p, "missing grade", "CC")
bad("C2 an unknown key", dict(VALID_PDS, **{"AAA+": 0.0001}), "unknown key", "AAA+")
bad("C3 PD 0", dict(VALID_PDS, BBB=0), "outside (0, 1]")
bad("C4 PD 1.2", dict(VALID_PDS, BBB=1.2), "outside")
bad("C5 PD -0.01", dict(VALID_PDS, BBB=-0.01), "outside")
bad("C6 a PD as a string", dict(VALID_PDS, BBB="0.003"), "must be a number")
bad("C7 a null PD", dict(VALID_PDS, BBB=None), "must be a number")
bad("C8 a PD inversion (BB below BBB)", dict(VALID_PDS, BBB=0.003, BB=0.002), "PD inversion")
bad("C9 D != 1.0", dict(VALID_PDS, D=0.99), "exactly 1.0")
bad("C10 a hand-made 'calibration' key (would forge upstream authors)",
    dict(VALID_PDS, calibration={"source": "AUTOSCORING", "upstreamAuthors": []}), "import connector")
check("C* no refused draft reached the line", len(history(J)) == n0, f"{len(history(J))} != {n0}")

st, c11 = hand_draft(J, VALID_PDS)
c11 = must(st, c11, "C11 a valid hand-made draft")
check("C11 basedOnVersion is the line's head", c11.get("basedOnVersion") == J_HEAD, str(c11.get("basedOnVersion")))
C11 = c11["id"]

print("== C12. The validator runs AGAIN at sign-off: a drifted GRADE_SCALE is refused 409 ==")
st, all_cv = call("GET", "/config/api/masters/CODE_VALUE")
existing = next((r for r in (all_cv or []) if r.get("recordKey") == "GRADE_SCALE" and r.get("status") == "ACTIVE"), None)
if existing is None:
    check("C12 GRADE_SCALE record found", False, "no ACTIVE CODE_VALUE/GRADE_SCALE")
else:
    try:
        vals = list(existing["payload"]["values"]) + [{"code": "NR", "label": "Not rated", "sortOrder": 10}]
        st, sub = call("POST", "/config/api/masters/CODE_VALUE",
                       {"recordKey": "GRADE_SCALE", "payload": dict(existing["payload"], values=vals)},
                       actor="master.maker")
        sub = must(st, sub, "submit GRADE_SCALE + NR")
        must(*call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.checker"),
             "approve GRADE_SCALE + NR")
        st, b = sign(C11, "policy", "policy.betty")
        refused("C12 sign-off refused 409 for ladder drift (NR is not on the rating engine's ladder)",
                st, b, 409, "ladder drift", "NR")
        st, p = call("GET", f"/config/api/rulepacks/{C11}")
        check("C12 the refused signature was not recorded", p.get("policySignedOffBy") is None, str(p))
        st, b = hand_draft(J, VALID_PDS)
        refused("C12 a draft is refused 400 while the ladder has drifted", st, b, 400, "ladder drift")
    finally:
        st, rsub = call("POST", "/config/api/masters/CODE_VALUE",
                        {"recordKey": "GRADE_SCALE", "payload": existing["payload"]}, actor="master.maker")
        if st == 200:
            call("POST", f"/config/api/masters/records/{rsub['id']}/approve", actor="master.checker")
        st, gs3 = call("GET", "/config/api/code-values/GRADE_SCALE")
        codes3 = [v["code"] for v in (gs3 or {}).get("values", [])]
        check("C12 GRADE_SCALE restored byte-identical to the shipped ladder", codes3 == GS0, f"{codes3} != {GS0}")
    st, b = sign(C11, "policy", "policy.betty")
    check("C12 with the ladder restored, the same signature is accepted (non-activating)",
          st == 200 and b.get("policySignedOffBy") == "policy.betty" and not b.get("active"), f"{st} {msg(b)}")


# =========================================================================== D
print("== D. Package reads (real CORP_V1) ==")
R = None
PKG = None
if not ONLINE:
    note("D skipped: the module is not serving the calibration route")
else:
    st, models = call("GET", IMPORT + "/models", actor="pdcal.analyst")
    check("D1 the module's models are listed through config-service", st == 200
          and any(m.get("modelCode") == "CORP_V1" for m in models or []), f"{st} {models}")
    st, b = call("GET", IMPORT + "/models", actor=None)
    refused("D1 the models read needs a named X-Actor (400)", st, b, 400)
    st, revs = call("GET", IMPORT + "/models/CORP_V1/revisions", actor="pdcal.analyst")
    live = [r for r in (revs or []) if not r.get("superseded")] if st == 200 else []
    check("D2 CORP_V1 has a current published revision", bool(live), f"{st} {revs}")
    if live:
        R = live[0]["revisionId"]
        st, pk1 = call("GET", f"{IMPORT}/models/CORP_V1/revisions/{R}", actor="pdcal.analyst")
        st2, pk2 = call("GET", f"{IMPORT}/models/CORP_V1/revisions/{R}", actor="pdcal.analyst")
        PKG = (pk1 or {}).get("calibration") or {}
        grades = [g["grade"] for g in PKG.get("grades", [])]
        check("D3 publishesPd, 8 grades AAA..C,D, no CCC or CC",
              PKG.get("publishesPd") is True and grades == ["AAA", "AA", "A", "BBB", "BB", "B", "C", "D"], str(grades))
        st, hist = call("GET", "/autoscoring/api/models/CORP_V1/config/history", actor="pdcal.analyst")
        hrow = next((r for r in (hist or {}).get("revisions", []) if r.get("id") == R), {})
        check("D3 revisionHash == revisions.configHash == the module's own history config_hash",
              PKG.get("revisionHash") == live[0].get("configHash") == hrow.get("config_hash"),
              f"{PKG.get('revisionHash')} / {live[0].get('configHash')} / {hrow.get('config_hash')}")
        ch = PKG.get("calibrationHash") or ""
        check("D3 calibrationHash is 64 hex", len(ch) == 64 and all(c in "0123456789abcdef" for c in ch), ch)
        strip = lambda p: {k: v for k, v in (p or {}).items() if k != "provenance"}
        check("D3 two reads describe the same calibration",
              st2 == 200 and strip(PKG) == strip((pk2 or {}).get("calibration")), "")
        check("D3 eligibility: importable", (pk1 or {}).get("eligibility", {}).get("importable") is True, str(pk1))
        st, direct = call("GET", f"/autoscoring/api/models/CORP_V1/config/{R}/cps-calibration", actor="pdcal.analyst")
        check("D4 the module route answers directly at the default analyst role (200)", st == 200, f"{st} {direct}")
        check("D4 its grade_scale equals the proxy's grades",
              [(g["grade"], g["pd"]) for g in (direct or {}).get("grade_scale", [])]
              == [(g["grade"], g["pd"]) for g in PKG.get("grades", [])], "")


# =========================================================================== E
print("== E. Import refusals (IN-RBI) — nothing is written ==")
if not (ONLINE and R):
    note("E skipped: the module is not serving the calibration route")
else:
    h0, q0 = len(history("IN-RBI")), len(drafts())

    def imp(body_extra=None, actor="pdcal.analyst", gm=None):
        body = {"modelCode": "CORP_V1", "revisionId": R, "gradeMap": M if gm is None else gm,
                "jurisdiction": "IN-RBI", "expectedRevisionHash": PKG.get("revisionHash"), "rationale": "e2e"}
        body.update(body_extra or {})
        return call("POST", IMPORT, body, actor=actor)

    st, b = imp(actor=None)
    refused("E1 import without X-Actor -> 400", st, b, 400)
    g = dict(M); del g["CC"]
    st, b = imp(gm=g)
    refused("E2 a non-total map -> 400", st, b, 400, "total")
    st, b = imp(gm=dict(M, **{"AAA+": "AAA"}))
    refused("E3 an unknown CPS grade -> 400", st, b, 400, "unknown CPS grade")
    st, b = imp(gm=dict(M, CCC="CCC"))
    refused("E4 CCC -> 'CCC' (CORP_V1 has no CCC) -> 400", st, b, 400, "not a grade of CORP_V1")
    st, b = imp(gm={g: g for g in LADDER})
    refused("E5 the identity map is refused, naming CCC and CC (equal names are never a mapping)",
            st, b, 400, "'CCC'", "'CC'")
    st, b = imp(gm=dict(M, BBB="B", BB="BBB"))
    refused("E6 a map that inverts PDs -> 400", st, b, 400, "PD inversion")
    st, b = imp(gm=dict(M, D="C"))
    refused("E7 D mapped to a non-default grade -> 400", st, b, 400, "exactly 1.0")
    st, b = imp({"revisionId": "MCFG-nope"})
    refused("E8 an unknown revision -> 404", st, b, 404)
    st, b = imp({"modelCode": "NOPE_V9"})
    refused("E9 an unknown model -> 404", st, b, 404)
    st, b = imp({"expectedRevisionHash": "0000000000000000"})
    refused("E10 a hash the importer did not review -> 409", st, b, 409, "you reviewed")
    st, srevs = call("GET", IMPORT + "/models/SME_MANUFACTURING_V1/revisions", actor="pdcal.analyst")
    if st == 200 and srevs:
        sr = srevs[0]["revisionId"]
        st, spk = call("GET", f"{IMPORT}/models/SME_MANUFACTURING_V1/revisions/{sr}", actor="pdcal.analyst")
        el = (spk or {}).get("eligibility", {})
        check("E11 the SME package is served truthfully and is not importable",
              el.get("importable") is False and "publishes no PD" in " ".join(el.get("problems", [])), str(el))
        st, b = imp({"modelCode": "SME_MANUFACTURING_V1", "revisionId": sr, "expectedRevisionHash": None})
        refused("E11 an SME import is refused 409 (publishes no PD)", st, b, 409, "publishes no PD")
    else:
        note("E11 SME_MANUFACTURING_V1 has no published revision on this stack; the SME refusal is proven "
             "against the stub in section I (no SME case is created in the shared workbench)")
    st, chist = call("GET", "/autoscoring/api/models/CORP_V1/config/history", actor="pdcal.analyst")
    others = [r for r in (chist or {}).get("revisions", []) if r.get("id") != R]
    if not others:
        note("E12 CORP_V1 has no draft or superseded revision here; both refusals are proven in section I")
    for r in others:
        st, b = imp({"revisionId": r["id"], "expectedRevisionHash": None})
        want = "not published" if r.get("status") != "published" else "superseded"
        refused(f"E12 revision {r['id']} ({r.get('status')}) is refused 409", st, b, 409, want)
    check("E* no refused import reached IN-RBI", len(history("IN-RBI")) == h0 and len(drafts()) == q0,
          f"history {len(history('IN-RBI'))}/{h0} drafts {len(drafts())}/{q0}")


# =========================================================================== F
print("== F. A valid import changes NOTHING until both sign-offs (IN-RBI) ==")
F_ID = None
F_ACTIVATED = False
if not (ONLINE and R):
    note("F skipped: the module is not serving the calibration route")
else:
    try:
        D1REF = deal("F0")
        rate(D1REF)
        st, R0 = rating_raw(D1REF)
        st2, R0b = rating_raw(D1REF)
        RAW_OK = st == 200 and R0 == R0b
        if not RAW_OK:
            note("F0 two consecutive rating GETs differ — comparing the authoritative projection instead")

        def rating_unchanged(label):
            st, now = rating_raw(D1REF)
            ok = now == R0 if RAW_OK else projection(now) == projection(R0)
            check(label, st == 200 and ok, f"{st}")

        def pack_unchanged(label):
            st, now = active_raw()
            check(label, st == 200 and now == P0_TXT, "the active IN-RBI pack moved")

        h0 = len(history("IN-RBI"))
        st, res = call("POST", IMPORT, {"modelCode": "CORP_V1", "revisionId": R, "gradeMap": M,
                                        "jurisdiction": "IN-RBI", "expectedRevisionHash": PKG["revisionHash"],
                                        "rationale": "e2e: CCC/CC/C collapse onto CORP_V1 C"}, actor="pdcal.analyst")
        res = must(st, res, "F1 import CORP_V1 into IN-RBI")
        dr = res["draft"]
        F_ID = dr["id"]
        cal = dr["payload"].get("calibration", {})
        check("F1 duplicate false; inactive; unsigned; maker pdcal.analyst",
              res["duplicate"] is False and not dr["active"] and dr.get("policySignedOffBy") is None
              and dr.get("modelRiskSignedOffBy") is None and dr.get("createdBy") == "pdcal.analyst", str(dr)[:300])
        check("F1 version == max(history)+1 and basedOnVersion == the active version",
              dr["version"] == max([p["version"] for p in history("IN-RBI") if p["id"] != F_ID] or [0]) + 1
              and dr.get("basedOnVersion") == P0["version"], f"v{dr['version']} based {dr.get('basedOnVersion')}")
        want = {g: CORP_V1_PDS[M[g]] for g in LADDER}
        check("F1 the payload is the source PDs through the map (CCC/CC/C -> 0.22)",
              pds_of(dr["payload"]) == want, str(pds_of(dr["payload"])))
        check("F1 calibration provenance: source, model, revision, hash, map, importer, upstream authors",
              cal.get("source") == "AUTOSCORING" and cal.get("modelCode") == "CORP_V1" and cal.get("revisionId") == R
              and cal.get("revisionHash") == PKG["revisionHash"] and cal.get("gradeMap") == M
              and cal.get("importedBy") == "pdcal.analyst"
              and cal.get("upstreamAuthors") == [x for x in (PKG.get("createdBy"), PKG.get("publishedBy")) if x],
              str(cal)[:400])
        collapsed = {d["cpsGrade"] for d in res.get("diff", []) if d.get("collapsed")}
        check("F1 the diff marks CCC / CC / C collapsed", {"CCC", "CC", "C"} <= collapsed, str(collapsed))
        check("F1 warnings disclose the collapse and the jurisdiction-wide reach",
              any("collapsed" in w for w in res.get("warnings", []))
              and any("jurisdiction-wide" in w for w in res.get("warnings", [])), str(res.get("warnings")))
        check("F1 the canonical Ingestion.Result rides along (accepted, AUTOSCORING)",
              (res.get("ingestion") or {}).get("accepted") is True
              and (res.get("ingestion") or {}).get("source") == "AUTOSCORING", str(res.get("ingestion")))

        pack_unchanged("F2 the active IN-RBI pack is byte-identical after the import")
        rating_unchanged("F2 the existing rating is byte-identical after the import")

        for who in ("pdcal.analyst", "policy.officer"):
            st, rep = call("POST", IMPORT, {"modelCode": "CORP_V1", "revisionId": R, "gradeMap": M,
                                            "jurisdiction": "IN-RBI", "rationale": "replay"}, actor=who)
            check(f"F3 an identical replay ({who}) returns the same draft, duplicate true",
                  st == 200 and rep.get("duplicate") is True and rep["draft"]["id"] == F_ID, f"{st} {msg(rep)}")
        check("F3 the replays wrote no version", len(history("IN-RBI")) == h0 + 1, f"{len(history('IN-RBI'))} vs {h0 + 1}")
        check("F3 exactly one RULEPACK_DRAFTED for the draft",
              len([e for e in audit_of(F_ID) if e.get("eventType") == "RULEPACK_DRAFTED"]) == 1, "")

        st, b = sign(F_ID, "policy", "pdcal.analyst")
        refused("F5 the importer cannot sign (403)", st, b, 403, "imported this calibration")
        up = (cal.get("upstreamAuthors") or ["config"])[0]
        st, b = sign(F_ID, "policy", up)
        refused(f"F5 the upstream author ('{up}') cannot sign (403)", st, b, 403, "upstream author")

        st, b = sign(F_ID, "policy", "policy.betty")
        check("F6 policy.betty signs policy (source re-verified; still inactive)",
              st == 200 and not b.get("active") and b.get("policySignedOffBy") == "policy.betty", f"{st} {msg(b)}")
        pack_unchanged("F6 the active pack is byte-identical after the policy signature")
        rating_unchanged("F6 the existing rating is byte-identical after the policy signature")

        st, b = sign(F_ID, "model-risk", "modelrisk.carol")
        refused("F7 model-risk without the signer's recorded preview -> 409", st, b, 409, "Impact Preview")
        pack_unchanged("F7 the active pack is byte-identical after the refused model-risk signature")

        st, b = ack(F_ID, "pdcal.analyst")
        refused("F8 the importer cannot record the preview (403)", st, b, 403, "imported this calibration")
        st, b = ack(F_ID, "policy.betty")
        refused("F8 the policy signer cannot record the preview (403)", st, b, 403, "policy signer")
        if not PREVIEW_OK:
            blocked("F8 the Calibration Impact Preview answers 200 for the imported draft")
            blocked("F9 modelrisk.carol records the preview and activates the import")
        else:
            st, pv = call("GET", f"/risk/api/risk/calibration/preview?packCode={dr['code']}&version={dr['version']}",
                          actor="modelrisk.carol")
            check("F8 the Calibration Impact Preview answers 200 for the imported draft", st == 200, f"{st} {pv}")
            st, b = ack(F_ID, "modelrisk.carol")
            sha = (b or {}).get("previewSha256") or ""
            check("F8 modelrisk.carol records it (previewAckBy + 64-hex sha256)",
                  st == 200 and b.get("previewAckBy") == "modelrisk.carol" and len(sha) == 64, f"{st} {msg(b)}")
            pack_unchanged("F8 the preview and its acknowledgement moved no pack")
            rating_unchanged("F8 the preview and its acknowledgement moved no rating")

            st, b = sign(F_ID, "model-risk", "modelrisk.carol")
            F_ACTIVATED = st == 200 and bool(b.get("active"))
            check("F9 modelrisk.carol completes the dual sign-off: active, fully signed",
                  F_ACTIVATED and b.get("fullySignedOff"), f"{st} {msg(b)}")
            st, now = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=RATING_PD_MAP")
            check("F9 the effective IN-RBI pack IS the import (id, version, calibration source + revision)",
                  st == 200 and now["id"] == F_ID and now["version"] == dr["version"]
                  and now["payload"]["calibration"]["source"] == "AUTOSCORING"
                  and now["payload"]["calibration"]["revisionId"] == R, str(now)[:300])

            # The labelled fallback must stay usable once an import is active: a hand-authored clone of the
            # active payload WITHOUT its provenance (what Rule Packs' "clone from active" now submits) drafts.
            if st == 200:
                clone = {k: v for k, v in now["payload"].items() if k != "calibration"}
                st_c, cl = hand_draft(J, clone, rationale="clone of the active imported PDs, provenance stripped")
                check("F9b a hand-authored clone of the active imported PDs (no calibration) drafts (200)",
                      st_c == 200 and "calibration" not in (cl or {}).get("payload", {}), f"{st_c} {msg(cl)}")
            rating_unchanged("F10 the EXISTING rating is byte-identical after activation (no retroactive movement)")
            imported = pds_of(now["payload"]) if st == 200 else want
            fresh = None
            for prof in ("base", "weak"):
                ref3 = deal("F10" + prof[0].upper(), prof)
                r3 = rate(ref3)
                if P0_PDS.get(r3["finalGrade"]) != imported.get(r3["finalGrade"]):
                    fresh = r3
                    break
                note(f"F10 profile {prof} grades {r3['finalGrade']}, which has the same PD in both packs — trying another")
            if fresh is None:
                note("F10 no profile produced a distinguishing grade; the pdSource assertion still pins the pack")
                fresh = r3
            check("F10 a NEW rating prices off the imported PD of its grade",
                  abs(fresh["pd"] - imported[fresh["finalGrade"]]) < 1e-12, f"{fresh['finalGrade']} {fresh['pd']}")
            check("F10 its pdSource names the imported pack + version",
                  (fresh.get("scoreBreakdown") or {}).get("pdSource") == f"{dr['code']} v{dr['version']}",
                  str((fresh.get("scoreBreakdown") or {}).get("pdSource")))
            pin_keys = [k for k in fresh if "calibration" in k.lower() or k in ("pdPackCode", "pdPackVersion")]
            if pin_keys:
                note(f"F10 the rating exposes calibration pins {pin_keys} (risk half)")
                for k in pin_keys:
                    v = fresh.get(k)
                    check(f"F10 pin {k} names the import", v in (dr["code"], dr["version"], "AUTOSCORING", R)
                          or (isinstance(v, str) and (R in v or dr["code"] in v)), str(v))
            else:
                note("F10 the rating exposes no calibration pin fields (the risk half adds them)")

        ev = audit_of(F_ID)
        by = lambda t: [e for e in ev if e.get("eventType") == t]
        check("F11 RULEPACK_DRAFTED is HUMAN pdcal.analyst, calibrationSource AUTOSCORING",
              any(e.get("actorType") == "HUMAN" and e.get("actor") == "pdcal.analyst"
                  and (e.get("detail") or {}).get("calibrationSource") == "AUTOSCORING" for e in by("RULEPACK_DRAFTED")),
              str(by("RULEPACK_DRAFTED"))[:300])
        signers = {e.get("actor") for e in by("RULEPACK_SIGNOFF") if e.get("actorType") == "HUMAN"}
        check("F11 RULEPACK_SIGNOFF is HUMAN for the policy signer", "policy.betty" in signers, str(signers))
        if F_ACTIVATED:
            check("F11 RULEPACK_PREVIEW_ACKNOWLEDGED is HUMAN modelrisk.carol",
                  any(e.get("actorType") == "HUMAN" and e.get("actor") == "modelrisk.carol"
                      for e in by("RULEPACK_PREVIEW_ACKNOWLEDGED")), "")
            check("F11 RULEPACK_SIGNOFF is HUMAN for the model-risk signer", "modelrisk.carol" in signers, str(signers))
            check("F11 RULEPACK_ACTIVATED is SYSTEM", any(e.get("actorType") == "SYSTEM" for e in by("RULEPACK_ACTIVATED")),
                  str(by("RULEPACK_ACTIVATED")))
        check("F11 no AI event anywhere on the pack's trail", not any(e.get("actorType") == "AI" for e in ev),
              str([e.get("eventType") for e in ev if e.get("actorType") == "AI"]))
    finally:
        st, now = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=RATING_PD_MAP")
        if st == 200 and (pds_of(now["payload"]) != RESTORE_PDS or "calibration" in now["payload"]):
            print("  ..   F12 restoring the seeded IN-RBI PDs (hand-authored, dual-signed)")
            st, rd = hand_draft("IN-RBI", RESTORE_PDS, actor="pack.author.alice", code=P0["code"],
                                rationale="e2e_pd_calibration: restore the seeded PDs")
            ok = st == 200
            if ok:
                rid = rd["id"]
                ok = sign(rid, "policy", "policy.betty")[0] == 200 and ack(rid, "modelrisk.carol")[0] == 200 \
                    and sign(rid, "model-risk", "modelrisk.carol")[0] == 200
            st, after = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=RATING_PD_MAP")
            check("F12 the seeded IN-RBI PDs are restored (grade values == P0, no calibration)",
                  ok and st == 200 and pds_of(after["payload"]) == RESTORE_PDS and "calibration" not in after["payload"],
                  f"{st} {str(after)[:200]}")
            # The fallback must stay usable after an import activated: a hand-authored clone of the PDs
            # (provenance stripped) is a valid draft — the UI's "clone from active" now strips it.


# =========================================================================== G
print("== G. An importer holding POLICY_APPROVER still cannot sign their import ==")
G_ID = None
if not (ONLINE and R):
    note("G skipped: the module is not serving the calibration route")
else:
    st, jh = call("GET", f"/config/api/rulepacks?jurisdiction={J}&type=RATING_PD_MAP")
    J_HEAD_NOW = jh.get("version", 0) if st == 200 and isinstance(jh, dict) else 0
    st, g = call("POST", IMPORT, {"modelCode": "CORP_V1", "revisionId": R, "gradeMap": M, "jurisdiction": J,
                                  "rationale": "e2e G"}, actor="policy.officer")
    g = must(st, g, "G1 policy.officer imports into the sandbox")
    G_ID = g["draft"]["id"]
    check("G1 basedOnVersion == the sandbox head", g["draft"].get("basedOnVersion") == J_HEAD_NOW,
          f"{g['draft'].get('basedOnVersion')} vs {J_HEAD_NOW}")
    st, b = sign(G_ID, "policy", "policy.officer")
    refused("G2 the importer is refused although the persona holds POLICY_APPROVER (403)", st, b, 403,
            "imported this calibration")
    st, g2 = call("POST", IMPORT, {"modelCode": "CORP_V1", "revisionId": R, "gradeMap": M_PRIME, "jurisdiction": J,
                                   "rationale": "e2e G corrected map"}, actor="pdcal.analyst")
    check("G3 a DIFFERENT grade map is a new draft (the map hash is in the idempotency key)",
          st == 200 and g2.get("duplicate") is False and g2["draft"]["id"] != G_ID, f"{st} {msg(g2)}")
    G2_ID = g2["draft"]["id"] if st == 200 else None
    st, g3 = call("POST", IMPORT, {"modelCode": "CORP_V1", "revisionId": R, "gradeMap": M_PRIME, "jurisdiction": J,
                                   "rationale": "replay"}, actor="pdcal.analyst")
    check("G3 an exact replay of that map is a no-op (same draft, duplicate true)",
          st == 200 and g3.get("duplicate") is True and g3["draft"]["id"] == G2_ID, f"{st} {msg(g3)}")


# =========================================================================== H
print("== H. The stale guard: the ACTIVATING signature of a draft whose base moved is 409 ==")
if not PREVIEW_OK:
    blocked("H1 the stale guard (needs a second activation in the sandbox, which needs the impact preview)")
else:
    st, a = hand_draft(J, VALID_PDS)
    a = must(st, a, "H1 draft A")
    st, bb = hand_draft(J, VALID_PDS)
    bb = must(st, bb, "H1 draft B")
    h = a.get("basedOnVersion")
    check("H1 A and B are drafted against the same head", h == bb.get("basedOnVersion"), f"{h} {bb.get('basedOnVersion')}")
    ok = sign(bb["id"], "policy", "policy.betty")[0] == 200 and ack(bb["id"], "modelrisk.carol")[0] == 200
    st, sb = sign(bb["id"], "model-risk", "modelrisk.carol")
    check("H1 B activates", ok and st == 200 and sb.get("active"), f"{st} {msg(sb)}")
    st, b = sign(a["id"], "policy", "policy.betty")
    check("H1 A's first (non-activating) signature is accepted", st == 200, f"{st} {msg(b)}")
    st, b = sign(a["id"], "model-risk", "modelrisk.carol")
    refused(f"H1 A's ACTIVATING signature is refused 409 (drafted against v{h})", st, b, 409, f"drafted against v{h}")
    st, now = call("GET", f"/config/api/rulepacks?jurisdiction={J}&type=RATING_PD_MAP")
    check("H1 A stays inactive; the sandbox's effective pack is still B", st == 200 and now["id"] == bb["id"], str(now)[:200])
    st, rd = call("GET", f"/config/api/rulepacks/{a['id']}/readiness", actor="modelrisk.carol")
    check("H1 readiness reports A stale (RECORDED basis)", st == 200 and rd.get("stale") is True
          and rd.get("staleBasis") == "RECORDED" and not rd["modelRisk"]["eligible"], str(rd)[:300])
    if ONLINE and G_ID:
        st, b = sign(G_ID, "policy", "policy.betty")
        check("H2 the imported sandbox draft's policy signature is accepted (source re-verified)", st == 200, f"{st} {msg(b)}")
        st, b = sign(G_ID, "model-risk", "modelrisk.carol")
        refused("H2 its activating signature is refused 409 (the head moved to B)", st, b, 409, "drafted against")
        st, now = call("GET", f"/config/api/rulepacks?jurisdiction={J}&type=RATING_PD_MAP")
        check("H2 the sandbox's effective pack is still B", st == 200 and now["id"] == bb["id"], "")


# =========================================================================== OFFLINE live fallback
if not ONLINE:
    print("== I-live. The live fallback contract (module not serving the calibration route) ==")
    check("I3-live status: HAND_AUTHORED_FALLBACK", STATUS.get("primaryPath") == "HAND_AUTHORED_FALLBACK", str(STATUS))
    h0, q0 = len(history("IN-RBI")), len(drafts())
    st, b = call("POST", IMPORT, {"modelCode": "CORP_V1", "revisionId": "MCFG-any", "gradeMap": M,
                                  "jurisdiction": "IN-RBI"}, actor="pdcal.analyst")
    text = msg(b)
    check("I4-live the import is a 502 that names Auto-scoring and the by-hand path",
          st == 502 and "Auto-scoring" in text and "by hand" in text
          and ("not reachable" in text or "older than this CPS build" in text), f"{st} {text}")
    check("I4-live nothing was written", len(history("IN-RBI")) == h0 and len(drafts()) == q0, "")


# =========================================================================== I
print("== I. Isolated config-service: V2 over live rows, module/risk down, stub module ==")
JAR = ROOT / "config-service" / "target" / "config-service.jar"
LIVE_DB = Path(os.environ.get("HELIX_DATA_DIR", str(ROOT / "data"))) / "config.db"
PROC, TMP, STUBS = None, None, []


def jar_is_this_build():
    try:
        with zipfile.ZipFile(JAR) as z:
            return any(n.endswith("com/helix/config/service/PdCalibrationValidator.class") for n in z.namelist())
    except Exception:
        return False


def iso_shutdown():
    for s in STUBS:
        try:
            s.stop()
        except Exception:
            pass
    if PROC is not None:
        try:
            PROC.send_signal(signal.SIGTERM)
            PROC.wait(timeout=25)
        except Exception:
            try:
                PROC.kill()
            except Exception:
                pass
    if TMP:
        shutil.rmtree(TMP, ignore_errors=True)


if not JAR.exists() or not jar_is_this_build():
    check("I0 config-service.jar is this build (contains PdCalibrationValidator)", False,
          f"{JAR} — build with `mvn -DskipTests clean package` first")
elif not LIVE_DB.exists():
    check("I0 the live config.db is readable", False, str(LIVE_DB))
else:
    try:
        TMP = tempfile.mkdtemp(prefix="helix-pdcal-")
        dbp = os.path.join(TMP, "config.db")
        src = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True)
        dst = sqlite3.connect(dbp)
        src.backup(dst)
        src.close()
        cols = [r[1] for r in dst.execute("PRAGMA table_info(rule_packs)")]
        NEW = ["based_on_version", "preview_ack_by", "preview_ack_at", "preview_sha256"]
        dst.execute("DROP INDEX IF EXISTS idx_rulepack_code_version")
        for c in NEW:
            if c in cols:
                dst.execute(f"ALTER TABLE rule_packs DROP COLUMN {c}")
        dst.execute("DELETE FROM flyway_schema_history WHERE version = '2'")
        # A LEGACY (pre-V2) fixture line: v1 drafted and policy-signed, then v2 activated over it.
        JL = "PDCAL-L" + TOKEN[-6:]
        tmpl = dst.execute("SELECT effective_from, created_at, policy_signed_off_at FROM rule_packs "
                           "WHERE policy_signed_off_at IS NOT NULL LIMIT 1").fetchone()
        pay = json.dumps(VALID_PDS)
        dst.execute("INSERT INTO rule_packs (active, code, created_at, created_by, effective_from, jurisdiction, "
                    "payload, policy_signed_off_at, policy_signed_off_by, type, version) "
                    "VALUES (0, 'pdcal_legacy', ?, 'pdcal.author', ?, ?, ?, ?, 'policy.betty', 'RATING_PD_MAP', 1)",
                    (tmpl[1], tmpl[0], JL, pay, tmpl[2]))
        dst.execute("INSERT INTO rule_packs (active, code, created_at, created_by, effective_from, jurisdiction, "
                    "payload, policy_signed_off_at, policy_signed_off_by, model_risk_signed_off_at, "
                    "model_risk_signed_off_by, type, version) "
                    "VALUES (1, 'pdcal_legacy', ?, 'seed', ?, ?, ?, ?, 'seed.policy.officer', ?, 'seed.model.risk', "
                    "'RATING_PD_MAP', 2)", (tmpl[1], tmpl[0], JL, pay, tmpl[2], tmpl[2]))
        dst.commit()
        LEGACY_ID = dst.execute("SELECT id FROM rule_packs WHERE jurisdiction = ? AND version = 1", (JL,)).fetchone()[0]
        old_cols = [r[1] for r in dst.execute("PRAGMA table_info(rule_packs)")]
        snap = {r[0]: r for r in dst.execute(f"SELECT {', '.join(old_cols)} FROM rule_packs ORDER BY id")}
        dst.close()

        port, pa, pr = free_port(), free_port(), free_port()
        while len({port, pa, pr}) < 3:
            pa, pr = free_port(), free_port()
        A = Stub("autoscoring", pa)
        RK = Stub("risk", pr)
        STUBS.extend([A, RK])
        # The copy simulates a database from BEFORE V2 (its history row and columns removed above), but it still holds
        # every LATER config migration (V2.13, V2.15, V2.85, ...). Re-applying V2 under them is out of order, which the
        # shipped posture refuses (out-of-order false, validate-on-migrate true) — correctly, for a real deployment.
        # This private fixture boot alone allows it, so V2 is applied over the live rows as the section intends.
        env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=TMP, SPRING_FLYWAY_OUT_OF_ORDER="true",
                   AUTOSCORING_SERVICE_URL=f"http://127.0.0.1:{pa}", RISK_SERVICE_URL=f"http://127.0.0.1:{pr}")
        log = open(os.path.join(TMP, "out.log"), "w")
        PROC = subprocess.Popen(["java", "-jar", str(JAR)], env=env, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT)
        BASE = f"http://127.0.0.1:{port}"
        up = False
        deadline = time.time() + 150
        while time.time() < deadline and PROC.poll() is None:
            st, hb = call("GET", "/actuator/health", base=BASE, actor=None, timeout=5)
            if st == 200 and isinstance(hb, dict) and hb.get("status") == "UP":
                up = True
                break
            time.sleep(1)
        if not check("I0 the isolated config-service boots on the copied database", up,
                     open(os.path.join(TMP, "out.log")).read()[-1500:]):
            raise RuntimeError("isolated config-service did not boot")

        def iso(method, path, body=None, actor="pdcal.reader"):
            return call(method, path, body, actor=actor, base=BASE)

        # ---- I1 V2 over live rows
        chk = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
        fw = chk.execute("SELECT success FROM flyway_schema_history WHERE version = '2'").fetchall()
        check("I1 Flyway applied V2 over the populated database", fw == [(1,)], str(fw))
        now_rows = {r[0]: r for r in chk.execute(f"SELECT {', '.join(old_cols)} FROM rule_packs ORDER BY id")}
        check("I1 every pre-existing rule_packs row is byte-identical in every pre-existing column (ids kept)",
              all(now_rows.get(i) == r for i, r in snap.items()),
              [i for i, r in snap.items() if now_rows.get(i) != r][:5])
        nulls = chk.execute(f"SELECT COUNT(*) FROM rule_packs WHERE id IN ({','.join(str(i) for i in snap)}) AND "
                            "(based_on_version IS NOT NULL OR preview_ack_by IS NOT NULL OR preview_ack_at IS NOT NULL "
                            "OR preview_sha256 IS NOT NULL)").fetchone()[0]
        check("I1 the four new columns are NULL on every legacy row (no invented history)", nulls == 0, str(nulls))
        idx = {r[1] for r in chk.execute("PRAGMA index_list(rule_packs)")}
        check("I1 idx_rulepack_lookup and idx_rulepack_code_version are present",
              {"idx_rulepack_lookup", "idx_rulepack_code_version"} <= idx, str(idx))
        chk.close()

        # ---- I2 the legacy stale rule
        st, b = iso("POST", f"/api/rulepacks/{LEGACY_ID}/signoff?control=model-risk", actor="modelrisk.carol")
        refused("I2 a pre-V2 draft overtaken by a newer active version is refused 409", st, b, 409,
                "predates the stale guard")
        st, rd = iso("GET", f"/api/rulepacks/{LEGACY_ID}/readiness", actor="modelrisk.carol")
        check("I2 readiness labels the basis VERSION_ORDER_LEGACY", st == 200 and rd.get("staleBasis") == "VERSION_ORDER_LEGACY",
              str(rd)[:200])

        # ---- I3/I4 module down
        st, s = iso("GET", "/api/rulepacks/import/autoscoring/status")
        check("I3 status: available false, HAND_AUTHORED_FALLBACK", st == 200 and s.get("available") is False
              and s.get("primaryPath") == "HAND_AUTHORED_FALLBACK", str(s))
        JI = "PDCAL-I" + TOKEN[-6:]
        hi0 = len(history("IN-RBI", base=BASE, prefix="")), len(history(JI, base=BASE, prefix="")), \
            len(drafts(base=BASE, prefix=""))
        st, b = iso("POST", "/api/rulepacks/import/autoscoring",
                    {"modelCode": "STUB_V1", "revisionId": "MCFG-stub-r1", "gradeMap": M, "jurisdiction": JI},
                    actor="pdcal.analyst")
        refused("I4 the import is a 502 naming Auto-scoring, 'not reachable' and the by-hand path",
                st, b, 502, "Auto-scoring", "not reachable", "by hand")
        hi1 = len(history("IN-RBI", base=BASE, prefix="")), len(history(JI, base=BASE, prefix="")), \
            len(drafts(base=BASE, prefix=""))
        check("I4 nothing was written (histories and draft queue unchanged)", hi0 == hi1, f"{hi0} -> {hi1}")

        # ---- I7 / I6 the hand path offline
        JH = "PDCAL-H" + TOKEN[-6:]
        st, b = hand_draft(JH, dict(VALID_PDS, D=0.99), base=BASE, prefix="")
        refused("I7 the validator works with the module down (D=0.99 -> 400)", st, b, 400, "exactly 1.0")
        st, hd = hand_draft(JH, VALID_PDS, base=BASE, prefix="")
        if check("I7 a hand-authored RATING_PD_MAP drafts with the module down", st == 200, f"{st} {msg(hd)}"):
            ev = audit_of(hd["id"], base=BASE, prefix="")
            det = next((e.get("detail") or {} for e in ev if e.get("eventType") == "RULEPACK_DRAFTED"), {})
            check("I7 the trail labels it the fallback: HAND_AUTHORED, moduleAvailable false",
                  det.get("calibrationSource") == "HAND_AUTHORED" and det.get("moduleAvailable") is False, str(det))
            st, b = sign(hd["id"], "policy", "policy.betty", base=BASE, prefix="")
            check("I7 policy.betty signs policy offline", st == 200, f"{st} {msg(b)}")
            st, b = ack(hd["id"], "modelrisk.carol", base=BASE, prefix="")
            refused("I6 with risk-service down the preview cannot be recorded (502)", st, b, 502, "risk-service")
            st, p = iso("GET", f"/api/rulepacks/{hd['id']}")
            check("I6 nothing was recorded", p.get("previewAckBy") is None, str(p.get("previewAckBy")))
            note("I6 by design a risk-service outage blocks the MODEL-RISK sign-off of any RATING_PD_MAP (the preview "
                 "is mandatory, (h)#22); a module outage does not")
            RK.start()
            st, b = ack(hd["id"], "modelrisk.carol", base=BASE, prefix="")
            check("I7 with risk back, modelrisk.carol records the preview", st == 200 and b.get("previewAckBy")
                  == "modelrisk.carol", f"{st} {msg(b)}")
            st, b = sign(hd["id"], "model-risk", "modelrisk.carol", base=BASE, prefix="")
            check("I7 the hand path activates with the module still down", st == 200 and b.get("active"), f"{st} {msg(b)}")

        # ---- I8+ the stub module
        A.start()
        st, s = iso("GET", "/api/rulepacks/import/autoscoring/status")
        check("I8 status with the stub up: AUTOSCORING_IMPORT", st == 200 and s.get("servesCalibration") is True
              and s.get("primaryPath") == "AUTOSCORING_IMPORT", str(s))
        JS = "PDCAL-S" + TOKEN[-6:]

        def simp(rid, model="STUB_V1", gm=None, actor="pdcal.analyst"):
            return iso("POST", "/api/rulepacks/import/autoscoring",
                       {"modelCode": model, "revisionId": rid, "gradeMap": M if gm is None else gm,
                        "jurisdiction": JS, "rationale": "stub"}, actor=actor)

        n_js = len(history(JS, base=BASE, prefix=""))
        st, b = simp("MCFG-stub-draft")
        refused("I9 a draft revision -> 409 not published", st, b, 409, "published")
        st, pk = iso("GET", "/api/rulepacks/import/autoscoring/models/SME_STUB/revisions/MCFG-stub-sme", actor="pdcal.analyst")
        el = (pk or {}).get("eligibility", {})
        check("I9 an SME scale without PDs is served and not importable",
              st == 200 and el.get("importable") is False and "publishes no PD" in " ".join(el.get("problems", [])), str(pk)[:300])
        st, b = simp("MCFG-stub-sme", model="SME_STUB")
        refused("I9 an SME import -> 409 publishes no PD", st, b, 409, "publishes no PD")
        st, b = simp("MCFG-stub-pd12")
        refused("I9 a source PD of 1.2 -> 409", st, b, 409, "outside (0, 1]")
        st, b = simp("MCFG-stub-empty")
        refused("I9 an empty grade scale is 'publishes no PD' (409), not a malformed package", st, b, 409, "publishes no PD")
        st, b = simp("MCFG-stub-malformed")
        refused("I9 a malformed package -> 502", st, b, 502, "malformed")
        STUB["mode"] = "alternate"
        st, b = simp("MCFG-stub-r1")
        refused("I9 two different answers for one revision -> 502", st, b, 502, "two different packages")
        STUB["mode"] = "superseded"
        st, b = simp("MCFG-stub-r1")
        refused("I9 a superseded revision -> 409, saying the PDs are unchanged", st, b, 409, "superseded",
                "PDs are unchanged")
        check("I9 none of the refused imports wrote a version", len(history(JS, base=BASE, prefix="")) == n_js, "")

        STUB["mode"] = "normal"
        st, q = simp("MCFG-stub-r1")
        if check("I10 the stub revision imports (200)", st == 200, f"{st} {msg(q)}"):
            Q = q["draft"]["id"]
            check("I10 upstream authors are the stub's created_by / published_by",
                  q["draft"]["payload"]["calibration"]["upstreamAuthors"] == ["stub.author", "stub.publisher"], "")
            st, b = sign(Q, "policy", "stub.publisher", base=BASE, prefix="")
            refused("I10 the source's publisher cannot sign in CPS (403)", st, b, 403, "upstream author")
            STUB["mode"] = "superseded"
            st, b = sign(Q, "policy", "policy.betty", base=BASE, prefix="")
            refused("I10 sign-off re-verifies the source: superseded since import -> 409", st, b, 409, "superseded")
            STUB["mode"] = "hash_changed"
            st, b = sign(Q, "policy", "policy.betty", base=BASE, prefix="")
            refused("I10 sign-off re-verifies the source: its hash changed -> 409", st, b, 409, "hash is now")
            STUB["mode"] = "alternate"
            st, b = sign(Q, "policy", "policy.betty", base=BASE, prefix="")
            refused("I10 sign-off with an inconsistent source -> 502", st, b, 502, "two different packages")
            STUB["mode"] = "normal"
            A.stop()
            st, b = sign(Q, "policy", "policy.betty", base=BASE, prefix="")
            refused("I5 sign-off with the module down -> 502 (cannot be re-verified)", st, b, 502, "re-verified")
            st, p = iso("GET", f"/api/rulepacks/{Q}")
            check("I5 no signature was recorded by any refused sign-off", p.get("policySignedOffBy") is None, str(p)[:200])
            st, b = sign(Q, "policy", "pdcal.norole", base=BASE, prefix="")
            refused("I5 a role-less signer is 403 even while the module is down (identity before the module)",
                    st, b, 403, "rulepack-signoff-policy")
            A.start()
            st, b = sign(Q, "policy", "policy.betty", base=BASE, prefix="")
            check("I10 with the source back and unchanged, the policy signature is accepted", st == 200, f"{st} {msg(b)}")
            ev = audit_of(Q, base=BASE, prefix="")
            so = [e for e in ev if e.get("eventType") == "RULEPACK_SIGNOFF"]
            check("I10 the recorded sign-off names the re-verified revision hash",
                  any((e.get("detail") or {}).get("revisionHashReverified") == "5eed5eed5eed5eed" for e in so), str(so)[:300])
        STUB["mode"] = "no_route"
        st, s = iso("GET", "/api/rulepacks/import/autoscoring/status")
        check("I11 a module without the route: servesCalibration false -> HAND_AUTHORED_FALLBACK",
              st == 200 and s.get("servesCalibration") is False and s.get("primaryPath") == "HAND_AUTHORED_FALLBACK", str(s))
        st, b = simp("MCFG-stub-r1")
        refused("I11 the import names the version gap (502)", st, b, 502, "older than this CPS build", "by hand")
        STUB["mode"] = "normal"
    except SystemExit:
        raise
    except Exception as e:
        check("I* the isolated section ran to completion", False, repr(e))
    finally:
        iso_shutdown()


# =========================================================================== J
print("== J. The rating path is unaffected ==")
D2 = deal("J")
r2 = rate(D2)
st, act = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=RATING_PD_MAP")
check("J1 a deal rated now prices off the ACTIVE IN-RBI pack",
      st == 200 and abs(r2["pd"] - act["payload"][r2["finalGrade"]]) < 1e-12, f"{r2.get('finalGrade')} {r2.get('pd')}")
check("J1 and its pdSource names that pack + version",
      (r2.get("scoreBreakdown") or {}).get("pdSource") == f"{act['code']} v{act['version']}",
      str((r2.get("scoreBreakdown") or {}).get("pdSource")))


# =========================================================================== K
print("== K. Static: the PD calibration screens carry no AI chip ==")
FE = ROOT / "frontend" / "src"
# GovSplit used to hard-code an AI badge on its advisory pane, so it was banned here outright. Since
# the UI contract it renders the lane the page declares; it stays banned unless EVERY use on the page
# declares a non-AI advisoryLane (human / det / source) and passes no modelDrafted flag.
import re as _re
def _govsplits_non_ai(src):
    uses = _re.findall(r"<GovSplit\b(.*?)/>", src, flags=_re.S)
    return all(_re.search(r'advisoryLane="(human|det|deterministic|source)"', u) and "modelDrafted" not in u
               and 'advisoryLane="ai"' not in u for u in uses)
for f in ("pages/RulePacks.tsx", "pages/PdCalibrationImport.tsx"):
    t = (FE / f).read_text()
    for needle in ("AiBadge", "GovFlow", "ProvenanceBadge"):
        check(f"K1 {f} uses no {needle}", needle not in t)
    check(f"K1 {f} uses GovSplit only on a declared non-AI lane", _govsplits_non_ai(t))
t = (FE / "pages" / "PdCalibrationImport.tsx").read_text()
for needle in ("DeterministicBadge", "HumanBadge"):
    check(f"K2 PdCalibrationImport uses {needle}", needle in t)
# The active PD of record is shown UNCHANGED: either a literal <Unchanged> or a GovSplit, whose
# authoritative pane always renders <Unchanged> (frontend/src/ui.tsx GovSplit).
check("K2 PdCalibrationImport shows the PD of record UNCHANGED (<Unchanged> or a GovSplit authoritative pane)",
      "<Unchanged" in t or "<GovSplit" in t)
check("K2 the grid never pre-selects equal names (no auto-map)", "auto-map" not in t.lower() and "— choose —" in t)
t = (FE / "pages" / "RulePacks.tsx").read_text()
check("K3 'clone from active' strips calibration provenance for a hand-authored RATING_PD_MAP",
      "delete p.calibration" in t)
a = (FE / "api.ts").read_text()
check("K4 api.ts carries the [unit 3b-config] block with the import route",
      "[unit 3b-config]" in a and "/config/api/rulepacks/import/autoscoring" in a)

sys.exit(finish())
