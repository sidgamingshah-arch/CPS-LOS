# ADR-0016 — One country, one word; and two narrow grants instead of one broad one

**Status:** accepted · **Date:** 2026-08-24

## Context

Three requests arrived together, and two of them turned out to be the same
question: *when you widen something, how much do you widen?*

**The country vocabulary had three names for one thing.** The intake form said
Exposure country. The code list was keyed `booking_country`. `Case` carried a
`booking_country` column, derived as `exposure_countries[0]`, alongside the list.
An admin publishing a country credit policy read "booking" in the masters
workbench and in the validation error, for a field the analyst had been shown as
exposure. ADR-0015's predecessor commit renamed the code list and argued for
keeping the column: it was derived, so the two could not disagree, and schema
changes here are additive only.

**A business administrator could not see the platform working.** It had no
portfolio dashboard — the endpoint required `case:read`, which it does not hold —
and its audit scope was `master.*` and `settings.*`, so the run it had just
watched was absent from the trail.

**The segment code and its label had come apart.** The label said Privileged
Client Group; the code still said `priority`.

## Decision

### One word, and no derived second home for it
`Case.booking_country` is removed: the column, the request shorthand that fed it,
the response field, its key on the run's immutable `resolution`, the two
placeholder fallbacks that read it when the list was empty, and every line of
prose that named it. The only country concept is `exposure_countries` — a list,
primary first, capped at three.

The previous argument for keeping it was correct on its own terms and wrong in
aggregate. "Derived, so they cannot disagree" answers a consistency question
nobody was asking. The real cost was that a word the bank had stopped using
stayed alive in the schema and the API — so every future reader had to learn that
"booking" meant "exposure" here. The first entry of the list is the primary
because the analyst put it first, and nothing stores that separately.

**Renaming a master is not the same as publishing one.** The code-list rename
published a new key, `exposure_country`; the old `booking_country` item stayed
published, kept appearing in the masters workbench, and kept travelling in the
environment-portability export bundle — which the import path accepts without a
single validation error, so the retired word would have reappeared in every
environment built from a bundle. The seeder now RETIRES it through the ordinary
maker-checker route (`SUPERSEDED_CODELISTS` in `seed_cbuae_format.py`), which
unpublishes it, empties what it resolves to, and drops it from the bundle.

The item row itself remains listed with no published version, and that is
deliberate — the retire endpoint has no DELETE, because a memo generated under a
master must stay explicable. So the honest claim is that the old key is retired
and resolves nothing, not that every trace of it is erased.

The segment code moves with its label: `priority` becomes `privileged`, together
with the `parent_code` of its ten products. A product whose parent segment no
longer exists disappears from the dependent dropdown, so the two halves cannot
be renamed apart. The data migration was explicitly waived.

### `analytics:read`, not `case:read`
The portfolio dashboard is gated on a new capability held by business_admin,
analyst, reviewer and auditor.

`case:read` was the obvious grant and it overpays by an order of magnitude. It
carries nine record-level endpoints in the document service, including a
document's extracted text and the corpus-wide retrieval the assistant uses. The
dashboard returns segment × industry aggregates — counts, timings, outcome mixes
— and never a borrower name or a line of memo text. A business administrator is a
maker-checker participant in master configuration; it needs the bank's
throughput, not any borrower's file.

So the aggregate view gets its own capability, and the record-level surface stays
shut. The route guards on `/cases`, `/cases/:id`, `/runs/:id` and `/cams/:id` are
deliberately unchanged, and a test asserts business_admin is absent from all
four. Read scope still narrows per role inside the endpoint: an analyst sees
their own runs.

### The audit trail, less one prefix
business_admin now reads the whole event stream except `user.%`.

"Full" read literally would have included the auth domain — `user.created`,
`user.updated` with its before/after role sets, and `user.login` with sign-in
times. That is it_admin's domain, and business_admin holds no capability for it.
More pointedly: business_admin holds `masters:submit` AND `masters:approve`, with
the checker required to differ from the maker. A maker who can read who holds
approver rights, and when they are at their desk, is precisely what that control
exists to prevent.

The exclusion is one `LIKE` clause and the page states it, because "every event"
would be false by one prefix and the reader of an audit trail is exactly the
reader who would notice.

`_authorize_case_view` admits business_admin too — withholding the lineage pane
from a role that reads every event would leave a page that renders those links
unconditionally answering 403 on half of them. Export stays out: `audit:export`
is a separate capability only an auditor holds, and the two buttons are now shown
only to the role that can use them rather than shown and refused.

### Retiring a column is a schema change, not a code change
`cam.common.db.drop_columns` is the counterpart to `ensure_columns`.

This one was found by attacking the change rather than by testing it. The ORM
model is the only schema definition here and `create_all` never alters an
existing table, so deleting a mapped column leaves the physical column behind.
Every non-optional `Mapped[str]` is NOT NULL with no server default, so the next
INSERT omits it and fails the constraint. **The entire test suite passed** — tests
build the table fresh, so the column they had stopped writing was never there to
violate. Reproduced against a copy of a real development database: every
`POST /api/cases` returned `IntegrityError: NOT NULL constraint failed:
cases.booking_country`, on every transaction, on every deployment that had run
the previous release.

`ALTER TABLE ... DROP COLUMN` is portable across PostgreSQL and SQLite 3.35+.
Where an engine refuses it the failure is logged and startup continues, because
the caller is retiring a field it no longer reads. It is deliberately a separate
function from `ensure_columns`, which runs on every startup of every service and
must never be able to destroy anything.

## Consequences

- In the product's own source the word survives in three deliberate places:
  ADR-0010's record of what was true when it was written, this document, and the
  retirement machinery that has to name what it retires — `drop_columns(...,
  ["booking_country"])`, `RETIRED_CASE_FIELDS` and `SUPERSEDED_CODELISTS`. Plus
  one unrelated use: a prompt's "booking site", meaning which unit booked a limit,
  which is a different banking concept and stays.
- It also survives, correctly, in DATA: the retired master's own versions, and the
  hash-chained audit events that record its publication. Neither is rewritable and
  neither should be.
- A business administrator can read every borrower's *activity* without gaining
  the document record surface — the case list, a document's extracted text, the
  retrieval corpus. That is a narrower line than `case:read` would have drawn and
  a wider one than masters-only; it is the line worth arguing about, so it is
  written down here rather than left implicit in a dependency.
- **The line is not "no borrower content", and this ADR should not be read as
  drawing one.** `output.VIEW_CAPABILITIES` is `("cam:edit", "cam:download",
  "audit:read")`, and its own comment names business admins — so a business
  administrator could already read any finalised memo's full text, before any of
  this. That is a standing decision, not a consequence of this change, and it is
  recorded here because the natural reading of "narrower grant" would otherwise
  overstate what was withheld. Whether an administrator should hold memo read at
  all is a separate question from whether the dashboard needed `case:read`, and it
  is still open.
- `analytics:read` is a precedent: a read-only aggregate view over records a role
  cannot open individually is now a shape the codebase has, and the next such
  view should reuse it rather than reach for `case:read`.
- Any future column removal needs a `drop_columns` call in the owning service's
  startup. A green test suite does not evidence it.
- One asymmetry left standing: business_admin sees strictly more of the audit
  trail than reviewer, which stays case-level. That follows from what each role
  is for — a reviewer reviews credit, an administrator watches the platform — but
  it is the kind of thing an auditor will ask about, and `docs/contracts.md`'s
  capability matrix is where they will check it.
