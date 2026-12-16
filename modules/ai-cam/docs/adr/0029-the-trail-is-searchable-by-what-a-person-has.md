# ADR-0029 — The trail is searchable by what a person has, and readable without JSON

**Status:** accepted · **Date:** 2026-09-08

## Context

The audit trail was complete and unusable, and those are separate problems.

**Complete.** Fifty-eight emit sites across nine services, hash-chained end to
end, scoped per role so an analyst reads their own cases and a business admin
reads everything but the user domain, verifiable in one call, exportable to CSV
and JSON, and with a CAM's full lineage reconstructible from the stream alone
(ADR-0016, FR-F01..F05, AC-4). Nothing about the record needed fixing.

**Unusable, in two specific ways.**

### It could not be searched

Every filter on the page was a free-text box wanting an exact value out of the
platform's own vocabulary: `entity_type`, `entity_id`, `action`, `case_id`,
`actor`. Three of those are closed lists the platform itself defines — and
`AUDIT_ACTIONS` already existed in the front end as a list, used only to
populate a `datalist` hint. Two of them are **UUIDs**.

So the one thing a person arrives at an audit trail holding — a borrower's name,
a filename off a report, a content hash from a finding — could not be typed
anywhere. An auditor asking "what happened on Acme Steel" had to go and find the
case's UUID somewhere else first, then paste it in. There was also no date
range, which is how auditors actually scope work.

### It could not be read

A row expanded to this:

```
<pre>{JSON.stringify({seq, entity_id, case_id, run_id, cam_id,
                      correlation_id, detail, prev_hash, hash}, null, 2)}</pre>
```

Two things wrong. `prev_hash` and `hash` are the chain's plumbing rendered as if
they were content, so `prev_hash` read as a fact about the event. And every
action's `detail` has a **different shape**, because every action records a
different thing: `settings.updated` carries `before` and `after` objects,
`cam.section_restored` carries the version it came from, a tagging event carries
a doctype, a method and a confidence. A single dump answers none of those
questions well and the before/after one not at all.

### The constraint that shaped the answer

Searching by name requires the trail to *hold* names. It held IDs only.

Two ways to get a name: resolve it at query time by calling the other services,
or capture it at emit time. Query-time resolution is wrong twice over — a broken
dependency breaks search, and a name looked up **today** would find a renamed
borrower under the name it has now rather than the name on the memo that was
signed. An audit trail is a record of what was, so the name has to be a snapshot
like everything else on the row.

And capturing it has a hard constraint. `hash = sha256(prev_hash +
canonical_json(core_fields))`. Adding a field to `core_fields` changes the
expected hash of **every event ever written**, so `verify-chain` would report
tampering on a database nobody has touched — a catastrophic false positive in a
bank's audit tool.

## Decision

**Names are captured at emit time, inside `detail`, where the hash already
covers them. A separate indexed column mirrors that copy for search. And each
action family gets a rendering that says what happened.**

### 1 — `detail["entity_label"]` is the record; the column is an index

`audit.emit` takes an optional `entity_label` and folds it into `detail` via
`with_label`, a pure function that does the whole of the decision and none of the
plumbing:

- **into `detail`**, so the hash protects it and **not one existing link
  changes**;
- **capped at 200 characters**, because a label is a search handle, not a
  payload: a truncated borrower name is still findable and a document's first
  paragraph is not an index;
- **`setdefault`, not assignment** — an emitter that already recorded a label of
  its own meant something by it;
- **on a copy**, because the emitter's `detail` is often a literal reused in a
  loop.

The `entity_label` **column** is written at append time *from the protected copy
in `detail`*, never from a separate field on the request. That distinction is the
design: an index that can be set independently of the record it indexes is a
second, unprotected record. It stays out of `core_fields` (so the chain is
untouched) and out of `to_dict` (so a reader always takes the label from the
protected copy). Rows written before the column existed get an empty one and
stay findable by every other means; nothing is rewritten, because this table has
no `UPDATE` path anywhere in the platform and adding one to backfill a search
index would be the first.

### 2 — One labelled event per subject is enough

`GET /api/audit/entities?q=` groups the scoped trail by `(entity_type,
entity_id)` and reports each subject with its label, its event count, and when
it was first and last touched. So a name only has to be on **one** of a
subject's events for that subject to be findable — and picking it reaches the
whole history by id.

That is why the label goes where a name is naturally to hand rather than onto all
58 call sites: `case.created` (the borrower), `document.uploaded` (the filename),
`run.started` (the borrower), `cam.created` (the borrower from the memo's own
snapshotted placeholders), and every master event (its key, which is what an
administrator calls it).

The resolver is built on `_visible` and `_scoped`, the same two filters the event
list uses, applied at the same place — a read filter enforced in one query is not
enforced, and an analyst must not be able to enumerate through the resolver what
the event list would withhold. Where more than 40 subjects match, the total is
still reported: a list nobody can read is a list nobody picks from, and one that
silently stops is worse than one that says it stopped.

Two ways through from a match:

- **the subject** — filter by its `entity_id`, dropping the search term, because
  the reader has answered the question the term was asking and leaving it on
  would keep excluding this subject's own events that never mentioned the name;
- **the whole transaction** — filter by its `case_id`. The case is the container
  that makes "show everything" meaningful: a run, a memo, its sections and its
  documents all carry the same `case_id`, so one filter reaches events that never
  mentioned the borrower at all.

### 3 — `search` matches what a person might have

The name first, then every identifier — **including the `case_id`, `run_id` and
`cam_id` a row merely REFERENCES**, so a run id pasted from a log finds that
run's sections and not only the one row it is the subject of — then the actor,
the action, the correlation id, and finally the **detail text**. That last is a
`LIKE` over serialised JSON: slower, and the only way to reach a content hash or
a rejected revision's reason, which nobody thought to index and which is exactly
what an auditor arrives holding.

`from_ts`/`to_ts` take a date or a datetime. A bare date at the `to` end means
the **end** of that day: read literally it is that day's midnight, so a range
typed as one day would return its first instant and look like an empty day. An
unparseable date is a 400 naming the field, not a silently ignored filter.

### 4 — The export carries every filter that narrowed the screen

It took `case_id` and `cam_id` only, so an auditor who had narrowed to one
borrower and one week exported the whole trail and narrowed it again by hand. It
now accepts every filter the list does, and the CSV gains a **`subject`** column
holding the recorded name — a spreadsheet of UUIDs is the screen's old problem
moved into Excel.

### 5 — Per-action renderings, with a fallback that is never blank

`EventDetail` renders each action family as the fact it records:

| | |
|---|---|
| `settings.updated`, `master.rolled_back` | a before → after table over **only the keys that moved**: `before` snapshots every setting, so listing its keys prints thirty unchanged rows around the one that changed |
| `cam.section_restored` | `v2 → v7`, saying the earlier text came back as a **new** version and nothing was rewound — the thing about this platform's versioning a reader most often gets wrong (ADR-0021) |
| `document.*` | the content hash led rather than fourth alphabetically, since lineage depends on it, and a quarantine rendered as the finding it is |
| `run.*` | the section count first |
| anything else | a readable key/value table |

The fallback is the part that has to be right. Actions are added to this platform
regularly, and a renderer that knows only the ones it was written for shows
nothing for the newest and most interesting events. **`Show JSON` is always
there** — for shapes nobody anticipated, and because an auditor is entitled to
the raw record.

The chain moves to a footer that says what it is: this event's sequence number,
its own link, and the link it covers.

Word-level care in the small things, because this page is read by people who did
not build the platform: `master:prompts` is shown as "Prompt master",
`run_section` as "Run section", a subject shows its **name** where the trail
recorded one instead of eight characters of a UUID, and **what is narrowing the
list is said in words** with a way out of each — a filter set by clicking a
search result is otherwise invisible, and the reader sees a short list with no
explanation for it.

## Consequences

**A name reaches the trail.** The gap this closes is not a feature gap; it is
the difference between a record that satisfies an obligation and a record
somebody can use.

**Not one hash changed.** Verified by a test that pins `core_fields` as a **set**,
so a field added to it later fails there rather than silently invalidating every
historical link.

**Search over the detail text is a table scan.** Acceptable, and named as the
cost of reaching values nobody indexed. If a bank's trail outgrows it, the answer
is a real text index on `detail`, not narrowing what search can find.

**Two copies of the label exist.** The protected one in `detail` and the index
beside it. The index is derived and re-derivable; a reader is always shown the
protected copy, so a divergence is visible rather than authoritative. There are
no `UPDATE` paths on this table, which is what makes that acceptable rather than
merely defensible.

**A subject named on none of its events shows its id.** A label this service
invented is not a label the trail recorded, so the resolver returns an empty one
and the reader falls back to the id.

## What this does not do

**It does not backfill.** Events written before the label exists have none, so a
borrower onboarded last year is findable by id, `case_id` and detail text but not
by name. Backfilling means writing to an append-only table, and the guarantee
that nothing ever writes to it is worth more than the convenience.

**It does not label mid-lifecycle events.** `run.section_completed` and its
siblings carry no name, by design — one labelled event per subject is enough for
the resolver, and 58 call sites each deriving a name is 58 places for one to be
wrong. The consequence is real: a search for a name matches the *named* events,
and the unnamed ones are reached by picking the subject or the transaction.

**It does not resolve a name the trail never recorded.** No cross-service lookup,
for the reasons in the Context.

**It does not render every action.** Four families have panels; the rest get the
generic table. Adding a panel is cheap and the fallback is never blank, so this
is a backlog rather than a gap.

**No saved searches, and no per-user default period.** An auditor working a
quarter re-types the range on each visit.

## Alternatives rejected

**Resolve names at query time from the other services.** A search that breaks
when the document service is down, and — the real objection — a trail searched by
today's names, which would find a renamed borrower under a name that was never on
the memo.

**Add `entity_label` to `core_fields` and version the chain.** Correct in
principle and it makes `verify-chain` carry a schema-version notion forever. The
label is already protected inside `detail`; buying the same protection twice at
that price is not a trade.

**Put the label ONLY in the column and leave it out of the hash.** One copy, no
index/record split — and then the name by which an auditor found an event is the
one field on the row that nobody can prove was not altered. In an audit trail the
label is content.

**A generic key/value table for every event.** Uniform and cheap, and it turns a
before/after into two unrelated rows of nested data. It is the fallback here, not
the answer.

**A plain-English sentence per event.** "admin1 raised worker concurrency from 2
to 4" is the most readable rendering and the least complete: it needs a phrasing
per action, and an unphrased action falls back to nothing useful. Right as a
summary line above a table, not instead of one.

**Free-text boxes with `datalist` hints.** What was there for `action`. A hint
you have to already know to use is not a picker.
