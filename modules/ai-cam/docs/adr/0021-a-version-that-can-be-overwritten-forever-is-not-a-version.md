# ADR-0021 — A version that can be overwritten forever is not a version, and one trail cannot be two

**Status:** accepted · **Date:** 2026-09-01

**Note from ADR-0045:** the trail stays append-only and fail-open; a lost emit still leaves no
sign in the trail itself. ADR-0045 adds a reader, `GET /api/runs/{run_id}/audit-completeness`,
that compares a run's rows with its trail and says what is missing, so a loss is detected
rather than prevented. Its new actions join the `run.` and `settings.` families, and existing
events, action names and the hash scheme are unchanged.

## Context

Two problems, unrelated in the code and identical in shape: a record that looked
complete and was not.

### The editing history did not keep the history

`SectionVersion` has existed since FR-E03: version numbers, an author, a source,
a diff endpoint and a drawer that lists them. What it did not have was a
guarantee that a version survives.

Autosave fires 1.2 seconds after typing stops. Minting a row per save would put
hundreds of versions on a section, so `edit_section` coalesced: while the head
version was the same author's *unnamed manual* version, a save overwrote its
content in place. The condition had no time bound. So the head stayed writable
for as long as nobody else touched the section — and an analyst who drafted a
recommendation on Monday, came back on Tuesday and rewrote it wrote **into
Monday's row**. Monday's text was gone. Nothing warned them, nothing in the
version list recorded that an earlier text had existed, and the audit trail
showed two `cam.section_edited` events pointing at one row whose content was now
only the later one.

And there was no way back regardless: list, read and diff existed; **restore did
not**. An analyst who found the paragraph they wanted in a diff had to select it
out of the diff and retype it.

### One audit trail was being asked to be two things

The trail is a single ordered stream, and the page rendered it as one. Interleaved
in it: master approvals under maker-checker, document uploads, auto-tagging, every
section of every generation, every edit, every export, and sign-ins.

Two different people read that page for two different reasons. A maker-checker
participant wants to know what changed in the bank's configuration and who
approved it. A credit officer wants to know what happened on one transaction —
what it cost, who wrote which section, what was retried. Interleaved, a hundred
generation events bury the one prompt approval, and a per-case question requires
reading past every master version ever published.

## Decision

### A version is an editing SESSION, and restoring appends

Coalescing is bounded: a save extends the open session's version only if it is
the same author's unnamed manual head **and that head was last written within
`VERSION_SESSION_MINUTES` (30)**. Outside those conditions it appends — a later
sitting, a second editor, a named save, or a save over a generated head.

Thirty minutes is bounded from both sides and neither bound is a matter of taste.
Too long is what shipped. Too short fragments one sitting into a version per pause
for thought, so the drawer fills with rows nobody chose and the version worth
returning to is buried. Thirty minutes spans reading a document, taking a call and
coming back to the same paragraph, and it closes over lunch.

Each version therefore carries a **span**: `created_at` is when the sitting
started and never moves, `updated_at` is its last write. The drawer shows the
pair, because a single timestamp claims a forty-minute sitting happened in an
instant.

`POST …/versions/{n}/restore` brings a version's text back **as a new version**.
It does not rewind. Rewinding would delete a state a reviewer may already have
read from a record the trail says is complete, and the trail would still show the
edit that produced it, pointing at content no longer anywhere in the system. The
new version is *named* — `"Restored from v3"` — for two reasons: a reader of the
history has to see that v7 is v3 come back rather than a seventh independent
draft, and a named version never joins a session, so the next keystroke appends
instead of consuming what was just recovered.

### The trail is two screens, and neither pretends to be the other

- **Configuration changes** — `master.*` and `settings.*`. What the bank changed
  about how memos are written.
- **Case activity** — a transaction's own record: cost per section and overall,
  who wrote each section, what was retried or failed, the provenance snapshot,
  and the event timeline.

`GET /api/audit/events?scope=configuration|case` holds the two families in one
place in the audit service, and every action the platform emits is asserted by
test to belong to **exactly one** — an action in neither is an event no screen
shows, one in both appears twice. `user.*` and `prefs.updated` are deliberately in
neither: they are about people, they belong to the IT administrator, and they show
only in the unscoped view.

Three consequences that are decisions rather than side effects:

**An auditor keeps the whole stream.** The hash chain covers every event in
sequence, and a chain verified over a view that hides two thirds of the links is
not a verification. The toggle is offered to that role and no other.

**An analyst and a reviewer are removed from the configuration log.** They change
no master, so for them that page would be permanently empty — a worse outcome than
the mixed stream. What they came for is Case activity, and the guard that used to
assert "every holder of `audit:read` can reach the audit page" now asserts that
every holder can reach *one of the two screens*, which is the stronger claim.

**The export takes the scope of the screen it was taken from.** An export that
does not match what was on screen is a file nobody can reconcile.

### Case activity added no aggregate endpoint

`GET /api/runs?case_id=` already returned every run on a case with each section's
duration, tokens, attempts, prompt key and error, plus run-level usage and
elapsed. `GET /api/audit/events?case_id=` already filtered the trail. A new
aggregate would have duplicated both and added a cross-service fan-out. One field
group was genuinely missing and is now carried on the section — `head_source`,
`head_by`, `head_name` — because the caller rendering a memo has already loaded
the head version for its content, and without it "which sections did a person
rewrite" costs one request per section.

Two figures on that screen are labelled rather than merged: **wall clock** is how
long the analyst waited, **section time** is the summed work of every job, larger
whenever jobs ran in parallel. One measures patience, the other cost. And on a
generated section the author column reads `—`, not the run's owner: attributing
model prose to a person is exactly what that table exists to prevent.

## Consequences

- `SectionVersion.updated_at` is additive and nullable, applied by
  `ensure_columns` on startup; a row written before it falls back to
  `created_at`, so an existing database reads correctly with no span.
- The memo-lifecycle aggregate's caveat narrows rather than disappears:
  `versions_total` is still a floor, but the floor is now sittings rather than
  "however long one person kept the file open".
- `cam.section_restored` is a new audited action, carrying `restored_from`.
- The session boundary is a pure predicate (`_session_is_open`), so it is tested
  by passing a stamp rather than by waiting half an hour; both sides of the
  boundary are pinned, and mutating the bound away fails the suite.
