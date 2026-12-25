# Unit-scoped reads (U3 lane b)

A person can be given a read of **their unit**: the deals booked in their own org unit or anywhere below it. This
covers the governed report datasets, the decision memory, a deal list and a read-only opportunity book. The unit is the
one their `ACTOR_ROLE` record names (`orgUnit`, U1f), placed in the governed `ORG_UNIT` tree (U1f; placement as in the U2a rollups). The shared rule
lives in helix-common `com.helix.common.org.UnitScope`.

**As shipped nobody holds a unit scope, so every read is byte-identical to before.** A bank grants it per surface.

## 1. Three scopes and their precedence

| Scope | Who reads it | What it shows |
|---|---|---|
| `BANKWIDE` (`BANK_WIDE` in the decision memory) | holders of `report-dataset-bankwide` / `decision-memory-bankwide` | every row |
| `OWN_UNIT` | holders of the surface's `-own-unit` action, with an ACTIVE `orgUnit` | the unit's rows (§2), plus their own book when they hold own-book too, plus the rows naming them |
| `OWN_BOOK` | holders of `report-dataset-own-book` / `decision-memory-own-book` (RM) | the counterparties whose `rmId` is the reader (read live) and their deals, plus the rows naming them |

Precedence is **BANKWIDE > OWN_UNIT > OWN_BOOK**: a reader holding several gets the widest. A person granted a unit
scope never sees fewer rows than the own book they already held (the union, §4), and never more than the two together.

Every count and list in a scoped answer is taken within the scope, with two exceptions in the decision memory, for
`OWN_BOOK` and `OWN_UNIT` alike (unchanged since the own-book scope shipped): `status.index.entries` is the size of the
whole index (beside `entriesInScope`, which is the reader's), and `precedents.selectionRule[].excludedCount` is counted
over every bank-wide candidate before the scope filters them.

## 2. Where a row belongs

- **A deal-level row is judged by its deal.** A row carrying an application reference is in the unit when that
  APPLICATION's `branchCode` is the reader's unit or a unit below it. The counterparty's home branch is then not
  consulted: a B1-homed counterparty's deal booked at B4 is outside a B1 reader's unit, and a B4-homed counterparty's
  deal booked at B1 is inside it.
- **A counterparty-level row** (no application reference: a relationship closure, a counterparty row of the unit book)
  is judged by the counterparty's `homeBranchCode`.
- **An unplaced deal** (no `branchCode`, or one the tree does not place) is in no unit, not even at the root.
- **A row naming the reader** in an actor field (router, decider, assignee, owner) is always admitted, as in own book.

Consequences:

- a `TASKS_SLA` row on a subject that is not an application is admitted only when it names the reader;
- `USERS_SLA` admits only the reader's own row (a per-person rollup has no deal);
- the `_BY_ORG` rollups narrow exactly as their base datasets do;
- datasets with no scope rule stay bank-wide only: an OWN_UNIT reader is refused 403 there, as an OWN_BOOK reader is.

Every read is live. Nothing about a unit is copied into a report row, the decision-memory index or an opportunity
action, so moving a deal to another branch (`POST /origination/api/applications/{ref}/branch`) or a person to another
unit (their ACTOR_ROLE) changes what they read: a branch move at once, a person's unit move within the RBAC cache
window (`helix.rbac.cache-ttl-seconds`, 5 s) or at once after a cache invalidate.

## 3. The four actions and how a bank grants one

| Action | Surface | Endpoint(s) |
|---|---|---|
| `report-dataset-own-unit` | governed report datasets | `GET /portfolio/api/reports/datasets/{key}/rows`, `POST /portfolio/api/reports/run` |
| `decision-memory-own-unit` | decision memory | `GET /decision/api/decision-memory/**` (search, entries, status, related, precedents, analytics) and `POST …/ask` |
| `deal-list-own-unit` | the unit's deal list | `GET /origination/api/applications/in-unit` |
| `opportunity-own-unit` | the read-only unit book | `GET /decision/api/opportunities/unit-book` |

Each ships with **no role** (its `ACTION_ROLE` record lists `roles: []`; declared in
`config/base-posture/in-force.d/u3-b.json`). To grant one, submit a new version of `ACTION_ROLE/<action>` naming the
roles, approved by a different person (maker-checker), and give each holder an ACTIVE `orgUnit` on their ACTOR_ROLE.
The report reads also need `report-run`, as today.

- The deal list returns the same rows as `GET /origination/api/applications`, in the same order, narrowed to the unit,
  with `{scope, count, applications}`. The ordinary deal list and every other screen are unchanged; the Deals page
  shows it only through its opt-in **My unit's deals** view.
- The unit book scores the unit's ACTIVE obligors (by home branch) with the same governed `OPPORTUNITY_SCORING` the
  RM's book uses, states each obligor's RM of record, and is advisory: a unit reader records no action (that stays the
  RM of record's or an RM head's) and the book contacts no one. A unit larger than
  `helix.opportunities.unit-book.max-obligors` (default 200) is refused, never truncated.

## 4. Union and fallback

- **Union.** A reader holding both own-unit and own-book reads the unit's rows plus their own book. The answer states
  both (decision memory: `unit`, `unitDeals`, `bookCounterparties`).
- **Fallback.** A reader holding own-unit AND own-book whose ACTOR_ROLE names no unit, or a unit that is not ACTIVE,
  reads `OWN_BOOK` exactly as before, with a note saying why: a warning on the report answer, `unitNote` in the
  decision memory's scope. An outage or the person-only refusal never falls back.
- A reader holding own-unit alone, with no unit, is refused (`UNIT_NOT_STATED`): there is nothing to fall back to.

## 5. Refusals

| Code | Status | When |
|---|---|---|
| `UNIT_SCOPE_UNAVAILABLE` | 502 | the org masters, the application list or the counterparty list could not be read; nothing is shown or counted, never zero rows |
| `UNIT_SCOPE_DIRECTORY_UNREADABLE` | 503 | on the deal list and the unit book, the directory could not be read under the fail-open posture; on any other surface, only when it becomes unreadable between the role check and the unit read (`UnitScope.resolveReader`). A readable directory always states a kind (HUMAN by default), and one naming no unit is 403 `UNIT_NOT_STATED`, never 503. Under an outage before the role check, the report datasets keep their existing 403 and the decision memory its narrowest `OWN_BOOK` |
| `UNIT_NOT_STATED` | 403 | the reader holds an own-unit action but their ACTOR_ROLE names no org unit (and no own-book to fall back to) |
| `UNIT_NOT_ACTIVE` | 403 | the named unit is absent or retired (same fallback rule) |
| `UNIT_SCOPE_PERSON_ONLY` | 403 | the reader is not a person (a SERVICE or AI principal, by name or declared kind) |
| `UNIT_BOOK_TOO_LARGE` | 409 | the unit book exceeds its cap; read a lower unit's book |

An ACTOR_ROLE with two ACTIVE lines (the default and a jurisdiction line) naming different org units is read as
whichever line the directory lists last; it is not refused. Author one line per person.

A reader holding none of the scopes gets the existing 403, whose text now names all three actions
(bank-wide, own-unit, own-book). Bank-wide and own-book reads keep working while a unit read is 502.

## 6. What a unit scope is not

A unit scope narrows **what a screen lists**. It is not a confidentiality boundary:

- a deal's own pages (`/origination/api/applications/{ref}`, the case view, the risk and decision reads) are read as
  before, by whoever could read them before;
- the read-only reporting principal (`powerbi.reader`) is a SERVICE principal: it reads bank-wide and never a unit
  scope;
- nothing here moves a rating, price, capital figure, decision, limit, status or branch, and no read writes an audit
  event on a deal (`scripts/e2e_unit_scoped_reads.py`).
