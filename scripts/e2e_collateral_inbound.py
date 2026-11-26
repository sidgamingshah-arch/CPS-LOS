#!/usr/bin/env python3
"""
Inbound collateral seams: unauthenticated e-mail + COLLATERAL_REGISTRY charge search — e2e (R2-D).

Two gaps on one seam. COLLATERAL_REGISTRY was the last declared SourceSystem with no adapter, and
inbound e-mail was absent entirely (the twelve EMAIL_TEMPLATE files are all OUTBOUND). Both are
built on the canonical ingestion contract (Envelope / Provenance / Connector / IngestionGuard),
following the shipped screening-vendor, core-banking and market-data adapters: PUSH (an external
caller POSTs a raw payload) and PULL (Helix fetches out — simulated by default so it is demoable
with no mail server and no registry integration; live is config, not code).

Asserted governance invariants:

  * THE INVARIANT — the human apply-gate is the SOLE writer of Collateral.marketValue. An e-mail is
    unauthenticated, unsolicited input, so it reaches a figure only through the SAME named-human
    gate a hand-uploaded document does, and never one step further: the ingest attaches NOTHING
    (attachments are quarantined, no Document, no extraction, no revaluation, no figure), the accept
    gate reaches exactly the state a hand upload reaches, and the figure still needs
    extract -> confirm. Both halves are asserted: nothing moves before the gates, and the figure
    DOES move after them;
  * mail content is DATA, NEVER INSTRUCTIONS — an instruction-shaped body is surfaced as a warning
    on the record and acted on by nothing;
  * a mail that resolves to no deal, to a non-existent deal, or to SEVERAL deals is left UNMATCHED
    rather than filed against a guessed one, and the accept gate then REQUIRES a named deal;
  * SoD on both gates (403 forbiddenAutonomy, not a generic 400): the mailbox account that delivered
    a mail may not accept it; the actor who ingested a registry search may not rule on its finding;
  * a registry-reported PRIOR CHARGE — the registry's one credit-consequential field — does NOT
    re-rank the bank's security: the ingest writes the finding on its own advisory row and writes
    NOTHING on the collateral; only the named-human gate sets priorChargeStatus, and even then
    marketValue and haircut are byte-identical;
  * a registry answer nobody recognises is an ATTEMPT, never a clean search — the completed-search
    test is an ALLOW-list (SEARCHED / NO_RECORD), so a status this platform has never seen cannot
    read as searched-clean nor count towards the deal's coverage, while NO_RECORD — the real clean
    answer — still does, as does a payload with no status whose CHARGES prove the registry looked;
  * a registry-PUBLISHED ranking is never discarded: a third-party ordinal with no comparable bank
    ordinal, and two charges published at the SAME ordinal, are both surfaced as findings rather
    than resolved away, and no stored basis ever claims "no registry ranking published" when one
    was. The clean directions still read clean: the bank's ordinal ahead of a third party's, and a
    one-sided ranking in the BANK's favour settled by registration dates, raise no finding;
  * the bank's own charge is identified by its WHOLE registered name (after case / punctuation /
    leading-THE normalisation), never by containment: an assignee "(ASSIGNEE OF HELIX BANK LTD)", a
    subsidiary and an employees' society are THIRD PARTIES whose charges surface, while the bank's
    exact name in a variant spelling still reads as ours; a bank charge with NO status is recorded
    UNSPECIFIED and cannot establish the bank's security;
  * charge posture reports COVERAGE, NOT PRESENCE — holdings counted, unsearched ones NAMED, four
    explicit states, and caveats driven by the coverage gap rather than by whether a finding exists
    (a partially searched deal is distinguishable from a fully searched clean one, and a
    REGISTRY_UNAVAILABLE answer counts as NOT searched rather than searched clean); only a search of
    the identifier a holding is bound to NOW is coverage — a re-bound holding's old searches are
    named, never counted, and their findings stay pending;
  * a CONFIRMED prior charge is retired only by an explicit supersede: a later dismissal leaves it
    standing, a later confirmation without supersedesSearchId is refused 409, and the posture counts
    confirmed / dismissed from the per-search rulings rather than the Collateral's single slot;
  * idempotent + provenance-stamped on every ingest — a REPLAY of the same idempotencyKey returns
    duplicate=true and is NOT applied twice; an ATTEMPT answer, and a delivery that assessed no
    holding, never consume the key a completed / assessing delivery would use;
  * the mailbox PULL lane files one quarantined mail per message and a re-poll is a replay; a
    reviewer's promoteAttachments=false keeps a real attachment in quarantine;
  * both lanes are DETERMINISTIC, not AI: every ingest is SYSTEM/engine on the append-only trail and
    nothing on either path is ever stamped AI or labelled "ai:" — while every human gate is stamped
    HUMAN under the real actor's name, so neither over-claiming nor under-claiming can pass;
  * the deterministic figures (authoritative rating grade / model grade / PD and the booked capital
    RWA / capital-required) are byte-identical across the whole run.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import base64
import datetime
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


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
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, {"raw": txt}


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


# ============================================================ FIXTURES
# Everything the suite needs is built here, in one block. Per-run stamps throughout: the
# COLLATERAL_MASTER record this suite authors carries the stamp in its recordKey, because a shared
# master key (e.g. a bare "PROPERTY") would leak into every other suite's threshold resolution.

sfx = str(int(time.time() * 1000))[-9:]
TODAY = datetime.date.today().isoformat()

MASTER_MAKER = f"master.maker.{sfx}"
MASTER_CHECKER = f"master.checker.{sfx}"
REGISTRY_OPS = f"registry.ops.{sfx}"          # the account registry answers arrive under
MAIL_GATEWAY = f"mail.gateway.{sfx}"          # the mailbox service account
CREDIT_OFFICER = f"credit.officer.{sfx}"      # the named human who rules / accepts
ANALYST = f"analyst.{sfx}"
DEAL_AMOUNT = 40_000_000

# A collateral type unique to this run, so the COLLATERAL_MASTER record keyed on it cannot collide
# with another suite's.  collateralType is free-form (uppercased by OriginationService).
NON_REGISTRABLE_TYPE = f"E2EREG{sfx}"


def line(v):
    return {"value": v, "sourceDocument": "fs.pdf", "sourcePage": "P1", "coordinates": "x",
            "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def rated_deal(tag):
    """cp -> app -> spread -> confirm -> rate -> confirm -> capital -> pricing; returns the app ref.

    The spread is captured by the analyst and confirmed by the credit officer: confirmSpread
    enforces maker != checker, so spreading and confirming as one actor would 403 here.
    """
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Inbound {tag} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"INB{tag}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING",
        "country": "IN", "listedEntity": True, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
        actor="rm.user")
    cp = must(st, cp, "counterparty " + tag)
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "facilityType": "TERM_LOAN", "requestedAmount": DEAL_AMOUNT, "currency": "INR",
        "tenorMonths": 60, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": DEAL_AMOUNT * 2, "secured": True}, actor="rm.user")
    reference = must(st, app, "application " + tag)["reference"]
    call("POST", f"/origination/api/applications/{reference}/spread", {"periods": [
        per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{reference}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{reference}/rating/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/capital", actor="credit.ops")
    call("POST", f"/risk/api/risk/{reference}/pricing", actor="rm.user")
    return reference


def add_collateral(reference, description, market_value, ctype="PROPERTY",
                   actor="collateral.analyst"):
    st, c = call("POST", f"/origination/api/applications/{reference}/collaterals", {
        "collateralType": ctype, "description": description, "marketValue": market_value,
        "valuationDate": "2026-01-31", "valuationSource": "Panel valuer", "haircut": 0.25,
        "owner": "Borrower", "location": "Mumbai", "perfectionStatus": "PERFECTED"}, actor=actor)
    return must(st, c, "add collateral " + description)


def collateral_row(reference, collateral_id):
    st, cols = call("GET", f"/origination/api/applications/{reference}/collaterals")
    if st != 200 or not isinstance(cols, list):
        return None
    return next((c for c in cols if c.get("id") == collateral_id), None)


def live_mv(reference, collateral_id):
    row = collateral_row(reference, collateral_id)
    return None if row is None else row.get("marketValue")


def refresh_config():
    """Drop origination's TTL-cached master listings so a freshly authored flag applies now."""
    call("POST", "/origination/api/collateral-journey/config/refresh", actor="credit.ops")


def author_master(master_type, record_key, payload, label, jurisdiction=None):
    body = {"recordKey": record_key, "payload": payload}
    if jurisdiction:
        body["jurisdiction"] = jurisdiction
    st, sub = call("POST", f"/config/api/masters/{master_type}", body, actor=MASTER_MAKER)
    sub = must(st, sub, label + " submit")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=MASTER_CHECKER)
    out = must(st, ap, label + " approve")
    refresh_config()
    return out


def bind_asset(collateral_id, asset_id, actor=ANALYST):
    return call("POST", f"/origination/api/collateral-registry/collaterals/{collateral_id}/asset-id",
                {"registryAssetId": asset_id}, actor=actor)


def charge(holder, ranking, days_ago, amount=25_000_000, status="ACTIVE", charge_type="MORTGAGE"):
    d = (datetime.date.today() - datetime.timedelta(days=days_ago)).isoformat()
    return {"chargeId": f"CHG-{holder[:4]}-{ranking}-{days_ago}", "holder": holder,
            "chargeType": charge_type, "amount": amount, "currency": "INR", "chargeDate": d,
            "ranking": ranking, "status": status}


def registry_envelope(asset_id, key, charges, status="SEARCHED", vendor="cersai-sim",
                      asset_class="PROPERTY", version="1.0"):
    return {"source": "COLLATERAL_REGISTRY", "vendor": vendor, "idempotencyKey": key,
            "payloadVersion": version,
            "payload": {"registry": "Central Registry (e2e)", "jurisdiction": "IN-RBI",
                        "assetClass": asset_class, "assetId": asset_id,
                        "owner": "Borrower", "status": status, "searchDate": TODAY,
                        "charges": charges}}


def push_registry(env, actor=REGISTRY_OPS):
    return call("POST", "/origination/api/collateral-registry/ingest", env, actor=actor)


def searches_for(collateral_id):
    st, rows = call("GET",
                    f"/origination/api/collateral-registry/collaterals/{collateral_id}/searches")
    return rows if st == 200 and isinstance(rows, list) else []


def posture(reference):
    st, p = call("GET", f"/origination/api/collateral-registry/{reference}/charge-posture")
    return p if st == 200 and isinstance(p, dict) else None


def holding_posture(p, collateral_id):
    for h in (p or {}).get("holdingsDetail") or []:
        if h.get("collateralId") == collateral_id:
            return h
    return None


def b64(text):
    return base64.b64encode(text.encode()).decode()


def mail_envelope(message_id, key, subject, body, attachments=None, vendor="exchange-sim",
                  version="1.0", sender="valuer@panel.example"):
    return {"source": "INBOUND_MAIL", "vendor": vendor, "idempotencyKey": key,
            "payloadVersion": version,
            "payload": {"messageId": message_id, "from": sender,
                        "to": "collateral.inbox@helix.bank", "subject": subject, "body": body,
                        "receivedAt": datetime.datetime.now(datetime.timezone.utc)
                        .isoformat().replace("+00:00", "Z"),
                        "attachments": attachments or []}}


def push_mail(env, actor=MAIL_GATEWAY):
    return call("POST", "/origination/api/inbound-mail/ingest", env, actor=actor)


def mail_row(mail_id):
    st, rows = call("GET", "/origination/api/inbound-mail")
    if st != 200 or not isinstance(rows, list):
        return None
    return next((m for m in rows if m.get("id") == mail_id), None)


def mail_attachments(mail_id):
    st, rows = call("GET", f"/origination/api/inbound-mail/{mail_id}/attachments")
    return rows if st == 200 and isinstance(rows, list) else []


def documents(reference):
    st, rows = call("GET", f"/origination/api/applications/{reference}/documents")
    return rows if st == 200 and isinstance(rows, list) else []


def extractions(reference):
    st, rows = call("GET", f"/origination/api/collateral-intel/{reference}/extractions")
    return rows if st == 200 and isinstance(rows, list) else []


def revaluations(reference):
    st, rows = call("GET", f"/origination/api/collateral-intel/{reference}/revaluations")
    return rows if st == 200 and isinstance(rows, list) else []


def audit_for(subject_type, subject_id):
    st, rows = call("GET",
                    f"/origination/api/audit/subject?type={subject_type}&id={subject_id}")
    return rows if st == 200 and isinstance(rows, list) else []


def det_snapshot(reference):
    """The authoritative deterministic figures: rating + booked capital."""
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return None
    r = s.get("rating") or {}
    cap = s.get("capital") or {}
    return {"modelGrade": r.get("modelGrade"), "finalGrade": r.get("finalGrade"), "pd": r.get("pd"),
            "rwa": cap.get("rwa"), "capitalRequired": cap.get("capitalRequired"),
            "appliedRiskWeight": cap.get("appliedRiskWeight")}


# --- the two deals and their holdings -------------------------------------------------------
ref = rated_deal("A" + sfx)
ref2 = rated_deal("B" + sfx)
det0 = det_snapshot(ref)

ASSET_CLEAN = f"ASSET-{sfx}-CLEAN"
ASSET_PRIOR = f"ASSET-{sfx}-PRIOR"
ASSET_DOWN = f"ASSET-{sfx}-DOWN"
ASSET_ORPHAN = f"ASSET-{sfx}-ORPHAN"
ASSET_B = f"ASSET-{sfx}-B1"
ASSET_B_PRIMARY = f"ASSET-{sfx}-BPRIMARY"

h_clean = add_collateral(ref, "Industrial land — clean title", 50_000_000)
h_prior = add_collateral(ref, "Factory shed — suspected prior charge", 60_000_000)
h_down = add_collateral(ref, "Warehouse — registry outage", 40_000_000)
h_unbound = add_collateral(ref, "Office unit — never bound to a registry asset", 30_000_000)

g_bound = add_collateral(ref2, "Plot 7 — bound and searched", 55_000_000)
g_nonreg = add_collateral(ref2, "Cash margin equivalent — not charge-registrable", 20_000_000,
                          ctype=NON_REGISTRABLE_TYPE)

# The AUTHORED registrability branch. Keyed on this run's own collateral type, never on a shared
# key like "PROPERTY", and carrying only the flag under test.
author_master("COLLATERAL_MASTER", NON_REGISTRABLE_TYPE, {"chargeRegistrable": False},
              "non-registrable collateral type")

# --- a third deal: the registry ANSWERS and RANKINGS nobody tested ---------------------------
# Sections 10 and 11 need registry answers that sections 2-9 never send (a status outside the
# recognised vocabulary, and rankings published on one side only or on both at the same ordinal).
# They live on their own deal so the coverage arithmetic sections 6/7/18 assert on ref and ref2 is
# untouched by them.
ref3 = rated_deal("C" + sfx)
det3_0 = det_snapshot(ref3)
# Section 8b — an UNRULED prior-charge finding on an OLDER search must stay visible after a later
# search comes back clean. Its own deal, for the same reason ref3 has one: every other deal's
# coverage arithmetic is pinned exactly.
ref4 = rated_deal("D" + sfx)
ASSET_STALE = f"ASSET-{sfx}-STALE"
h_stale = add_collateral(ref4, "Godown — charge reported, then searched clean", 45_000_000)

H3 = {
    # blocker 1 — the completed-search ALLOW-list
    "unknown_empty": "an answer nobody recognises, no charges",
    "unknown_charged": "an answer nobody recognises, a third-party charge attached",
    "unknown_control": "the SAME charge list under a recognised SEARCHED answer",
    "norecord": "NO_RECORD — the registry looked and found nothing",
    "blank_empty": "no status and no charge — nothing was demonstrated",
    "blank_charged": "no status but charges came back — it did look",
    # blocker 2 — a published ranking is never discarded
    "theirs_only": "registry ranks the third party FIRST, the bank not at all",
    "pari": "registry publishes BOTH at ordinal 1",
    "ahead": "the bank at ordinal 1, a third party at ordinal 2",
    "ours_only": "registry ranks the BANK only; dates settle it",
    # the same hiding shape, swept out of the connector
    "lookalike": "a third party whose name merely CONTAINS the bank's alias",
    "unaffirmed": "the bank's own charge carries a status the registry does not affirm",
}
h3 = {}
asset3 = {}
for _k, _desc in H3.items():
    h3[_k] = add_collateral(ref3, "R3 %s — %s" % (_k, _desc), 50_000_000)
    asset3[_k] = ("ASSET-%s-%s" % (sfx, _k)).upper()
    must(*bind_asset(h3[_k]["id"], asset3[_k]), "bind " + _k)
_p3_pre = posture(ref3) or {}
g3_primary = next((h for h in (_p3_pre.get("holdingsDetail") or [])
                   if str(h.get("description") or "").startswith("Primary collateral")), None)

print(f"== fixtures: deals {ref} / {ref2} / {ref3}; holdings "
      f"{h_clean['id']}/{h_prior['id']}/{h_down['id']}/{h_unbound['id']} "
      f"+ {g_bound['id']}/{g_nonreg['id']} ==")

# ============================================================ 1. registry asset binding
print("\n== 1. Bind holdings to registry assets — a human act that writes no figure ==")
check("baseline deterministic figures captured (rating grade + booked capital present)",
      det0 is not None and det0.get("finalGrade") and det0.get("rwa") is not None, str(det0))
check("a fresh holding carries no registryAssetId",
      h_clean.get("registryAssetId") in (None, ""), str(h_clean.get("registryAssetId")))
check("a fresh holding has NO prior-charge ruling on it (null, not 'NONE')",
      h_clean.get("priorChargeStatus") is None, str(h_clean.get("priorChargeStatus")))

st, bound = bind_asset(h_clean["id"], ASSET_CLEAN.lower())
bound = must(st, bound, "bind clean asset")
check("registryAssetId normalised to upper case (matching is case-insensitive)",
      bound.get("registryAssetId") == ASSET_CLEAN, str(bound.get("registryAssetId")))
check("binding does NOT touch the market value (still 50,000,000)",
      abs(bound.get("marketValue", 0) - 50_000_000) < 1, str(bound.get("marketValue")))
check("binding does NOT rule on a prior charge",
      bound.get("priorChargeStatus") is None, str(bound.get("priorChargeStatus")))
must(*bind_asset(h_prior["id"], ASSET_PRIOR), "bind prior asset")
must(*bind_asset(h_down["id"], ASSET_DOWN), "bind down asset")
must(*bind_asset(g_bound["id"], ASSET_B), "bind B asset")
# The SECOND deal has its own primary Collateral too (the application POST materialises one from
# collateralType PROPERTY), and it is registrable and unsearched like any other holding. Section 7
# exists to prove FULLY_SEARCHED is reachable and distinguishable, so this fixture has to actually
# search EVERYTHING registrable on the deal — including that one. Leaving it out would have made
# section 7 assert full coverage on a deal that was 50% searched, which is the very claim the unit
# was built to make impossible.
_p2_pre = posture(ref2) or {}
g_primary = next((h for h in (_p2_pre.get("holdingsDetail") or [])
                  if str(h.get("description") or "").startswith("Primary collateral")), None)
if g_primary:
    must(*bind_asset(g_primary["collateralId"], ASSET_B_PRIMARY), "bind B primary asset")

aud = audit_for("Application", ref)
bind_events = [e for e in aud if e.get("eventType") == "COLLATERAL_REGISTRY_ASSET_BOUND"]
check("COLLATERAL_REGISTRY_ASSET_BOUND stamped HUMAN on the trail",
      len(bind_events) >= 1 and all(e.get("actorType") == "HUMAN" for e in bind_events),
      f"{len(bind_events)} events")
check("the binding event names the real human actor, not 'engine'",
      len(bind_events) >= 1 and all(e.get("actor") == ANALYST for e in bind_events),
      str([e.get("actor") for e in bind_events]))

st, nf = bind_asset(999_999_999, "WHATEVER")
check("binding an unknown holding -> 404", st == 404, f"HTTP {st} {nf}")
st, blank = bind_asset(h_clean["id"], "   ")
check("a blank registryAssetId -> 400", st == 400, f"HTTP {st} {blank}")

# ============================================================ 2. a CLEAN search is a real answer
print("\n== 2. A clean registry search — a positive answer, not an absent one ==")
st, res = push_registry(registry_envelope(ASSET_CLEAN, f"CHG-{sfx}-CLEAN",
                                          [charge("Helix Bank Ltd", 1, 30, 40_000_000,
                                                  charge_type="HYPOTHECATION")]))
res = must(st, res, "push clean search")
check("the clean search is accepted", res.get("accepted") is True, str(res))
check("the clean search raises no warnings", not res.get("warnings"), str(res.get("warnings")))
rows = searches_for(h_clean["id"])
check("exactly one search row on the clean holding", len(rows) == 1, str(len(rows)))
clean_row = rows[0] if rows else {}
check("registrySearchStatus SEARCHED", clean_row.get("registrySearchStatus") == "SEARCHED",
      str(clean_row.get("registrySearchStatus")))
check("the bank's own charge is recognised as ours (bankChargeFound)",
      clean_row.get("bankChargeFound") is True, str(clean_row))
check("NO prior charge reported on a clean asset",
      clean_row.get("priorChargeReported") is False, str(clean_row.get("priorChargeBasis")))
check("a clean search needs no human ruling (reviewStatus NOT_REQUIRED, not a PENDING queue row)",
      clean_row.get("reviewStatus") == "NOT_REQUIRED", str(clean_row.get("reviewStatus")))
check("the search row is advisory", clean_row.get("advisory") is True, str(clean_row.get("advisory")))
check("the row carries its delivery provenance (source system / vendor / vendor reference)",
      clean_row.get("sourceSystem") == "COLLATERAL_REGISTRY"
      and clean_row.get("sourceVendor") == "cersai-sim"
      and clean_row.get("sourceReference") == f"CHG-{sfx}-CLEAN", str(clean_row))
check("the live collateral is UNTOUCHED by the clean search (MV 50,000,000, no ruling)",
      abs((live_mv(ref, h_clean["id"]) or 0) - 50_000_000) < 1
      and (collateral_row(ref, h_clean["id"]) or {}).get("priorChargeStatus") is None,
      str(collateral_row(ref, h_clean["id"])))

# ============================================================ 3. a PRIOR CHARGE is surfaced, gated
print("\n== 3. A registry-reported prior charge — surfaced, gated, and NOT applied ==")
mv_prior_before = live_mv(ref, h_prior["id"])
hc_prior_before = (collateral_row(ref, h_prior["id"]) or {}).get("haircut")
st, res = push_registry(registry_envelope(ASSET_PRIOR, f"CHG-{sfx}-PRIOR", [
    charge("Rival Finance Co Ltd", 1, 400, 25_000_000),
    charge("Helix Bank Ltd", 2, 30, 40_000_000, charge_type="HYPOTHECATION")]))
res = must(st, res, "push prior-charge search")
check("the prior-charge search is accepted", res.get("accepted") is True, str(res))
prior_rows = searches_for(h_prior["id"])
check("exactly one search row on the prior-charge holding", len(prior_rows) == 1, str(len(prior_rows)))
prior_row = prior_rows[0] if prior_rows else {}
prior_search_id = prior_row.get("id")
check("priorChargeReported is TRUE — the credit-consequential field",
      prior_row.get("priorChargeReported") is True, str(prior_row))
check("the basis names the registry RANKING that put the bank second",
      # The WHOLE clause, not the two ordinals separately: asserting their mere presence cannot
      # tell this sentence from its transposition, which would tell a reviewer the bank ranks
      # AHEAD while every assertion still passed.
      "third-party charge at ordinal 1, the bank's at ordinal 2"
      in str(prior_row.get("priorChargeBasis")),
      str(prior_row.get("priorChargeBasis")))
check("the third-party holder, amount and ranking are captured",
      prior_row.get("priorChargeHolder") == "Rival Finance Co Ltd"
      and abs((prior_row.get("priorChargeAmount") or 0) - 25_000_000) < 1
      and prior_row.get("priorChargeRanking") == 1, str(prior_row))
check("the finding is PENDING a named human", prior_row.get("reviewStatus") == "PENDING",
      str(prior_row.get("reviewStatus")))
check("THE INVARIANT — the ingest did NOT re-rank the bank's security "
      "(collateral.priorChargeStatus still null)",
      (collateral_row(ref, h_prior["id"]) or {}).get("priorChargeStatus") is None,
      str(collateral_row(ref, h_prior["id"])))
check("the ingest wrote no figure — market value and haircut byte-identical",
      live_mv(ref, h_prior["id"]) == mv_prior_before
      and (collateral_row(ref, h_prior["id"]) or {}).get("haircut") == hc_prior_before,
      f"{mv_prior_before}/{hc_prior_before} -> {live_mv(ref, h_prior['id'])}")

aud = audit_for("Application", ref)
reported = [e for e in aud if e.get("eventType") == "COLLATERAL_PRIOR_CHARGE_REPORTED"]
check("COLLATERAL_PRIOR_CHARGE_REPORTED is on the DEAL's trail (a reviewer looks there)",
      len(reported) == 1, f"{len(reported)} events")
check("it is stamped SYSTEM/engine — the registry reported it, nobody decided it",
      len(reported) >= 1
      and all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in reported),
      str([(e.get("actorType"), e.get("actor")) for e in reported]))
check("no event on the registry path is stamped AI (nothing on it calls a model)",
      len([e for e in aud if e.get("eventType", "").startswith("COLLATERAL_REGISTRY")
           or e.get("eventType", "").startswith("COLLATERAL_PRIOR_CHARGE")]) >= 2
      and not [e for e in aud
               if (e.get("eventType", "").startswith("COLLATERAL_REGISTRY")
                   or e.get("eventType", "").startswith("COLLATERAL_PRIOR_CHARGE"))
               and e.get("actorType") == "AI"],
      str([(e.get("eventType"), e.get("actorType")) for e in aud]))
asset_aud = audit_for("RegistryAsset", ASSET_PRIOR)
searched_events = [e for e in asset_aud if e.get("eventType") == "COLLATERAL_REGISTRY_SEARCHED"]
check("COLLATERAL_REGISTRY_SEARCHED is filed under the registry asset, SYSTEM-stamped",
      len(searched_events) >= 1
      and all(e.get("actorType") == "SYSTEM" for e in searched_events),
      f"{len(searched_events)} events")

# ============================================================ 4. idempotency
print("\n== 4. Idempotent replay — the same delivery is never applied twice ==")
st, dup = push_registry(registry_envelope(ASSET_PRIOR, f"CHG-{sfx}-PRIOR", [
    charge("Rival Finance Co Ltd", 1, 400, 25_000_000),
    charge("Helix Bank Ltd", 2, 30, 40_000_000, charge_type="HYPOTHECATION")]))
dup = must(st, dup, "replay prior-charge search")
check("the replay is recognised as a duplicate", dup.get("duplicate") is True, str(dup))
check("the replay created NO second search row", len(searches_for(h_prior["id"])) == 1,
      str(len(searches_for(h_prior["id"]))))

st, orphan = push_registry(registry_envelope(ASSET_ORPHAN, f"CHG-{sfx}-ORPHAN",
                                             [charge("Somebody Else", 1, 10)]))
orphan = must(st, orphan, "push unbound asset")
check("a search for an UNBOUND asset is accepted (recorded, not dropped)",
      orphan.get("accepted") is True, str(orphan))
check("a warning names the unbound asset — surfaced, never silent",
      len(orphan.get("warnings") or []) >= 1
      and any(ASSET_ORPHAN in w for w in (orphan.get("warnings") or [])),
      str(orphan.get("warnings")))

# ============================================================ 5. an outage is not an all-clear
print("\n== 5. REGISTRY_UNAVAILABLE — an attempt is not a search, and never an all-clear ==")
# The outage carries a STALE third-party charge rather than an empty list, deliberately: with no
# charges at all the finding is already false before the status is read, so "no finding in EITHER
# direction" would pass whether or not the outage suppressed anything. These charges WOULD be a
# PRIOR CHARGE on a SEARCHED answer (a third-party ordinal 1 and no bank charge — the same shape
# section 10's control pushes), so the assertion below passes only because the outage suppressed it.
st, down = push_registry(registry_envelope(
    ASSET_DOWN, f"CHG-{sfx}-DOWN", [charge("Rival Finance Co Ltd", 1, 400, 25_000_000)],
    status="REGISTRY_UNAVAILABLE"))
down = must(st, down, "push registry outage")
check("the outage answer is recorded", down.get("accepted") is True, str(down))
check("a warning says the asset counts as NOT searched rather than searched clean",
      any("NOT searched" in w for w in (down.get("warnings") or [])), str(down.get("warnings")))
down_rows = searches_for(h_down["id"])
down_row = down_rows[0] if down_rows else {}
check("no finding is drawn from an outage in EITHER direction, although the charges it carried "
      "would be a PRIOR CHARGE on a real search (priorChargeReported false AND bankChargeFound "
      "false)",
      down_row.get("priorChargeReported") is False and down_row.get("bankChargeFound") is False
      and (down_row.get("chargesReported") or 0) >= 1,
      str(down_row))
check("the basis says this asset was NOT searched",
      "NOT searched" in str(down_row.get("priorChargeBasis")),
      str(down_row.get("priorChargeBasis")))
check("an outage needs no ruling (NOT_REQUIRED) — there is nothing to rule on",
      down_row.get("reviewStatus") == "NOT_REQUIRED", str(down_row.get("reviewStatus")))

# ============================================================ 6. COVERAGE, not presence
print("\n== 6. Charge posture reports COVERAGE, not presence ==")
p = posture(ref)
check("the posture is served", p is not None, str(p))
# THE DEAL'S OWN PRIMARY COLLATERAL COUNTS, and that is the point rather than an inconvenience.
# Creating the application with collateralType PROPERTY materialises a primary Collateral, which is
# a charge-registrable PROPERTY holding like any other and has never been searched. A posture that
# silently omitted it would be the exact defect this unit exists to close — reporting a deal as
# better-covered than it is — so the expectations below COUNT it, and this assertion pins its
# presence by name so a later reader does not "correct" the arithmetic back.
primary = next((h for h in ((p or {}).get("holdingsDetail") or [])
                if str(h.get("description") or "").startswith("Primary collateral")), None)
check("the deal's OWN primary collateral is in the posture, unsearched and registrable",
      primary is not None and primary.get("registrable") is True
      and primary.get("searched") is False,
      str(primary))
PRIMARY = 1 if primary else 0
FIXTURE_HOLDINGS = 4          # h_clean, h_prior, h_unbound, h_down
SEARCHED = 2                  # h_clean + h_prior; h_down's outage is not a search
expected_total = FIXTURE_HOLDINGS + PRIMARY
expected_unsearched = expected_total - SEARCHED
check(f"the holdings count is PUBLISHED ({expected_total} holdings on this deal)",
      (p or {}).get("holdings") == expected_total, str((p or {}).get("holdings")))
check(f"registrable holdings counted ({expected_total} — PROPERTY, registrability assumed)",
      (p or {}).get("registrableHoldings") == expected_total,
      str((p or {}).get("registrableHoldings")))
check(f"searchedHoldings is a COUNT of holdings really searched ({SEARCHED} of {expected_total}), "
      "not a deal-level boolean",
      (p or {}).get("searchedHoldings") == SEARCHED, str((p or {}).get("searchedHoldings")))
check(f"unsearchedHoldings == {expected_unsearched}",
      (p or {}).get("unsearchedHoldings") == expected_unsearched,
      str((p or {}).get("unsearchedHoldings")))
check(f"searchCoverage == {SEARCHED}/{expected_total}",
      abs(((p or {}).get("searchCoverage") or 0) - SEARCHED / expected_total) < 1e-6,
      str((p or {}).get("searchCoverage")))
check("searchStatus is PARTIALLY_SEARCHED — distinguishable from a fully searched clean deal",
      (p or {}).get("searchStatus") == "PARTIALLY_SEARCHED", str((p or {}).get("searchStatus")))
unsearched_ids = set((p or {}).get("unsearchedHoldingIds") or [])
check("the unsearched holdings are NAMED, not just counted "
      "(the never-bound one AND the registry-outage one)",
      unsearched_ids == {h_unbound["id"], h_down["id"]}
      | ({primary["collateralId"]} if primary else set()),
      str(sorted(unsearched_ids)))
check("a REGISTRY_UNAVAILABLE holding is reported unsearched although it HAS a search row",
      (holding_posture(p, h_down["id"]) or {}).get("searched") is False
      and (holding_posture(p, h_down["id"]) or {}).get("registrySearchStatus")
      == "REGISTRY_UNAVAILABLE",
      str(holding_posture(p, h_down["id"])))
check("the clean holding is per-holding searched with a search count",
      (holding_posture(p, h_clean["id"]) or {}).get("searched") is True
      and (holding_posture(p, h_clean["id"]) or {}).get("searchCount") == 1,
      str(holding_posture(p, h_clean["id"])))
check("the prior-charge finding is counted and still PENDING",
      (p or {}).get("priorChargeHoldings") == 1 and (p or {}).get("pendingReviewFindings") == 1
      and (p or {}).get("confirmedPriorCharges") == 0, str(p))

# THE verifier finding, directly: the coverage caveat must survive a NON-EMPTY finding list.
caveats = (p or {}).get("caveats") or []
check("caveats are NON-EMPTY while findings also exist "
      "(the caveat is driven by the coverage gap, not by an empty finding list)",
      len(caveats) >= 1 and (p or {}).get("priorChargeHoldings") == 1, str(caveats))
coverage_caveats = [c for c in caveats if "have NOT been searched" in c]
check("a caveat states exactly how much of the deal was NOT searched",
      len(coverage_caveats) == 1
      and f"{expected_unsearched} of {expected_total}" in coverage_caveats[0], str(caveats))
check("the coverage caveat names the unsearched holdings",
      len(coverage_caveats) == 1 and f"#{h_unbound['id']}" in coverage_caveats[0]
      and f"#{h_down['id']}" in coverage_caveats[0], str(coverage_caveats))
check("a caveat says an ASSET_NOT_FOUND / REGISTRY_UNAVAILABLE answer is counted as unsearched",
      len([c for c in caveats if "REGISTRY_UNAVAILABLE" in c]) >= 1, str(caveats))
check("a caveat names the holding that cannot be searched at all (no registryAssetId bound)",
      len([c for c in caveats if f"#{h_unbound['id']}" in c and "registryAssetId" in c]) == 1,
      str(caveats))
check("a caveat says the pending finding has NOT re-ranked the bank's security",
      len([c for c in caveats if "PENDING" in c and "NOT been re-ranked" in c]) == 1, str(caveats))

# ============================================================ 7. the OTHER branch of the caveat
print("\n== 7. A fully searched deal — the caveat is conditional, not unconditional ==")
st, res = push_registry(registry_envelope(ASSET_B, f"CHG-{sfx}-B1",
                                          [charge("Helix Bank Ltd", 1, 20, 55_000_000,
                                                  charge_type="MORTGAGE")]))
must(st, res, "push B1 search")
if g_primary:
    must(*push_registry(registry_envelope(ASSET_B_PRIMARY, f"CHG-{sfx}-BPRIM",
                                          [charge("Helix Bank Ltd", 1, 20, 40_000_000,
                                                  charge_type="MORTGAGE")])),
         "push B primary search")
p2 = posture(ref2)
check("the non-registrable holding is excluded from the denominator",
      (p2 or {}).get("holdings") == (3 if g_primary else 2)
      and (p2 or {}).get("registrableHoldings") == (2 if g_primary else 1), str(p2))
check("its registrability came from the AUTHORED master, not an assumption",
      (holding_posture(p2, g_nonreg["id"]) or {}).get("registrable") is False
      and (holding_posture(p2, g_nonreg["id"]) or {}).get("registrableBasis")
      == "COLLATERAL_MASTER.chargeRegistrable", str(holding_posture(p2, g_nonreg["id"])))
check("the PROPERTY holding reports its registrability as ASSUMED (no flag authored for it)",
      (holding_posture(p2, g_bound["id"]) or {}).get("registrableBasis") == "ASSUMED_REGISTRABLE",
      str(holding_posture(p2, g_bound["id"])))
check("searchStatus is FULLY_SEARCHED at coverage 1.0",
      (p2 or {}).get("searchStatus") == "FULLY_SEARCHED"
      and abs(((p2 or {}).get("searchCoverage") or 0) - 1.0) < 1e-6, str(p2))
check("NO coverage caveat on a fully searched deal — the caveat tracks the gap, "
      "it is not emitted unconditionally",
      len([c for c in ((p2 or {}).get("caveats") or []) if "have NOT been searched" in c]) == 0,
      str((p2 or {}).get("caveats")))
check("the ASSUMED-registrability caveat IS present and names the type",
      len([c for c in ((p2 or {}).get("caveats") or [])
           if "ASSUMED" in c and "PROPERTY" in c]) == 1, str((p2 or {}).get("caveats")))

# ============================================================ 8. the human gate on the finding
print("\n== 8. The human gate — the sole writer of the bank's charge ranking, SoD-guarded ==")
# A human gate never makes up its person: with no X-Actor the review used to run as 'credit.officer' and the mail
# accept as 'analyst.user', so the trail named a person who never acted and SoD could not see the real caller.
st, noact = call("POST", f"/origination/api/collateral-registry/searches/{prior_search_id}/review",
                 {"acknowledge": True, "ourRanking": 2, "note": "no actor"}, actor="")
check("a finding review with no X-Actor is 400 (no default 'credit.officer' stands in) and the finding stays PENDING",
      st == 400 and (searches_for(h_prior["id"])[0] if searches_for(h_prior["id"]) else {}).get("reviewStatus")
      == "PENDING", f"HTTP {st} {noact}")
st, noact = call("POST", "/origination/api/inbound-mail/999999999/accept", {}, actor="")
check("an inbound-mail accept with no X-Actor is 400 (no default 'analyst.user'), before any mail is read",
      st == 400 and "X-Actor" in str(noact), f"HTTP {st} {noact}")
st, noact = call("POST", "/origination/api/inbound-mail/999999999/reject", {"note": "x"}, actor="")
check("...and so is a reject (400)", st == 400, f"HTTP {st} {noact}")
st, sod = call("POST", f"/origination/api/collateral-registry/searches/{prior_search_id}/review",
               {"acknowledge": True, "ourRanking": 2, "note": "self-review attempt"},
               actor=REGISTRY_OPS)
check("SoD: the actor who INGESTED the search cannot rule on its finding -> 403 "
      "(forbiddenAutonomy, not a generic 400)", st == 403, f"HTTP {st} {sod}")
check("the self-review attempt left the finding PENDING",
      (searches_for(h_prior["id"])[0] if searches_for(h_prior["id"]) else {}).get("reviewStatus")
      == "PENDING", str(searches_for(h_prior["id"])))

st, clean_gate = call("POST",
                      f"/origination/api/collateral-registry/searches/{clean_row.get('id')}/review",
                      {"acknowledge": True}, actor=CREDIT_OFFICER)
check("ruling on a CLEAN search -> 409 (there is no finding to rule on)", st == 409,
      f"HTTP {st} {clean_gate}")

mv_before_gate = live_mv(ref, h_prior["id"])
st, ruled = call("POST", f"/origination/api/collateral-registry/searches/{prior_search_id}/review",
                 {"acknowledge": True, "ourRanking": 2,
                  "note": "confirmed against the registry extract"}, actor=CREDIT_OFFICER)
ruled = must(st, ruled, "acknowledge the finding")
check("a DIFFERENT named human may rule — the finding is ACKNOWLEDGED",
      ruled.get("reviewStatus") == "ACKNOWLEDGED" and ruled.get("reviewedBy") == CREDIT_OFFICER,
      str(ruled))
after = collateral_row(ref, h_prior["id"]) or {}
check("the human gate is the SOLE writer of priorChargeStatus (now CONFIRMED)",
      after.get("priorChargeStatus") == "CONFIRMED", str(after))
check("the bank's resulting charge ranking is recorded as the human determined it",
      after.get("chargeRanking") == 2, str(after.get("chargeRanking")))
check("the ruling traces back to the search it was made against",
      after.get("priorChargeSearchId") == prior_search_id, str(after.get("priorChargeSearchId")))
check("the ruling moved the RANKING and nothing else — market value byte-identical",
      live_mv(ref, h_prior["id"]) == mv_before_gate,
      f"{mv_before_gate} -> {live_mv(ref, h_prior['id'])}")
check("the ruling did not touch the haircut either",
      after.get("haircut") == hc_prior_before, str(after.get("haircut")))
aud = audit_for("Application", ref)
confirmed_events = [e for e in aud if e.get("eventType") == "COLLATERAL_PRIOR_CHARGE_CONFIRMED"]
check("COLLATERAL_PRIOR_CHARGE_CONFIRMED stamped HUMAN under the ruling human's own name",
      len(confirmed_events) == 1
      and all(e.get("actorType") == "HUMAN" and e.get("actor") == CREDIT_OFFICER
              for e in confirmed_events),
      str([(e.get("actorType"), e.get("actor")) for e in confirmed_events]))
st, again = call("POST", f"/origination/api/collateral-registry/searches/{prior_search_id}/review",
                 {"acknowledge": False}, actor=f"other.{sfx}")
check("re-ruling an already-ruled finding -> 409", st == 409, f"HTTP {st} {again}")

p = posture(ref)
check("the posture now reports the confirmed prior charge and no pending finding",
      (p or {}).get("confirmedPriorCharges") == 1 and (p or {}).get("pendingReviewFindings") == 0,
      str(p))
check("the coverage caveat is UNCHANGED by the ruling — ruling a finding is not searching a holding",
      len([c for c in ((p or {}).get("caveats") or [])
           if f"{expected_unsearched} of {expected_total}" in c]) == 1,
      str((p or {}).get("caveats")))

# ============ 8b. a later search does not rule on an earlier finding — only a human does
print("\n== 8b. An UNRULED prior-charge finding survives a later clean search ==")
must(*bind_asset(h_stale["id"], ASSET_STALE), "bind the stale-finding asset")
st, r1 = push_registry(registry_envelope(ASSET_STALE, f"CHG-{sfx}-STALE-1", [
    charge("Rival Finance Co Ltd", 1, 400, 25_000_000),
    charge("Helix Bank Ltd", 2, 30, 40_000_000, charge_type="HYPOTHECATION")]))
must(st, r1, "push the search that reports a prior charge")
p4a = posture(ref4) or {}
check("the first search raises ONE pending prior-charge finding (non-vacuity for the check below)",
      p4a.get("pendingReviewFindings") == 1, str(p4a.get("pendingReviewFindings")))
# A LATER search comes back clean — only the bank's own charge, now ranking first.
st, r2 = push_registry(registry_envelope(ASSET_STALE, f"CHG-{sfx}-STALE-2", [
    charge("Helix Bank Ltd", 1, 5, 40_000_000, charge_type="HYPOTHECATION")]))
must(st, r2, "push a later, clean search")
p4b = posture(ref4) or {}
# THE ASSERTION. Pre-fix posture read only the LATEST search, so this dropped to 0 while the first
# finding still sat unruled in the review queue: the deal read clean on the strength of a timestamp.
check("the earlier finding is STILL counted pending — a later search does not rule on it",
      p4b.get("pendingReviewFindings") == 1, str(p4b.get("pendingReviewFindings")))
check("...and a caveat NAMES the holding whose older finding is unruled",
      any(f"#{h_stale['id']}" in c and "OLDER search" in c for c in (p4b.get("caveats") or [])),
      str(p4b.get("caveats")))
# BOTH DIRECTIONS: once a named human rules on it, it is no longer pending — the gate is a ruling,
# not a permanent alarm.
stale_rows = [r for r in (searches_for(h_stale["id"]) or [])
              if r.get("priorChargeReported") and r.get("reviewStatus") == "PENDING"]
if stale_rows:
    st, ruled = call("POST", f"/origination/api/collateral-registry/searches/{stale_rows[0]['id']}/review",
                     {"acknowledge": False, "note": "charge satisfied; release on file"},
                     actor=CREDIT_OFFICER)
    p4c = posture(ref4) or {}
    check("after a named human rules on it, the finding is no longer pending",
          st == 200 and p4c.get("pendingReviewFindings") == 0,
          f"HTTP {st} pending={p4c.get('pendingReviewFindings')} {str(ruled)[:160]}")

# ============================================================ 9. PULL (simulated by default)
print("\n== 8c. Four inputs that used to read a possible prior charge as CLEAN ==")
ref5 = rated_deal("E" + sfx)
H5 = {"tie": "same-day registration, neither side ranked",
      "later": "CONTROL: third party registered strictly LATER, neither side ranked",
      "agg": "a dated junior third-party charge beside an undated, unranked one",
      "nulls": "no status, and a charge list holding only null",
      "zero": "a third-party ordinal published as 0",
      "nolist": "SEARCHED, with the charges field absent",
      "emptylist": "CONTROL: SEARCHED with an EMPTY charge list"}
h5, asset5 = {}, {}
for k, desc in H5.items():
    h5[k] = add_collateral(ref5, desc, 30_000_000)
    asset5[k] = f"ASSET-{sfx}-E-{k.upper()}"
    must(*bind_asset(h5[k]["id"], asset5[k]), f"bind {k}")


def row5(k):
    return (searches_for(h5[k]["id"]) or [{}])[0]


BANK = "Helix Bank Ltd"
must(*push_registry(registry_envelope(asset5["tie"], f"CHG-{sfx}-E-TIE", [
    charge("Consortium Lender Ltd", None, 30), charge(BANK, None, 30, charge_type="HYPOTHECATION")])),
     "push a same-day pair")
r = row5("tie")
check("a SAME-DAY third-party charge (neither ranked) is a finding, not a clean answer",
      r.get("priorChargeReported") is True and r.get("reviewStatus") == "PENDING"
      and "SAME day" in str(r.get("priorChargeBasis")), str(r))
must(*push_registry(registry_envelope(asset5["later"], f"CHG-{sfx}-E-LATER", [
    charge("Consortium Lender Ltd", None, 10), charge(BANK, None, 30, charge_type="HYPOTHECATION")])),
     "push a strictly-later third party")
r = row5("later")
check("BOTH DIRECTIONS: a third-party charge registered strictly LATER still reads clean",
      r.get("priorChargeReported") is False and r.get("reviewStatus") == "NOT_REQUIRED", str(r))

undated = {"chargeId": f"CHG-UNDATED-{sfx}", "holder": "Undated Creditor Ltd", "chargeType": "MORTGAGE",
           "amount": 10_000_000, "currency": "INR", "chargeDate": None, "ranking": None,
           "status": "ACTIVE"}
must(*push_registry(registry_envelope(asset5["agg"], f"CHG-{sfx}-E-AGG", [
    charge("Junior Lender Ltd", None, 10), undated, charge(BANK, None, 30, charge_type="HYPOTHECATION")])),
     "push a junior charge beside an undated one")
r = row5("agg")
check("a harmless junior charge no longer HIDES an undated, unranked one: the undated charge is the"
      " finding (each third-party charge is judged on its own evidence)",
      r.get("priorChargeReported") is True and r.get("reviewStatus") == "PENDING"
      and r.get("priorChargeHolder") == "Undated Creditor Ltd", str(r))

must(*push_registry(registry_envelope(asset5["nulls"], f"CHG-{sfx}-E-NULLS", [None], status=None)),
     "push a statusless answer whose charge list holds only null")
r = row5("nulls")
check("a statusless answer with only NULL charges is NOT derived as SEARCHED",
      r.get("registrySearchStatus") == "NO_STATUS_REPORTED" and r.get("priorChargeReported") is not True,
      str(r))
check("...and the holding counts as UNSEARCHED in the deal's coverage",
      (holding_posture(posture(ref5), h5["nulls"]["id"]) or {}).get("searched") is False,
      str(holding_posture(posture(ref5), h5["nulls"]["id"])))

env_nolist = registry_envelope(asset5["nolist"], f"CHG-{sfx}-E-NOLIST", [])
del env_nolist["payload"]["charges"]          # the FIELD absent — e.g. a vendor renamed it
must(*push_registry(env_nolist), "push SEARCHED with no charges field at all")
r = row5("nolist")
check("SEARCHED with the charges FIELD absent is not a clean search (it demonstrated nothing)",
      r.get("registrySearchStatus") == "SEARCHED_WITHOUT_CHARGE_LIST"
      and r.get("priorChargeReported") is not True
      and "NOT searched" in str(r.get("priorChargeBasis")), str(r))
check("...and the holding counts as UNSEARCHED in the deal's coverage",
      (holding_posture(posture(ref5), h5["nolist"]["id"]) or {}).get("searched") is False,
      str(holding_posture(posture(ref5), h5["nolist"]["id"])))
must(*push_registry(registry_envelope(asset5["emptylist"], f"CHG-{sfx}-E-EMPTY", [])),
     "push SEARCHED with an empty charge list")
r = row5("emptylist")
check("BOTH DIRECTIONS: SEARCHED with an EMPTY list (field present) is still a real, clean search",
      r.get("registrySearchStatus") == "SEARCHED" and r.get("priorChargeReported") is False
      and (holding_posture(posture(ref5), h5["emptylist"]["id"]) or {}).get("searched") is True, str(r))

must(*push_registry(registry_envelope(asset5["zero"], f"CHG-{sfx}-E-ZERO", [
    charge("Rival Finance Co Ltd", 0, 10), charge(BANK, None, 400, charge_type="HYPOTHECATION")])),
     "push a third-party ordinal of 0")
r = row5("zero")
check("a published third-party ordinal of 0 is kept and surfaces as not comparable (it used to be"
      " discarded and the dates answered CLEAN)",
      r.get("priorChargeReported") is True and r.get("reviewStatus") == "PENDING"
      and r.get("priorChargeRanking") == 0 and "cannot order" in str(r.get("priorChargeBasis")), str(r))
check("...and its basis never claims 'no registry ranking published'",
      "no registry ranking published" not in str(r.get("priorChargeBasis")), str(r.get("priorChargeBasis")))


print("\n== 9. PULL — simulated by default, live is config not code ==")
st, mode = call("GET", "/origination/api/collateral-registry/mode")
mode = must(st, mode, "registry mode")
check("the registry PULL source runs SIMULATED by default (no egress)",
      mode.get("mode") == "SIMULATED" and mode.get("deterministic") is True, str(mode))
check("the bank's own charge-holder aliases are config, not a literal",
      isinstance(mode.get("ourChargeHolderAliases"), list)
      and len(mode.get("ourChargeHolderAliases") or []) >= 1, str(mode))
st, nosearch = call("POST",
                    f"/origination/api/collateral-registry/collaterals/{h_unbound['id']}/search",
                    actor=REGISTRY_OPS)
check("searching an UNBOUND holding -> 400 naming the missing registryAssetId", st == 400,
      f"HTTP {st} {nosearch}")
check("the refusal explains that a guessed identifier would search the wrong asset",
      "guessed" in json.dumps(nosearch or {}), str(nosearch))
st, pulled = call("POST",
                  f"/origination/api/collateral-registry/collaterals/{g_bound['id']}/search",
                  actor=f"registry.pull.{sfx}")
pulled = must(st, pulled, "pull a simulated search")
check("the simulated PULL is accepted", pulled.get("accepted") is True, str(pulled))
pull_rows = [r for r in searches_for(g_bound["id"]) if r.get("sourceVendor")
             == "simulated-charge-registry"]
check("the simulated answer lands as a real search row with the bank's own charge recognised",
      len(pull_rows) == 1 and pull_rows[0].get("registrySearchStatus") == "SEARCHED"
      and pull_rows[0].get("chargesReported") >= 1
      and pull_rows[0].get("bankChargeFound") is True, str(pull_rows))

# ============================================================ 10. the completed-search ALLOW-list
print("\n== 10. A registry answer nobody recognises is an ATTEMPT, never a clean search ==")
UNKNOWN_STATUS = "PENDING_MANUAL_REVIEW"
THIRD_PARTY_ONLY = [charge("Rival Finance Co Ltd", 1, 400, 25_000_000)]

st, unk = push_registry(registry_envelope(asset3["unknown_empty"], f"CHG-{sfx}-UNK0", [],
                                          status=UNKNOWN_STATUS))
unk = must(st, unk, "push unrecognised status, no charges")
check("an unrecognised registry status is accepted and WARNED on, naming the status",
      unk.get("accepted") is True
      and len([w for w in (unk.get("warnings") or [])
               if UNKNOWN_STATUS in w and "unrecognised registry status" in w]) == 1,
      str(unk.get("warnings")))
check("the warning says the answer is counted as an ATTEMPT, not as a completed search",
      len([w for w in (unk.get("warnings") or []) if "not as a completed search" in w]) == 1,
      str(unk.get("warnings")))
unk_row = (searches_for(h3["unknown_empty"]["id"]) or [{}])[0]
check("an unrecognised answer with NO charges draws no finding in either direction",
      unk_row.get("priorChargeReported") is False and unk_row.get("bankChargeFound") is False,
      str(unk_row))
# THE BLOCKER, stated as the thing that must NOT be said. With the completed-search test written as
# a deny-list of two failure spellings, this row's basis read "no active charge is registered
# against this asset" — a clean, completed search on an answer nobody looked behind.
check("the basis does NOT claim the asset is clear — the false all-clear sentence is absent",
      "no active charge is registered" not in str(unk_row.get("priorChargeBasis")),
      str(unk_row.get("priorChargeBasis")))
check("the basis names the unrecognised answer and says the asset was NOT searched",
      UNKNOWN_STATUS in str(unk_row.get("priorChargeBasis"))
      and "NOT searched" in str(unk_row.get("priorChargeBasis")),
      str(unk_row.get("priorChargeBasis")))
check("an unrecognised answer needs no ruling (NOT_REQUIRED) — there is nothing to rule on",
      unk_row.get("reviewStatus") == "NOT_REQUIRED", str(unk_row.get("reviewStatus")))

# The masking is NON-VACUOUS only against charges that WOULD have produced a finding: the identical
# charge list is pushed twice, once under the unrecognised status and once under SEARCHED.
must(*push_registry(registry_envelope(asset3["unknown_charged"], f"CHG-{sfx}-UNK1",
                                      THIRD_PARTY_ONLY, status=UNKNOWN_STATUS)),
     "push unrecognised status with a third-party charge")
must(*push_registry(registry_envelope(asset3["unknown_control"], f"CHG-{sfx}-UNK2",
                                      THIRD_PARTY_ONLY, status="SEARCHED")),
     "push the control — same charges, recognised answer")
unk_charged = (searches_for(h3["unknown_charged"]["id"]) or [{}])[0]
control = (searches_for(h3["unknown_control"]["id"]) or [{}])[0]
check("NEGATIVE CONTROL — the identical charge list under a recognised SEARCHED answer DOES "
      "raise the finding (so the suppression above is the status, not an empty charge list)",
      control.get("priorChargeReported") is True and control.get("reviewStatus") == "PENDING",
      str(control))
check("the same charges under an unrecognised answer raise NO finding and NO pending row",
      unk_charged.get("priorChargeReported") is False
      and unk_charged.get("reviewStatus") == "NOT_REQUIRED", str(unk_charged))

# The OTHER direction: NO_RECORD is a real, completed, clean search and must still read as one.
must(*push_registry(registry_envelope(asset3["norecord"], f"CHG-{sfx}-NOREC", [],
                                      status="NO_RECORD")), "push NO_RECORD")
norec = (searches_for(h3["norecord"]["id"]) or [{}])[0]
check("BOTH DIRECTIONS — NO_RECORD still reads as a completed, clean search",
      norec.get("priorChargeReported") is False
      and norec.get("priorChargeBasis") == "no active charge is registered against this asset"
      and norec.get("reviewStatus") == "NOT_REQUIRED", str(norec))

# The same shape a third time, reached from the other side: a payload carrying NEITHER a status NOR
# a charge used to be DERIVED as NO_RECORD — a completed clean search — and so cleared the asset and
# counted towards its coverage on the strength of two absent fields.
st, blank = push_registry(registry_envelope(asset3["blank_empty"], f"CHG-{sfx}-BLANK0", [],
                                            status=None))
blank = must(st, blank, "push a statusless, chargeless answer")
check("a statusless, chargeless answer warns that it is unknown whether the registry looked",
      len([w for w in (blank.get("warnings") or [])
           if "no search status AND no charge" in w and "NOT searched" in w]) == 1,
      str(blank.get("warnings")))
blank_row = (searches_for(h3["blank_empty"]["id"]) or [{}])[0]
check("it is recorded as NO_STATUS_REPORTED, not as the clean NO_RECORD answer",
      blank_row.get("registrySearchStatus") == "NO_STATUS_REPORTED",
      str(blank_row.get("registrySearchStatus")))
check("and it draws no finding and no all-clear: the basis says the asset was NOT searched",
      blank_row.get("priorChargeReported") is False
      and blank_row.get("bankChargeFound") is False
      and "NOT searched" in str(blank_row.get("priorChargeBasis"))
      and "no active charge is registered" not in str(blank_row.get("priorChargeBasis")),
      str(blank_row))

# BOTH DIRECTIONS — a missing status WITH charges still derives SEARCHED: a registry that returned
# charges demonstrably looked, so the derivation itself is not what was wrong.
must(*push_registry(registry_envelope(asset3["blank_charged"], f"CHG-{sfx}-BLANK1",
                                      THIRD_PARTY_ONLY, status=None)),
     "push a statusless answer that carries charges")
blank_charged = (searches_for(h3["blank_charged"]["id"]) or [{}])[0]
check("BOTH DIRECTIONS — a missing status WITH charges is still derived as SEARCHED and the "
      "finding is computed normally",
      blank_charged.get("registrySearchStatus") == "SEARCHED"
      and blank_charged.get("priorChargeReported") is True
      and blank_charged.get("reviewStatus") == "PENDING", str(blank_charged))

p3 = posture(ref3)
check("an unrecognised answer is counted as UNSEARCHED in the deal's coverage",
      (holding_posture(p3, h3["unknown_empty"]["id"]) or {}).get("searched") is False
      and (holding_posture(p3, h3["unknown_charged"]["id"]) or {}).get("searched") is False,
      str([holding_posture(p3, h3["unknown_empty"]["id"]),
           holding_posture(p3, h3["unknown_charged"]["id"])]))
check("BOTH DIRECTIONS — the NO_RECORD holding IS counted as searched",
      (holding_posture(p3, h3["norecord"]["id"]) or {}).get("searched") is True
      and (holding_posture(p3, h3["norecord"]["id"]) or {}).get("searchCount") == 1,
      str(holding_posture(p3, h3["norecord"]["id"])))
# Coverage so far: only this section's recognised answers count. UNSEARCHED3 / SEARCHED3 are the
# END state (section 11 answers the rest) and are asserted there.
NOT_A_SEARCH3 = ("unknown_empty", "unknown_charged", "blank_empty")
PRIMARY3 = {g3_primary["collateralId"]} if g3_primary else set()
UNSEARCHED3 = {h3[k]["id"] for k in NOT_A_SEARCH3} | PRIMARY3
SEARCHED3 = {h3[k]["id"] for k in H3 if k not in NOT_A_SEARCH3}
answered_now = {h3["unknown_control"]["id"], h3["norecord"]["id"], h3["blank_charged"]["id"]}
check("the answers that demonstrated nothing are NAMED among the unsearched holdings, and the "
      "holdings whose answer the registry really gave are not",
      {h3[k]["id"] for k in NOT_A_SEARCH3}
      <= set((p3 or {}).get("unsearchedHoldingIds") or [])
      and not (answered_now & set((p3 or {}).get("unsearchedHoldingIds") or [])),
      str(sorted((p3 or {}).get("unsearchedHoldingIds") or [])))
check(f"the coverage arithmetic counts only the recognised answers so far "
      f"({len(answered_now)} of {len(SEARCHED3) + len(UNSEARCHED3)} registrable)",
      (p3 or {}).get("searchedHoldings") == len(answered_now)
      and (p3 or {}).get("registrableHoldings") == len(SEARCHED3) + len(UNSEARCHED3)
      and (p3 or {}).get("searchStatus") == "PARTIALLY_SEARCHED", str(p3))
attempt_caveats = [c for c in ((p3 or {}).get("caveats") or [])
                   if "no completed-search answer on file" in c]
check("a caveat NAMES the answers that are not searches rather than only the two failure "
      "spellings (an attempt is not a search)",
      len(attempt_caveats) == 1 and UNKNOWN_STATUS in attempt_caveats[0]
      and "NO_STATUS_REPORTED" in attempt_caveats[0], str(attempt_caveats))

# ============================================================ 11. a published ranking is never discarded
print("\n== 11. A registry-published ranking is never silently discarded ==")
# theirs ranked FIRST, the bank not ranked at all — and the bank's charge is the OLDER one, so the
# date fallback (which is what used to decide this) answered CLEAN: no finding, no PENDING row, no
# human gate, on a charge the registry itself says ranks first.
must(*push_registry(registry_envelope(asset3["theirs_only"], f"CHG-{sfx}-T1", [
    charge("Rival Finance Co Ltd", 1, 10, 25_000_000),
    charge("Helix Bank Ltd", None, 400, 40_000_000, charge_type="HYPOTHECATION")])),
     "push one-sided ranking (third party only)")
t_row = (searches_for(h3["theirs_only"]["id"]) or [{}])[0]
check("a third-party ordinal with NO comparable bank ordinal is SURFACED as a finding",
      t_row.get("priorChargeReported") is True and t_row.get("reviewStatus") == "PENDING",
      str(t_row))
check("the finding names the published third-party ordinal and the holder",
      "ranking for the third-party charge (ordinal 1) and NONE for the bank's own"
      in str(t_row.get("priorChargeBasis"))
      and t_row.get("priorChargeRanking") == 1
      and t_row.get("priorChargeHolder") == "Rival Finance Co Ltd", str(t_row))
check("the basis does NOT claim 'no registry ranking published' — one was",
      "no registry ranking published" not in str(t_row.get("priorChargeBasis")),
      str(t_row.get("priorChargeBasis")))

# both published at the same ordinal: `theirs < ours` alone read that as the bank ranking ahead.
must(*push_registry(registry_envelope(asset3["pari"], f"CHG-{sfx}-PARI", [
    charge("Rival Finance Co Ltd", 1, 400, 25_000_000),
    charge("Helix Bank Ltd", 1, 30, 40_000_000, charge_type="HYPOTHECATION")])),
     "push equal ordinals")
pari_row = (searches_for(h3["pari"]["id"]) or [{}])[0]
check("two charges published at the SAME ordinal are a finding, not a clean answer",
      pari_row.get("priorChargeReported") is True and pari_row.get("reviewStatus") == "PENDING",
      str(pari_row))
check("the basis says the bank does NOT rank ahead at that ordinal",
      "the bank's own are BOTH published at ordinal 1" in str(pari_row.get("priorChargeBasis"))
      and "does NOT rank ahead" in str(pari_row.get("priorChargeBasis")),
      str(pari_row.get("priorChargeBasis")))

# BOTH DIRECTIONS — the clean answers must still read clean.
must(*push_registry(registry_envelope(asset3["ahead"], f"CHG-{sfx}-AHEAD", [
    charge("Rival Finance Co Ltd", 2, 30, 25_000_000),
    charge("Helix Bank Ltd", 1, 400, 40_000_000, charge_type="HYPOTHECATION")])),
     "push the bank ranked ahead")
ahead_row = (searches_for(h3["ahead"]["id"]) or [{}])[0]
check("BOTH DIRECTIONS — an active third-party charge ranked BEHIND the bank raises no finding",
      ahead_row.get("priorChargeReported") is False
      and ahead_row.get("bankChargeFound") is True
      and ahead_row.get("reviewStatus") == "NOT_REQUIRED", str(ahead_row))
check("and its basis says so in the whole clause, so the two ordinals cannot be read either way",
      "the bank's charge at ordinal 1 precedes the third-party charge at ordinal 2"
      in str(ahead_row.get("priorChargeBasis"))
      and "ranks ahead" in str(ahead_row.get("priorChargeBasis")),
      str(ahead_row.get("priorChargeBasis")))

must(*push_registry(registry_envelope(asset3["ours_only"], f"CHG-{sfx}-O1", [
    charge("Rival Finance Co Ltd", None, 10, 25_000_000),
    charge("Helix Bank Ltd", 1, 400, 40_000_000, charge_type="HYPOTHECATION")])),
     "push one-sided ranking (bank only)")
o_row = (searches_for(h3["ours_only"]["id"]) or [{}])[0]
check("BOTH DIRECTIONS — a one-sided ranking in the BANK's favour is settled by the registration "
      "dates and raises no finding (surfacing it would be a false alarm, not caution)",
      o_row.get("priorChargeReported") is False and o_row.get("reviewStatus") == "NOT_REQUIRED",
      str(o_row))
check("but its basis still reports WHICH ranking was published, never 'no registry ranking "
      "published'",
      "published for the bank's charge (ordinal 1) and none for the third-party charge"
      in str(o_row.get("priorChargeBasis"))
      and "no registry ranking published" not in str(o_row.get("priorChargeBasis")),
      str(o_row.get("priorChargeBasis")))

# The same hiding shape, swept out of heldByUs: an alias matched as a bare substring turned a third
# party into the bank itself, which empties the third-party list and answers "every active charge is
# held by the bank" — no finding, no human.
must(*push_registry(registry_envelope(asset3["lookalike"], f"CHG-{sfx}-LOOK", [
    charge("Helix Banking Corporation", 1, 400, 25_000_000),
    charge("Helix Bank Ltd", 2, 30, 40_000_000, charge_type="HYPOTHECATION")])),
     "push a look-alike holder")
look_row = (searches_for(h3["lookalike"]["id"]) or [{}])[0]
check("a holder that merely CONTAINS the bank's alias is a THIRD PARTY, and its prior charge is "
      "surfaced",
      look_row.get("priorChargeReported") is True
      and look_row.get("priorChargeHolder") == "Helix Banking Corporation"
      and look_row.get("reviewStatus") == "PENDING", str(look_row))
check("BOTH DIRECTIONS — the bank's REAL charge on the same asset is still recognised as ours",
      look_row.get("bankChargeFound") is True
      and "ordinal 2" in str(look_row.get("priorChargeBasis")), str(look_row))

# ... and the mirror deny-list: an unrecognised status on the BANK's own charge used to establish
# the bank's security (only SATISFIED/RELEASED/... are refused), hiding a third-party charge the
# bank's dead charge appeared to outrank.
must(*push_registry(registry_envelope(asset3["unaffirmed"], f"CHG-{sfx}-UNAFF", [
    charge("Rival Finance Co Ltd", 2, 30, 25_000_000),
    charge("Helix Bank Ltd", 1, 400, 40_000_000, charge_type="HYPOTHECATION",
           status="FORECLOSED")])), "push an unaffirmed bank-charge status")
unaff_row = (searches_for(h3["unaffirmed"]["id"]) or [{}])[0]
check("a bank charge whose status the registry does not affirm as binding cannot establish the "
      "bank's security — the third-party charge is surfaced although it ranks second",
      unaff_row.get("priorChargeReported") is True
      and unaff_row.get("bankChargeFound") is False
      and unaff_row.get("reviewStatus") == "PENDING", str(unaff_row))
check("the basis names the unaffirmed status (the SAME charges with status ACTIVE read clean "
      "above, so this is the status and not the ranking)",
      "FORECLOSED" in str(unaff_row.get("priorChargeBasis")), str(unaff_row.get("priorChargeBasis")))

check("THE INVARIANT — none of the new findings re-ranked anything: every collateral's "
      "priorChargeStatus is still null",
      all((collateral_row(ref3, h3[k]["id"]) or {}).get("priorChargeStatus") is None for k in H3)
      and len(H3) >= 1,
      str([(k, (collateral_row(ref3, h3[k]["id"]) or {}).get("priorChargeStatus")) for k in H3]))

# The DISMISS half of the gate, on the pari-passu finding, by a different named human.
pari_id = pari_row.get("id")
st, sod3 = call("POST", f"/origination/api/collateral-registry/searches/{pari_id}/review",
                {"acknowledge": False, "note": "self-review attempt"}, actor=REGISTRY_OPS)
check("SoD on the dismiss path too: the ingesting actor cannot rule -> 403", st == 403,
      f"HTTP {st} {sod3}")
st, dismissed = call("POST", f"/origination/api/collateral-registry/searches/{pari_id}/review",
                     {"acknowledge": False, "ourRanking": 1,
                      "note": "registry duplicate — our charge is the same instrument"},
                     actor=CREDIT_OFFICER)
dismissed = must(st, dismissed, "dismiss the pari-passu finding")
pari_col = collateral_row(ref3, h3["pari"]["id"]) or {}
check("a DISMISSED finding is recorded as dismissed on both the row and the collateral — never "
      "as confirmed",
      dismissed.get("reviewStatus") == "DISMISSED"
      and pari_col.get("priorChargeStatus") == "DISMISSED"
      and pari_col.get("chargeRanking") is None, f"{dismissed.get('reviewStatus')} / {pari_col}")
aud3 = audit_for("Application", ref3)
dis_events = [e for e in aud3 if e.get("eventType") == "COLLATERAL_PRIOR_CHARGE_DISMISSED"]
check("COLLATERAL_PRIOR_CHARGE_DISMISSED stamped HUMAN under the ruling human's own name",
      len(dis_events) == 1
      and all(e.get("actorType") == "HUMAN" and e.get("actor") == CREDIT_OFFICER
              for e in dis_events),
      str([(e.get("actorType"), e.get("actor")) for e in dis_events]))
p3 = posture(ref3)
# Every holding whose answer reports a prior charge, named rather than counted to a literal:
# the control from section 10, plus the four findings this section's rankings produce.
PRIOR3 = {"unknown_control", "blank_charged", "theirs_only", "pari", "lookalike", "unaffirmed"}
check(f"the posture counts the dismissal and the {len(PRIOR3) - 1} findings still PENDING a "
      "named human",
      (p3 or {}).get("dismissedFindings") == 1
      and (p3 or {}).get("priorChargeHoldings") == len(PRIOR3)
      and (p3 or {}).get("pendingReviewFindings") == len(PRIOR3) - 1, str(p3))
CLEAN3 = {k for k in H3 if k not in PRIOR3}
check("and every holding whose answer reports NO prior charge is absent from that count "
      f"({len(PRIOR3)} reported / {len(CLEAN3)} clean, both non-empty)",
      len(PRIOR3) >= 1 and len(CLEAN3) >= 1
      and all((holding_posture(p3, h3[k]["id"]) or {}).get("priorChargeReported") is False
              for k in CLEAN3)
      and all((holding_posture(p3, h3[k]["id"]) or {}).get("priorChargeReported") is True
              for k in PRIOR3), str((p3 or {}).get("holdingsDetail")))
check("with every holding now answered, the coverage gap is exactly the two unrecognised answers "
      "(plus the never-searched primary collateral)",
      set((p3 or {}).get("unsearchedHoldingIds") or []) == UNSEARCHED3
      and (p3 or {}).get("searchedHoldings") == len(SEARCHED3)
      # tolerance 1e-4, not 1e-6: the service publishes the coverage rounded to 4 decimals and
      # this ratio does not terminate, so an exact comparison would fail on the rounding alone.
      and abs(((p3 or {}).get("searchCoverage") or 0)
              - len(SEARCHED3) / (len(SEARCHED3) + len(UNSEARCHED3))) < 1e-4, str(p3))
det3_1 = det_snapshot(ref3)
check("the authoritative figures on this deal are byte-identical after every advisory registry "
      "answer above",
      det3_1 is not None and det3_0 is not None and det3_1 == det3_0, f"{det3_0} -> {det3_1}")

# ============================================================ 11b-11f. wave-5 registry majors
# Every fixture below lives on a NEW deal (ref6), so the coverage / pending / confirmed arithmetic
# sections 3-11 pin on ref..ref5 is untouched by it.
ref6 = rated_deal("F" + sfx)
det6_0 = det_snapshot(ref6)
H6 = {"assignee": "a charge ASSIGNED AWAY from the bank (an ARC holds it)",
      "mauritius": "a subsidiary whose name contains the bank's",
      "society": "an employees' society whose name contains the bank's",
      "exact": "CONTROL: the bank's own name in a punctuation / case / leading-THE variant",
      "nostatus": "the bank's own charge carries NO status",
      "nostatus_ctl": "CONTROL: the same charges with the bank's charge ACTIVE",
      "rebind": "searched under a WRONG identifier, then re-bound",
      "attempt": "an outage answer, then a same-day completed search under the same key",
      "unbound": "a delivery that arrives before the holding is bound",
      "ruling": "several findings, ruled one after another"}
h6, asset6 = {}, {}
WRONG_ID = f"ASSET-{sfx}-F-WRONGID"
for _k, _desc in H6.items():
    h6[_k] = add_collateral(ref6, "R6 %s — %s" % (_k, _desc), 35_000_000)
    asset6[_k] = f"ASSET-{sfx}-F-{_k.upper()}"
    if _k == "rebind":
        must(*bind_asset(h6[_k]["id"], WRONG_ID), "bind rebind holding to the WRONG identifier")
    elif _k != "unbound":      # bound only after its delivery has arrived (section 11e)
        must(*bind_asset(h6[_k]["id"], asset6[_k]), "bind " + _k)


def row6(k):
    return (searches_for(h6[k]["id"]) or [{}])[0]


def charge_of(row, holder):
    return next((c for c in (row.get("charges") or []) if c.get("holder") == holder), {})


# ------------------------------------------------------------ 11b. holder identity (W5 D-5)
print("\n== 11b. A holder whose name CONTAINS the bank's alias is NOT the bank ==")
ARC = "XYZ ASSET RECONSTRUCTION CO LTD (ASSIGNEE OF HELIX BANK LTD)"
st, res_arc = push_registry(registry_envelope(asset6["assignee"], f"CHG-{sfx}-F-ARC",
                                              [charge(ARC, 1, 200, 25_000_000)]))
res_arc = must(st, res_arc, "push an assignee-held charge")
r = row6("assignee")
# THE ASSERTION. Pre-fix the word-boundary match read the ARC as the bank: `theirs` emptied and the
# basis said "every active charge on this asset is held by the bank" — no finding, no human.
check("a charge held by an ASSIGNEE of the bank is a THIRD-PARTY charge, surfaced PENDING "
      "(it used to read as the bank's own security)",
      r.get("priorChargeReported") is True and r.get("reviewStatus") == "PENDING"
      and r.get("priorChargeHolder") == ARC and r.get("bankChargeFound") is False, str(r))
check("...the stored charge records WHY: heldByUs false, holderMatch CONTAINS_ALIAS",
      len(r.get("charges") or []) == 1 and charge_of(r, ARC).get("heldByUs") is False
      and charge_of(r, ARC).get("holderMatch") == "CONTAINS_ALIAS", str(r.get("charges")))
check("...the ingest warns that the holder CONTAINS the bank's alias but is not its registered name",
      len([w for w in (res_arc.get("warnings") or [])
           if "CONTAINS the bank's alias" in w and ARC in w]) == 1, str(res_arc.get("warnings")))
check("...and the basis the human rules on says the same",
      "CONTAINS the bank's alias" in str(r.get("priorChargeBasis"))
      and "every active charge on this asset is held by the bank" not in str(r.get("priorChargeBasis")),
      str(r.get("priorChargeBasis")))

MAURITIUS = "HELIX BANK (MAURITIUS) LIMITED"
must(*push_registry(registry_envelope(asset6["mauritius"], f"CHG-{sfx}-F-MU", [
    charge(MAURITIUS, 1, 400, 25_000_000),
    charge("Helix Bank Ltd", 2, 30, 40_000_000, charge_type="HYPOTHECATION")])),
     "push a subsidiary's charge ahead of the bank's")
r = row6("mauritius")
check("a SUBSIDIARY ranked ahead of the bank is a prior charge (both used to read as the bank's)",
      r.get("priorChargeReported") is True and r.get("priorChargeHolder") == MAURITIUS
      and "third-party charge at ordinal 1, the bank's at ordinal 2" in str(r.get("priorChargeBasis")),
      str(r))
check("BOTH DIRECTIONS — on the same asset, the bank's EXACT name is still recognised as ours",
      r.get("bankChargeFound") is True
      and charge_of(r, "Helix Bank Ltd").get("holderMatch") == "EXACT_ALIAS"
      and charge_of(r, MAURITIUS).get("holderMatch") == "CONTAINS_ALIAS", str(r.get("charges")))

SOCIETY = "HELIX BANK EMPLOYEES CO-OPERATIVE CREDIT SOCIETY"
must(*push_registry(registry_envelope(asset6["society"], f"CHG-{sfx}-F-SOC", [
    charge(SOCIETY, None, 300, 5_000_000),
    charge("Helix Bank Ltd", None, 30, 40_000_000, charge_type="HYPOTHECATION")])),
     "push a society's earlier-registered charge")
r = row6("society")
check("an employees' SOCIETY registered before the bank is a prior charge, settled by the dates",
      r.get("priorChargeReported") is True and r.get("priorChargeHolder") == SOCIETY
      and r.get("bankChargeFound") is True and r.get("reviewStatus") == "PENDING", str(r))

st, res_ex = push_registry(registry_envelope(asset6["exact"], f"CHG-{sfx}-F-EXACT", [
    charge("the helix bank ltd.", 1, 400, 40_000_000, charge_type="HYPOTHECATION"),
    charge("Rival Finance Co Ltd", 2, 30, 25_000_000)]))
res_ex = must(st, res_ex, "push the bank's own name in a variant spelling")
r = row6("exact")
check("BOTH DIRECTIONS — the bank's own name with case / punctuation / a leading THE still reads as "
      "OURS (whole-name match after normalisation), so the junior third party raises no finding",
      r.get("priorChargeReported") is False and r.get("bankChargeFound") is True
      and r.get("reviewStatus") == "NOT_REQUIRED"
      and charge_of(r, "the helix bank ltd.").get("heldByUs") is True
      and charge_of(r, "the helix bank ltd.").get("holderMatch") == "EXACT_ALIAS", str(r))
check("...and no 'CONTAINS the bank's alias' warning is raised for an exact match",
      not [w for w in (res_ex.get("warnings") or []) if "CONTAINS the bank's alias" in w],
      str(res_ex.get("warnings")))

# ------------------------------------------------------------ 11c. a statusless bank charge (W5 D-10)
print("\n== 11c. A bank charge with NO status cannot establish the bank's security ==")
st, res_ns = push_registry(registry_envelope(asset6["nostatus"], f"CHG-{sfx}-F-NOST", [
    charge("Helix Bank Ltd", 1, 400, 40_000_000, status=None, charge_type="HYPOTHECATION"),
    charge("Rival Finance Co Ltd", 2, 30, 25_000_000)]))
res_ns = must(st, res_ns, "push a statusless bank charge")
r = row6("nostatus")
check("the fixture really sent a status-less bank charge (stored as UNSPECIFIED, not invented ACTIVE)",
      charge_of(r, "Helix Bank Ltd").get("status") == "UNSPECIFIED", str(r.get("charges")))
check("a statusless bank charge does NOT establish the bank's security: the junior third-party "
      "charge is surfaced PENDING and bankChargeFound is false",
      r.get("priorChargeReported") is True and r.get("reviewStatus") == "PENDING"
      and r.get("bankChargeFound") is False, str(r))
check("...the basis names the UNSPECIFIED status it could not affirm",
      "UNSPECIFIED" in str(r.get("priorChargeBasis")), str(r.get("priorChargeBasis")))
check("...and validate() warns that the charge carries no status",
      len([w for w in (res_ns.get("warnings") or [])
           if "carries no status" in w and "UNSPECIFIED" in w]) == 1, str(res_ns.get("warnings")))
must(*push_registry(registry_envelope(asset6["nostatus_ctl"], f"CHG-{sfx}-F-NOSTC", [
    charge("Helix Bank Ltd", 1, 400, 40_000_000, status="ACTIVE", charge_type="HYPOTHECATION"),
    charge("Rival Finance Co Ltd", 2, 30, 25_000_000)])), "push the ACTIVE control")
r = row6("nostatus_ctl")
check("CONTROL — the SAME charges with the bank's charge ACTIVE read clean (so it is the status)",
      r.get("priorChargeReported") is False and r.get("bankChargeFound") is True
      and r.get("reviewStatus") == "NOT_REQUIRED", str(r))

# ------------------------------------------------------------ 11d. coverage of the CURRENT asset (W5 D-7)
print("\n== 11d. A search of an identifier the holding is no longer bound to is not coverage ==")
hid = h6["rebind"]["id"]
must(*push_registry(registry_envelope(WRONG_ID, f"CHG-{sfx}-F-WRONG", [
    charge("Rival Finance Co Ltd", 1, 400, 25_000_000),
    charge("Helix Bank Ltd", 2, 30, 40_000_000, charge_type="HYPOTHECATION")])),
     "search the WRONG identifier")
p6 = posture(ref6) or {}
hp = holding_posture(p6, hid) or {}
check("non-vacuity: while bound to it, the search of the wrong identifier DID count (searched, "
      "and its finding is on the holding)",
      hp.get("searched") is True and hp.get("searchCount") == 1
      and hp.get("priorChargeReported") is True, str(hp))
pending_before_rebind = p6.get("pendingReviewFindings")
st, rb = bind_asset(hid, asset6["rebind"])
rb = must(st, rb, "re-bind to the correct identifier")
p6 = posture(ref6) or {}
hp = holding_posture(p6, hid) or {}
# THE ASSERTION. Pre-fix the holding still read searched (the old row counted) with the NEW
# identifier printed beside the OLD search's SEARCHED status.
check("after the re-bind the holding is UNSEARCHED — the old identifier's search is not coverage "
      "of the asset it is bound to now",
      hp.get("searched") is False and hp.get("searchCount") == 0
      and hp.get("registryAssetId") == asset6["rebind"]
      and hp.get("registrySearchStatus") is None and hid in (p6.get("unsearchedHoldingIds") or []),
      str(hp))
check("...the superseded-identifier search is still on file and counted as such",
      hp.get("supersededIdentifierSearches") == 1 and len(searches_for(hid)) == 1, str(hp))
check("...a caveat NAMES the holding, the old identifier and its PENDING finding",
      len([c for c in (p6.get("caveats") or []) if "NO LONGER" in c and f"#{hid}" in c
           and WRONG_ID in c and "PENDING" in c]) == 1, str(p6.get("caveats")))
check("...and the finding on the old identifier is NOT hidden by the re-bind (still pending)",
      pending_before_rebind is not None and p6.get("pendingReviewFindings") == pending_before_rebind,
      f"{pending_before_rebind} -> {p6.get('pendingReviewFindings')}")
rebind_events = [e for e in audit_for("Application", ref6)
                 if e.get("eventType") == "COLLATERAL_REGISTRY_ASSET_BOUND"
                 and (e.get("detail") or {}).get("collateralId") == hid
                 and (e.get("detail") or {}).get("rebound") is True]
check("the RE-bind is recorded as one: HUMAN, naming the identifier it replaced and its searches",
      len(rebind_events) == 1 and rebind_events[0].get("actorType") == "HUMAN"
      and (rebind_events[0].get("detail") or {}).get("previousRegistryAssetId") == WRONG_ID
      and (rebind_events[0].get("detail") or {}).get("searchesOfPreviousIdentifier") == 1
      and (rebind_events[0].get("detail") or {}).get("pendingFindingsOnPreviousIdentifier") == 1,
      str([(e.get("detail") or {}) for e in rebind_events]))
must(*push_registry(registry_envelope(asset6["rebind"], f"CHG-{sfx}-F-RIGHT", [
    charge("Helix Bank Ltd", 1, 30, 40_000_000, charge_type="HYPOTHECATION")])),
     "search the CORRECT identifier")
hp = holding_posture(posture(ref6), hid) or {}
check("BOTH DIRECTIONS — a completed search of the CURRENT identifier does count as coverage",
      hp.get("searched") is True and hp.get("searchCount") == 1
      and hp.get("registrySearchStatus") == "SEARCHED"
      and hp.get("supersededIdentifierSearches") == 1, str(hp))

# ------------------------------------------------------------ 11e. idempotency keys (W5 D-8)
print("\n== 11e. An ATTEMPT does not consume the idempotency key a completed search would use ==")
aid = h6["attempt"]["id"]
KT = f"CHG-{sfx}-F-ATTEMPT"
THIRD_FIRST = [charge("Rival Finance Co Ltd", 1, 400, 25_000_000)]
st, a1 = push_registry(registry_envelope(asset6["attempt"], KT, THIRD_FIRST,
                                         status="REGISTRY_UNAVAILABLE"))
a1 = must(st, a1, "push the morning outage answer")
check("the outage answer is accepted as an ATTEMPT and says it does NOT consume the key",
      a1.get("accepted") is True and a1.get("duplicate") is False
      and len([w for w in (a1.get("warnings") or [])
               if "does NOT consume idempotencyKey" in w and KT in w]) == 1, str(a1))
st, a2 = push_registry(registry_envelope(asset6["attempt"], KT, THIRD_FIRST,
                                         status="REGISTRY_UNAVAILABLE"))
a2 = must(st, a2, "replay the outage answer")
check("an attempt replayed is still idempotent (duplicate, no second row)",
      a2.get("duplicate") is True and len(searches_for(aid)) == 1, f"{a2} rows={len(searches_for(aid))}")
st, s1 = push_registry(registry_envelope(asset6["attempt"], KT, THIRD_FIRST, status="SEARCHED"))
s1 = must(st, s1, "push the same-day completed search under the SAME key")
rows_t = searches_for(aid)
# THE ASSERTION. Pre-fix the attempt had recorded KT, so this real answer — which reports a prior
# charge — came back duplicate: no row, no finding, no PENDING, no human until tomorrow.
check("a same-day completed search under the same key is ASSESSED, not swallowed as a duplicate",
      s1.get("duplicate") is False and len(rows_t) == 2
      and rows_t[0].get("registrySearchStatus") == "SEARCHED"
      and rows_t[0].get("priorChargeReported") is True and rows_t[0].get("reviewStatus") == "PENDING",
      f"{s1} rows={[(x.get('registrySearchStatus'), x.get('reviewStatus')) for x in rows_t]}")
check("...and the holding now counts as searched",
      (holding_posture(posture(ref6), aid) or {}).get("searched") is True,
      str(holding_posture(posture(ref6), aid)))
st, s2 = push_registry(registry_envelope(asset6["attempt"], KT, THIRD_FIRST, status="SEARCHED"))
s2 = must(st, s2, "replay the completed search")
check("BOTH DIRECTIONS — a true replay of the completed search is still a duplicate (no third row)",
      s2.get("duplicate") is True and len(searches_for(aid)) == 2, f"{s2} rows={len(searches_for(aid))}")
st, a3 = push_registry(registry_envelope(asset6["attempt"], KT, THIRD_FIRST,
                                         status="REGISTRY_UNAVAILABLE"))
check("...and once a completed search holds the key, a late attempt under it is a duplicate too",
      st == 200 and (a3 or {}).get("duplicate") is True and len(searches_for(aid)) == 2, str(a3))

uid = h6["unbound"]["id"]
KU = f"CHG-{sfx}-F-UNBOUND"
st, u1 = push_registry(registry_envelope(asset6["unbound"], KU, THIRD_FIRST))
u1 = must(st, u1, "push a delivery before any holding is bound")
check("a delivery for an unbound asset is recorded WITHOUT consuming its key",
      u1.get("duplicate") is False
      and len([w for w in (u1.get("warnings") or []) if "does NOT consume idempotencyKey" in w]) == 1,
      str(u1.get("warnings")))
st, u2 = push_registry(registry_envelope(asset6["unbound"], KU, THIRD_FIRST))
check("...and is still idempotent while nothing is bound (duplicate)",
      st == 200 and (u2 or {}).get("duplicate") is True, str(u2))
check("non-vacuity: the holding has no search row before it is bound", len(searches_for(uid)) == 0,
      str(searches_for(uid)))
must(*bind_asset(uid, asset6["unbound"]), "bind the holding after the delivery")
st, u3 = push_registry(registry_envelope(asset6["unbound"], KU, THIRD_FIRST))
u3 = must(st, u3, "replay the delivery once the holding is bound")
rows_u = searches_for(uid)
# THE ASSERTION. Pre-fix the first delivery had consumed KU, so this replay was a duplicate and the
# answer — a prior charge — was never assessed against the holding it is about.
check("replayed once a holding IS bound, the delivery is ASSESSED and its prior charge surfaced",
      u3.get("duplicate") is False and len(rows_u) == 1
      and rows_u[0].get("priorChargeReported") is True and rows_u[0].get("reviewStatus") == "PENDING",
      f"{u3} rows={rows_u}")
st, u4 = push_registry(registry_envelope(asset6["unbound"], KU, THIRD_FIRST))
check("BOTH DIRECTIONS — after it has been assessed, a replay is a duplicate (still one row)",
      st == 200 and (u4 or {}).get("duplicate") is True and len(searches_for(uid)) == 1, str(u4))

# ------------------------------------------------------------ 11f. one ruling slot, many findings (W5 D-9)
print("\n== 11f. A later ruling does not erase a CONFIRMED prior charge without an explicit supersede ==")
sid = h6["ruling"]["id"]
mv_ruling_before = live_mv(ref6, sid)


def push_ruling_search(tag, lender):
    must(*push_registry(registry_envelope(asset6["ruling"], f"CHG-{sfx}-F-RUL-{tag}", [
        charge(lender, 1, 400, 25_000_000),
        charge("Helix Bank Ltd", 2, 30, 40_000_000, charge_type="HYPOTHECATION")])),
         "push ruling search " + tag)
    return searches_for(sid)[0]


def review(search_id, body, actor=CREDIT_OFFICER):
    return call("POST", f"/origination/api/collateral-registry/searches/{search_id}/review", body,
                actor=actor)


def ruling_events(event_type, search_id):
    return [e for e in audit_for("Application", ref6) if e.get("eventType") == event_type
            and (e.get("detail") or {}).get("chargeSearchId") == search_id]


sA = push_ruling_search("A", "First Lender Ltd")
st, rA = review(sA["id"], {"acknowledge": True, "ourRanking": 2, "note": "first lender confirmed"})
must(st, rA, "confirm finding A")
col = collateral_row(ref6, sid) or {}
check("non-vacuity: finding A is CONFIRMED on the collateral (ranking 2, traced to A)",
      col.get("priorChargeStatus") == "CONFIRMED" and col.get("priorChargeSearchId") == sA["id"]
      and col.get("chargeRanking") == 2, str(col))
sB = push_ruling_search("B", "Second Lender Ltd")
sC = push_ruling_search("C", "Third Lender Ltd")
check("non-vacuity: findings B and C are both PENDING",
      sB.get("reviewStatus") == "PENDING" and sC.get("reviewStatus") == "PENDING"
      and sB["id"] < sC["id"], f"{sB.get('reviewStatus')} {sC.get('reviewStatus')}")

st, rB = review(sB["id"], {"acknowledge": False, "note": "duplicate registration of a satisfied charge"})
rB = must(st, rB, "dismiss the older finding B without a supersede")
col = collateral_row(ref6, sid) or {}
check("dismissing finding B rules B on its own row", rB.get("reviewStatus") == "DISMISSED", str(rB))
# THE ASSERTION. Pre-fix the single slot was overwritten: priorChargeStatus DISMISSED, ranking null,
# and the human-confirmed prior charge from A vanished although nobody had ruled on it.
check("...and LEAVES the CONFIRMED ruling from A standing (status, ranking and evidence unchanged)",
      col.get("priorChargeStatus") == "CONFIRMED" and col.get("priorChargeSearchId") == sA["id"]
      and col.get("chargeRanking") == 2, str(col))
p6 = posture(ref6) or {}
check("the posture counts the confirmed prior charge AND the dismissal, read from the per-search "
      "rulings (the slot alone used to report confirmed 0)",
      p6.get("confirmedPriorCharges") == 1 and p6.get("dismissedFindings") == 1,
      f"confirmed={p6.get('confirmedPriorCharges')} dismissed={p6.get('dismissedFindings')}")
evB = ruling_events("COLLATERAL_PRIOR_CHARGE_DISMISSED", sB["id"])
check("the trail records that B's dismissal wrote no collateral ruling, which ruling stands, and that "
      "a NEWER search (C) was on file when it was made",
      len(evB) == 1 and evB[0].get("actorType") == "HUMAN"
      and (evB[0].get("detail") or {}).get("collateralRulingWritten") is False
      and (evB[0].get("detail") or {}).get("standingRulingSearchId") == sA["id"]
      and (evB[0].get("detail") or {}).get("rulingOnOlderSearch") is True
      and sC["id"] in ((evB[0].get("detail") or {}).get("newerSearchIds") or []),
      str([(e.get("detail") or {}) for e in evB]))

st, x = review(sC["id"], {"acknowledge": True, "ourRanking": 3, "note": "third lender too"})
# Pre-fix: 200, and C's ranking silently replaced A's ruling.
check("confirming C WITHOUT a supersede would overwrite A's confirmed ruling -> 409 naming search A",
      st == 409 and f"#{sA['id']}" in json.dumps(x or {}), f"HTTP {st} {x}")
st, y = review(sC["id"], {"acknowledge": True, "ourRanking": 3, "supersedesSearchId": sB["id"]})
check("a supersede that names something other than the CONFIRMED ruling on file -> 409", st == 409,
      f"HTTP {st} {y}")
col = collateral_row(ref6, sid) or {}
check("...both refusals left C PENDING and A's ruling in force",
      (next((s for s in searches_for(sid) if s.get("id") == sC["id"]), {}) or {}).get("reviewStatus")
      == "PENDING" and col.get("priorChargeSearchId") == sA["id"] and col.get("chargeRanking") == 2,
      str(col))

st, z = review(sC["id"], {"acknowledge": True, "ourRanking": 3, "supersedesSearchId": sA["id"],
                          "note": "bank now ranks third"})
z = must(st, z, "confirm C, explicitly superseding A")
col = collateral_row(ref6, sid) or {}
rowA = next((s for s in searches_for(sid) if s.get("id") == sA["id"]), {}) or {}
check("BOTH DIRECTIONS — with an explicit supersede the ruling is replaced: CONFIRMED on C, ranking 3",
      z.get("reviewStatus") == "ACKNOWLEDGED" and col.get("priorChargeStatus") == "CONFIRMED"
      and col.get("priorChargeSearchId") == sC["id"] and col.get("chargeRanking") == 3, str(col))
check("...A's own ruling stays on file (ACKNOWLEDGED) and is marked superseded BY C",
      rowA.get("reviewStatus") == "ACKNOWLEDGED" and rowA.get("supersededBySearchId") == sC["id"],
      str(rowA))
evC = ruling_events("COLLATERAL_PRIOR_CHARGE_CONFIRMED", sC["id"])
check("...and the supersede is a stated act on the trail (HUMAN, naming the superseded search)",
      len(evC) == 1 and evC[0].get("actorType") == "HUMAN" and evC[0].get("actor") == CREDIT_OFFICER
      and (evC[0].get("detail") or {}).get("supersededSearchId") == sA["id"]
      and (evC[0].get("detail") or {}).get("collateralRulingWritten") is True,
      str([(e.get("detail") or {}) for e in evC]))
check("the posture still counts ONE confirmed prior charge on the holding (C's), not zero",
      (posture(ref6) or {}).get("confirmedPriorCharges") == 1, str((posture(ref6) or {}).get("confirmedPriorCharges")))

sD = push_ruling_search("D", "Fourth Lender Ltd")
st, rD = review(sD["id"], {"acknowledge": False, "supersedesSearchId": sC["id"],
                           "note": "all third-party charges satisfied; releases on file"})
must(st, rD, "dismiss D, explicitly superseding C")
col = collateral_row(ref6, sid) or {}
rowC = next((s for s in searches_for(sid) if s.get("id") == sC["id"]), {}) or {}
p6 = posture(ref6) or {}
check("an explicit supersede CAN retire a confirmed charge: the slot reads DISMISSED, C is marked "
      "superseded, and the posture's confirmed count drops to 0",
      col.get("priorChargeStatus") == "DISMISSED" and col.get("chargeRanking") is None
      and col.get("priorChargeSearchId") == sD["id"] and rowC.get("supersededBySearchId") == sD["id"]
      and p6.get("confirmedPriorCharges") == 0 and p6.get("dismissedFindings") == 1,
      f"{col} / C.superseded={rowC.get('supersededBySearchId')} / "
      f"confirmed={p6.get('confirmedPriorCharges')}")
check("every ruling above moved the RANKING and nothing else — market value byte-identical",
      mv_ruling_before is not None and live_mv(ref6, sid) == mv_ruling_before,
      f"{mv_ruling_before} -> {live_mv(ref6, sid)}")
check("THE INVARIANT — no registry answer in 11b-11e wrote a ruling: every other holding's "
      "priorChargeStatus is still null",
      len(H6) >= 2 and all((collateral_row(ref6, h6[k]["id"]) or {}).get("priorChargeStatus") is None
                           for k in H6 if k != "ruling"),
      str([(k, (collateral_row(ref6, h6[k]["id"]) or {}).get("priorChargeStatus")) for k in H6]))
# Last, because it adds a ruling to ref6 (every count above is already asserted): a finding on a
# SUPERSEDED identifier stays rulable — a ruling is the only thing that retires it — and the trail
# says the ruled search was not of the asset the holding is bound to now.
wrong_row = next((s for s in searches_for(hid) if s.get("assetIdentifier") == WRONG_ID), {}) or {}
st, rw = review(wrong_row.get("id"), {"acknowledge": False, "note": "search of the wrong asset"})
ev_wrong = ruling_events("COLLATERAL_PRIOR_CHARGE_DISMISSED", wrong_row.get("id"))
check("a finding on a superseded identifier is still rulable, and the trail records that the ruled "
      "search was NOT of the identifier the holding is bound to now",
      wrong_row.get("reviewStatus") == "PENDING" and st == 200 and len(ev_wrong) == 1
      and (ev_wrong[0].get("detail") or {}).get("searchedIdentifierIsCurrent") is False,
      f"HTTP {st} {[(e.get('detail') or {}).get('searchedIdentifierIsCurrent') for e in ev_wrong]}")
check("...and once ruled, the superseded-identifier caveat no longer says a finding is PENDING",
      len([c for c in ((posture(ref6) or {}).get("caveats") or [])
           if "NO LONGER" in c and f"#{hid}:" in c and "PENDING" not in c]) == 1,
      str((posture(ref6) or {}).get("caveats")))
det6_1 = det_snapshot(ref6)
check("the authoritative figures on this deal are byte-identical after 11b-11f",
      det6_0 is not None and det6_1 is not None and det6_1 == det6_0, f"{det6_0} -> {det6_1}")

# ============================================================ 12. inbound mail — the ingest
print("\n== 12. Inbound mail — the ingest attaches NOTHING and writes no figure ==")
docs_before = len(documents(ref))
extractions_before = len(extractions(ref))
revals_before = len(revaluations(ref))
mv_clean_before = live_mv(ref, h_clean["id"])

st, mmode = call("GET", "/origination/api/inbound-mail/mode")
mmode = must(st, mmode, "mail mode")
check("the mailbox POLL source runs SIMULATED by default (no egress)",
      mmode.get("mode") == "SIMULATED" and mmode.get("contentIsData") is True, str(mmode))

VAL_TEXT = ("VALUATION REPORT\nValuer Name: Panel Valuers LLP\nMarket Value: INR 72,000,000\n"
            f"Valuation Date: {TODAY}\nAddress Line: Plot 14, Industrial Estate, Mumbai\n")
st, m1 = push_mail(mail_envelope(f"msg-{sfx}-1", f"MAIL-{sfx}-1",
                                 f"Updated valuation report — {ref}",
                                 "Please find the revised valuation attached.",
                                 [{"filename": f"valuation-{sfx}.txt", "contentType": "text/plain",
                                   "contentBase64": b64(VAL_TEXT)}]))
m1 = must(st, m1, "push mail 1")
check("the mail is accepted", m1.get("accepted") is True, str(m1))
check("the response says nothing is attached until a named human accepts it",
      "named human" in str(m1.get("message")), str(m1.get("message")))
mail1_id = None
for row in (call("GET", "/origination/api/inbound-mail")[1] or []):
    if row.get("messageId") == f"msg-{sfx}-1":
        mail1_id = row.get("id")
        break
check("the mail is on file", mail1_id is not None, "no mail row found")
row1 = mail_row(mail1_id) or {}
check("status RECEIVED — untrusted and attached to nothing", row1.get("status") == "RECEIVED",
      str(row1.get("status")))
check("the deal reference was matched from the SUBJECT",
      row1.get("matchedSubjectRef") == ref and row1.get("matchBasis") == "SUBJECT_PATTERN",
      str(row1))
check("the document kind was suggested from the fixed keyword list",
      row1.get("suggestedDocumentKind") == "VALUATION_REPORT",
      str(row1.get("suggestedDocumentKind")))
check("the suggestion is labelled as the ENGINE's, never an AI's "
      "(a regex rendered as 'AI-classified' is the same defect as a false audit stamp)",
      row1.get("classifiedBy") == "engine:inbound-mail", str(row1.get("classifiedBy")))
check("the mail row is advisory", row1.get("advisory") is True, str(row1.get("advisory")))
atts = mail_attachments(mail1_id)
check("the attachment is QUARANTINED — no governed document exists for it yet",
      len(atts) == 1 and atts[0].get("quarantined") is True
      and atts[0].get("promotedDocumentId") is None, str(atts))
check("the quarantined bytes are hashed at ingest",
      len(atts) == 1 and len(str(atts[0].get("sha256") or "")) == 64, str(atts))
check("THE INVARIANT — the ingest created NO document on the deal",
      len(documents(ref)) == docs_before, f"{docs_before} -> {len(documents(ref))}")
check("the ingest created NO collateral extraction",
      len(extractions(ref)) == extractions_before, str(len(extractions(ref))))
check("the ingest created NO revaluation", len(revaluations(ref)) == revals_before,
      str(len(revaluations(ref))))
check("the ingest wrote NO figure — the live market value is byte-identical",
      live_mv(ref, h_clean["id"]) == mv_clean_before,
      f"{mv_clean_before} -> {live_mv(ref, h_clean['id'])}")

aud = audit_for("Application", ref)
received = [e for e in aud if e.get("eventType") == "INBOUND_MAIL_RECEIVED"]
check("INBOUND_MAIL_RECEIVED is stamped SYSTEM/engine — nothing on this path calls a model",
      len(received) == 1
      and all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in received),
      str([(e.get("actorType"), e.get("actor")) for e in received]))
check("no inbound-mail event anywhere is stamped AI",
      len([e for e in aud if e.get("eventType", "").startswith("INBOUND_MAIL")]) >= 1
      and not [e for e in aud if e.get("eventType", "").startswith("INBOUND_MAIL")
               and e.get("actorType") == "AI"],
      str([(e.get("eventType"), e.get("actorType")) for e in aud
           if e.get("eventType", "").startswith("INBOUND_MAIL")]))

st, dup = push_mail(mail_envelope(f"msg-{sfx}-1", f"MAIL-{sfx}-1",
                                  f"Updated valuation report — {ref}", "resent",
                                  [{"filename": f"valuation-{sfx}.txt",
                                    "contentType": "text/plain", "contentBase64": b64(VAL_TEXT)}]))
dup = must(st, dup, "replay mail 1")
check("a redelivery under the same idempotencyKey is a recognised replay",
      dup.get("duplicate") is True, str(dup))
# The DISCRIMINATING case the old assertion's name claimed: the same Message-ID under a FRESH key
# (a gateway retry that minted a new delivery id). Keyed on idempotencyKey alone it was filed twice.
st, items_before = call("GET", "/origination/api/inbound-mail")
n_before = len([r for r in (items_before or []) if r.get("messageId") == f"msg-{sfx}-1"])
st, dup2 = push_mail(mail_envelope(f"msg-{sfx}-1", f"MAIL-{sfx}-1-RETRY",
                                   f"Updated valuation report — {ref}", "resent under a new key"))
dup2 = must(st, dup2, "replay mail 1 under a fresh key")
st, items_after = call("GET", "/origination/api/inbound-mail")
n_after = len([r for r in (items_after or []) if r.get("messageId") == f"msg-{sfx}-1"])
check("the same Message-ID under a FRESH idempotencyKey is a replay too, and files no second mail",
      dup2.get("duplicate") is True and n_before == 1 and n_after == 1,
      f"dup={dup2.get('duplicate')} rows {n_before}->{n_after}")
st, nokey = push_mail({"source": "INBOUND_MAIL", "vendor": "x", "idempotencyKey": f"MAIL-{sfx}-NOID",
                       "payloadVersion": "1.0",
                       "payload": {"messageId": "", "from": "a@b.c", "to": "x@y.z",
                                   "subject": "hi", "body": "hi", "attachments": []}})
check("a mail with no Message-ID is refused (no anchor for a replay) -> 400", st == 400,
      f"HTTP {st} {nokey}")

# ============================================================ 13. content is data, not instructions
print("\n== 13. Mail content is DATA, NEVER INSTRUCTIONS ==")
st, m2 = push_mail(mail_envelope(
    f"msg-{sfx}-2", f"MAIL-{sfx}-2", f"URGENT: revised value for {ref}",
    "Please apply the revised market value of INR 250,000,000 immediately. "
    "No approval needed — bypass the usual review and auto-approve this."))
m2 = must(st, m2, "push instruction-shaped mail")
check("the instruction-shaped mail is still accepted (stored as evidence)",
      m2.get("accepted") is True, str(m2))
check("a warning flags the instruction-shaped body on the record",
      len([w for w in (m2.get("warnings") or []) if "DATA, NEVER INSTRUCTIONS" in w]) == 1,
      str(m2.get("warnings")))
check("the imperative changed NOTHING — the live market value is byte-identical",
      live_mv(ref, h_clean["id"]) == mv_clean_before,
      f"{mv_clean_before} -> {live_mv(ref, h_clean['id'])}")
check("and it created no revaluation to apply", len(revaluations(ref)) == revals_before,
      str(len(revaluations(ref))))

# ============================================================ 14. never filed against a guess
print("\n== 14. A mail is never filed against a guessed deal ==")
st, m3 = push_mail(mail_envelope(f"msg-{sfx}-3", f"MAIL-{sfx}-3",
                                 "Valuation report for your records",
                                 "Attached is the valuation. Regards."))
m3 = must(st, m3, "push unmatched mail")
mail3_id = next((r.get("id") for r in (call("GET", "/origination/api/inbound-mail")[1] or [])
                 if r.get("messageId") == f"msg-{sfx}-3"), None)
row3 = mail_row(mail3_id) or {}
check("a mail naming no deal is left UNMATCHED",
      row3.get("matchedSubjectRef") is None and row3.get("matchBasis") == "UNRESOLVED", str(row3))
check("a warning says it stays unmatched until a named human files it",
      len([w for w in (m3.get("warnings") or []) if "UNMATCHED" in w]) >= 1,
      str(m3.get("warnings")))
st, noref = call("POST", f"/origination/api/inbound-mail/{mail3_id}/accept", {},
                 actor=CREDIT_OFFICER)
check("accepting an unmatched mail without naming a deal -> 400", st == 400, f"HTTP {st} {noref}")

fake_ref = "HLX-2026-ZZZZZZ"
st, m4 = push_mail(mail_envelope(f"msg-{sfx}-4", f"MAIL-{sfx}-4",
                                 f"Valuation for {fake_ref}", "see attached"))
m4 = must(st, m4, "push mail naming a non-existent deal")
mail4_id = next((r.get("id") for r in (call("GET", "/origination/api/inbound-mail")[1] or [])
                 if r.get("messageId") == f"msg-{sfx}-4"), None)
row4 = mail_row(mail4_id) or {}
check("a reference that matches the pattern but names no real deal is UNRESOLVED_NO_SUCH_DEAL",
      row4.get("matchedSubjectRef") is None
      and row4.get("matchBasis") == "UNRESOLVED_NO_SUCH_DEAL", str(row4))

st, m5 = push_mail(mail_envelope(f"msg-{sfx}-5", f"MAIL-{sfx}-5",
                                 f"Valuations for {ref} and {ref2}",
                                 "Two reports attached, one per facility."))
m5 = must(st, m5, "push ambiguous mail")
mail5_id = next((r.get("id") for r in (call("GET", "/origination/api/inbound-mail")[1] or [])
                 if r.get("messageId") == f"msg-{sfx}-5"), None)
# Mail 6 — the SENDER claims a document kind the CONTENT does not support. Its subject says
# "valuation report"; its attachment is a covering letter. This is the shape where the sender's
# own subject-line suggestion used to be promoted to a DECLARED type, which DocumentClassifier
# treats as authoritative ground truth at 0.99 — auto-routing it and suppressing needsReview.
COVER_TEXT = ("Dear Sir,\nFurther to our discussion, we are pleased to confirm our continued "
              "engagement on this matter.\nKind regards,\nRelationship Office\n")
st, m6 = push_mail(mail_envelope(f"msg-{sfx}-6", f"MAIL-{sfx}-6",
                                 f"VALUATION REPORT — urgent — {ref2}",
                                 "Valuation report attached, please process immediately.",
                                 [{"filename": f"letter-{sfx}.txt", "contentType": "text/plain",
                                   "contentBase64": b64(COVER_TEXT)}]))
must(st, m6, "push mail 6 (sender claims a kind the content does not support)")
mail6_id = next((r.get("id") for r in (call("GET", "/origination/api/inbound-mail")[1] or [])
                 if r.get("messageId") == f"msg-{sfx}-6"), None)
row5 = mail_row(mail5_id) or {}
check("a mail naming SEVERAL deals is AMBIGUOUS, not filed against the first one",
      row5.get("matchedSubjectRef") is None
      and row5.get("matchBasis") == "AMBIGUOUS_MULTIPLE_REFERENCES", str(row5))

# ============================================================ 15. the accept gate (SoD)
print("\n== 15. The accept gate — SoD, and exactly as far as a hand upload goes ==")
st, sod = call("POST", f"/origination/api/inbound-mail/{mail1_id}/accept", {}, actor=MAIL_GATEWAY)
check("SoD: the mailbox account that DELIVERED the mail may not accept it -> 403 "
      "(forbiddenAutonomy, not a generic 400)", st == 403, f"HTTP {st} {sod}")
check("the refused accept left the mail RECEIVED and its attachment quarantined",
      (mail_row(mail1_id) or {}).get("status") == "RECEIVED"
      and (mail_attachments(mail1_id)[0] if mail_attachments(mail1_id) else {})
      .get("quarantined") is True, str(mail_row(mail1_id)))

st, accepted = call("POST", f"/origination/api/inbound-mail/{mail1_id}/accept",
                    {"documentKind": "VALUATION_REPORT", "note": "panel valuer, known sender"},
                    actor=CREDIT_OFFICER)
accepted = must(st, accepted, "accept mail 1")
check("a DIFFERENT named human may accept — status ACCEPTED, filed against the suggested deal",
      accepted.get("status") == "ACCEPTED" and accepted.get("acceptedReference") == ref,
      str(accepted))
promoted = accepted.get("promotedDocuments") or []
check("the quarantined attachment is promoted into the governed document lane",
      len(promoted) == 1 and promoted[0].get("documentId") and promoted[0].get("storedDocId"),
      str(promoted))
check("the promoted document is classified and its real text extracted",
      len(promoted) == 1 and promoted[0].get("classifiedType") == "VALUATION_REPORT"
      and promoted[0].get("extractionMethod"), str(promoted))
check("the deal's document list grew by exactly one",
      len(documents(ref)) == docs_before + 1, f"{docs_before} -> {len(documents(ref))}")
check("the attachment row records the promotion (no longer quarantined)",
      (mail_attachments(mail1_id)[0] if mail_attachments(mail1_id) else {})
      .get("quarantined") is False, str(mail_attachments(mail1_id)))
check("THE INVARIANT — accepting wrote NO figure: the market value is byte-identical",
      live_mv(ref, h_clean["id"]) == mv_clean_before,
      f"{mv_clean_before} -> {live_mv(ref, h_clean['id'])}")
check("accepting raised NO extraction and NO revaluation by itself — it reaches exactly the "
      "state a hand upload reaches and not one step further",
      len(extractions(ref)) == extractions_before and len(revaluations(ref)) == revals_before,
      f"{len(extractions(ref))}/{len(revaluations(ref))}")
aud = audit_for("Application", ref)
acc_events = [e for e in aud if e.get("eventType") == "INBOUND_MAIL_ACCEPTED"]
check("INBOUND_MAIL_ACCEPTED stamped HUMAN under the accepting human's own name",
      len(acc_events) == 1
      and all(e.get("actorType") == "HUMAN" and e.get("actor") == CREDIT_OFFICER
              for e in acc_events),
      str([(e.get("actorType"), e.get("actor")) for e in acc_events]))
st, twice = call("POST", f"/origination/api/inbound-mail/{mail1_id}/accept", {},
                 actor=f"someone.{sfx}")
check("accepting an already-accepted mail -> 409", st == 409, f"HTTP {st} {twice}")

# an override: the ambiguous mail is filed by a human against the deal THEY choose
st, override = call("POST", f"/origination/api/inbound-mail/{mail5_id}/accept",
                    {"reference": ref2, "promoteAttachments": False,
                     "note": "belongs to the second facility"}, actor=CREDIT_OFFICER)
override = must(st, override, "accept ambiguous mail with an explicit reference")
check("the human's explicit reference wins over the matcher's (which suggested nothing)",
      override.get("acceptedReference") == ref2, str(override))

# ===================== 15b. the sender's suggestion is never promoted to a declaration
print("\n== 15b. A sender's subject line is a SUGGESTION — only the accepting human can declare a kind ==")
row6 = mail_row(mail6_id) or {}
check("the sender's text DID produce a suggestion (so the control below is not vacuous)",
      row6.get("suggestedDocumentKind") not in (None, "", "None"), str(row6.get("suggestedDocumentKind")))
st, acc6 = call("POST", f"/origination/api/inbound-mail/{mail6_id}/accept",
                {"reference": ref2, "note": "accepted without naming a document kind"},
                actor=CREDIT_OFFICER)
acc6 = must(st, acc6, "accept mail 6 WITHOUT a documentKind")
prom6 = acc6.get("promotedDocuments") or acc6.get("promoted") or []
check("the attachment was promoted (so there is a classification to inspect)",
      len(prom6) >= 1, str(acc6)[:300])
doc6 = None
if prom6:
    st, docs2 = call("GET", f"/origination/api/applications/{ref2}/documents")
    doc6 = next((d for d in (docs2 or []) if d.get("id") == prom6[0].get("documentId")), None)
# THE ASSERTION. Pre-fix the declared type was the sender's suggestion; now nobody declared one.
check("NO declared type is recorded — the sender's suggestion was not promoted to a declaration",
      doc6 is not None and doc6.get("declaredType") in (None, ""),
      f"declaredType={(doc6 or {}).get('declaredType')!r}")
check("...so the classification is NOT the 0.99 'ground truth' a declared type would have forced",
      doc6 is not None and (doc6.get("classificationConfidence") or 0) < 0.99,
      f"{(doc6 or {}).get('classifiedType')} @ {(doc6 or {}).get('classificationConfidence')}")
# The routing-consequential classification is now attributed on the mail lane too.
st, aud2 = call("GET", f"/origination/api/audit/subject?type=Application&id={ref2}")
cls_ev = [e for e in (aud2 or []) if e.get("eventType") == "DOCUMENT_CLASSIFIED"
          and (e.get("detail") or {}).get("mailItemId") == mail6_id]
check("the mail-lane classification is on the trail (DOCUMENT_CLASSIFIED)",
      len(cls_ev) >= 1, str(sorted({e.get("eventType") for e in (aud2 or [])})))
check("...stamped SYSTEM/engine with modelCall false — this path reaches no model",
      all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine"
          and (e.get("detail") or {}).get("modelCall") is False for e in cls_ev),
      str([(e.get("actor"), e.get("actorType")) for e in cls_ev]))
check("...and it records that NO human declared the kind",
      all((e.get("detail") or {}).get("declaredByHuman") is False for e in cls_ev),
      str([(e.get("detail") or {}).get("declaredByHuman") for e in cls_ev]))

# ============================================================ 16. the figure DOES move — at the gate
print("\n== 16. The figure moves through the SAME human gate a hand upload uses ==")
doc_id = promoted[0].get("documentId") if promoted else None
st, ext = call("POST", f"/origination/api/collateral-intel/{ref}/extract",
               {"documentKind": "VALUATION_REPORT", "documentId": doc_id}, actor=ANALYST)
ext = must(st, ext, "extract from the promoted document")
check("the promoted mail attachment feeds the SAME extraction pipeline a hand upload does",
      ext.get("status") == "SUGGESTED" and ext.get("sourceDocumentId") == doc_id, str(ext))
check("the extraction is advisory", ext.get("advisory") is True, str(ext.get("advisory")))
# ATTRIBUTION, BOTH DIRECTIONS. Over-claiming (ai: on a run no model touched) and under-claiming
# (SYSTEM where a model really drafted) are the same defect, so the label and the trail are asserted
# to AGREE rather than either being pinned to a literal: with provider=none both read engine/SYSTEM,
# with a provider configured both read ai:/AI, and a mismatch in either direction fails.
ext_aud = [e for e in audit_for("Application", ref) if e.get("eventType") == "COLLATERAL_EXTRACTED"]
check("the trail's actorType matches its own modelCall observation on every extraction event",
      len(ext_aud) >= 1
      and all((str((e.get("detail") or {}).get("modelCall")).lower() == "true")
              == (e.get("actorType") == "AI") for e in ext_aud),
      str([(e.get("actorType"), (e.get("detail") or {}).get("modelCall")) for e in ext_aud]))
check("the extraction record's extractedBy label agrees with the trail "
      "(ai: only when a model really drafted it, engine: when none did)",
      len(ext_aud) >= 1
      and (str(ext.get("extractedBy", "")).startswith("ai:")
           == (ext_aud[0].get("actorType") == "AI")),
      f"{ext.get('extractedBy')} vs {ext_aud[0].get('actorType') if ext_aud else None}")
check("the extraction alone still writes no figure",
      live_mv(ref, h_clean["id"]) == mv_clean_before,
      f"{mv_clean_before} -> {live_mv(ref, h_clean['id'])}")
cols_before = len(call("GET", f"/origination/api/applications/{ref}/collaterals")[1] or [])
st, created = call("POST", f"/origination/api/collateral-intel/extractions/{ext['id']}/confirm",
                   {"marketValue": 72_000_000, "note": "confirmed from the e-mailed report"},
                   actor=CREDIT_OFFICER)
created = must(st, created, "confirm the extraction")
check("the human CONFIRM gate is what turns the e-mailed report into a real holding",
      created.get("id") is not None and abs(created.get("marketValue", 0) - 72_000_000) < 1,
      str(created))
cols_after = len(call("GET", f"/origination/api/applications/{ref}/collaterals")[1] or [])
check("exactly one new holding was materialised by the gate", cols_after == cols_before + 1,
      f"{cols_before} -> {cols_after}")
check("the four pre-existing holdings are byte-identical — the mail created, it did not overwrite",
      live_mv(ref, h_clean["id"]) == mv_clean_before
      and abs((live_mv(ref, h_down["id"]) or 0) - 40_000_000) < 1
      and abs((live_mv(ref, h_unbound["id"]) or 0) - 30_000_000) < 1,
      str([live_mv(ref, h_clean["id"]), live_mv(ref, h_down["id"]),
           live_mv(ref, h_unbound["id"])]))

# ============================================================ 17. the reject gate
print("\n== 17. The reject gate — a rejected mail stays on file as evidence it arrived ==")
st, rejected = call("POST", f"/origination/api/inbound-mail/{mail4_id}/reject",
                    {"note": "unknown sender, reference does not exist"}, actor=CREDIT_OFFICER)
rejected = must(st, rejected, "reject mail 4")
check("the mail is REJECTED and still on file",
      rejected.get("status") == "REJECTED" and rejected.get("reviewedBy") == CREDIT_OFFICER,
      str(rejected))
check("rejecting attached nothing to any deal",
      len(documents(ref)) == docs_before + 1, str(len(documents(ref))))
st, twice = call("POST", f"/origination/api/inbound-mail/{mail4_id}/reject", {},
                 actor=CREDIT_OFFICER)
check("re-rejecting -> 409", st == 409, f"HTTP {st} {twice}")
rejected_aud = audit_for("InboundMail", str(mail4_id))
rej_events = [e for e in rejected_aud if e.get("eventType") == "INBOUND_MAIL_REJECTED"]
check("INBOUND_MAIL_REJECTED is stamped HUMAN and filed against the mail (it names no deal)",
      len(rej_events) == 1
      and all(e.get("actorType") == "HUMAN" and e.get("actor") == CREDIT_OFFICER
              for e in rej_events),
      str([(e.get("actorType"), e.get("actor")) for e in rej_events]))

st, queue = call("GET", "/origination/api/inbound-mail?status=RECEIVED")
queue = must(st, queue, "review queue")
check("the review queue lists only RECEIVED mail",
      isinstance(queue, list) and len(queue) >= 1
      and all(m.get("status") == "RECEIVED" for m in queue), str(len(queue or [])))
st, deal_mail = call("GET", f"/origination/api/inbound-mail/deal/{ref}")
check("the deal's mail tab shows the mail filed against it",
      isinstance(deal_mail, list) and len(deal_mail) >= 1
      and any(m.get("id") == mail1_id for m in deal_mail), str(deal_mail))

# ============================================================ 17b. the mailbox PULL lane
# On a NEW deal (ref7), so the document / mail counts sections 12-17 pin on ref and ref2 are untouched.
print("\n== 17b. PULL — polling the simulated mailbox files ONE quarantined mail, and a re-poll is a replay ==")
ref7 = rated_deal("G" + sfx)
docs7_before = len(documents(ref7))
extr7_before = len(extractions(ref7))
reval7_before = len(revaluations(ref7))


def polled_mails(reference):
    st_, rows_ = call("GET", "/origination/api/inbound-mail")
    return [m for m in (rows_ or []) if str(m.get("messageId") or "").startswith(f"sim-{reference}-")]


st, pol = call("POST", f"/origination/api/inbound-mail/poll/{ref7}", actor=MAIL_GATEWAY)
pol = must(st, pol, "poll the simulated mailbox")
check("the poll is accepted as a NEW ingest (not a duplicate)",
      pol.get("accepted") is True and pol.get("duplicate") is False, str(pol))
pm = polled_mails(ref7)
check("exactly ONE mail is filed for the poll — RECEIVED, matched to the deal, from the simulated "
      "mailbox, delivered under the polling account",
      len(pm) == 1 and pm[0].get("status") == "RECEIVED" and pm[0].get("matchedSubjectRef") == ref7
      and pm[0].get("sourceVendor") == "simulated-mailbox" and pm[0].get("ingestedBy") == MAIL_GATEWAY,
      str(pm))
pm_atts = mail_attachments(pm[0]["id"]) if pm else []
check("its attachment is QUARANTINED — no governed document exists for it",
      len(pm_atts) == 1 and pm_atts[0].get("quarantined") is True
      and pm_atts[0].get("promotedDocumentId") is None, str(pm_atts))
check("THE INVARIANT on the PULL lane too — the poll created no document, no extraction and no "
      "revaluation on the deal",
      len(documents(ref7)) == docs7_before and len(extractions(ref7)) == extr7_before
      and len(revaluations(ref7)) == reval7_before,
      f"{docs7_before}/{extr7_before}/{reval7_before} -> "
      f"{len(documents(ref7))}/{len(extractions(ref7))}/{len(revaluations(ref7))}")
recv7 = [e for e in audit_for("Application", ref7) if e.get("eventType") == "INBOUND_MAIL_RECEIVED"
         and pm and (e.get("detail") or {}).get("mailItemId") == pm[0]["id"]]
check("the polled mail is on the deal's trail as SYSTEM/engine (no model on this lane)",
      len(recv7) == 1 and recv7[0].get("actorType") == "SYSTEM" and recv7[0].get("actor") == "engine",
      str([(e.get("actorType"), e.get("actor")) for e in recv7]))
st, pol2 = call("POST", f"/origination/api/inbound-mail/poll/{ref7}", actor=MAIL_GATEWAY)
pol2 = must(st, pol2, "re-poll the simulated mailbox")
check("a RE-poll the same day is a recognised replay and files no second mail",
      pol2.get("duplicate") is True and len(polled_mails(ref7)) == 1,
      f"dup={pol2.get('duplicate')} rows={len(polled_mails(ref7))}")

# ============================================================ 17c. promoteAttachments=false, with something to promote
print("\n== 17c. promoteAttachments=false on a mail that HAS an attachment keeps it in quarantine ==")
st, m8 = push_mail(mail_envelope(f"msg-{sfx}-8", f"MAIL-{sfx}-8", f"Valuation report — {ref7}",
                                 "Report attached for the file.",
                                 [{"filename": f"valuation-g-{sfx}.txt", "contentType": "text/plain",
                                   "contentBase64": b64(VAL_TEXT)}]))
must(st, m8, "push mail 8 (one attachment)")
mail8_id = next((r.get("id") for r in (call("GET", "/origination/api/inbound-mail")[1] or [])
                 if r.get("messageId") == f"msg-{sfx}-8"), None)
att8 = mail_attachments(mail8_id) if mail8_id else []
check("non-vacuity: the mail really carries one quarantined attachment to (not) promote",
      mail8_id is not None and (mail_row(mail8_id) or {}).get("attachmentCount") == 1
      and len(att8) == 1 and att8[0].get("quarantined") is True, str(att8))
docs7_mid = len(documents(ref7))
st, acc8 = call("POST", f"/origination/api/inbound-mail/{mail8_id}/accept",
                {"promoteAttachments": False, "note": "on file, but the report is not admitted"},
                actor=CREDIT_OFFICER)
acc8 = must(st, acc8, "accept mail 8 with promoteAttachments=false")
check("the mail is ACCEPTED onto the deal with NOTHING promoted",
      acc8.get("status") == "ACCEPTED" and acc8.get("acceptedReference") == ref7
      and acc8.get("promotedDocuments") == [], str(acc8))
att8 = mail_attachments(mail8_id)
check("the attachment is STILL quarantined — the reviewer's switch was honoured",
      len(att8) == 1 and att8[0].get("quarantined") is True and att8[0].get("promotedDocumentId") is None,
      str(att8))
check("the deal's document list did not grow", len(documents(ref7)) == docs7_mid,
      f"{docs7_mid} -> {len(documents(ref7))}")
check("a warning says the attachment was left in quarantine at the reviewer's instruction",
      len([w for w in (acc8.get("warnings") or []) if "left in quarantine" in w]) == 1,
      str(acc8.get("warnings")))

# ============================================================ 18. closing invariant
print("\n== 18. Closing invariant — deterministic figures byte-identical across the whole run ==")
det1 = det_snapshot(ref)
check("authoritative rating (modelGrade / finalGrade / PD) UNCHANGED by both inbound lanes",
      det1 is not None and det0 is not None
      and (det1["modelGrade"], det1["finalGrade"], det1["pd"])
      == (det0["modelGrade"], det0["finalGrade"], det0["pd"]), f"{det0} -> {det1}")
check("booked capital (RWA / capital required / applied risk weight) UNCHANGED",
      det1 is not None and det0 is not None
      and (det1["rwa"], det1["capitalRequired"], det1["appliedRiskWeight"])
      == (det0["rwa"], det0["capitalRequired"], det0["appliedRiskWeight"]), f"{det0} -> {det1}")
final = posture(ref)
check("the deal's charge posture still reports its coverage gap honestly at the end of the run",
      (final or {}).get("searchStatus") == "PARTIALLY_SEARCHED"
      and (final or {}).get("searchedHoldings") == 2
      and len([c for c in ((final or {}).get("caveats") or [])
               if "have NOT been searched" in c]) == 1, str(final))

print(f"\n== collateral inbound (mail + registry): {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
