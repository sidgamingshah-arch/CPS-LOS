"""Plant an authority OFF the Authorities ladder on a live decision-service row (e2e helper).

Authorities.rank() reads an authority it does not know as -1, so every `rank(role) >= rank(required)` check let
ANY role through — the lowest, a role the ladder has never heard of, an actor holding no role at all. Today's
DoaRouter refuses to route onto one (409 UNKNOWN_AUTHORITY), so no API call can produce such a row any more; a row
routed before that, under an active pack DoaMatrixValidator never re-judged, still carries it. The suites that pin
the decide-time refusal (e2e_notings 8b, e2e_icr_country_review 10b, e2e_collections 5b, e2e_amendment 8b) plant
it exactly as e2e_decisioning 0k (ii) does: an UPDATE of the stored authority in the live decision.db, guarded by
the row's state so a plant can never land on the wrong row. When the database is not reachable from the harness
the section is SKIPPED and says so — it is never reported as a pass.
"""
import os
import sqlite3

OFF_LADDER = "SUPER_APPROVER"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DECISION_DB = os.path.join(os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data"), "decision.db")


def available():
    return os.path.exists(DECISION_DB)


def skip(section, what):
    print(f"  SKIP  {section} needs the live decision.db at {DECISION_DB} to plant an off-ladder authority on {what}"
          " (a governed pack can no longer route onto one); the UNKNOWN_AUTHORITY refusal is NOT asserted on this run")


def execute(sql, args):
    """One guarded UPDATE in its own short transaction; returns the number of rows it touched."""
    conn = sqlite3.connect(DECISION_DB, timeout=30)
    try:
        n = conn.execute(sql, args).rowcount
        conn.commit()
        return n
    finally:
        conn.close()


def refused(st, body):
    """The decide-time refusal: 409, UNKNOWN_AUTHORITY, naming the planted authority."""
    return st == 409 and "UNKNOWN_AUTHORITY" in str(body) and OFF_LADDER in str(body)


def actor_roles(call):
    """ACTOR_ROLE as served (recordKey -> roles), for the non-vacuity checks on who holds what."""
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE")
    if st != 200:
        return {}
    return {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
            for r in (recs or []) if r.get("status", "ACTIVE") == "ACTIVE"}
