# Lane e handoff — week U1: honest small fixes

Branch `claude/ubi-u1-e-small-fixes`, cut `3633ce64` on `product/base`. No pull request opened, nothing merged. No
`product/base` fix commit was named by the integrator, so nothing was merged from base.

All four tiers of the brief are built and verified; nothing was cut.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| **1. EWS data gap** | portfolio `EwsService.scanRun` / `ScanRun` / `RatioCheck`, `PortfolioService.scanRun`, `PortfolioController` `POST /api/portfolio/exposures/{ref}/ews/run` | Every leverage / coverage rule now states EVALUATED / NOT_EVALUATED / RULE_DISABLED with its reason. A NET_LEVERAGE or DSCR that is not a figure is NOT_EVALUATED, never read as a pass: absent from the credit inputs, no ratios stated at all, no financial period, or (NET_LEVERAGE only) the StandardRatios fallback over a zero or negative EBITDA. The firing rules are the old ones with a null check, so every signal is byte-identical while the new trigger is disabled. `/ews/run` answers the scan's signals plus the checks; the existing `/ews/scan` answer is unchanged. The `EWS_SCAN` audit detail gains `ratiosNotEvaluated` only when it is non-empty. |
| 1. RATIO_DATA_GAP trigger | config `seed/EwsDataGapSeeder` `@Order(36)`; `config/base-posture/in-force.d/u1-e.json` | `EWS_TRIGGER/RATIO_DATA_GAP` is seeded absent-only, ACTIVE, `enabled:false`, `illustrative:true`, MEDIUM. Enabled (maker-checker), it raises ONE MEDIUM INTERNAL signal per scan naming the ratios not evaluated. The in-force.d entry declares it for lane a's base-posture check. |
| **2. Company intel on the hub** | decision `CompanyIntelService`, `CompanyIntelController` | The hard-coded "no connector (D3) is installed" sentence is gone. Filings and charges read the hub's MCA domain, and the court registry its LITIGATION domain, from `GET /counterparty/api/external-data/counterparties/{id}`. Each section is READ, NO_RECORD (a provider's stated absence), STALE (past its refresh policy; still quoted) or NOT_STATED with the panel's own reason; an unreadable panel is NOT_STATED with `UpstreamErrors.reason`, and the profile stays 200. Every hub section carries `domain`, `recordId`, `recordSource`, provider, licence, fetched-at, freshness and `advisory:true`. Litigation keeps the registry's status on `registry` / `registryReason` beside what the borrower profile and the news feed state. A registry answer that is not READ never hides a profile-stated suit: the section then reads the profile. Optional `?asOf=yyyy-MM-dd` (400 otherwise) for the freshness view. Nothing is written. UI: `frontend/src/pages/CompanyIntel.tsx` renders the hub data, its provenance and the registry status. |
| **3. Masters catalogue check** | `scripts/check_masters_catalogue.py` (`--selftest`, 17 plants; `--list`); `.github/workflows/ci.yml` backend job, after `gen_http_client_inventory.py --check` | It parses statically every `seedShipped` / `seedIfAbsent` / `seedActive` call (and `DecisioningSeeder.Sink.seed`) under `config-service/src/main/java`. It resolves literals, constants (including a constant aliased to another class's constant), helper parameters through their callers, and locals. A file's own seed wrapper is not read as a type, and comments are stripped on both sides. It compares the result, plus an authored-only list (`AICAM_SECTION_MAP`), with the `Masters.tsx` catalogue keys. Exclusions, with reasons: `AUTO_DECISION_CONTROL`, `AUTO_DECISION_SUSPENSION`. Exit 0 / 1 / 2. Real run: 87 seeded, 1 authored-only, 2 excluded, 98 entries, OK, in 0.4 s. |
| 3. Catalogue entries | `frontend/src/pages/Masters.tsx`, after `SLA_NOTICE_POLICY` | **22 types added** (76 → 98 entries), not 12. The 12 the brief named: DECLINE_REASON, RETURN_REASON, AMENDMENT_REASON, ELIGIBILITY_POLICY, RATING_SYSTEM_OF_RECORD, INTERNAL_RATING_SYSTEM, INTERNAL_RATING_FIELD_MAP, ACCOUNT_CONDUCT_METRIC, AICAM_MEMO_POLICY, EVAL_ACCEPTANCE, REPORT_INTEL_POLICY, AICAM_SECTION_MAP. And 10 more the check found seeded with no entry (commit `1452162`'s message says 21: ELIGIBILITY_POLICY, seeded through the Sink, was counted only after the Sink was read): DOCUMENT_VALIDITY_RULE, TRANSLATION_GLOSSARY, EXTERNAL_DATA_DOMAIN, EXTERNAL_DATA_PROVIDER, EXTERNAL_DATA_ROUTING, OPPORTUNITY_SCORING, LOGIN_POLICY, PROCESSING_PURPOSE, RETENTION_RULE, PII_MASKING_POLICY. Each has a plain note. |
| **4. Reason-code pickers** | `frontend/src/components/ReasonCodePicker.tsx` (`useReasonCodes`, `reasonCodeFields`, `ReasonCodePicker`, `chosenReasonCode`) | The picker lists the usable codes (ACTIVE, payload `active` not false: the server's `ReasonCodes.usable` rule), with labels through `term()`. It is optional everywhere ("No reason code"). If the list cannot be read, no code is offered, a DegradedNotice names the list and says the act is recorded without a code (in the confirm dialog's body, or in place of the standalone picker), and the act can still be recorded. While the list is loading, the field reads "Loading codes…" and offers no code (see §10, F2). |
| 4. Decide | `DecisionOutcome.tsx` (`OutcomeInput.reasonCode?`, `decideBody`, prop `declineReasonCodes`); `DealWorkspace.tsx`, `DecisionCockpit.tsx` (`declineReasonCodes={!committee}`), `Committee.tsx` (body only) | The DECLINE_REASON field appears on Decline only, and only on a single-signatory decide. The server refuses a code on a committee vote (`REASON_CODE_COMMITTEE_UNSUPPORTED`), so neither the Committee Room nor a committee-mode deal offers one. The key is sent on DECLINE only. With none chosen, the body is byte-identical (same keys, same order). |
| 4. Send-back | `WorkflowTracker.tsx`; `api.ts` `workflow.sendBack` (body type gains `reasonCode?`) | RETURN_REASON picker in the send-back dialog. The key is sent only when one is chosen. The task send-back (`tasks.sendBack`) is untouched. |
| 4. Amendment | `Structuring.tsx` (propose form) | AMENDMENT_REASON picker below Reason. The key is sent only when one is chosen. |
| 4. Existing call sites (confirmed, not changed) | `ServicingCard.tsx:373 / 484 / 503` (SETTLEMENT / DEFERRAL / POSTPONEMENT, a REQUIRED free-text AMENDMENT_REASON field); `AutoDecisionGates.tsx:107 / 215` (automated-decision override, free-text DECLINE_REASON, sent as `null` when empty) | Both already send a code; see §7. |
| Suites | `scripts/e2e_ews_data_gap.py` (new, in `run_regression.py` after `e2e_company_intelligence`); `scripts/e2e_company_intelligence.py` (hub cases); `frontend/e2e/reason_code_ui.mjs` (new) | See §4. |

## 2. Commits

`421f013`, `74d16ea`, `e02e0cf`, `5a4e6d8`, `6695b4a`, `1452162`, `fc9fe9d`, `4bee3e7` (review fixes), and the final commit carrying this file.

## 3. Migrations

None, on either line. The EWS run's state is returned and audited, not persisted, so the brief's conditional portfolio `V1.380` was not needed. The block `380`–`389` is unused on every service, and lost.

## 4. Verification

**Reference for the cut** (integrator, 2026-12-23): the full regression on `3633ce64`, run alone on a fresh `HELIX_DATA_DIR` after a clean build, gave **241 suites, 19,267 assertions passed, 0 failed**, Overall PASS (73 min).

**Build:** `mvn -DskipTests -Dmaven.compiler.release=21 clean package` OK.

**Full regression** (fresh `HELIX_DATA_DIR`, `run-all.sh`, `run_regression.py`, run alone): **242 suites** (241 + `e2e_ews_data_gap`), **19,075 passed, 6 failed** in 5 suites, 57.9 min. None of the six is a product failure:
- **4 failures came from my run, not the code.** I did not export `HELIX_DATA_DIR` to the regression, and these suites read the stack's SQLite files directly ("the live config.db is readable" / "not the live store"). Re-run alone with it exported, all were green: `e2e_pd_calibration` 204 / 0, `e2e_doa_matrix_validation` 90 / 0, `e2e_individuals_lifecycle` 172 / 0, `e2e_auto_decision_quote` 47 / 0. The integrator's run exports it.
- **1 failure came from my mid-run edit** (`e2e_company_intelligence`, 47 / 1). The suite file picked up the review-fix assertion while the deployed jar did not yet carry the fix. After the rebuild: **49 / 0**.
- Not one of the five touches this lane's code paths. No failure needed showing on the cut.

**After the review fixes** (decision-service rebuilt and restarted; then the whole stack restarted on the same data):
- `e2e_ews_data_gap` **33 / 0** (includes the private absent-ratio case);
- `e2e_company_intelligence` **49 / 0** (includes the private hub-outage case);
- `e2e_config_dimensions` 31 / 0;
- `e2e_smoke` 549 / 0 in the regression.

**Frontend:**
- `npm ci`, `tsc --noEmit` and `vite build` OK.
- `ui-contract-lint --strict` on all 10 changed / new files: 0 violations.
- Every `npm run *:selftest` OK: case, work, nomenclature, workbench, lint, screens, session, export, i18n, rtl.
- Browser, on Vite and the stack: `browser_smoke` **85 / 0**; `ui_contract_sweep` **2,914 assertions, 0 failed**; `reason_code_ui` **19 / 0**.

**Static guards:**
- `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`, `airgap_check` and `gen_http_client_inventory --check`: all OK.
- `check_masters_catalogue --selftest` 17 / 17, and the real run OK.
- Client-name grep (`git diff --name-only 3633ce64 | xargs git grep -nwI -e <each deny pattern>`, and the commit messages): no hits.
- No model identifiers anywhere in the diff.

**Mutation proofs.** Each line was changed, the service rebuilt and restarted, the suite run, and the change reverted:

| Mutation | Check that failed |
|---|---|
| `EwsService`: `Double dscr = ratios.get("DSCR")` → `ratios.getOrDefault("DSCR", 99.0)` (the old reading) | `e2e_ews_data_gap` 32 / 1: "A without NET_LEVERAGE / DSCR keys: both NOT_EVALUATED …". DSCR read EVALUATED at 99.0. |
| `CompanyIntelService.hubSection`: the unreadable-panel answer hard-coded as the old "no connector (D3) is installed" text | `e2e_company_intelligence` 48 / 1: the outage case, "filings, charges and the court registry are NOT_STATED with the upstream's own reason" |
| `CompanyIntelService`: the profile override back to `NOT_STATED.equals(registry status)` (the review finding) | `e2e_company_intelligence` 45 / 4: the stale-registry and NO_RECORD-registry cases, and both narrative-fact checks |
| `Masters.tsx`: one catalogue entry dropped (`REPORT_INTEL_POLICY`), and in a second run commented out | `check_masters_catalogue` exit 1, "MISSING REPORT_INTEL_POLICY", both times |

**What did not run:** `e2e_postgres_profile` (no migration in this lane) and `perf_load_suite` (`config/perf/` untouched).

## 5. Independent review

A Workflow with three lenses (backend, frontend, test honesty), each followed by an adversarial verifier. None of the reviewers wrote this code, and all read it statically.

| Lens | Finding | Verdict | Fix |
|---|---|---|---|
| backend | A registry answer of NO_RECORD / STALE turned litigation's status away from READ, so a profile-stated suit stopped heading the section and dropped out of the narrative's facts | **confirmed** | The section reads the profile whenever the registry is not READ; the registry status stays on `registry`. Two new checks; mutation 3 above. |
| backend | An absent ratio no longer fires even under a negative NET_LEVERAGE threshold (or a DSCR threshold above 99) | refuted (firing on an imputed value is the defect the brief removes) | Recorded in §6 |
| frontend | none | — | — |
| tests | The EWS suite never exercised an ABSENT ratio, so the brief's `getOrDefault` mutation would have passed | **confirmed** | A private portfolio-service reads credit inputs through a proxy that drops the keys (and, for a second deal, every ratio and period). Mutation 1 above. |
| tests | The outage case is skipped (a NOTE) when the gateway is not the default | refuted (a documented private-mode limit; it runs in the regression) | none |
| tests | A commented-out `Masters.tsx` entry still counted as catalogued | **confirmed** | Comments are stripped before reading keys; selftest plant added. |

## 6. Decisions taken

The conservative default in every case. Each is also an open question where it could change an answer.
- **STALE outranks NO_RECORD.** A NO_RECORD record past its refresh policy reads STALE.
- **Litigation reads the profile** whenever the registry holds no current record of its own (NOT_STATED, NO_RECORD, STALE). The registry's status is kept beside it.
- **Company intel takes an optional `asOf`**, used only for the freshness view. An invalid value is 400.
- **RATIO_DATA_GAP is MEDIUM**, global, ships disabled and illustrative, and raises one signal per scan.
- **A "run every exposure" endpoint was dropped.** A book-wide scan deletes and re-creates every signal, which resets dispositions.
- **DSCR's zero-denominator value stays EVALUATED.** It is StandardRatios' documented coverage convention (99 or 0), not a fallback; only NET_LEVERAGE's EBITDA fallback is NOT_EVALUATED.
- **A fallback value that fires under the old rule still fires.** The check reads EVALUATED and says what it read, so signals stay byte-identical.
- **The only output that is not byte-identical in theory:** an absent ratio under an authored NET_LEVERAGE threshold below 0, or a DSCR threshold above 99, no longer fires. With the seeded or any sensible threshold, nothing moves.
- **The test providers use host 127.0.0.1**, which is on the boot DATA egress list, instead of an egress record.
- **The `in-force.d` entry format is a guess**, because lane a defines it. The integrator should check it against lane a's reader.
- **The "no financial period" reason** is reached through a third proxied deal, D, whose credit inputs keep their ratios and lose only `latestFinancials` (a real deal cannot be booked without a confirmed spread, so only the proxy produces this shape). An earlier version of this line said the proxied no-ratios case reached it; it does not (`notAFigure` tests "no ratios" first, so that case is always `NO_RATIOS`). See §10, T3.
- **22 catalogue entries, not 12**, and no exclusion beyond the brief's two. The extra ten were already seeded and reachable only by deep link; PROCESSING_PURPOSE and RETENTION_RULE are also on the Data Protection screen (their note says so).
- **No decline reason code on any committee vote**, because the server refuses one.

## 7. What was cut, and what must follow

Nothing in the brief was cut. Follow-ups:
- **ServicingCard and AutoDecisionGates use free-text code fields.** Moving them onto `ReasonCodePicker` would change their requests and their required-ness (Servicing requires a code; the gate sends `null`), so they were left unchanged. Anchors: `ServicingCard.tsx:373 / 484 / 503`, `AutoDecisionGates.tsx:107 / 215`.
- **The company narrative states no hub facts** (filings, charges, cases). Only the profile's litigation fact is drafted.
- **The task-door send-back** (`TaskController` `NoteRequest`) still takes no reason code, as the brief directed.

## 8. Open questions for the owner

1. Should a committee member's decline vote carry a DECLINE_REASON code? The server refuses one today, and this lane follows it.
2. Should the servicing amendments and the automated-decision override move to the governed picker? It would make the servicing code a list choice instead of free text.
3. Is MEDIUM the right severity for RATIO_DATA_GAP when a bank enables it?

## 9. Proposed CLAUDE.md text

**Correction:** in the bullet "**Company intelligence quotes owners and says NOT_STATED** (F3)", replace the sentence "Filings / charges / litigation registers stay NOT_STATED until the D3 connectors land;" with:

> Filings and charges read the external data hub's MCA domain, and the court registry its LITIGATION domain, from the
> per-counterparty panel: READ, NO_RECORD (a provider's stated absence), STALE (past its refresh policy, still quoted) or
> NOT_STATED with the panel's reason (an unreadable panel is `UpstreamErrors.reason`, the profile still 200); a registry
> answer that is not READ never hides a profile-stated suit (`registry` keeps its status). Optional `?asOf=`;

**New bullet, after that one:**

> - **An EWS ratio that is not a figure is NOT_EVALUATED, never a pass; the masters catalogue is checked** (U1e).
>   `POST /portfolio/api/portfolio/exposures/{ref}/ews/run` states each leverage / coverage rule EVALUATED / NOT_EVALUATED
>   / RULE_DISABLED with its reason (absent, no ratios, no financial period, or NET_LEVERAGE's EBITDA fallback). The
>   firing rules are unchanged, so signals are byte-identical while `EWS_TRIGGER/RATIO_DATA_GAP` (seeded disabled,
>   illustrative) is off; enabled, it raises one MEDIUM signal naming the gaps. A new ratio rule states its check the
>   same way, and never reads an absent value as a default. `scripts/check_masters_catalogue.py` (CI) fails a seeded master type with no
>   `Masters.tsx` catalogue entry; a new seeded type gets an entry, or an `EXCLUDED` line with its reason.
>   `e2e_ews_data_gap`, `frontend/e2e/reason_code_ui.mjs`.

## 10. Integration fixes (U1 review)

Three findings of the integration review, fixed in the integration worktree and left uncommitted for the integrator.
Nothing here changes a request body, a figure or a status.

| Id | Finding | Fix |
|---|---|---|
| **F2** | When the reason-code list could not be read, or had not loaded yet, the Decline and send-back confirm dialogs dropped the field without a word (UI-CONTRACT §6.2); the standalone picker said so only as a muted span. | `ReasonCodePicker.tsx`: `ReasonCodesUnreadable` renders the existing `DegradedNotice`, naming the list ("Decline reason code list unavailable — no reason code can be chosen; the decline is recorded without one", with the read's error), and `withReasonCodeNotice` appends it to a dialog body only when the list is unreadable, so every other dialog body is unchanged. `reasonCodeFields` returns, while the list is loading, a select that offers no code with the placeholder "Loading codes…" and a hint (the dialog does not re-render its fields, so it says to cancel and reopen to choose one). The standalone picker shows the notice in place of the muted span, and a disabled "Loading codes…" select while loading. `DecisionOutcome.tsx` (Decline body) and `WorkflowTracker.tsx` (send-back body) carry the notice. The confirm-dialog spec needed no extension: its `body` already takes a node. With no code chosen, both request bodies are unchanged (same keys, same order). `frontend/e2e/reason_code_ui.mjs` §4: 4a holds the DECLINE_REASON read in the browser (the "Loading codes…" field, no notice yet), then answers it 503 (the notice naming the list, no field, the decline still recorded with the keys of a decide with no code, in order, and a decision of record with no code); 4b answers the RETURN_REASON read 503 (the notice, no field, a send-back of exactly `toStageKey` + `note`, the case back at INTAKE, a `WORKFLOW_SENT_BACK` event with no code). Two more fixture deals (C routed, D decided). |
| **F5** | The litigation section can quote the hub's court-registry record, the borrower profile and the news feed, but the screen named only `sec.source`; with a STALE registry and a profile-stated suit, the stale cases appeared under the borrower profile's path. | `CompanyIntel.tsx`: `HubProvenance` adds a "Record read from" row with the landed record's `recordSource` (on filings and charges too). `LitigationSources` adds "Borrower profile read from" (`profileSource`) and, when news signals are shown, "News signals read from" (the screening section's `newsSource`, the read the backend copies them from). When the section reads the profile because the registry is not READ, the registry's reason is shown beside "Court registry", since the section's notice is then hidden. No raw JSON. Not fixable in this file: when the registry is NOT_STATED and the profile overrides the section, the backend's litigation map keeps no path for the hub panel the registry status came from (`source` is overwritten); the registry reason is shown instead. A `registrySource` key in `CompanyIntelService` would close it. |
| **T3** | §6 said the "no financial period" reason was reached through the proxied no-ratios case; it was not, and the "evaluated on the value the credit inputs carry, although …" branch was never exercised. | `scripts/e2e_ews_data_gap.py`: a third booked deal D (A's P&L and balance sheet, CFO 0.2e9 against a debt service of 0.35e9: DSCR about 0.57, leverage about 1.6). On the shared stack: a fixture check that the old-rule oracle over D's credit inputs is exactly `{DSCR_PRESSURE}` (so the signal-equality checks of §3 compare a non-empty set), both of D's checks EVALUATED, and D in the §3 and §7 loops. In the private case the proxy drops only D's `latestFinancials`, after a fixture check that D's credit inputs hold a period and both ratios. Asserted there: D's NET_LEVERAGE NOT_EVALUATED with exactly "the deal holds no financial period, so the ratio is computed over nothing"; D's DSCR EVALUATED with exactly "evaluated on the value the credit inputs carry, although the deal holds no financial period, …"; both observed values the credit inputs' own; D's signals exactly the old rule's (DSCR_PRESSURE raised, no LEVERAGE_SPIKE); no RATIO_DATA_GAP. §6 above is corrected. The suite goes from 33 to 45 checks when the private case runs. |

**Verified here (statically):** `npx tsc --noEmit -p .` OK; `ui-contract-lint --strict` on the four changed frontend files, 0
violations; `npm run lint:selftest` 194 / 0, `i18n:selftest` 402 / 0, `rtl:selftest` 0 failures, `nomenclature:selftest`
14 / 0, `screens:selftest` 18 / 0; `node --check frontend/e2e/reason_code_ui.mjs` OK; `python3 -m py_compile
scripts/e2e_ews_data_gap.py` OK.

**Not run here (no stack):** `e2e_ews_data_gap` (expect 45 / 0, with the four new D checks of §6b printed after "C with no
ratios …") and `frontend/e2e/reason_code_ui.mjs` (expect 33 / 0, with the §4 checks printed after "the inactive probe
sent directly is refused REASON_CODE_UNKNOWN").
