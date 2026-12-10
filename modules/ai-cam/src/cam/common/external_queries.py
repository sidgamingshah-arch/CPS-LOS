"""What a section asks the outside world, and how it gets its own answer back.

## The problem this solves

External grounding was fetched ONCE per run per connector kind, keyed on the
borrower's name and its industry, and every section that had opted in received
the whole pool. So the section on industry outlook and the section on management
reputation were handed identical snippets, and neither got what it needed.

A section now DECLARES its queries on its own prompt master. The industry section
asks about demand and input costs; the risk section asks about litigation and
adverse media; Financial Analysis asks for nothing, because its figures must come
from the statements and web text is the last thing it should be reading.

## Why the queries are resolved at RUN CREATION and not per section

Because everything else about a run is. Collecting every declared query, filling
its placeholders, de-duplicating, and fetching each distinct one once preserves
four properties the run-level fetch already had, all of which a per-section
vendor call in the worker would break:

- **one call per distinct need** — two sections asking the same question pay once;
- **an immutable snapshot** — the memo records what the web said when it was
  drafted, so disclosure is deterministic and a retry re-reads the snapshot rather
  than a changed web;
- **a bounded bill** — cost scales with distinct queries, not with sections, and a
  26-section format does not mean 26 vendor calls;
- **no vendor call on the drafting path** — a section retried at 2am does not
  depend on a search vendor being up.

## The token subset, and why it is smaller than the run's

A query may interpolate only the placeholders in ``QUERY_TOKENS``. That is a
deliberate SUBSET of what a prompt may use: ``{{industry_kpis}}`` and
``{{exchange_rates}}`` render as multi-line blocks, and a block pasted into a
search box is not a search — it is a wasted vendor credit and a nonsense result
the model then has to be trusted to ignore. Refusing them at publish is cheaper
than explaining them afterwards.
"""
from __future__ import annotations

import hashlib
import re

#: Doctype prefix marking a grounding document that came from OUTSIDE the bank:
#: `external_news`, `external_web`. Named here rather than in the connector, so
#: the citation boundary and the fetcher agree on what "external" means by
#: construction — the guarantee is only as good as both ends using one rule.
EXTERNAL_DOCTYPE_PREFIX = "external_"


def is_external(doctype_code: str) -> bool:
    """Whether a grounding doc came from outside the bank's own file.

    The distinction that matters for FIGURES. A document the bank holds is
    evidence: it was received, hashed, tagged and attributed. A web snippet is
    context — worth reading, worth quoting in prose, and not something a credit
    figure may rest on. See ADR-0026.
    """
    return (doctype_code or "").startswith(EXTERNAL_DOCTYPE_PREFIX)


#: How many queries one section may declare. Cost control with a governance
#: flavour: a section that needs five different web searches to be written is a
#: section whose prompt has not been thought through.
MAX_QUERIES_PER_SECTION = 4

#: A query is a search box, not a prompt.
MAX_QUERY_CHARS = 200

#: Placeholders a query may interpolate — a subset of the run's, by design. See
#: the module docstring: a rendered block in a search query is a wasted credit.
QUERY_TOKENS = frozenset({
    "borrower_name",      # the transaction's obligor
    "subject_name",       # THIS block's party — a guarantor on a per-entity section
    "industry_name",      # resolved to the party's own industry where it stated one
    "exposure_countries",
    "case_type",
    "relationship",
    "presentation_currency",
    "today",
})

#: Reserved keys for the run-level default fetch, which is what a section that
#: declares no queries of its own still receives. Namespaced so they can never
#: collide with a declared query's key.
DEFAULT_KEY_PREFIX = "default:"

_TOKEN = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")


def tokens_in(query: str) -> set[str]:
    return set(_TOKEN.findall(query or ""))


def unknown_tokens(query: str) -> list[str]:
    """Tokens a query names that a query may not use. Sorted, for a stable
    message an administrator can act on."""
    return sorted(tokens_in(query) - QUERY_TOKENS)


def names_subject(spec: dict) -> bool:
    """Whether this query is about THIS BLOCK's party rather than the borrower.

    A per-entity section drafts one block per assessed party, so a query naming
    the subject has to be fanned out — screening a guarantor's adverse media
    against the guarantor, not against the obligor the memo is titled after.
    """
    return "subject_name" in tokens_in(spec.get("query") or "")


def query_key(kind: str, query: str, recency_days=None, max_items=None) -> str:
    """A stable, short key for one resolved query.

    Computed HERE and nowhere else. Run creation keys the snapshot with it and the
    worker looks its own results up by it, so a second implementation would mean a
    section silently receiving nothing whenever the two drifted — the failure
    would look exactly like a connector returning no results.

    The recency and item cap are part of the identity: two sections asking the
    same words over different windows are asking different questions, and merging
    them would hand one of them results it did not ask for.
    """
    seed = f"{kind}|{(query or '').strip().lower()}|{recency_days or ''}|{max_items or ''}"
    return f"{kind}:{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:12]}"


def resolve(specs: list[dict], placeholders: dict) -> list[dict]:
    """Declared queries with their placeholders filled and their keys computed.

    Returns ``[{key, kind, query, recency_days, max_items}]``, de-duplicated by
    key within the call. A query left with an unresolved token is DROPPED rather
    than sent: `resolve_placeholders` substitutes `[not available]` for anything
    it cannot fill, and searching for "Acme Steel [not available] outlook" spends
    a credit to retrieve noise. Publication-time validation is what stops this
    happening at all; this is the belt to that braces, for a spec published before
    the validation existed.
    """
    from cam.common.placeholders import resolve_placeholders

    out: list[dict] = []
    seen: set[str] = set()
    for spec in specs or []:
        kind = (spec.get("kind") or "").strip()
        raw = (spec.get("query") or "").strip()
        if not kind or not raw:
            continue
        # returns (text, missing) — the missing list is the reason to drop, and
        # is more direct than looking for the substituted marker in the text
        filled, missing = resolve_placeholders(raw, placeholders)
        filled = filled.strip()
        if not filled or missing:
            continue
        key = query_key(kind, filled, spec.get("recency_days"), spec.get("max_items"))
        if key in seen:
            continue
        seen.add(key)
        out.append({"key": key, "kind": kind, "query": filled,
                    "recency_days": spec.get("recency_days"),
                    "max_items": spec.get("max_items")})
    return out


# ------------------------------------------------------ reading the snapshot
#
# A run's `connector_context` exists in two shapes, and ANY code that reads one
# must handle both:
#
#   {"<query key>": {kind, query, recency_days, max_items, docs: [...]}}
#   {"<connector kind>": [docs]}                       # runs created before this
#
# Kept in one place because the two readers drifted apart the first time: the
# router understood both, the disclosure trailer assumed the legacy list, and it
# raised `AttributeError` on the first run that used a declared query — killing
# the memo at finalisation, on exactly the runs the feature was built for.


def _entry_docs(entry) -> list[dict]:
    """The documents in one snapshot entry, whichever shape it is in."""
    if isinstance(entry, dict):
        return [d for d in (entry.get("docs") or []) if isinstance(d, dict)]
    if isinstance(entry, list):           # legacy: kind -> [docs]
        return [d for d in entry if isinstance(d, dict)]
    return []


def snapshot_docs(snapshot: dict) -> list[tuple[str, dict]]:
    """``(connector kind, document)`` for EVERY document in the run's snapshot.

    For DISCLOSURE, which asks what the run read rather than what one section
    asked for — so it names everything consulted, including a result no section
    ended up being grounded on. `select` answers the other question, and the two
    share `_entry_docs` so they cannot disagree about what is in the snapshot.
    """
    out: list[tuple[str, dict]] = []
    for key, entry in (snapshot or {}).items():
        kind = entry.get("kind") if isinstance(entry, dict) else key
        for doc in _entry_docs(entry):
            out.append((str(kind or key), doc))
    return out


def select(specs: list[dict], placeholders: dict, snapshot: dict) -> list[dict]:
    """The grounding docs THIS section asked for, out of the run's snapshot.

    Three shapes are read, because three exist in the wild:

    - a section that declared queries takes its own keys, and nothing else;
    - a section that declared none takes the run-level default, which is what
      every opted-in section used to receive;
    - a run created before any of this has a snapshot keyed by connector KIND
      whose values are plain lists. Its sections keep behaving exactly as they
      did — a memo half-drafted before an upgrade must not change what its
      remaining sections are grounded on.
    """
    snapshot = snapshot or {}

    def docs_at(key: str) -> list[dict]:
        return _entry_docs(snapshot.get(key))

    resolved = resolve(specs, placeholders)
    if resolved:
        out: list[dict] = []
        for query in resolved:
            out += docs_at(query["key"])
        return out

    # No declared queries: the run-level default, under either shape.
    out = []
    for key in snapshot:
        if key.startswith(DEFAULT_KEY_PREFIX) or isinstance(snapshot[key], list):
            out += docs_at(key)
    return out
