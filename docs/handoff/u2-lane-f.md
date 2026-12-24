# Week U2, lane f: committee meetings — handoff

Branch `claude/ubi-u2-f-committee-meetings`, cut from `0c88bf44` (`product/base`). The lane depends on no other lane
and on no U1 code. Tiers 1 and 2 are built and verified. Tier 3 (the advisory narrative) and Tier 4 (minutes
corrections) are cut and written as follow-ups in §7. The narrative switch ships OFF, and no code reads it yet.

**The meeting is a record, never a vote.** Nothing in this lane casts, counts, moves or drops a vote. It opens or arms
no gate, changes no `quorumRequired`, and routes or decides nothing. Every figure of record is byte-identical
before and after every meeting act (§4).

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| The policy master | helix-common `committee/CommitteeMeetingPolicy.java` | `COMMITTEE_MEETING_POLICY/DEFAULT`: `maxAgendaItems` (a whole number 1..100), `narrative {enabled}` (closed), `illustrative?`. Closed top keys. Any key other than `DEFAULT` is 400 naming every problem. `requireGlobal(type, key, jurisdiction)` is ready for the integrator's MasterDataService lines (§9). |
| The gate line | config `api/MasterController.java`, after the `individualIdentity.validate(…)` anchor | `CommitteeMeetingPolicy.validate(masterType, recordKey, payload)`: submit, bulk and approval all go through `gate()`. |
| The seeder | config `seed/CommitteeMeetingSeeder.java`, `@Order(43)` | Seeds `{maxAgendaItems: 25, narrative: {enabled: false}, illustrative: true}` once, through `seedIfAbsent`, after its own `problems()` check (the seeder validates only the record it inserts). It writes ONE type: `COMMITTEE_MEETING_POLICY`. |
| The in-force declaration | `config/base-posture/in-force.d/u2-f.json` | `COMMITTEE_MEETING_POLICY/DEFAULT`, with its reason. |
| The Masters catalogue entry | `frontend/src/pages/Masters.tsx`, after `ROLE_WORKSPACE` | "Committee meeting policy", family Workflow & RBAC. |
| The migration | decision `V99.8.450__u2f_committee_meetings.sql`, on both lines | Five new tables (§3). |
| The policy read | decision `committee/CommitteeMeetingPolicyClient.java` (named client `decision.committee-meeting.config`) | Reads `GET /api/masters/COMMITTEE_MEETING_POLICY/DEFAULT` strictly. An outage is 502. 404 or not ACTIVE is 409 `COMMITTEE_MEETING_POLICY_NOT_STATED`. A record with a jurisdiction is 409 `_NOT_GLOBAL`. A payload the schema refuses is 409 `_INVALID`, naming the key. |
| The meeting | decision `committee/CommitteeMeetingService.java`, `CommitteeMeetingController.java` at `/api/committee-meetings` | Open: the secretary holds WORKFLOW_ADVANCE, the chair holds COMMITTEE_VOTE, both are persons, secretary ≠ chair (403), and the agenda cap is pinned from the policy. Cancel (SCHEDULED only, with a reason). Agenda build. Item removal (SCHEDULED only, with a reason). Attendance PRESENT / APOLOGIES / ABSENT, with the attendee's roles at the time kept. Start and end (end adjourns and releases the item keys). Every write runs in one TransactionTemplate whose first statement is the lock (§9). X-Actor is required; a missing one is 400 (no default). |
| The agenda | the same | Candidates are PENDING committee-mode decisions, oldest first. Named references narrow the list; with no names, the meeting's own label decides. Every decision considered is answered ADDED / ALREADY_ON_AGENDA / LEFT_OUT, with a reason: NOT_PENDING, SUPERSEDED (not the deal's latest decision), NOT_COMMITTEE_MODE, NO_ENGINE_GATE, NO_COMMITTEE_LABEL, OTHER_COMMITTEE, REMOVED_FROM_AGENDA, ON_ANOTHER_OPEN_MEETING, CAP_REACHED, or ROUTED_DURING_BUILD. |
| Quorum statement | the same, `view` | Per item: the gate facts read live and fail-soft (READ / NOT_STATED with the reason). Also `eligiblePresent` and its names: PRESENT attendees whose roles at the time hold COMMITTEE_VOTE, minus the secretary, the router and the gate's excluded actor. `quorumAgainst` is the higher of the routed quorum and the gate's. `quorumStatement` is QUORUM_PRESENT / BELOW_QUORUM / NOT_STATED, for information only: it blocks and finalises no vote. |
| Deterministic minutes | decision `committee/CommitteeMinutesRenderer.java` (rule `committee-minutes/1`) | Built from the recorded facts: attendance, items, decision status, the gate counts and entry stamp, and each vote from `DecisionService.votes` with its source. Votes are flagged, never filtered: VOTER_NOT_RECORDED_PRESENT, CAST_OUTSIDE_SESSION, CAST_TIME_NOT_STATED, GATE_ROUND_DIFFERS. Every value is HTML-escaped. The first head element is a static CSP (`default-src 'none'; style-src 'unsafe-inline'`). The sha256 is over the html, and the inputs fingerprint is over a canonical string. No model is called. |
| Draft and confirm | the same | The secretary drafts the next version (ADJOURNED only; 409 `MINUTES_ALREADY_CONFIRMED`). The chair confirms, and only the chair: the secretary is 403, any other person is 403, a non-person is 403, and the chair must be recorded PRESENT (409 `CHAIR_NOT_PRESENT`). Only the latest DRAFT can be confirmed (409 `MINUTES_NOT_LATEST_DRAFT`). The minutes are re-rendered first: a different sha256 is 409 `MINUTES_MOVED`, checked before the transaction and again inside it. The html is then stored in the DMS (subject `CommitteeMinutes`). A document the DMS will not serve is 409 `MINUTES_NOT_STORED`: rolled back, audited outside the transaction, nothing confirmed. |
| The print page | decision `service/PrintService.committeeMinutes`; `GET /api/committee-meetings/{id}/minutes/{v}/print` | A person only. It prints the STORED version's fragment, never a re-render (409 `MINUTES_NOT_PRINTABLE` for a document that is not a rule document). It goes through `standalone(...)`, so the nonce CSP is first and every value is escaped. Audited `COMMITTEE_MINUTES_PRINTED`. |
| The screen | `frontend/src/pages/CommitteeMeetings.tsx`; client `committeeMeetings` in `api.ts` after the `coi` block | Open a meeting. The list, filterable by status. The meeting card: Build agenda / Start / End / Draft / Cancel as GateButtons, each showing its reason before the click. The last build's answers. The agenda, with its quorum statement under a DETERMINISTIC badge. Attendance. Minutes: provenance from each version's own `modelDrafted`; Confirm is gated on the server's own rules (secretary, chair, chair present, DRAFT, latest, ADJOURNED); Print / PDF goes through `printing.openHtmlWindow`. Every confirm goes through `useAction` / `useConfirm`. No raw JSON, labels go through the shared label points, and no `ar:` text. |
| Registration and link | `screens.ts` (after the `committee` entry), `screen-loaders.ts`, `workbenches.ts` (the last wb-pipeline tab, no label), `case-stages.ts` (`modules`), `Committee.tsx` (one NavLink, "Committee Meetings →") | Group `GROUP_ASSESS`, context `none`. |
| Pins | `case-rules-selftest.mjs:113` 91→92 and `:119-120` modules 43→44; `workbench-selftest.mjs:79` (+`committeemeetings`), `:119` / `:121` 88→89, `:278` "the 89 tabs"; `frontend/e2e/fixtures/nav-baseline.json` (§6) | |
| The suites | `scripts/e2e_committee_meetings.py` (registered after `e2e_committee_ladder`), `frontend/e2e/committee_meeting_ui.mjs` | §4. |
| HTTP client inventory | `docs/HTTP-CLIENT-INVENTORY.md` (regenerated) | The new named client. |

## 2. Commits

Oldest first, on the cut `0c88bf44`:

- `37bf195` U2 lane f: committee meetings — policy master, migration, open / agenda / attendance / session, deterministic minutes and the chair's confirm into the DMS, print page
- `3dbc337` U2 lane f: e2e_committee_meetings (Part A through the gateway, Part P private-store policy refusals), registered after e2e_committee_ladder
- `01b0772` U2 lane f: Masters catalogue entry, in-force declaration, HTTP client inventory
- `e6e560c` U2 lane f: Committee Meetings screen, client, registration, pins and link
- `7d0efe2` U2 lane f: committee meeting browser suite; stable card ids on the screen
- `61e25fb` U2 lane f: nav baseline delta for the Committee Meetings screen
- `7a0f7d7` U2 lane f: CommitteeMeetingPolicy.requireGlobal for the integrator's MasterDataService lines
- `5da7d2d` U2 lane f: review fixes — chair-present gate reason, provenance from the version's flag, session notice, portable screenshot, MINUTES_NOT_STORED wording; suite books exposure / ECL, exercises the secretary / router exclusion and the higher-of-two quorum, names each person-gate refusal, wider end-to-end snapshot
- `cf98586` U2-f: committee meetings suite: the application status moves by design when a vote reaches quorum, so it leaves the byte-identical list
- `e61fbad` U2 lane f: handoff
- `5b33216` U2 lane f: minutes reads run side by side within a 90 s budget
- This handoff, the last commit on the branch.

## 3. Migrations

- decision `V99.8.450__u2f_committee_meetings.sql` on `db/migration/` and its twin on `db/migration-postgres/` (identical
  version and description). Five new tables:
  - `committee_meetings` (unique `open_key`, nullable: set while the meeting is not CANCELLED);
  - `committee_meeting_items` (unique (meeting_id, decision_id), plus a nullable unique `open_decision_key` set while
    the meeting is open);
  - `committee_meeting_attendance` (unique (meeting_id, attendee_key));
  - `committee_minutes` (unique (meeting_id, version), with the html, sha256, inputs fingerprint and document id);
  - `committee_meeting_narratives` (advisory default true, model_drafted default false; created for Tier 3, which
    is cut, and unused until then).
- The tables are new, so no DDL default and no proof over existing rows is needed. `check_migration_parity.py`: OK.
- Unused and therefore lost: decision `V99.8.451`–`V99.8.459`, and the whole workflow block `V1.450`–`V1.459`. Workflow
  needed no change: the gate and its history are read through the existing doors.

## 4. Verification

**Build.** `mvn -o -DskipTests -Dmaven.compiler.release=21 clean package` (the diff touches helix-common): OK.

**Suites on the shared stack**, a fresh `./data`, `scripts/run-all.sh` on this branch's jars:
- `scripts/e2e_committee_meetings.py`: 125 passed, 0 failed (final jars, after the review fixes and the faster
  minutes reads, Part S included); `e2e_committee_ladder`: 16 passed, 0 failed.
- `frontend/e2e/committee_meeting_ui.mjs`: 24 passed, 0 failed (final jars).

**Full regression** (`scripts/run_regression.py`, alone on the stack): 242 suites in 4,300 s; 19,380 assertions passed, 1 failed. The one failure was this lane's own new end-to-end snapshot check (A10), which listed the application status among the byte-identical facts; the status moves by design when a vote reaches quorum, so it left the list (commit `cf98586`). The suite was then rerun alone on the final jars: 116 passed, 0 failed. Every other suite passed, `e2e_channel_intake_safeguards` included. The review fixes also strengthened A8 (the print refusal of a SERVICE principal names why).

**Frontend.**
- `npm ci`, `npx tsc --noEmit -p .`, `npx vite build`: OK.
- `ui-contract-lint --strict` over every `.tsx`: 0 violations.
- Every `npm run *:selftest` passes: case 268, work 110, nomenclature 14, workbench 139, lint 194, screens 18,
  session 66, export 27, i18n 402, rtl 0 failures. i18n REPORTS one navigation label with no Arabic, "Committee
  Meetings", as the brief expects; no `ar:` text was added.
- `browser_smoke.mjs`: 0 page errors, 0 console errors.
- `ui_contract_sweep.mjs`: 0 failed, after the `nav-baseline.json` delta (§6).
- `ui_chains.mjs`: 18 failed, and **the same 18 fail at the cut**. I ran the cut's frontend from a worktree on another
  Vite port, against the same stack: the two failure lists are identical. All of them are drills that need booked
  exposures, EWS / collections / CAD items or worklist rows that the stack did not hold. None touches the new screen.

**Static guards.** `check_migration_parity.py` OK; `check_http_client_timeouts.py` OK;
`gen_http_client_inventory.py --check` up to date; `check_pinned_supply_chain.py` OK; `airgap_check.py` 22 checks,
0 failed. Client-name grep (plan §0.4's deny patterns, case-sensitive whole words, over every file the branch changed since
`0c88bf44`) prints nothing.

**What the backend suite asserts.**
- **Part A, through the gateway, on its own deals.** Each meeting's label is the routed decision's own
  `committeeLabel`, on a date unique to the run, and every build names its own references. `finally` restores the
  policy and cancels or ends every meeting it opened.
  - The open refusals: X-Actor, label, date and chair, each 400; a non-person secretary 403 (by the read-only guard,
    and by the person gate); no WORKFLOW_ADVANCE 403; secretary = chair (a case variant) 403 for SoD; a chair with no
    COMMITTEE_VOTE 403.
  - MEETING_ALREADY_OPEN, and two parallel opens with exactly one winner.
  - The seeded payload re-submitted through the API passes the gate. A payload with an extra key, an out-of-range cap
    or a non-boolean switch is 400 naming the key.
  - Every agenda reason the API can produce.
  - CAP_REACHED under a maker-checker policy version with `maxAgendaItems: 2`; the rebuild is idempotent.
  - ON_ANOTHER_OPEN_MEETING, and its release once that meeting adjourns.
  - Attendance below and above quorum. The secretary and the router are recorded PRESENT and still not counted; the
    router is the gate's excluded actor.
  - A vote before the session and one by a member who sent apologies: both flagged, both present.
  - Two drafts give the same sha256. A `<script>` / quote rationale is escaped, and the CSP is first.
  - A vote after the draft is 409 MINUTES_MOVED, with nothing confirmed.
  - The chair-only, CHAIR_NOT_PRESENT and latest-draft refusals.
  - The DMS bytes' sha256 equals the recorded one, and the confirm is audited HUMAN.
  - The print page prints the stored version.
  - An EICAR rationale is 409 MINUTES_NOT_STORED with nothing confirmed, and the refusal is on the trail.
  - Figures of record, the decision rows, `/votes` and the gate are byte-identical around every act and end to end.
    Every deal books its limit tree, exposure and ECL, and the snapshot refuses a non-200 read, so it never compares
    two 404s. The voted-on deals keep rating, pricing, capital, limits, status, exposure and ECL byte-identical end
    to end.
- **Part P, private stores.** A private config-service runs over a `sqlite3` backup of the live config store, and a
  private decision-service over a FRESH data dir, both on OS-assigned ports.
  - The rows are planted by SQL: NO_ENGINE_GATE and NO_COMMITTEE_LABEL.
  - The quorum is stated against the HIGHER of the two: rows planted with routed quorum 3 and 1 over real engine
    gates of quorum 2 state 3 and 2.
  - The policy cases: `_NOT_STATED` (INACTIVE), `_NOT_GLOBAL` (only a jurisdiction-scoped ACTIVE copy) and `_INVALID`
    (a stored `maxAgendaItems: 0`). The refused opens recorded nothing.
  - With config-service stopped, after one successful act, the policy read is 502.
  - Every case the brief names is reached; none is skipped.
- **Part S, the minutes' speed** (owner decision, §6). A third private decision-service, read budget 6 s, reads the
  workflow through a loopback proxy that holds every answer for a set time. Four real committee deals are planted as
  agenda items. With every read held 2 s, the draft answers 200 in about 2 s, where one-after-the-other reads take at
  least 16 s; the proxy sees exactly one read per undecided item (no second read of the same gate). With every read
  held 10 s, the draft is 503 `MINUTES_READS_TIMED_OUT` at about 6 s, and no minutes version was written.

**Mutation proofs** (each guard reverted in the code, decision-service rebuilt and restarted, the suite run, then
restored and the suite green again: 105 passed, 0 failed, before the review's additions):

| Guard (the line reverted) | Check that failed |
|---|---|
| secretary ≠ chair at open (`if (ActorIdentity.same(chair, secretary))`) | A2 "a secretary naming themself chair … is 403 for segregation of duties" |
| chair-only confirm (`if (!ActorIdentity.same(actor, pre.getChair()))`) | A5 "a confirm by a person who is not the chair is 403", A7 "a third person … is 403" |
| MINUTES_MOVED (the check before the transaction AND the re-check inside it; reverting only the first is still caught by the second, so both were reverted) | A7 "a vote after the draft: 409 MINUTES_MOVED, nothing confirmed" |
| escaping (`case '<' -> "&lt;"` in the renderer) | A6 "a `<script>` / quote rationale is escaped" |
| the absent-voter flag (`VOTER_NOT_RECORDED_PRESENT`) | A6 "the vote … by a member who sent apologies is FLAGGED, never filtered" |
| MEETING_ALREADY_OPEN (`existsByOpenKey`) | A2 "a second meeting … is 409 MEETING_ALREADY_OPEN" and the parallel-open check (the unique index then answers 500) |
| the latest-decision filter (`SUPERSEDED`) | A4 "a re-routed deal: its earlier row SUPERSEDED" |
| ON_ANOTHER_OPEN_MEETING (`findByOpenDecisionKey`) | A4 build (the unique `open_decision_key` index then answers 500) |
| CAP_REACHED (`onAgenda >= cap`) | A3 "oldest first, up to the pinned cap" and "a rebuild is idempotent" |
| NOT_GLOBAL (`r.jurisdiction() != null`) | P4 "only a jurisdiction-scoped ACTIVE copy: 409 …_NOT_GLOBAL" |
| reads side by side (the Part S service booted with `read-parallelism: 1`, i.e. one read at a time) | S1 "answers 200 … under half of the 16 s" (it ran out the 6 s budget instead: 503), and S2's "nothing written" (no v1 to keep) |

The other refusals (NOT_STATED, INVALID, NO_ENGINE_GATE, NO_COMMITTEE_LABEL, NOT_PENDING, NOT_COMMITTEE_MODE,
OTHER_COMMITTEE, CHAIR_NOT_PRESENT, MINUTES_NOT_LATEST_DRAFT, MINUTES_NOT_STORED, MINUTES_ALREADY_CONFIRMED, 502) are
each asserted by code and status.

**Browser suite** (`committee_meeting_ui.mjs`), as three people on the screen:
- Open is disabled with the SoD reason shown when the secretary names themself chair, and works through the confirm
  dialog when cro is named.
- The agenda is built through the API naming only the suite's own reference.
- The screen shows the item BELOW QUORUM, then QUORUM PRESENT after attendance recorded on the screen.
- Start, end and draft are done on the screen, and the draft shows the DETERMINISTIC badge.
- Confirm is disabled with its reason for the secretary and for a non-chair member, and offered to the chair, whose
  confirm stores the document.
- Print / PDF: the CSP is the first head element and the markup is escaped.
- No raw JSON. `finally` cancels or ends the meeting.

**Not run.** The PostgreSQL profile (`e2e_postgres_profile.py`): no two-instance proof of the new locks this week
(§9 HA-DR rows name it a follow-up).

## 5. Independent review

A Workflow of six agents that did not write the code: a backend lens, a frontend lens and a test-honesty lens, each
followed by an adversarial verifier.

| Lens · finding | Verdict | Fix |
|---|---|---|
| backend F1: eligiblePresent is stated with no excluded actor when the gate is not read | REFUTED: the gate's excluded actor is always the router (routing convenes with the router as the excluded actor), and `eligible()` already removes the router | none |
| backend F2: "nothing was stored" on MINUTES_NOT_STORED is false at the byte layer (the DMS writes the blob before its row) | PLAUSIBLE: the DMS behaves this way for every caller (a helix-common matter) | the refusal now says "no document record was kept and nothing was confirmed"; the orphaned blob is a helix-common follow-up (§7) |
| backend F3: the handoff is missing | CONFIRMED, by construction: it is this file, the last commit | this file |
| frontend F1: the Confirm gate omits CHAIR_NOT_PRESENT | CONFIRMED | `confirmBlock` states it from the attendance |
| frontend F2: `modelDrafted={latest ? … : false}` invents the flag when there is no version | PLAUSIBLE | `modelDrafted={latest?.modelDrafted}` with `lane="det"` and a comment (the rule is deterministic by construction) |
| frontend F3: the "votes are cast in the Committee Room" notice showed after the session, not during it | PLAUSIBLE | shown while SCHEDULED or IN_SESSION |
| frontend F4: the browser suite's failure screenshot path was session-private | CONFIRMED | `process.argv[2] \|\| os.tmpdir()`, logged |
| test F1: the non-person secretary checks were met by other refusals | CONFIRMED | each asserts its own refusal text (READ_ONLY_PRINCIPAL; the person gate's "resolves as a … named person") |
| test F2: exposure and ECL compared two 404s | CONFIRMED | every deal books its limit tree, exposure and ECL; `frozen()` refuses a non-200 read |
| test F3: the secretary / router exclusion was never exercised | CONFIRMED | both recorded PRESENT and asserted absent from the eligible names; the gate's excluded actor asserted |
| test F4: "against the higher of the two" was untested (every quorum is 2) | CONFIRMED | Part P plants routed quorums 3 and 1 over real gates of 2 |
| test F5: the end-to-end snapshot missed d6–d8 and d10 | CONFIRMED | d6–d8 compared end to end; d10 around the EICAR draft and confirm; the voted-on deals compared on every figure their votes do not move |

The affected suites were re-run after the fixes (§4).

## 6. Decisions taken

- **The minutes are deterministic and never a model's.** `modelDrafted` is false on every version.
- **The quorum statement is information only.** It blocks no act and finalises no vote. Nothing here calls the
  engine's vote, convene, arm or finalise doors.
- **The policy is one global record.** A scoped one is 409 `COMMITTEE_MEETING_POLICY_NOT_GLOBAL` at open. The
  config-side 400 needs the integrator's two `requireGlobal` lines (§9); until then a scoped record can be submitted
  but no meeting opens on it.
- **The agenda is pinned.** Each item pins the decision id, label, authority, quorum and router at the time it is
  added. A decision routed again later is SUPERSEDED at the next build, never moved.
- **An adjourned meeting releases its items** (`open_decision_key` cleared), so a decision can go on the next meeting.
  Its rows stay ON_AGENDA for the minutes.
- **The secretary is the person holding WORKFLOW_ADVANCE who opened the meeting.** Every secretary act is refused to
  anyone else (403). The UI states this before the click.
- **The DMS refusal rolls the confirm back.** `MINUTES_NOT_STORED` is audited outside the rolled-back transaction, so
  the refusal stays on the trail.
- **The screen sits in wb-pipeline as its last tab, with no label** (the brief): no case stage moves, and the
  `#/wb-pipeline` alias resolves to the same first tab.
- **A pin the brief did not list:** `frontend/e2e/fixtures/nav-baseline.json`. `ui_contract_sweep` M1 pins each
  persona's sidebar, and the new screen joins the sidebar of every identity reaching GROUP_ASSESS (analyst, credit
  officer, credit committee, CAD, credit ops) and of the see-all identities (demo, CRO, policy officer). I added
  `committeemeetings` to those eight personas' `add` lists and a numbered note (12) to `_about`, the way earlier lanes
  did. The integrator recomputes it after the merge.
- **Personal data.** The tables hold staff user ids and decision references only, no borrower-side personal data, so
  there is no `PersonalDataCatalog` entry. The new tables hold no rows from before this lane, so no proof over
  existing rows is needed.
- **Outputs that are not byte-identical:**
  - the Masters catalogue gains one entry;
  - the sidebar of the personas above gains one item;
  - the Committee Room gains one NavLink;
  - the HTTP client inventory gains one row;
  - config-service seeds one new master record.
  Nothing else changes for an existing screen, door or figure.

- **The minutes are built faster** (owner decision, 2026-12-24, after the first handoff named the slow case). Each
  agenda item's workflow reads run side by side on a pool of 8 (`helix.decision.committee-minutes.read-parallelism`),
  outside any transaction, and an undecided item reads its gate once, not twice: its votes come from that same answer,
  by the rule `DecisionService.votes` uses (the deciding round from the engine's history when the decision states its
  stamp, else the current round). The whole render has one read budget,
  `helix.decision.committee-minutes.read-budget-seconds`, 90 s by default: past it the draft or confirm is 503
  `MINUTES_READS_TIMED_OUT` and nothing is written, so a person always gets an answer inside the gateway's 120 s
  default route. A refusal (4xx) still makes only its item NOT_STATED; an outage (5xx) still aborts the whole render.
  Both settings are `@Value` defaults; no `application.yml` was edited.

## 7. What was cut, and what must follow

- **Tier 3, the advisory narrative (cut).** Not built:
  - `AiCapability.COMMITTEE_MINUTES("committee-minutes", …)`;
  - `CommitteeNarrativeService` and `CommitteeMeetingNarrativeController` at
    `/decision/api/commentary/committee-meetings/{id}/narrative` and `…/narratives/{nid}/review`;
  - the narrative entity (its table already exists, from V99.8.450);
  - the `AiHumanGates` gate after `AiHumanGates.java:84`;
  - the `e2e_ai_safety_boundary.py` INVENTORY line;
  - `"committeemeetings.narrative": "committee-minutes"` in `screens.ts`;
  - Part B of the suite;
  - the `sbom/` regeneration.

  The scope and assertions are in `docs/handoff/u2-brief-f.md` item 7 and its Part B paragraph, unchanged. The policy's
  `narrative.enabled` ships false and nothing reads it. Switching it on today does nothing: no door exists.
- **Tier 4, minutes corrections (cut).** A v(n+1) drafted over CONFIRMED minutes with a reason, confirmed by the chair,
  the earlier version SUPERSEDED with its document kept. Today `draftMinutes` refuses a confirmed meeting (409
  `MINUTES_ALREADY_CONFIRMED`). The follow-up relaxes that one check behind a reason, adds the SUPERSEDED status, and
  asserts the earlier document still served and the print of each version showing that version.
- **The minutes doors' worst case (ENG-03): addressed** (§6). Before the change an item could make three workflow
  reads one after the other, each bounded at 5 s connect plus 30 s read. An engine that stops answering was already
  refused at the first item (a read timeout is a 502, which aborts the render), so the slow case was an engine that
  answers slowly but within each bound: up to about 2,250 s at the cap of 25. Now the reads run side by side and the
  render gives up at 90 s with a 503, nothing written. What remains: a confirm whose reads finish inside the budget
  still stores its document after them, so the 120 s route leaves about 30 s for the DMS write; the integrator may
  still put the minutes doors on `decision-service-long` (§9), now optional.
- **The DMS orphan (helix-common).** `DocumentStoreService.store` writes the blob before its row, so a rolled-back
  store (here: MINUTES_NOT_STORED) leaves an untracked blob. The same holds for every caller that refuses after
  `notServedBecause`. The fix belongs in helix-common (delete the blob on rollback), not this lane.
- **The PostgreSQL two-instance proof** of `committee-meeting` / `committee-meeting-item` in `e2e_postgres_profile`:
  two instances opening the same label and date (one winner), and two builds over one decision (one item).
- Nothing waits for U1 code.

## 8. Open questions for the owner

1. Should a correction of confirmed minutes (Tier 4) need the chair alone, or the chair and a second member?
2. Should the quorum statement ever BLOCK a confirm? As built it is information only, and the engine's own quorum
   decides.
3. Should the agenda cap count removed items? As built it counts ON_AGENDA items only.

## 9. Proposed text for the files the integrator edits

**CLAUDE.md**, one bullet after "**Credit-decision routing is on the deal total, and committee-class authority is a real
committee.**":

> - **A committee meeting is a record of the committee, never a vote** (U2 f, decision `committee/`, V99.8.450).
>   `COMMITTEE_MEETING_POLICY/DEFAULT` (one global record, helix-common `CommitteeMeetingPolicy`; the agenda cap, the
>   narrative switch OFF) is pinned at open. A secretary holding WORKFLOW_ADVANCE opens a meeting for one routed
>   `committeeLabel` and date and names a chair holding COMMITTEE_VOTE (never the secretary). The agenda takes PENDING
>   committee-mode decisions, the latest per deal only, each answered with a reason. Attendance is stated against the
>   higher of the routed and the gate's quorum, for information only. The minutes (`committee-minutes/1`) are rendered
>   deterministically from the engine's votes, with absent / out-of-session votes flagged, never filtered. The chair
>   confirms the latest draft into the DMS after a re-render (`MINUTES_MOVED`). Nothing here casts, counts, moves or
>   drops a vote, arms a gate or changes a quorum, and the figures of record, decision rows, `/votes` and the gate are
>   byte-identical around every act (`e2e_committee_meetings`, `committee_meeting_ui`). Its narrative, when built, is
>   advisory, cited, and reviewed by the other officer.

**docs/DEPLOYMENT-HA-DR.md §4, the invariant table** (after the `commodity-trade` rows):

> | one open committee meeting per (label, date) (U2 f) | decision `CommitteeMeetingService.open` | `KeyedLock` `committee-meeting` on `open/<label lower>/<date>` as the first statement, then `existsByOpenKey`; backed by `ux_committee_meetings_open` (decision V99.8.450, both lines; `open_key` is cleared on cancel) | `e2e_committee_meetings` A2 (two parallel opens: one 200, one 409 `MEETING_ALREADY_OPEN`); the two-instance proof in `e2e_postgres_profile` is a follow-up |
> | a decision on at most one open meeting's agenda, once per meeting (U2 f) | decision `CommitteeMeetingService.buildAgenda` / `removeItem` | `KeyedLock.lockAll` of `committee-meeting` (the meeting) and `committee-meeting-item` (each candidate decision id) as the first statement; backed by `ux_committee_meeting_items_decision` and `ux_committee_meeting_items_open` (`open_decision_key`, cleared on adjourn / cancel; V99.8.450, both lines) | `e2e_committee_meetings` A3 / A4 (`ON_ANOTHER_OPEN_MEETING`, released on adjourn; idempotent rebuild); the two-instance proof is a follow-up |

The third lock row the brief names, `committee-narrative`, belongs with Tier 3 (cut). Add it when the narrative is
built:

> | one review per committee narrative (U2 f, Tier 3) | decision `CommitteeNarrativeService.review` | `KeyedLock` `committee-narrative` on the narrative id | (with Tier 3) |

**docs/DEPLOYMENT-HA-DR.md §4, the human-gate table** (after "F4 value-chain lead decision …"):

> | committee meeting cancel / agenda remove / attendance / start / end / minutes draft (U2 f; the secretary) | decision `CommitteeMeetingService` | `committee-meeting` (per meeting; an agenda removal also takes `committee-meeting-item` of its decision) |
> | committee minutes confirm (U2 f; the chair, never the secretary, recorded PRESENT, after a re-render) | decision `CommitteeMeetingService.confirmMinutes` | `committee-meeting` (per meeting; the status, the latest draft and the sha256 are re-read under the lock) |

**`requireGlobal` lines** in `config-service/src/main/java/com/helix/config/service/MasterDataService.java`, each
directly after the existing `com.helix.common.export.CbsEndpointPolicy.requireGlobal(…)` line:

- at submit (`:94-96`, after `CbsEndpointPolicy.requireGlobal(masterType, recordKey, jurisdiction);`):
  ```java
          // U2 f: the committee meeting policy is one global record (400 for a jurisdiction).
          com.helix.common.committee.CommitteeMeetingPolicy.requireGlobal(masterType, recordKey, jurisdiction);
  ```
- at approval (`:162-163`, after `CbsEndpointPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());`):
  ```java
          com.helix.common.committee.CommitteeMeetingPolicy.requireGlobal(m.getMasterType(), m.getRecordKey(), m.getJurisdiction());
  ```

With these lines in, add one assertion to `e2e_committee_meetings` A2: a COMMITTEE_MEETING_POLICY submitted with
jurisdiction `IN-RBI` is 400 naming "one global record".

**Gateway** (`gateway-service/src/main/resources/application.yml`, the `decision-service-long` route at `:115`, its
`Path` at `:118`): optional now that the minutes reads stop at 90 s (§6). If wanted, add
`/decision/api/committee-meetings/*/minutes/**` to the route's `Path` list for extra headroom on the confirm's
document write. The two read settings (§6) may also be written into decision-service's `application.yml`, with their
defaults, so a deployment can see them.
