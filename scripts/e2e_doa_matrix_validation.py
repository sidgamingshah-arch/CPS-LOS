#!/usr/bin/env python3
"""
DOA_MATRIX pack validation (P0-3a remainder) — e2e.

config-service's DoaMatrixValidator runs on every DOA_MATRIX draft (400) and again at the sign-off of an
inactive one (409), like PdCalibrationValidator, with every problem named at once:

  A. Preconditions: the FX table limit-service quotes, the active IN-RBI / AE-CBUAE packs and the
     decision-service routing ladder, snapshotted; the ladder names the currency its tiers are compared in
     (INR / AED) and where routing takes it from (PACK when the active pack declares one, else
     JURISDICTION_DEFAULT), resolved by routing's own DoaExposure.matrixCurrency.
  B. The seeded v1 packs FAIL the validator (no declared currency; CREDIT_COMMITTEE / BOARD_COMMITTEE
     declare no committee) — reported by GET /rulepacks/doa-matrix/status, never re-judged — so corrected
     rbi_doa_matrix_v2 / cbuae_doa_matrix_v2 ship as UNSIGNED, INACTIVE drafts (thresholds unchanged,
     currency = the jurisdiction default, committee-class quorum 2, individual tiers relabelled, the
     bank-to-confirm list under `illustrative`) that pass it.
  C. Every refusal at DRAFT is a 400 naming the problem (and the dry-run POST /rulepacks/doa-matrix/validate
     agrees): tiers not strictly increasing, overlap / gap at a declared boundary, no open-ended top tier, an
     open-ended tier below the top, a top tier not accepting D, an unknown authority, an unknown grade,
     authorities not ascending (incl. a repeated authority), a committee-class tier not declaring a committee,
     a committee quorum < 2 (committee-class or declared), committee_default_quorum < 2, a deviation
     escalation onto an undeclared tier, no currency, a non-ISO currency, an ISO currency the FX table cannot
     quote, currency / matrix_currency disagreeing; several problems at once; nothing is ever drafted.
  D. The active packs are the same rows, versions and payloads, and the routing ladder decision-service
     serves is byte-identical, after every refusal and the seeded drafts.
  E. SIGN-OFF (409), on an ISOLATED config-service (OS-assigned port, a COPY of config.db, a stub FX table):
     a pre-validator legacy draft and a draft whose currency the FX table no longer quotes are refused at
     sign-off with named reasons and nothing is signed; readiness lists the problems; a validator-clean draft
     signs (the gate does not over-refuse); the FX table down is a 502 at draft and at sign-off that writes
     nothing.

Old code: B's v2 drafts do not exist, C's drafts are all accepted (200), E's sign-offs succeed; A5's ladder
carries no matrixCurrency / matrixCurrencySource.
Reads the gateway on :8080 (and writes only refused drafts there); the isolated instance never touches
./data. Binds only OS-assigned ports outside 8080-8093 / 8101-8110 / 5173.
"""
import copy
import http.server
import json
import os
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
from pathlib import Path

from doa_governed import COMMITTEE_CLASS, governed, routing_keys

GW = "http://localhost:8080"
ROOT = Path(__file__).resolve().parent.parent
MAKER, POLICY, MODEL = "pack.author.alice", "policy.betty", "modelrisk.carol"
PASS, FAIL = 0, 0
TOKEN = str(int(time.time()))


def call(method, path, body=None, actor="doa.reader", base=GW, timeout=60):
    """actor=None sends NO X-Actor header."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, txt
    except Exception as e:  # connection refused / timeout
        return 0, str(e)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:700]}")
    return bool(cond)


def note(m):
    print(f"  NOTE  {m}")


def msg(b):
    if isinstance(b, dict):
        e = b.get("error")
        if isinstance(e, dict):
            return str(e.get("message") or e)
        return str(b.get("message") or e or b)
    return str(b)


def finish():
    print(f"\n== DOA_MATRIX validation e2e: {PASS} passed, {FAIL} failed ==")
    return 0 if FAIL == 0 else 1


def must(st, b, label):
    if st != 200:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:800]}")
        global FAIL
        FAIL += 1
        sys.exit(finish())
    return b


def history(jur, base=GW):
    st, h = call("GET", f"/config/api/rulepacks/history?jurisdiction={jur}&type=DOA_MATRIX"
                 if base == GW else f"/api/rulepacks/history?jurisdiction={jur}&type=DOA_MATRIX", base=base)
    return h if st == 200 and isinstance(h, list) else []


def active(jur):
    st, p = call("GET", f"/config/api/rulepacks?jurisdiction={jur}&type=DOA_MATRIX")
    return p if st == 200 and isinstance(p, dict) else None


def lv_of(payload, authority):
    return next((lv for lv in payload.get("levels") or [] if lv.get("authority") == authority), None)


# =========================================================================== A
print("== A. Preconditions ==")
st, fx = call("GET", "/limits/api/limits/eod/fx")
fx = must(st, fx, "limit-service FX table")
QUOTABLE = {str(fx.get("base")).upper()} | {k.upper() for k, v in (fx.get("rates") or {}).items() if v}
check("A1 limit-service quotes INR and AED (the matrix currencies the seeds declare)",
      {"INR", "AED"} <= QUOTABLE, str(sorted(QUOTABLE)))
UNQUOTABLE = next((c for c in ("JPY", "CHF", "SEK", "NOK", "ZAR", "BRL", "KRW", "MXN", "PLN", "THB")
                   if c not in QUOTABLE), None)
check("A2 non-vacuity: an ISO 4217 currency the FX table cannot quote exists", UNQUOTABLE is not None,
      str(sorted(QUOTABLE)))

ACTIVE0 = {j: active(j) for j in ("IN-RBI", "AE-CBUAE")}
check("A3 both jurisdictions have an effective DOA_MATRIX", all(ACTIVE0.values()), str(ACTIVE0.keys()))
LADDER0 = {}
for j in ("IN-RBI", "AE-CBUAE"):
    st, lad = call("GET", f"/decision/api/decisions/doa/ladder?jurisdiction={j}")
    LADDER0[j] = lad if st == 200 else None
check("A4 decision-service serves the routing ladder for both", all(LADDER0.values()), "")
# A5: the ladder NAMES the currency its tiers are compared in, resolved by routing's own DoaExposure.matrixCurrency
# (the Rule Packs DOA readout used to mirror decision-service's default jurisdiction-currency map to name it).
# Expected independently: the active pack's declared currency / matrix_currency -> PACK; else the jurisdiction's
# default (helix.decision.doa.jurisdiction-currency, unset in every shipped config: IN-RBI=INR, AE-CBUAE=AED).
JUR_DEFAULT_CCY = {"IN-RBI": "INR", "AE-CBUAE": "AED"}
for j in ("IN-RBI", "AE-CBUAE"):
    lad, act = LADDER0[j] or {}, ACTIVE0[j] or {}
    pl = act.get("payload") or {}
    declared = next((str(pl[k]).strip().upper() for k in ("currency", "matrix_currency")
                     if isinstance(pl.get(k), str) and pl.get(k).strip()), None)
    want = (declared, "PACK") if declared else (JUR_DEFAULT_CCY[j], "JURISDICTION_DEFAULT")
    check(f"A5 [{j}] the ladder names its matrix currency {want[0]} (source {want[1]}) for the active pack"
          f" {act.get('code')} v{act.get('version')}",
          (lad.get("matrixCurrency"), lad.get("matrixCurrencySource")) == want
          and lad.get("pack") == f"{act.get('code')} v{act.get('version')}" and "matrixCurrencyProblem" not in lad
          and want[0] == JUR_DEFAULT_CCY[j],
          str({k: lad.get(k, "<absent>") for k in ("pack", "matrixCurrency", "matrixCurrencySource",
                                                    "matrixCurrencyProblem")}))
HIST0 = {j: len(history(j)) for j in ("IN-RBI", "AE-CBUAE")}

# =========================================================================== B
print("== B. The seeded v1 fails the validator; the corrected v2 ships as an unsigned draft that passes ==")
for jur, v1code, v2code, ccy in (("IN-RBI", "rbi_doa_matrix", "rbi_doa_matrix_v2", "INR"),
                                 ("AE-CBUAE", "cbuae_doa_matrix", "cbuae_doa_matrix_v2", "AED")):
    hist = history(jur)
    v1 = next((p for p in hist if p.get("code") == v1code and int(p.get("version") or 0) == 1), None)
    v2s = [p for p in hist if p.get("code") == v2code]
    if not check(f"B1 [{jur}] the seeded v1 ({v1code} v1) and exactly one {v2code} are on the line",
                 v1 is not None and len(v2s) == 1, f"v1={v1 is not None} v2 rows={len(v2s)}"):
        continue
    v2 = v2s[0]
    st, dv1 = call("POST", "/config/api/rulepacks/doa-matrix/validate", v1["payload"])
    probs = " | ".join((dv1 or {}).get("problems") or []) if isinstance(dv1, dict) else str(dv1)
    check(f"B2 [{jur}] the seeded v1 FAILS the validator, named: no declared currency, committee-class tiers"
          " not declaring a committee / quorum",
          st == 200 and dv1.get("valid") is False and "no declared matrix currency" in probs
          and "CREDIT_COMMITTEE): a committee-class authority must declare committee: true" in probs
          and "BOARD_COMMITTEE): a committee-class authority must declare committee: true" in probs
          and "integer quorum >= 2" in probs, f"{st} {probs}")
    check(f"B3 [{jur}] {v2code} is an UNSIGNED, INACTIVE draft authored by 'seed' at a version above v1",
          v2.get("active") is False and not v2.get("policySignedOffBy") and not v2.get("modelRiskSignedOffBy")
          and v2.get("createdBy") == "seed" and int(v2.get("version") or 0) > 1,
          str({k: v2.get(k) for k in ("active", "version", "createdBy", "policySignedOffBy", "modelRiskSignedOffBy")}))
    p2 = v2.get("payload") or {}
    check(f"B4 [{jur}] v2 keeps v1's tiers exactly (thresholds, grades, authorities)",
          routing_keys(p2) == routing_keys(v1["payload"]), str(routing_keys(p2)))
    check(f"B5 [{jur}] v2 declares the matrix currency {ccy} and committee + quorum 2 on CREDIT_COMMITTEE and"
          " BOARD_COMMITTEE",
          p2.get("currency") == ccy
          and all((lv_of(p2, a) or {}).get("committee") is True and (lv_of(p2, a) or {}).get("quorum") == 2
                  for a in COMMITTEE_CLASS), str([(lv.get("authority"), lv.get("committee"), lv.get("quorum"))
                                                  for lv in p2.get("levels") or []]))
    check(f"B6 [{jur}] v2 labels the individual tiers as individual (committee false, no 'Committee' label)",
          all((lv_of(p2, a) or {}).get("committee") is False
              and "committee" not in str((lv_of(p2, a) or {}).get("committee_label")).lower()
              for a in ("RM_HEAD", "CREDIT_OFFICER")),
          str([(lv.get("authority"), lv.get("committee_label")) for lv in p2.get("levels") or []]))
    ill = p2.get("illustrative") or {}
    check(f"B7 [{jur}] v2 records itself as illustrative with what the bank must confirm",
          ill.get("illustrative") is True and len(ill.get("bankMustConfirm") or []) >= 3, str(ill))
    st, dv2 = call("POST", "/config/api/rulepacks/doa-matrix/validate", p2)
    check(f"B8 [{jur}] v2 PASSES the validator (live FX table)", st == 200 and dv2.get("valid") is True,
          f"{st} {dv2}")
    st, rd = call("GET", f"/config/api/rulepacks/{v2['id']}/readiness", actor=POLICY)
    check(f"B9 [{jur}] v2's sign-off readiness lists no validator problem",
          st == 200 and rd.get("validatorProblems") == [], f"{st} {(rd or {}).get('validatorProblems')}")
    st, ss = call("GET", f"/config/api/rulepacks/doa-matrix/status?jurisdiction={jur}")
    act = ACTIVE0[jur] or {}
    st2, dact = call("POST", "/config/api/rulepacks/doa-matrix/validate", act.get("payload") or {})
    check(f"B10 [{jur}] the status read reports the ACTIVE pack against the validator (report only) and agrees"
          " with the dry-run",
          st == 200 and (ss.get("active") or {}).get("id") == act.get("id")
          and ss.get("passesValidator") == (st2 == 200 and dact.get("valid") is True), f"{st} {ss}")

# =========================================================================== C
print("== C. Every malformed DOA_MATRIX draft is a 400 naming the problem; nothing is drafted ==")
BASE = governed((ACTIVE0["IN-RBI"] or {}).get("payload") or {}, "IN-RBI")
for _lv in BASE.get("levels") or []:
    _lv.pop("min_amount", None)
st, dbase = call("POST", "/config/api/rulepacks/doa-matrix/validate", BASE)
check("C0 non-vacuity: the base payload (the active pack in validator form) passes",
      st == 200 and dbase.get("valid") is True, f"{st} {dbase}")


def at(p, i):
    return p["levels"][i]


def m_equal_max(p):
    at(p, 1)["max_amount"] = at(p, 0)["max_amount"]


def m_overlap(p):
    at(p, 1)["min_amount"] = float(at(p, 0)["max_amount"]) - 1_000_000


def m_gap(p):
    at(p, 1)["min_amount"] = float(at(p, 0)["max_amount"]) + 1_000_000


def m_no_top(p):
    p["levels"] = p["levels"][:-1]


def m_open_middle(p):
    at(p, 1)["max_amount"] = 1.7976931348623157e308


def m_top_grade(p):
    at(p, -1)["min_grade"] = "B"


def m_unknown_auth(p):
    at(p, 1)["authority"] = "SUPER_APPROVER"


def m_unknown_grade(p):
    at(p, 0)["min_grade"] = "Z+"


def m_swap_auth(p):
    at(p, 0)["authority"], at(p, 1)["authority"] = at(p, 1)["authority"], at(p, 0)["authority"]


def m_repeat_auth(p):
    at(p, 1)["authority"] = at(p, 0)["authority"]


def m_cc_not_committee(p):
    lv_of(p, "CREDIT_COMMITTEE")["committee"] = False


def m_cc_quorum1(p):
    lv_of(p, "CREDIT_COMMITTEE")["quorum"] = 1


def m_individual_committee_q1(p):
    lv_of(p, "CREDIT_OFFICER")["committee"] = True
    lv_of(p, "CREDIT_OFFICER")["quorum"] = 1


def m_default_quorum1(p):
    p["committee_default_quorum"] = 1


def m_escalation_undeclared(p):
    p["levels"] = [lv for lv in p["levels"] if lv.get("authority") != "BOARD_COMMITTEE"]
    cc = lv_of(p, "CREDIT_COMMITTEE")
    cc["max_amount"], cc["min_grade"] = 1.7976931348623157e308, "D"
    p["deviation_escalates_one_level"] = True


def m_no_currency(p):
    p.pop("currency", None)
    p.pop("matrix_currency", None)


def m_bad_iso(p):
    p["currency"] = "ZZZ"


def m_unquotable(p):
    p["currency"] = UNQUOTABLE


def m_disagree(p):
    p["currency"], p["matrix_currency"] = "INR", "AED"


CASES = [
    ("tiers not strictly increasing (equal max_amount)", m_equal_max, "levels not strictly increasing"),
    ("overlap at a declared boundary", m_overlap, "overlap at a boundary"),
    ("gap at a declared boundary", m_gap, "gap at a boundary"),
    ("no open-ended top tier", m_no_top, "no open-ended top tier"),
    ("an open-ended tier below the top", m_open_middle, "open-ended (no upper limit) but not the top tier"),
    ("top tier not accepting grade D", m_top_grade, "accepts grades only down to B"),
    ("unknown authority", m_unknown_auth, "unknown authority 'SUPER_APPROVER'"),
    ("unknown grade", m_unknown_grade, "is not a grade of the ladder"),
    ("authorities not ascending", m_swap_auth, "authority not strictly ascending"),
    ("a repeated authority", m_repeat_auth, "read from its FIRST tier only"),
    ("committee-class tier not declaring a committee", m_cc_not_committee,
     "CREDIT_COMMITTEE): a committee-class authority must declare committee: true"),
    ("committee-class quorum 1", m_cc_quorum1, "CREDIT_COMMITTEE): a committee must declare an integer quorum >= 2"),
    ("a declared committee at quorum 1", m_individual_committee_q1,
     "CREDIT_OFFICER): a committee must declare an integer quorum >= 2"),
    ("committee_default_quorum 1", m_default_quorum1, "committee_default_quorum 1 must be an integer >= 2"),
    ("deviation escalation onto an undeclared tier", m_escalation_undeclared,
     "deviation escalation from CREDIT_COMMITTEE lands on BOARD_COMMITTEE"),
    ("no declared currency", m_no_currency, "no declared matrix currency"),
    ("a non-ISO currency", m_bad_iso, "currency 'ZZZ' is not an ISO 4217 currency code"),
    (f"an ISO currency the FX table cannot quote ({UNQUOTABLE})", m_unquotable,
     f"currency {UNQUOTABLE} is not quotable by limit-service's FX table"),
    ("currency and matrix_currency disagree", m_disagree, "disagree"),
]
for label, mutate, needle in CASES:
    payload = copy.deepcopy(BASE)
    mutate(payload)
    st, b = call("POST", "/config/api/rulepacks",
                 {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": "doa_validation_probe_" + TOKEN,
                  "payload": payload}, actor=MAKER)
    text = msg(b)
    ok = check(f"C [{label}] draft refused 400, named", st == 400 and "DOA_MATRIX draft refused" in text
               and needle in text, f"{st} {text}")
    st2, dv = call("POST", "/config/api/rulepacks/doa-matrix/validate", payload)
    check(f"C [{label}] the dry-run names the same problem", st2 == 200 and dv.get("valid") is False
          and any(needle in p for p in dv.get("problems") or []), f"{st2} {dv}")

multi = copy.deepcopy(BASE)
m_no_currency(multi)
m_cc_not_committee(multi)
m_no_top(multi)
st, b = call("POST", "/config/api/rulepacks",
             {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": "doa_validation_probe_" + TOKEN,
              "payload": multi}, actor=MAKER)
text = msg(b)
check("C [several problems] every problem is named in one 400",
      st == 400 and "no declared matrix currency" in text and "must declare committee: true" in text
      and "no open-ended top tier" in text, f"{st} {text}")
st, b = call("POST", "/config/api/rulepacks", {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX",
                                               "payload": BASE}, actor=None)
check("C [header-less] a DOA_MATRIX draft without X-Actor is 400 before any FX read", st == 400, f"{st} {msg(b)}")
check("C nothing was drafted on either line by any refusal",
      {j: len(history(j)) for j in ("IN-RBI", "AE-CBUAE")} == HIST0, str(HIST0))

# =========================================================================== D
print("== D. The active packs and the routing ladder are byte-identical ==")
for j in ("IN-RBI", "AE-CBUAE"):
    now = active(j)
    check(f"D1 [{j}] the active DOA_MATRIX is the same row, version and payload",
          now is not None and (now.get("id"), now.get("version"), now.get("payload"))
          == (ACTIVE0[j].get("id"), ACTIVE0[j].get("version"), ACTIVE0[j].get("payload")),
          str(((now or {}).get("code"), (now or {}).get("version"))))
    check(f"D2 [{j}] the active pack is not a seeded v2 draft (no restart activates it)",
          now is not None and not str(now.get("code")).endswith("_v2"), str((now or {}).get("code")))
    st, lad = call("GET", f"/decision/api/decisions/doa/ladder?jurisdiction={j}")
    check(f"D3 [{j}] decision-service's routing ladder is byte-identical",
          st == 200 and json.dumps(lad, sort_keys=True) == json.dumps(LADDER0[j], sort_keys=True), f"{st}")

# =========================================================================== E
print("== E. Isolated config-service: sign-off refusals (409), FX table down (502) ==")
JAR = ROOT / "config-service" / "target" / "config-service.jar"
LIVE_DB = Path(os.environ.get("HELIX_DATA_DIR", str(ROOT / "data"))) / "config.db"
FORBIDDEN = set(range(8080, 8094)) | set(range(8101, 8111)) | {5173}


def free_port():
    while True:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        if p not in FORBIDDEN:
            return p


class FxStub(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    down = False

    def log_message(self, *a):
        pass

    def do_GET(self):
        if FxStub.down or self.path.split("?")[0] != "/api/limits/eod/fx":
            body, status = b'{"error":"down"}', 503
        else:
            body = json.dumps({"base": "INR", "rates": {"INR": 1.0, "USD": 83.2, "AED": 22.65}}).encode()
            status = 200
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)


def jar_is_this_build():
    try:
        with zipfile.ZipFile(JAR) as z:
            return any(n.endswith("com/helix/config/service/DoaMatrixValidator.class") for n in z.namelist())
    except Exception:
        return False


PROC, TMP, HTTPD = None, None, None
if not JAR.exists() or not jar_is_this_build():
    check("E0 config-service.jar is this build (contains DoaMatrixValidator)", False,
          f"{JAR} — build with `mvn -DskipTests clean package` first")
elif not LIVE_DB.exists():
    check("E0 the live config.db is readable", False, str(LIVE_DB))
else:
    try:
        TMP = tempfile.mkdtemp(prefix="helix-doav-")
        dbp = os.path.join(TMP, "config.db")
        src = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True)
        dst = sqlite3.connect(dbp)
        src.backup(dst)
        src.close()
        tmpl = dst.execute("SELECT effective_from, created_at FROM rule_packs WHERE created_at IS NOT NULL "
                           "LIMIT 1").fetchone()
        seeded_v1 = next((p for p in history("IN-RBI") if p.get("code") == "rbi_doa_matrix"
                          and int(p.get("version") or 0) == 1), None)
        legacy_payload = (seeded_v1 or {}).get("payload") or {}
        clean = copy.deepcopy(BASE)
        stale_fx = copy.deepcopy(BASE)
        stale_fx["currency"] = "EUR"         # quotable when drafted (live table); the stub no longer quotes it
        # A draft that names an authority off the Authorities ladder but is otherwise clean — planted, since the
        # draft gate (C, 400) refuses to author it: the SIGN-OFF gate must refuse it on its own (409).
        off_ladder = copy.deepcopy(BASE)
        m_unknown_auth(off_ladder)
        J = {"legacy": "DOAV-L" + TOKEN[-5:], "fx": "DOAV-F" + TOKEN[-5:], "clean": "DOAV-C" + TOKEN[-5:],
             "offladder": "DOAV-U" + TOKEN[-5:]}
        rows = {"legacy": legacy_payload, "fx": stale_fx, "clean": clean, "offladder": off_ladder}
        for k, pay in rows.items():
            dst.execute("INSERT INTO rule_packs (active, code, created_at, created_by, effective_from, jurisdiction,"
                        " payload, type, version, based_on_version) VALUES (0, ?, ?, 'doa.legacy.author', ?, ?, ?,"
                        " 'DOA_MATRIX', 1, 0)", ("doav_" + k, tmpl[1], tmpl[0], J[k], json.dumps(pay)))
        dst.commit()
        IDS = {k: dst.execute("SELECT id FROM rule_packs WHERE jurisdiction = ?", (J[k],)).fetchone()[0] for k in J}
        dst.close()
        check("E0 non-vacuity: the legacy fixture is the seeded v1 shape (no currency, no committee declared)",
              bool(legacy_payload.get("levels")) and not legacy_payload.get("currency")
              and not any(lv.get("committee") for lv in legacy_payload.get("levels") or []), "")

        port, fxport = free_port(), free_port()
        while fxport == port:
            fxport = free_port()
        http.server.ThreadingHTTPServer.allow_reuse_address = True
        HTTPD = http.server.ThreadingHTTPServer(("127.0.0.1", fxport), FxStub)
        threading.Thread(target=HTTPD.serve_forever, daemon=True).start()
        env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=TMP,
                   LIMIT_SERVICE_URL=f"http://127.0.0.1:{fxport}",
                   AUTOSCORING_SERVICE_URL=f"http://127.0.0.1:{free_port()}",
                   RISK_SERVICE_URL=f"http://127.0.0.1:{free_port()}")
        log = open(os.path.join(TMP, "out.log"), "w")
        PROC = subprocess.Popen(["java", "-jar", str(JAR)], env=env, cwd=str(ROOT), stdout=log,
                                stderr=subprocess.STDOUT)
        ISO = f"http://127.0.0.1:{port}"
        up = False
        deadline = time.time() + 150
        while time.time() < deadline and PROC.poll() is None:
            st, hb = call("GET", "/actuator/health", base=ISO, actor=None, timeout=5)
            if st == 200 and isinstance(hb, dict) and hb.get("status") == "UP":
                up = True
                break
            time.sleep(1)
        if not check("E0 the isolated config-service boots on the copied database", up,
                     open(os.path.join(TMP, "out.log")).read()[-1500:]):
            raise RuntimeError("isolated config-service did not boot")

        def iso(method, path, body=None, actor=None):
            return call(method, path, body, actor=actor, base=ISO)

        def signed(k):
            st, p = iso("GET", f"/api/rulepacks/{IDS[k]}", actor="doa.reader")
            return (p or {}).get("policySignedOffBy"), (p or {}).get("modelRiskSignedOffBy"), (p or {}).get("active")

        st, b = iso("POST", f"/api/rulepacks/{IDS['legacy']}/signoff?control=policy", actor=POLICY)
        text = msg(b)
        check("E1 a pre-validator legacy draft (seeded v1 shape) is refused at SIGN-OFF, 409, named",
              st == 409 and "DOA_MATRIX sign-off refused" in text and "no declared matrix currency" in text
              and "must declare committee: true" in text, f"{st} {text}")
        check("E1 nothing was signed", signed("legacy") == (None, None, False), str(signed("legacy")))
        st, rd = iso("GET", f"/api/rulepacks/{IDS['legacy']}/readiness", actor=POLICY)
        check("E2 readiness lists the validator problems and the policy control is not eligible",
              st == 200 and any("no declared matrix currency" in p for p in rd.get("validatorProblems") or [])
              and (rd.get("policy") or {}).get("eligible") is False, f"{st} {rd}")
        st, b = iso("POST", f"/api/rulepacks/{IDS['fx']}/signoff?control=policy", actor=POLICY)
        text = msg(b)
        check("E3 a draft whose currency the FX table no longer quotes (EUR) is refused at SIGN-OFF, 409, named",
              st == 409 and "currency EUR is not quotable by limit-service's FX table" in text, f"{st} {text}")
        check("E3 nothing was signed", signed("fx") == (None, None, False), str(signed("fx")))
        st, b = iso("POST", f"/api/rulepacks/{IDS['offladder']}/signoff?control=policy", actor=POLICY)
        text = msg(b)
        check("E3b a draft naming an authority off the Authorities ladder (otherwise clean) is refused at SIGN-OFF,"
              " 409, naming it", st == 409 and "DOA_MATRIX sign-off refused" in text
              and "unknown authority 'SUPER_APPROVER'" in text, f"{st} {text}")
        check("E3b nothing was signed", signed("offladder") == (None, None, False), str(signed("offladder")))
        st, b = iso("POST", f"/api/rulepacks/{IDS['clean']}/signoff?control=policy", actor=POLICY)
        check("E4 a validator-clean draft takes the policy signature (the gate does not over-refuse)",
              st == 200 and (b or {}).get("policySignedOffBy") == POLICY, f"{st} {msg(b)}")
        st, b = iso("POST", f"/api/rulepacks/{IDS['clean']}/signoff?control=model-risk", actor=MODEL)
        check("E4 ... and the model-risk signature activates it (isolated instance, its own jurisdiction)",
              st == 200 and (b or {}).get("active") is True, f"{st} {msg(b)}")
        st, ev = iso("GET", f"/api/audit/subject?type=RulePack&id={IDS['clean']}", actor="doa.reader")
        so = [e for e in (ev if isinstance(ev, list) else []) if e.get("eventType") == "RULEPACK_SIGNOFF"]
        check("E5 the HUMAN sign-off events record the DOA validation and the verified currency",
              len(so) == 2 and all(e.get("actorType") == "HUMAN" for e in so)
              and all(((e.get("detail") or {}).get("doaMatrixValidated") is True
                       and (e.get("detail") or {}).get("fxQuotableVerified") is True
                       and (e.get("detail") or {}).get("matrixCurrency") == "INR") for e in so),
              json.dumps([e.get("detail") for e in so])[:600])

        FxStub.down = True
        h0 = sum(len(history(j, base=ISO)) for j in (J["legacy"], J["clean"], "IN-RBI"))
        st, b = iso("POST", "/api/rulepacks", {"jurisdiction": J["clean"], "type": "DOA_MATRIX", "payload": clean},
                    actor=MAKER)
        check("E6 FX table down: a DOA_MATRIX draft is a 502 naming limit-service's FX table, nothing written",
              st == 502 and "FX table" in msg(b), f"{st} {msg(b)}")
        st, b = iso("POST", f"/api/rulepacks/{IDS['legacy']}/signoff?control=policy", actor=POLICY)
        check("E7 FX table down: a DOA_MATRIX sign-off is a 502, nothing signed",
              st == 502 and "FX table" in msg(b) and signed("legacy") == (None, None, False), f"{st} {msg(b)}")
        check("E7 nothing was drafted while the FX table was down",
              sum(len(history(j, base=ISO)) for j in (J["legacy"], J["clean"], "IN-RBI")) == h0, "")
        st, b = iso("POST", "/api/rulepacks", {"jurisdiction": J["clean"], "type": "SCORECARD",
                                               "payload": {"weights": {}}}, actor=MAKER)
        check("E8 FX table down affects DOA_MATRIX only: another pack type still drafts", st == 200, f"{st} {msg(b)}")
        FxStub.down = False
    except RuntimeError:
        pass
    finally:
        if PROC is not None:
            try:
                PROC.send_signal(signal.SIGTERM)
                PROC.wait(timeout=25)
            except Exception:
                try:
                    PROC.kill()
                except Exception:
                    pass
        if HTTPD is not None:
            try:
                HTTPD.shutdown()
                HTTPD.server_close()
            except Exception:
                pass
        if TMP:
            shutil.rmtree(TMP, ignore_errors=True)

sys.exit(finish())
