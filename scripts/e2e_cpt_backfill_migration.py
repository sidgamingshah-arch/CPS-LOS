#!/usr/bin/env python3
"""
decision-service V99.5 over LIVE ROWS (standalone — NOT registered in run_regression.py).

V99.5 does two things to POPULATED tables, and a fresh-stack regression sees neither: it applies
every migration to EMPTY tables.

  (a) ALTER TABLE annexures ADD COLUMN section_provenance clob — nullable, NULL on every existing row
      (provenance was not recorded when those sections were written; nothing is invented).
  (b) A DERIVED UPDATE of client_planning_templates.generated_by. Every CPT written before the column
      followed the run (0555ed8) says 'ai:cpt-generator', including every provider=none run where no
      model was called. The backfill reads each row's OWN CPT_GENERATED event in this service's
      audit_events (subject Counterparty / the row's counterparty_reference / detail.version = the
      row's version): llmDrafted true keeps 'ai:', an event without it gives 'engine:', no event
      gives 'unstated:cpt-generator'.

The backfill reads JSON out of audit_events.detail — a nullable clob nothing constrains to valid
JSON — and SQLite's json_extract RAISES on malformed JSON. One bad legacy row would abort the
migration, and under validate-on-migrate that is a hard startup failure. So this harness plants
malformed, empty and NULL details on purpose and asserts the service still boots.

WHAT IT PROVES, against a database migrated to V99 and filled with rows BEFORE V99.5 ever runs:
  1. phase 1 — a private decision-service boots over a scratch DB with spring.flyway.target=99, so
     the schema is exactly the floor V99.5 sits on (no section_provenance column, nothing above 99);
     one ungated probe write records Hibernate's own timestamp encoding for the legacy rows to reuse
  2. the DB is populated directly: CPT rows for every backfill branch (ai + llmDrafted event; ai +
     engine event; ai + no event; ai + only malformed/empty/NULL details; a version with no event of
     its own; an event under the wrong subject type; a row already 'engine:' beside a contradicting
     event), audit rows, and annexure rows with awkward content
  3. phase 2 — the FULL jar boots over it and Flyway applies V99.5 (and nothing fails)
  4. generated_by is ai / engine / unstated exactly as derived, and the malformed-detail row reads
     'unstated:cpt-generator' (an unreadable event proves nothing)
  5. every OTHER column of every CPT row is byte-identical with its id; audit_events untouched
  6. annexure sections are byte-identical and section_provenance is NULL on every legacy row; the
     column is nullable; no index was lost (no rebuild)
  7. through the live API: the backfilled values read back, a legacy annexure reads with no
     provenance, and an author edit on it now persists an AUTHOR entry

The private service binds OS-assigned free ports only (never 8080-8093 / 8101-8110) and points every
upstream at a port nobody listens on, so it never touches a running stack.

    mvn -q -pl decision-service -am package -DskipTests
    python3 scripts/e2e_cpt_backfill_migration.py
"""
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SVC = "decision-service"
JAR = f"{ROOT}/{SVC}/target/{SVC}.jar"
PASS = FAIL = 0


def _free_port():
    """An OS-assigned free port — never a stack (8080-8089) or built-in module (8091-8093,
    8101-8110) port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = _free_port()
DEAD = _free_port()          # nobody listens here: every upstream of the private service
SCRATCH = tempfile.mkdtemp(prefix="helix-cpt-backfill-")
DATADIR = f"{SCRATCH}/data"
DB = f"{DATADIR}/decision.db"


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def note(msg):
    print(f"  NOTE  {msg}")


def fatal(msg):
    print(f"\n  FATAL {msg}")
    print(f"\n== CPT backfill / annexure provenance migration: {PASS} passed, {FAIL + 1} failed ==")
    sys.exit(1)


def api(method, path, body=None, actor="migration.probe"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except Exception as e:
        return 0, str(e)


def boot(label, extra_args):
    env = dict(os.environ)
    env.update({
        "SERVER_PORT": str(PORT), "HELIX_DATA_DIR": DATADIR, "HELIX_LLM_PROVIDER": "none",
        **{k: f"http://127.0.0.1:{DEAD}" for k in (
            "CONFIG_SERVICE_URL", "COUNTERPARTY_SERVICE_URL", "ORIGINATION_SERVICE_URL",
            "RISK_SERVICE_URL", "LIMIT_SERVICE_URL", "WORKFLOW_SERVICE_URL", "AICAM_SERVICE_URL")},
    })
    log_path = f"{SCRATCH}/{label}.log"
    log = open(log_path, "w")
    proc = subprocess.Popen(["java", "-jar", JAR, *extra_args], stdout=log,
                            stderr=subprocess.STDOUT, cwd=SCRATCH, env=env)
    deadline = time.time() + 150
    up = False
    while time.time() < deadline and proc.poll() is None:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/actuator/health", timeout=3) as r:
                if r.status == 200:
                    up = True
                    break
        except Exception:
            time.sleep(1.5)
    return proc, log, log_path, up


def stop(proc, log):
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except Exception:
        proc.kill()
    log.close()


def rows(sql, params=()):
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        return c.execute(sql, params).fetchall()
    finally:
        c.close()


def columns(table):
    return [r[1] for r in rows(f"PRAGMA table_info({table})")]


def history():
    return rows("select version, type, success from flyway_schema_history order by installed_rank")


def vkey(v):
    return tuple(int(x) for x in str(v).split(".")) if v and str(v)[0].isdigit() else (0,)


if not os.path.exists(JAR):
    fatal(f"{SVC}.jar not built — run: mvn -q -pl {SVC} -am package -DskipTests")
os.makedirs(DATADIR, exist_ok=True)

try:
    # ==================================================================== phase 1: the floor
    print("== 1. Phase 1 — migrate a scratch DB to EXACTLY V99 (spring.flyway.target=99) ==")
    proc, log, log1, up = boot("phase1-target99", ["--spring.flyway.target=99"])
    try:
        check("the private service boots with the schema held at V99", up, f"see {log1}")
        if not up:
            fatal(f"phase 1 never became healthy; see {log1}")
        h1 = history()
        check("Flyway applied nothing above 99 (V99.5 has NOT run)",
              h1 and all(vkey(v) <= (99,) for v, *_ in h1) and any(v == "99" for v, *_ in h1),
              str(h1))
        check("annexures has no section_provenance column yet — the shape V99.5 starts from",
              "section_provenance" not in columns("annexures"), str(columns("annexures")))
        # One UNGATED probe write (an advisory custom CP needs no role) so the legacy rows below carry
        # the exact timestamp encoding Hibernate itself writes — a legacy row the entity cannot parse
        # would make the API read in section 7 fail for a reason that has nothing to do with V99.5.
        st, probe = api("POST", "/api/cps/APP-BKF-PROBE",
                        {"facilityRef": "FAC-PROBE", "code": "PROBE-1", "title": "timestamp probe",
                         "mandatory": False}, actor="probe.user")
        if st != 200:
            # Not a V99.5 finding: a later migration in the same build may have added a column the
            # probe's entity maps, which does not exist at the V99 floor. Fall back below.
            note(f"timestamp probe write answered {st} ({str(probe)[:160]}); falling back")
    finally:
        stop(proc, log)
    probe_ts = rows("select occurred_at from audit_events where event_type = 'CP_ADDED' "
                    "order by id desc limit 1")
    if probe_ts:
        TS = probe_ts[0][0]
        note(f"Hibernate's timestamp encoding here is {type(TS).__name__} ({TS!r}) — the legacy "
             f"rows reuse it")
    else:
        TS = 1767323045123      # epoch millis: what sqlite-jdbc's default INTEGER date class writes
        note(f"no probe row; legacy timestamps use epoch millis ({TS})")

    # ==================================================================== 2. populate at V99
    print("\n== 2. Fill it with rows BEFORE V99.5 ever runs — every backfill branch, plus noise ==")
    CPT_COLS = columns("client_planning_templates")
    ANX_COLS = columns("annexures")
    AUD_COLS = columns("audit_events")
    # The fixture populates every column it knows of; a column some other migration added at or
    # below V99 takes its DDL default. Every column is still compared byte-for-byte below.
    KNOWN_CPT = {"id", "advisory", "application_count", "borrower_type", "citations",
                 "completeness_nudges", "counterparty_name", "counterparty_reference", "country",
                 "current_facility_types", "exposure_by_currency", "facility_count", "generated_at",
                 "generated_by", "group_reference", "html", "industry_insights", "latest_grade",
                 "markdown", "peer_insights", "potential_cross_sell", "review_note", "reviewed_at",
                 "reviewed_by", "rm_id", "sector", "segment", "status", "version", "wallet_sizing",
                 "weighted_average_pd", "weighted_average_raroc"}
    KNOWN_ANX = {"id", "advisory", "annexure_ref", "annexure_type", "approved_at", "approved_by",
                 "author", "created_at", "reject_reason", "rejected_at", "rejected_by",
                 "review_notes", "reviewed_at", "reviewed_by", "reviewer", "sections", "status",
                 "subject_ref", "subject_type", "submitted_at", "title", "type_version", "updated_at"}
    KNOWN_AUD = {"id", "actor", "actor_type", "detail", "event_type", "occurred_at", "service",
                 "subject_id", "subject_type", "summary"}
    CPT_INS = [c for c in CPT_COLS if c in KNOWN_CPT]
    ANX_INS = [c for c in ANX_COLS if c in KNOWN_ANX]
    AUD_INS = [c for c in AUD_COLS if c in KNOWN_AUD]
    for t, cols_, known in (("client_planning_templates", CPT_COLS, KNOWN_CPT),
                            ("annexures", ANX_COLS, KNOWN_ANX), ("audit_events", AUD_COLS, KNOWN_AUD)):
        extra = [c for c in cols_ if c not in known]
        if extra:
            note(f"{t} carries column(s) this fixture does not set (DDL default applies): {extra}")
    con = sqlite3.connect(DB)

    def cpt_row(rid, cp_ref, version, generated_by, name):
        base = {
            "id": rid, "advisory": 1, "application_count": 2,
            "borrower_type": "ETB", "citations": json.dumps({"counterparty": "cp-svc GET /x"}),
            "completeness_nudges": json.dumps(["No call-report in 90 days — schedule an RM visit."]),
            "counterparty_name": name, "counterparty_reference": cp_ref, "country": "IN",
            "current_facility_types": json.dumps(["TERM_LOAN"]),
            "exposure_by_currency": json.dumps({"INR": 600000000.0}),
            "facility_count": 1, "generated_at": TS, "generated_by": generated_by,
            "group_reference": None, "html": "<article class='cpt'><h1>O'Brien &amp; Sons</h1></article>",
            "industry_insights": json.dumps({"sector": "MANUFACTURING", "headwinds": ["Input-cost inflation"]}),
            "latest_grade": "BBB", "markdown": "# Client planning template · O'Brien — शाखा\n\n",
            "peer_insights": json.dumps(["Exposure-weighted RAROC of 14.2% vs peer median ~13.5%"]),
            "potential_cross_sell": json.dumps(["CASH_MANAGEMENT", "FX_HEDGE"]),
            "review_note": None, "reviewed_at": None, "reviewed_by": None, "rm_id": "rm.user",
            "sector": "MANUFACTURING", "segment": "MID_CORPORATE", "status": "DRAFT",
            "version": version,
            "wallet_sizing": json.dumps({"baseRevenue": 4.0e9, "trendFactor": 0.1, "horizonYears": 3}),
            "weighted_average_pd": 0.0123456789, "weighted_average_raroc": 0.142,
        }
        return tuple(base[c] for c in CPT_INS)

    #        id  counterparty    v  generated_by            -> expected after V99.5
    CPTS = [(1, "CP-BKF-AI",   1, "ai:cpt-generator",     "ai:cpt-generator"),        # llmDrafted event
            (2, "CP-BKF-ENG",  1, "ai:cpt-generator",     "engine:cpt-generator"),    # engine event
            (3, "CP-BKF-NONE", 1, "ai:cpt-generator",     "unstated:cpt-generator"),  # no event
            (4, "CP-BKF-BAD",  1, "ai:cpt-generator",     "unstated:cpt-generator"),  # malformed only
            (5, "CP-BKF-AI",   2, "ai:cpt-generator",     "unstated:cpt-generator"),  # v1's event only
            (6, "CP-BKF-POST", 1, "engine:cpt-generator", "engine:cpt-generator"),    # untouched
            (7, "CP-BKF-ENG",  2, "ai:cpt-generator",     "engine:cpt-generator")]    # wrong-subject AI
    EXPECT = {rid: want for rid, _, _, _, want in CPTS}
    con.executemany(
        f"insert into client_planning_templates ({', '.join(CPT_INS)}) values "
        f"({', '.join('?' for _ in CPT_INS)})",
        [cpt_row(rid, ref, v, gb, f"Backfill {ref} Ltd") for rid, ref, v, gb, _ in CPTS])

    def aud(rid, event_type, subject_type, subject_id, detail, actor="engine", actor_type="SYSTEM"):
        base = {"id": rid, "actor": actor, "actor_type": actor_type, "detail": detail,
                "event_type": event_type, "occurred_at": TS, "service": "decision-service",
                "subject_id": subject_id, "subject_type": subject_type, "summary": f"{event_type} probe"}
        return tuple(base[c] for c in AUD_INS)

    AI_DETAIL = json.dumps({"version": 1, "applicationCount": 2, "nudgeCount": 3, "advisory": True,
                            "llmDrafted": True, "llmModel": "mock-model"})
    ENG_DETAIL = json.dumps({"version": 1, "applicationCount": 1, "nudgeCount": 2, "advisory": True,
                             "capability": "cpt-generator", "modelCall": False})
    AUD = [aud(900001, "CPT_GENERATED", "Counterparty", "CP-BKF-AI", AI_DETAIL,
               actor="ai:cpt-generator", actor_type="AI"),
           aud(900002, "CPT_GENERATED", "Counterparty", "CP-BKF-ENG", ENG_DETAIL),
           # the malformed set — each would make an unguarded json_extract RAISE
           aud(900003, "CPT_GENERATED", "Counterparty", "CP-BKF-BAD", "not json {at all"),
           aud(900004, "CPT_GENERATED", "Counterparty", "CP-BKF-BAD", ""),
           aud(900005, "CPT_GENERATED", "Counterparty", "CP-BKF-BAD", None),
           # a model-drafted claim under the wrong EVENT type and the wrong SUBJECT type: neither counts
           aud(900006, "CPT_CONFIRMED", "Counterparty", "CP-BKF-NONE", AI_DETAIL, actor="rm.user",
               actor_type="HUMAN"),
           aud(900007, "CPT_GENERATED", "Application", "CP-BKF-ENG",
               json.dumps({"version": 2, "llmDrafted": True})),
           aud(900008, "CPT_GENERATED", "Counterparty", "CP-BKF-ENG", json.dumps({"version": 2})),
           # a row already 'engine:' beside a contradicting event: only 'ai:' rows are touched
           aud(900009, "CPT_GENERATED", "Counterparty", "CP-BKF-POST", AI_DETAIL),
           # an unrelated malformed row elsewhere in the trail
           aud(900010, "ANNEXURE_EDITED", "Annexure", "ANX-BKF001", "{broken")]
    con.executemany(f"insert into audit_events ({', '.join(AUD_INS)}) values "
                    f"({', '.join('?' for _ in AUD_INS)})", AUD)

    def anx_row(rid, ref, status, sections, author="rm.user", **extra):
        base = {"id": rid, "advisory": 1, "annexure_ref": ref, "annexure_type": "CRI_SHEET",
                "approved_at": None, "approved_by": None, "author": author, "created_at": TS,
                "reject_reason": None, "rejected_at": None, "rejected_by": None,
                "review_notes": None, "reviewed_at": None, "reviewed_by": None, "reviewer": None,
                "sections": json.dumps(sections, ensure_ascii=False), "status": status,
                "subject_ref": "APP-BKF-1", "subject_type": "APPLICATION", "submitted_at": None,
                "title": "CRI — O'Brien & Sons", "type_version": 3, "updated_at": TS}
        base.update(extra)
        return tuple(base[c] for c in ANX_INS)

    con.executemany(f"insert into annexures ({', '.join(ANX_INS)}) values "
                    f"({', '.join('?' for _ in ANX_INS)})", [
        anx_row(1, "ANX-BKF001", "DRAFT", {
            "borrower_profile": {"title": "Borrower profile",
                                 "content": "Promoter's 20-year track record — शाखा Mumbai."},
            "key_risks": {"title": "Key risks", "content": ""}}),
        anx_row(2, "ANX-BKF002", "APPROVED", {
            "recommendation": {"title": "Recommendation", "content": "Recommend \"approval\" within appetite."}},
            author="rm.other", reviewer="credit.officer", reviewed_by="credit.officer",
            reviewed_at=TS, approved_by="credit.committee", approved_at=TS, submitted_at=TS,
            review_notes="looks good")])
    con.commit()
    con.close()

    BEFORE_CPT = {r[0]: r for r in rows(
        f"select {', '.join(CPT_COLS)} from client_planning_templates order by id")}
    GB = CPT_COLS.index("generated_by")
    BEFORE_ANX = rows(f"select {', '.join(ANX_COLS)} from annexures order by id")
    BEFORE_AUD = rows(f"select {', '.join(AUD_COLS)} from audit_events order by id")
    BEFORE_IDX = {r[0] for r in rows("select name from sqlite_master where type='index'")}
    MAX_AUD = max(r[0] for r in BEFORE_AUD)
    check("the tables V99.5 touches are POPULATED (an empty migration proves nothing)",
          len(BEFORE_CPT) == len(CPTS) and len(BEFORE_ANX) == 2,
          f"{len(BEFORE_CPT)} cpt / {len(BEFORE_ANX)} annexures")
    check("fixture: every CPT row the backfill may rewrite reads 'ai:cpt-generator' before it runs",
          all(BEFORE_CPT[rid][GB] == gb for rid, _, _, gb, _ in CPTS), "")

    # ==================================================================== 3. phase 2: V99.5
    print("\n== 3. Phase 2 — boot the FULL jar over it; Flyway applies V99.5 ==")
    proc, log, log2, up = boot("phase2-full", [])
    try:
        check("the service STARTS with V99.5 applied over live rows — malformed, empty and NULL "
              "audit details included (an unguarded json_extract would have aborted startup)",
              up, f"see {log2}")
        if not up:
            fatal(f"phase 2 never became healthy; see {log2}")
        h2 = history()
        check("V99.5 applied and succeeded", any(v == "99.5" and s == 1 for v, _, s in h2), str(h2))
        check("no migration failed", all(s == 1 for *_, s in h2), str(h2))

        print("\n== 4. generated_by is DERIVED from each row's own CPT_GENERATED event ==")
        after = {r[0]: r for r in rows(
            f"select {', '.join(CPT_COLS)} from client_planning_templates order by id")}
        got = {rid: after[rid][GB] for rid in after}
        check("ai + llmDrafted event -> 'ai:cpt-generator' (kept)", got.get(1) == EXPECT[1], str(got.get(1)))
        check("ai + an event without llmDrafted -> 'engine:cpt-generator'", got.get(2) == EXPECT[2],
              str(got.get(2)))
        check("ai + no event at all -> 'unstated:cpt-generator' (never guessed)", got.get(3) == EXPECT[3],
              str(got.get(3)))
        check("ai + only malformed / empty / NULL details -> 'unstated:cpt-generator' (an unreadable "
              "event cannot prove a version match)", got.get(4) == EXPECT[4], str(got.get(4)))
        check("the version is part of the join: v2 of a counterparty whose only event is v1's -> unstated",
              got.get(5) == EXPECT[5], str(got.get(5)))
        check("a row already 'engine:' is untouched even beside a contradicting llmDrafted event",
              got.get(6) == EXPECT[6], str(got.get(6)))
        check("the event and subject types are part of the join: an llmDrafted claim filed under "
              "subject 'Application' does not make a row AI", got.get(7) == EXPECT[7], str(got.get(7)))
        check("...all seven exactly as derived", got == EXPECT, f"{got} vs {EXPECT}")

        print("\n== 5. Every OTHER column is byte-identical; the trail is untouched ==")
        strip = lambda r: tuple(v for i, v in enumerate(r) if i != GB)
        check("client_planning_templates: same ids, same row count",
              sorted(after) == sorted(BEFORE_CPT), f"{sorted(BEFORE_CPT)} -> {sorted(after)}")
        diffs = [rid for rid in BEFORE_CPT if strip(BEFORE_CPT[rid]) != strip(after.get(rid, ()))]
        check("client_planning_templates: every column except generated_by is byte-identical, ids "
              "included", not diffs, f"rows differing: {diffs}")
        aud_after = rows(f"select {', '.join(AUD_COLS)} from audit_events where id <= ? order by id",
                         (MAX_AUD,))
        check("audit_events: every pre-existing row is byte-identical (the backfill only READS it)",
              aud_after == BEFORE_AUD, "audit_events mutated")

        print("\n== 6. annexures: sections intact, section_provenance added NULL, nothing rebuilt ==")
        info = {r[1]: r for r in rows("PRAGMA table_info(annexures)")}
        check("annexures.section_provenance exists and is NULLABLE with no default",
              "section_provenance" in info and info["section_provenance"][3] == 0
              and info["section_provenance"][4] is None, str(info.get("section_provenance")))
        anx_after = rows(f"select {', '.join(ANX_COLS)} from annexures order by id")
        check("annexures: every V99 column of every row is byte-identical, ids and sections included",
              anx_after == BEFORE_ANX, "annexures mutated")
        check("annexures: section_provenance is NULL on every legacy row — not recorded, not invented",
              rows("select count(*) from annexures where section_provenance is not null")[0][0] == 0, "")
        lost = sorted(BEFORE_IDX - {r[0] for r in rows("select name from sqlite_master where type='index'")})
        check("no index was lost (an ADD COLUMN and an UPDATE rebuild nothing)", not lost, str(lost))
        check("idx_cpt_cp and the annexure indexes are present",
              {"idx_cpt_cp", "idx_annexure_status", "idx_annexure_subject", "idx_annexure_type"}
              <= {r[0] for r in rows("select name from sqlite_master where type='index'")}, "")

        print("\n== 7. Through the live API ==")
        st, eng = api("GET", "/api/cpt/CP-BKF-ENG")
        check("the latest CPT of the engine counterparty reads generatedBy 'engine:cpt-generator'",
              st == 200 and isinstance(eng, dict) and eng.get("generatedBy") == "engine:cpt-generator"
              and eng.get("version") == 2, f"{st} {str(eng)[:200]}")
        st, vers = api("GET", "/api/cpt/CP-BKF-AI/versions")
        check("the AI counterparty's history reads v2 unstated and v1 ai, as derived",
              st == 200 and [(v.get("version"), v.get("generatedBy")) for v in (vers or [])]
              == [(2, "unstated:cpt-generator"), (1, "ai:cpt-generator")], f"{st} {str(vers)[:240]}")
        st, legacy = api("GET", "/api/annexures/ANX-BKF001")
        check("a legacy annexure reads with its sections intact and NO provenance entry",
              st == 200 and isinstance(legacy, dict)
              and (legacy.get("sections") or {}).get("borrower_profile", {}).get("content")
              == "Promoter's 20-year track record — शाखा Mumbai."
              and not (legacy.get("sectionProvenance") or {}), f"{st} {str(legacy)[:240]}")
        st, edited = api("PUT", "/api/annexures/ANX-BKF001/sections", {"sections": {
            "borrower_profile": {"title": "Borrower profile",
                                 "content": "Promoter's 20-year track record — शाखा Mumbai."},
            "key_risks": {"title": "Key risks", "content": "Input-cost pass-through lags by a quarter."}}},
            actor="rm.user")
        pv = (edited or {}).get("sectionProvenance") or {} if st == 200 else {}
        check("an author edit on the legacy annexure now persists an AUTHOR entry for the changed "
              "section only (the re-posted unchanged one stays NOT STATED)",
              st == 200 and set(pv) == {"key_risks"} and pv["key_risks"].get("source") == "AUTHOR"
              and pv["key_risks"].get("by") == "rm.user", f"{st} {pv}")
        stored = rows("select section_provenance from annexures where id = 1")[0][0]
        check("...and it is in the column, as JSON", bool(stored) and "AUTHOR" in stored, str(stored))
        check("the other legacy annexure is still NULL",
              rows("select section_provenance from annexures where id = 2")[0][0] is None, "")
    finally:
        stop(proc, log)
finally:
    if FAIL == 0:
        shutil.rmtree(SCRATCH, ignore_errors=True)
    else:
        print(f"\n  NOTE  scratch kept for inspection: {SCRATCH}")

print(f"\n== CPT backfill / annexure provenance migration: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
