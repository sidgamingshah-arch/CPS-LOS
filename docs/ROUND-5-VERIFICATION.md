# Wave 5 — adversarial verification of the Round 2/3 merge

Six read-only verifiers re-read the merged units at `b5a066c` / `d03e17a`, each told to try to
**refute** its unit's claim rather than confirm it. This file records what they found and what was
done about each finding. A finding is "fixed" only where a commit changed the code **and** an e2e
assertion now fails on the old behaviour; everything else is listed as open, with the reason.

## Blockers

| # | Unit | Finding | Disposition |
|---|---|---|---|
| KD-1 | known-defects | `WorkflowEngine.record()` was the ungated twin of `advance()`: a human the directory denies could mark ANY stage COMPLETE, humanGate stages included. The suite asserted the analyst "CAN record" — on the most harmless stage — which certified the hole. | **Fixed** `c526b64`. `record()` applies `WORKFLOW_ADVANCE`, the named-actor and the autonomy=D checks. `e2e_workflow` §4b(c) now asserts 403 on SPREADING / APPROVAL / RATING for analyst, compliance and an unknown name, no trail event, and an RM recording the stage. |
| KD-2 | known-defects | `recordApproval` / `openApprovalGate` never consulted the directory; a blank X-Actor could open a gate, and anyone could re-arm a convened, empty round at a lower quorum. | **Fixed** `c526b64`. Opening needs a named `WORKFLOW_ADVANCE` holder; only the convener may change a live round's terms; a vote needs the new `ProtectedAction.COMMITTEE_VOTE`. `e2e_workflow_engine` §7i, both directions. |
| R3-1 | committee-workflow | decision-service finalised a committee decision from the engine's `satisfied` flag with no re-check, so the gate endpoints were a second door (re-arm at quorum 1, vote at the engine, any ranked `/decide` — even DECLINE — finalised APPROVE). | **Fixed** `c526b64`. `finaliseFromGate` requires the gate's quorum and exclusion to match the routing, re-ranks every approving vote (and COI-checks it when the pack asks), and the router may not trigger the convergence finalisation. `e2e_decisioning` §3c (a)/(b), with non-vacuity checks that the tampered gate really read satisfied. |
| R3-2 | committee-workflow | Re-routing a deal whose committee round held votes handed them to the new decision (the round is scoped to the stage entry, not the decision). | **Fixed** `c526b64`. Re-routing over a round with votes is 409; over an empty round it still works. `e2e_decisioning` §3c (c), both directions, ending in a legitimate committee decision. |
| C-1 | precedent-vocab | The vote citation carried a workflow-service `WorkflowApproval` id under the label `decision-service committee_votes#…` — a row in a different database. | **Fixed** `6c855b6`. Citations use the stored `engineApprovalId` and name `workflow-service workflow_approvals#<id>`; the suite now checks the label names the store the id came from, against the engine's own history. |
| C-2 | precedent-vocab | The engine-id map was keyed by voter alone over the CURRENT round, so a voter who voted in two rounds (send-back, re-entry) was cited with the wrong round's row. | **Fixed** (this round) by the same change: each projection cites the id of the row it mirrors; no voter-keyed lookup remains. Also removes the per-candidate engine call (C major 2) and the false local-id fallback (C major 1). A gated vote with no recorded engine id is quoted with no followable row rather than a wrong one. |
| A-1 | projection-ratio | The consolidated BASE year summed every line's base actual, so a line seeded from an intensive cell was published — and read through `prev_`/`base_` — at N× its value. | **Fixed** `6c855b6`. With two or more members, a line whose seed is not canonical money and whose base is consumed by a formula refuses 409 `UNCLASSIFIED_LINE`; one that is not consumed is left out of the published base year, with a methodology note. `e2e_projection` §11d, both directions, with a non-vacuity check that the cell is really on the spread. |

### D — registry all-clear (four more inputs read a possible prior charge as CLEAN)

| # | Finding | Disposition |
|---|---|---|
| D-1 | Equal ordinals surfaced, but equal registration DATES (neither side ranked) still read CLEAN on a strict `isBefore` — the ordinary consortium / pari-passu case. | **Fixed** `a29fa86`: a same-day third-party charge is a PRIOR finding naming the tie; a strictly later one still reads clean. |
| D-2 | The ladder compared aggregates (best ordinal, earliest date across ALL third-party charges), so adding a harmless junior charge could hide an undated or unranked one. Not monotone. | **Fixed** `a29fa86`: every third-party charge must be shown to rank behind the bank on its own ordinal or date; the first that cannot be is the finding. |
| D-3 | A statusless answer whose charge list held only `null` was derived as SEARCHED, mapped to zero entries, and counted as a clean search. | **Fixed** `a29fa86`: SEARCHED is derived only from a non-null charge. |
| D-4 | A third-party ordinal published as 0 was discarded in the connector, the dates answered CLEAN, and the basis said "no registry ranking published". | **Fixed** `a29fa86`: the ordinal is kept as published; a non-positive third-party ordinal is not comparable and surfaces. |

All four: `e2e_collateral_inbound` §8c (199/0), on a new deal so the existing coverage arithmetic is
undisturbed, with a strictly-later control. **D majors still open:** the word-boundary holder match
still classes an assignee ("… (ASSIGNEE OF HELIX BANK LTD)") as the bank's own charge; a SEARCHED
answer whose `charges` field is absent reads clean; coverage counts a search of an asset the holding
is no longer bound to; an attempt answer consumes the day's idempotency key; the Collateral's single
ruling slot lets a later DISMISS erase an earlier CONFIRMED charge; the UNSPECIFIED-status fix is
unasserted. **Closed since:** a SEARCHED answer whose `charges` field is absent is now
`SEARCHED_WITHOUT_CHARGE_LIST`, an attempt (not searched, no finding), with SEARCHED + empty list
asserted as the clean control.

### B — CP two answers (no blocker)

- **Fixed:** `FacilityTypeRegistry` counted an alias's CP template by exact recordKey while
  decision-service resolves literal-then-canonical, so an alias the consumer seeds from its canonical
  type was reported as seeding ZERO conditions. It now counts the way the consumer resolves, and
  `e2e_cp_config` asserts it against the register the alias deal actually seeded, in both directions
  (canonical fallback: 2; populated literal: 1).
- **Open:** a config-service outage reads as "no CP template declares a condition" (`masters()`
  swallows and returns an empty list, so the outage reason never fires). Not fixed: an outage is
  not reproducible from the e2e harness, and a fix that cannot be asserted would be claimed, not
  shown.
- **Noted, pre-existing:** `e2e_facility_vocabulary` depends on running BEFORE `e2e_cp_config`
  (as the regression orders them): run after it, it finds the stamped structured-only template and
  its own flat-`items` reader reports it empty.

## Majors fixed alongside

- **A** — a self-recurrence is summed only when its seed is a canonical (money) line; the javadoc's
  claim that the grammar could not declare a line's nature was false and is corrected.
- **A** — a `deltas` container authored as an array / string, or misspelled `delta`, is refused by
  name instead of yielding an empty, base-identical WORST column. `e2e_projection` 10(i).

## Majors still open (not fixed this round)

- **A** — money lines that reference another line in the `prev_` form are re-derived on the
  aggregate; for a non-linear money formula (`MAX(prev_DEBT * r, floor)`) that understates.
  Reclassifying by seed nature would change the published summed/re-derived partition that other
  assertions read, so it needs its own change.
- **A** — the summing branch of the year loop has no discriminating fixture (every summed line is a
  linear self-recurrence, so re-deriving reproduces the sum).
- **C** — no fixture authors an alias-form CANDIDATE, so the candidate half of the canonical match is
  unasserted; the vote-citation fixture still gives rationale to one voter only.

## R3 / KD majors still open

The four blockers above are fixed; these majors from the same two verifiers are not, and are recorded
verbatim-in-substance so the next round starts from them:

- **KD-known-defects** — The residue the unit states is not bounded the way its javadoc says. SYSTEM, AI, and a denied human presenting system.* can close or retire an autonomy=D stage. That contradicts 'confines it to non-gated, non-[D] stages' and 'every humanGate and autonomy=D stage then 403s it'.
- **KD-known-defects** — The gate over-restricts in the opposite direction: the routed owner of a seeded humanGate stage is refused on it.
- **KD-known-defects** — For every CPT row written before the fix, the change brings back the over-claim it was meant to close. Those rows persisted 'ai:cpt-generator' unconditionally, no migration corrects them, and the GovFlow lane and Full-CPT chip now follow that false column.
- **KD-known-defects** — The flags are asserted on only two of the three branches. On the configured-but-failing branch, none of the seven published llmDrafted fields, nor CPT generatedBy, is asserted. So a regression to a configuration-derived flag would pass every KD assertion.
- **R3-committee-workflow** — For a gated decision, /votes and the gate are tied to the stage's CURRENT entry, not to the round that decided the decision. A send-back that passes back over APPROVAL after the decision empties the sanction record's votes and leaves the lifecycle stuck at a re-armed gate that nothing can feed.
- **R3-committee-workflow** — **FIXED `595db3e`** (e2e_workflow_engine §7j, both directions) — The cursor can leapfrog an open gate. openApprovalGate moves the cursor forward but leaves earlier stages open, and the helper that moves the cursor after a stage completes only looks for PENDING stages. Advancing the last pre-approval stage therefore enters DOCUMENTATION (and mints a cad.queue task) while the committee is still voting, and record() can then walk the instance to COMPLETED with the gate open. This is a fifth site of the 'guard is a class' defect, and it is unguarded.
- **R3-committee-workflow** — For a committee decision routed before this change and still in flight, the first post-deploy vote discards the locally recorded votes. Those votes then disappear from /votes, the same member can vote again, and the code comment describes a cause that cannot happen.
- **R3-committee-workflow** — The convergence branch ('the gate is already satisfied, so finalise') ignores the caller's requested outcome, the instance status and the router exclusion. It records the caller as the human who finalised and applies the caller's CPs and rationale. The trigger does not have to be malicious: an HTTP timeout after the engine has committed is enough.

## Wave-2 open item closed alongside

- **D (collateral inbound)** — `messageId` was refused-on-absence as "the replay anchor" and never used: a gateway retry under a fresh idempotencyKey filed the same mail twice. A message already on file under its Message-ID is now a replay whatever key it carries; the suite now sends one Message-ID under two keys (the old assertion, named for Message-ID dedup, resent the same key).

## Gate

Final regression at `595db3e`: **141 suites · 8050 assertions · 0 failures**, fresh stack, database
verified empty through the API after startup. Migration harnesses against the populated tables, at
the same commit: flyway 39/0 · rebuild 34/0 · upgrade 20/0 · r10l-revolving 16/0. (Earlier gate at
`faad619`: 141 · 8048 · 0.) Report `20261119T051709` is a labelled MIXED RUN (scripts edited
mid-run) and is not a gate.

---

# Refute round — adversarial verification of the demo-truth slice (U1-U6)

Four read-only verifiers re-read the merged demo-truth round at `71fe839`. Each was told to refute
its slice, using live requests against the running stack on `refute-` counterparties only:
DoA / committee, posture / CAD / workflow, origination / decision truth, and risk / gateway /
frontend. They returned **33 findings: 3 blockers, 16 majors and 14 minors.** Six fix units, one per
service, closed **all 3 blockers and all 16 majors (19 fixes)**. Each fix unit reports an assertion that
fails on the old code. This file did not re-run any suite against the old code; the gate below ran
them green on the new code. The 14 minors and one deferred half of a major are open, listed in
`docs/KNOWN-DEFECTS.md` → *Still open at `4b66b6a`*. The findings record is the workflow's output and
is not committed; the dispositions below are checked against the commit messages and the suites each commit touches.

Verdicts:

| Slice | Verdict |
|---|---|
| doa-committee | **Refuted**: 2 blockers, 6 majors, 3 minors. |
| posture-cad-workflow | **Refuted in part**: 7 majors, 2 minors. The fail-closed default held on every `require()` path. |
| origination-decision-truth | **Refuted**: 1 blocker, 2 majors, 3 minors. The annexure section provenance, the CPT `generatedBy` backfill and the CP_MASTER outage fail-close held. |
| risk-gateway-frontend | **Refuted on one gate**: 1 major, 6 minors. |

## Blockers (3, all fixed)

| # | Finding | Fix | Pinned by |
|---|---|---|---|
| RF-B1 | After routing, and even after approval, a deal's facility structure could change, with no re-route. Live example: routed 40M to RM_HEAD, then +900M while pending, approved by one RM_HEAD, then +500M; the limit build sanctioned 1.44bn. | `6308e4b`: every facility / collateral / sublimit add, edit and remove runs the structure lock. That is the status half, then the decision-service read: 409 `STRUCTURE_LOCKED`, or 502 when it cannot be verified. | `e2e_deal_edit`, `e2e_doc_routing`, `e2e_spread_versions` (`971b928`) |
| RF-B2 | `routedExposure` was converted into the deal's own headline currency, then compared with DOA_MATRIX thresholds that are in the jurisdiction's currency. | `10f1bdf`: `DoaExposure` converts every facility into the DOA_MATRIX currency. That is the pack's `currency`, else the jurisdiction default, else the FX base. | `e2e_decisioning` §0b/0f-0i |
| RF-B3 | A SIMULATED or unconfirmed re-spread could be routed and approved on a leftover rating. | `10f1bdf`: `initiate` refuses 409 `SPREAD_NOT_CONFIRMED`, and 409 `RATING_STALE` when a spread version postdates the rating of record. | `e2e_spread_versions` §12 |

## Majors (16, all fixed)

| # | Finding | Fix |
|---|---|---|
| RF-M1 | A single-facility deal routed on the never-updated `requestedAmount`. | `10f1bdf`: every facility of record counts at its current amount. `e2e_smoke` §8 now asserts basis `SUM_OF_MAIN_LINE_FACILITIES` (`13791d3`). |
| RF-M2 | Amendments summed raw cross-currency amounts, and a committee-class amendment passed on one signature. | `10f1bdf`: the amendment routes on the FX-converted post-amendment total. A committee-class amendment is 409 `COMMITTEE_CLASS_AMENDMENT` until P0-3b. `e2e_amendment` §7, §9. |
| RF-M3 | DoA ignored the obligor's other live exposure (six 45M siblings each routed to RM_HEAD). | `10f1bdf`: routing adds the obligor's other PENDING_APPROVAL / approved decisions at their current envelopes. The evidence goes in `routingBasis`. |
| RF-M4 | `decide()` accepted one signature on a legacy committee-class row with `committee_mode = 0`. | `10f1bdf`: such a row is refused with 409. |
| RF-M5 | `doaMatrix()` swallowed config-service's 404 into a non-conservative built-in fallback. | `10f1bdf`: `doaMatrixStrict` returns 409 `NO_GOVERNED_DOA` on a 404 and 502 on any other failure. The lenient fallback is now the minimum per tier across the seeded packs, and is marked. |
| RF-M6 | Any X-Actor could write the FX table that decides the DoA tier of a cross-currency deal. | `900f844`: the writer must be named and hold TREASURY_OPS / MARKET_DATA. A move is day-banded (default 10%); beyond the band it goes through maker-checker. Every rate carries provenance. `e2e_smoke` §34, `e2e_currency` §8 (`8d551f0`). |
| RF-M7 | The routed-owner door let the spread's maker close SPREAD_CONFIRM, and close it out of order. | `2a6bf4a`: the door opens only on the live cursor stage, never for the maker of what the gate checks, read from origination. `e2e_workflow` §4b(e), (e4)-(e6). |
| RF-M8 | A `<FT>:*` product list displaced the security documents. | `611afed`: the product list and the per-security list are unioned. |
| RF-M9 | Deal-level and orphaned collateral vanished from the CAD checklist. | `611afed`: deal-level collateral applies to every facility. Orphaned collateral is applied and its reason recorded. |
| RF-M10 | Labelled fallbacks opened real CAD cases that completed and released limits. | `611afed`: an origination 404 is a 404; an outage is a 502; CHECKLIST_MASTER is read strictly; a pre-fix FALLBACK / CONFIG_UNAVAILABLE case cannot complete or release (409). |
| RF-M11 | CAD item update, complete and limit-release had no RBAC, no maker-checker, no sanction check, and a default X-Actor. | `611afed`: named X-Actor; a CAD role through the fail-closed directory; maker ≠ checker; release only under a DECIDED APPROVE / CONDITIONAL_APPROVE (409 `NO_APPROVED_DECISION`). `e2e_perfection` 7, 8c, 8e-8i. |
| RF-M12 | `withdraw`, `sendBack`, `block` and `unblock` had no role gate, and `sendBack` re-activated a WITHDRAWN or COMPLETED instance. | `1c05f59`: they are WORKFLOW_ADVANCE acts for a HUMAN; a terminal lifecycle stays terminal. `e2e_workflow` §13. |
| RF-M13 | GOVERNANCE_POSTURE, ACTOR_ROLE, ACTION_ROLE and ASSIGNMENT_POOL could be changed with no role, and a missing X-Actor defaulted to `master.maker` / `master.checker`. | `8b33aa9`: the maker and the checker must each be a named ACCESS_ADMIN human. There are no X-Actor defaults, and nobody grants themselves a role. `e2e_governance_posture` §1b. |
| RF-M14 | The financials lock read only the latest decision, so re-route + REFER reopened an approved deal. | `6308e4b`: the lock reads `GET /api/decisions/{ref}/history`. |
| RF-M15 | A confirmed FACILITY_DOC extraction added a facility to a decided deal, stamped as a HUMAN add. | `6308e4b`: routing probes the lock and skips with `DOC_ROUTING_SKIPPED` (SYSTEM). A routed add is stamped SYSTEM/engine. |
| RF-M16 | The adopter-or-discarder ≠ confirmer bar could be passed: one map per question kept only the last stamp. | `7673438`: the bar is a set per question; a replaced stamp is kept in `prior_disposers` (risk `V109.16`, nullable). `e2e_autoscoring_answers` (`bdbb7ba`). |

## Minors (14, open)

None was taken by a fix unit. Each is listed with its location in `docs/KNOWN-DEFECTS.md` → *Still
open at `4b66b6a`* (items 1-14). The deferred half of RF-M6 is open too: decision-service does not
refuse a route on an unauthorised or out-of-band FX rate, and does not pin the FX snapshot into
`routingBasis`.

## Earlier majors in this file, closed since

The fixes landed in the demo-truth round and the refute round:

- **KD — SYSTEM / AI could close an autonomy=D stage** → `073f007` (`e2e_workflow_engine` §7k,
  `e2e_auto_movement`).
- **KD — the routed owner was refused on its own humanGate stage** → the routed-owner door,
  `073f007`. The refute round then narrowed it (`2a6bf4a`).
- **KD — CPT rows persisted `ai:cpt-generator` unconditionally** → decision `V99.5` derives
  `generated_by` from each row's own `CPT_GENERATED` event (`bb5381c`). Harness:
  `e2e_cpt_backfill_migration.py` (`c484b2e`).
- **KD — flags asserted on two of three branches** → `0203208` (`e2e_llm`, configured-but-failing
  branch).
- **A — the summing branch had no discriminating fixture** → `08ba1f0` (`e2e_projection` §11e).
- **C — no alias-form candidate; the vote citation gave rationale to one voter** → `ec781d9`
  (`e2e_rationale_precedent`).

Still open from this file: the three R3 majors (gate / votes tied to the stage's current entry;
in-flight legacy votes; the convergence branch ignoring the requested outcome) and A's non-linear
`prev_` money lines. U5 disclosed the last one in `methodologyNotes`. `ba4cdd7` (a committee is
pinned to the round that decides it) landed after this file's gate. Whether it closes the first two
R3 majors is not re-verified here.

## Gate

| Run | At | Suites · assertions · failures | Status |
|---|---|---|---|
| `20261121T055912` | `d0e4d9d` (all fix units merged) | 146 · 9507 passed · 4 failed | Not a gate. `e2e_smoke` had 4 failures and `e2e_collections` exited non-zero. Kept as the record (`45e77fc`). |
| `20261121T062618` | `13791d3` | **146 · 9525 · 0** | **Gate.** `13791d3` reconciled three suites with the new rules (smoke §8 counted-facility basis, §34 governed maker for the AI_AGENT fixture, collections tranche sized to headroom, the USD UI fixture resized to an individual tier). No product code changed. |

The report is committed by `4b66b6a`. No migration-harness run over populated rows is recorded for
decision `V99.1` / `V99.5` or risk `V109.16` (the last recorded run is `03e5e99`, at `595db3e`).

---

# Rounds after the open-items gate (`0a0cfd9` → `991f959`, then principal-locks)

Each round below was built in isolated units, merged, and gated by a full regression on a fresh
stack after a clean build. The browser checks ran on the same stack. A fix is recorded only where a
commit names the e2e assertion that pins it. This file did not re-run any suite against the old code.
The fix units report those assertions as failing there.

## No raw JSON on screen (contract §8A)

* **Finding.** Screens printed `JSON.stringify` dumps, `[object Object]`, Java `Map` / `List`
  `toString`s and upstream bodies in readouts, refusals, audit summaries and toasts.
* **Fix.** `ValueView` / `humanizeKey` / `plainText` in `ui.tsx` (`3d963fb`, `fdb5618`). Every
  readout renders through them. Raw JSON is allowed only behind **Advanced · raw JSON**
  (`[data-raw-json-editor]`). On the backend, refusals quote the upstream's own message through
  helix-common `UpstreamErrors`, never its body (`031857a`). Lists and maps go through `HumanText`
  (`89c65cc`). A plain upstream 404 stays a 404 (`427c75a`).
* **Guards.** Lint `no-raw-json` (`cc6dbdf`). Sweep **P10** is a failing per-route check, and it
  also catches a Java List / Set `toString` (`778da7d`, `d2b38f7`). Contract §8A (`4e1b8cf`).
* **Pinned by.** `e2e_frontend_labels` §4b / §4c / §8A, and `e2e_human_readable_text` (live, built
  jars and source guards).
* **Gate.** `20261121T204838` at `3231dc8`: 150 · 9910 · 0, sweep 73 routes / 2250 / 0. After the
  adversarial fixes: `20261122T014907` at `8e093d0`, 150 · 9983 · 0.

## Figure units

* **Finding.** Units were guessed from key names: `pct` became `%`, revenue read `4500000000.00x`,
  weeks read as a multiple, and days carried a rupee sign.
* **Fix.** A unit is shown only where the source declares it (`b45c42c`). Canonical-chart lines are
  money. FINANCIAL_TEMPLATE lines show a plain number under the template's label. One shared ratio
  table, `ratio-format.tsx`, is pinned to helix-common `StandardRatios.KEYS`. Unknown ratio codes are
  `NUMBER` (`3ff692f`).
* **Pinned by.** `e2e_frontend_labels` §4f (11 needles, all failing on `595e313`), and `1fd4303`
  (the figures package's ratio units equal the frontend table).
* **Gate.** In the `8e093d0` gate above.

## Book currency basis

* **Finding.** Book aggregates added INR, AED and USD as one unit. Concentration compared that sum
  with a capital base in another currency. The copilot formatted every amount in rupees.
* **Fix.** portfolio keeps every money aggregate per currency. It states one figure with a basis:
  `SINGLE_CURRENCY`, `FX_CONVERTED` (at limit-service's governed FX, snapshot recorded) or
  `FX_UNAVAILABLE` (null plus a warning, never 0) (`7fdb223`, `b4504b4`, `68de0b9`, `90e642e`). The
  copilot quotes the stated figure in its currency and never adds currencies (`9a816ba`, `7614c86`).
  An unknown basis is never read as 0 (`b885c66`). Every book card carries one basis chip (`052b8f3`).
* **Pinned by.** `e2e_book_currency` (new) and `e2e_human_readable_text` G5 / G5b.
  `e2e_frontend_labels` §4h. The book-screen browser checks: 145/0, MIS stress 18/0, cash-flow and
  exposures 16/0.
* **Gate.** `20261122T072939` at `b2aaaa2`: 151 · 10192 · 0.

## Queue truth: the SERVICE mirror close

* **Finding.** A queue row did not close when its domain act happened. A decision decided by a
  non-assignee left its approval row ASSIGNED, behind a swallowed 403. Concession, deviation and
  IP-note rows never closed. Any person could close an unassigned row by naming its dedupe key.
* **Fix.** workflow `POST /api/tasks/mirror/close` admits only a SERVICE principal (`f8c5295`).
  helix-common `TaskClient.closeMirror` closes the domain service's own row as
  `system.<service>`, on behalf of the human. It closes after commit inside a transaction, and a
  refusal is `QUEUE_MIRROR_CLOSE_FAILED` on the service's trail, never swallowed (`ee13a1b`,
  `b376cd3`, `f76602b`). The dedupe-key arm of the person-facing complete requires a named SERVICE
  principal (`9bdc8e1`). Reconcile retires stale rows (`29fecb5`, `f8ad115`). The same round made the
  CAD limit release call limit-service's real release (`757984d`).
* **Pinned by.** `e2e_queue_truth` (new) and `e2e_limit_sanctioned` A2 / C2.
* **Gate.** `20261122T092835` at `b6ed8bd`: 152 · 10383 · 0. On the populated book, reconcile
  retired 69 stale rows and 143 stale stage rows.

## Case header and gate consequence

* **Finding.** The deal bar showed the bare requested amount, not the routed or proposed total. A
  credit-consequential confirm did not say what it records or who acts next.
* **Fix.** The case header shows PROPOSED (the routed `dealExposure` in the matrix currency, else the
  envelope total, `NOT STATED` on `FX_UNAVAILABLE`), EXISTING (the obligor aggregate), the grade at
  sanction, and rating validity. INCREMENTAL is not computed (`57039d7`, `dfccd78`). `GateButton` /
  `AskSpec` state the consequence and the next owner, read off the endpoint each gate posts
  (`542f5fa`, `004176e`). Risk Lab no longer calls an unconfirmed grade "of record" (`52b5b7b`,
  `e7e2c1d`).
* **Pinned by.** `e2e_frontend_labels` §4i (all 14 needles failing on `56dbffd`) and §4k, `case_header.mjs`
  187/0, the truth screens 38/0, gate consequences 56/0, and UI-CONTRACT §2.2a / §7.2a.
* **Gate.** In the `b6ed8bd` gate above.

## The case view read

* **What.** `GET /decision/api/case/{ref}` gives one read of the facts the case-led navigator needs
  (`ebc07ac`…`17bb92a`): 27 sections, each quoting the existing read it names. It is a pure,
  fail-soft aggregation: a failed read leaves its section `NOT_STATED` with the upstream's reason, and
  nothing is derived or written. Alongside it: `GET /api/cad/cases?applicationRef=` (`61f7b08`), the
  amendment FX pin (`2af5f45`, decision `V99.7.40`), the company-rating peer currency (`1958b68`), and
  P0-3c in workflow and config sign-off (`0317814`, `a86914a`).
* **Pinned by.** `e2e_case_view` (new), `e2e_amendment` §1 / §9, `e2e_company_rating` §5,
  `e2e_workflow` §14 and `e2e_pd_calibration` B5c.
* **Principal-locks follow-up.** The structure lock was a stated gap in the case view. origination
  now answers `GET /api/applications/{ref}/locks` with its own verdict, computed by the write guards'
  own code, and the case view quotes it (`be4709a`). It is pinned by `e2e_case_view` 3a. In the same
  unit, limit release and the governance-control maker / checker refuse a DECLARED SERVICE /
  AI_AGENT (`76a215a`, `d3519f9`; `e2e_limit_sanctioned` C, `e2e_governance_posture` §1b(e)).
* **Gate.** None yet. The case view round and the principal-locks unit are build-verified only. The
  last gate is `b6ed8bd`.
