#!/usr/bin/env python3
"""
F4 — book-level RM next-best-action (decision-service /api/opportunities).

Through the gateway (HELIX_GATEWAY, default the integrated stack; `--private` boots its own stack — see
scripts/_knowledge_harness.py). The suite gives one RM two obligors — P with an approved deal, a built limit tree
whose root expires in 45 days, a client planning template and a profile naming a key supplier and customer; Q with
nothing — and a second RM one obligor R.

What is asserted:
  1. The governed policy: OPPORTUNITY_SCORING / DEFAULT is read from config-service (MASTER vN, or BUILT_IN_DEFAULT
     labelled); the maker-checker gate refuses weights that do not sum to 100, an unknown factor, and a positive
     factor's weight given as "NaN" or "Infinity" (a numeric string read as a non-finite number), naming that weight
     and never summing it (400), and a "NaN" EWS penalty, minimum headroom, HIGH band or MEDIUM band, each with its
     own key's message (400).
  2. Who reads whose book: X-Actor required (400); an RM reads their own book and not another RM's (403); an RM head
     reads any RM's; a credit officer holds no opportunity role (403).
  3. The score is deterministic and explained: every factor's weight is the policy's, contribution = weight × signal,
     score = Σ contributions (floored at 0), the band follows the policy's bands; the renewal fact is the limit
     tree's expiry, the headroom fact the root limit's available ÷ sanctioned in its own currency, the whitespace the
     client planning template's products; Q's factors are NOT_STATED with reasons and score 0; R is not in the book.
  4. Actions: X-Actor, reason and a known action are required (400); only the RM of record or an RM head records one
     (403); TAKEN / DISMISSED are recorded with the server's score snapshot and stamped HUMAN; nothing contacts anyone.
  5. Conversion: an application created before the action, or of another counterparty, is refused (409
     CONVERSION_NOT_VERIFIED); one created after it, for the same counterparty, converts; a second conversion is 409;
     the book's conversion summary counts taken / dismissed / converted.
  6. Value-chain leads: OFF by policy — a proposal is 409 VALUE_CHAIN_LEADS_DISABLED and no candidate is listed; once a
     maker-checker change turns them on, the names the profile states are candidates, a name it does not state is 409,
     a duplicate is 409, an RM cannot approve (403), the proposer cannot approve their own (403), an RM head approves;
     contacted stays false. The policy is restored to OFF.
  6b. The optional PROPENSITY factor (U5 lane f): absent as shipped, so the book is byte-identical (the five shipped
     factors, no `actionable`, no PROPENSITY) and a book read writes no action; its closed grammar refuses each planted
     fault 400 on a valid probe base, naming that fault alone; in force (WALLET_SHARE 10 + PROPENSITY 10) repeat
     borrowing (2 sanctioned of fullAtApplications 3, then capped at fullAtApplications 1) and approach response (3
     approaches — two by the RM of record and one by an RM head, every actor counted — 1 converted) are stated and
     equal oracles over origination's applications and the recorded actions under unequal shares 0.7 / 0.3; the
     factor is `actionable` false with no suggestion and is never an action type (400); the component shares are never
     renormalised; below minApproaches (3 < 4) approach response is NOT_STATED. On a private decision-service behind an
     origination proxy: an outage is NOT_STATED with the upstream's reason, never 0; then the lookback window — of four
     planted applications only the two created inside lookbackMonths count (a zone-less one read at UTC), one 30
     months old is outside and an undated one is counted apart, and of two TAKEN rows only the recent one counts (a
     converted one three years old, written in the stored form of the service's own row, is outside). RM A's book read
     before the probe and after the restore is byte-equal (the policy's version label scrubbed; the renewal factor's
     dated figures left out only when the run crossed midnight), and the §1 policy is restored byte-equal.
  7. Safety contract: P's rating, pricing, capital, decisions, covenants, proposals, limits and status, and its client
     planning template versions are byte-identical after every score, action and lead.

Run:  python3 scripts/e2e_rm_opportunities.py [--private]
"""
import copy
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
from _knowledge_harness import call, check, must, q  # noqa: E402

OP = "/decision/api/opportunities"
SUF = K.SUF
RM1, RM2 = f"rm.opa{SUF}", f"rm.opb{SUF}"
SUPPLIER = f"Shakti Castings {SUF}"
CUSTOMER = f"Northwind Motors {SUF}"
MASTER = "/config/api/masters/OPPORTUNITY_SCORING"


def obligor(book, ref):
    return next((o for o in (book or {}).get("obligors", []) if o.get("counterpartyRef") == ref), None)


def factor(o, name):
    return next((f for f in (o or {}).get("factors", []) if f.get("factor") == name), {})


def submit_policy(payload, maker="config.admin", checker="config.checker", approve=True):
    st, rec = call("POST", MASTER, {"recordKey": "DEFAULT", "jurisdiction": None, "payload": payload,
                                    "comment": "e2e_rm_opportunities"}, actor=maker)
    if st != 200 or not approve:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=checker)


# ---------------------------------------------------------------- 6b. the optional PROPENSITY factor (U5 lane f)

import json  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIPPED_FACTORS = ["RENEWAL_DUE", "UTILISATION_HEADROOM", "CROSS_SELL_WHITESPACE", "WALLET_SHARE", "CONDUCT_EWS"]
SANCTIONED = ("APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED")
APPS_FAULT = "origination applications unavailable (test fault)"


def _comp(f, name):
    return next((c for c in ((f or {}).get("facts") or {}).get("components", []) if c.get("component") == name), {})


def _created(a):
    s = a.get("createdAt")
    if not s:
        return None
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def _months_ago(now, months):
    # Java's ZonedDateTime.minusMonths: the same day-of-month, clamped to the target month's last day.
    y, m = divmod(now.month - 1 - months, 12)
    y, m = now.year + y, m + 1
    nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
    return now.replace(year=y, month=m, day=min(now.day, (nxt - dt.timedelta(days=1)).day))


def _apps_proxy(upstream, mode):
    """Forwards every request to origination-service, except the applications-by-counterparty read: answered 503 while
    mode["planted"] is None; once it holds {ref: list}, that reference's read is answered 200 with the planted list and
    every other reference is forwarded."""
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _do(self):
            planted = mode.get("planted")
            ref = self.path.split("/api/applications/by-counterparty/", 1)[-1].split("?")[0]
            if planted is not None and self.path.startswith("/api/applications/by-counterparty/") and ref in planted:
                body = json.dumps(planted[ref]).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if planted is None and self.path.startswith("/api/applications/by-counterparty/"):
                body = json.dumps({"status": 503, "message": APPS_FAULT}).encode()
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            n = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(n) if n else None
            req = urllib.request.Request(upstream + self.path, data=data, method=self.command)
            for k, v in self.headers.items():
                if k.lower() not in ("host", "content-length", "connection"):
                    req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    st, out, ct = r.status, r.read(), r.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as e:
                st, out, ct = e.code, e.read(), e.headers.get("Content-Type", "application/json")
            self.send_response(st)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = do_PUT = do_DELETE = _do

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _outage_case(cpP):
    jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
    if K.GW != "http://localhost:8080":
        print("  SKIP  E. the origination-outage case boots a private decision-service beside the default local stack "
              f"(gateway {K.GW} is not it): NOT RUN")
        return
    if not os.path.exists(jar):
        check("E. the decision-service jar exists for the private outage boot (the build makes it)", False, jar)
        return
    import _ai_safety_harness as H
    mode = {"planted": None}
    proxy = _apps_proxy("http://127.0.0.1:8083", mode)
    port, dead = H.free_port(), H.free_port()
    shared = {"config": 8081, "counterparty": 8082, "origination": None, "risk": 8084, "decision": None,
              "portfolio": 8086, "copilot": 8087, "limit": 8088, "workflow": 8089}
    env = {k: v for k, v in os.environ.items() if not k.endswith("_SERVICE_URL") and k not in ("SERVER_PORT", "HELIX_DATA_DIR")}
    for name, var in H.URL_ENV.items():
        if name == "origination":
            env[var] = f"http://127.0.0.1:{proxy.server_address[1]}"
        elif name == "decision":
            env[var] = f"http://127.0.0.1:{port}"
        elif shared.get(name):
            env[var] = f"http://127.0.0.1:{shared[name]}"
        else:
            env[var] = f"http://127.0.0.1:{dead}"   # the built-in modules: a released port, never a shared one
    data_dir = tempfile.mkdtemp(prefix="propensity-outage-")
    env.update(SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, HELIX_LLM_CONFIG=os.path.join(ROOT, "config", "llm.yml"))
    proc = None
    try:
        proc = subprocess.Popen(["java", "-jar", jar, "--helix.notify.sweep-enabled=false"], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        up = H.wait_health(port, 180)
        check("E. a private decision-service came up (its origination answers the applications read 503)", up)
        if not up:
            return
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/opportunities/book", method="GET")
        req.add_header("X-Actor", RM1)
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                st, bk = r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            st, bk = e.code, {"raw": e.read().decode()[:300]}
        check("E. the book is still 200 with origination's applications unreadable", st == 200, f"{st} {str(bk)[:300]}")
        if st != 200:
            return
        pr = factor(obligor(bk, cpP["reference"]), "PROPENSITY")
        rb = _comp(pr, "REPEAT_BORROWING")
        check("E. REPEAT_BORROWING is NOT_STATED with the upstream's own reason, never READ 0",
              rb.get("status") == "NOT_STATED" and APPS_FAULT in (rb.get("reason") or ""), K.canon(rb)[:300])
        check("E. ...the factor is NOT_STATED with contribution 0 (no actions on the private store)",
              pr.get("status") == "NOT_STATED" and pr.get("contribution") == 0 and pr.get("signal") == 0
              and pr.get("reason"), K.canon(pr)[:400])
        _lookback_case(cpP, port, data_dir, mode)
    finally:
        if proc is not None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=30)
            except Exception:  # noqa: BLE001
                proc.kill()
        proxy.shutdown()
        proxy.server_close()
        shutil.rmtree(data_dir, ignore_errors=True)


def _private(port, method, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("X-Actor", RM1)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, {"raw": e.read().decode()[:300]}


def _years_back(v, years):
    """The same stored form, `years` earlier: epoch millis / seconds as numbers, a text timestamp with its year moved."""
    if isinstance(v, (int, float)):
        return v - years * 365 * 86400 * (1000 if v > 10 ** 11 else 1)
    t = str(v)
    return str(int(t[:4]) - years).zfill(4) + t[4:]


def _lookback_case(cpP, port, data_dir, mode):
    """The lookback window on the private decision-service: planted applications through the proxy, and an action row
    three years old written in exactly the form the service stored for a recent one."""
    import sqlite3
    P = cpP["reference"]
    now = dt.datetime.now(dt.timezone.utc)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    mode["planted"] = {P: [
        {"reference": "PLANT-30M", "status": "APPROVED", "createdAt": iso(_months_ago(now, 30))},
        {"reference": "PLANT-1M", "status": "APPROVED", "createdAt": iso(_months_ago(now, 1))},
        {"reference": "PLANT-UNDATED", "status": "APPROVED"},
        {"reference": "PLANT-2M-LOCAL", "status": "APPROVED", "createdAt": _months_ago(now, 2).strftime("%Y-%m-%dT%H:%M:%S")},
    ]}
    st, b = _private(port, "POST", "/api/opportunities/actions", {"counterpartyRef": P, "opportunityType": "GENERAL",
                                                                   "action": "TAKEN", "reason": "A recent approach (lookback control)"})
    check("E2. a recent TAKEN on P is recorded on the private service (the positive control)",
          st == 200 and (b or {}).get("action") == "TAKEN", f"{st} {b}")
    db = os.path.join(data_dir, "decision.db")
    con = sqlite3.connect(db, timeout=30)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(opportunity_actions)")]
        row = con.execute("SELECT * FROM opportunity_actions WHERE counterparty_ref = ? ORDER BY id DESC LIMIT 1", (P,)).fetchone()
        rec = dict(zip(cols, row)) if row else {}
        old = _years_back(rec.get("acted_at"), 3) if rec.get("acted_at") is not None else None
        keep = [c for c in cols if c != "id"]
        vals = [old if c == "acted_at" else ("CONVERTED" if c == "status" else rec[c]) for c in keep]
        con.execute(f"INSERT INTO opportunity_actions ({', '.join(keep)}) VALUES ({', '.join('?' * len(keep))})", vals)
        con.commit()
        stored = [r[0] for r in con.execute("SELECT acted_at FROM opportunity_actions WHERE counterparty_ref = ? ORDER BY id", (P,))]
    finally:
        con.close()
    check("E2. a CONVERTED TAKEN row three years old is written in the stored form of the recent one",
          old is not None and len(stored) == 2 and type(stored[0]) is type(stored[1]) and stored[1] == old, str(stored))
    st, bk = _private(port, "GET", "/api/opportunities/book")
    pr = factor(obligor(bk, P), "PROPENSITY") if st == 200 else {}
    rb, ar = _comp(pr, "REPEAT_BORROWING"), _comp(pr, "APPROACH_RESPONSE")
    fr = rb.get("facts") or {}
    check("E2. REPEAT_BORROWING over the planted applications counts only the two created inside the 24 months (one "
          "zone-less, read at UTC); the 30-month-old one is outside and the undated one is counted apart",
          rb.get("status") == "READ" and fr.get("applicationsInLookback") == 2 and fr.get("sanctionedInLookback") == 2
          and fr.get("undated") == 1, K.canon(rb)[:400])
    fa = ar.get("facts") or {}
    check("E2. APPROACH_RESPONSE counts the recent approach (1) and not the three-year-old converted one (converted 0)",
          ar.get("status") == "READ" and fa.get("approaches") == 1 and fa.get("converted") == 0, K.canon(ar)[:400])
    mode["planted"] = None


def _scrub_book(bk, crossed_midnight):
    """A book for the byte-equal compare: the policy's version label scrubbed (the restore writes a new master version;
    each obligor repeats the label as its policySource); when
    the run crossed midnight, the renewal factor's date-dependent figures and what they move are dropped too."""
    b = copy.deepcopy(bk)
    for k in ("source", "version"):
        (b.get("policy") or {}).pop(k, None)
    for o in b.get("obligors") or []:
        o.pop("policySource", None)  # each obligor repeats the policy's version label
    if crossed_midnight:
        for o in b.get("obligors") or []:
            for k in ("score", "band", "suggestedActions"):
                o.pop(k, None)
            for f in o.get("factors") or []:
                if f.get("factor") == "RENEWAL_DUE":
                    for k in ("signal", "contribution", "facts", "suggestion", "reason", "status"):
                        f.pop(k, None)
        b["obligors"] = sorted(b.get("obligors") or [], key=lambda o: str(o.get("counterpartyRef")))  # ranks may move
    return K.canon(b)


def _first_diff(a, b):
    i = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), min(len(a), len(b)))
    return f"before …{a[max(0, i - 120):i + 120]}… after …{b[max(0, i - 120):i + 120]}…"


def _absent(bk, refP, label):
    oP = obligor(bk, refP)
    names = [f.get("factor") for f in (oP or {}).get("factors", [])]
    check(f"{label}: P's factors are exactly the five shipped ones", names == SHIPPED_FACTORS, str(names))
    check(f"{label}: no factor carries `actionable`, and the book's JSON names no PROPENSITY",
          all("actionable" not in f for f in oP.get("factors", [])) and "PROPENSITY" not in K.canon(bk), "")


def _action_count():
    st, rows = call("GET", f"{OP}/actions", actor=RM1, timeout=300)
    return len(rows) if st == 200 and isinstance(rows, list) else None


def propensity_section(payload, book, cpP, cpQ, refP):
    print("\n-- 6b. the optional PROPENSITY factor --")
    P, Q = cpP["reference"], cpQ["reference"]
    # A. absent as shipped: byte-identical
    check("A. the §1 policy names no PROPENSITY", "PROPENSITY" not in (payload.get("factors") or {}), K.canon(payload)[:200])
    n0 = _action_count()
    st, bkA = call("GET", f"{OP}/book", actor=RM1, timeout=300)
    check("A. a fresh book read answers 200", st == 200, f"{st}")
    _absent(bkA, P, "A")
    check("A. a book read writes no opportunity action", st == 200 and n0 is not None and _action_count() == n0, str(n0))

    # B. the closed grammar, each fault on a valid probe base
    prop = {"weight": 10, "lookbackMonths": 24, "components": {
        "REPEAT_BORROWING": {"share": 0.7, "fullAtApplications": 3},
        "APPROACH_RESPONSE": {"share": 0.3, "minApproaches": 1}}}
    probe = copy.deepcopy(payload)
    probe["factors"]["WALLET_SHARE"]["weight"] = payload["factors"]["WALLET_SHARE"]["weight"] - 10
    probe["factors"]["PROPENSITY"] = prop
    _, pol0 = call("GET", f"{OP}/policy")
    ver0 = pol0.get("source")
    over = copy.deepcopy(payload)
    over["factors"]["PROPENSITY"] = copy.deepcopy(prop)
    st, b = submit_policy(over, approve=False)
    check("B. PROPENSITY 10 on top of the shipped four is refused 400: the weights sum to 110",
          st == 400 and "sum to 100 (they sum to 110" in K.msg(b), f"{st} {b}")
    msgs = {
        "unknown component": "factors.PROPENSITY.components.SOCIAL_SIGNAL is not a known component",
        "shares": "the PROPENSITY component shares must sum to 1 (they sum to 0.75)",
        "unknown key": "factors.PROPENSITY.decayRate is not a known key",
        "lookback": "factors.PROPENSITY.lookbackMonths must be a whole number of months from 1 to 120",
        "minApproaches": "factors.PROPENSITY.components.APPROACH_RESPONSE.minApproaches must be a whole number from 1 to 50",
        "empty": "factors.PROPENSITY.components must name at least one of REPEAT_BORROWING, APPROACH_RESPONSE",
        "weight": "factors.PROPENSITY.weight must be a number from 0 to 100",
        "not object": "factors.PROPENSITY must be an object",
        "weight negative": "factors.PROPENSITY.weight must be a number from 0 to 100",
        "weight NaN": "factors.PROPENSITY.weight must be a number from 0 to 100",
        "lookback 121": "factors.PROPENSITY.lookbackMonths must be a whole number of months from 1 to 120",
        "lookback 1.5": "factors.PROPENSITY.lookbackMonths must be a whole number of months from 1 to 120",
        "fullAt 0": "factors.PROPENSITY.components.REPEAT_BORROWING.fullAtApplications must be a whole number from 1 to 50",
        "fullAt 51": "factors.PROPENSITY.components.REPEAT_BORROWING.fullAtApplications must be a whole number from 1 to 50",
        "share 0": "factors.PROPENSITY.components.REPEAT_BORROWING.share must be a number above 0 and at most 1",
        "share negative": "factors.PROPENSITY.components.REPEAT_BORROWING.share must be a number above 0 and at most 1",
        "share above 1": "factors.PROPENSITY.components.REPEAT_BORROWING.share must be a number above 0 and at most 1",
        "share NaN": "factors.PROPENSITY.components.REPEAT_BORROWING.share must be a number above 0 and at most 1",
        "component not object": "factors.PROPENSITY.components.REPEAT_BORROWING must be an object {share, fullAtApplications}",
        "component unknown key": "factors.PROPENSITY.components.REPEAT_BORROWING.decay is not a known key (one of share, fullAtApplications)",
    }

    def fault(kind):
        p = copy.deepcopy(probe)
        f = p["factors"]
        if kind == "unknown component":
            f["PROPENSITY"]["components"]["SOCIAL_SIGNAL"] = {"share": 0.1}
        elif kind == "shares":
            f["PROPENSITY"]["components"]["APPROACH_RESPONSE"]["share"] = 0.05   # 0.7 + 0.05 is exactly 0.75 as a double
        elif kind == "unknown key":
            f["PROPENSITY"]["decayRate"] = 0.1
        elif kind == "lookback":
            f["PROPENSITY"]["lookbackMonths"] = 0
        elif kind == "minApproaches":
            f["PROPENSITY"]["components"]["APPROACH_RESPONSE"]["minApproaches"] = 1.5
        elif kind == "empty":
            f["PROPENSITY"]["components"] = {}
        elif kind == "weight":
            f["PROPENSITY"]["weight"] = 150
        elif kind == "not object":
            f["PROPENSITY"] = 10
        elif kind == "weight negative":
            f["PROPENSITY"]["weight"] = -1
        elif kind == "weight NaN":
            f["PROPENSITY"]["weight"] = "NaN"
        elif kind == "lookback 121":
            f["PROPENSITY"]["lookbackMonths"] = 121
        elif kind == "lookback 1.5":
            f["PROPENSITY"]["lookbackMonths"] = 1.5
        elif kind.startswith("fullAt "):
            f["PROPENSITY"]["components"]["REPEAT_BORROWING"]["fullAtApplications"] = int(kind.split()[1])
        elif kind.startswith("share "):
            f["PROPENSITY"]["components"]["REPEAT_BORROWING"]["share"] = {
                "share 0": 0, "share negative": -0.1, "share above 1": 1.5, "share NaN": "NaN"}[kind]
        elif kind == "component not object":
            f["PROPENSITY"]["components"]["REPEAT_BORROWING"] = 5
        elif kind == "component unknown key":
            f["PROPENSITY"]["components"]["REPEAT_BORROWING"]["decay"] = 1
        return p

    for kind, want in msgs.items():
        st, b = submit_policy(fault(kind), approve=False)
        m = K.msg(b)
        others = [v for k, v in msgs.items() if k != kind and v not in want]
        check(f"B. {kind}: refused 400 naming that fault alone (no 'sum to 100', no other case's message)",
              st == 400 and want in m and "sum to 100" not in m and not any(o in m for o in others), f"{st} {m[:300]}")
    st, draft = submit_policy(probe, approve=False)
    check("B. the probe base itself is accepted as a draft (the base is valid)", st == 200 and draft.get("id"), f"{st} {draft}")
    if st == 200:
        rs, rb_ = call("POST", f"/config/api/masters/records/{draft['id']}/reject", {"reason": "probe base checked"},
                       actor="config.checker")
        check("B. ...and that draft is rejected (200)", rs == 200, f"{rs} {rb_}")
    _, pend = call("GET", "/config/api/masters/queue/pending")
    check("B. no OPPORTUNITY_SCORING record is left pending", isinstance(pend, list)
          and not [r for r in pend if r.get("masterType") == "OPPORTUNITY_SCORING"], str(pend)[:300])
    _, pol1 = call("GET", f"{OP}/policy")
    check("B. the policy version is unchanged by the refused and rejected drafts", pol1.get("source") == ver0
          and K.canon(pol1.get("payload")) == K.canon(payload), f"{ver0} -> {pol1.get('source')}")

    # C. in force
    K.make_deal(cpQ, rated=False, rm=RM1)   # Q: one application left unrouted (counted, not sanctioned)
    refP2 = K.make_deal(cpP, rm=RM1)         # P: a second sanctioned application, so a cap below 2 bites
    K.route_and_decide(refP2, "APPROVE", f"Second facility within appetite ({SUF}).")
    # the decision reaches origination's status through the lifecycle outbox (delivered after commit): wait for it
    deadline = time.time() + 90
    while time.time() < deadline:
        _, a2 = call("GET", f"/origination/api/applications/{q(refP2)}")
        if str((a2 or {}).get("status", "")).upper() in SANCTIONED:
            break
        time.sleep(2)
    check("C. P's second deal reads sanctioned at origination", str((a2 or {}).get("status", "")).upper() in SANCTIONED,
          str((a2 or {}).get("status")))
    st, b = call("POST", f"{OP}/actions", {"counterpartyRef": P, "opportunityType": "GENERAL", "action": "TAKEN",
                                          "reason": "Second approach: a term facility discussed"}, actor=RM1, timeout=300)
    check("C. a second approach on P is recorded TAKEN (never converted)", st == 200 and b.get("status") == "TAKEN", f"{st} {b}")
    st, b = call("POST", f"{OP}/actions", {"counterpartyRef": P, "opportunityType": "GENERAL", "action": "TAKEN",
                                          "reason": "Third approach by the RM head on the RM's book"}, actor="rm.head", timeout=300)
    check("C. a third approach on P is recorded TAKEN by rm.head (another person than the RM of record)",
          st == 200 and b.get("status") == "TAKEN", f"{st} {b}")
    day_pre = dt.datetime.now(dt.timezone.utc).date()
    st, bk_pre = call("GET", f"{OP}/book", actor=RM1, timeout=300)
    check("C. RM A's book is read just before the probe goes in force (the compare's base)", st == 200, f"{st}")
    restore_failed = False
    try:
        st, b = submit_policy(probe)
        check("C. the probe (WALLET_SHARE 10 + PROPENSITY 10) is in force by maker-checker", st == 200, f"{st} {b}")
        now = dt.datetime.now(dt.timezone.utc)
        st, bk = call("GET", f"{OP}/book", actor=RM1, timeout=300)
        oP, oQ = obligor(bk, P), obligor(bk, Q)
        pr = factor(oP, "PROPENSITY")
        check("C. P's PROPENSITY is READ, weight 10, actionable false, with no suggestion",
              st == 200 and pr.get("status") == "READ" and pr.get("weight") == 10 and pr.get("actionable") is False
              and "suggestion" not in pr, K.canon(pr)[:400])
        check("C. ...and no suggested action comes from it", not any("ropensity" in s for s in oP.get("suggestedActions", [])),
              str(oP.get("suggestedActions")))
        _, apps = call("GET", f"/origination/api/applications/by-counterparty/{q(P)}")
        frm = _months_ago(now, 24)
        inlb = [a for a in apps or [] if _created(a) and _created(a) >= frm]
        n = sum(1 for a in inlb if str(a.get("status", "")).upper() in SANCTIONED)
        rb = _comp(pr, "REPEAT_BORROWING")
        s1 = rb.get("signal")
        check("C. REPEAT_BORROWING: the two decided deals are sanctioned (stated, and equal to the oracle over origination)",
              rb.get("status") == "READ" and rb["facts"]["sanctionedInLookback"] == 2 == n
              and rb["facts"]["applicationsInLookback"] == len(inlb) and len(inlb) >= 3, f"n={n} {K.canon(rb)[:300]}")
        check("C. ...signal 2/3 (fullAtApplications 3, not a fixed divisor)", s1 == round(2 / 3, 3), str(s1))
        _, acts = call("GET", f"{OP}/actions", actor=RM1, timeout=300)
        pRows = [a for a in acts or [] if a.get("counterpartyRef") == P]
        taken = [a for a in pRows if a.get("action") == "TAKEN"]
        conv = [a for a in taken if a.get("status") == "CONVERTED"]
        ar = _comp(pr, "APPROACH_RESPONSE")
        s2 = ar.get("signal")
        check("C. the oracle over /actions holds rm.head's approach on P (every action on the book, whoever acted)",
              any(a.get("actedBy") == "rm.head" for a in taken), str([(a.get("actedBy"), a.get("action")) for a in pRows]))
        check("C. APPROACH_RESPONSE: 3 approaches (RM A's two and rm.head's), 1 converted, equal to the recorded actions, "
              "signal 1/3", ar.get("status") == "READ" and ar["facts"]["approaches"] == len(taken) == 3
              and ar["facts"]["converted"] == len(conv) == 1 and s2 == round(1 / 3, 3), K.canon(ar)[:300])
        sig = round(0.7 * s1 + 0.3 * s2, 3) if s1 is not None and s2 is not None else None
        check("C. the factor's signal is 0.7·s1 + 0.3·s2 (the shares weigh, it is no plain mean) and its contribution "
              "10 × signal",
              sig is not None and abs(pr["signal"] - sig) < 0.0011 and abs(pr["contribution"] - round(10 * pr["signal"], 1)) < 0.051,
              f"{pr.get('signal')} {pr.get('contribution')} vs {sig}")
        total = max(0, round(sum(f["contribution"] for f in oP["factors"]), 1))
        bands = bk["policy"]["payload"]["bands"]
        band = "HIGH" if total >= bands["HIGH"] else "MEDIUM" if total >= bands["MEDIUM"] else "LOW"
        check("C. P's score is the sum of its contributions and its band follows the policy",
              abs(oP["score"] - total) < 0.11 and oP["band"] == band, f"{oP['score']} {oP['band']} vs {total} {band}")
        qp = factor(oQ, "PROPENSITY")
        qrb, qar = _comp(qp, "REPEAT_BORROWING"), _comp(qp, "APPROACH_RESPONSE")
        check("C. Q: REPEAT_BORROWING READ with 1 application and 0 sanctioned",
              qrb.get("status") == "READ" and qrb["facts"]["applicationsInLookback"] == 1
              and qrb["facts"]["sanctionedInLookback"] == 0, K.canon(qrb)[:300])
        check("C. Q: APPROACH_RESPONSE NOT_STATED (its DISMISSED is not an approach); the factor READ with signal 0",
              qar.get("status") == "NOT_STATED" and qar["facts"]["dismissedNotCounted"] == 1
              and qp.get("status") == "READ" and qp.get("signal") == 0, K.canon(qp)[:400])
        st, b = call("POST", f"{OP}/actions", {"counterpartyRef": P, "opportunityType": "PROPENSITY", "action": "TAKEN",
                                              "reason": "propensity is not an opportunity type"}, actor=RM1)
        check("C. an action of type PROPENSITY is refused 400", st == 400, f"{st} {b}")

        _outage_case(cpP)

        # D. no renormalisation
        probe2 = copy.deepcopy(probe)
        probe2["factors"]["PROPENSITY"]["components"]["APPROACH_RESPONSE"]["minApproaches"] = 4
        probe2["factors"]["PROPENSITY"]["components"]["REPEAT_BORROWING"]["fullAtApplications"] = 1
        st, b = submit_policy(probe2)
        check("D. a probe with minApproaches 4 and fullAtApplications 1 is in force", st == 200, f"{st} {b}")
        st, bk = call("GET", f"{OP}/book", actor=RM1, timeout=300)
        pr2 = factor(obligor(bk, P), "PROPENSITY")
        rb2 = _comp(pr2, "REPEAT_BORROWING")
        check("D. REPEAT_BORROWING is capped: 2 sanctioned over fullAtApplications 1 is signal 1.0, never 2",
              rb2.get("signal") == 1.0 and rb2["facts"]["sanctionedInLookback"] == 2, K.canon(rb2)[:300])
        check("D. P's APPROACH_RESPONSE is NOT_STATED (3 approaches < 4)",
              _comp(pr2, "APPROACH_RESPONSE").get("status") == "NOT_STATED", K.canon(pr2)[:300])
        check("D. the factor's signal is 0.7 × 1.0, never renormalised to 1.0", pr2.get("status") == "READ"
              and abs(pr2.get("signal", -1) - 0.7) < 0.0011, f"{pr2.get('signal')}")
    finally:
        st, b = submit_policy(payload)
        check("F. the §1 policy is restored by maker-checker", st == 200, f"{st} {b}")
        restore_failed = st != 200
    if restore_failed:
        raise RuntimeError("the §1 OPPORTUNITY_SCORING policy could not be restored: PROPENSITY may still be in force")
    # F. restored
    _, pol2 = call("GET", f"{OP}/policy")
    check("F. the policy payload is byte-equal to §1's", K.canon(pol2.get("payload")) == K.canon(payload), "")
    st, bk = call("GET", f"{OP}/book", actor=RM1, timeout=300)
    _absent(bk, P, "F")
    crossed = dt.datetime.now(dt.timezone.utc).date() != day_pre
    check("F. the book read after the restore is byte-equal to the read before the probe (policy version scrubbed"
          + ("; the run crossed midnight, so the renewal factor's dated figures are left out" if crossed else "") + ")",
          st == 200 and _scrub_book(bk, crossed) == _scrub_book(bk_pre, crossed), _first_diff(_scrub_book(bk_pre, crossed), _scrub_book(bk, crossed)))


def run(provider):  # noqa: ARG001 — deterministic: no model is called on this path
    today = dt.datetime.now(dt.timezone.utc).date()
    print("\n-- 0. identities and the book --")
    for key, name in ((RM1, "Opportunity RM A"), (RM2, "Opportunity RM B")):
        K.seed_actor(key, f"{name} (F4 suite)", ["RM"])
    K.invalidate_rbac()
    cpP = K.make_cp("OppP", RM1, profile={"keySuppliers": [SUPPLIER], "keyCustomers": [CUSTOMER]})
    cpQ = K.make_cp("OppQ", RM1)
    cpR = K.make_cp("OppR", RM2)
    refP = K.make_deal(cpP, rm=RM1)
    K.route_and_decide(refP, "APPROVE", f"Within appetite ({SUF}).")
    must(*call("POST", f"/limits/api/limits/build/{refP}", actor="credit.ops"), "build limits")
    _, nodes = call("GET", f"/limits/api/limits/by-application?applicationRef={q(refP)}")
    root = next((n for n in nodes or [] if n.get("level") == 0), None)
    expiry = (today + dt.timedelta(days=45)).isoformat()
    must(*call("POST", f"/limits/api/limits/{root['id']}/extend", {"expiryDate": expiry}, actor="credit.ops"), "set expiry")
    must(*call("POST", f"/decision/api/cpt/{cpP['reference']}/generate", {}, actor=RM1), "client planning template")
    before = K.figures_of_record(refP)
    _, cpt_before = call("GET", f"/decision/api/cpt/{cpP['reference']}/versions")

    print("\n-- 1. the governed policy --")
    st, pol = call("GET", f"{OP}/policy")
    check("the policy is the OPPORTUNITY_SCORING master's (or the labelled built-in default)", st == 200
          and (str(pol.get("source")).startswith("MASTER v") or pol.get("source") == "BUILT_IN_DEFAULT"), K.canon(pol)[:300])
    payload = pol.get("payload") or {}
    check("value-chain leads are OFF as shipped", (payload.get("valueChainLeads") or {}).get("enabled") is False, K.canon(payload.get("valueChainLeads")))
    bad = copy.deepcopy(payload)
    bad["factors"]["WALLET_SHARE"]["weight"] = 10
    st, b = submit_policy(bad, approve=False)
    check("weights that do not sum to 100 are refused 400 at submit", st == 400 and "sum to 100" in K.msg(b), f"{st} {b}")
    bad = copy.deepcopy(payload)
    bad["factors"]["SOCIAL_MEDIA_BUZZ"] = {"weight": 0}
    st, b = submit_policy(bad, approve=False)
    check("an unknown factor is refused 400", st == 400 and "not a known factor" in K.msg(b), f"{st} {b}")
    # A numeric string is read as its number, so "NaN" / "Infinity" reach the weight check as non-finite numbers. A NaN
    # weight compares false with both bounds and would make the running total NaN, which the "sum to 100" test alone
    # would not catch: the policy refuses a non-finite weight (Double.isFinite) before anything is summed.
    for label in ("NaN", "Infinity"):
        bad = copy.deepcopy(payload)
        bad["factors"]["WALLET_SHARE"]["weight"] = label
        st, b = submit_policy(bad, approve=False)
        m = K.msg(b)
        check(f"a positive factor's weight \"{label}\" is refused 400 naming that weight (never summed)",
              st == 400 and "factors.WALLET_SHARE.weight must be a number from 0 to 100" in m and "sum to 100" not in m,
              f"{st} {m[:300]}")
        if st == 200 and isinstance(b, dict) and b.get("id"):
            # accepted as a draft (the defect): reject it so no pending record is left for the sections after this,
            # and say so here if the reject fails, rather than in a later section's pending-queue check
            rs, rb_ = call("POST", f"/config/api/masters/records/{b['id']}/reject",
                           {"reason": "a non-finite weight must not stand"}, actor="config.checker")
            check(f"...the accepted \"{label}\" draft is rejected (200), so no pending record is left", rs == 200,
                  f"{rs} {rb_}")
    # Every other number the policy reads is held to the same rule. For these four keys the range test alone lets a
    # NaN through (it compares false with every bound), so only Double.isFinite refuses it: one "NaN" each.
    for path, want in ((("factors", "CONDUCT_EWS", "penalty"), "factors.CONDUCT_EWS.penalty must be a number from 0 to 100"),
                       (("factors", "UTILISATION_HEADROOM", "minHeadroomPct"),
                        "factors.UTILISATION_HEADROOM.minHeadroomPct must be a number from 0 to below 100"),
                       (("bands", "HIGH"), "bands needs HIGH and MEDIUM with 0 <= MEDIUM < HIGH <= 100"),
                       (("bands", "MEDIUM"), "bands needs HIGH and MEDIUM with 0 <= MEDIUM < HIGH <= 100")):
        key = ".".join(path)
        bad = copy.deepcopy(payload)
        node = bad
        for part in path[:-1]:
            node = node[part]
        node[path[-1]] = "NaN"
        st, b = submit_policy(bad, approve=False)
        m = K.msg(b)
        check(f"{key} \"NaN\" is refused 400 with that key's own message", st == 400 and want in m, f"{st} {m[:300]}")
        if st == 200 and isinstance(b, dict) and b.get("id"):
            # accepted as a draft (the defect): reject it, as the weight case does, so no pending record is left
            rs, rb_ = call("POST", f"/config/api/masters/records/{b['id']}/reject",
                           {"reason": "a non-finite number must not stand"}, actor="config.checker")
            check(f"...the accepted {key} \"NaN\" draft is rejected (200), so no pending record is left", rs == 200,
                  f"{rs} {rb_}")

    print("\n-- 2. who reads whose book --")
    st, b = call("GET", f"{OP}/book", actor=None)
    check("no X-Actor is refused 400", st == 400, f"{st} {b}")
    st, book = call("GET", f"{OP}/book", actor=RM1, timeout=300)
    check("an RM reads their own book", st == 200 and book.get("rm") == RM1, f"{st} {K.msg(book)[:200]}")
    st, b = call("GET", f"{OP}/book?rm={q(RM2)}", actor=RM1)
    check("an RM cannot read another RM's book (403)", st == 403, f"{st} {b}")
    st, b = call("GET", f"{OP}/book?rm={q(RM1)}", actor="rm.head", timeout=300)
    check("an RM head reads any RM's book", st == 200 and b.get("rm") == RM1, f"{st} {K.msg(b)[:200]}")
    st, b = call("GET", f"{OP}/book", actor="credit.officer")
    check("a credit officer holds no opportunity role (403)", st == 403, f"{st} {b}")

    print("\n-- 3. the score is deterministic and explained --")
    oP, oQ = obligor(book, cpP["reference"]), obligor(book, cpQ["reference"])
    check("P and Q are in RM A's book; R is not", oP and oQ and obligor(book, cpR["reference"]) is None,
          [o.get("counterpartyRef") for o in book.get("obligors", [])])
    fw = {k: (v.get("penalty") if k == "CONDUCT_EWS" else v.get("weight")) for k, v in (book["policy"]["payload"]["factors"]).items()}
    ok_w = all(f.get("weight") == fw.get(f.get("factor")) for f in oP.get("factors", []))
    ok_c = all(abs(f["contribution"] - round((-1 if f["penalty"] else 1) * f["weight"] * f["signal"], 1)) < 0.11
               for f in oP.get("factors", []))
    check("every factor's weight is the policy's, and contribution = weight × signal", ok_w and ok_c, K.canon(oP.get("factors"))[:400])
    total = max(0, round(sum(f["contribution"] for f in oP["factors"]), 1))
    bands = book["policy"]["payload"]["bands"]
    band = "HIGH" if total >= bands["HIGH"] else "MEDIUM" if total >= bands["MEDIUM"] else "LOW"
    check("the score is the sum of the contributions and the band follows the policy's bands",
          abs(oP["score"] - total) < 0.11 and oP["band"] == band, f"{oP['score']} {oP['band']} vs {total} {band}")
    ren = factor(oP, "RENEWAL_DUE")
    check("the renewal fact is the limit tree's expiry (45 days) and the factor is on", ren.get("status") == "READ"
          and ren["facts"]["expiryDate"] == expiry and ren["facts"]["daysToExpiry"] == 45 and ren["signal"] == 1.0, K.canon(ren)[:300])
    _, view = call("GET", f"/limits/api/limits/view?cif={q(cpP['reference'])}")
    vroot = next((n for n in (view or {}).get("nodes", []) if n.get("level") == 0), {})
    hd = factor(oP, "UTILISATION_HEADROOM")
    check("the headroom fact is the root limit's available ÷ sanctioned, in its own currency",
          hd.get("status") == "READ" and hd["facts"]["available"] == vroot.get("available")
          and hd["facts"]["sanctioned"] == vroot.get("sanctioned") and hd["facts"]["currency"] == vroot.get("currency")
          and abs(hd["facts"]["headroomPct"] - round(100 * vroot["available"] / vroot["sanctioned"], 1)) < 0.06, K.canon(hd)[:300])
    _, cpt = call("GET", f"/decision/api/cpt/{cpP['reference']}")
    cs = factor(oP, "CROSS_SELL_WHITESPACE")
    check("the whitespace fact is the client planning template's products not held", cs.get("status") == "READ"
          and cs["facts"]["productsNotHeld"] == (cpt or {}).get("potentialCrossSell"), K.canon(cs)[:300])
    ws = factor(oP, "WALLET_SHARE")
    check("wallet share is stated in the wallet's currency, or NOT_STATED with the reason (never converted)",
          (ws.get("status") == "READ" and ws["facts"]["walletCurrency"] in (ws["facts"].get("exposureByCurrency") or {}))
          or (ws.get("status") == "NOT_STATED" and ws.get("reason")), K.canon(ws)[:300])
    check("Q's factors are NOT_STATED with reasons and it scores 0", oQ["score"] == 0 and all(
        f.get("status") == "NOT_STATED" and f.get("reason") for f in oQ["factors"] if f["factor"] != "CONDUCT_EWS"), K.canon(oQ)[:400])
    check("the book says it is advisory and contacts no one", book.get("advisory") is True and book.get("contactsAnyone") is False
          and "never contacts anyone" in book.get("statement", ""), "")

    print("\n-- 4. acting on an opportunity --")
    body = {"counterpartyRef": cpP["reference"], "opportunityType": "RENEWAL_DUE", "action": "TAKEN",
            "reason": "Renewal discussion booked with the CFO"}
    st, b = call("POST", f"{OP}/actions", body, actor=None)
    check("no X-Actor is refused 400", st == 400, f"{st} {b}")
    st, b = call("POST", f"{OP}/actions", dict(body, reason=" "), actor=RM1)
    check("no reason is refused 400", st == 400 and "reason" in K.msg(b), f"{st} {b}")
    st, b = call("POST", f"{OP}/actions", dict(body, action="EMAILED"), actor=RM1)
    check("an unknown action is refused 400", st == 400, f"{st} {b}")
    st, b = call("POST", f"{OP}/actions", body, actor=RM2)
    check("an RM who is not the RM of record is refused 403 naming the owner", st == 403 and RM1 in K.msg(b), f"{st} {b}")
    st, b = call("POST", f"{OP}/actions", body, actor="credit.officer")
    check("an identity without an opportunity role is refused 403", st == 403, f"{st} {b}")
    st, taken = call("POST", f"{OP}/actions", body, actor=RM1, timeout=300)
    check("the RM of record records it TAKEN, with the server's score snapshot", st == 200 and taken.get("status") == "TAKEN"
          and abs((taken.get("scoreSnapshot") or {}).get("score", -1) - oP["score"]) < 0.11
          and taken.get("policySource") == book["policy"]["source"], K.canon(taken)[:300])
    check("...and is told the platform contacts no one", "contacts no one" in taken.get("statement", ""), "")
    st, dis = call("POST", f"{OP}/actions", {"counterpartyRef": cpQ["reference"], "opportunityType": "GENERAL",
                                             "action": "DISMISSED", "reason": "No borrowing need this year"}, actor=RM1, timeout=300)
    check("Q is dismissed with its reason", st == 200 and dis.get("status") == "DISMISSED", f"{st} {dis}")
    ev = K.audit("decision", "Opportunity", cpP["reference"])
    check("the action is a HUMAN audit event, stating contacted false",
          any(e.get("eventType") == "OPPORTUNITY_TAKEN" and e.get("actorType") == "HUMAN"
              and (e.get("detail") or {}).get("contacted") is False for e in ev), str(ev)[:300])

    print("\n-- 5. conversion --")
    st, b = call("POST", f"{OP}/actions/{taken['id']}/convert", {"applicationReference": refP}, actor=RM1)
    check("an application created before the action is refused 409", st == 409 and "CONVERSION_NOT_VERIFIED" in K.msg(b), f"{st} {b}")
    refR = K.make_deal(cpR, rated=False, rm=RM2)
    st, b = call("POST", f"{OP}/actions/{taken['id']}/convert", {"applicationReference": refR}, actor=RM1)
    check("another counterparty's application is refused 409", st == 409 and "CONVERSION_NOT_VERIFIED" in K.msg(b), f"{st} {b}")
    refNew = K.make_deal(cpP, rated=False, rm=RM1)
    st, conv = call("POST", f"{OP}/actions/{taken['id']}/convert", {"applicationReference": refNew, "note": "renewal raised"}, actor=RM1)
    check("an application of P created after the action converts it", st == 200 and conv.get("status") == "CONVERTED"
          and conv.get("conversionRef") == refNew and conv.get("convertedBy") == RM1, f"{st} {conv}")
    st, b = call("POST", f"{OP}/actions/{taken['id']}/convert", {"applicationReference": refNew}, actor=RM1)
    check("a second conversion is 409", st == 409, f"{st} {b}")
    st, b = call("POST", f"{OP}/actions/{dis['id']}/convert", {"applicationReference": refNew}, actor=RM1)
    check("a dismissed opportunity does not convert (409)", st == 409, f"{st} {b}")
    st, book2 = call("GET", f"{OP}/book", actor=RM1, timeout=300)
    c = (book2 or {}).get("conversion", {})
    check("the book's conversion summary: 1 taken, 1 converted, 1 dismissed, 100 percent",
          c.get("taken") == 1 and c.get("converted") == 1 and c.get("dismissed") == 1 and c.get("conversionRatePct") == 100.0, K.canon(c))

    print("\n-- 6. value-chain leads --")
    lead = {"sourceCounterpartyRef": cpP["reference"], "leadName": SUPPLIER, "relation": "SUPPLIER", "note": "large supplier"}
    st, b = call("POST", f"{OP}/leads", lead, actor=RM1)
    check("leads OFF: a proposal is 409 VALUE_CHAIN_LEADS_DISABLED", st == 409 and "VALUE_CHAIN_LEADS_DISABLED" in K.msg(b), f"{st} {b}")
    st, ld = call("GET", f"{OP}/leads", actor=RM1, timeout=300)
    check("...and no candidate is listed", st == 200 and ld.get("enabled") is False and ld.get("candidates") == [], K.canon(ld)[:300])
    on = copy.deepcopy(payload)
    on["valueChainLeads"]["enabled"] = True
    st, b = submit_policy(on)
    check("a maker-checker change turns leads on", st == 200, f"{st} {b}")
    try:
        st, ld = call("GET", f"{OP}/leads", actor=RM1, timeout=300)
        names = {(c.get("leadName"), c.get("relation")) for c in ld.get("candidates", [])}
        check("the names P's profile states are candidates", ld.get("enabled") is True and (SUPPLIER, "SUPPLIER") in names
              and (CUSTOMER, "CUSTOMER") in names, str(names))
        st, b = call("POST", f"{OP}/leads", dict(lead, leadName=f"Unknown Foundry {SUF}"), actor=RM1)
        check("a name the value chain does not state is 409", st == 409 and "LEAD_NOT_IN_VALUE_CHAIN" in K.msg(b), f"{st} {b}")
        st, l1 = call("POST", f"{OP}/leads", lead, actor=RM1)
        check("the RM proposes a stated supplier: PROPOSED, contacted false", st == 200 and l1.get("status") == "PROPOSED"
              and l1.get("contacted") is False and SUPPLIER == l1.get("leadName"), f"{st} {l1}")
        st, b = call("POST", f"{OP}/leads", lead, actor=RM1)
        check("a duplicate proposal is 409", st == 409, f"{st} {b}")
        st, b = call("POST", f"{OP}/leads/{l1['id']}/decision", {"approve": True}, actor=RM1)
        check("an RM cannot approve a lead (403)", st == 403, f"{st} {b}")
        st, l2 = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cpP["reference"], "leadName": CUSTOMER,
                                              "relation": "CUSTOMER"}, actor="rm.head")
        st, b = call("POST", f"{OP}/leads/{(l2 or {}).get('id')}/decision", {"approve": True}, actor="rm.head")
        check("the proposer cannot approve their own lead (403)", st == 403 and "proposer" in K.msg(b), f"{st} {b}")
        st, b = call("POST", f"{OP}/leads/{l1['id']}/decision", {"approve": False}, actor="rm.head")
        check("a rejection needs a reason (400)", st == 400, f"{st} {b}")
        st, ap = call("POST", f"{OP}/leads/{l1['id']}/decision", {"approve": True, "note": "fine to approach"}, actor="rm.head")
        check("an RM head approves it; contacted stays false", st == 200 and ap.get("status") == "APPROVED"
              and ap.get("decidedBy") == "rm.head" and ap.get("contacted") is False, f"{st} {ap}")
    finally:
        off = copy.deepcopy(payload)
        off["valueChainLeads"]["enabled"] = False
        st, b = submit_policy(off)
        check("the policy is restored to leads OFF", st == 200, f"{st} {b}")
    propensity_section(payload, book, cpP, cpQ, refP)

    print("\n-- 7. nothing of record moved --")
    after = K.figures_of_record(refP)
    _, cpt_after = call("GET", f"/decision/api/cpt/{cpP['reference']}/versions")
    moved = [k for k in before if before[k] != after[k]]
    check("P's rating, pricing, capital, decisions, covenants, proposals, limits and status are byte-identical", not moved, str(moved))
    check("P's client planning templates are unchanged", K.canon(cpt_before) == K.canon(cpt_after), "")


if __name__ == "__main__":
    K.main_with("e2e_rm_opportunities", run)
