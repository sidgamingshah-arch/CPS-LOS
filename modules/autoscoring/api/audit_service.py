"""The audit trail, read across cases.

**Why this is not in `api/repo.py`.** Every query in that module filters on
`case_id`, and its docstring says so -- that predicate is how cross-case
leakage is prevented now that the ledger's `for_case()` gate is gone. The
audit trail is the one read that must deliberately cross cases, so it lives
here, in a module named after the exception, rather than quietly widening the
rule next door.

**The gap this closes.** Fifteen `record_audit` call sites pass `case_id=None`
because their events belong to no case: a prompt policy published, a scorecard
revision drafted, an eval set frozen, a user created, a password changed, a
login. All fifteen were correct to write. Nothing could read them. The only
audit endpoint was `GET /api/cases/{id}/audit`, whose query is
`WHERE case_id = ?`, which excludes a NULL by definition -- so the trail was
write-only for exactly the events with no case to look under, which is to say
for every administrative and methodology action in the system.

An append-only table nobody can query is not an audit trail. It is a
liability: it records the evidence and then withholds it.

**Who may read it.** `admin`. Not because the methodology events are secret --
policy history, config history and eval runs each have their own read endpoint
at analyst level, so an analyst loses nothing here -- but because the only
events that exist *nowhere else* are identity: who signed in, whose password
was changed, which account was deactivated. That is an administrator's record,
and the per-case trail every analyst already reads is untouched.

**Ordering is by `id`, never by `at`.** `at` is supplied by the caller (so the
engine stays clock-free and tests are deterministic), which makes it data, not
a sequence. `id` is the insertion order the append-only triggers protect. Two
events written in the same second therefore still read back in the order they
happened, and a wrong clock cannot reorder history.
"""
from typing import Any, Dict, List, Optional, Tuple

from . import db
from .service import ServiceError

SCOPES = ("case", "system", "all")

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000

# Free-text search covers the JSON payloads as well as the columns, because
# "find me the event that set the exposure to 250" is a question about the
# after-state, not about an entity id.
SEARCHABLE = ("actor", "action", "entity_type", "entity_id",
              "before_json", "after_json")


def _like(term: str) -> str:
    r"""Escape a user term for LIKE ... ESCAPE '\'.

    Without this, a search for `100%` matches everything and a search for
    `a_b` matches `axb` -- a filter that silently returns the wrong rows is
    worse than one that returns none.
    """
    out = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "%" + out + "%"


def _prefix_like(term: str) -> str:
    r"""A LIKE pattern for "this dotted namespace", anchored at the start.

    Anchored deliberately: `_like(term + ".")` would have produced
    `%policy.%`, which also matches `shadow.policy.ran`. An audit filter that
    quietly returns a superset is the one failure mode that matters here.
    """
    out = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return out + ".%"


def _int(raw: Any, name: str, default: int, low: int, high: int) -> int:
    if raw is None or raw == "":
        return default
    try:
        value = int(str(raw))
    except (TypeError, ValueError):
        raise ServiceError(400, "bad_" + name,
                           "%s must be a whole number; got %r." % (name, raw))
    if value < low or value > high:
        raise ServiceError(400, "bad_" + name,
                           "%s must be between %d and %d; got %d."
                           % (name, low, high, value))
    return value


def _where(scope: str, case_id: Optional[str], filters: Dict[str, Any]
           ) -> Tuple[str, List[Any]]:
    """The predicate for scope and filters, with no LIMIT and no keyset.

    Split out because the count, the facets and the page all have to agree
    about what "matching" means -- a count computed by a second, separately
    written predicate is a count of something else.
    """
    clauses: List[str] = []
    args: List[Any] = []

    if scope == "case":
        clauses.append("case_id = ?")
        args.append(case_id)
    elif scope == "system":
        clauses.append("case_id IS NULL")

    if filters.get("actor"):
        clauses.append("actor = ?")
        args.append(filters["actor"])

    # A dotted prefix: `action=policy` means the whole `policy.*` namespace,
    # which is what the screen's event-type picker offers. An exact code still
    # matches itself.
    if filters.get("action"):
        clauses.append(r"(action = ? OR action LIKE ? ESCAPE '\')")
        args.append(filters["action"])
        args.append(_prefix_like(filters["action"]))

    if filters.get("entity_type"):
        clauses.append("entity_type = ?")
        args.append(filters["entity_type"])

    if filters.get("entity_id"):
        clauses.append("entity_id = ?")
        args.append(filters["entity_id"])

    # ISO-8601 UTC sorts lexicographically, which is why `at` is stored that
    # way. A half-open window, so an hour-by-hour walk neither repeats an
    # event nor drops one.
    if filters.get("since"):
        clauses.append("at >= ?")
        args.append(filters["since"])
    if filters.get("until"):
        clauses.append("at < ?")
        args.append(filters["until"])

    if filters.get("q"):
        needle = _like(filters["q"])
        ors = " OR ".join(
            r"COALESCE(%s, '') LIKE ? ESCAPE '\'" % col for col in SEARCHABLE)
        clauses.append("(" + ors + ")")
        args.extend([needle] * len(SEARCHABLE))

    return (" AND ".join(clauses) if clauses else "1 = 1"), args


def search(conn, *, scope: str = "all", case_id: Optional[str] = None,
           actor: str = "", action: str = "", entity_type: str = "",
           entity_id: str = "", since: str = "", until: str = "", q: str = "",
           limit: Any = None, before_id: Any = None) -> dict:
    """One page of the trail, plus the facets and the count for its filters."""
    if scope not in SCOPES:
        raise ServiceError(400, "bad_scope",
                           "scope must be one of %s; got %r."
                           % (", ".join(SCOPES), scope))
    if scope == "case" and not case_id:
        raise ServiceError(400, "case_id_required",
                           "scope=case needs a case_id to scope to.")

    limit = _int(limit, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    before_id = _int(before_id, "before_id", 0, 0, 1 << 62)

    filters = {"actor": actor, "action": action, "entity_type": entity_type,
               "entity_id": entity_id, "since": since, "until": until, "q": q}
    filters = {k: v for k, v in filters.items() if v}

    where, args = _where(scope, case_id, filters)

    total = conn.execute(
        "SELECT COUNT(*) AS n FROM audit_event WHERE " + where,
        tuple(args)).fetchone()["n"]

    # Keyset, not OFFSET. The trail only grows at the head, so paging by
    # `id < ?` cannot skip or repeat an event when somebody writes one while
    # a reader is on page three.
    page_where, page_args = where, list(args)
    if before_id:
        page_where += " AND id < ?"
        page_args.append(before_id)

    # One extra row, discarded, is how the client learns there is a next page
    # without a second round trip and without trusting the count to still be
    # true by then.
    found = db.rows(conn,
                    "SELECT * FROM audit_event WHERE " + page_where
                    + " ORDER BY id DESC LIMIT ?",
                    tuple(page_args) + (limit + 1,))
    events = found[:limit]
    next_before_id = events[-1]["id"] if len(found) > limit else None

    return {
        "events": events,
        "scope": scope,
        "case_id": case_id if scope == "case" else None,
        "filters": filters,
        "total": int(total),
        "returned": len(events),
        "limit": limit,
        "next_before_id": next_before_id,
        "facets": facets(conn, scope=scope, case_id=case_id),
    }


def facets(conn, *, scope: str = "all", case_id: Optional[str] = None) -> dict:
    """The values that actually occur, for the filter pickers.

    Scoped but NOT filtered: a picker narrowed by the selection made in it
    empties itself after one click, and then the only way back is a page
    reload. The screen used to hardcode this list, which went stale the moment
    an action was renamed or added -- `research.ran` and `evidence.extracted`
    were both missing from it.
    """
    if scope not in SCOPES:
        raise ServiceError(400, "bad_scope", "scope must be one of %s."
                           % ", ".join(SCOPES))
    where, args = _where(scope, case_id, {})

    def distinct(column: str) -> List[dict]:
        return db.rows(conn,
                       "SELECT %s AS value, COUNT(*) AS count "
                       "FROM audit_event WHERE %s AND %s <> '' "
                       "GROUP BY %s ORDER BY count DESC, value"
                       % (column, where, column, column), tuple(args))

    actions = distinct("action")
    # The namespace before the first dot -- `policy` for `policy.published` --
    # which is the granularity the event-type picker works at.
    spaces: Dict[str, int] = {}
    for row in actions:
        spaces[str(row["value"]).split(".")[0]] = (
            spaces.get(str(row["value"]).split(".")[0], 0) + int(row["count"]))

    return {
        "actors": distinct("actor"),
        "actions": actions,
        "action_namespaces": [{"value": k, "count": v} for k, v in
                              sorted(spaces.items(), key=lambda kv: kv[0])],
        "entity_types": distinct("entity_type"),
    }


def from_query(conn, query: Dict[str, str]) -> dict:
    """Read the filters off a query string. Unknown keys are refused.

    Refused rather than ignored, because a typo in an audit filter that
    silently widens the result set is how somebody concludes an event is not
    in the trail when it is -- or that it is when they were looking at
    everything.
    """
    allowed = {"scope", "case_id", "actor", "action", "entity_type",
               "entity_id", "since", "until", "q", "limit", "before_id"}
    unknown = sorted(set(query) - allowed)
    if unknown:
        raise ServiceError(400, "unknown_filter",
                           "Unknown filter(s): %s. Known filters are %s."
                           % (", ".join(unknown), ", ".join(sorted(allowed))))
    return search(
        conn,
        scope=query.get("scope") or "all",
        case_id=query.get("case_id") or None,
        actor=query.get("actor") or "",
        action=query.get("action") or "",
        entity_type=query.get("entity_type") or "",
        entity_id=query.get("entity_id") or "",
        since=query.get("since") or "",
        until=query.get("until") or "",
        q=query.get("q") or "",
        limit=query.get("limit"),
        before_id=query.get("before_id"),
    )
