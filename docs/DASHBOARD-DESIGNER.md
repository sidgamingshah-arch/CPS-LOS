# Dashboard Designer (U5 lane e)

A dashboard is a set of KPI, TABLE and BAR widgets over the governed report datasets (Theme M). Every widget is
read **as its reader**: the server resolves the signed-in person's report scope and runs the widget's definition
through the same `ReportEngine` that `POST /portfolio/api/reports/run` uses, for that person. A dashboard never
widens what a person may read, never adds two currencies of a field that declares its currency, and never writes a
figure of record. (EXPOSURE_BOOK `ead`, `rwa` and `capitalRequired` and RATING_BOOK `ead` declare no currency field
today, so a dashboard over them is not bound: see "The one-currency binding".)

Two kinds of dashboard:

- **Shared**: a `DASHBOARD_DEFINITION` master record (config-service, maker-checker on Master Data). None ships; a
  bank authors every one. It is one global record: a jurisdiction is refused 400 at submit, in a bulk and at approval
  (`DashboardDefinitionPolicy.requireGlobal`), and the read-time `DASHBOARD_NOT_GLOBAL` hold stays for a row
  written beneath the API.
- **Personal**: the reader's own, stored in portfolio-service (`personal_dashboards`), seen by nobody else.

Screen: **Dashboard Designer** (`dashboarddesigner`, Reports & Operations), for the holders of `report-run`.

## The payload

```
{ "title": "…", "description": "…", "active": true,
  "widgets": [
    { "id": "pipeline-inr", "kind": "KPI" | "TABLE" | "BAR", "title": "…", "dataset": "PIPELINE",
      "dimensions": ["status"], "measures": [{ "field": "requestedAmount", "agg": "SUM", "as": "amount" }],
      "filters": [{ "field": "currency", "op": "EQ", "value": "INR" }],
      "sort": [{ "by": "amount", "dir": "DESC" }], "limit": 30,
      "position": { "row": 0, "col": 0, "width": 4, "height": 1 } } ] }
```

Structural rules (helix-common `DashboardDefinitionPolicy`, run by config's `MasterController.gate()` at submit,
bulk and approval, and again by portfolio on every read):

- Closed keys at every level. The record key is `[a-z0-9][a-z0-9-]{0,59}`; a widget id is `[a-z0-9][a-z0-9-]{0,39}`.
- The title is 1–120 characters with no `<` or `>`. The description is at most 500. `active` is a boolean.
- A dashboard holds 1–12 widgets, with unique ids.
- The grid has 12 columns and 24 rows. `col + width ≤ 12`, the height is at most 6, and no two positions overlap.
- The canonical payload is at most 15,000 characters.
- Widget shapes:
  - KPI: no dimensions, one measure, no sort, no limit.
  - TABLE: 0–4 dimensions, 1–6 measures, limit 1–200 (default 50).
  - BAR: one dimension, one measure, limit 1–30 (default 30).
- The aggregations and operators are the engine's. At most 20 filters. BETWEEN takes two scalars; IN / NOT_IN take
  1–100 scalars; every other operator takes one scalar.
- A sort names a dimension or a measure alias.
- `LINE` is refused ("not built in this release").

Reference rules (portfolio `DashboardReferences`, against the live dataset catalogue, at the lint door, preview,
personal save and every read):

- The dataset is in the catalogue.
- Each dimension is a dimension field, and each measure field is a measure.
- SUM / AVG / MIN / MAX need a number field.
- Each filter's operator is allowed for its field's type.

## The one-currency binding

A widget with a money measure (any aggregation but COUNT over a field that states a currency field) must be bound
to one currency, or it is refused `DASHBOARD_WIDGET_CURRENCY_UNBOUND`:

- **KPI and BAR**: a filter on the currency field, op `EQ`, value `[A-Z]{3}`. A BAR may not use the currency field
  as its dimension.
- **TABLE**: that filter, or the currency field as a dimension (`PER_ROW`: each row in its own currency).

Where the engine still cannot settle a currency (`MIXED` / `NOT_STATED`), the cell is null and the screen reads
**Not stated**.

**The exception.** The binding applies only to a field that DECLARES its currency field in the dataset catalogue
(`FieldSpec.money`). EXPOSURE_BOOK `ead`, `rwa` and `capitalRequired` and RATING_BOOK `ead` are declared as plain
metrics with no currency field, so a widget summing them is not bound and can add two currencies, exactly as
`/reports/run` does over them today. Declaring them is a change to the report datasets (portfolio `reports/`), the
owner's open question Q7 in `docs/handoff/u5-lane-e.md`; until it is decided, do not build a money dashboard over
those fields.

The screen shows a currency only where a field declares it: the card head names the currency an `EQ` filter binds a
non-COUNT money measure to, and a `PER_ROW` cell takes its currency from the dimension column the measure's field
declares — never from a column or filter whose name merely contains "currency".

## Runs as the reader

For each widget, in this order:

1. The person gate: no X-Actor is 400; no directory is 403; a principal kind other than HUMAN is 403 (a declared
   SERVICE, AI agent or the Power BI reader); without `report-run` is 403. The lint door requires `report-define`.
2. The reader's scope (`report-dataset-bankwide`, `report-dataset-own-unit` or `report-dataset-own-book`, in that
   precedence). A refusal is 403. An outage (the own-book read, or any read the own-unit scope needs:
   `UNIT_SCOPE_UNAVAILABLE`) makes the widget `NOT_STATED` with the reason, and the list answers 502. An `OWN_UNIT`
   answer (the list, GET shared and every widget run) also carries `scopeUnit` (the unit's code, as the dataset-rows
   read does) and `scopeUnitName` when the unit states one; no other scope carries either key. A holder of own-unit
   and own-book whose ACTOR_ROLE names no unit reads `OWN_BOOK`, and the note saying so is in the widget's
   `result.warnings`.
3. An unscoped dataset (for example `EXPOSURE_BOOK`) is answered only to a bank-wide reader. For anyone else the
   widget is `NOT_STATED` ("read bank-wide only"), and nothing runs.
4. `ReportEngine.run(definition, reader, context)`. Its `REPORT_EXECUTED` audit names the reader. An owner outage, or
   a dataset past the engine's row cap, makes the widget `NOT_STATED`, never zero rows.

Each widget is its own request, so one slow or failed owner affects only its own card.

## Endpoints (portfolio-service, gateway `/portfolio`)

| Method · path | Who | Answer |
|---|---|---|
| `GET /api/dashboards` | report-run | `readAs`, `scope` (+ `scopeUnit`, `scopeUnitName` for OWN_UNIT), `shared {state READ / NOT_STATED, reason, items}`, `personal` items |
| `GET /api/dashboards/shared/{key}` | report-run | the definition, `source SHARED`, `readAs`, `scope` (null + `scopeReason` on an outage) |
| `GET /api/dashboards/shared/{key}/widgets/{id}?version=` | report-run | one widget run: `state STATED / NOT_STATED`, `reason`, `result`, `definition` |
| `POST /api/dashboards/widgets/preview {widget}` | report-run | one widget run, unsaved |
| `POST /api/dashboards/definitions/validate {recordKey?, payload}` | report-define | `{valid, widgets}`, or 400 naming every problem |
| `GET /api/dashboards/personal` | report-run | the reader's own items |
| `GET /api/dashboards/personal/{key}` | the owner | the definition, `source PERSONAL` |
| `GET /api/dashboards/personal/{key}/widgets/{id}?version=` | the owner | one widget run |
| `PUT /api/dashboards/personal/{key} {title?, definition, baseVersion?}` | the owner | the saved item |
| `DELETE /api/dashboards/personal/{key}?version=` | the owner | `{key, deleted}` |

The three widget-run doors (a shared widget, a personal widget, the preview) ride the gateway's
`portfolio-service-long` route (600 s). One run reads, in sequence and each strict at 5 s connect + 30 s read, the
role directory, the dashboard registry (a shared widget), the reader's scope (four reads for OWN_UNIT, two for
OWN_BOOK) and the dataset's owners (one to four reads; an org roll-up is four), so its chain can reach about 335 s,
past the default route's 120 s. The answer to a slow owner is then the widget's own NOT_STATED, never a gateway 504.
`COMPLIANCE_RULE_EVENTS` reads the audit trail once per event type (31 reads) and has no run budget yet, so its
worst chain is longer than any route, through a widget or a report door alike; a run budget for that dataset is a
follow-up.

The three reads that resolve the reader's scope ride the same route: the list (the scope, then the registry),
`GET shared/{key}` (the registry, then the scope) and `GET personal/{key}` (the scope). An OWN_UNIT scope alone is
four such reads (the org structure, the org units, the counterparties, the applications), 140 s, so the list and
`GET shared/{key}` can reach 175 s before any role-directory read (2 s connect + 3 s read each), past 120 s. A slow
owner is then answered by portfolio itself (late, or with the documented 502 / `scope: null` and
`UNIT_SCOPE_UNAVAILABLE` when a read times out), never by a gateway 504. The gateway keeps one `-long` route per
service (the convention `docs/HTTP-CLIENT-INVENTORY.md` states), so the personal dashboard's `PUT` and `DELETE`, which
share its read's path, ride the route too. That is harmless: their chain is the role directory and a local write. The
personal list and the lint door stay on the default route.

The report doors a widget is compared with ride the same route: `POST /api/reports/run`, `GET /api/reports/{key}/run`
and `GET /api/reports/datasets/{key}/rows` resolve the reader's scope and then read the dataset's owners, each read
strict at 5 s connect + 30 s read. An own-unit reader of a four-read org roll-up is eight such reads, 280 s. A saved
report also reads its definition from config-service, after the `REPORT_RUN` role-directory check and before the
scope: 315 s, not counting the role-directory reads (2 s connect + 3 s read each). A slow owner is then answered by
portfolio itself, as for a widget. The dataset list (`GET /api/reports/datasets`, no remote read),
the report lint door (`POST /api/reports/definitions/validate`) and the scheduled-send log
(`GET /api/reports/schedule-runs`) read no owner (the last two only the role directory) and stay on the default
route.

The scheduled send's run-now, `POST /api/sweeps/report-schedule-sweep/run-now`, rides the same route by its exact
path. `ScheduledSweepController` runs the pass through `ScheduledSweepRunner` in the request thread
(`ClusterLock.runIfFree` runs the task where it is called), so the answer waits for the whole pass. After the role
directory's principal-kind check the pass reads the `REPORT_SCHEDULE` list, then for each due schedule its saved
report's definition and the dataset's owners, each strict at 5 s connect + 30 s read, then writes locally (the notice
is delivered off the request thread). It reads as `system.report-reader`, which is bank-wide, so the scope costs only
role-directory reads. One due schedule of a four-read org roll-up is about 210 s, and two of a one-read dataset about
175 s, past 120 s (role-directory reads not counted). Nothing caps the due schedules in one pass, so a fourth
four-read schedule passes the route's 600 s too, as one `COMPLIANCE_RULE_EVENTS` schedule does alone; a pass budget
is the same follow-up as that dataset's run budget.

Portfolio's other sweep, the CBS outbox's `POST /api/sweeps/cbs-delivery-sweep/run-now`, rides the route for the same
reason. After the `CBS_ENDPOINT` read (35 s) it claims each due row, PENDING or HELD. A claim checks the endpoint's host
on the CBS egress channel: a host on the boot list (`HELIX_CBS_EGRESS_ALLOWED_HOSTS`) passes at once, and any other
host reads the `LLM_EGRESS_ALLOWLIST` master (35 s). That copy is kept for 10 s from when the read began, and a failed
read is kept the same way, so with posts slower than 10 s (or a read that slow) the read comes about once a claim. A
claim that is not held posts at its record's `timeoutMs` (3 s connect + up to 30 s) and stores the answer in the DMS as
evidence; the store adds a configured scanner (an HTTP scanner at 5 s connect + 30 s, a command at 30 s) or, on the S3
store, the put (5 s + 60 s). At most 20 posts a pass (`helix.portfolio.cbs-delivery.max-per-pass`), and a HELD claim is
not counted: a HELD row is due on every pass, and one held because its host is off the channel has paid the master
read. Three posts at the ceiling pass 120 s; twenty pass the route's 600 s too (at least about 695 s on the boot list,
about 1395 s with a master read per claim, before any scanner, S3 or HELD time), the same pass-budget follow-up. The
sweep status read (`GET /api/sweeps`) stays on the default route, and so does a run-now of any name not listed, so a
new portfolio sweep is placed only once its own chain is counted.

Personal dashboards belong to their owner. The owner is compared by `ActorIdentity.same`, so a different letter
case is the same person. Anyone else reads 404, never 403. Writes are locked under
`KeyedLock("personal-dashboard", ownerKey)` as the first statement, backed by a unique index. The cap is 20 per
owner (`helix.dashboards.personal.max-per-owner`). Every save and delete is audited HUMAN
(`PERSONAL_DASHBOARD_SAVED` / `_DELETED`), with the version and the definition's sha256, never the definition.

## Refusal codes

| Code | Status | When |
|---|---|---|
| `DASHBOARD_DEFINITION_INVALID` | 400 at submit / bulk / approval / lint / preview / save; 409 at read | a structural or reference rule fails |
| `DASHBOARD_WIDGET_CURRENCY_UNBOUND` | 400 (as above) | a money measure has no one-currency binding |
| `DASHBOARD_RECORD_AMBIGUOUS` | 409 | more than one ACTIVE line of one key |
| `DASHBOARD_NOT_GLOBAL` | 409 at read | the ACTIVE record names a jurisdiction (a dashboard is one global record). Config refuses a jurisdiction 400 at submit, in a bulk and at approval, so only a row written beneath the API can be held so |
| `DASHBOARD_NOT_PERSON_APPROVED` | 409 | the maker or checker is blank, the same person, or not a HUMAN principal |
| `DASHBOARD_REGISTRY_UNAVAILABLE` | 502 (the list's shared section NOT_STATED) | config-service cannot be read |
| `DASHBOARD_DEFINITION_MOVED` | 409 | a widget run names a version that is no longer current (shared or personal) |
| `PERSONAL_DASHBOARD_EXISTS` | 409 | a create (no baseVersion) of a key the owner already holds |
| `PERSONAL_DASHBOARD_MOVED` | 409 | a save or delete at a stale version |
| `PERSONAL_DASHBOARD_LIMIT` | 409 | the owner already holds the cap |
| `READ_ONLY_PRINCIPAL` | 403 | the Power BI reader on any write |

A held shared record shows as HELD in the list, with its reason. Reading it is a 409, and none of its widgets run.

## The screen

- **Dashboards tab**: pick a shared or personal dashboard. Each widget is a card stating "Read as <reader> · scope
  <kind>" and its sources. The widgets are grouped by stored row, in column order.
  - KPI: tiles.
  - BAR: `Progress` bars scaled to the largest stated value. A null bar is "Not stated" and draws nothing. A
    negative value shows the widget as its table.
  - TABLE: a full DataTable with CSV, Excel and Print.
  - NOT_STATED: one warning with its reason.
  - A held dashboard is one refusal and no widget.
  - "Make a personal copy" opens a shared dashboard in Design under a new key.
- **Design tab**: build widgets with preview. A money measure asks for its currency. The other actions:
  - **Save to my dashboards** and **Delete** act on your own dashboard.
  - **Check for sharing** runs the lint door.
  - **Propose as shared** submits a `DASHBOARD_DEFINITION` for approval by a different person.

## Not built

- `LINE` widgets (Tier 2): refused by the policy.
- Width and height are validated and stored but not drawn. A 12-column grid needs a foundation primitive.
- Dashboard schedules and audiences (who a shared dashboard is offered to). Every holder of `report-run` sees every
  shared dashboard; what each widget shows is narrowed by their own scope.

Suites: `scripts/e2e_dashboard_designer.py` (API, shared stack plus a private stack) and
`frontend/e2e/dashboard_designer_ui.mjs` (stack-free and `--stack`).
