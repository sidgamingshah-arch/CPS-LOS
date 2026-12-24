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
| The in-force declaration | `config/base-posture/in-force.d/u2-f.json` | `COMMITTEE_MEETING_POLICY/DEFAULT`, with its reason, in U1a's `helix.base-posture/1` contract (Round 2). |
| The Masters catalogue entry | `frontend/src/pages/Masters.tsx`, after `ROLE_WORKSPACE` | "Committee meeting policy", family Workflow & RBAC. |
| The migration | decision `V99.8.450__u2f_committee_meetings.sql`, on both lines | Four new tables (§3). |
| The policy read | decision `committee/CommitteeMeetingPolicyClient.java` (named client `decision.committee-meeting.config`) | Reads `GET /api/masters/COMMITTEE_MEETING_POLICY/DEFAULT` strictly. An outage is 502. 404 or not ACTIVE is 409 `COMMITTEE_MEETING_POLICY_NOT_STATED`. A record with a jurisdiction is 409 `_NOT_GLOBAL`. A payload the schema refuses is 409 `_INVALID`, naming the key. |
| The meeting | decision `committee/CommitteeMeetingService.java`, `CommitteeMeetingController.java` at `/api/committee-meetings` | Open: the secretary holds WORKFLOW_ADVANCE, the chair holds COMMITTEE_VOTE, both are persons, secretary ≠ chair (403), and the agenda cap is pinned from the policy. Cancel (SCHEDULED only, with a reason). Agenda build. Item removal (SCHEDULED only, with a reason). Attendance PRESENT / APOLOGIES / ABSENT: the attendee is resolved to the directory's own record (a case variant is that record; a name the directory does not hold is 400 `PERSON_NOT_IN_DIRECTORY`), with the roles at the time kept. Start and end (end adjourns and releases the item keys). Secretary / chair reassignment by a third person, with a reason (Round 2, M1). Every write runs in one TransactionTemplate whose first statement is the lock (§9). X-Actor is required; a missing one is 400 (no default). |
| The agenda | the same | Candidates are PENDING committee-mode decisions, oldest first. Named references narrow the list; with no names, the meeting's own label decides. Every decision considered is answered ADDED / ALREADY_ON_AGENDA / LEFT_OUT, with a reason: NOT_PENDING, SUPERSEDED (not the deal's latest decision), NOT_COMMITTEE_MODE, NO_ENGINE_GATE, NO_COMMITTEE_LABEL, OTHER_COMMITTEE, REMOVED_FROM_AGENDA, ON_ANOTHER_OPEN_MEETING, APPLICATION_WITHDRAWN, APPLICATION_NOT_FOUND, WORKFLOW_NOT_ACTIVE, GATE_NOT_READABLE (the last four from pre-reads taken with no transaction open, Round 2), CAP_REACHED, or CHANGED_DURING_BUILD. An empty `references` list is 400. |
| Quorum statement | the same, `view` | Per item: the gate facts read live and fail-soft (READ / NOT_STATED with the reason). A superseded item reads `superseded: true` with the gate NOT_STATED; a withdrawn workflow is flagged WORKFLOW_WITHDRAWN; the live reads share a time budget (`gateReadBudget`). Also `eligiblePresent` and its names: PRESENT attendees whose roles at the time hold COMMITTEE_VOTE AND a role ranking at least the routed authority (`Authorities.ranksAtLeast`, Round 2), minus the secretary, the router and the gate's excluded actor; an authority off the ladder is NOT_STATED. `quorumAgainst` is the higher of the routed quorum and the gate's. `quorumStatement` is QUORUM_PRESENT / BELOW_QUORUM / NOT_STATED, for information only: it blocks and finalises no vote. |
| Deterministic minutes | decision `committee/CommitteeMinutesRenderer.java` (rule `committee-minutes/1`) | Built from the recorded facts: attendance, role reassignments, items, decision status, the gate counts and entry stamp, and the votes of the decision's round of record (its deciding round, else the gate's current round; stated as "Round recorded"), read from the engine's gate and history with no transaction open (Round 2, F2 / M2). Every other round's vote is listed apart. Votes are flagged, never filtered: NOT_IN_RECORDED_ROUND, VOTER_NOT_RECORDED_PRESENT, CAST_OUTSIDE_SESSION; items: GATE_ROUND_DIFFERS, NO_CURRENT_ROUND, ROUND_ENTERED_AFTER_SESSION_OPENED, VOTES_IN_OTHER_ROUNDS, WORKFLOW_WITHDRAWN. An unreadable cast time is 502. Every value is HTML-escaped. The first head element is a static CSP (`default-src 'none'; style-src 'unsafe-inline'`). The sha256 is over the html, and the inputs fingerprint is over a canonical string. No model is called. |
| Draft and confirm | the same | The secretary drafts the next version (ADJOURNED only; 409 `MINUTES_ALREADY_CONFIRMED`). The chair confirms, and only the chair: the secretary is 403, any other person is 403, a non-person is 403, and the chair must be recorded PRESENT (409 `CHAIR_NOT_PRESENT`). Only the latest DRAFT can be confirmed (409 `MINUTES_NOT_LATEST_DRAFT`). The minutes are re-rendered first: a different sha256 is 409 `MINUTES_MOVED`, checked ONCE, against that render taken before the transaction (Round 2, F3: a change landing between that render and the commit is not caught). A stored html that no longer hashes to its sha256 is 409 `MINUTES_INTEGRITY`. The html is then stored in the DMS (subject `CommitteeMinutes`). A document the DMS will not serve is 409 `MINUTES_NOT_STORED`: rolled back, audited outside the transaction, nothing confirmed. |
| The print page | decision `service/PrintService.committeeMinutes`; `GET /api/committee-meetings/{id}/minutes/{v}/print` | A person only. It prints the STORED version's fragment under the head of the version's own rule, never a re-render (409 `MINUTES_NOT_PRINTABLE` for html that does not hash to its sha256 or is not a document of its recorded rule). It goes through `standalone(...)`, so the nonce CSP is first and every value is escaped. Audited `COMMITTEE_MINUTES_PRINTED`. |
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
  version and description). Four new tables:
  - `committee_meetings` (unique `open_key`, nullable: set while the meeting is not CANCELLED);
  - `committee_meeting_items` (unique (meeting_id, decision_id), plus a nullable unique `open_decision_key` set while
    the meeting is open);
  - `committee_meeting_attendance` (unique (meeting_id, attendee_key));
  - `committee_minutes` (unique (meeting_id, version), with the html, sha256, inputs fingerprint and document id).
  - `committee_meetings.reassignments` (Round 2, M1) is the JSON list of secretary / chair hand-overs.
  - Round 2 (F10) removed `committee_meeting_narratives` from both twins; Tier 3 adds its own table in its own pair.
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
  - **Round 3b (the merge, §12):** each item now makes two reads one after the other, its gate and the gate's
    history (Round 2's round of record), so S1 expects about 4 s (still under half of the 16 s) and exactly two GETs
    per item, the gate once and its history once (the proxy now keeps every path asked); S2 also asserts the 503
    came no earlier than the budget. The budget is passed as `-D` on the boot (Round 2's private-boot style), and the
    workflow the proxy forwards to is Part P's pinned `WORKFLOW_SERVICE_URL`.

**Mutation proofs** (each guard reverted in the code, decision-service rebuilt and restarted, the suite run, then
restored and the suite green again: 105 passed, 0 failed, before the review's additions):

| Guard (the line reverted) | Check that failed |
|---|---|
| secretary ≠ chair at open (`if (ActorIdentity.same(chair, secretary))`) | A2 "a secretary naming themself chair … is 403 for segregation of duties" |
| chair-only confirm (`if (!ActorIdentity.same(actor, pre.getChair()))`) | A5 "a confirm by a person who is not the chair is 403", A7 "a third person … is 403" |
| MINUTES_MOVED (the check before the transaction AND the re-check inside it, both reverted; Round 2 removed the in-transaction re-check as vacuous, F3) | A7 "a vote after the draft: 409 MINUTES_MOVED, nothing confirmed" |
| escaping (`case '<' -> "&lt;"` in the renderer) | A6 "a `<script>` / quote rationale is escaped" |
| the absent-voter flag (`VOTER_NOT_RECORDED_PRESENT`) | A6 "the vote … by a member who sent apologies is FLAGGED, never filtered" |
| MEETING_ALREADY_OPEN (`existsByOpenKey`, now `findFirstByOpenKey`) | A2 "a second meeting … is 409 MEETING_ALREADY_OPEN" and the parallel-open check (the unique index then answers 500) |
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
  - **Round 3b (the merge, §12):** the pool and the budget are kept; the reads on it are Round 2's (every item reads
    its gate once and its history once, the round of record and every other round's votes from those two answers), so
    the "one gate read per undecided item" saving holds as "the gate is never read twice" but an undecided item now
    makes two reads, not one. No `DecisionService` is injected.

## 7. What was cut, and what must follow

- **Tier 3, the advisory narrative (cut).** Not built:
  - `AiCapability.COMMITTEE_MINUTES("committee-minutes", …)`;
  - `CommitteeNarrativeService` and `CommitteeMeetingNarrativeController` at
    `/decision/api/commentary/committee-meetings/{id}/narrative` and `…/narratives/{nid}/review`;
  - the narrative entity and its table, in Tier 3's own migration pair (Round 2 removed the table from V99.8.450);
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
- **The minutes doors' worst case (ENG-03): addressed** (§6; merged with Round 2's reads in §12).
  - **Per agenda item** (as of Round 2), a draft or confirm makes two workflow reads, the gate and its history, with
    NO transaction open (M2: no longer through `DecisionService.votes`, so no connection is held across them). Each is
    bounded at 5 s connect plus 30 s read (`decision.workflow`), so one item that stalls costs up to about 70 s.
  - **Before the lane's late commit** the items were read one after the other: at the seeded cap of 25 an engine
    answering slowly but within each bound cost about 1,750 s, and about 7,000 s at the schema's maximum of 100. (An
    engine that stops answering was already refused at the first item: a read timeout is a 502, which aborts the
    render.)
  - **Now** (lane commit `5b33216`, merged in Round 3b, §12) each item's two reads are one task on a bounded pool, the
    items side by side, and the whole render gives up at 90 s with 503 `MINUTES_READS_TIMED_OUT`, nothing recorded.
    The meeting view (`GET /{id}`) has its own 20 s budget (Round 2, F6).
  - **What remains:** a confirm whose reads finish inside the budget still stores its document after them, so the
    120 s route leaves about 30 s for the DMS write; when the gateway times out first, a confirm can still complete
    server-side (the caller gets a 504 for an act that did happen). The integrator may still put the minutes doors on
    `decision-service-long` (§9), now optional.
- **The DMS orphan (helix-common).** `DocumentStoreService.store` writes the blob before its row, so a rolled-back
  store (here: MINUTES_NOT_STORED) leaves an untracked blob. The same holds for every caller that refuses after
  `notServedBecause`. The fix belongs in helix-common (delete the blob on rollback), not this lane.
- **The PostgreSQL two-instance proof** of `committee-meeting` / `committee-meeting-item` in `e2e_postgres_profile`:
  two instances opening the same label and date (one winner), and two builds over one decision (one item).
- Nothing waits for U1 code.

## 8. Open questions for the owner

Round 2 §10.2 records the defaults applied.

1. Should a correction of confirmed minutes (Tier 4) need the chair alone, or the chair and a second member?
2. Should the quorum statement ever BLOCK a confirm? As built it is information only, and the engine's own quorum
   decides.
3. Should the agenda cap count removed items? As built it counts ON_AGENDA items only.

## 9. Proposed text for the files the integrator edits

Round 2 §10.3 REPLACES the CLAUDE.md bullet, the HA-DR rows and the gateway line below. The `requireGlobal` lines
and their A2 assertion stand as written here.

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

## 10. Round 2 — integration review (U2)

The integration review (`review-f.json`: F1–F12, M1, M2, three open questions) was fixed on worktree `u2fx-f`.
Nothing is committed (the integrator commits). No service was started and no suite was run against a stack: the
suite changes below are compiled (`py_compile`) but NOT yet run, so the integrator's run is their first. Paths are
relative to the repository root; `S` = `decision-service/src/main/java/com/helix/decision/committee/CommitteeMeetingService.java`,
`R` = `…/committee/CommitteeMinutesRenderer.java`, `E` = `scripts/e2e_committee_meetings.py`.

### 10.1 Findings

| Id | Change (file:line) |
|---|---|
| F1 (medium) | `decision-service/.../service/Authorities.java:70` adds `ranksAtLeast(role, requiredAuthority)` (decide's rank rule as one predicate; an authority off the ladder answers false for every role). `S:1020-1040` `eligibility(...)`: an attendee counts only with a COMMITTEE_VOTE role AND a role ranking at least the item's routed authority; an authority off the ladder makes the count NOT_STATED with the reason (view `eligibilityNotStated` + `quorumStatement` NOT_STATED, `S:1168-1173`; minutes "Eligible members recorded present: NOT_STATED: …", `R:148`). Suite: `E` A5 (`:392`) — credit.head (CREDIT_HEAD, unranked) and rm.head (RM_HEAD, rank 1) PRESENT leave the item BELOW_QUORUM, then demo.user makes it QUORUM_PRESENT; a non-vacuity check that the routed authority is CREDIT_COMMITTEE; P8 (`:1054`, `:1066`) plants an item pinned to `NOT_ON_LADDER` and asserts NOT_STATED on the view and in the minutes. `DecisionService.requireAuthorityRank` is not edited (lane rule); §10.3 proposes the one-line delegation. |
| F2 (medium) | The owner's decision ("state the round they record; never present a voided or earlier round's votes as current nor drop them silently"), by the verifier's fix (b), extended. `S:852-950` `render`: the votes are the decision's ROUND OF RECORD — the history rows of its `decidingEntryStamp` when decided by a round (none left: the item is NOT_STATED, never empty), else the gate's current round — and the minutes state which ("Round recorded", `R:165`). Every other history row of the decision cast since it was routed is listed apart under "Votes … in OTHER rounds" (`R:177`), each flagged NOT_IN_RECORDED_ROUND (`S:976`); rows cast before the decision was routed are counted, not listed (`R:185`). Item flags (`S:933-939`): GATE_ROUND_DIFFERS, NO_CURRENT_ROUND, ROUND_ENTERED_AFTER_SESSION_OPENED, VOTES_IN_OTHER_ROUNDS, WORKFLOW_WITHDRAWN. The engine gate row shows the current round's entry stamp, or "none (the approval stage is not entered now)" (`R:225`). No column was added (the round is read, not pinned): the minutes are a statement of the round of record at render time, and MINUTES_MOVED catches a round that moves between draft and confirm. Suite: `E` A12 (`:626-711`) — one deal's round voided by a send-back to CREDIT_PROPOSAL (NO_CURRENT_ROUND, "No vote was recorded in the round these minutes record.", cro's in-session vote listed under OTHER rounds with NOT_IN_RECORDED_ROUND and VOTES_IN_OTHER_ROUNDS), one decided deal re-armed by a send-back to APPROVAL (its deciding round recorded with both votes, GATE_ROUND_DIFFERS, ROUND_ENTERED_AFTER_SESSION_OPENED), non-vacuity reads of both engine gates; the chair confirms and the DMS bytes carry the flags. |
| M2 | Same change: `render` reads the decision row by repository and then `gates.gate` + `gates.history` with NO transaction open (`S:888-891`), never `DecisionService.votes` (whose read-only transaction held the one SQLite connection across the HTTP read). `DecisionService` is not edited; §10.3 proposes removing `@Transactional` from `votes()` there. |
| F3 | `S:748-760`: the in-transaction sha re-comparison is removed (a stored version's sha never changes, so it proved nothing) and the window is stated in a comment: MINUTES_MOVED is checked ONCE, against a render taken before the transaction; a change landing after that render is not caught. The transaction re-checks the status, the chair of record (409 MEETING_MOVED, `S:767`), the latest DRAFT and `requireIntact` (409 MINUTES_INTEGRITY: the stored html still hashes to its sha256, `S:818`). The post-commit re-render (`COMMITTEE_MINUTES_MOVED_AFTER_CONFIRM`) is a follow-up (§10.4). §1 and the mutation table are corrected. |
| F4 | One helper `supersededReason` (`S:1004`) used by both `view` (`S:1134-1139`: `superseded: true`, gate and quorum NOT_STATED, the gate never read) and `render` (`S:881-885`). Suite: `E` A12 (`:646` view, `:695` minutes). |
| F5 | `S:255-276` and `remoteLeftOutReason` `S:373-399`: before the build transaction, for each candidate the local checks would add (up to the room under the cap), origination's status of record (`applicationStrict`: WITHDRAWN → LEFT_OUT APPLICATION_WITHDRAWN, 404 → APPLICATION_NOT_FOUND) and the engine's gate (an `instanceStatus` other than ACTIVE → WORKFLOW_NOT_ACTIVE; a 4xx → GATE_NOT_READABLE); an outage of either is 502 for the whole build, nothing added. A candidate the pre-reads did not see, or one that moved after them, is CHANGED_DURING_BUILD (`S:300`, `S:326`). An item already on the agenda stays; the view and the minutes flag WORKFLOW_WITHDRAWN (`S:1158`, `S:939`). Suite: `E` A11 (`:588-622`), P2b (`:984-1015`). |
| F6 | `S:94-129`, `S:1101-1193`: the view's live gate reads share one budget, `helix.decision.committee-meeting.view-gate-budget-seconds` (default 20, read by `@Value` with its default, so no application.yml is edited); past it every remaining item is NOT_STATED "gate read skipped: …time budget…" and the answer carries `gateReadBudget {seconds, skipped}`. Worst case for `GET /{id}`: 20 s plus one read in flight (5 s connect + 30 s read), inside the 120 s default route, so it stays there (the verifier's fix). The minutes doors go on `decision-service-long` (§10.3). Suite: `E` P9 (`:1088-1130`) on a stub engine answering 503 after 2 s with the budget at 1 s: the first item NOT_STATED with the engine's reason, the three after it skipped, `gateReadBudget == {seconds: 1, skipped: 3}`. |
| F7 | `helix-common/.../rbac/ActorDirectory.java:160` adds `recordKeysNaming(actor)` (the ACTOR_ROLE keys equal under `ActorIdentity.same`; an outage follows the posture). `decision-service/.../committee/CommitteePeople.java:69-104`: `find` / `resolve` map a typed name to the directory's own record (a case variant is that record), 400 PERSON_NOT_IN_DIRECTORY for a name the directory does not hold (never stored with no roles), 400 PERSON_AMBIGUOUS for a name two records match, 503 when the directory cannot say. Used for attendance (`S:513`, the record stored as the attendee, the typed name kept in the audit detail), the chair at open (`S:160`: an unknown chair stays the brief's 403) and the reassignment's incoming person (`S:589`). Suite: `E` A2 (`:252`), A5 (`:416`, `:420`), A13, P2c (`:1017-1035`, a case-variant ACTOR_ROLE record planted in the private config store). |
| F8 | Every state the lane documents now has a suite case, or was removed as unreachable: GATE_ROUND_DIFFERS, NO_CURRENT_ROUND, NOT_IN_RECORDED_ROUND, VOTES_IN_OTHER_ROUNDS, ROUND_ENTERED_AFTER_SESSION_OPENED (A12); the superseded item on the view and in the minutes (A12); "the votes could not be read" (4xx, P8); ROUTED_DURING_BUILD, renamed CHANGED_DURING_BUILD because it now also covers a decision that moved after the pre-reads, reached inside a TEST-ONLY build pause (`helix.decision.committee-meeting.build-test-pause-ms`, default 0, set only by P's private boot; it logs `COMMITTEE_AGENDA_BUILD_TEST_PAUSE` and the suite plants the row while it waits) (P2b `:1008`); ITEM_NOT_ON_AGENDA (A4 `:358`, and 404 for an unknown item id); MINUTES_NOT_PRINTABLE for both reasons and MINUTES_INTEGRITY (P8); the 502 abort of draft and confirm with no minutes row, no DMS row and the status unchanged (P9); APPLICATION_WITHDRAWN / WORKFLOW_NOT_ACTIVE / WORKFLOW_WITHDRAWN (A11); APPLICATION_NOT_FOUND / GATE_NOT_READABLE (P2b); PERSON_NOT_IN_DIRECTORY / PERSON_AMBIGUOUS (A5, A13, P2c); the eligible count NOT_STATED (P8); the view's budget skip (P9); every reassignment refusal (A13); the list bounds (A14). **Removed as unreachable:** CAST_TIME_NOT_STATED — the engine stamps every approval it records, so no row reaches it; an unreadable cast time is now a broken upstream answer, 502 with nothing written (`S:993`), the same abort P9 asserts. **Not reachable through any API, kept, not suite-tested:** "decided by a round the engine's history no longer holds" (`S:905-910`) — the engine's approval history is append-only, so only data loss reaches it; it states the item NOT_STATED rather than an empty vote list. **Race-only, kept, not suite-tested:** 409 MEETING_MOVED — the reassignment's re-check of the outgoing holder, the other role and the status (`S:663-667`), the confirm's chair re-check (`S:808-811`) and Round 3's secretary re-checks under the lock (§11) — each is reached only when a reassignment commits between an act's pre-check and its lock, a window no API opens on demand. A5 now asserts the F1 behaviour. |
| F9 | `R:30-44`: HEAD is marked NEVER EDIT and kept per rule in `HEADS = Map.of(RULE, HEAD)`; a head change mints a new rule. `fragmentOf(rule, html)` (`R:203`) uses the head of the version's own rule. `CommitteeMeetingController.java:134-141`: print refuses html that does not hash to its recorded sha256 and html that is not a document of its recorded rule, each 409 MINUTES_NOT_PRINTABLE with its reason. Suite: P8. |
| F10 | `committee_meeting_narratives` and its index are removed from `V99.8.450__u2f_committee_meetings.sql` on BOTH lines (`db/migration/` and `db/migration-postgres/`), comment updated (`:1-10`). Tier 3 adds its table in its own pair. V99.8.450 is unapplied anywhere, so editing it in place is safe; any local database that ran the earlier text must be reset (§10.5). |
| F11 | (a) Owner default, conservative: one sitting per committee per date; only a cancellation frees the date (`S:177-186`; the refusal now names the meeting holding the date and its status). Suite: A3 `:306` (cancelled frees), A4 `:340` (ADJOURNED still holds it). (b) An empty or blank-only `references` list is 400 before any read (`S:240`; A4 `:317`). (c) `GET /api/committee-meetings?limit=&beforeId=` (`CommitteeMeetingController.java:54`, `S:1071`, `CommitteeMeetingRepository.java:11`): limit 1..500, default 200, newest first, `beforeId` pages down (A14 `:783`). |
| F12 | Skipped: REFUTED by the verifier (delivery is idempotent on event, subject and dedupe). The optional hygiene (boot the private config-service with `helix.notify.lifecycle.enabled=false`) was not applied. |
| M1 | `POST /api/committee-meetings/{id}/reassign {role: SECRETARY \| CHAIR, to, reason}` (`CommitteeMeetingController.java:90`, `S:555-649`, entity column `CommitteeMeeting.java:76` `reassignments`, both V99.8.450 twins). The actor is a THIRD person: never the secretary or the chair of record, never the incoming person, a person holding WORKFLOW_ADVANCE and COMMITTEE_VOTE (no new ProtectedAction, which the brief forbids). Refusals: role, `to` or `reason` missing or too long 400; a meeting not SCHEDULED / IN_SESSION / ADJOURNED 409 MEETING_STATUS; the actor making themself 403; the secretary or chair reassigning 403; `to` not in the directory 400; the incoming person already holding the role 400, holding the OTHER role 403 (secretary ≠ chair); the incoming secretary without WORKFLOW_ADVANCE or chair without COMMITTEE_VOTE 403; on an ADJOURNED meeting the incoming chair must be recorded PRESENT (409 CHAIR_NOT_PRESENT). Under the meeting lock it re-checks the outgoing holder, the other role and the status (409 MEETING_MOVED), appends `{role, from, to, by, reason, at}`, audits `COMMITTEE_MEETING_ROLE_REASSIGNED` HUMAN. The minutes render a "Role reassignments" table (`R:119`); the screen shows them (`frontend/src/pages/CommitteeMeetings.tsx:244`). Suite: A13 (`:714-781`). The API client and a screen button for the door are not added (§10.4). |

Also changed: `frontend/src/pages/CommitteeMeetings.tsx:299-305` (an agenda "Flags" column from the view's `flags`, plus SUPERSEDED, with the gate's reason as its title); `config/base-posture/in-force.d/u2-f.json` (U1a's `helix.base-posture/1` contract: `contract`, `lane`, one `inForce` entry of kind `master`, type `COMMITTEE_MEETING_POLICY`, key `DEFAULT`, with its reason); `scripts/run_regression.py` (the suite's description, and its timeout raised to 1,800 s beside `e2e_auto_decision_approve`: about 21 deals and three private boots, one with a 6 s pause on each of its builds).

### 10.2 Open questions: defaults applied

1. **Tier 4 corrections** (chair alone, or chair and a second member?): a FOLLOW-UP — it needs the cut Tier 4 feature. Recorded default for when it is built: the secretary drafts the correction as a new version with a mandatory reason, the chair confirms it (secretary ≠ chair, as for the first confirm), the earlier confirmed version is kept and marked SUPERSEDED with its document, never overwritten; no second-member quorum.
2. **Should the quorum statement block a confirm or a start?** Applied as built: no. It stays a statement for information; the engine's gate quorum decides. An inquorate meeting's minutes stay confirmable (recording that it was inquorate is the point).
3. **Should the cap count removed items?** Applied as built: no, ON_AGENDA items only; removed items stay on the meeting and in the minutes with the remover and reason.

### 10.3 Proposed text for the integrator (replaces §9's bullet, HA-DR rows and gateway line)

**CLAUDE.md**, one bullet after "**Credit-decision routing is on the deal total, and committee-class authority is a real
committee.**":

> - **A committee meeting is a record of the committee, never a vote** (U2 f, decision `committee/`, V99.8.450).
>   `COMMITTEE_MEETING_POLICY/DEFAULT` (one global record, helix-common `CommitteeMeetingPolicy`; the agenda cap, the
>   narrative switch OFF) is pinned at open. A secretary holding WORKFLOW_ADVANCE opens a meeting for one routed
>   `committeeLabel` and date, naming a chair holding COMMITTEE_VOTE (never the secretary), stored as the actor
>   directory's own record; a committee sits once per date and only a cancellation frees it (`MEETING_ALREADY_OPEN`).
>   Every secretary act re-checks the secretary of record under the meeting lock (409 `MEETING_MOVED`).
>   The agenda takes PENDING committee-mode decisions, the latest per deal, each answered with a reason; origination's
>   status and the engine's gate are pre-read with no transaction open (`APPLICATION_WITHDRAWN` /
>   `WORKFLOW_NOT_ACTIVE`) within one time budget (`helix.decision.committee-meeting.build-read-budget-seconds`, 20;
>   past it `NOT_READ_IN_TIME`, never read, nothing written), and a decision that moved after them is
>   `CHANGED_DURING_BUILD`. An attendee is a person the actor directory holds (400 `PERSON_NOT_IN_DIRECTORY`; an
>   external observer is a follow-up). A person counts as eligible only with a COMMITTEE_VOTE role AND a role ranking
>   at least the routed authority (`Authorities.ranksAtLeast`, decide's rule), against the higher of the routed and the
>   gate's quorum, for information only. The minutes
>   (`committee-minutes/1`; one head per rule in `HEADS`, never edited — a new head is a new rule) state the decision's
>   round of record (its deciding round, else the gate's current round), list every other round's vote apart and
>   flagged, and flag votes, never filter them; they read the engine with no transaction open, never through
>   `DecisionService.votes`, each item's reads side by side on a bounded pool within one budget
>   (`helix.decision.committee-minutes.read-budget-seconds`, 90; past it 503 `MINUTES_READS_TIMED_OUT`, nothing
>   recorded). The chair confirms the latest draft into the DMS after ONE re-render before the transaction
>   (`MINUTES_MOVED`; a change after that render is not caught) and an integrity check (`MINUTES_INTEGRITY`). A
>   secretary or chair is replaced only by a third person, with a reason, recorded in the minutes. Nothing here casts,
>   counts, moves or drops a vote, arms a gate or changes a quorum; the figures of record, decision rows, `/votes` and
>   the gate are byte-identical around every act (`e2e_committee_meetings`, `committee_meeting_ui`).

**docs/DEPLOYMENT-HA-DR.md §4, the invariant table** (after the `commodity-trade` rows):

> | one non-cancelled committee meeting per (label, date) (U2 f) | decision `CommitteeMeetingService.open` | `KeyedLock` `committee-meeting` on `open/<label lower>/<date>` as the first statement, then `findFirstByOpenKey`; backed by `ux_committee_meetings_open` (`open_key`, cleared on CANCEL only; decision V99.8.450, both lines) | `e2e_committee_meetings` A2 (two parallel opens: one 200, one 409 `MEETING_ALREADY_OPEN`), A3 (a cancellation frees the date), A4 (an ADJOURNED meeting holds it); the two-instance proof in `e2e_postgres_profile` is a follow-up |
> | a decision on at most one open meeting's agenda, once per meeting (U2 f) | decision `CommitteeMeetingService.buildAgenda` / `removeItem` | the remote pre-reads first, with no transaction open; then `KeyedLock.lockAll` of `committee-meeting` (the meeting) and `committee-meeting-item` (each candidate decision id) as the first statement, a candidate the pre-reads did not see `CHANGED_DURING_BUILD`; backed by `ux_committee_meeting_items_decision` (meeting_id, decision_id) and `ux_committee_meeting_items_open` (`open_decision_key`, cleared on adjourn / cancel) | `e2e_committee_meetings` A3 / A4 (`ON_ANOTHER_OPEN_MEETING`, released on adjourn; idempotent rebuild), P2b (`CHANGED_DURING_BUILD`); the two-instance proof is a follow-up |
> | one attendance row per (meeting, person) (U2 f) | decision `CommitteeMeetingService.recordAttendance` | the attendee resolved to the directory's record before the transaction; `committee-meeting` lock first; backed by `ux_committee_meeting_attendance` (meeting_id, attendee_key) | A5 (a case variant is one row) |
> | one minutes version per (meeting, version) (U2 f) | decision `CommitteeMeetingService.draftMinutes` | the render with no transaction open; `committee-meeting` lock first, the next version read under it; backed by `ux_committee_minutes_version` | A6 |

**docs/DEPLOYMENT-HA-DR.md §4, the human-gate table** (after "F4 value-chain lead decision …"):

> | committee meeting cancel / agenda remove / attendance / start / end / minutes draft (U2 f; the secretary) | decision `CommitteeMeetingService` | `committee-meeting` (per meeting; an agenda removal also takes `committee-meeting-item` of its decision) |
> | committee minutes confirm (U2 f; the chair, never the secretary, recorded PRESENT, after one re-render before the transaction) | decision `CommitteeMeetingService.confirmMinutes` | `committee-meeting` (per meeting; the status, the chair of record, the latest draft and the stored html's sha256 are re-read under the lock) |
> | committee meeting role reassignment (U2 f; a third person holding WORKFLOW_ADVANCE and COMMITTEE_VOTE, never the secretary, the chair or the incoming person, with a reason) | decision `CommitteeMeetingService.reassign` | `committee-meeting` (per meeting; the outgoing holder, the other role and the status are re-read under the lock) |

**docs/DEPLOYMENT-HA-DR.md §8** (per-instance state): none added. The view budget and the build pause are
configuration, not state.

**Gateway** (`gateway-service/src/main/resources/application.yml`, the `decision-service-long` route, its `Path` at
`:118`): add `/decision/api/committee-meetings/*/minutes/**` (draft, confirm and print; a render makes two engine
reads per item, each up to 35 s, with no overall deadline yet). Keep `GET /decision/api/committee-meetings/{id}` on the
default route: its 20 s budget bounds it at about 55 s.
*Round 3b (§12): the render now has its 90 s budget, so the minutes route change is optional, as §9 now says.*

**Configuration the integrator may want to document** (each read by `@Value` with its default; no shipped file sets
them): `helix.decision.committee-meeting.view-gate-budget-seconds` (20),
`helix.decision.committee-meeting.build-read-budget-seconds` (20, Round 3; a value of 0 or below reads as 20, as the
view's does), the TEST-ONLY `helix.decision.committee-meeting.build-test-pause-ms` (0; set only by the suite's
private boot), and, from the lane's late commit (Round 3b, §12), `helix.decision.committee-minutes.read-parallelism`
(8; below 1 reads as 8, above 32 as 32: the minutes' engine-read pool, one per decision-service instance) and
`helix.decision.committee-minutes.read-budget-seconds` (90; below 1 reads as 90: the whole render's read budget, past
it 503 `MINUTES_READS_TIMED_OUT`).

**DecisionService follow-ups** (the lane may not edit `DecisionService.java`; each is one line):
- `requireAuthorityRank` can call `Authorities.ranksAtLeast`, so the vote door and the meeting's count share one predicate;
- `votes()` can drop `@Transactional(readOnly = true)` (its only database read is the decision row), which removes the
  connection held across the engine read for every caller (M2's underlying point);
- `roundOf` and the meeting's round-of-record read implement the same rule (`S:898-924`): if `roundOf` changes, change
  the meeting's copy with it.

**MasterDataService `requireGlobal` lines** and their A2 assertion: unchanged from §9.

### 10.4 Follow-ups

- The post-commit re-render of confirmed minutes (audit `COMMITTEE_MINUTES_MOVED_AFTER_CONFIRM`, `movedAfterConfirm` on
  the minutes view), F3's optional half.
- An overall deadline on the minutes render (draft / confirm 503 when it is passed), §7. *Done: the lane's late
  commit, merged in Round 3b (§12).*
- A reassignment button on the screen and its `api.ts` client (the door is API-only this round).
- An external observer (Round 3, item 6): today every attendee must be a person the actor directory holds (400
  `PERSON_NOT_IN_DIRECTORY`, never stored with no roles), so a guest from outside the bank cannot be recorded. The
  follow-up records such a person apart — named, with a capacity, never counted as eligible and never a vote — rather
  than relaxing the directory rule for attendees.
- Tier 3 and Tier 4 as §7, Tier 4 with §10.2's recorded default.
- The PostgreSQL two-instance proof, §7.

### 10.5 What compiled or ran

- `mvn -B -q -o -Dmaven.compiler.release=21 -DskipTests clean -pl decision-service -am package` (helix-common changed,
  hence `clean`): exit 0 on the final sources (every earlier run this round also exited 0).
- `python3 scripts/check_migration_parity.py`: exit 0, "migration parity: OK".
- `python3 scripts/check_http_client_timeouts.py`: exit 0.
- `python3 scripts/gen_http_client_inventory.py --check`: exit 0, up to date (no client added).
- `python3 -m py_compile scripts/e2e_committee_meetings.py scripts/run_regression.py`: OK.
- `node --check frontend/e2e/committee_meeting_ui.mjs`: OK (the browser suite is unchanged; its deal routes to
  CREDIT_COMMITTEE and it counts cro and credit.committee, both ranked, so F1 leaves it valid).
- The base posture file against U1a's own checker (`e2e_base_posture.doc_problems`, imported read-only from the U1
  worktree under `python3 -I`): no problems, one entry. `e2e_base_posture --live` is the integrator's.
- NOT run: any e2e suite, the browser suite, the UI lint and the npm selftests (`frontend/node_modules` is absent here,
  so `CommitteeMeetings.tsx`'s two additions are unlinted), mutation proofs. V99.8.450 was edited in place: a local
  database that applied its earlier text must be reset before the suites run.

## 11. Round 3 — the verifier's residual items (U2)

Fixed on worktree `u2fx-f`, left uncommitted for the integrator. No service was started and no suite was run: the
suite change below is compiled (`py_compile`) only, so the integrator's run is its first. `S`, `R` and `E` as in §10.

| Item | What was done (file:line) |
|---|---|
| 1 (low) secretary re-check under the lock | Fixed. `S:1318-1328` `requireSecretaryStill(m, actor)`: 409 `MEETING_MOVED: the secretary of meeting #<id> was reassigned to '<secretary>' while this was being prepared; nothing was recorded`, the chair re-check in `confirmMinutes` (`S:808`) as its twin. Called inside each write transaction right after the meeting is re-read under `committee-meeting` and its status re-checked: cancel `S:230`, agenda build `S:307`, item removal `S:509`, attendance `S:561`, start / end (`transition`) `S:706`, draft `S:745`. Race-only, so not suite-tested (§10.1 F8). |
| 2 (nit) F8 row | Fixed. §10.1 F8 now lists MEETING_MOVED (the reassignment, the confirm and the new secretary re-checks) as race-only, kept, not suite-tested. |
| 3 (nit) one-sentence refusals | Fixed. `decision-service/.../committee/CommitteePeople.java:82` PERSON_NOT_IN_DIRECTORY and `:102` PERSON_AMBIGUOUS, `S:176` (the chair the directory does not hold) and `S:196` MEETING_ALREADY_OPEN now end "; nothing was recorded". The same class, outside the four named, also fixed: `S:798-801` MINUTES_MOVED ("…now), so nothing was confirmed; draft the minutes again"), `S:863-865` MINUTES_INTEGRITY ("…; draft the minutes again") and `decision-service/.../committee/CommitteeMeetingPolicyClient.java:63-65` COMMITTEE_MEETING_POLICY_NOT_GLOBAL ("…one global record, so nothing was recorded; approve …"). No suite or screen matched the old text (every needle is the code, or "once per date", which stays), so no needle changed. |
| 4 (nit) agenda build time budget | Fixed. `S:98-104`, `S:121-122`, `S:140`: `helix.decision.committee-meeting.build-read-budget-seconds`, beside the view's, default 20 (0 or below reads as 20, as the view's does). `S:267-290`: the remote pre-reads share it; past it each remaining candidate the local checks would add is marked not read (`PRE_READ_SKIPPED`, `S:78-79`) and never read. Inside the transaction (`S:336-355`) it is LEFT_OUT `NOT_READ_IN_TIME`, detail "decision #<id> was not read in time; build the agenda again (the build's <n> s read budget was spent on the candidates before it, so its application and workflow were not read and nothing was written for it)" — after the local checks and CAP_REACHED, so a candidate the cap leaves out still says so; nothing is written for it, and a rebuild reads it (the build is re-runnable). The answer carries `readBudget {seconds, notRead}` (`S:395-398`) and the audit detail `notReadInTime` (`S:388`). Worst case for `POST /{id}/agenda/build`: 20 s plus one candidate in flight (origination's guard read, 3 s connect + 5 s read, then the engine's gate, 5 s + 30 s), about 63 s plus the directory reads, well inside the gateway's 120 s default route, so the build stays there. Suite: `E` P9b (`:1146-1179`) on the existing P9 reboot (the property set to 1 s there, `E:1113`): the existing stub engine now answers a gate on stage `SLOW_REFUSED` 404 after its 2 s delay and keeps every path asked (`E:869-904`); a real application's decision on that stage is LEFT_OUT GATE_NOT_READABLE and spends the budget, the next candidate is LEFT_OUT NOT_READ_IN_TIME with "not read in time; build the agenda again", `added` 0, `readBudget == {seconds: 1, notRead: 1}`, the engine never asked about it and no item row written; a rebuild reads it (APPLICATION_NOT_FOUND, `notRead` 0). P6 now counts the two private meetings (P1's and P9b's; `E:1203`). |
| 5 (nit) "Round recorded" wording | Fixed. `S:960-961` and `S:997-1006` `undecidedRound(d)`: the current round is stated "(not yet decided)" for PENDING_APPROVAL and "(decided before rounds were recorded)" for a DECIDED row with no deciding stamp (any other status is named), replacing "(it is not decided by a round)". `R:20-21` documents it. No needle matched the old words; `E` A12 (`:681-685`) now also asserts "(not yet decided)" on the voided pending item (tightened). A draft rendered by the round-2 code re-renders differently, so its confirm is MINUTES_MOVED (draft again); nothing is applied anywhere yet. |
| 6 (nit) attendees are directory persons | Documented. §10.3's CLAUDE.md bullet now says an attendee is a person the actor directory holds (400 `PERSON_NOT_IN_DIRECTORY`) and that an external observer is a follow-up; §10.4 records that follow-up. The bullet also gains item 1's re-check and item 4's budget, and §10.3's configuration paragraph the new property. |

**What compiled or ran (Round 3).**
- `nice -n 19 timeout 1800 flock <scratchpad>/mvn.lock mvn -B -q -o -Dmaven.compiler.release=21 -DskipTests -pl decision-service -am compile`: exit 0 (helix-common is unchanged this round).
- `python3 -m py_compile scripts/e2e_committee_meetings.py` (pycache outside the tree): OK. A `scripts/__pycache__` left by Round 2's compile was removed.
- `scripts/check_migration_parity.py`: OK; `scripts/check_http_client_timeouts.py`: OK; `scripts/gen_http_client_inventory.py --check`: up to date (no migration and no client added).
- NOT run: any e2e suite or service (the shared stack is in use by a regression), mutation proofs.

## 12. Round 3b — merge of the lane's late commits (U2)

The S: / E: file:line references in §10 and §11 belong to their own rounds and predate Rounds 3 and 3b; the references in this section are at the merge. Lane sentences in §4 and §6 that speak of one read per undecided item are the lane's, before the merge; the Round 3b sub-bullets beside them correct them.

The lane session pushed two commits after the fixer branch forked: `5b33216` (the minutes' engine reads side by side
on a bounded pool, within one 90 s budget; suite Part S through a slowed workflow proxy) and `ec1fa97` (its handoff
text: §4 Part S, the mutation row, §6, §7 and §9). They were merged into worktree `u2fx-f` over Rounds 2 and 3
(`git merge --no-ff --no-commit`), left uncommitted for the integrator. Only the three files below changed in the
merge; every other file was already identical. `S`, `R` and `E` as in §10.

| Conflict | Resolution (file:line) |
|---|---|
| `S` imports | Round 2's (`Authorities`, `PageRequest`, `Value`); the lane's `DecisionService` import is dropped. The lane's `java.util.concurrent` imports are kept, with `ExecutorCompletionService` in place of `TimeoutException` (`S:39-46`). |
| `S` fields and constructor | Round 2's and Round 3's parameters (`UpstreamClient`, the lifecycle-sync switch, the view and build budgets, the build pause), then the lane's two (`S:119-146`): `helix.decision.committee-minutes.read-parallelism` (8) and `helix.decision.committee-minutes.read-budget-seconds` (90). The lane's pool (daemon threads `committee-minutes-read-<n>`, 1..32) and its `@PreDestroy` shutdown are kept (`S:164-178`). **No `DecisionService` is injected:** Round 2 removed it for M2 (`votes()`'s read-only transaction held the one SQLite connection across the engine read), and the lane's code needed it only for `votes(ref)` on a decision with no engine gate, which the agenda build never adds (`NO_ENGINE_GATE`), and for the `CommitteeVoteView` record. |
| `S` the render's Javadoc and body (two hunks) | Round 2's minutes content, gates and refusals, byte for byte, in three phases (`S:920-1047`). Phase 1, on the caller's thread: every database read (the attendance, the agenda, each item's decision row). Phase 2, on the pool: for each item still of record, ONE task reads the gate it was routed to and then that gate's history (`readItem`, `S:1067-1080`), Round 2's two reads in Round 2's order (a gate refused 4xx leaves the history unread, as before), with no transaction open and no database read on a pool thread. Phase 3, on the caller's thread: Round 2's round-of-record rule, the other-round votes, the earlier-vote count, every flag, `requireCastAt` and the NOT_STATED reasons, unchanged. |
| `S` the wait (`awaitReads`, `S:1088-1125`) | The lane's budget and refusals, taken in COMPLETION order (`ExecutorCompletionService`) rather than agenda order, so an outage (5xx) on any item aborts at once (the lane's Javadoc promised that; its in-order wait could report a slower earlier item's timeout instead). A refusal (4xx) keeps its item NOT_STATED; an outage rethrows the upstream's own 502; the budget passed is 503 `MINUTES_READS_TIMED_OUT`; on any exit every unfinished read is cancelled. Nothing is written in any of these cases: the render runs before every write transaction. |
| `E` the deals at the top of Part P (`E:916-921`) | Both: Round 2's gate-less application `gl` and the lane's two extra committee deals for Part S. |
| `E` after P2 | Round 2 / 3's P2b, P2c, P8, P9 and P9b in full, then the lane's `_minutes_speed(...)` call (`E:1185-1187`), still before P3 (which takes the policy away from the private config store the meeting open reads). Part S boots its OWN private decision-service on a fresh store and an OS-assigned port from Part P's environment (all twelve `*_SERVICE_URL`s pinned, config the private config-service), only the workflow moved to the proxy. |
| `u2-lane-f.md` §7 worst case | One bullet: Round 2's per-item numbers and the lane's "addressed", with the remaining DMS-write and 504 caveats. |
| `u2-lane-f.md` §9 gateway line, then §10–§11 | The lane's wording (the minutes route change is optional now); Round 2's §10 and Round 3's §11 kept in full. |

**Semantic choices.**
- **The lane's one-read saving is kept only as "the gate is never read twice".** Round 2's minutes list every other
  round's votes apart (NOT_IN_RECORDED_ROUND, VOTES_IN_OTHER_ROUNDS) and count the votes cast before routing, which
  need the gate's history for EVERY item, decided or not; the lane's saving read an undecided item's gate only. So
  every item makes two reads (gate once, history once); the lane's "one read per undecided item" is lost. Per item the
  two reads stay sequential (Round 2's order and refusal semantics); the items run side by side.
- **`MINUTES_READS_TIMED_OUT` is one sentence in Round 3's style** (`S:1099-1103`): "MINUTES_READS_TIMED_OUT: the
  workflow engine did not answer the votes of <k> of the <n> agenda item(s) within the minutes' <s> s read budget, so
  the minutes were not rendered (try again when the engine answers); nothing was recorded" — code and 503 unchanged.
  The pool's two other refusals (an interrupted wait 503, an unexpected `Error` on a pool thread 502) end the same
  way. Round 2's own refusals (`requireCastAt`'s 502, MINUTES_MOVED, MINUTES_INTEGRITY) are unchanged. The suite's
  needle is the code (`code(st, b2, 503, "MINUTES_READS_TIMED_OUT")`), so no needle changed.
- **Part S, adapted to the merged reads** (`E:1227-1363`): the proxy keeps every GET path; S1 expects exactly two GETs
  per item, `…/approval-gates/APPROVAL` once and `…/APPROVAL/history` once, and a draft under half of the 16 s serial
  time and no faster than one held read (about 4 s now, not 2 s); S2 also asserts the 503 came no earlier than the
  budget. The budget is a `-D` on the boot (`E:1295`, Round 2's private-boot style) instead of `SPRING_APPLICATION_JSON`,
  and the proxy forwards to Part P's pinned `WORKFLOW_SERVICE_URL` rather than reading the environment again.
- The lane's mutation row (Part S booted with `read-parallelism: 1`) still holds on the merged code by arithmetic
  (4 items x 2 reads x 2 s = 16 s, past the 6 s budget: 503, S1 fails), but was not re-run.
- **ENG-03 / HA-DR.** The pool adds no outbound client: its threads call the existing `decision.workflow` client
  (`HelixRestClients`, 5 s connect + 30 s read), so `check_http_client_timeouts.py` and the inventory are unchanged
  and pass. The pool keeps no data between requests, so HA-DR §8 gains no row. No `application.yml` was edited.

**Properties** (each read by `@Value` with its default; no shipped file sets them), beside Round 2 / 3's in §10.3:
`helix.decision.committee-minutes.read-parallelism` (8; below 1 reads as 8, above 32 as 32) and
`helix.decision.committee-minutes.read-budget-seconds` (90; below 1 reads as 90). §10.3's CLAUDE.md bullet now names
the minutes' budget; its gateway paragraph and §10.4's "overall deadline" follow-up are marked as overtaken.

**What compiled or ran (Round 3b).**
- `nice -n 19 timeout 1800 flock <scratchpad>/mvn.lock mvn -B -q -o -Dmaven.compiler.release=21 -DskipTests -pl decision-service -am compile`: exit 0.
- `python3 -m py_compile scripts/e2e_committee_meetings.py` (pycache outside the tree): OK; no `__pycache__` left in the tree.
- `scripts/check_migration_parity.py`: OK; `scripts/check_http_client_timeouts.py`: OK; `scripts/gen_http_client_inventory.py --check`: up to date.
- No conflict marker left in the tree; the merge's staged diff is these three files only.
- NOT run: any e2e suite or service (the shared stack is in use by a regression), so Part S and the merged render are
  compiled only; mutation proofs. The integrator commits the merge.

## 13. Integration (U2): the Arabic namespace `ar:committee`

Added at integration, uncommitted for the integrator. It supersedes "no `ar:` text" in §1 and §4: the screen's
`term()` texts now have illustrative Arabic, and `npm run i18n:selftest` reports no navigation label without Arabic.
- `config-service/src/main/resources/i18n/ui-translation-ar.json`: a NEW namespace `committee` (31 entries, after
  `docgen`; no shipped namespace was extended). It holds the navigation label "Committee Meetings" and the 30 texts
  of `CommitteeMeetings.tsx` that reach a label point (Field label / hint, DataTable header, KeyValue key) and that no
  other namespace holds. The 10 other texts there that reach one are held already (Title, Reason, Confirmed by:
  `docgen`; Status: `pipeline`; Deal, Outcome, When, Policy: `workspace`; Decision: `shell`; Authority: `case`). The
  catalogue is one exact-text lookup across namespaces, so these texts read the same Arabic on every screen that
  passes them to `term()` (for example "Version", "Document", "Date", "Cancelled").
- `frontend/scripts/i18n-pinned-labels.json`: "Committee Meetings" under `navigation`, the 30 others as the group
  `committee` (no label pinned twice).
- `config/base-posture/in-force.d/u2-f.json`: `UI_TRANSLATION/ar:committee` declared. `LanguageSeeder` seeds it
  ACTIVE (and illustrative) absent-only, so `e2e_base_posture` classifies it IN_FORCE and would otherwise fail it as
  undeclared, as it would `ar:case` without its `u1-a.json` entry.
- `docs/ARABIC-RTL.md` §1 and §7, `docs/UI-CONTRACT.md` §10A.11 and the default screen list of
  `frontend/scripts/i18n-unreached-texts.mjs` name the namespace.
- On a store where another ACTIVE `ar` record already translates one of these texts, the validator's one-translation
  rule makes the seeder log the refusal and leave `ar:committee` absent, as for every namespace.

Texts on the screen that reach no label point stay English under `ar` (generated by
`node frontend/scripts/i18n-unreached-texts.mjs`; rules in §11 of `docs/handoff/w4-lane-c.md`):

**`ar:committee` — Committee Meetings** (`frontend/src/pages/CommitteeMeetings.tsx`)

- `CommitteeMeetings`: `Meetings` · `Any status` · `committee meetings`
- `OpenMeeting`: `Open a meeting` · `Committee label` · `Optional` · `Chair's user id` · `a scheduled committee meeting with you as its secretary` · `Secretary · build the agenda and record attendance` · `Open meeting`
- `MeetingBody`: `the committee meeting` · `Meeting #${…} · ${…}` · `COMMITTEE_MEETING_POLICY v${…} · agenda cap ${…}` · `Not started` · `the decisions added to this agenda` · `Build agenda` · `the session's start` · `Start session` · `the meeting as adjourned` · `End session` · `a deterministic minutes draft` · `Draft minutes` · `the meeting as cancelled` · `Cancel meeting` · `Last agenda build` · `Every pending committee decision considered, with the reason it was added or left out` · `Agenda` · `The quorum statement is information only: it blocks and finalises no vote` · `No items on the agenda` · `Build the agenda to add the pending decisions routed to this committee.` · `Not stated` · `Remove` · `Votes are cast in the Committee Room on each deal's approval gate, never here.` · `Attendance` · `User id` · `Select` · `Record attendance` · `No attendance recorded` · `The secretary records each attendee before or during the session.` · `Minutes` · `No minutes drafted` · `The secretary drafts the minutes once the meeting has adjourned.` · `these minutes as confirmed in your name, stored in the document store` · `Confirm` · `Print / PDF`
- `build`: `Adds the pending committee decisions routed to` · `, oldest first, up to the meeting's cap of` · `. Each decision left out is listed with its reason.`
- `draft`: `The minutes are rendered by a fixed rule from the recorded attendance, agenda, gate and votes. No model writes them.`
- *badges, chips and provenance lanes (untranslated by design, owner question 3)*: `OpenMeeting` `SECRETARY OPENS · CHAIR CONFIRMS`; `MeetingBody` `QUORUM · DETERMINISTIC` · `SECRETARY RECORDS` · `RULE RENDERS MINUTES` · `CHAIR CONFIRMS` · `secretary ≠ chair` · `DETERMINISTIC · RULE`
- *accessible names (aria-label), not shown on screen*: `CommitteeMeetings` `Filter by status`; `OpenMeeting` `Meeting date`
