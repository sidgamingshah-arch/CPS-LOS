# Fast build, week U1, lane e: brief

Read `docs/handoff/u1-brief-common.md` first; its rules bind this lane.

**Lane e: honest small fixes.** It covers:
- **Reason-code pickers** on decide (DECLINE), workflow send-back and amendments.
- **A masters catalogue check** in CI, and the catalogue entries it finds missing.
- **The EWS data gap.** An absent ratio is never read as healthy.
- **Company intelligence on the external data hub.** It reads the hub instead of a hard-coded "not installed".

**No figure moves.** No EWS signal moves while the new trigger is disabled, and every request without a reason code is byte-identical.

**Branch, block, handoff.** Branch `claude/ubi-u1-e-small-fixes`. Block `380`–`389` on every service. Use portfolio `V1.380` only if the EWS run must persist the new state and no existing JSON column can hold it; then add its twin and a rows-present proof. Handoff `docs/handoff/u1-lane-e.md`.

**What this lane builds on** (verified at `aa72df5f` and re-read on `product/base` at `16ad25b8`. The six relabel commits changed no line count in code; PR #53's `08ebe0d1`, under them, added one `run_regression.py` entry at `:249`, so the `SUITES` lines after `:248` are one later than at `aa72df5f`, and the numbers here are the `16ad25b8` ones. Re-check each one verbatim at `<cut>`):
- **Decide.** `frontend/src/pages/DecisionOutcome.tsx:32` (`OutcomeInput`). Its call sites are `DealWorkspace.tsx:1786-1787`, `DecisionCockpit.tsx:512-513` and `Committee.tsx:219-220`. The server validates an optional `reasonCode` on DECLINE against `DECLINE_REASON` (CLAUDE.md, Theme K).
- **Workflow send-back.** `api.ts:2622-2623` sends `{toStageKey, note}`. `WorkflowController.java:54-55` takes `SendBackRequest(toStageKey, note, reasonCode)` and validates it against RETURN_REASON (`:168-182`).
- **Task send-back.** `api.ts:3035-3036` sends `{note}`, and `TaskController.java:205-211` takes `NoteRequest` only. There is NO server reason code on the task door. That door is a follow-up (owner question), not this lane.
- **Amendments.** The body `{facilityRef, reason}` is at `Structuring.tsx:380`. `FacilityAmendmentController.java:36` takes an OPTIONAL AMENDMENT_REASON `reasonCode`, validated by `ReasonCodeGuard.require` (`:53`) before anything is written.
- **The masters catalogue.** `masters.list(type)` (`api.ts:2508`). The catalogue is `frontend/src/pages/Masters.tsx`, with a focus deep link at `:239-244`. These 12 types are reachable today only by deep link:
  - DECLINE_REASON, RETURN_REASON, AMENDMENT_REASON;
  - ELIGIBILITY_POLICY;
  - RATING_SYSTEM_OF_RECORD, INTERNAL_RATING_SYSTEM, INTERNAL_RATING_FIELD_MAP;
  - ACCOUNT_CONDUCT_METRIC;
  - AICAM_MEMO_POLICY;
  - EVAL_ACCEPTANCE;
  - REPORT_INTEL_POLICY;
  - AICAM_SECTION_MAP (authored only, never seeded).
- **EWS.** `portfolio-service/.../EwsService.java:85` reads `ratios.getOrDefault("NET_LEVERAGE", 0.0)` and `:94` `getOrDefault("DSCR", 99.0)`, so an absent ratio reads as healthy.
- **Company intelligence.** `decision-service/.../CompanyIntelService.java:309-329` (`:310`) hard-codes "No filings / charge-register / litigation connector (roadmap D3) is installed". The hub panel is `GET /counterparty/api/external-data/counterparties/{id}` (`ExternalDataController.java:125`, a Long id).

**Priority and cut lines.**
- **Tier 1 (must):** items 1 and 2, the EWS gap and company intel, with their suites.
- **Tier 2 (must):** item 3, the catalogue check.
- **Tier 3:** item 4, the pickers. Cut the amendment picker first.

### Items

1. **EWS data gap.**
   - An absent `NET_LEVERAGE` or `DSCR` is `NOT_EVALUATED` with its reason on the run's output (per obligor, per ratio), never a pass.
   - An optional `EWS_TRIGGER/RATIO_DATA_GAP` raises a `RATIO_DATA_GAP` signal for such an obligor. It is seeded DISABLED by `config-service/.../seed/EwsDataGapSeeder.java` `@Order(36)`.
   - With the trigger disabled, every obligor's signals are byte-identical, and obligors with both ratios present are byte-identical in every field.
   - Run `e2e_account_conduct`, `e2e_config_rollout`, `e2e_notifications` and `e2e_smoke` unchanged.
2. **Company intelligence on the hub.**
   - Resolve the counterparty's id from `cpRef` through the read `CompanyIntelService` already makes. Then read the panel per domain: MCA → filings and charges; LITIGATION → litigation.
   - **What each section shows:**
     - a landed record is `READ` with the gateway path;
     - `NO_RECORD` and `STALE` are stated as such;
     - otherwise `NOT_STATED` with the panel's reason;
     - an outage is `NOT_STATED` with `UpstreamErrors.reason`, never a 5xx (the aggregation is fail-soft).
   - Remove the hard-coded sentence.
   - Propose the corrected CLAUDE.md sentence ("Filings / charges / litigation registers stay NOT_STATED until the D3 connectors land") in your handoff §9.
3. **Masters catalogue check** `scripts/check_masters_catalogue.py`.
   - **What it compares.** Every master type a config seeder writes, statically parsed from the `seedShipped` / `seedIfAbsent` calls under `config-service/src/main/java`, plus an "authored-only" list (types a bank authors with no seed, such as AICAM_SECTION_MAP), against the keys of the `Masters.tsx` catalogue.
   - **The exclusion list,** with reasons: `AUTO_DECISION_CONTROL` is written only through decision-service; `AUTO_DECISION_SUSPENSION` is refused.
   - **The selftest.** `--selftest` with planted fixtures.
   - **The missing entries.** Add the 12 types after `SLA_NOTICE_POLICY` (`Masters.tsx:124`), each with a plain note on its payload. Confirm the count on the first run, and state any difference.
   - **CI.** One step in the `backend` job after `gen_http_client_inventory.py --check` (`ci.yml:66`): `python3 scripts/check_masters_catalogue.py --selftest && python3 scripts/check_masters_catalogue.py`.
   - **Other lanes' types.** Lanes a, c, d and f add their own types to the catalogue. Never exclude one to make your branch pass; the integrator runs the check after the merge.
4. **Reason-code pickers.**
   - A `ReasonCodePicker` component (`frontend/src/components/`) lists the ACTIVE records of the governed master through `masters.list`, with its label through `term()`. It is optional.
   - **Where it is wired:**
     - decide: `OutcomeInput` (`DecisionOutcome.tsx:32`) gains an optional `reasonCode`, sent for DECLINE only, at the three call sites;
     - workflow `sendBack` (`api.ts:2622-2623`) sends `reasonCode` from RETURN_REASON;
     - the amendment body (`Structuring.tsx:380`) adds AMENDMENT_REASON. Confirm the servicing-card and automated-decision-gate call sites, and name them.
   - With no code chosen, the request is byte-identical (the key is not sent).
   - The task `sendBack` (`api.ts:3035-3036`) is untouched.

**Suites.**
- `scripts/e2e_ews_data_gap.py`, after `e2e_company_intelligence` (`:268`). It covers:
  - NOT_EVALUATED for an absent ratio;
  - signals byte-identical with the trigger disabled;
  - the trigger enabled (maker-checker, restored) raises exactly the gap signal;
  - an obligor with ratios is byte-identical.
- New cases in `scripts/e2e_company_intelligence.py`, on `scripts/external_data_stub.py` (an OS-assigned port), following `e2e_connector_hub`'s provider and DATA-egress fixture (maker-checker, restored in `finally`). They cover READ, NO_RECORD, NOT_STATED and outage.
- `frontend/e2e/reason_code_ui.mjs`: the picker lists only ACTIVE codes, a chosen code reaches the server, and the server refuses an unknown code.

**Shared files: lane e's anchors.**
- `Masters.tsx` after `:124`.
- `api.ts` `:2622-2623`.
- `ci.yml` after `:66`.
- `run_regression.py` after `:268`.

**Do NOT edit:** `MasterController.java` (no new validator), `MasterSeeder.java`, `TaskController.java`, `WorkflowController.java`, `FiguresPackageService.java`.

**Mutation proofs:**
- restore the `getOrDefault(…, 99.0)` (the NOT_EVALUATED check fails);
- hard-code the panel answer (the outage case fails);
- drop a catalogue entry (the check fails).

**Proposed CLAUDE.md text:** a correction to the "Company intelligence quotes owners and says NOT_STATED" bullet, and one bullet after it on the EWS data gap and the catalogue check.
