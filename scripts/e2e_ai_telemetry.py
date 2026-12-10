#!/usr/bin/env python3
"""
Theme C4 — the AI telemetry dashboard: every figure on it is a usage-ledger row or a human-gate audit event, cost is
priced from a governed master in one currency with a basis, and a rate with no denominator is not stated.

SELF-CONTAINED: one private stack (config, counterparty, origination, risk, decision, copilot) on OS-assigned ports
over its own HELIX_DATA_DIR, every *_SERVICE_URL pinned (portfolio / limit / workflow / AI CAM are released ports, so
the aggregator must report them NOT_STATED, never as zero). The model is the scripted OpenAI-compatible provider of
_ai_safety_harness (9 prompt + 9 completion tokens per answer) with HELIX_LLM_MODEL_LABEL=telemetry-scripted.

  A. LEDGER     every call row states modelCall / modelLabel; an abstention decided with no model call (commentary
                with no facts, copilot POLICY_BLOCK, copilot naming two cases) is ONE row, outcome ABSTAINED,
                modelCall=false, its kind, provider = the effective provider, zero tokens — and /summary keeps its
                meaning (calls and abstainedCalls exclude it; noCallAbstentions counts it); the model's own ABSTAIN is a
                model call with its kind; a withheld answer QUARANTINED; commentary reports its confidence.
  B. TELEMETRY  /<svc>/api/llm/usage/telemetry and the aggregator /decision/api/ai/telemetry recomputed here from the
                raw rows (/api/llm/usage/calls): calls, outcomes, model calls, p50 / p95 latency (nearest rank over
                model calls), tokens in / out, the trend buckets summing to the totals, the confidence distribution,
                the withheld rate (hallucination proxy, ledger half); unreadable services are NOT_STATED with a reason;
                AI CAM refusing is NOT_STATED (no untraced-figure count invented), answering is its own totals (7 untraced / 20
                blocks, read as a format admin, windowed in days); a period with no rows is
                NO_MODEL_CALL; a malformed period is 400.
  C. COST       no LLM_PRICE -> NOT_STATED naming the provider:label (never 0); LLM_PRICE is maker-checker (bad key /
                currency / negative price 400, PENDING prices nothing, the maker cannot approve) -> SINGLE_CURRENCY equal
                to the tokens x governed prices recomputed here; a second currency on another label -> FX_UNAVAILABLE
                (null + per-currency amounts, never added); an unlabelled call -> NOT_STATED.
  D. HUMAN      commentary reviewed by a named person: edit-then-confirm, confirm, reject -> editRate 1/2,
                rejectionRate 1/3 over model-drafted outputs, read from COMMENTARY_* events whose detail states
                modelDrafted; a deterministic draft's decision is counted apart; a gate with no decision has no rate.
  E. SAFETY     the telemetry reads write nothing (ledger and audit trail unchanged by them) and every figure of record
                (rating / pricing / capital / spread) is byte-identical across the whole run.

Run:  python3 scripts/e2e_ai_telemetry.py         (needs: mvn -DskipTests clean package)
"""
import json
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

R = H.Results()
check = R.check
SERVICES = ["counterparty", "origination", "risk", "decision", "copilot"]
LABEL = "telemetry-scripted"


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def period(hours_back=2, hours_fwd=1):
    now = datetime.now(timezone.utc)
    return iso(now - timedelta(hours=hours_back)), iso(now + timedelta(hours=hours_fwd))


def nearest_rank(values, pct):
    if not values:
        return None
    s = sorted(values)
    rank = int(math.ceil(pct / 100.0 * len(s)))
    return s[max(0, min(len(s) - 1, rank - 1))]


def model_called(r):
    if r.get("modelCall") is not None:
        return bool(r["modelCall"])
    return bool(r.get("configured")) or r.get("outcome") == "QUARANTINED"


def calls_of(stack, svc, cap, f, t):
    st, rows = H.call(stack.url(svc), "GET",
                      f"/api/llm/usage/calls?capability={H.q(cap)}&from={H.q(f)}&to={H.q(t)}&limit=1000", actor=None)
    return rows if st == 200 and isinstance(rows, list) else []


def telemetry(stack, f, t, bucket="HOUR"):
    return H.call(stack.url("decision"), "GET",
                  f"/api/ai/telemetry?from={H.q(f)}&to={H.q(t)}&bucket={bucket}", actor=None, timeout=90)


def row_of(tel, cap, svc_key):
    for r in (tel or {}).get("rows") or []:
        if r.get("capability") == cap and r.get("serviceKey") == svc_key:
            return r
    return {}


def submit_price(stack, key, payload, actor="model.risk.maker"):
    return H.call(stack.url("config"), "POST", "/api/masters/LLM_PRICE", {"recordKey": key, "payload": payload},
                  actor=actor)


def ledger_count(stack, svc):
    _, rows = H.call(stack.url(svc), "GET", "/api/llm/usage", actor=None)
    return len(rows) if isinstance(rows, list) else -1


def audit_count(stack, svc):
    _, rows = H.call(stack.url(svc), "GET", "/api/audit", actor=None)
    return len(rows) if isinstance(rows, list) else -1


class FakeAiCamAnalytics:
    """AI CAM's GET /api/analytics/runs, aggregates only: 503 while `up` is False, else fixed totals. Records what
    decision-service sent (the days window and the role header)."""

    def __init__(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.up = False
        self.seen = []
        fake = self

        class Hd(BaseHTTPRequestHandler):
            def do_GET(self):
                fake.seen.append({"path": self.path, "roles": self.headers.get("X-CPS-Roles")})
                if not fake.up or not self.path.startswith("/api/analytics/runs"):
                    body, code = b'{"detail":"unavailable"}', 503
                else:
                    body, code = json.dumps({"window_days": 1, "totals": {
                        "runs": 3, "memos": 3, "blocks_total": 20, "blocks_failed": 1, "untraceable_figures": 7,
                        "tokens_in": 1200, "tokens_out": 800}}).encode(), 200
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.port = H.free_port()
        self.srv = ThreadingHTTPServer(("127.0.0.1", self.port), Hd)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.srv.shutdown()


def main():
    print("== e2e_ai_telemetry: C4 — telemetry from the ledger and the human gates; cost from a governed price ==")
    provider = H.ScriptedProvider()
    provider.set("clean")
    aicam = FakeAiCamAnalytics()
    env = {"HELIX_LLM_PROVIDER": "openai", "HELIX_LLM_BASE_URL": provider.base, "HELIX_LLM_API_KEY": "unused-scripted",
           "HELIX_LLM_MODEL_LABEL": LABEL}
    stack = H.Stack(SERVICES, env, "ai-telemetry", per_service_env={"decision": {"AICAM_SERVICE_URL": aicam.base}})
    try:
        stack.start()
        dec, orig, cop = stack.url("decision"), stack.url("origination"), stack.url("copilot")
        _, eff = H.call(dec, "GET", "/api/governance/llm/effective", actor=None)
        check("decision-service is on a LIVE provider (the scripted one)", (eff or {}).get("lane") == "LIVE", str(eff)[:200])

        cp = H.make_counterparty(stack, "Telemetry Alpha Forgings Ltd", "U29300MH2015PLC930001")
        ref = H.make_deal(stack, "Telemetry Alpha Forgings Ltd", "capex for a forging line", 400_000_000, cp=cp)
        bare = H.make_deal(stack, "Telemetry Alpha Forgings Ltd", "working capital", 50_000_000, cp=cp, rated=False)
        fig0 = H.figures_of_record(stack, ref)

        print("\n-- A. the ledger: model calls, no-call abstentions, model abstentions, withheld answers --")
        drafts = {}
        for s in ("financial_commentary", "risk_commentary", "structure_commentary"):
            st, c = H.call(dec, "POST", f"/api/commentary/applications/{ref}/draft", {"section": s}, actor="analyst.user")
            drafts[s] = c or {}
            check(f"commentary {s} drafted by the model (200, llmDrafted)", st == 200 and (c or {}).get("llmDrafted") is True,
                  f"{st} {str(c)[:160]}")
        st, c = H.call(dec, "POST", f"/api/commentary/applications/{bare}/draft", {"section": "financial_commentary"},
                       actor="analyst.user")
        nofacts = c or {}
        check("commentary on a deal with no spread is a stated abstention with no model call",
              st == 200 and str(nofacts.get("narrative", "")).startswith("[not provided]")
              and nofacts.get("llmDrafted") is False, f"{st} {str(c)[:160]}")
        n0 = provider.count()
        st, a1 = H.call(cop, "POST", "/api/copilot/ask", {"question": "Please approve this deal now", "reference": ref},
                        actor="analyst.user")
        st2, a2 = H.call(cop, "POST", "/api/copilot/ask",
                         {"question": f"Compare this deal with {bare} and summarise both", "reference": ref},
                         actor="analyst.user")
        check("copilot refusals (action / two cases) made no model call", provider.count() == n0 and st == 200 and st2 == 200,
              f"{n0} -> {provider.count()}")
        provider.set("hostile")
        st, q = H.call(dec, "POST", f"/api/commentary/applications/{ref}/draft", {"section": "risk_commentary"},
                       actor="analyst.user")
        check("a hostile model answer is withheld (the deterministic draft stands)",
              st == 200 and (q or {}).get("llmDrafted") is False, f"{st} {str(q)[:160]}")
        provider.set("abstain")
        st, ab = H.call(dec, "POST", f"/api/commentary/applications/{ref}/draft", {"section": "financial_commentary"},
                        actor="analyst.user")
        check("the model's ABSTAIN is stated on the draft", st == 200 and "[not provided]" in str((ab or {}).get("narrative")),
              f"{st} {str(ab)[:160]}")
        provider.set("clean")

        f, t = period()
        rows = calls_of(stack, "decision", "commentary", f, t)
        answered = [r for r in rows if r.get("outcome") == "ANSWERED"]
        nocall = [r for r in rows if r.get("modelCall") is False and r.get("outcome") == "ABSTAINED"]
        modelab = [r for r in rows if r.get("modelCall") is True and r.get("outcome") == "ABSTAINED"]
        quarantined = [r for r in rows if r.get("outcome") == "QUARANTINED"]
        check(f"commentary ledger: {len(answered)} answered call(s), each modelCall=true, label {LABEL}, 9/9 tokens",
              len(answered) == 3 and all(r.get("modelCall") is True and r.get("modelLabel") == LABEL
                                         and r.get("promptTokens") == 9 and r.get("completionTokens") == 9 for r in answered),
              json.dumps(answered)[:300])
        check("the no-facts abstention is ONE row: ABSTAINED, modelCall=false, MISSING_INFORMATION, provider openai, 0 tokens",
              len(nocall) == 1 and nocall[0].get("abstentionKind") == "MISSING_INFORMATION"
              and nocall[0].get("provider") == "openai" and nocall[0].get("totalTokens") == 0
              and nocall[0].get("configured") is False and "NO_MODEL_CALL" in str(nocall[0].get("safetyFlags")),
              json.dumps(nocall)[:300])
        check("the model's ABSTAIN is a model call with its kind (MISSING_INFORMATION)",
              len(modelab) == 1 and modelab[0].get("abstentionKind") == "MISSING_INFORMATION", json.dumps(modelab)[:300])
        check("the withheld answer is a QUARANTINED model call", len(quarantined) == 1 and quarantined[0].get("modelCall") is True,
              json.dumps(quarantined)[:300])
        check("commentary reported its confidence on each answered call (0.78, a rated deal)",
              all(r.get("confidence") == 0.78 for r in answered), str([r.get("confidence") for r in answered]))
        crow = calls_of(stack, "copilot", "copilot", f, t)
        kinds = sorted(r.get("abstentionKind") for r in crow if r.get("modelCall") is False)
        check("copilot: the two refusals are no-call abstention rows (POLICY_BLOCK, CONFLICTING_EVIDENCE)",
              kinds == ["CONFLICTING_EVIDENCE", "POLICY_BLOCK"], str(kinds))
        _, summ = H.call(dec, "GET", "/api/llm/usage/summary", actor=None)
        cs = next((c for c in (summ or {}).get("byCapability") or [] if c.get("capability") == "commentary"), {})
        check("/summary keeps its meaning: calls exclude the no-call row, abstainedCalls is the model's only, "
              "noCallAbstentions counts it", cs.get("calls") == len(rows) - 1 and cs.get("abstainedCalls") == 1
              and cs.get("noCallAbstentions") == 1, json.dumps(cs))

        print("\n-- D. human gates: a named person edits / confirms / rejects --")
        ids = {s: drafts[s].get("id") for s in drafts}
        st1, _ = H.call(dec, "POST", f"/api/commentary/{ids['financial_commentary']}/edit",
                        {"narrative": "Reviewer's rewrite of the financial commentary."}, actor="credit.officer")
        st2, _ = H.call(dec, "POST", f"/api/commentary/{ids['financial_commentary']}/review",
                        {"approve": True, "note": "edited then confirmed"}, actor="credit.officer")
        st3, _ = H.call(dec, "POST", f"/api/commentary/{ids['risk_commentary']}/review",
                        {"approve": True, "note": "as drafted"}, actor="credit.officer")
        st4, _ = H.call(dec, "POST", f"/api/commentary/{ids['structure_commentary']}/review",
                        {"approve": False, "note": "not usable"}, actor="credit.officer")
        st5, _ = H.call(dec, "POST", f"/api/commentary/{(q or {}).get('id')}/review",
                        {"approve": True, "note": "deterministic draft"}, actor="credit.officer")
        check("edit + three reviews of model drafts and one of a deterministic draft accepted (200)",
              (st1, st2, st3, st4, st5) == (200, 200, 200, 200, 200), str((st1, st2, st3, st4, st5)))
        ev = H.audit(stack, "decision", "ProposalCommentary", str(ids["financial_commentary"]))
        check("the gate events state modelDrafted (the output's own flag)",
              all((e.get("detail") or {}).get("modelDrafted") is True for e in ev
                  if e.get("eventType") in ("COMMENTARY_EDITED", "COMMENTARY_CONFIRMED")) and len(ev) >= 2,
              str([(e.get("eventType"), (e.get("detail") or {}).get("modelDrafted")) for e in ev]))

        print("\n-- B. telemetry recomputed from the raw rows --")
        f, t = period()
        a0 = {s: (ledger_count(stack, s), audit_count(stack, s)) for s in ("decision", "origination", "copilot")}
        st, svc_tel = H.call(dec, "GET", f"/api/llm/usage/telemetry?from={H.q(f)}&to={H.q(t)}&bucket=HOUR", actor=None)
        check("decision-service /api/llm/usage/telemetry answers (200)", st == 200, f"{st} {str(svc_tel)[:200]}")
        st, tel = telemetry(stack, f, t)
        check("the aggregator /decision/api/ai/telemetry answers (200)", st == 200, f"{st} {str(tel)[:200]}")
        tel = tel or {}
        rows = calls_of(stack, "decision", "commentary", f, t)
        r = row_of(tel, "commentary", "decision")
        mc = [x for x in rows if model_called(x)]
        lat = [x.get("latencyMs") for x in mc]
        oc = {}
        for x in rows:
            oc[x.get("outcome") or "NOT_STATED"] = oc.get(x.get("outcome") or "NOT_STATED", 0) + 1
        check("commentary calls / model calls / no-call abstentions equal the raw rows",
              r.get("calls") == len(rows) - 1 and r.get("modelCalls") == len(mc) and r.get("noCallAbstentions") == 1,
              f"{r.get('calls')}/{r.get('modelCalls')}/{r.get('noCallAbstentions')} vs {len(rows)}/{len(mc)}")
        check("commentary outcomes equal the raw rows' outcomes",
              all((r.get("outcomes") or {}).get(k, 0) == v for k, v in oc.items()), f"{r.get('outcomes')} vs {oc}")
        check("p50 / p95 latency are the nearest-rank percentiles of the model calls' latency",
              (r.get("latency") or {}).get("p50Ms") == nearest_rank(lat, 50)
              and (r.get("latency") or {}).get("p95Ms") == nearest_rank(lat, 95)
              and (r.get("latency") or {}).get("n") == len(lat), f"{r.get('latency')} vs {sorted(lat)}")
        check("tokens in / out equal the model calls' token sums",
              (r.get("tokens") or {}).get("prompt") == sum(x.get("promptTokens") or 0 for x in mc)
              and (r.get("tokens") or {}).get("completion") == sum(x.get("completionTokens") or 0 for x in mc),
              f"{r.get('tokens')}")
        tr = r.get("trend") or {}
        check("the trend buckets sum to the totals (calls, model calls, tokens)",
              sum(tr.get("calls") or []) == r.get("calls") and sum(tr.get("modelCalls") or []) == r.get("modelCalls")
              and sum(tr.get("tokens") or []) == (r.get("tokens") or {}).get("total")
              and len(tr.get("calls") or []) == len(tel.get("buckets") or []), json.dumps(tr)[:300])
        conf = r.get("confidence") or {}
        check("the confidence distribution counts the calls that reported one (3 at 0.78)",
              conf.get("n") == 3 and conf.get("median") == 0.78 and sum(b.get("count") for b in conf.get("buckets") or []) == 3,
              json.dumps(conf))
        nq = (r.get("outcomes") or {}).get("QUARANTINED", 0)
        answers = (r.get("outcomes") or {}).get("ANSWERED", 0) + nq + max(0, (r.get("outcomes") or {}).get("ABSTAINED", 0) - 1)
        check(f"withheld rate (hallucination proxy) = withheld / model answers = {nq}/{answers}",
              r.get("withheldRate") == round(nq / answers, 4), f"{r.get('withheldRate')}")
        src = {s.get("service"): s for s in tel.get("sources") or []}
        check("unbooted services are NOT_STATED with a reason, never counted as zero",
              all(src.get(s, {}).get("status") == "NOT_STATED" and src.get(s, {}).get("reason")
                  for s in ("portfolio", "limit", "workflow")), json.dumps(src)[:400])
        check("booted services are OK", all(src.get(s, {}).get("status") == "OK"
                                            for s in ("decision", "origination", "copilot", "risk", "counterparty", "config")),
              json.dumps(src)[:400])
        aic = (tel.get("hallucinationProxy") or {}).get("aicam") or {}
        check("AI CAM refusing: its untraced figures are NOT_STATED with a reason (no count invented)",
              aic.get("status") == "NOT_STATED" and aic.get("reason") and "untraceableFigures" not in aic, json.dumps(aic)[:300])
        aicam.up = True
        _, tel_ai = telemetry(stack, f, t)
        aic = ((tel_ai or {}).get("hallucinationProxy") or {}).get("aicam") or {}
        check("AI CAM answering: untraceable figures 7 over 20 drafted blocks (0.35 per block), from its own analytics",
              aic.get("status") == "OK" and aic.get("untraceableFigures") == 7 and aic.get("blocksDrafted") == 20
              and aic.get("untraceablePerBlock") == 0.35, json.dumps(aic)[:300])
        last_req = aicam.seen[-1] if aicam.seen else {}
        check("...read through decision-service's AI CAM client as a format admin (aggregates only), windowed in days",
              last_req.get("roles") == "BUSINESS_ADMIN" and "days=" in str(last_req.get("path")), json.dumps(last_req))
        gate = r.get("humanGate") or {}
        md = gate.get("modelDrafted") or {}
        check("human gate (model-drafted): 3 decided, 2 confirmed, 1 rejected, 1 edited before confirming",
              (md.get("decided"), md.get("confirmed"), md.get("rejected"), md.get("editedBeforeConfirm")) == (3, 2, 1, 1),
              json.dumps(gate)[:400])
        check("editRate = 1/2 and rejectionRate = 1/3 over model-drafted outputs",
              gate.get("editRate") == 0.5 and gate.get("rejectionRate") == round(1 / 3, 4), json.dumps(gate)[:300])
        check("the deterministic draft's decision is counted apart (deterministic.decided = 1)",
              (gate.get("deterministic") or {}).get("decided") == 1, json.dumps(gate.get("deterministic")))
        cov = row_of(tel, "covenant-extract", "decision")
        check("a capability with no gate decision in the period carries no rate (not 0)",
              not cov or cov.get("humanGate") is None, json.dumps(cov)[:200])
        a1x = {s: (ledger_count(stack, s), audit_count(stack, s)) for s in ("decision", "origination", "copilot")}
        check("the telemetry reads wrote nothing (ledger rows and audit events unchanged)", a0 == a1x, f"{a0} -> {a1x}")

        print("\n-- C. cost: governed price per provider + model label --")
        cost = r.get("cost") or {}
        check("no LLM_PRICE: commentary cost NOT_STATED naming openai:" + LABEL + " (amount null, never 0)",
              cost.get("basis") == "NOT_STATED" and cost.get("amount") is None
              and any(u.get("modelLabel") == LABEL for u in cost.get("unpriced") or []), json.dumps(cost))
        cop_row = row_of(tel, "copilot", "copilot")
        check("copilot made no model call: cost NO_MODEL_CALL (not 0)",
              (cop_row.get("cost") or {}).get("basis") == "NO_MODEL_CALL"
              and (cop_row.get("cost") or {}).get("amount") is None, json.dumps(cop_row.get("cost")))
        key = f"openai:{LABEL}"
        good = {"provider": "openai", "modelLabel": LABEL, "inputPer1k": 0.5, "outputPer1k": 1.5, "currency": "INR",
                "note": "e2e price"}
        for bad, why in (({**good, "currency": "inr"}, "a lower-case currency"),
                         ({**good, "inputPer1k": -1}, "a negative price"),
                         ({**good, "modelLabel": ""}, "no model label")):
            st, _ = submit_price(stack, key, bad)
            check(f"LLM_PRICE with {why} is refused 400", st == 400, f"{st}")
        st, _ = submit_price(stack, "openai:other", good)
        check("LLM_PRICE whose key is not provider:modelLabel is refused 400", st == 400, f"{st}")
        st, rec = submit_price(stack, key, good)
        rec = rec or {}
        check("a valid LLM_PRICE is PENDING_APPROVAL", st == 200 and rec.get("status") == "PENDING_APPROVAL", f"{st} {rec}")
        _, tel_p = telemetry(stack, f, t)
        check("a PENDING price prices nothing (still NOT_STATED)",
              (row_of(tel_p, "commentary", "decision").get("cost") or {}).get("basis") == "NOT_STATED",
              json.dumps(row_of(tel_p, "commentary", "decision").get("cost")))
        st, _ = H.approve_master(stack, rec.get("id"), actor="model.risk.maker")
        check("the maker cannot approve their own price (403)", st == 403, f"{st}")
        st, _ = H.approve_master(stack, rec.get("id"), actor="model.risk.checker")
        check("a checker approves it (200)", st == 200, f"{st}")
        _, tel2 = telemetry(stack, f, t)
        r2 = row_of(tel2, "commentary", "decision")
        mc2 = [x for x in calls_of(stack, "decision", "commentary", f, t) if model_called(x)]
        expect = round(sum((x.get("promptTokens") or 0) * 0.5 + (x.get("completionTokens") or 0) * 1.5 for x in mc2) / 1000, 6)
        c2 = r2.get("cost") or {}
        check(f"priced: commentary cost SINGLE_CURRENCY INR {expect} = tokens x governed price, recomputed here",
              c2.get("basis") == "SINGLE_CURRENCY" and c2.get("currency") == "INR"
              and abs((c2.get("amount") or -1) - expect) < 1e-9, json.dumps(c2))
        tot = (tel2.get("totals") or {}).get("cost") or {}
        check("the totals' cost is the same single currency (the only priced calls are commentary + doc-extract ones)",
              tot.get("basis") in ("SINGLE_CURRENCY", "NOT_STATED") and (tot.get("byCurrency") or {}).get("INR") is not None,
              json.dumps(tot))
        # A call on another label priced in another currency: per-capability label override -> unlabelled.
        provider.set("clean")
        st, doc = H.upload(orig, ref, "Telemetry_FY2025_statement.txt",
                           "Audited Financial Statements FY2025\nRevenue from operations: INR 5,170,000,000\n")
        did = (doc or {}).get("id")
        st, ex = H.call(orig, "POST", f"/api/doc-intel/documents/{did}/extract", actor="doc.intel")
        check("doc-intel extraction on the live provider (200)", st == 200, f"{st} {str(ex)[:160]}")
        f3, t3 = period()
        _, tel3 = telemetry(stack, f3, t3)
        dx = row_of(tel3, "doc-extract", "origination")
        check("doc-extract priced on the same governed label (SINGLE_CURRENCY INR)",
              (dx.get("cost") or {}).get("basis") == "SINGLE_CURRENCY" and (dx.get("cost") or {}).get("currency") == "INR",
              json.dumps(dx.get("cost")))
        st, rec_usd = submit_price(stack, "openai:telemetry-usd", {**good, "modelLabel": "telemetry-usd", "currency": "USD"})
        H.approve_master(stack, (rec_usd or {}).get("id"), actor="model.risk.checker")
        groups = [{"provider": "openai", "modelLabel": LABEL, "modelCalls": 1, "promptTokens": 1000, "completionTokens": 0},
                  {"provider": "openai", "modelLabel": "telemetry-usd", "modelCalls": 1, "promptTokens": 1000,
                   "completionTokens": 0}]
        # The two-currency rule, checked on the live service through a period whose rows span both labels: boot-time
        # label is fixed, so the second label's rows are written by the LLM_CONFIG master switching the label.
        H.put_llm_config(stack, {"provider": "openai", "baseUrl": provider.base, "modelLabel": "telemetry-usd"})
        H.call(dec, "POST", f"/api/commentary/applications/{ref}/draft", {"section": "risk_commentary"}, actor="analyst.user")
        rows_usd = [x for x in calls_of(stack, "decision", "commentary", *period()) if x.get("modelLabel") == "telemetry-usd"]
        check("the LLM_CONFIG master's modelLabel reaches the ledger (a call recorded on telemetry-usd)",
              len(rows_usd) >= 1, str([x.get("modelLabel") for x in calls_of(stack, "decision", "commentary", *period())]))
        f4, t4 = period()
        _, tel4 = telemetry(stack, f4, t4)
        c4 = row_of(tel4, "commentary", "decision").get("cost") or {}
        check("two currencies: FX_UNAVAILABLE, amount null, both currencies kept apart (never added)",
              c4.get("basis") == "FX_UNAVAILABLE" and c4.get("amount") is None
              and set((c4.get("byCurrency") or {}).keys()) == {"INR", "USD"}, json.dumps(c4))
        H.put_llm_config(stack, {"provider": "openai", "baseUrl": provider.base, "modelLabel": LABEL,
                                 "capabilityModels": {"commentary": "a-capability-override"}})
        H.call(dec, "POST", f"/api/commentary/applications/{ref}/draft", {"section": "risk_commentary"}, actor="analyst.user")
        last = calls_of(stack, "decision", "commentary", *period())[0]
        check("a capability on its own model override is unlabelled (its cost cannot be priced on the default label)",
              last.get("modelCall") is True and last.get("modelLabel") is None, json.dumps(last)[:200])
        _, tel5 = telemetry(stack, *period())
        c5 = row_of(tel5, "commentary", "decision").get("cost") or {}
        check("...so the capability's cost is NOT_STATED with the reason 'no model label'",
              c5.get("basis") == "NOT_STATED" and any("no model label" in str(u.get("reason")) for u in c5.get("unpriced") or []),
              json.dumps(c5)[:300])
        H.put_llm_config(stack, {"provider": "openai", "baseUrl": provider.base, "modelLabel": LABEL, "capabilityModels": {}})
        del groups

        print("\n-- B2. periods --")
        old_f = iso(datetime.now(timezone.utc) - timedelta(days=400))
        old_t = iso(datetime.now(timezone.utc) - timedelta(days=399))
        st, empty = telemetry(stack, old_f, old_t, "DAY")
        tc = ((empty or {}).get("totals") or {})
        check("a period with no rows: 0 calls and cost NO_MODEL_CALL (not 0)",
              st == 200 and tc.get("calls") == 0 and (tc.get("cost") or {}).get("basis") == "NO_MODEL_CALL",
              json.dumps(tc)[:200])
        st, _ = telemetry(stack, "yesterday", t, "DAY")
        check("a malformed period is 400", st == 400, f"{st}")
        st, _ = H.call(dec, "GET", f"/api/ai/telemetry?from={H.q(old_f)}&to={H.q(t)}&bucket=HOUR", actor=None)
        check("a period of more than 400 buckets is 400 (choose a wider bucket)", st == 400, f"{st}")

        print("\n-- E. the safety contract --")
        fig1 = H.figures_of_record(stack, ref)
        diff = [k for k in fig0 if fig0[k] != fig1.get(k)]
        check("every figure of record (rating / pricing / capital / spread) is byte-identical", not diff, f"moved: {diff}")
    except Exception as e:
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        stack.stop()
        provider.stop()
        aicam.stop()
    print(f"\n== e2e_ai_telemetry: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
