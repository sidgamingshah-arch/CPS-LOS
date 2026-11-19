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
