#!/usr/bin/env python3
"""
Theme I — channel application intake (W3 lane a). Needs the shared stack (gateway :8080, PERMISSIVE as run-all.sh
ships it).

Setup: two run-unique API clients (ONLINE and PARTNER) registered with the e2e_client_credentials helpers
(maker-checker, a person owner), named on their channel's CHANNEL_INTAKE_POLICY (maker-checker). At exit the policies
and FIELD_POLICY COUNTERPARTY_ONBOARDING are restored to their shipped payloads (each checked), the run's two
NEGATIVE_LIST watch entries are retired (a new version that can match no name; checked), and the clients revoked. Any
abort — this suite's or a fixture's — is a FAIL and a non-zero exit (e2e_channel_intake.finish).

Asserts:
  * shipped state: CODE_VALUE/CHANNEL lists BRANCH first and as its ONLY default (the payload's `default`, and the wire
    answer's `isDefault` the New-deal form's CodeSelect pre-selects);
  * refusals write nothing (applications, counterparties and intake register rows counted, and the newest stored
    document id, before / after — every read strict): no X-Actor 400, a person 403, a system.* X-Actor 403, an
    apiclient.* X-Actor with no token refused at the gateway, BRANCH (no policy) 409, intake off 409, a jurisdiction out
    of scope 409, an unknown payload key 400, an over-long ref 400, a facilityType outside FACILITY_TYPE 400 naming it,
    FIELD_POLICY ORIGINATION_APPLICATION (the shipped collateralValue rule) 400 naming the field;
  * the platform's internal doors (ApiClientScopes.INTERNAL_ONLY, the seven channel entries, read from helix-auth's
    source): an API_CLIENT naming any of them is refused at registration (400 naming the FIRST internal entry the scope
    could reach, derived the way ApiClientScopes.internalOverlap derives it; nothing queued), and the channel token on the
    register, the documents verdict, the type correction and the adoption door is refused AT THE GATEWAY (403
    SCOPE_REFUSED naming the internal pattern), never by the service's own person-only gate alone;
  * a new customer lands as a PROSPECT, rmId null, createdBy the channel principal, PROSPECT_CREATED SYSTEM; the
    application is INTAKE with its channel and ref, APPLICATION_CREATED SYSTEM; documents are in the DMS with sha256
    and integrity, DOCUMENT_STORED SYSTEM; a person's multipart upload still stamps HUMAN; an EICAR document is
    quarantined and NOT_ACCEPTED;
  * replay: the same refs, nothing created, CHANNEL_INTAKE_REPLAYED; a changed payload says payloadDiffers; the same ref
    on another channel is a separate application;
  * matching: an identifier match attaches to the existing obligor and leaves it byte-identical; a name-only match does
    not link and is listed; two identifier matches are 409 with nothing created;
  * FIELD_POLICY COUNTERPARTY_ONBOARDING: a missing required field is 400 with the same body (all but its timestamp)
    matched or not, and nothing is written;
  * tipping-off: a negative-list prospect is accepted and its channel view has the same keys as a clean one, with no
    tipping-off words;
  * channel_intakes holds no name or identifier;
  * a cross-channel duplicate warns and records exactly one notice (to the RM of record, or the RM_HEAD route);
  * the pipeline filter, the PIPELINE dataset's sourceChannel dimension, legacy rows Not stated;
  * access: another channel's receipt 404 (same words as unknown); the register / verdict refused for the channel token
    and 200 for a person holding channel-intake-review; the verdict complete with no person verifying a document
    (owner decision 2026-12-22, item 14);
  * a bank person corrects a channel document's type (item 14): no X-Actor 400, no reason 400, unknown type 400, the
    channel token 403 at the gateway (SCOPE_REFUSED), a SERVICE principal 403, an AI_AGENT 403, a person without
    channel-intake-review 403, another application's document 404, same type 409 DOCUMENT_TYPE_UNCHANGED — each writing
    nothing; the declared and first types kept, the verdict (as answered and as read again) and the channel's receipt
    follow the corrected type, the application byte-identical;
  * a dropped channel prospect under the same customer ref — KYC VERIFIED and adopted before the drop — is reopened as a
    fresh draft (item 15) on the same counterparty: DRAFT, KYC NOT_STARTED, verifier and adopter cleared (the event keeps
    the prior KYC state and verifier); a dropped customer the negative list hits now, and a dropped record that is no
    longer a prospect (an OBLIGOR), each stay 409 INTAKE_COUNTERPARTY_CLOSED with nothing created and the SAME neutral
    body (no list, reason, record type, counterparty ref or name), the reason (NEGATIVE_LIST_HIT / NOT_A_PROSPECT) only
    on the bank's INTAKE_COUNTERPARTY_REFUSED event and nothing reopened;
  * obligor SoD: approval before adoption 403; adoption by a non-person 403, no reason 400, twice 409; the adopter's
    approval 403, a second person's 200;
  * ownership: ASSIGN 409 OWNER_NOT_RECORDED, a CLAIM decided by an RM head moves rmId, the intake never set rmId;
  * concurrency: two parallel deliveries create one application and one prospect.
"""
import base64
import copy
import json
import os
import re
import sys
import threading
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_client_credentials as CC  # noqa: E402

RUN = str(int(time.time() * 1000))[-8:]
MAKER, CHECKER = "master.maker", "master.checker"
RM, HEAD, ADOPTER, APPROVER, REVIEWER = "rm.user", "rm.head", "rm.user", "credit.head", "credit.officer"
JUR = "IN-RBI"
TTL = 6.5
PASS = FAIL = 0
ONLINE_ID, PARTNER_ID = f"e2e-chi-{RUN}-online", f"e2e-chi-{RUN}-partner"
ONLINE_P, PARTNER_P = "apiclient." + ONLINE_ID, "apiclient." + PARTNER_ID
SCOPES = ["POST /origination/api/intake/applications", "GET /origination/api/intake/*/*",
          "GET /decision/api/channel-decisions/*", "POST /decision/api/channel-decisions/*"]
EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
TIPPING = ["negative", "screening", "sanction", "kyc", "eligib", "rating", " rm", "rm.", "rmid"]
# The seven channel entries of helix-auth ApiClientScopes.INTERNAL_ONLY (W3 lane a): no API client may hold them.
CHANNEL_INTERNAL = ["* /counterparty/api/initiation/intake/**", "GET /origination/api/intake",
                    "GET /origination/api/applications/*/intake", "GET /origination/api/applications/*/channel-duplicates",
                    "POST /origination/api/applications/*/intake/documents/*/type",
                    "GET /decision/api/channel-decisions/*/readiness", "GET /decision/api/channel-decisions/*/record"]
# A person holding a recognised role outside first-line / credit / compliance (no channel-intake-review), and an
# AI_AGENT that also holds the reviewer's role (seeded once; a fixed key, so runs re-version one record).
OUTSIDER, AI_AGENT = CC.OWNER, "channel.review.agent"
WATCH_KEYS = []   # NEGATIVE_LIST keys this run approved, retired at exit


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:500]}")


def call(method, path, body=None, actor=None, token=None, headers=None):
    st, b, _ = CC.call(method, path, body, actor=actor, token=token, headers=headers)
    return st, b


def must(st, b, label, status=200):
    global FAIL
    if st != status:
        FAIL += 1
        print(f"  ERROR {label}: HTTP {st} {str(b)[:600]}")
        raise SystemExit(1)
    return b


def msg(b):
    return CC.msg(b)


def _count(module, name):
    v = getattr(module, name, 0)
    return int(v[0] if isinstance(v, list) else (v or 0))


def finish(main_fn, *modules):
    """The one failure path of every channel suite (review fix a-testhonesty-1). Runs main_fn; an abort from ANY helper —
    this module's must (SystemExit, counted here), e2e_client_credentials' must (sys.exit, counted nowhere), the knowledge
    harness's Abort, the auto-decision harness's PolicyRefused, an unexpected exception — is a FAIL line, and the exit is
    non-zero. Without it a refused setup step after a few PASS lines ended the suite with exit 0 and the regression
    reported it green with every later section unrun. The PASS / FAIL totals are summed over `modules` (the suite itself
    and every fixture module whose check / must it calls); with none given, this module alone."""
    aborted = None
    try:
        main_fn()
    except SystemExit as e:
        aborted = f"SystemExit({e.code})"
    except BaseException as e:  # noqa: BLE001 - H.Abort, PolicyRefused, a KeyError in a helper, a KeyboardInterrupt
        import traceback
        traceback.print_exc()
        aborted = f"{type(e).__name__}: {str(e)[:300]}"
    mods = []
    for m in (modules or (sys.modules[__name__],)):
        if m is not None and all(m is not x for x in mods):
            mods.append(m)
    passed = sum(_count(m, "PASS") for m in mods)
    failed = sum(_count(m, "FAIL") for m in mods)
    if aborted is not None:
        failed += 1
        print(f"  FAIL  the suite ran to completion  aborted: {aborted}")
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


def q(s):
    return urllib.parse.quote(str(s), safe="")


# ------------------------------------------------------------------ masters

def active(type_, key):
    st, rec = call("GET", f"/config/api/masters/{type_}/{key}", actor=RM)
    return rec if st == 200 and isinstance(rec, dict) else None


def put_master(type_, key, payload, why="e2e channel intake"):
    st, sub = call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "payload": payload, "comment": why},
                   actor=MAKER)
    sub = must(st, sub, f"submit {type_}/{key}")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=CHECKER)
    return must(st, ap, f"approve {type_}/{key}")


def seed_actor(key, display, roles):
    """An ACTOR_ROLE record (maker-checker, as the knowledge harness seeds one), through this suite's gateway, then
    every service's RBAC cache invalidated."""
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": key, "jurisdiction": None, "payload": {"displayName": display, "roles": roles}},
                   actor="config.admin")
    rec = must(st, rec, f"submit ACTOR_ROLE {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve ACTOR_ROLE {key}")
    for svc in ("counterparty", "origination", "risk", "decision", "limit", "workflow", "portfolio"):
        call("POST", f"/{svc}/api/governance/rbac/cache/invalidate", actor="config.admin")


def policy(principals, enabled=True, instant=False, required=("FINANCIAL_STATEMENT",), budget=5000):
    return {"intakeEnabled": enabled, "instantDecision": instant, "principals": list(principals),
            "jurisdictions": [JUR], "requiredDocuments": list(required), "decisionLatencyBudgetMs": budget,
            "maxDocuments": 5, "maxDocumentBytes": 5 * 1024 * 1024, "illustrative": True}


# ------------------------------------------------------------------ clients

TOKENS = {}
REGISTERED = set()   # API clients this run registered (approved), so revoke() knows which must answer 200
REVOKED = set()      # ...and those it has revoked since


def client(cid):
    CC.register(cid, SCOPES, owner=CC.OWNER)
    REGISTERED.add(cid)   # CC.register exits on a refused proposal or approval, so here the registration is approved
    st, b, _ = CC.issue(cid)
    secret = must(st, b, f"issue {cid}")["clientSecret"]
    end = time.time() + 40
    while True:
        st, t, _ = CC.token(cid, secret)
        if st == 200:
            TOKENS[cid] = t["access_token"]
            return t["access_token"]
        if time.time() > end:
            must(st, t, f"token {cid}")
        time.sleep(1)


def revoke(cid):
    """Revoke a client this run registered, and check it (review fix a-r4-5: the status used to be discarded, so a
    refused revocation left the channel client live with no FAIL). A client the run never registered — its client()
    stopped before the approval, so the setup already failed — has nothing to revoke and is not a second FAIL. Returns
    whether nothing is left live: True when revoked (200) or never registered."""
    if cid in REVOKED:
        print(f"  INFO  the API client {cid} was already revoked by this run")
        return True
    if cid not in REGISTERED:
        print(f"  INFO  the API client {cid} was never registered in this run, so there is nothing to revoke")
        return True
    st, b = call("POST", f"/config/api/api-clients/{cid}/revoke", {"reason": "e2e channel intake finished"},
                 actor=CC.OWNER)
    check(f"the API client {cid} is revoked (200)", st == 200, f"{st} {msg(b)}")
    if st == 200:
        REGISTERED.discard(cid)
        REVOKED.add(cid)
    return st == 200


# ------------------------------------------------------------------ intake

def b64(data):
    return base64.b64encode(data).decode()


FIN = b"Balance sheet FY2025\nRevenue 120000000\nEBITDA 18000000\nNet worth 45000000\nTotal assets 160000000\n"


def customer(name, **kw):
    c = {"legalName": name, "legalForm": "PRIVATE_LTD", "jurisdiction": JUR, "segment": "SME", "sector": "TEXTILES",
         "country": "IN"}
    c.update(kw)
    return c


def envelope(channel, ref, cust, docs=None, **app):
    payload = {"customer": cust, "facilityType": "TERM_LOAN", "requestedAmount": 25_000_000, "currency": "INR",
               "tenorMonths": 36, "purpose": "Capacity expansion", "collateralType": "PROPERTY",
               "collateralValue": 20_000_000, "secured": True}
    payload.update(app)
    if docs is None:
        docs = [{"fileName": "financial_statements_fy2025.txt", "declaredType": "FINANCIAL_STATEMENT",
                 "contentType": "text/plain", "contentBase64": b64(FIN)}]
    payload["documents"] = docs
    return {"source": "APPLICATION_INTAKE", "vendor": channel, "idempotencyKey": ref,
            "payloadVersion": "helix.intake/1", "payload": payload}


def deliver(env, token=None, actor=None):
    return call("POST", "/origination/api/intake/applications", env, actor=actor, token=token)


def counts():
    """(applications, counterparties, intake register rows, the newest stored document id). Review fix
    a-testhonesty-3: every read is strict — an unreadable one aborts (a FAIL), never a None that compares equal to the
    same failure after — and documents are compared by the newest stored id: the DMS list without a subject answers
    its newest 200 rows only, so their COUNT is pinned at 200 on any stack that holds more, while a new stored document
    always takes a higher id."""
    out = []
    for path, actor in (("/origination/api/applications", RM), ("/counterparty/api/counterparties", RM),
                        ("/origination/api/intake", REVIEWER), ("/origination/api/documents", RM)):
        st, b = call("GET", path, actor=actor)
        if st != 200 or not isinstance(b, list):
            must(st if st != 200 else None, b, f"counts: GET {path} answers a list")
        out.append(b)
    apps, cps, reg, docs = out
    newest = max((d.get("id") or 0 for d in docs if isinstance(d, dict)), default=0)
    return len(apps), len(cps), len(reg), newest


def no_ts(b):
    """A refusal body without its timestamp (the only field two identical refusals may differ in)."""
    return {k: v for k, v in b.items() if k not in ("timestamp", "path")} if isinstance(b, dict) else b


def internal_refused(st, b, pattern):
    """The gateway's own refusal of an API client on an internal-only door (review fix a-testhonesty-7): a service's
    person-only 403, or 'outside this API client's scopes', does not pass — only the INTERNAL_ONLY entry, named."""
    m = msg(b)
    return (st == 403 and m.startswith("SCOPE_REFUSED: ") and "is internal to the platform" in m
            and f"({pattern})" in m)


SCOPES_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                          "helix-auth", "src", "main", "java", "com", "helix", "auth", "ApiClientScopes.java")


def internal_only_entries():
    """helix-auth ApiClientScopes.INTERNAL_ONLY, in its order, read from the one source the server compiles (never a
    twin list here that could drift). None when the source cannot be read."""
    try:
        with open(SCOPES_SRC, encoding="utf-8") as f:
            lines = f.read().split("\n")
        start = next(i for i, ln in enumerate(lines) if "INTERNAL_ONLY = List.of(" in ln)
    except (OSError, StopIteration):
        return None
    out = []
    for ln in lines[start + 1:]:
        code = ln.strip()
        if code.startswith("//"):
            continue
        out += re.findall(r'"([^"\\]*)"', code)
        if code.endswith(");"):
            return out
    return None


def _scope_parts(s):
    meth, path = s.strip().split(" ")
    return (set() if meth == "*" else set(meth.split("|"))), path[1:].split("/")


def _allows(methods, m):
    return not methods or m in methods or (m == "HEAD" and "GET" in methods)


def _segments_overlap(a, i, b, j):
    a_end, b_end = i >= len(a), j >= len(b)
    if a_end and b_end:
        return True
    if not a_end and a[i] == "**":
        return not b_end
    if not b_end and b[j] == "**":
        return not a_end
    if a_end or b_end:
        return False
    if a[i] != "*" and b[j] != "*" and a[i] != b[j]:
        return False
    return _segments_overlap(a, i + 1, b, j + 1)


def first_internal_overlap(scope, entries):
    """The entry config's ApiClientService names when it refuses `scope`: ApiClientScopes.internalOverlap — the FIRST
    INTERNAL_ONLY entry some concrete request matches together with the scope (methods overlap and segments overlap,
    '*' one segment, '**' one or more). Review fix a-r3-6: a scope can overlap an EARLIER entry than its own (the
    type door's 'applications/*/…' overlaps 'applications/lifecycle/**'), and the server names that one."""
    sm, ss = _scope_parts(scope)
    for e in entries or []:
        im, iseg = _scope_parts(e)
        methods = (not sm or not im or any(_allows(im, m) for m in sm) or any(_allows(sm, m) for m in im))
        if methods and _segments_overlap(ss, 0, iseg, 0):
            return e.strip()
    return None


def watch_entry(key, value):
    put_master("NEGATIVE_LIST", key, {"type": "ENTITY", "value": value, "reason": "e2e watch entry"})
    WATCH_KEYS.append((key, value))


def restore_step(label, fn):
    """Review fix a-r3-7: ONE restore step, run whatever failed before it and robust to ANY exception. A refusal through
    must() raises SystemExit, which has already counted its FAIL; anything else (a URLError, a socket timeout, a KeyError
    in a helper) is a FAIL here. Either way every later restore, its snapshot check and the client revocation still run,
    and the suite still exits non-zero (finish sums this module's FAIL)."""
    try:
        fn()
    except SystemExit:
        pass
    except Exception as e:  # noqa: BLE001 - a transport error in a restore: a FAIL, and the next restore still runs
        check(label, False, repr(e))


def retire_watch_entries():
    """Review fix a-testhonesty-12: the run's watch entries are not left in force. The master engine has no retire act
    and the negative check reads every ACTIVE record whatever its payload says, so the retirement is a new approved
    version whose value can match no customer's name (never blank: a blank value is a substring of every name)."""
    for key, value in WATCH_KEYS:
        restore_step(f"the run's watch entry {key} is retired",
                     lambda key=key: put_master("NEGATIVE_LIST", key, {
                         "type": "ENTITY", "value": f"zz-retired-e2e-{key}-qx", "active": False,
                         "reason": "e2e: the run's watch entry is retired"}, "e2e: retire the run's watch entry"))

        def gone(key=key, value=value):
            st, recs = call("GET", "/config/api/masters/NEGATIVE_LIST", actor=RM)
            live = [r for r in (recs if st == 200 and isinstance(recs, list) else [])
                    if str(((r.get("payload") or {}).get("value"))).lower() == value.lower()]
            check(f"the run's watch entry {key} is no longer in force (no ACTIVE NEGATIVE_LIST record carries its name)",
                  st == 200 and isinstance(recs, list) and not live, f"{st} {live}")

        restore_step(f"the run's watch entry {key} is no longer in force (read)", gone)


def audit(svc, type_, sid):
    st, ev = call("GET", f"/{svc}/api/audit/subject?type={q(type_)}&id={q(sid)}", actor=RM)
    return ev if isinstance(ev, list) else []


def events(svc, type_, sid, event):
    return [e for e in audit(svc, type_, sid) if e.get("eventType") == event]


def cp_by_ref(ref):
    st, cp = call("GET", f"/counterparty/api/counterparties/by-reference/{q(ref)}", actor=RM)
    return cp if st == 200 else None


def app_of(ref):
    st, a = call("GET", f"/origination/api/applications/{q(ref)}", actor=RM)
    return a if st == 200 else None


def notice_to(subject, pred, seconds=25):
    """Exactly one CHANNEL_DUPLICATE notice on the subject, and its delivered notification satisfies pred."""
    end = time.time() + seconds
    rows, notes = [], []
    while time.time() < end:
        st, rows = call("GET", f"/origination/api/notifications/lifecycle-notices?subjectRef={q(subject)}"
                               "&eventType=CHANNEL_DUPLICATE", actor=RM)
        rows = rows if isinstance(rows, list) else []
        if len(rows) == 1 and rows[0].get("notificationIds"):
            notes = [call("GET", f"/origination/api/notifications/{i}", actor=RM)[1] for i in rows[0]["notificationIds"]]
            break
        time.sleep(1)
    ok = len(rows) == 1 and notes and all(isinstance(n, dict) and pred(n) for n in notes)
    if not ok:
        print("    notice rows:", str(rows)[:300], "notifications:", str(notes)[:300])
    return ok


def no_tipping(view, extra_words=()):
    text = json.dumps(view).lower()
    return [w for w in list(TIPPING) + [w.lower() for w in extra_words] if w in text]


CLOSED_BODY = [None]   # §6b's negative-list refusal, which §15's not-a-prospect refusal must equal


def closure_words(body, cp_ref, name):
    """What a closed-record refusal must never tell the channel (owner decision 2026-12-22, item 15): which list, which
    reason, what the record is, which counterparty, which customer."""
    text = json.dumps(body).lower()
    words = list(TIPPING) + ["negative_list", "not_a_prospect", "prospect", "obligor", "dropped", "discarded", "reopen",
                             cp_ref.lower(), name.lower()]
    return [w for w in words if w in text]


def main():
    seeded = {k: (active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload") for k in ("ONLINE", "PARTNER")}
    seeded_fp = (active("FIELD_POLICY", "COUNTERPARTY_ONBOARDING") or {}).get("payload")
    print("== 0. shipped state ==")
    values = ((active("CODE_VALUE", "CHANNEL") or {}).get("payload") or {}).get("values") or []
    check("CODE_VALUE/CHANNEL is seeded BRANCH · ONLINE · PARTNER · API · PORTAL, in that order",
          [v.get("code") for v in values] == ["BRANCH", "ONLINE", "PARTNER", "API", "PORTAL"], values)
    # Review fix a-testhonesty-9: the seed's `default: true` is what CodeSelect reads (as the wire's isDefault) to
    # pre-select a person's channel; without it a New-deal form opens with no channel and the deal is stored unstated.
    check("…BRANCH is its first value and its ONLY default (the seed's `default: true`)",
          bool(values) and values[0].get("code") == "BRANCH" and values[0].get("default") is True
          and [v.get("code") for v in values if v.get("default") is True] == ["BRANCH"], values)
    st, wire = call("GET", "/config/api/code-values/CHANNEL", actor=RM)
    wvals = (wire or {}).get("values") or [] if isinstance(wire, dict) else []
    check("…and the wire answer the New-deal form reads marks BRANCH, and only BRANCH, isDefault",
          st == 200 and [v.get("code") for v in wvals if v.get("isDefault") is True] == ["BRANCH"]
          and all(v.get("isDefault") in (True, None) for v in wvals), f"{st} {wire}")
    for k in ("ONLINE", "PARTNER", "API"):
        p = (active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload") or {}
        check(f"CHANNEL_INTAKE_POLICY/{k} ships OFF with no principals (ILLUSTRATIVE)",
              p.get("intakeEnabled") is False and p.get("instantDecision") is False and p.get("principals") == []
              and p.get("illustrative") is True, p)
    check("BRANCH has no channel intake policy", active("CHANNEL_INTAKE_POLICY", "BRANCH") is None)

    print("== 1. the policy's schema (maker-checker, validated at submit) ==")
    for bad, why in (({**policy([ONLINE_P]), "assignToRm": "rm.user"}, "an unknown key (assignToRm)"),
                     (policy(["rm.user"]), "a person as principal"),
                     (policy(["system.portal"]), "a system.* principal"),
                     (policy([ONLINE_P], required=("PAYSLIP",)), "a required document that is not a document type"),
                     (policy([ONLINE_P], budget=50), "a budget under 100 ms"),
                     ({**policy([ONLINE_P]), "maxDocuments": 0}, "a non-positive cap")):
        st, b = call("POST", "/config/api/masters/CHANNEL_INTAKE_POLICY", {"recordKey": "ONLINE", "payload": bad},
                     actor=MAKER)
        check(f"the policy refuses {why} (400)", st == 400, f"{st} {msg(b)}")

    try:
        tok_on = client(ONLINE_ID)
        tok_pa = client(PARTNER_ID)
        put_master("CHANNEL_INTAKE_POLICY", "ONLINE", policy([ONLINE_P], enabled=False))
        put_master("CHANNEL_INTAKE_POLICY", "PARTNER", policy([PARTNER_P]))
        seed_actor(AI_AGENT, "Channel intake review agent (e2e)", ["AI_AGENT", "CREDIT_OFFICER"])
        time.sleep(1)
        run(tok_on, tok_pa)
    finally:
        # Each restore step is attempted whatever failed before it (review fix a-r3-7: restore_step, robust to any
        # exception); a refused step has already counted its FAIL (must).
        print("== 99. restore ==")
        for k, p in seeded.items():
            if p is not None:
                restore_step(f"the shipped CHANNEL_INTAKE_POLICY {k} is restored",
                             lambda k=k, p=p: put_master("CHANNEL_INTAKE_POLICY", k, p, "e2e: restore the shipped policy"))

        def restore_fp():
            fp_now = (active("FIELD_POLICY", "COUNTERPARTY_ONBOARDING") or {}).get("payload")
            if seeded_fp is not None and fp_now != seeded_fp:
                put_master("FIELD_POLICY", "COUNTERPARTY_ONBOARDING", seeded_fp, "e2e: restore")
                time.sleep(TTL)   # the restored policy is in force before the next suite

        restore_step("the shipped FIELD_POLICY COUNTERPARTY_ONBOARDING is restored", restore_fp)
        restore_step("the run's watch entries are retired", retire_watch_entries)
        for cid in (ONLINE_ID, PARTNER_ID):
            restore_step(f"the API client {cid} is revoked", lambda cid=cid: revoke(cid))
        restore_step("the shipped ONLINE / PARTNER policies are back (read)", lambda: check(
            "the shipped ONLINE / PARTNER policies are back",
            all((active("CHANNEL_INTAKE_POLICY", k) or {}).get("payload") == p for k, p in seeded.items())))
        restore_step("the shipped FIELD_POLICY COUNTERPARTY_ONBOARDING is back (read)", lambda: check(
            "the shipped FIELD_POLICY COUNTERPARTY_ONBOARDING is back",
            seeded_fp is not None
            and (active("FIELD_POLICY", "COUNTERPARTY_ONBOARDING") or {}).get("payload") == seeded_fp, seeded_fp))


def run(tok_on, tok_pa):
    print("== 2. refusals write nothing ==")
    before = counts()
    env = envelope("ONLINE", f"ON-{RUN}-R", customer(f"Refused Looms {RUN} Pvt Ltd"))
    st, b = deliver(env, actor=None)
    check("no X-Actor (and no token) is 400", st == 400, f"{st} {msg(b)}")
    st, b = deliver(env, actor="rm.user")
    check("a person is 403 (people use the New-deal form)", st == 403 and "New-deal" in msg(b), f"{st} {msg(b)}")
    st, b = deliver(env, actor="system.portal")
    check("a system.* X-Actor is 403 (never a channel principal)", st == 403, f"{st} {msg(b)}")
    st, b = deliver(env, actor=ONLINE_P)
    check("an apiclient.* X-Actor without its token is refused at the gateway (401)", st == 401, f"{st} {msg(b)}")
    st, b = deliver(envelope("BRANCH", f"BR-{RUN}", customer(f"Branch Co {RUN}")), token=tok_on)
    check("BRANCH (a person's channel, no policy) is 409 CHANNEL_INTAKE_NOT_CONFIGURED",
          st == 409 and "CHANNEL_INTAKE_NOT_CONFIGURED" in msg(b), f"{st} {msg(b)}")
    st, b = deliver(envelope("PARTNER", f"PA-{RUN}-R", customer(f"Refused {RUN}")), token=tok_on)
    check("a principal not on the channel's policy is 403", st == 403, f"{st} {msg(b)}")
    st, b = deliver(env, token=tok_on)
    check("intake switched off is 409 CHANNEL_INTAKE_DISABLED", st == 409 and "CHANNEL_INTAKE_DISABLED" in msg(b),
          f"{st} {msg(b)}")
    put_master("CHANNEL_INTAKE_POLICY", "ONLINE", policy([ONLINE_P]))
    st, b = deliver(envelope("ONLINE", f"ON-{RUN}-J", customer(f"Gulf {RUN}", jurisdiction="BH-CBB")), token=tok_on)
    check("a jurisdiction outside the policy is 409 OUT_OF_SCOPE", st == 409 and "OUT_OF_SCOPE" in msg(b),
          f"{st} {msg(b)}")
    bad = copy.deepcopy(env)
    bad["payload"]["customer"]["dateOfBirth"] = "1980-01-01"
    st, b = deliver(bad, token=tok_on)
    check("an unknown payload key (an individual's data) is 400 naming it", st == 400 and "dateOfBirth" in msg(b),
          f"{st} {msg(b)}")
    st, b = deliver(envelope("ONLINE", "X" * 121, customer(f"Long {RUN}")), token=tok_on)
    check("an over-long external ref is 400 (never truncated)", st == 400 and "idempotencyKey" in msg(b),
          f"{st} {msg(b)}")
    bad = copy.deepcopy(env)
    bad["payloadVersion"] = "helix.intake/2"
    st, b = deliver(bad, token=tok_on)
    check("a wrong payloadVersion is 400", st == 400, f"{st} {msg(b)}")
    # Review fix a-testhonesty-4: the code-list and the application form's FIELD_POLICY, each refused before anything
    # is written (the COUNTERPARTY_ONBOARDING policy is §7's).
    mid = counts()
    st, b = deliver(envelope("ONLINE", f"ON-{RUN}-FT", customer(f"Code List {RUN} Pvt Ltd"),
                             facilityType="MAGIC_CARPET_LOAN"), token=tok_on)
    check("a facilityType outside the FACILITY_TYPE list is 400 naming the field and the value, nothing written",
          st == 400 and "facilityType" in msg(b) and "MAGIC_CARPET_LOAN" in msg(b) and "FACILITY_TYPE" in msg(b)
          and counts() == mid, f"{st} {msg(b)}")
    oa = (active("FIELD_POLICY", "ORIGINATION_APPLICATION") or {}).get("payload") or {}
    rule = next((f for f in oa.get("fields") or [] if f.get("field") == "collateralValue"), {})
    check("FIELD_POLICY ORIGINATION_APPLICATION holds the shipped collateralValue rule (required when collateralType)",
          (rule.get("requiredWhen") or {}).get("field") == "collateralType"
          and str(rule.get("requiredSeverity") or "ERROR").upper() == "ERROR", rule)
    st, b = deliver(envelope("ONLINE", f"ON-{RUN}-FA", customer(f"Form Rule {RUN} Pvt Ltd"), collateralType="PROPERTY",
                             collateralValue=None), token=tok_on)
    check("FIELD_POLICY ORIGINATION_APPLICATION is enforced on the intake: 400 naming the field, nothing written",
          st == 400 and msg(b).startswith("Field policy [ORIGINATION_APPLICATION]: ") and "is required" in msg(b)
          and str(rule.get("label") or "collateralValue") in msg(b) and counts() == mid, f"{st} {msg(b)}")
    check("none of the refusals wrote an application, counterparty, intake or document", counts() == before,
          f"{before} -> {counts()}")

    print("== 3. a new customer through ONLINE ==")
    name = f"Channel Weavers {RUN} Pvt Ltd"
    ref = f"ON-{RUN}-1"
    eicar = {"fileName": "kyc_scan.pdf", "declaredType": "KYC_ID", "contentType": "application/pdf",
             "contentBase64": b64(EICAR)}
    fin = {"fileName": "financial_statements_fy2025.txt", "declaredType": "FINANCIAL_STATEMENT",
           "contentType": "text/plain", "contentBase64": b64(FIN)}
    env1 = envelope("ONLINE", ref, customer(name, pan=f"AAACW{RUN[-4:]}K", customerExternalRef=f"CUST-{RUN}-1"),
                    docs=[fin, eicar])
    st, a1 = deliver(env1, token=tok_on)
    a1 = must(st, a1, "deliver ONLINE intake")
    view = a1["channelView"]
    app_ref = view["applicationRef"]
    check("the answer is an Ingestion.Result (accepted, not a duplicate) with a channel view",
          a1["result"].get("accepted") is True and a1["duplicate"] is False and a1["payloadDiffers"] is False, a1)
    app = app_of(app_ref)
    check("the application is INTAKE with source channel ONLINE and the channel's ref",
          app and app["status"] == "INTAKE" and app["sourceChannel"] == "ONLINE" and app["sourceExternalRef"] == ref,
          app)
    cp = cp_by_ref(app["counterpartyRef"])
    check("the customer is a new PROSPECT: rmId null, createdBy the channel principal, its channel and ref recorded",
          cp and cp["recordType"] == "PROSPECT" and cp.get("rmId") is None and cp.get("createdBy") == ONLINE_P
          and cp.get("sourceChannel") == "ONLINE" and cp.get("sourceExternalRef") == f"CUST-{RUN}-1", cp)
    pc = events("counterparty", "Counterparty", cp["reference"], "PROSPECT_CREATED")
    check("PROSPECT_CREATED is SYSTEM under the channel principal",
          len(pc) == 1 and pc[0].get("actorType") == "SYSTEM" and pc[0].get("actor") == ONLINE_P, pc)
    ac = events("origination", "Application", app_ref, "APPLICATION_CREATED")
    check("APPLICATION_CREATED is SYSTEM under the channel principal",
          len(ac) == 1 and ac[0].get("actorType") == "SYSTEM" and ac[0].get("actor") == ONLINE_P, ac)
    du = events("origination", "Application", app_ref, "DOCUMENT_UPLOADED")
    check("DOCUMENT_UPLOADED is SYSTEM for both delivered documents",
          len(du) == 2 and all(e.get("actorType") == "SYSTEM" for e in du), du)
    docs = {d["declaredType"]: d for d in view["documents"]}
    check("the channel sees the financial statement RECEIVED and the EICAR document NOT_ACCEPTED",
          docs.get("FINANCIAL_STATEMENT", {}).get("status") == "RECEIVED"
          and docs.get("KYC_ID", {}).get("status") == "NOT_ACCEPTED", view["documents"])
    check("the channel view's document entries carry no forensic detail",
          all(set(d) == {"documentId", "declaredType", "status"} for d in view["documents"]), view["documents"])
    check("status RECEIVED (the required financial statement is held)",
          view["status"] == "RECEIVED" and view["documentsRequired"] == [], view)
    st, verdict = call("GET", f"/origination/api/applications/{q(app_ref)}/intake", actor=REVIEWER)
    stored = [d.get("storedDocId") for d in (verdict or {}).get("documents", [])]
    for sid in stored:
        st, integ = call("GET", f"/origination/api/documents/{sid}/integrity", actor=REVIEWER)
        ds = events("origination", "StoredDocument", str(sid), "DOCUMENT_STORED")
        check(f"stored document #{sid}: sha256 + integrity read, DOCUMENT_STORED SYSTEM",
              st == 200 and ds and ds[0].get("actorType") == "SYSTEM"
              and len(str((ds[0].get("detail") or {}).get("sha256", ""))) == 64, f"{st} {integ} {ds}")
    st, integ = call("GET", f"/origination/api/documents/{stored[1]}/integrity", actor=REVIEWER)
    check("the EICAR document is QUARANTINED by the integrity scan",
          st == 200 and "QUARANTIN" in json.dumps(integ).upper(), integ)
    # a person's multipart upload is unchanged (HUMAN)
    import urllib.request
    boundary = "----helixe2e" + RUN
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"bank_statement.txt\"\r\n"
            f"Content-Type: text/plain\r\n\r\nBank statement April\r\n--{boundary}--\r\n").encode()
    st, txt, _ = CC.raw("POST", f"/origination/api/applications/{q(app_ref)}/documents/upload?declaredType=BANK_STATEMENT",
                        body, {"Content-Type": f"multipart/form-data; boundary={boundary}", "X-Actor": "analyst.user"})
    du2 = events("origination", "Application", app_ref, "DOCUMENT_UPLOADED")
    human = [e for e in du2 if e.get("actorType") == "HUMAN"]
    check("a person's multipart upload still stamps DOCUMENT_UPLOADED HUMAN", st == 200 and len(human) == 1,
          f"{st} {txt[:200]} {du2}")

    print("== 3b. a bank person corrects a channel document's type (owner decision 2026-12-22) ==")
    tref = f"ON-{RUN}-T"
    mislabelled = {"fileName": "statement_april.txt", "declaredType": "BANK_STATEMENT", "contentType": "text/plain",
                   "contentBase64": b64(b"Bank statement April: opening balance, credits, debits, closing balance")}
    st, t1 = deliver(envelope("ONLINE", tref, customer(f"Relabel Mills {RUN} Pvt Ltd"), docs=[mislabelled]),
                     token=tok_on)
    t1 = must(st, t1, "a delivery whose only document is not the required type")
    tapp = t1["channelView"]["applicationRef"]
    st, tv = call("GET", f"/origination/api/applications/{q(tapp)}/intake", actor=REVIEWER)
    tdoc = (tv.get("documents") or [{}])[0]
    tid, first_type = tdoc.get("documentId"), tdoc.get("classifiedType")
    check("before the correction the channel reads INFORMATION_REQUIRED naming FINANCIAL_STATEMENT",
          t1["channelView"]["status"] == "INFORMATION_REQUIRED"
          and t1["channelView"]["documentsRequired"] == ["FINANCIAL_STATEMENT"] and first_type != "FINANCIAL_STATEMENT",
          t1["channelView"])
    path = f"/origination/api/applications/{q(tapp)}/intake/documents/{tid}/type"
    fix = {"documentType": "FINANCIAL_STATEMENT", "reason": "e2e: the file is the audited financial statement"}
    tapp_before = app_of(tapp)

    def correction_state():
        """What a refused correction must leave as it was: the intake register's documents, the stored type, the trail."""
        st_v, v = call("GET", f"/origination/api/applications/{q(tapp)}/intake", actor=REVIEWER)
        st_d, ds = call("GET", f"/origination/api/applications/{q(tapp)}/documents", actor=RM)
        return (st_v, json.dumps((v or {}).get("documents") if isinstance(v, dict) else v, sort_keys=True),
                st_d, json.dumps(sorted((d.get("id"), d.get("classifiedType")) for d in ds) if isinstance(ds, list) else ds),
                len(events("origination", "Application", tapp, "INTAKE_DOCUMENT_TYPE_CORRECTED")))

    untouched = correction_state()
    # Owner decision 2026-12-22, item 14: each gate of the correction, each refusing with nothing written.
    st, b = call("POST", path, fix, actor=None)
    check("a correction without X-Actor is 400", st == 400 and "X-Actor" in msg(b), f"{st} {msg(b)}")
    st, b = call("POST", path, {"documentType": "FINANCIAL_STATEMENT"}, actor=REVIEWER)
    check("a correction without a reason is 400", st == 400 and "reason" in msg(b).lower(), f"{st} {msg(b)}")
    st, b = call("POST", path, {"documentType": "FINANCIAL_STATEMENT", "reason": "   "}, actor=REVIEWER)
    check("a blank reason is 400", st == 400 and "reason" in msg(b).lower(), f"{st} {msg(b)}")
    st, b = call("POST", path, {"documentType": "NOT_A_TYPE", "reason": "x"}, actor=REVIEWER)
    check("an unknown document type is 400 naming it", st == 400 and "NOT_A_TYPE" in msg(b), f"{st} {msg(b)}")
    st, b = call("POST", path, fix, token=tok_on)
    check("the channel token cannot correct a type: refused AT THE GATEWAY (403 SCOPE_REFUSED, internal-only)",
          internal_refused(st, b, "POST /origination/api/applications/*/intake/documents/*/type"), f"{st} {msg(b)}")
    st, b = call("POST", path, fix, actor="system.bot")
    check("a SERVICE principal cannot correct a type (403)", st == 403, f"{st} {msg(b)}")
    st, b = call("POST", path, fix, actor=AI_AGENT)
    check("an AI_AGENT (holding the reviewer's role) cannot correct a type (403 naming the principal kind)",
          st == 403 and "AI_AGENT" in msg(b), f"{st} {msg(b)}")
    st, b = call("POST", path, fix, actor=OUTSIDER)
    check("a person without channel-intake-review cannot correct a type (403)", st == 403, f"{st} {msg(b)}")
    st, b = call("POST", f"/origination/api/applications/{q(app_ref)}/intake/documents/{tid}/type", fix, actor=REVIEWER)
    check("a document of another application is 404", st == 404, f"{st} {msg(b)}")
    st, b = call("POST", path, {"documentType": first_type, "reason": "same"}, actor=REVIEWER)
    check("a correction to the type it already has is 409 DOCUMENT_TYPE_UNCHANGED",
          st == 409 and "DOCUMENT_TYPE_UNCHANGED" in msg(b), f"{st} {msg(b)}")
    check("…and no refused correction wrote anything (register, stored type, trail)", correction_state() == untouched,
          f"{untouched} -> {correction_state()}")
    st, b = call("POST", path, fix, actor=REVIEWER)
    check("a bank person holding channel-intake-review corrects it, with the reason",
          st == 200 and b.get("correctedType") == "FINANCIAL_STATEMENT" and b.get("correctedBy") == REVIEWER
          and b.get("correctionReason") == fix["reason"], f"{st} {b}")
    check("the channel's declared type and the first classification are kept beside it",
          b.get("declaredType") == "BANK_STATEMENT" and b.get("originalClassifiedType") == first_type, b)
    check("the documents verdict follows the corrected type (complete)",
          (b.get("documentsVerdict") or {}).get("complete") is True, b.get("documentsVerdict"))
    st, tv2 = call("GET", f"/origination/api/applications/{q(tapp)}/intake", actor=REVIEWER)
    st_d, tdocs = call("GET", f"/origination/api/applications/{q(tapp)}/documents", actor=RM)
    check("…read again: the verdict is complete with nothing missing, and the stored document is FINANCIAL_STATEMENT",
          st == 200 and tv2.get("complete") is True and tv2.get("missing") == [] and st_d == 200
          and [d.get("classifiedType") for d in tdocs if d.get("id") == tid] == ["FINANCIAL_STATEMENT"],
          f"{st} {tv2} | {st_d} {tdocs}")
    st, rc = call("GET", f"/origination/api/intake/ONLINE/{q(tref)}", token=tok_on)
    check("the channel's receipt now reads RECEIVED, and still shows the type the channel declared",
          st == 200 and rc.get("status") == "RECEIVED" and rc["documents"][0]["declaredType"] == "BANK_STATEMENT"
          and set(rc["documents"][0]) == {"documentId", "declaredType", "status"}, f"{st} {rc}")
    ev = events("origination", "Application", tapp, "INTAKE_DOCUMENT_TYPE_CORRECTED")
    check("INTAKE_DOCUMENT_TYPE_CORRECTED is HUMAN, naming from / to / reason",
          len(ev) == 1 and ev[0].get("actorType") == "HUMAN" and ev[0].get("actor") == REVIEWER
          and (ev[0].get("detail") or {}).get("to") == "FINANCIAL_STATEMENT"
          and (ev[0].get("detail") or {}).get("reason") == fix["reason"], ev)
    # The correction writes the intake row and the document, never the application: byte-identical, updatedAt included.
    tapp_after = app_of(tapp)
    check("the application itself is byte-identical after the correction", tapp_before is not None
          and json.dumps(tapp_after, sort_keys=True) == json.dumps(tapp_before, sort_keys=True),
          f"{tapp_before} -> {tapp_after}")

    print("== 4. replay, changed payload, another channel ==")
    before = counts()
    st, r = deliver(env1, token=tok_on)
    check("a replay answers the first intake (duplicate, same refs) and creates nothing",
          st == 200 and r["duplicate"] is True and r["channelView"]["applicationRef"] == app_ref
          and r["payloadDiffers"] is False and counts() == before, f"{st} {r}")
    check("CHANNEL_INTAKE_REPLAYED is on the trail",
          len(events("origination", "Application", app_ref, "CHANNEL_INTAKE_REPLAYED")) >= 1)
    env1b = copy.deepcopy(env1)
    env1b["payload"]["requestedAmount"] = 99_000_000
    st, r = deliver(env1b, token=tok_on)
    check("a replay with a changed payload says payloadDiffers and applies nothing",
          st == 200 and r["duplicate"] is True and r["payloadDiffers"] is True and counts() == before
          and app_of(app_ref)["requestedAmount"] == 25_000_000, f"{st} {r}")
    st, p1 = deliver(envelope("PARTNER", ref, customer(f"Partner Spinners {RUN} Ltd")), token=tok_pa)
    p1 = must(st, p1, "the same ref on PARTNER")
    check("the same ref on another channel is a separate application",
          p1["channelView"]["applicationRef"] != app_ref and p1["duplicate"] is False, p1)

    print("== 5. access ==")
    st, r1 = call("GET", f"/origination/api/intake/ONLINE/{q(ref)}", token=tok_on)
    check("the channel reads its own receipt", st == 200 and r1["applicationRef"] == app_ref, f"{st} {r1}")
    st, r2 = call("GET", f"/origination/api/intake/ONLINE/{q(ref)}", token=tok_pa)
    st3, r3 = call("GET", f"/origination/api/intake/ONLINE/NOPE-{RUN}", token=tok_on)
    check("another channel's receipt is 404 with the same words as an unknown ref",
          st == 404 and st3 == 404 and msg(r2) == msg(r3), f"{st} {msg(r2)} | {st3} {msg(r3)}")
    # Review fix a-testhonesty-7: refused AT THE GATEWAY as internal-only — the service's own person-only 403 would also
    # answer a SERVICE principal, so a bare 403 could not tell a dropped INTERNAL_ONLY entry from a kept one.
    st, b = call("GET", "/origination/api/intake", token=tok_on)
    check("the register is refused for the channel token at the gateway (403 SCOPE_REFUSED, internal-only)",
          internal_refused(st, b, "GET /origination/api/intake"), f"{st} {msg(b)}")
    st, b = call("GET", f"/origination/api/applications/{q(app_ref)}/intake", token=tok_on)
    check("the documents verdict is refused for the channel token at the gateway (403 SCOPE_REFUSED, internal-only)",
          internal_refused(st, b, "GET /origination/api/applications/*/intake"), f"{st} {msg(b)}")
    st, b = call("GET", f"/origination/api/applications/{q(app_ref)}/channel-duplicates", token=tok_on)
    check("channel-duplicates is refused for the channel token at the gateway (403 SCOPE_REFUSED, internal-only)",
          internal_refused(st, b, "GET /origination/api/applications/*/channel-duplicates"), f"{st} {msg(b)}")
    # Review fix a-r3-6: the validator names the FIRST INTERNAL_ONLY entry the scope overlaps
    # (ApiClientScopes.internalOverlap), which for the type door is the earlier lifecycle write wildcard. The expected
    # entry is derived from the list the server compiles, in its order; the scope's own entry must also be on it.
    internal = internal_only_entries()
    check("helix-auth ApiClientScopes.INTERNAL_ONLY was read from source and holds the seven channel entries",
          internal is not None and all(s in internal for s in CHANNEL_INTERNAL),
          SCOPES_SRC if internal is None else [s for s in CHANNEL_INTERNAL if s not in internal])
    for i, scope in enumerate(CHANNEL_INTERNAL):
        cid = f"e2e-chi-{RUN}-int{i}"
        named = first_internal_overlap(scope, internal)
        st, b = CC.register(cid, [scope], owner=CC.OWNER, checker=None)
        st_p, pend = call("GET", "/config/api/masters/queue/pending", actor="config.checker")
        queued = [r for r in (pend if isinstance(pend, list) else []) if r.get("recordKey") == cid]
        check(f"an API_CLIENT granted '{scope}' is refused at registration (400 naming the first internal entry it "
              f"could reach, '{named}'), nothing queued",
              named is not None and st == 400 and f"scope '{scope}' could reach '{named}'" in msg(b)
              and st_p == 200 and not queued, f"{st} {msg(b)} | {st_p} {queued}")
    st, b = call("GET", "/origination/api/intake", actor="system.batch")
    check("the register is 403 for a SERVICE X-Actor", st == 403, f"{st} {msg(b)}")
    st, reg = call("GET", "/origination/api/intake", actor=REVIEWER)
    check("the register is 200 for a person holding channel-intake-review",
          st == 200 and any(r.get("applicationRef") == app_ref for r in reg), f"{st}")
    st, b = call("GET", f"/origination/api/applications/{q(app_ref)}/intake", actor=REVIEWER)
    # Owner decision 2026-12-22 (item 14; reverses review fix a-governance-2): a channel document counts without a
    # person — the delivered financial statement meets the required type with nobody verifying it.
    st_d, held_docs = call("GET", f"/origination/api/applications/{q(app_ref)}/documents", actor=RM)
    check("the documents verdict is 200 for that person and complete with no person verifying the documents",
          st == 200 and b.get("complete") is True and b.get("missing") == [] and "awaitingVerification" not in b
          and st_d == 200 and len(held_docs or []) >= 1 and not any(d.get("verified") for d in held_docs),
          f"{st} {b} | {st_d} {held_docs}")
    st, b = call("GET", "/origination/api/intake", actor=CC.OWNER)
    check("a person recognised only outside first-line / credit / compliance is refused the register (403)",
          st == 403, f"{st} {msg(b)}")

    print("== 6. matching ==")
    obligor = must(*call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Known Mills {RUN} Ltd", "legalForm": "PRIVATE_LTD", "jurisdiction": JUR, "segment": "SME",
        "sector": "TEXTILES", "country": "IN", "pan": f"AAACK{RUN[-4:]}M", "listedEntity": False,
        "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False, "rmId": RM}, actor=RM), "an existing obligor")
    snap = cp_by_ref(obligor["reference"])
    st, m1 = deliver(envelope("ONLINE", f"ON-{RUN}-M1", customer("A different trading name " + RUN,
                                                                  pan=f"AAACK{RUN[-4:]}M")), token=tok_on)
    m1 = must(st, m1, "identifier match")
    mapp = app_of(m1["channelView"]["applicationRef"])
    after = cp_by_ref(obligor["reference"])
    for k in ("updatedAt", "lastActivityAt"):
        snap.pop(k, None)
        after.pop(k, None)
    check("an identifier match attaches to the existing obligor", mapp["counterpartyRef"] == obligor["reference"], mapp)
    check("…and leaves its record byte-identical", after == snap, f"{snap} -> {after}")
    st, m2 = deliver(envelope("ONLINE", f"ON-{RUN}-M2", customer(f"Known Mills {RUN} Ltd")), token=tok_on)
    m2 = must(st, m2, "name-only match")
    napp = app_of(m2["channelView"]["applicationRef"])
    st, reg = call("GET", "/origination/api/intake", actor=REVIEWER)
    row = next((r for r in reg if r.get("applicationRef") == napp["reference"]), {})
    check("a name-only match does not link: a new prospect, the obligor listed as a possible duplicate",
          napp["counterpartyRef"] != obligor["reference"] and obligor["reference"] in (row.get("possibleDuplicates") or [])
          and row.get("matchKind") == "NEW_PROSPECT", row)
    must(*call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Twin A {RUN} Ltd", "jurisdiction": JUR, "segment": "SME", "sector": "TEXTILES", "country": "IN",
        "pan": f"AAACT{RUN[-4:]}Q", "listedEntity": False, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": RM}, actor=RM), "twin A")
    st, twinb = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Twin B {RUN} Ltd", "jurisdiction": JUR, "segment": "SME", "sector": "TEXTILES", "country": "IN",
        "cin": f"U17100MH2010PTC{RUN[-6:]}", "listedEntity": False, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": RM}, actor=RM)
    before = counts()
    st, b = deliver(envelope("ONLINE", f"ON-{RUN}-M3", customer(f"Ambiguous {RUN}", pan=f"AAACT{RUN[-4:]}Q",
                                                                 cin=f"U17100MH2010PTC{RUN[-6:]}")), token=tok_on)
    check("two identifier matches are 409 INTAKE_COUNTERPARTY_AMBIGUOUS with nothing created",
          st == 409 and "INTAKE_COUNTERPARTY_AMBIGUOUS" in msg(b) and counts() == before,
          f"{st} {msg(b)} {before} {counts()}")

    print("== 6b. a dropped channel prospect is reopened (owner decision 2026-12-22) ==")
    rv_ref = f"REV-{RUN}"
    st, r1 = deliver(envelope("ONLINE", f"ON-{RUN}-R1", customer(f"Revive Looms {RUN} Ltd", customerExternalRef=rv_ref)),
                     token=tok_on)
    r1 = must(st, r1, "a customer to drop")
    rcp = cp_by_ref(app_of(r1["channelView"]["applicationRef"])["counterpartyRef"])
    must(*call("POST", f"/counterparty/api/initiation/intake/{rcp['id']}/adopt", {"reason": "e2e: first look"},
               actor=ADOPTER), "adopt before the drop")
    # The customer checks are run (and signed off) BEFORE the drop, so the reopening's reset of them is observable: a
    # reopened draft whose KYC was never verified would read NOT_STARTED whether or not the reopen reset anything.
    must(*call("PUT", f"/counterparty/api/counterparties/{rcp['id']}/profile",
               {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"},
               actor=ADOPTER), "the borrower profile before the CDD sign-off")
    must(*call("POST", f"/counterparty/api/counterparties/{rcp['id']}/kyc/verify", actor="compliance.officer"),
         "CDD sign-off before the drop")
    pre = cp_by_ref(rcp["reference"])
    check("before the drop: adopted, KYC VERIFIED by a second person",
          pre.get("intakeAdoptedBy") == ADOPTER and pre.get("kycStatus") == "VERIFIED"
          and pre.get("verifiedBy") == "compliance.officer", pre)
    must(*call("POST", f"/counterparty/api/initiation/prospects/{rcp['id']}/decision",
               {"proceed": False, "reason": "e2e: customer went quiet"}, actor=ADOPTER), "drop")
    check("the prospect is DROPPED", cp_by_ref(rcp["reference"])["lifecycleStatus"] == "DROPPED")
    before = counts()
    st, r2 = deliver(envelope("ONLINE", f"ON-{RUN}-R2", customer(f"Revive Looms {RUN} Ltd", customerExternalRef=rv_ref)),
                     token=tok_on)
    r2 = must(st, r2, "the same customer ref after the drop")
    rapp = app_of(r2["channelView"]["applicationRef"])
    again = cp_by_ref(rcp["reference"])
    check("the new application attaches to the SAME counterparty (no second prospect)",
          rapp["counterpartyRef"] == rcp["reference"] and counts()[1] == before[1],
          f"{rapp.get('counterpartyRef')} {before} {counts()}")
    check("it is reopened as a fresh draft: DRAFT, no drop reason, no adopter, KYC NOT_STARTED, no verifier",
          again["lifecycleStatus"] == "DRAFT" and not again.get("droppedReason") and not again.get("intakeAdoptedBy")
          and again.get("kycStatus") == "NOT_STARTED" and not again.get("verifiedBy"), again)
    ev = events("counterparty", "Counterparty", rcp["reference"], "INTAKE_PROSPECT_REOPENED")
    check("INTAKE_PROSPECT_REOPENED is SYSTEM and keeps the prior status, reason, adopter, KYC state and verifier",
          len(ev) == 1 and ev[0].get("actorType") == "SYSTEM"
          and (ev[0].get("detail") or {}).get("priorLifecycleStatus") == "DROPPED"
          and (ev[0].get("detail") or {}).get("priorDroppedReason") == "e2e: customer went quiet"
          and (ev[0].get("detail") or {}).get("priorAdoptedBy") == ADOPTER
          and (ev[0].get("detail") or {}).get("priorKycStatus") == "VERIFIED"
          and (ev[0].get("detail") or {}).get("priorVerifiedBy") == "compliance.officer", ev)
    check("…and the reopened record keeps its identity (reference, record type PROSPECT, channel and customer ref)",
          again.get("id") == rcp["id"] and again.get("recordType") == "PROSPECT"
          and again.get("sourceChannel") == "ONLINE" and again.get("sourceExternalRef") == rv_ref, again)
    st, b = call("POST", f"/counterparty/api/initiation/prospects/{rcp['id']}/approve", actor=APPROVER)
    check("the reopened prospect needs adoption again before approval (403 naming adoption)",
          st == 403 and "adopt" in msg(b).lower(), f"{st} {msg(b)}")
    check("the channel's answer for a reopened customer has the keys of any other",
          sorted(r2["channelView"]) == sorted(r1["channelView"]) and "reopen" not in str(r2).lower(), r2)
    barred = f"Barred Weaves {RUN}"
    watch_entry(f"e2e-chi-rv-{RUN}", barred)
    st, x1 = deliver(envelope("ONLINE", f"ON-{RUN}-R3", customer(barred + " Ltd", customerExternalRef=f"BAR-{RUN}")),
                     token=tok_on)
    x1 = must(st, x1, "a negative-list customer to drop")
    xcp = cp_by_ref(app_of(x1["channelView"]["applicationRef"])["counterpartyRef"])
    must(*call("POST", f"/counterparty/api/initiation/prospects/{xcp['id']}/decision",
               {"proceed": False, "reason": "e2e: on the watch list"}, actor=ADOPTER), "drop the listed customer")
    before = counts()
    st, b = deliver(envelope("ONLINE", f"ON-{RUN}-R4", customer(barred + " Ltd", customerExternalRef=f"BAR-{RUN}")),
                    token=tok_on)
    check("a dropped customer on the negative list stays refused: 409 INTAKE_COUNTERPARTY_CLOSED, nothing created",
          st == 409 and "INTAKE_COUNTERPARTY_CLOSED" in msg(b) and counts() == before
          and cp_by_ref(xcp["reference"])["lifecycleStatus"] == "DROPPED", f"{st} {msg(b)} {before} {counts()}")
    CLOSED_BODY[0] = b
    check("…in neutral words: no list, reason, record type, counterparty ref or name",
          not closure_words(b, xcp["reference"], barred), closure_words(b, xcp["reference"], barred))
    ev = events("counterparty", "Counterparty", xcp["reference"], "INTAKE_COUNTERPARTY_REFUSED")
    check("…and the real reason is on the bank's own trail only (INTAKE_COUNTERPARTY_REFUSED, NEGATIVE_LIST_HIT, SYSTEM)",
          len(ev) == 1 and ev[0].get("actorType") == "SYSTEM"
          and (ev[0].get("detail") or {}).get("reason") == "NEGATIVE_LIST_HIT"
          and not events("counterparty", "Counterparty", xcp["reference"], "INTAKE_PROSPECT_REOPENED"), ev)

    print("== 7. FIELD_POLICY COUNTERPARTY_ONBOARDING on every intake ==")
    fp = copy.deepcopy((active("FIELD_POLICY", "COUNTERPARTY_ONBOARDING") or {}).get("payload") or {"fields": []})
    for f in fp.get("fields") or []:
        if f.get("field") == "sector":
            f.update({"label": "Sector", "required": True})
    put_master("FIELD_POLICY", "COUNTERPARTY_ONBOARDING", fp, "e2e: sector required")
    time.sleep(TTL)
    # Review fix a-testhonesty-4: the refusal writes nothing (no prospect, guard record, application or document), and
    # its whole body — not only its message — is the same matched or not.
    before = counts()
    st1, b1 = deliver(envelope("ONLINE", f"ON-{RUN}-F1", customer(f"Fresh Name {RUN}", sector=None)), token=tok_on)
    st2, b2 = deliver(envelope("ONLINE", f"ON-{RUN}-F2", customer("x", pan=f"AAACK{RUN[-4:]}M", sector=None)),
                      token=tok_on)
    check("a missing required field is 400, with the same body (all but its timestamp) whether or not the customer"
          " matches",
          st1 == 400 and st2 == 400 and "Sector is required" in msg(b1) and isinstance(b1, dict)
          and no_ts(b1) == no_ts(b2), f"{st1} {b1} | {st2} {b2}")
    check("…and neither refusal wrote an application, counterparty, intake or document", counts() == before,
          f"{before} -> {counts()}")
    check("…nor named the matched customer", obligor["reference"] not in json.dumps(b2)
          and "known mills" not in json.dumps(b2).lower(), b2)

    print("== 8. tipping-off ==")
    neg_name = f"Sanctioned Fabrics {RUN}"
    watch_entry(f"e2e-chi-{RUN}", neg_name)
    st, n1 = deliver(envelope("ONLINE", f"ON-{RUN}-N", customer(neg_name + " Pvt Ltd")), token=tok_on)
    n1 = must(st, n1, "a negative-list customer is accepted")
    st, c1 = deliver(envelope("ONLINE", f"ON-{RUN}-C", customer(f"Clean Fabrics {RUN} Pvt Ltd")), token=tok_on)
    c1 = must(st, c1, "a clean customer")
    check("the negative-list prospect's channel view has exactly the keys of a clean one",
          sorted(n1["channelView"]) == sorted(c1["channelView"]) and sorted(n1) == sorted(c1),
          f"{sorted(n1['channelView'])} vs {sorted(c1['channelView'])}")
    words = no_tipping(n1, [neg_name.lower(), "known mills"])
    check("no tipping-off words in the answer (negative, screening, sanction, KYC, eligib, rating, RM, a name)",
          not words, words)
    st, reg = call("GET", "/origination/api/intake", actor=REVIEWER)
    nrow = next((r for r in reg if r.get("externalRef") == f"ON-{RUN}-N"), {})
    check("the register (bank users) records the negative-check hit", nrow.get("negativeCheckHit") is True, nrow)

    print("== 9. channel_intakes holds no personal data ==")
    st, cols = call("GET", "/origination/api/schema/entity-columns", actor=RM)
    cols_text = json.dumps(cols).lower()
    ci_cols = [c for c in (cols if isinstance(cols, list) else []) if "channel_intakes" in json.dumps(c)]
    check("channel_intakes has no name / identifier / payload column",
          st == 200 and ci_cols and not any(w in json.dumps(ci_cols).lower()
                                            for w in ("legal_name", "pan", "gstin", "cin\"", "lei", "payload\"")),
          ci_cols or cols_text[:300])
    reg_text = json.dumps([{k: v for k, v in r.items() if k != "counterpartyName"} for r in reg])
    check("the register rows (beyond the live-read name) carry no payload name or identifier",
          name not in reg_text and f"AAACW{RUN[-4:]}K" not in reg_text, "")

    print("== 10. cross-channel duplicate ==")
    dup_cp = must(*call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Dup Dyers {RUN} Ltd", "jurisdiction": JUR, "segment": "SME", "sector": "TEXTILES",
        "country": "IN", "pan": f"AAACD{RUN[-4:]}D", "listedEntity": False, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": RM}, actor=RM),
        "duplicate fixture")
    st, branch = call("POST", "/origination/api/applications", {
        "counterpartyId": dup_cp["id"], "counterpartyRef": dup_cp["reference"], "counterpartyName": dup_cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 10_000_000,
        "currency": "INR", "tenorMonths": 24, "purpose": "WC", "collateralType": "PROPERTY",
        "collateralValue": 9_000_000, "secured": True, "sourceChannel": "BRANCH"}, actor=RM)
    branch = must(st, branch, "a person's BRANCH application")
    check("a person's create stores the chosen ACTIVE channel", branch.get("sourceChannel") == "BRANCH", branch)
    st, b = call("POST", "/origination/api/applications", {
        "counterpartyId": dup_cp["id"], "counterpartyRef": dup_cp["reference"], "counterpartyName": dup_cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 10_000_000,
        "currency": "INR", "tenorMonths": 24, "purpose": "WC", "secured": False, "sourceChannel": "FAX"}, actor=RM)
    check("a person's create naming an unknown channel is 400", st == 400 and "FAX" in msg(b), f"{st} {msg(b)}")
    st, d1 = deliver(envelope("ONLINE", f"ON-{RUN}-D", customer(f"Dup Dyers {RUN} Ltd", pan=f"AAACD{RUN[-4:]}D")),
                     token=tok_on)
    d1 = must(st, d1, "the duplicate intake")
    dref = d1["channelView"]["applicationRef"]
    st, reg = call("GET", "/origination/api/intake", actor=REVIEWER)
    drow = next((r for r in reg if r.get("applicationRef") == dref), {})
    check("the register warns CHANNEL_DUPLICATE naming the BRANCH application",
          any("CHANNEL_DUPLICATE" in w and branch["reference"] in w for w in drow.get("warnings") or []), drow)
    check("the channel is not told", "duplicate" not in json.dumps(d1["channelView"]).lower()
          and not d1["result"].get("warnings"), d1)
    st, dd = call("GET", f"/origination/api/applications/{q(dref)}/channel-duplicates", actor=REVIEWER)
    check("channel-duplicates serves it to bank users",
          st == 200 and [x["applicationRef"] for x in dd["duplicates"]] == [branch["reference"]], dd)
    check("exactly one CHANNEL_DUPLICATE notice, delivered to the RM of record (and no applicant leg)",
          notice_to(dref, lambda n: RM in (n.get("recipients") or []) and not n.get("recipientRoles")), "")
    st, u1 = deliver(envelope("PARTNER", f"PA-{RUN}-U", customer(f"Unowned Twill {RUN} Ltd",
                                                                  customerExternalRef=f"PCUST-{RUN}")), token=tok_pa)
    u1 = must(st, u1, "an unowned prospect on PARTNER")
    ucp = cp_by_ref(app_of(u1["channelView"]["applicationRef"])["counterpartyRef"])
    st, uapp = call("POST", "/origination/api/applications", {
        "counterpartyId": ucp["id"], "counterpartyRef": ucp["reference"], "counterpartyName": ucp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 5_000_000,
        "currency": "INR", "tenorMonths": 12, "purpose": "WC", "secured": False}, actor=RM)
    uapp = must(st, uapp, "a person's create on the unowned channel prospect")
    check("with no RM of record the duplicate notice (raised on a person's create too) goes to the route's RM_HEAD",
          notice_to(uapp["reference"], lambda n: "RM_HEAD" in (n.get("recipientRoles") or [])), "")

    print("== 11. pipeline ==")
    st, on = call("GET", "/origination/api/applications?sourceChannel=ONLINE", actor=RM)
    check("?sourceChannel=ONLINE lists only ONLINE applications",
          st == 200 and on and all(a.get("sourceChannel") == "ONLINE" for a in on)
          and app_ref in [a["reference"] for a in on], f"{st}")
    st, ns = call("GET", "/origination/api/applications?sourceChannel=NOT_STATED", actor=RM)
    check("?sourceChannel=NOT_STATED lists the rows that state no channel",
          st == 200 and all(a.get("sourceChannel") is None for a in ns)
          and uapp["reference"] in [a["reference"] for a in ns], f"{st}")
    st, ds = call("GET", "/portfolio/api/reports/datasets/PIPELINE/rows?limit=5000", actor="credit.head")
    rows = (ds or {}).get("rows") if isinstance(ds, dict) else ds
    rows = rows if isinstance(rows, list) else []
    mine = [r for r in rows if r.get("applicationReference") == app_ref]
    legacy = [r for r in rows if r.get("sourceChannel") == "Not stated"]
    check("the PIPELINE dataset has the sourceChannel dimension (ONLINE on the intake's row)",
          mine and mine[0].get("sourceChannel") == "ONLINE", f"{st} {str(ds)[:300]}")
    check("…and a row with no channel reads Not stated (the person's create on the channel prospect)",
          any(r.get("applicationReference") == uapp["reference"] for r in legacy), f"{len(legacy)}")

    print("== 12. obligor SoD: adoption is the maker ==")
    cpid = cp["id"]
    st, b = call("POST", f"/counterparty/api/initiation/prospects/{cpid}/approve", actor=APPROVER)
    check("approving a channel prospect before adoption is 403 naming adoption", st == 403 and "adopt" in msg(b).lower(),
          f"{st} {msg(b)}")
    st, b = call("POST", f"/counterparty/api/counterparties/{cpid}/kyc/verify", actor="compliance.officer")
    check("the CDD sign-off of a channel prospect before adoption is 403 naming adoption",
          st == 403 and "adopt" in msg(b).lower(), f"{st} {msg(b)}")
    st, b = call("POST", f"/counterparty/api/initiation/intake/{cpid}/adopt", {"reason": "checked"}, actor="system.bot")
    check("adoption by a non-person is 403", st == 403, f"{st} {msg(b)}")
    st, b = call("POST", f"/counterparty/api/initiation/intake/{cpid}/adopt", {"reason": "  "}, actor=ADOPTER)
    check("adoption without a reason is 400", st == 400, f"{st} {msg(b)}")
    st, b = call("POST", f"/counterparty/api/initiation/intake/{cpid}/adopt", {"reason": "e2e: KYC pack reviewed"},
                 token=tok_on)
    check("the channel token cannot reach adoption: refused at the gateway (403 SCOPE_REFUSED, internal-only)",
          internal_refused(st, b, "* /counterparty/api/initiation/intake/**"), f"{st} {msg(b)}")
    st, b = call("POST", f"/counterparty/api/initiation/intake/{cpid}/adopt", {"reason": "e2e: KYC pack reviewed"},
                 actor=ADOPTER)
    check("a person holding originate adopts it", st == 200 and b.get("intakeAdoptedBy") == ADOPTER, f"{st} {msg(b)}")
    check("INTAKE_PROSPECT_ADOPTED is HUMAN",
          [e.get("actorType") for e in events("counterparty", "Counterparty", cp["reference"],
                                               "INTAKE_PROSPECT_ADOPTED")] == ["HUMAN"])
    st, b = call("POST", f"/counterparty/api/initiation/intake/{cpid}/adopt", {"reason": "again"}, actor=HEAD)
    check("a second adoption is 409", st == 409, f"{st} {msg(b)}")
    st, b = call("POST", f"/counterparty/api/initiation/prospects/{cpid}/approve", actor=ADOPTER)
    check("the adopter's own approval is 403", st == 403, f"{st} {msg(b)}")
    st, b = call("POST", f"/counterparty/api/counterparties/{cpid}/kyc/verify", actor=ADOPTER)
    check("the adopter's own CDD sign-off is 403 (the adopter is the maker)",
          st == 403 and ADOPTER in msg(b), f"{st} {msg(b)}")
    call("POST", f"/counterparty/api/counterparties/{cpid}/kyc/verify", actor="compliance.officer")
    st, b = call("POST", f"/counterparty/api/initiation/prospects/{cpid}/approve", actor=APPROVER)
    check("a second person's approval is 200 (an OBLIGOR, ACTIVE)",
          st == 200 and cp_by_ref(cp["reference"])["recordType"] == "OBLIGOR", f"{st} {msg(b)}")

    print("== 13. ownership ==")
    st, b = call("POST", f"/counterparty/api/initiation/counterparties/{cpid}/ownership/request",
                 {"toRm": RM, "mode": "ASSIGN"}, actor=RM)
    check("ASSIGN on the unowned channel counterparty is 409 OWNER_NOT_RECORDED",
          st == 409 and "OWNER_NOT_RECORDED" in msg(b), f"{st} {msg(b)}")
    check("the intake never set rmId", cp_by_ref(cp["reference"]).get("rmId") is None)
    st, claim = call("POST", f"/counterparty/api/initiation/counterparties/{cpid}/ownership/request",
                     {"toRm": RM, "mode": "CLAIM", "note": "e2e: I cover this customer"}, actor=RM)
    claim = must(st, claim, "CLAIM")
    st, b = call("POST", f"/counterparty/api/initiation/ownership/{claim['id']}/decision?accept=true", actor=RM)
    check("the claimer cannot decide their own claim (403)", st == 403, f"{st} {msg(b)}")
    st, b = call("POST", f"/counterparty/api/initiation/ownership/{claim['id']}/decision?accept=true", actor=HEAD)
    check("an RM head accepts the CLAIM and rmId moves to the claimer",
          st == 200 and cp_by_ref(cp["reference"]).get("rmId") == RM, f"{st} {msg(b)}")

    print("== 14. concurrency ==")
    cref = f"ON-{RUN}-PAR"
    cenv = envelope("ONLINE", cref, customer(f"Parallel Knits {RUN} Ltd", customerExternalRef=f"PAR-{RUN}"))
    before = counts()
    out = []

    def go():
        out.append(deliver(cenv, token=tok_on))

    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    after = counts()
    oks = [b for s, b in out if s == 200]
    refs = {b["channelView"]["applicationRef"] for b in oks}
    check("two parallel deliveries create ONE application and ONE prospect",
          len(refs) == 1 and after[0] == before[0] + 1 and after[1] == before[1] + 1,
          f"{[s for s, _ in out]} {refs} {before} -> {after}")
    check("…and exactly one of them is the duplicate (or a 409 the index stopped)",
          sum(1 for s, b in out if s == 200 and b.get("duplicate")) + sum(1 for s, _ in out if s == 409) == 1,
          [(s, (b or {}).get("duplicate") if isinstance(b, dict) else b) for s, b in out])

    print("== 15. a dropped record that is no longer a prospect stays refused (owner decision 2026-12-22, item 15) ==")
    # §3's customer is an OBLIGOR since §12 (adopted, CDD signed off, approved by a second person) and owned since §13.
    # A drop of it is the only way the customer ref can name a closed record that is not a prospect: it is never
    # reopened as a draft — the refusal is §6b's, in the same neutral body.
    must(*call("POST", f"/counterparty/api/initiation/prospects/{cpid}/decision",
               {"proceed": False, "reason": "e2e: relationship closed"}, actor=RM), "drop the obligor")
    ob = cp_by_ref(cp["reference"])
    check("the record is an OBLIGOR, DROPPED", ob.get("recordType") == "OBLIGOR" and ob.get("lifecycleStatus") == "DROPPED",
          ob)
    for k in ("updatedAt", "lastActivityAt"):
        ob.pop(k, None)
    before = counts()
    st, b = deliver(envelope("ONLINE", f"ON-{RUN}-NP", customer(name, pan=f"AAACW{RUN[-4:]}K",
                                                                customerExternalRef=f"CUST-{RUN}-1")), token=tok_on)
    check("its customer ref is 409 INTAKE_COUNTERPARTY_CLOSED, nothing created",
          st == 409 and "INTAKE_COUNTERPARTY_CLOSED" in msg(b) and counts() == before, f"{st} {msg(b)} {before} {counts()}")
    check("…with exactly the body of the negative-list refusal (all but its timestamp): the channel cannot tell why",
          CLOSED_BODY[0] is not None and no_ts(b) == no_ts(CLOSED_BODY[0]), f"{b} | {CLOSED_BODY[0]}")
    check("…naming no list, reason, record type, counterparty ref or name",
          not closure_words(b, cp["reference"], name), closure_words(b, cp["reference"], name))
    after = cp_by_ref(cp["reference"])
    for k in ("updatedAt", "lastActivityAt"):
        after.pop(k, None)
    check("…the record is byte-identical: still an OBLIGOR, DROPPED, its KYC, adopter and RM untouched", after == ob,
          f"{ob} -> {after}")
    ev = events("counterparty", "Counterparty", cp["reference"], "INTAKE_COUNTERPARTY_REFUSED")
    check("…the real reason is on the bank's own trail only (INTAKE_COUNTERPARTY_REFUSED, NOT_A_PROSPECT, SYSTEM), and"
          " nothing was reopened",
          len(ev) == 1 and ev[0].get("actorType") == "SYSTEM"
          and (ev[0].get("detail") or {}).get("reason") == "NOT_A_PROSPECT"
          and (ev[0].get("detail") or {}).get("appliedNothing") is True
          and not events("counterparty", "Counterparty", cp["reference"], "INTAKE_PROSPECT_REOPENED"), ev)


if __name__ == "__main__":
    finish(main)
