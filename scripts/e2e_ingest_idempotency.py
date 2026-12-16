#!/usr/bin/env python3
"""
The INBOUND idempotency guarantee is the DATABASE's, and the extraction map's targets are the
CHART's — e2e (unit 5 / fx-ingest-guarantee).

All through the gateway on :8080. Two defects are covered; both were places where a claim the
platform makes about itself was not true of its code.

  1. INGEST IDEMPOTENCY WAS AN ANNOTATION, NOT A CONSTRAINT.
     com.helix.common.ingest.IngestionRecord declares
         @UniqueConstraint(name="uq_ingest_source_key", columnNames={"source","idempotencyKey"})
     and CLAUDE.md presents the connector contract as "IngestionGuard (idempotent on (source,
     idempotencyKey))" — the guarantee every connector, and every foreign system told to replay
     safely, relies on. Hibernate issues NO DDL here (ddl-auto: none; Flyway owns the schema), so
     that constraint existed only in JPA metadata: `grep -rn uq_ingest_source_key
     */src/main/resources/db/migration/` returned nothing, in all nine services that map the
     entity. A retried or concurrent delivery that got past IngestionGuard's read-then-insert was
     double-ingested and the database did not stop it.

     WHY THIS SUITE READS THE INDEX CATALOGUE. "A replay is refused" is NOT evidence that the
     database refuses it: with Hikari pool size 1 and the whole ingest in one transaction, the
     guard's read-then-insert serialises and behaves identically whether or not the index exists,
     so a behavioural probe passes on the defective build too. The distinction IS the point of this
     unit, so section 1 asks each service what its own database catalogue actually holds — the
     index name, its columns, that it is UNIQUE and not partial — through the read-only
     GET /api/ingest/guarantee that helix-common exposes in every service. That assertion fails,
     loudly and per service, exactly when the migration is absent. Section 2 then shows the
     behaviour the constraint backs: a replayed delivery is refused and nothing is applied twice.

  2. A MIS-KEYED EXTRACTION MAP SILENTLY DROPPED A FINANCIAL LINE.
     A FINANCIAL_TEMPLATE's payload.extractionMap maps {extraction field name -> the spread line
     the figure is written to}. Its VALUES had no tie to CanonicalChart (TemplateFormulaValidator
     said so about itself, under a heading "STILL OUTSTANDING"), and origination-service writes
     lines.put(value, figure) without validating the target. A renamed or typo'd chart key left the
     extracted REVENUE on a cell nothing reads, the REVENUE line absent, and an absent line is read
     downstream as 0.0 — a missing figure indistinguishable from a real zero, on the deterministic
     path into rating and pricing. Section 3 proves the value is now resolved against the chart at
     AUTHORING time, so a dead key is refused rather than discovered as a wrong figure.

NOT ASSERTED HERE, deliberately. origination-service's FinancialTemplateClient also DROPS a
dead-target mapping when it parses a resolved template (the runtime belt for a master stored before
the authoring gate existed). That path is unreachable through the API now that the gate refuses such
a payload, so it has no honest e2e: it is a code-level guard, not a claim this suite makes.

REPEATABILITY (this suite must pass twice against ONE database):
  * every master record it AUTHORS uses a per-run stamped recordKey (ING-<token>), and every
    rejected probe persists nothing at all — so run 2 never collides with run 1's records, and
    nothing it writes can pre-empt its own probe;
  * the templates it approves are selector-pinned to the segment INGEST_IDEM_LAB, used by nothing
    else in the platform, so two runs' leftovers can never out-rank a shipped template for a real
    deal (and this suite never asserts WHICH template resolves for that segment);
  * the bureau delivery's idempotency key is stamped too. That key is global per source system, so
    an unstamped key would make run 2's FIRST delivery a replay of run 1's and invert section 2;
  * the counterparty fixture is created per run with a stamped registration number;
  * section 1 is a read of the schema catalogue — it mutates nothing and is stable across runs.
"""
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
TOKEN = str(int(time.time() * 1000))[-9:]

# A segment used by NOTHING else in the platform, so a template this suite approves can never
# out-rank another suite's (or a shipped) template for a real deal.
SEG = "INGEST_IDEM_LAB"

# Every service that maps IngestionRecord, with its gateway prefix. Nine of them: the gateway
# strips the first segment. Asserted as a COMPLETE list — a service missing from the loop would
# not quietly pass, because the attested count is asserted against this list's length.
SERVICES = [
    ("config-service", "/config"),
    ("counterparty-service", "/counterparty"),
    ("origination-service", "/origination"),
    ("risk-service", "/risk"),
    ("decision-service", "/decision"),
    ("portfolio-service", "/portfolio"),
    ("copilot-service", "/copilot"),
    ("limit-service", "/limits"),
    ("workflow-service", "/workflow"),
]


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def msg(body):
    """The API error message, whatever shape the error body arrived in."""
    if isinstance(body, dict):
        return str(body.get("message") or body.get("error") or body)
    return str(body)


def submit(mtype, key, payload, actor="master.maker"):
    return call("POST", f"/config/api/masters/{mtype}",
                {"recordKey": key, "payload": payload}, actor=actor)


def template(key, extraction, inputs=(), derived=(), ratios=()):
    """A FINANCIAL_TEMPLATE payload pinned to the lab segment, carrying `extraction` verbatim."""
    return {"templateKey": key, "displayName": f"Ingest-idempotency lab — {key}",
            "selector": {"segment": SEG}, "extraInputLines": list(inputs),
            "extraDerivedLines": list(derived), "extraRatios": list(ratios),
            "extractionMap": extraction}


def bureau_envelope(key, score):
    """An Envelope<RawBureauPayload> — field names read off IngestDtos.RawBureauPayload."""
    return {"source": "CREDIT_BUREAU", "vendor": "idem-probe-bureau", "idempotencyKey": key,
            "payloadVersion": "v1",
            "payload": {"bureauName": "IdemProbe Bureau", "subjectName": f"Idem Probe {TOKEN} Ltd",
                        "subjectId": f"IDEM{TOKEN}", "score": score, "scoreModel": "probe-v1",
                        "enquiries6m": 2, "delinquencies24m": 0, "tradelines": 5,
                        "outstanding": 125000000.0, "oldestAcctMonths": 96}}


# ============================================================ 0. fixtures
print("== 0. Fixtures ==")

st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"Idem Probe {TOKEN} Ltd", "legalForm": "PRIVATE_LTD",
    "registrationNo": f"IDEM{TOKEN}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
    "sector": "MANUFACTURING", "country": "IN", "listedEntity": False, "regulatedFi": False,
    "pep": False, "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
    actor="rm.user")
cp = must(st, cp, "counterparty fixture")
CP_ID, CP_REF = cp["id"], cp["reference"]
print(f"  .. counterparty {CP_REF} (id {CP_ID}), run token {TOKEN}")

# The SHIPPED default template, read live — section 3 re-submits its extraction map verbatim to
# prove the new authoring gate does not reject what the platform already ships.
st, shipped = call("GET", "/config/api/masters/FINANCIAL_TEMPLATE/fin-default")
shipped = must(st, shipped, "shipped fin-default master")
SHIPPED_MAP = (shipped.get("payload") or {}).get("extractionMap") or {}


# ============================================================ 1. the DATABASE enforces it
print("\n== 1. The inbound idempotency key is enforced by the DATABASE, in every service ==")
# Read from each service's own index catalogue, not from the JPA mapping that was already wrong.
# Falsifiable: if a service's ingest_idempotency_unique migration is missing, that service answers
# status=NOT_ENFORCED / databaseEnforced=false / indexName=null and all three of its checks fail.
# None of these can be satisfied by an ABSENT answer — a missing endpoint exits the suite at must(),
# an unreadable catalogue answers UNKNOWN (which fails), and the attested COUNT is asserted below.
attested = 0
for name, prefix in SERVICES:
    st, g = call("GET", f"{prefix}/api/ingest/guarantee")
    g = must(st, g, f"{name} ingest guarantee")
    check(f"[{name}] the DATABASE refuses a replayed (source, idempotencyKey) — not application code",
          g.get("databaseEnforced") is True and g.get("status") == "ENFORCED"
          and g.get("enforcedBy") == "DATABASE", f"{g.get('status')} / {g.get('hint')}")
    # The catalogue's own answer: name, table and the physical column list IN INDEX ORDER. The
    # service-side comparison is order-INSENSITIVE, so this ordered list can only have come from
    # the index that really exists — it is not an echo of the constant being compared against.
    check(f"[{name}] ... via a real UNIQUE index uq_ingest_source_key on "
          f"ingestion_records (source, idempotency_key)",
          g.get("indexName") == "uq_ingest_source_key"
          and g.get("table") == "ingestion_records"
          and g.get("indexColumns") == ["source", "idempotency_key"],
          f"{g.get('indexName')} {g.get('indexColumns')}")
    # Anti-vacuity: a "yes" that inspected nothing, or that carries a remedy hint, is not a yes.
    check(f"[{name}] ... and the probe really inspected a unique index (no vacuous yes)",
          isinstance(g.get("uniqueIndexesInspected"), int) and g["uniqueIndexesInspected"] >= 1
          and g.get("hint") is None
          and g.get("declaredConstraint") == "uq_ingest_source_key UNIQUE (source, idempotency_key)",
          f"inspected={g.get('uniqueIndexesInspected')} hint={g.get('hint')}")
    attested += 1

check("every service that maps IngestionRecord was attested (nine of them)",
      attested == len(SERVICES) == 9, f"attested {attested} of {len(SERVICES)}")

# Snapshot one service's report. Section 4 re-reads it after the ingest traffic and asserts it is
# byte-identical — which also proves the probe is memoised rather than re-run (and re-timestamped)
# on every request, i.e. that reading the attestation costs the single SQLite connection nothing.
st, before = call("GET", "/counterparty/api/ingest/guarantee")
before = must(st, before, "guarantee snapshot")
GUARANTEE_BEFORE = json.dumps(before, sort_keys=True)
check("the attestation carries the instant it was taken (a report, not a live claim)",
      isinstance(before.get("checkedAt"), str) and before["checkedAt"].startswith("20"),
      str(before.get("checkedAt")))


# ============================================================ 2. a replay changes nothing
print("\n== 2. A replayed delivery is recognised and NOTHING is applied twice ==")
IDEM_KEY = f"ING-IDEM-{TOKEN}"

st, first = call("POST", f"/counterparty/api/counterparties/{CP_ID}/ingest/bureau",
                 bureau_envelope(IDEM_KEY, 742), actor="rm.user")
first = must(st, first, "first bureau delivery")
check("the first delivery is ACCEPTED (accepted=true, duplicate=false)",
      first.get("accepted") is True and first.get("duplicate") is False, str(first))
check("... and names the counterparty it was applied to",
      first.get("canonicalRef") == CP_REF, f"{first.get('canonicalRef')} vs {CP_REF}")

st, stored = call("GET", f"/counterparty/api/counterparties/{CP_ID}/bureau")
stored = must(st, stored, "stored bureau record")
check("the delivery landed: the stored bureau score is the one delivered (742)",
      stored.get("creditScore") == 742, str(stored.get("creditScore")))
check("... as ADVISORY input (a bureau score never becomes an authoritative figure)",
      stored.get("advisory") is True, str(stored.get("advisory")))
record_id_before = stored.get("id")

# The replay carries a DIFFERENT score on the SAME idempotency key. If the guarantee failed, the
# second payload would be applied and the stored score would move to 111 — so this assertion is
# falsified by exactly the defect it is here for, not by a missing field.
st, replay = call("POST", f"/counterparty/api/counterparties/{CP_ID}/ingest/bureau",
                  bureau_envelope(IDEM_KEY, 111), actor="rm.user")
replay = must(st, replay, "replayed bureau delivery")
check("the replay is recognised as a DUPLICATE (accepted=true, duplicate=true)",
      replay.get("accepted") is True and replay.get("duplicate") is True, str(replay))
check("... resolving to the SAME canonical subject as the original",
      replay.get("idempotencyKey") == IDEM_KEY and replay.get("canonicalRef") == CP_REF, str(replay))

st, after = call("GET", f"/counterparty/api/counterparties/{CP_ID}/bureau")
after = must(st, after, "stored bureau record after replay")
check("the replay's conflicting score (111) was NOT applied — the stored row is byte-identical",
      after.get("creditScore") == 742 and after.get("id") == record_id_before
      and json.dumps(after, sort_keys=True) == json.dumps(stored, sort_keys=True),
      f"{stored} vs {after}")

# One delivery, one domain write, one audit event. A second BUREAU_INGESTED on this counterparty
# would mean the payload was applied twice.
st, trail = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={CP_REF}")
trail = must(st, trail, "counterparty audit trail")
ingested = [e for e in trail if e.get("eventType") == "BUREAU_INGESTED"]
check("exactly ONE BUREAU_INGESTED event for two deliveries of the same key",
      len(ingested) == 1, f"{len(ingested)} events")

# A genuinely NEW key is still accepted — the constraint refuses replays, not deliveries.
st, fresh = call("POST", f"/counterparty/api/counterparties/{CP_ID}/ingest/bureau",
                 bureau_envelope(f"{IDEM_KEY}-B", 690), actor="rm.user")
fresh = must(st, fresh, "second distinct delivery")
check("a DIFFERENT idempotency key is still accepted (the key pair is what is unique, not the source)",
      fresh.get("accepted") is True and fresh.get("duplicate") is False, str(fresh))
st, after2 = call("GET", f"/counterparty/api/counterparties/{CP_ID}/bureau")
after2 = must(st, after2, "stored bureau record after the second delivery")
check("... and that one DID land (score 690, a new row)",
      after2.get("creditScore") == 690 and after2.get("id") != record_id_before,
      str(after2.get("creditScore")))


# ============================================================ 3. the extraction map's targets
print("\n== 3. A FINANCIAL_TEMPLATE extraction map naming a dead line is REFUSED at authoring ==")

# (a) A renamed / typo'd chart key. This is the silent-zero defect: the extracted REVENUE would be
#     written to a cell nothing reads and REVENUE would stay absent, which reads as 0.0 downstream.
bad_typo = f"ING-{TOKEN}-typo"
st, b = submit("FINANCIAL_TEMPLATE", bad_typo, template(bad_typo, {"revenue": "REVENEU"}))
check("a target that is not a chart line at all is rejected (400)", st == 400, f"HTTP {st} {b}")
check("... naming the offending field AND the dead target", "REVENEU" in msg(b) and "revenue" in msg(b),
      msg(b))
check("... and saying what would have gone wrong (an absent line reads as 0.0)",
      "0.0" in msg(b) and "ABSENT" in msg(b), msg(b))

# (b) A canonical DERIVED line. The engine computes it and POST /spread rejects a period that
#     supplies one, so this template would break the draft-from-extraction path for every deal.
bad_derived = f"ING-{TOKEN}-derived"
st, b = submit("FINANCIAL_TEMPLATE", bad_derived, template(bad_derived, {"ebitda": "EBITDA"}))
check("a target the engine COMPUTES (EBITDA) is rejected (400)", st == 400, f"HTTP {st} {b}")
check("... explaining that the engine computes it", "EBITDA" in msg(b) and "COMPUTES" in msg(b), msg(b))

# (c) A cash-flow statement line — computed, and only present on a period that has a prior one.
bad_cf = f"ING-{TOKEN}-cashflow"
st, b = submit("FINANCIAL_TEMPLATE", bad_cf, template(bad_cf, {"capex": "CAPEX"}))
check("a cash-flow statement line (CAPEX) is rejected too (400)", st == 400, f"HTTP {st} {b}")

# (d) Two entries that collapse to ONE field once the consumer lower-cases the key: one of the two
#     targets is silently discarded, so the figure lands on an unpredictable line.
bad_case = f"ING-{TOKEN}-case"
st, b = submit("FINANCIAL_TEMPLATE", bad_case,
               template(bad_case, {"Revenue": "REVENUE", "revenue": "COGS"}))
check("two entries differing only in case (one target would be discarded) are rejected (400)",
      st == 400, f"HTTP {st} {b}")

# (e) A map that is not an object at all: the consumer discards it, so the master would claim a
#     governed mapping it does not have and the built-in default would silently apply.
bad_shape = f"ING-{TOKEN}-shape"
st, b = submit("FINANCIAL_TEMPLATE", bad_shape, template(bad_shape, ["revenue", "REVENUE"]))
check("an extractionMap that is not an object is rejected (400)", st == 400, f"HTTP {st} {b}")

# Nothing rejected above may sit in the maker-checker queue, or a checker could still approve it.
st, pending = call("GET", "/config/api/masters/queue/pending")
pending = must(st, pending, "pending queue")
queued = {r["recordKey"] for r in pending} & {bad_typo, bad_derived, bad_cf, bad_case, bad_shape}
check("no rejected payload reached the maker-checker queue", not queued, str(sorted(queued)))

print("\n== 3b. A LEGAL extraction map is still accepted (the gate is not a blanket refusal) ==")
# A canonical input line AND one of this template's own declared extra input lines are both legal
# targets, and many field names mapping to one line is the normal case, not an error.
ok_key = f"ING-{TOKEN}-ok"
st, ok = submit("FINANCIAL_TEMPLATE", ok_key, template(
    ok_key,
    {"revenue": "REVENUE", "sales": "REVENUE", "turnover": "REVENUE",
     "total_debt": "LONG_TERM_DEBT", "cfo": "CFO",
     "promoter_net_worth": "PROMOTER_NET_WORTH"},
    inputs=[{"key": "PROMOTER_NET_WORTH", "label": "Promoter net worth (external)"}]))
check("a map onto canonical input lines + this template's own extra input line is accepted",
      st == 200 and ok.get("status") == "PENDING_APPROVAL", f"HTTP {st} {ok}")
if st == 200:
    st, ap = call("POST", f"/config/api/masters/records/{ok['id']}/approve", actor="master.checker")
    check("... and the CHECKER-side gate accepts it too (-> ACTIVE, the queue cannot wedge)",
          st == 200 and ap.get("status") == "ACTIVE", f"HTTP {st} {ap}")

# The payload the platform SHIPS must still validate — read live, not assumed. If this fails, the
# shipped default itself names a dead line, which is a finding about the seed, not a reason to
# relax the gate. Guarded against vacuity: an empty map would validate trivially.
check("the shipped fin-default master really carries an extraction map (not an empty one)",
      len(SHIPPED_MAP) >= 20, f"{len(SHIPPED_MAP)} entries")
shipped_copy = f"ING-{TOKEN}-shipped"
st, sc = submit("FINANCIAL_TEMPLATE", shipped_copy, template(shipped_copy, SHIPPED_MAP))
check("the SHIPPED extraction map, submitted verbatim, is accepted by the new gate",
      st == 200 and sc.get("status") == "PENDING_APPROVAL", f"HTTP {st} {sc}")
if st == 200:
    st, ap = call("POST", f"/config/api/masters/records/{sc['id']}/approve", actor="master.checker")
    check("... and approves to ACTIVE", st == 200 and ap.get("status") == "ACTIVE", f"HTTP {st} {ap}")

# Every value in the shipped map is a canonical INPUT line — the property the gate now enforces,
# asserted here directly against the live payload so a future seed edit that breaks it is caught
# even if the submit above were somehow not reached.
CANONICAL_INPUT_LINES = ["REVENUE", "COGS", "OPERATING_EXPENSES", "DEPRECIATION",
                         "INTEREST_EXPENSE", "TAX", "TOTAL_ASSETS", "CURRENT_ASSETS", "CASH",
                         "CURRENT_LIABILITIES", "SHORT_TERM_DEBT", "LONG_TERM_DEBT",
                         "CURRENT_PORTION_LTD", "NET_WORTH", "CFO"]
dead = sorted({v for v in SHIPPED_MAP.values() if v not in CANONICAL_INPUT_LINES})
check("every shipped extraction target is a canonical INPUT line of the chart", not dead, str(dead))


# ============================================================ 4. the attestation is read-only
print("\n== 4. Nothing this suite did moved the guarantee ==")
st, final = call("GET", "/counterparty/api/ingest/guarantee")
final = must(st, final, "final guarantee read")
check("the database-enforcement attestation is byte-identical after the ingest + replay run",
      json.dumps(final, sort_keys=True) == GUARANTEE_BEFORE,
      f"{GUARANTEE_BEFORE} vs {json.dumps(final, sort_keys=True)}")


print(f"\n== ingest idempotency + extraction-map authoring e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
