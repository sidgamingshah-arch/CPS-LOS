#!/usr/bin/env python3
"""
U4 lane c: guarantee schemes as a security kind beside collateral, on a PRIVATE stack
(scripts/_islamic_fixture.py over _ai_safety_harness.Stack, OS-assigned ports, all twelve *_SERVICE_URLs pinned),
driven through its gateway. Risk's ORIGINATION_SERVICE_URL points at a small forwarding proxy in this process that
counts every `/guarantee-covers` request and, on a switch, answers 503 for that path only.

  1. the GUARANTEE_SCHEME validator (400 for each problem), maker-checker, the seeded illustrative scheme inactive;
  2. propose refusals, each writing nothing; one PROPOSED cover per facility, also under two parallel proposals;
  3. cover amounts recomputed by hand: uncapped, capped, a HALF_UP tie at the minor unit, a zero-minor-unit currency;
  4. confirm: the proposer 403, twice 409, a scheme version moved 409, a facility amount moved 409, supersede;
  5. withdraw needs a reason; once the deal is routed every cover act is 409 STRUCTURE_LOCKED;
  6. the deal-of-record read: covers of record, FACILITY_REMOVED / FACILITY_MOVED under `excluded`, no figure;
  7. the LGD_MAP `guarantee_cover` schema: draft 400, sign-off 409 on a stored block made invalid, a valid one drafts;
  8. byte-identity under the shipped pack: a covered deal rates like an uncovered one, no key, ZERO cover reads;
  9. activation: the existing rating and price unmoved, an override keeps its lgd, a fresh rating blends
     (0.45 base, a 60% share at 0.10 = 0.24), pinned; the re-price moves, capital does not;
 10. not counted: a cover on a facility outside EAD (only the primary is inside it), a scheme not in the block, a
     cover above EAD, a covered LGD above the base;
 11. strictness: the covers read failing makes `POST /rate` 502 and adds no rating row;
 12. figures of record across every cover act (rating rows, capital, pricing, collaterals, facilities, spread, locks,
     exposure norms, status) byte-identical;
 13. the fee through the charges schedule (PERCENT_OF_COVER): the validator, a line = rate x cover amount only for a
     facility covered under the schedule's scheme, a waiver STALE once the cover is superseded, no cover read by
     decision-service while only an ordinary schedule is in force, and a 502 while a cover schedule is and the read
     fails;
 14. (run first, before setup) the base posture: `e2e_base_posture --live` passes on the untouched private store and
     a copy without u4-c.json fails naming this lane's three ACTION_ROLE keys;
 and last, with config-service stopped, a proposal is 502 and writes nothing.

Run:  python3 scripts/e2e_guarantee_schemes.py        (needs the jars: mvn -DskipTests clean package)
"""
import datetime
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from decimal import Decimal, ROUND_HALF_UP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _islamic_fixture as F  # noqa: E402
from _islamic_fixture import msg, g, must  # noqa: E402

R = H.Results()
TODAY = datetime.date.today()
EICAR = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
AI_AGENT, SERVICE_BOT = "guarantee.ai.agent", "guarantee.service.bot"
DUAL = "guarantee.dual.person"
AI_CONF, SVC_CONF = "guarantee.ai.confirmer", "guarantee.service.confirmer"   # hold the CONFIRM role: only the kind refuses   # holds BOTH the propose and the confirm role: only the SoD rule refuses it


def check(name, cond, detail=""):
    R.check(name, cond, detail)


# ------------------------------------------------------------------ the counting / failing proxy (risk -> origination)

class Proxy:
    """Forwards every request to the private origination-service (resolved per request, so it can be built before the
    stack boots); counts `/guarantee-covers` reads and answers 503 for that path alone while `failing` is set."""

    def __init__(self):
        self.stack = None
        self.count = 0
        self.failing = False
        self.lock = threading.Lock()
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self):
                covers = "/guarantee-covers" in self.path
                with proxy.lock:
                    if covers:
                        proxy.count += 1
                    failing = proxy.failing
                if covers and failing:
                    out = json.dumps({"status": 503, "message": "the covers read is failing (e2e proxy)"}).encode()
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return
                data = H.read_body(self) or None
                req = urllib.request.Request(proxy.stack.url("origination") + self.path, data=data,
                                             method=self.command)
                for k, v in self.headers.items():
                    if k.lower() not in ("host", "content-length", "connection", "transfer-encoding"):
                        req.add_header(k, v)
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                try:
                    with opener.open(req, timeout=90) as r:
                        st, out, ct = r.status, r.read(), r.headers.get("Content-Type", "application/json")
                except urllib.error.HTTPError as e:
                    st, out, ct = e.code, e.read(), e.headers.get("Content-Type", "application/json")
                self.send_response(st)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _do

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.srv.server_address[1]}"

    def reads(self):
        with self.lock:
            return self.count


# ------------------------------------------------------------------ helpers

def master_in(mtype, key, payload, jurisdiction=None, approve=True, maker="config.admin", checker="config.checker"):
    st, rec = g("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": jurisdiction,
                                                         "payload": payload}, actor=maker)
    if st != 200 or not approve:
        return st, rec
    return g("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor=checker)


def scheme(**over):
    p = {"label": "Guarantee scheme (e2e)", "guarantor": "Agency A", "coverPct": 0.6, "active": True,
         "illustrative": True}
    p.update(over)
    return {k: v for k, v in p.items() if v is not None}


def invalidate_rbac():
    for svc in ("origination", "risk", "decision", "config"):
        H.call(F.STACK.url(svc), "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")


def unsecured_app(tag, amount=1_000_000, ftype="TERM_LOAN"):
    """A BH-CBB application with no security: its LGD key is SENIOR_UNSECURED (0.45 in the shipped pack)."""
    cp = F.make_party(tag)
    app = must(*g("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": F.BH, "segment": "MID_CORPORATE", "facilityType": ftype, "requestedAmount": amount,
        "currency": "BHD", "tenorMonths": 36, "purpose": "Working capital", "secured": False}, actor="rm.user"),
        f"application {tag}")
    ref = app["reference"]
    must(*g("POST", f"/origination/api/applications/{ref}/spread", {"periods": F.bh_periods(0.01)},
            actor="analyst.user"), "spread")
    must(*g("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    return ref


def facilities(ref):
    return must(*g("GET", f"/origination/api/applications/{ref}/facilities"), f"facilities {ref}")


def primary(ref):
    return facilities(ref)[0]["id"]


def add_facility(ref, amount, currency="BHD", ftype="TERM_LOAN"):
    return must(*g("POST", f"/origination/api/applications/{ref}/facilities",
                   {"facilityType": ftype, "amount": amount, "currency": currency, "tenorMonths": 36,
                    "purpose": "Second line"}, actor="rm.user"), f"add facility {ref}")["id"]


def source(ref, text="Guarantee issued by Agency A under the scheme, covering the facility as stated."):
    st, b = F.upload("origination", "Application", ref, text, actor="rm.user", filename="guarantee.txt")
    return must(st, b, f"upload the guarantee of {ref}")["id"]


def propose(ref, fid, body, actor="rm.user"):
    return g("POST", f"/origination/api/applications/{ref}/facilities/{fid}/guarantee-covers", body, actor=actor)


def confirm(ref, fid, cid, actor="credit.officer"):
    return g("POST", f"/origination/api/applications/{ref}/facilities/{fid}/guarantee-covers/{cid}/confirm",
             actor=actor)


def withdraw(ref, fid, cid, reason, actor="rm.user"):
    return g("POST", f"/origination/api/applications/{ref}/facilities/{fid}/guarantee-covers/{cid}/withdraw",
             {"reason": reason} if reason is not None else {}, actor=actor)


def cover_of(ref, fid, code, src):
    """Propose and confirm a cover; the confirmed view."""
    p = must(*propose(ref, fid, {"schemeCode": code, "sourceDocumentId": src}), f"propose {code} on {ref}")
    return must(*confirm(ref, fid, p["id"]), f"confirm {code} on {ref}")


def deal_covers(ref):
    st, b = g("GET", f"/origination/api/applications/{ref}/guarantee-covers")
    return b if st == 200 else {"_status": st, "_body": b}


def cover_rows():
    with F.db("origination") as db:
        return db.execute("SELECT count(*) FROM facility_guarantee_covers").fetchone()[0]


def rating_rows(ref):
    with F.db("risk") as db:
        db.row_factory = None
        cur = db.execute("SELECT * FROM ratings WHERE application_reference = ? ORDER BY id", (ref,))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def rating(ref):
    return F.risk_summary(ref).get("rating") or {}


def breakdown(r):
    b = r.get("scoreBreakdown") or {}
    return json.loads(b) if isinstance(b, str) else b


def rate(ref, confirm_it=True):
    r = must(*g("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
    if confirm_it:
        must(*g("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), f"confirm rating {ref}")
    return r


def capital(ref):
    return must(*g("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {ref}")


def d(x):
    return Decimal(str(x))


def record_of(ref):
    """Every figure / row of record a cover act must leave untouched."""
    rs = F.risk_summary(ref)
    out = {"ratingRows": rating_rows(ref), "capital": rs.get("capital"), "pricing": rs.get("pricing")}
    for k, path in (("collaterals", f"/origination/api/applications/{ref}/collaterals"),
                    ("facilities", f"/origination/api/applications/{ref}/facilities"),
                    ("spread", f"/origination/api/applications/{ref}/spread-of-record"),
                    ("locks", f"/origination/api/applications/{ref}/locks"),
                    ("norms", f"/decision/api/decisions/{ref}/exposure-norms")):
        st, b = g("GET", path, actor="credit.ops")
        if k == "norms" and isinstance(b, dict):
            b = {kk: vv for kk, vv in b.items() if kk not in ("evaluatedAt", "asOf", "generatedAt")}
        out[k] = [st, b]
    st, app = g("GET", f"/origination/api/applications/{ref}")
    out["status"] = (app or {}).get("status") if st == 200 else st
    # u4c-suites-docs-8: the CAD checklist a case opened now would carry (key, item descriptions, basis). Opening a
    # case needs no decision and touches no origination lock; the basis is on its CAD_INITIATED audit event.
    st, cad = g("POST", "/decision/api/cad/cases", {"applicationRef": ref, "counterpartyName": ref, "cpType": "NEW"},
                actor="cad.officer")
    case = (cad or {}).get("cadCase") or {}
    st_a, evs = g("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
    ev = next((e for e in reversed(evs or []) if e.get("eventType") == "CAD_INITIATED"
               and (e.get("detail") or {}).get("caseId") == case.get("id")), {}) if st_a == 200 else {}
    det = ev.get("detail") or {}
    out["cad"] = [st, case.get("checklistKey"), sorted(i.get("description") for i in (cad or {}).get("items") or []),
                  det.get("basis"), det.get("baseKey"), det.get("facilities"), det.get("collaterals"),
                  bool(case.get("id")) and bool(ev)]
    return H.canon(out)


# ------------------------------------------------------------------ §14 the base posture, clean and removed

BASE_POSTURE_FILES = ("scripts/e2e_base_posture.py", "scripts/_knowledge_harness.py",
                      "scripts/client_content_policy.json", "config/base-posture/README.md")
LANE_KEYS = ("guarantee-cover-propose", "guarantee-cover-confirm", "report-request-assign")


def base_posture_pair(stack):
    """u4c-suites-docs-1: `e2e_base_posture --live` over this private stack's untouched store passes with the shipped
    declarations, and a copy of the audit whose in-force.d lacks u4-c.json FAILS naming this lane's three ACTION_ROLE
    keys. The audit finds its declarations from its own location, the store from HELIX_DATA_DIR and the gateway from
    HELIX_GATEWAY, so the copy needs no edit of the script."""
    import shutil
    import subprocess
    import tempfile
    print("\n-- §14 the base posture: the shipped declarations pass, u4-c.json removed fails --")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, HELIX_DATA_DIR=stack.data_dir, HELIX_GATEWAY=stack.url("gateway"))

    def audit(tree):
        r = subprocess.run([sys.executable, os.path.join(tree, "scripts", "e2e_base_posture.py"), "--live"], env=env,
                           capture_output=True, text=True, timeout=600)
        return r.returncode, r.stdout + r.stderr

    code, out = audit(root)
    tail = out.strip().splitlines()[-1:] or [""]
    check("§14 e2e_base_posture --live on the untouched private store, with the shipped declarations: exit 0, "
          "0 failed", code == 0 and " 0 failed" in tail[0], f"exit {code}: {tail[0][:200]}")
    tmp = tempfile.mkdtemp(prefix="helix-base-posture-copy-")
    try:
        for rel in BASE_POSTURE_FILES:
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            shutil.copy(os.path.join(root, rel), os.path.join(tmp, rel))
        decl = os.path.join(root, "config", "base-posture", "in-force.d")
        os.makedirs(os.path.join(tmp, "config", "base-posture", "in-force.d"))
        for f in sorted(os.listdir(decl)):
            if f.endswith(".json") and f != "u4-c.json":
                shutil.copy(os.path.join(decl, f), os.path.join(tmp, "config", "base-posture", "in-force.d", f))
        code2, out2 = audit(tmp)
        missing = [k for k in LANE_KEYS if k not in out2]
        check("§14 the same audit with u4-c.json removed fails (non-zero exit) naming guarantee-cover-propose, "
              "guarantee-cover-confirm and report-request-assign", code2 != 0 and not missing,
              f"exit {code2}, not named: {missing}; {out2.strip().splitlines()[-1:]}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ the suite

def run():
    proxy = Proxy()
    stack = F.boot("guarantee-schemes", per_service_env={"risk": {"ORIGINATION_SERVICE_URL": proxy.url},
                                                           "decision": {"ORIGINATION_SERVICE_URL": proxy.url}})
    proxy.stack = stack
    F.bind(stack, check)
    try:
        base_posture_pair(stack)   # §14 runs FIRST: before setup signs anything the live audit would report
        F.setup()
        must(*master_in("ACTOR_ROLE", AI_AGENT, {"displayName": "Guarantee suite AI agent",
                                                 "roles": ["AI_AGENT", "RM"]}), "AI agent principal")
        must(*master_in("ACTOR_ROLE", SERVICE_BOT, {"displayName": "Guarantee suite service", "roles": ["RM"],
                                                    "principalKind": "SERVICE"}), "declared SERVICE principal")
        must(*master_in("ACTOR_ROLE", AI_CONF, {"displayName": "Guarantee suite AI confirmer",
                                                "roles": ["AI_AGENT", "CREDIT_OFFICER"]}), "AI confirmer")
        must(*master_in("ACTOR_ROLE", SVC_CONF, {"displayName": "Guarantee suite service confirmer",
                                                 "roles": ["CREDIT_OFFICER"], "principalKind": "SERVICE"}),
             "declared SERVICE confirmer")
        must(*master_in("ACTOR_ROLE", DUAL, {"displayName": "Guarantee suite dual-role person",
                                             "roles": ["RM", "CREDIT_OFFICER"]}), "dual-role person")
        invalidate_rbac()

        # ------------------------------------------------------------ §1 the validator
        print("\n-- §1 the GUARANTEE_SCHEME validator --")
        bad = (
            ("an unknown key", scheme(fee=0.01)),
            ("coverPct 0", scheme(coverPct=0)),
            ("coverPct 1.00001", scheme(coverPct=1.00001)),
            ("coverPct to five decimals", scheme(coverPct=0.12345)),
            ("a cap without a currency", scheme(cap={"amount": 100000})),
            ("an amount band without amountCurrency", scheme(eligibility={"maxAmount": 5_000_000})),
            ("jurisdictions in eligibility", scheme(eligibility={"jurisdictions": ["BH-CBB"]})),
            ("an org key in eligibility", scheme(eligibility={"orgUnits": ["HO"]})),
            ("effectiveFrom after effectiveTo", scheme(effectiveFrom="2027-02-01", effectiveTo="2027-01-01")),
            ("a bad feeChargeCode shape", scheme(feeChargeCode="guarantee fee")),
            ("no active flag", {k: v for k, v in scheme().items() if k != "active"}),
        )
        for label, p in bad:
            st, b = master_in("GUARANTEE_SCHEME", "PROBE_SCHEME", p, approve=False)
            check(f"§1 a scheme with {label} is 400", st == 400, f"{st} {msg(b)[:240]}")
        st, rec = master_in("GUARANTEE_SCHEME", "MAKER_SCHEME", scheme(), approve=False)
        must(st, rec, "submit MAKER_SCHEME")
        st, b = g("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.admin")
        check("§1 the maker approving their own scheme is 403", st == 403, f"{st} {msg(b)[:200]}")
        st, rows = g("GET", "/config/api/masters/GUARANTEE_SCHEME", actor=None)
        seed = next((r for r in rows or [] if r.get("recordKey") == "ILLUSTRATIVE_GUARANTEE"), {})
        check("§1 the seeded ILLUSTRATIVE_GUARANTEE is global, inactive and illustrative",
              seed.get("payload", {}).get("active") is False and seed.get("payload", {}).get("illustrative") is True
              and not seed.get("jurisdiction"), json.dumps(seed)[:300])
        # u4c-suites-docs-4: the seeder validates with problems(); the API gate with validate(). The seeded payload
        # must pass the gate too: re-submit it, reject the re-submission, the ACTIVE seed byte-identical.
        st, resub = master_in("GUARANTEE_SCHEME", "ILLUSTRATIVE_GUARANTEE", seed.get("payload"), jurisdiction=None,
                              approve=False)
        check("§1 the seeded payload re-submitted through the API passes the gate (200)", st == 200,
              f"{st} {msg(resub)[:300]}")
        if st == 200:
            must(*g("POST", f"/config/api/masters/records/{resub['id']}/reject?comment=e2e%20probe",
                    actor="config.checker"), "reject the re-submission")
        st, rows2 = g("GET", "/config/api/masters/GUARANTEE_SCHEME", actor=None)
        seed2 = next((r for r in rows2 or [] if r.get("id") == seed.get("id")), {})
        check("§1 ...rejected, and the ACTIVE seed record is byte-identical", H.canon(seed2) == H.canon(seed),
              json.dumps(seed2)[:300])

        # the schemes the suite uses
        yesterday = (TODAY - datetime.timedelta(days=1)).isoformat()
        tomorrow = (TODAY + datetime.timedelta(days=1)).isoformat()
        for key, p, j in (
                ("S60", scheme(coverPct=0.6, eligibility={"facilityTypes": ["TERM_LOAN"]}), None),
                ("S100", scheme(coverPct=1), None),
                ("S50", scheme(coverPct=0.5), None),
                ("SCAP", scheme(coverPct=0.6, cap={"amount": 250000, "currency": "BHD"}), None),
                ("SUSDCAP", scheme(coverPct=0.6, cap={"amount": 250000, "currency": "USD"}), None),
                ("SHIGH", scheme(coverPct=0.6), None),
                ("SOTHER", scheme(coverPct=0.6), None),
                ("SOFF", scheme(active=False), None),
                ("SEXPIRED", scheme(effectiveTo=yesterday), None),
                ("SLATER", scheme(effectiveFrom=tomorrow), None),
                ("SINDIA", scheme(), "IN-RBI"),
                ("SBAND", scheme(eligibility={"maxAmount": 500000, "amountCurrency": "BHD"}), None),
                ("SBANDUSD", scheme(eligibility={"maxAmount": 5_000_000, "amountCurrency": "USD"}), None),
                ("SRCF", scheme(eligibility={"facilityTypes": ["REVOLVING_CREDIT"]}), None),
                ("SMOVE", scheme(coverPct=0.5), None)):
            must(*master_in("GUARANTEE_SCHEME", key, p, jurisdiction=j), f"scheme {key}")

        # ------------------------------------------------------------ §2 propose refusals
        print("\n-- §2 propose: every refusal writes nothing --")
        main = unsecured_app("GuarMain")
        other = unsecured_app("GuarOther")
        fid = primary(main)
        src = source(main)
        foreign = source(other)
        st, qb = F.upload("origination", "Application", main, EICAR, actor="rm.user", filename="infected.txt")
        quarantined = (qb or {}).get("id")
        good = {"schemeCode": "S60", "sourceDocumentId": src}
        rows0 = cover_rows()
        refusals = (
            ("without X-Actor is 400", propose(main, fid, good, actor=None), 400, "X-Actor"),
            ("by an AI agent is 403", propose(main, fid, good, actor=AI_AGENT), 403, None),
            ("by a declared SERVICE principal is 403", propose(main, fid, good, actor=SERVICE_BOT), 403, None),
            ("by a principal with no propose role is 403", propose(main, fid, good, actor="analyst.user"), 403, None),
            ("with an unknown key is 400", propose(main, fid, dict(good, amount=5)), 400, None),
            ("naming an unknown scheme is 404", propose(main, fid, dict(good, schemeCode="SNONE")), 404, None),
            ("under an inactive scheme is 409 NOT_IN_FORCE", propose(main, fid, dict(good, schemeCode="SOFF")), 409,
             "GUARANTEE_SCHEME_NOT_IN_FORCE"),
            ("under a scheme past its effectiveTo is 409 NOT_IN_FORCE",
             propose(main, fid, dict(good, schemeCode="SEXPIRED")), 409, "GUARANTEE_SCHEME_NOT_IN_FORCE"),
            ("under a scheme before its effectiveFrom is 409 NOT_IN_FORCE",
             propose(main, fid, dict(good, schemeCode="SLATER")), 409, "GUARANTEE_SCHEME_NOT_IN_FORCE"),
            ("under another jurisdiction's scheme is 409 OUT_OF_SCOPE",
             propose(main, fid, dict(good, schemeCode="SINDIA")), 409, "GUARANTEE_SCHEME_OUT_OF_SCOPE"),
            ("on a facility type the scheme does not cover is 409 quoting DealSelector's facilityTypes reason",
             propose(main, fid, dict(good, schemeCode="SRCF")), 409, "facilityTypes: TERM_LOAN is not one of"),
            ("above the scheme's amount band is 409 quoting the band",
             propose(main, fid, dict(good, schemeCode="SBAND")), 409, "amount band: 1000000.0 is above"),
            ("with the band in another currency is 409 quoting the band's currency",
             propose(main, fid, dict(good, schemeCode="SBANDUSD")), 409, "the band is in USD"),
            ("with the cap in another currency is 409 CURRENCY_MISMATCH",
             propose(main, fid, dict(good, schemeCode="SUSDCAP")), 409, "GUARANTEE_SCHEME_CURRENCY_MISMATCH"),
            ("evidenced by another deal's document is 409 SOURCE_NOT_SERVED",
             propose(main, fid, dict(good, sourceDocumentId=foreign)), 409, "GUARANTEE_COVER_SOURCE_NOT_SERVED"),
            ("evidenced by a quarantined document is 409 SOURCE_NOT_SERVED",
             propose(main, fid, dict(good, sourceDocumentId=quarantined)), 409, "GUARANTEE_COVER_SOURCE_NOT_SERVED"),
            ("with no source is 400", propose(main, fid, {"schemeCode": "S60"}), 400, "sourceDocumentId"),
        )
        for label, (st, b), want, needle in refusals:
            check(f"§2 a proposal {label}", st == want and (needle is None or needle in msg(b)),
                  f"{st} {msg(b)[:260]}")
        check("§2 ...and none of them wrote a cover row", cover_rows() == rows0, f"{rows0} -> {cover_rows()}")
        check("§2 the deal-of-record read is empty after the refusals",
              deal_covers(main).get("coversOfRecord") == [] and deal_covers(main).get("excluded") == [],
              json.dumps(deal_covers(main))[:200])

        # u4c-suites-docs-9: eligibility is the FACILITY's facts (type, amount, currency), never the application's.
        # On a facility other than the primary the two differ, so each proposal below passes only on the facility.
        elig = unsecured_app("GuarEligFacts")
        esrc = source(elig)
        band_fac = add_facility(elig, 300_000)
        rcf_fac = add_facility(elig, 400_000, ftype="REVOLVING_CREDIT")
        for label, fac, code in (("SBAND (max 500,000 BHD) on a 300,000 BHD facility of a 1,000,000 deal", band_fac,
                                  "SBAND"),
                                 ("SRCF (REVOLVING_CREDIT only) on a REVOLVING_CREDIT facility of a TERM_LOAN deal",
                                  rcf_fac, "SRCF")):
            st, pb_ = propose(elig, fac, {"schemeCode": code, "sourceDocumentId": esrc})
            check(f"§2 eligibility reads the facility's own facts: {label} is 200", st == 200, f"{st} {msg(pb_)[:240]}")
            if st == 200:
                must(*withdraw(elig, fac, pb_["id"], "e2e: eligibility probe"), f"withdraw the {code} probe")
            must(*g("DELETE", f"/origination/api/applications/facilities/{fac}", actor="rm.user"),
                 f"remove the {code} probe facility")

        print("\n-- §2 one PROPOSED cover per facility, also in parallel --")
        p1 = must(*propose(main, fid, good), "first proposal")
        st, b = propose(main, fid, dict(good, schemeCode="S50"), actor="credit.ops")
        check("§2 a second PROPOSED cover on the facility is 409 GUARANTEE_COVER_PENDING",
              st == 409 and "GUARANTEE_COVER_PENDING" in msg(b), f"{st} {msg(b)[:200]}")
        par = unsecured_app("GuarParallel")
        pfid, psrc = primary(par), source(par)
        before = cover_rows()
        results, barrier = [], threading.Barrier(2)

        def race(actor):
            barrier.wait()
            results.append(propose(par, pfid, {"schemeCode": "S60", "sourceDocumentId": psrc}, actor=actor))

        ts = [threading.Thread(target=race, args=(a,)) for a in ("rm.user", "credit.ops")]
        [t.start() for t in ts]
        [t.join(timeout=120) for t in ts]
        codes = sorted(st for st, _ in results)
        check("§2 two parallel proposals on one facility: exactly one 200 and one 409, one row written",
              codes == [200, 409] and cover_rows() == before + 1, f"{codes} rows {before} -> {cover_rows()}")

        # ------------------------------------------------------------ §3 amounts by hand
        print("\n-- §3 cover amounts, recomputed by hand --")
        check("§3 uncapped: 0.6 x 1,000,000.000 BHD = 600000.000 (NO_CAP)",
              d(p1["amount"]) == Decimal("600000.000") and p1["currency"] == "BHD" and p1["capBasis"] == "NO_CAP",
              json.dumps(p1)[:300])
        amt = unsecured_app("GuarAmounts")
        asrc = source(amt)
        st, cap = propose(amt, primary(amt), {"schemeCode": "SCAP", "sourceDocumentId": asrc})
        check("§3 capped: min(0.6 x 1,000,000, 250,000) = 250000.000 BHD, capBasis CAPPED",
              st == 200 and d(cap["amount"]) == Decimal("250000") and cap["capBasis"] == "CAPPED",
              f"{st} {json.dumps(cap)[:300]}")
        tie = add_facility(amt, 1000.001)
        st, tb = propose(amt, tie, {"schemeCode": "S50", "sourceDocumentId": asrc})
        want = (Decimal("0.5") * Decimal("1000.001")).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        check(f"§3 a HALF_UP tie at the minor unit: 0.5 x 1000.001 BHD = 500.0005 -> {want}",
              st == 200 and d(tb["amount"]) == want == Decimal("500.001"), f"{st} {json.dumps(tb)[:300]}")
        jpy = add_facility(amt, 1_000_001, currency="JPY")
        st, jb = propose(amt, jpy, {"schemeCode": "S50", "sourceDocumentId": asrc})
        check("§3 a zero-minor-unit currency: 0.5 x 1,000,001 JPY = 500000.5 -> 500001 JPY",
              st == 200 and d(jb["amount"]) == Decimal("500001") and jb["currency"] == "JPY",
              f"{st} {json.dumps(jb)[:300]}")

        # ------------------------------------------------------------ §4 confirm
        print("\n-- §4 confirm --")
        st, b = confirm(main, fid, p1["id"], actor="rm.user")
        check("§4 the proposer cannot confirm (403)", st == 403, f"{st} {msg(b)[:200]}")
        # rm.user holds no confirm role, so the 403 above is also the role check. A person holding BOTH roles is
        # refused only by the maker != checker rule, and the refusal names it.
        dfac = add_facility(main, 400_000)
        st, dp = propose(main, dfac, {"schemeCode": "S60", "sourceDocumentId": src}, actor=DUAL)
        must(st, dp, "dual-role proposal")
        st, b = confirm(main, dfac, dp["id"], actor=DUAL)
        check("§4 a proposer holding the confirm role too is still refused (403, the proposer rule)",
              st == 403 and "proposed guarantee cover" in msg(b), f"{st} {msg(b)[:200]}")
        for who, kind in ((AI_CONF, "an AI agent"), (SVC_CONF, "a declared SERVICE")):
            st, b = confirm(main, dfac, dp["id"], actor=who)
            check(f"§4 {kind} holding the confirm role cannot confirm (403, a person's act)",
                  st == 403 and "person's act" in msg(b), f"{st} {msg(b)[:200]}")
            st, b = withdraw(main, dfac, dp["id"], "machine withdrawal", actor=who)
            check(f"§5 {kind} holding the confirm role cannot withdraw (403, a person's act)",
                  st == 403 and "person's act" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = withdraw(main, dfac, dp["id"], "suite tidy-up", actor="rm.user")
        must(st, b, "dual-role proposal withdrawn")
        must(*g("DELETE", f"/origination/api/applications/facilities/{dfac}", actor="rm.user"), "dual-role facility removed")
        st, b = confirm(main, fid, p1["id"], actor="analyst.user")
        check("§4 a principal without guarantee-cover-confirm cannot confirm (403)", st == 403, f"{st} {msg(b)[:200]}")
        st, b = confirm(main, fid, p1["id"], actor=None)
        check("§4 confirm without X-Actor is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, c1 = confirm(main, fid, p1["id"])
        check("§4 a credit officer confirms it (200, CONFIRMED)", st == 200 and c1.get("status") == "CONFIRMED"
              and c1.get("confirmedBy") == "credit.officer", f"{st} {msg(c1)[:200]}")
        st, b = confirm(main, fid, p1["id"], actor="credit.head")
        check("§4 confirming it twice is 409 GUARANTEE_COVER_NOT_PROPOSED",
              st == 409 and "GUARANTEE_COVER_NOT_PROPOSED" in msg(b), f"{st} {msg(b)[:200]}")

        mv = add_facility(main, 400_000)
        pm = must(*propose(main, mv, {"schemeCode": "SMOVE", "sourceDocumentId": src}), "propose SMOVE")
        must(*master_in("GUARANTEE_SCHEME", "SMOVE", scheme(coverPct=0.5, label="Guarantee scheme (e2e, v2)")),
             "SMOVE v2")
        st, b = confirm(main, mv, pm["id"])
        check("§4 the scheme's version moved since the proposal: confirm is 409 GUARANTEE_SCHEME_MOVED",
              st == 409 and "GUARANTEE_SCHEME_MOVED" in msg(b), f"{st} {msg(b)[:200]}")
        must(*withdraw(main, mv, pm["id"], "scheme re-issued; propose again"), "withdraw the moved proposal")
        ps = must(*propose(main, mv, {"schemeCode": "S50", "sourceDocumentId": src}), "propose S50 on the second")
        must(*g("PATCH", f"/origination/api/applications/facilities/{mv}", {"amount": 450_000}, actor="rm.user"), "move amount")
        st, b = confirm(main, mv, ps["id"])
        check("§4 the facility amount moved since the proposal: confirm is 409 GUARANTEE_COVER_STALE",
              st == 409 and "GUARANTEE_COVER_STALE" in msg(b), f"{st} {msg(b)[:200]}")
        must(*withdraw(main, mv, ps["id"], "facility amount moved"), "withdraw the stale proposal")

        sup = unsecured_app("GuarSupersede")
        sfid, ssrc = primary(sup), source(sup)
        first = cover_of(sup, sfid, "S50", ssrc)
        second = cover_of(sup, sfid, "S60", ssrc)
        st, hist = g("GET", f"/origination/api/applications/{sup}/facilities/{sfid}/guarantee-covers")
        old = next((h for h in (hist or {}).get("history") or [] if h["id"] == first["id"]), {})
        check("§4 a newer confirmed cover SUPERSEDES the earlier one, which keeps its values",
              old.get("status") == "SUPERSEDED" and old.get("supersededBy") == second["id"]
              and d(old.get("amount")) == d(first["amount"]) and old.get("schemeCode") == "S50"
              and (hist or {}).get("coverOfRecord", {}).get("id") == second["id"], json.dumps(old)[:300])

        # ------------------------------------------------------------ §5 withdraw and the structure lock
        print("\n-- §5 withdraw; the structure lock --")
        lock = unsecured_app("GuarLocked")
        lfid, lsrc = primary(lock), source(lock)
        lc = cover_of(lock, lfid, "S60", lsrc)
        lsec = add_facility(lock, 300_000)
        lp = must(*propose(lock, lsec, {"schemeCode": "S50", "sourceDocumentId": lsrc}), "lock proposal")
        st, b = withdraw(lock, lfid, lc["id"], None)
        check("§5 a withdrawal without a reason is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, b = withdraw(lock, lfid, lc["id"], "no")
        check("§5 a withdrawal with a reason under five characters is 400", st == 400, f"{st} {msg(b)[:200]}")
        F.rate_and_capital(lock)
        F.price_accept(lock)
        st, rb = F.route(lock)
        check("§5 the deal routes", st == 200, f"{st} {msg(rb)[:200]}")
        n = cover_rows()
        for label, (st, b) in (("propose", propose(lock, lsec, {"schemeCode": "S60", "sourceDocumentId": lsrc})),
                               ("confirm", confirm(lock, lsec, lp["id"])),
                               ("withdraw", withdraw(lock, lfid, lc["id"], "after routing"))):
            check(f"§5 once routed, {label} is 409 STRUCTURE_LOCKED", st == 409 and "STRUCTURE_LOCKED" in msg(b),
                  f"{st} {msg(b)[:200]}")
        check("§5 ...and nothing was written", cover_rows() == n, "")

        # ------------------------------------------------------------ §6 the deal-of-record read
        print("\n-- §6 the deal-of-record read --")
        dr = unsecured_app("GuarRecord")
        dfid, dsrc = primary(dr), source(dr)
        rec_main = cover_of(dr, dfid, "S60", dsrc)
        gone = add_facility(dr, 200_000)
        rec_gone = cover_of(dr, gone, "S50", dsrc)
        moved = add_facility(dr, 300_000)
        rec_moved = cover_of(dr, moved, "S50", dsrc)
        pending = add_facility(dr, 100_000)
        must(*propose(dr, pending, {"schemeCode": "S50", "sourceDocumentId": dsrc}), "a pending cover")
        st, _ = g("DELETE", f"/origination/api/applications/facilities/{gone}", actor="rm.user")
        must(*g("PATCH", f"/origination/api/applications/facilities/{moved}", {"amount": 350_000}, actor="rm.user"), "move")
        view = deal_covers(dr)
        ex = {e["id"]: e["reason"] for e in view.get("excluded") or []}
        rec_ids = [c["id"] for c in view.get("coversOfRecord") or []]
        check("§6 the covers of record are the CONFIRMED ones on facilities still on the deal (a PROPOSED one is not)",
              rec_ids == [rec_main["id"]], json.dumps(view)[:400])
        check("§6 a removed facility's cover is excluded FACILITY_REMOVED, a moved one FACILITY_MOVED",
              st == 200 and ex.get(rec_gone["id"]) == "FACILITY_REMOVED" and ex.get(rec_moved["id"]) == "FACILITY_MOVED",
              json.dumps(view.get("excluded"))[:400])
        c0 = (view.get("coversOfRecord") or [{}])[0]
        check("§6 the answer states no LGD or fee figure (each is a sentence naming where it is decided)",
              isinstance(c0.get("lgdEffect"), str) and isinstance(c0.get("fee"), str)
              and not any(k in c0 for k in ("lgd", "coveredLgd", "feeAmount")), json.dumps(c0)[:300])

        # ------------------------------------------------------------ §7 the LGD pack schema
        print("\n-- §7 the LGD_MAP guarantee_cover schema --")
        base = F.active("LGD_MAP")
        good_block = {"method": "COVERED_SHARE_SUBSTITUTION", "maxCoverShare": 0.9,
                      "schemes": {"S60": {"coveredLgd": 0.10}, "S100": {"coveredLgd": 0.10},
                                  "S50": {"coveredLgd": 0.10}, "SHIGH": {"coveredLgd": 0.9}}}

        def with_block(block):
            p = json.loads(json.dumps(base["payload"]))
            p["guarantee_cover"] = block
            return p

        bad_blocks = (
            ("an unknown method", dict(good_block, method="FULL_SUBSTITUTION")),
            ("no schemes", dict(good_block, schemes={})),
            ("a coveredLgd above 1", dict(good_block, schemes={"S60": {"coveredLgd": 1.5}})),
            ("a coveredLgd to five decimals", dict(good_block, schemes={"S60": {"coveredLgd": 0.12345}})),
            ("maxCoverShare 0", dict(good_block, maxCoverShare=0)),
            ("an unknown key", dict(good_block, haircut=0.1)),
            ("an unknown key in a scheme", dict(good_block, schemes={"S60": {"coveredLgd": 0.1, "pd": 0.01}})),
            ("a non-object block", "COVERED_SHARE_SUBSTITUTION"),
        )
        for label, blk in bad_blocks:
            st, b = F.draft("LGD_MAP", base["code"], with_block(blk), f"e2e_guarantee_schemes: {label}")
            check(f"§7 an LGD_MAP draft with {label} is 400", st == 400 and "guarantee_cover" in msg(b),
                  f"{st} {msg(b)[:240]}")
        probe = must(*F.draft("LGD_MAP", base["code"], with_block(good_block), "e2e: sign-off probe"), "probe")
        F.set_pack_payload(probe["id"], with_block(dict(good_block, maxCoverShare=2)))
        st, b = F.sign(probe)
        check("§7 a draft whose stored block was made invalid is refused at sign-off (409), nothing activated",
              st == 409 and "guarantee_cover" in msg(b) and F.active("LGD_MAP")["id"] == base["id"],
              f"{st} {msg(b)[:300]}")

        # ------------------------------------------------------------ §8 byte-identity under the shipped pack
        print("\n-- §8 byte-identity under the shipped pack (no block) --")
        covered = unsecured_app("GuarCovered")
        bare = unsecured_app("GuarBare")
        csrc = source(covered)
        cov = cover_of(covered, primary(covered), "S60", csrc)
        ov = unsecured_app("GuarOverride")
        cover_of(ov, primary(ov), "S60", source(ov))
        reads0 = proxy.reads()
        for ref in (covered, bare, ov):
            F.rate_and_capital(ref)
            F.price_accept(ref)
        rc, rb_ = rating(covered), rating(bare)
        check("§8 a deal with a CONFIRMED cover rates to the same lgd as an identical deal with none (0.45)",
              rc.get("lgd") == rb_.get("lgd") == 0.45, f"{rc.get('lgd')} vs {rb_.get('lgd')}")
        check("§8 ...its breakdown has no guaranteeCover key and the same key set as the uncovered deal's",
              "guaranteeCover" not in breakdown(rc) and set(breakdown(rc)) == set(breakdown(rb_)),
              f"{sorted(breakdown(rc))} vs {sorted(breakdown(rb_))}")
        check("§8 ...and risk made ZERO /guarantee-covers reads", proxy.reads() == reads0, f"{reads0} -> {proxy.reads()}")
        p_before = F.risk_summary(covered).get("pricing") or {}
        cap_before = F.risk_summary(covered).get("capital") or {}
        rows_before = rating_rows(covered)
        read_before = H.canon(rating(covered))
        ov_before = rating(ov)

        # ------------------------------------------------------------ §9 activation and pins
        print("\n-- §9 an LGD_MAP with the block, dual-signed --")
        dr_ = must(*F.draft("LGD_MAP", base["code"], with_block(good_block), "e2e: guarantee cover block"), "draft")
        st, act = F.sign(dr_)
        check("§9 the LGD_MAP with guarantee_cover activates on a policy and a model-risk signature (two people)",
              st == 200 and (act or {}).get("active") and act.get("policySignedOffBy") != act.get("modelRiskSignedOffBy"),
              f"{st} {msg(act)[:300]}")
        new_version = (act or {}).get("version")
        check("§9 the EXISTING rating row is byte-identical (database row and read)",
              rating_rows(covered) == rows_before and H.canon(rating(covered)) == read_before, "")
        check("§9 ...and so is its price", H.canon(F.risk_summary(covered).get("pricing")) == H.canon(p_before), "")
        reads1 = proxy.reads()
        model = ov_before.get("modelGrade") or ov_before.get("finalGrade")
        ladder = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
        i = ladder.index(model) if model in ladder else 3
        st, o = g("POST", f"/risk/api/risk/{ov}/rating/override",
                  {"proposedGrade": ladder[i + 1], "reasonCode": "MANAGEMENT_QUALITY",
                   "note": "e2e: a one-notch override after the block is in force"}, actor="credit.officer")
        check("§9 an override on a rating made before the block keeps its lgd (0.45) and reads no cover",
              st == 200 and o.get("lgd") == ov_before.get("lgd") == 0.45 and proxy.reads() == reads1
              and "guaranteeCover" not in breakdown(o), f"{st} {msg(o)[:240]}")

        print("\n-- §9 a fresh rating blends --")
        fresh = rate(covered)
        gc = breakdown(fresh).get("guaranteeCover") or {}
        want = float((Decimal("0.4") * Decimal("0.45") + Decimal("0.6") * Decimal("0.10")).quantize(Decimal("0.0001")))
        check(f"§9 a fresh POST /rate gives the hand-computed LGD: 0.4 x 0.45 + 0.6 x 0.10 = {want}",
              fresh.get("lgd") == want == 0.24, f"{fresh.get('lgd')}")
        cv = (gc.get("covers") or [{}])[0]
        check("§9 breakdown.guaranteeCover pins the pack code + version, the cover id, scheme version, amount and share",
              gc.get("packCode") == base["code"] and gc.get("packVersion") == new_version and gc.get("applied") is True
              and cv.get("id") == cov["id"] and cv.get("schemeVersion") == cov["schemeVersion"]
              and d(cv.get("amount")) == Decimal("600000") and d(gc.get("coveredShare")) == Decimal("0.6")
              and cv.get("counted") is True, json.dumps(gc)[:500])
        check("§9 the rating pins the new LGD_MAP version", fresh.get("lgdPackVersion") == new_version,
              f"{fresh.get('lgdPackVersion')} vs {new_version}")
        check("§9 the fresh rating made one covers read", proxy.reads() == reads1 + 1, f"{reads1} -> {proxy.reads()}")
        cap_after = capital(covered)
        must(*F.price(covered), "re-price")
        p_after = F.risk_summary(covered).get("pricing") or {}
        check("§9 the re-price after the fresh rating moves the price (the LGD reached pricing)",
              p_after.get("id") != p_before.get("id")
              and (p_after.get("expectedLoss") != p_before.get("expectedLoss")
                   or p_after.get("recommendedRate") != p_before.get("recommendedRate")),
              f"EL {p_before.get('expectedLoss')} -> {p_after.get('expectedLoss')}")
        check("§9 ...while capital is unchanged (the cover is not collateral)",
              cap_after.get("rwa") == cap_before.get("rwa")
              and cap_after.get("capitalRequired") == cap_before.get("capitalRequired"),
              f"{cap_before.get('rwa')} -> {cap_after.get('rwa')}")

        # ------------------------------------------------------------ §10 not counted
        print("\n-- §10 what is not counted --")
        usd = unsecured_app("GuarUsd")
        usd_fac = add_facility(usd, 400_000, currency="USD")
        cover_of(usd, usd_fac, "S50", source(usd))
        r = rate(usd, confirm_it=False)
        gcu = breakdown(r).get("guaranteeCover") or {}
        check("§10 a cover on a USD facility is outside EAD (the primary's amount, always in the deal currency): "
              "COVER_FACILITY_NOT_IN_EAD, not counted, LGD = base",
              r.get("lgd") == 0.45 and (gcu.get("covers") or [{}])[0].get("reason") == "COVER_FACILITY_NOT_IN_EAD"
              and (gcu.get("covers") or [{}])[0].get("counted") is False
              and gcu.get("applied") is False, json.dumps(gcu)[:400])
        # u4c-backend-1: an uncovered primary and a covered second facility. EAD is the primary's amount, so the
        # second facility's cover must move nothing (it used to give 0.135 over the whole deal).
        unc = unsecured_app("GuarUncoveredPrimary")
        big = add_facility(unc, 5_000_000)
        ucov = cover_of(unc, big, "S50", source(unc))
        r = rate(unc, confirm_it=False)
        gcx = breakdown(r).get("guaranteeCover") or {}
        row = next((c for c in gcx.get("covers") or [] if c.get("id") == ucov["id"]), {})
        check("§10 an uncovered primary with a confirmed S50 cover on a 5,000,000 second facility: LGD stays 0.45",
              r.get("lgd") == 0.45, f"{r.get('lgd')} {json.dumps(gcx)[:400]}")
        check("§10 ...guaranteeCover.applied is false with reason NO_COVER_COUNTED",
              gcx.get("applied") is False and gcx.get("reason") == "NO_COVER_COUNTED", json.dumps(gcx)[:400])
        check("§10 ...and the cover row reads counted false with COVER_FACILITY_NOT_IN_EAD",
              row.get("counted") is False and row.get("reason") == "COVER_FACILITY_NOT_IN_EAD", json.dumps(row)[:300])
        oth = unsecured_app("GuarOtherScheme")
        cover_of(oth, primary(oth), "SOTHER", source(oth))
        r = rate(oth, confirm_it=False)
        gco = breakdown(r).get("guaranteeCover") or {}
        check("§10 a scheme the block does not name is not counted (SCHEME_NOT_IN_LGD_PACK) and LGD = base",
              r.get("lgd") == 0.45 and (gco.get("covers") or [{}])[0].get("reason") == "SCHEME_NOT_IN_LGD_PACK",
              json.dumps(gco)[:400])
        over = unsecured_app("GuarOverEad")
        osrc = source(over)
        cover_of(over, primary(over), "S100", osrc)
        side = cover_of(over, add_facility(over, 500_000), "S60", osrc)
        r = rate(over, confirm_it=False)
        gce = breakdown(r).get("guaranteeCover") or {}
        want = float(Decimal("0.1") * Decimal("0.45") + Decimal("0.9") * Decimal("0.10"))
        check(f"§10 a cover above EAD: the share is capped at maxCoverShare 0.9, LGD = 0.1 x 0.45 + 0.9 x 0.10 = {want}",
              r.get("lgd") == round(want, 4) and d(gce.get("coveredShare")) == Decimal("0.9")
              and gce.get("scaledToShare") is True, f"{r.get('lgd')} {json.dumps(gce)[:400]}")
        srow = next((c for c in gce.get("covers") or [] if c.get("id") == side["id"]), {})
        check("§10 ...on the primary's S100 alone: the S60 on the added facility reads counted false, "
              "COVER_FACILITY_NOT_IN_EAD", srow.get("counted") is False
              and srow.get("reason") == "COVER_FACILITY_NOT_IN_EAD", json.dumps(srow)[:300])
        hi = unsecured_app("GuarHighLgd")
        cover_of(hi, primary(hi), "SHIGH", source(hi))
        r = rate(hi, confirm_it=False)
        gch = breakdown(r).get("guaranteeCover") or {}
        check("§10 a coveredLgd above the base is capped at it (cappedAtBase true) and LGD = base",
              r.get("lgd") == 0.45 and (gch.get("covers") or [{}])[0].get("cappedAtBase") is True,
              f"{r.get('lgd')} {json.dumps(gch)[:400]}")

        # ------------------------------------------------------------ §11 strictness
        print("\n-- §11 strictness: the covers read failing --")
        n_rows = len(rating_rows(covered))
        proxy.failing = True
        try:
            st, b = g("POST", f"/risk/api/risk/{covered}/rate", actor="analyst.user")
        finally:
            proxy.failing = False
        check("§11 with the covers read failing, POST /rate is 502 naming origination and the covers",
              st == 502 and "origination" in msg(b) and "guarantee covers" in msg(b), f"{st} {msg(b)[:240]}")
        check("§11 ...and no rating row was added", len(rating_rows(covered)) == n_rows, "")

        # ------------------------------------------------------------ §12 figures of record across every cover act
        print("\n-- §12 figures of record across every cover act --")
        fr = unsecured_app("GuarFigures")
        F.rate_and_capital(fr)
        F.price_accept(fr)
        ffid, fsrc = primary(fr), source(fr)
        snap = record_of(fr)
        cad0 = json.loads(snap)["cad"]
        check("§12 the snapshot carries a real CAD checklist (case opened 200, its CAD_INITIATED event read, a key and "
              "items)", cad0[0] == 200 and cad0[-1] is True and bool(cad0[1]) and bool(cad0[2]) and bool(cad0[3]),
              json.dumps(cad0)[:300])
        steps = []
        pa = must(*propose(fr, ffid, {"schemeCode": "S50", "sourceDocumentId": fsrc}), "propose")
        steps.append(("propose", record_of(fr)))
        must(*confirm(fr, ffid, pa["id"]), "confirm")
        steps.append(("confirm", record_of(fr)))
        pb = must(*propose(fr, ffid, {"schemeCode": "S60", "sourceDocumentId": fsrc}), "propose the newer")
        must(*confirm(fr, ffid, pb["id"]), "confirm the newer (supersede)")
        steps.append(("supersede", record_of(fr)))
        must(*withdraw(fr, ffid, pb["id"], "the guarantee was returned"), "withdraw")
        steps.append(("withdraw", record_of(fr)))
        for label, s in steps:
            check(f"§12 after {label}: rating rows, capital, pricing, collaterals, facilities, spread, locks, "
                  f"exposure norms and status byte-identical", s == snap, "")

        # ------------------------------------------------------------ §13 the fee through the charges schedule
        print("\n-- §13 the guarantee fee: PERCENT_OF_COVER --")
        fee_deal = unsecured_app("GuarFee")
        fsrc2 = source(fee_deal)
        fprim = primary(fee_deal)
        fcov = cover_of(fee_deal, fprim, "S60", fsrc2)
        uncovered = add_facility(fee_deal, 200_000)
        other_cov = add_facility(fee_deal, 300_000)
        cover_of(fee_deal, other_cov, "S50", fsrc2)
        # u4c-suites-docs-2: an ordinary schedule IN FORCE (a percent of the limit on TERM_LOAN, BH-CBB) must not make
        # the charges read depend on origination's covers: zero cover reads with its lines present.
        limit_fee = {"label": "Limit fee (e2e)", "basis": "PERCENT_OF_LIMIT", "frequency": "ONE_TIME", "rate": 0.0025,
                     "taxCode": "EXEMPT", "illustrative": True, "active": True,
                     "when": {"facilityTypes": ["TERM_LOAN"]}}
        must(*master_in("CHARGE_SCHEDULE", "LIMIT_FEE_E2E", limit_fee, jurisdiction=F.BH), "an in-force limit fee")
        reads = proxy.reads()
        st, ch0 = g("GET", f"/decision/api/charges/{fee_deal}", actor="credit.ops")
        lim = {l.get("facilityId"): l for l in (ch0 or {}).get("lines") or [] if l.get("chargeCode") == "LIMIT_FEE_E2E"}
        check("§13 with an ordinary schedule in force and no PERCENT_OF_COVER one, the charges read makes ZERO cover "
              "reads", st == 200 and proxy.reads() == reads, f"{st} {msg(ch0)[:200]} reads {reads} -> {proxy.reads()}")
        for fac_id, amt in ((fprim, 1_000_000), (uncovered, 200_000), (other_cov, 300_000)):
            want_l = (Decimal("0.0025") * Decimal(amt)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            ln0 = lim.get(fac_id) or {}
            check(f"§13 ...its line on facility {fac_id} = 0.0025 x {amt} = {want_l} BHD on FACILITY_DEAL_AMOUNT, "
                  f"EXEMPT, net = gross (the line e2e_charges_schedule expects for this payload)",
                  d(ln0.get("gross")) == want_l and d(ln0.get("net")) == want_l and d(ln0.get("total")) == want_l
                  and ln0.get("amountBasis") == "FACILITY_DEAL_AMOUNT" and ln0.get("taxBasis") == "EXEMPT"
                  and ln0.get("currency") == "BHD" and ln0.get("status", "STATED") != "NOT_STATED",
                  json.dumps(ln0)[:400])
        u2e_note = ("Computed per main-line facility from the governed CHARGE_SCHEDULE and TAX_RATE masters (HALF_UP in "
                    "the facility's currency). A percent or slab charge is on the facility's current deal amount, not "
                    "the limit tree. Charges are not part of the price of record.")
        check("§13 ...and its note is the U2e text verbatim (no cover sentence on a deal with no cover line)",
              (ch0 or {}).get("note") == u2e_note, str((ch0 or {}).get("note")))
        must(*master_in("CHARGE_SCHEDULE", "LIMIT_FEE_E2E", dict(limit_fee, active=False), jurisdiction=F.BH),
             "retire the limit fee")

        def fee(**over):
            p = {"label": "Guarantee fee (e2e)", "basis": "PERCENT_OF_COVER", "frequency": "ONE_TIME", "rate": 0.01,
                 "guaranteeScheme": "S60", "taxCode": "EXEMPT", "waivable": True, "illustrative": True,
                 "active": True}
            p.update(over)
            return {k: v for k, v in p.items() if v is not None}

        for label, payload, needle in (
                ("PERCENT_OF_COVER without guaranteeScheme", fee(guaranteeScheme=None), "guaranteeScheme is required"),
                ("guaranteeScheme on PERCENT_OF_LIMIT", fee(basis="PERCENT_OF_LIMIT"),
                 "guaranteeScheme belongs to basis PERCENT_OF_COVER"),
                ("a malformed guaranteeScheme", fee(guaranteeScheme="s6"), "guaranteeScheme must be"),
                ("PERCENT_OF_COVER without rate", fee(rate=None), "rate is required for basis PERCENT_OF_COVER")):
            st, b = master_in("CHARGE_SCHEDULE", "GUARANTEE_FEE_PROBE", payload, approve=False)
            check(f"§13 a CHARGE_SCHEDULE with {label} is 400", st == 400 and needle in msg(b), f"{st} {msg(b)[:260]}")
        st, b = master_in("CHARGE_SCHEDULE", "GUARANTEE_FEE_PROBE",
                          {"label": "Flat probe", "basis": "FLAT", "frequency": "ONE_TIME", "currency": "BHD",
                           "amount": 100, "rate": 0.01, "taxCode": "EXEMPT", "active": True}, approve=False)
        check("§13 a FLAT schedule stating rate is refused one line per owning basis (PERCENT_OF_COVER and "
              "PERCENT_OF_LIMIT)", st == 400 and "belongs to basis PERCENT_OF_LIMIT" in msg(b)
              and "belongs to basis PERCENT_OF_COVER" in msg(b), f"{st} {msg(b)[:300]}")
        for label, payload in (("PERCENT_OF_LIMIT", {"label": "Limit probe", "basis": "PERCENT_OF_LIMIT",
                                                      "frequency": "ONE_TIME", "rate": 0.01, "taxCode": "EXEMPT",
                                                      "active": False}),
                               ("PERCENT_OF_COVER", fee(active=False))):
            st, b = master_in("CHARGE_SCHEDULE", "RATE_PROBE_" + label[-5:], payload, approve=False)
            check(f"§13 rate is accepted on {label}", st == 200, f"{st} {msg(b)[:240]}")
        must(*master_in("CHARGE_SCHEDULE", "GUARANTEE_FEE", fee()), "the guarantee fee schedule")
        reads = proxy.reads()
        st, ch = g("GET", f"/decision/api/charges/{fee_deal}", actor="credit.ops")
        lines = [l for l in (ch or {}).get("lines") or [] if l.get("chargeCode") == "GUARANTEE_FEE"]
        want = (Decimal("0.01") * d(fcov["amount"])).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        ln = lines[0] if lines else {}
        check("§13 the charges read makes exactly one cover read", st == 200 and proxy.reads() == reads + 1,
              f"{st} {reads} -> {proxy.reads()}")
        check(f"§13 the covered facility's line = 0.01 x {fcov['amount']} = {want} BHD, on the cover amount",
              len(lines) == 1 and d(ln.get("gross")) == want and ln.get("amountBasis") == "GUARANTEE_COVER_AMOUNT"
              and ln.get("currency") == "BHD", json.dumps(lines)[:500])
        check("§13 an uncovered facility, and a facility covered under another scheme, give no guarantee-fee line",
              not any(l.get("facilityId") in (uncovered, other_cov) for l in lines), json.dumps(lines)[:300])
        check("§13 with a guarantee-fee line present, the note says a PERCENT_OF_COVER charge is on the guarantee cover "
              "amount", "guarantee cover" in str((ch or {}).get("note"))
              and str((ch or {}).get("note")).startswith(u2e_note), str((ch or {}).get("note")))
        # u4c-suites-docs-2: with that schedule in force, the covers read is strict: an outage is 502, never a 200
        # without the fee line
        proxy.failing = True
        try:
            st, chx = g("GET", f"/decision/api/charges/{fee_deal}", actor="credit.ops")
        finally:
            proxy.failing = False
        check("§13 with a PERCENT_OF_COVER schedule in force and the covers read failing, the charges read is 502 "
              "naming origination", st == 502 and "origination" in msg(chx), f"{st} {msg(chx)[:300]}")
        st, w = g("POST", f"/decision/api/charges/{fee_deal}/waivers",
                  {"facilityRef": ln.get("facilityRef"), "chargeCode": "GUARANTEE_FEE", "amount": 1000,
                   "reason": "Concession on the guarantee fee"}, actor="rm.user")
        must(st, w, "propose the waiver")
        must(*g("POST", f"/decision/api/charges/waivers/{w['id']}/approve", {"reason": "Agreed"},
                actor="credit.officer"), "approve the waiver")
        st, ch1 = g("GET", f"/decision/api/charges/{fee_deal}", actor="credit.ops")
        l1 = next((l for l in (ch1 or {}).get("lines") or [] if l.get("chargeCode") == "GUARANTEE_FEE"), {})
        check("§13 the approved waiver APPLIES to the line", (l1.get("waiver") or {}).get("state") == "APPLIED",
              json.dumps(l1)[:300])
        cover_of(fee_deal, fprim, "S60", fsrc2)   # a newer cover supersedes the one the waiver was approved on
        st, ch2 = g("GET", f"/decision/api/charges/{fee_deal}", actor="credit.ops")
        l2 = next((l for l in (ch2 or {}).get("lines") or [] if l.get("chargeCode") == "GUARANTEE_FEE"), {})
        check("§13 once the cover is superseded, the waiver reads STALE and is not applied",
              (l2.get("waiver") or {}).get("state") == "STALE" and d(l2.get("net")) == d(l2.get("gross")),
              json.dumps(l2)[:300])
        # a confirmed cover that is no longer of record (its facility amount moved) is a NOT_STATED fee line,
        # never a silently dropped one
        mv2 = add_facility(fee_deal, 250_000)   # a non-primary facility (the primary mirrors the headline request)
        cover_of(fee_deal, mv2, "S60", fsrc2)
        must(*g("PATCH", f"/origination/api/applications/facilities/{mv2}", {"amount": 260_000}, actor="rm.user"),
             "move the covered facility's amount")
        st, ch3 = g("GET", f"/decision/api/charges/{fee_deal}", actor="credit.ops")
        l3 = [l for l in (ch3 or {}).get("lines") or []
              if l.get("chargeCode") == "GUARANTEE_FEE" and l.get("facilityId") == mv2]
        check("§13 once the covered facility's amount moves, the fee line is NOT_STATED "
              "(GUARANTEE_COVER_NOT_OF_RECORD), not dropped, and states no figure",
              st == 200 and len(l3) == 1 and l3[0].get("status") == "NOT_STATED"
              and "GUARANTEE_COVER_NOT_OF_RECORD" in str(l3[0].get("reason")) and "FACILITY_MOVED" in str(l3[0].get("reason"))
              and l3[0].get("gross") is None, f"{st} {json.dumps(l3)[:400]}")
        must(*master_in("CHARGE_SCHEDULE", "GUARANTEE_FEE", fee(active=False)), "retire the guarantee fee")

        # ------------------------------------------------------------ last: config-service stopped
        print("\n-- last: config-service stopped --")
        n = cover_rows()
        last = add_facility(fr, 120_000)
        F.stop_service("config")
        st, b = propose(fr, last, {"schemeCode": "S50", "sourceDocumentId": fsrc})
        check("§2 with config-service stopped, a proposal is 502 and writes nothing",
              st == 502 and cover_rows() == n, f"{st} {msg(b)[:200]}")
    finally:
        stack.stop()
        proxy.srv.shutdown()


if __name__ == "__main__":
    try:
        run()
    except Exception as e:  # a setup failure is a failure, never a silent pass
        R.check(f"suite ran to the end ({type(e).__name__})", False, str(e)[:600])
    print(f"\n{R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)
