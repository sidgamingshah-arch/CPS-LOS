# Fast build, week U3, lane c: handoff — external intelligence

Branch `claude/ubi-u3-c-external-intelligence`, cut from `669c599ab6e6dfa735ebf189ab1c3793f887e5bf` (`product/base`).
No other U2 or U3 lane merged; no `product/base` fix commit was named by the integrator, none merged.

Tiers 1 and 2 shipped in full; Tier 3 item 14 (NEWS `lookbackDays`) shipped; item 15 (GST parties in F3's company
value chain) is cut (§7). Everything ships OFF.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. External EWS trigger grammar | helix-common `policy/ExternalEwsTrigger.java` (new); config `service/ExternalIntelligenceRules.java` (new), `RatingSystemMasterValidator.java` (one first statement in `ewsTrigger`) | A closed payload `{enabled, externalDomain NEWS \| LITIGATION, measure, thresholds {amber?, red?}, lookbackDays?, criticality?, nature?, description?, illustrative?}`, key `^EXTERNAL_[A-Z0-9_]{1,51}$`, each requiring the other. Measures `ADVERSE_ITEMS` (NEWS), `PENDING_AS_RESPONDENT` / `PENDING_CASES` (LITIGATION). Bands are strings with an operator and a whole non-negative count (`>=1`). Refused 400 (`EWS_EXTERNAL_DOMAIN_UNSUPPORTED` for an unsupported domain): an unknown key, a severity / score key, `conductMetric` / `codes` beside `externalDomain`, a measure not the domain's, `enabled` not boolean, markup in the description. Config also requires the domain's `EXTERNAL_DATA_DOMAIN` record ACTIVE, COUNTERPARTY-owned and landing through its own connector. Runs at submit, bulk and approval (the `gate()` path). |
| 2. Two disabled seeds | config `seed/ExternalIntelligenceSeeder.java` (new, `@Order(46)`); `config/base-posture/in-force.d/u3-c.json` | `EWS_TRIGGER/EXTERNAL_ADVERSE_NEWS` (NEWS, ADVERSE_ITEMS) and `EWS_TRIGGER/EXTERNAL_LITIGATION` (LITIGATION, PENDING_AS_RESPONDENT), each `enabled:false, illustrative:true`, amber `>=1`, red `>=3`, MEDIUM / LAGGING; validated before `seedIfAbsent`, absent-only. The base-posture file declares nothing (`inForce: []`) with a note. |
| 3. The scan's rule 6 | portfolio `PortfolioUpstreamClient.java` (`externalTriggers`, `externalFacts`), `EwsService.java` (rule 6, `ExternalCheck`, `ScanRun.externalDataChecks`, trail keys) | A strict `EWS_TRIGGER` read; a jurisdiction's record wins over the global one; a disabled record is not read; a record failing the grammar on read is HELD (NOT_EVALUATED `TRIGGER_HELD`). For each ENABLED trigger the hub's `GET /counterparty/api/external-data/facts` is read on the existing `portfolio.counterparty` client. Red → HIGH 0.8, amber → MEDIUM 0.6, source `EXTERNAL_DATA`; the rationale holds counts, band, record id, provider, fetch day and freshness, never provider text. NOT_EVALUATED with its reason: `EWS_TRIGGERS_UNREADABLE`, `TRIGGER_HELD`, `NO_COUNTERPARTY`, `HUB_UNAVAILABLE` (later triggers short-circuit), `HUB_REFUSED` (round 3: a hub 400 / 404, moved off the brief's NOT_STATED; per domain, no short-circuit), `NOT_STATED` (the hub's 200 "nothing has landed"), `SUBJECT_NOT_COUNTERPARTY`, `MEASURE_NOT_STATED`, `RESULT_NOT_STATED`, `RECORD_STALE`. NO_RECORD is a stated 0; a breaching STALE record still raises and says STALE. `externalDataChecks` (NON_EMPTY) on the run; `externalSignals` / `externalNotEvaluated` on the `EWS_SCAN` detail, each only when non-empty. |
| 4. `e2e_external_ews` | `scripts/e2e_external_ews.py` (new) | Cases A–H on the shared stack plus a private portfolio-service (G) behind a hub proxy and a config proxy. |
| 5. `INDUSTRY_OUTLOOK` master | helix-common `policy/IndustryOutlookNotes.java` (new); config `ExternalIntelligenceRules.industryOutlook` + one `case` in `RatingSystemMasterValidator` | `{sector, headline ≤200, text, source, sourceDate (not future), reviewBy? (≥ sourceDate), outlook (ACTIVE `CODE_VALUE/SECTOR_OUTLOOK`), illustrative?, active?}`; the record key is the note code. No markup. Maker-checker by the master engine. Authored only: no record ships. `Masters.tsx` catalogue entry; `check_masters_catalogue.py` `AUTHORED_ONLY`. |
| 6. The industry view quotes the notes | decision `CompanyIntelService.java` (new `UpstreamClient` constructor parameter; `industryOutlook(sec, jur)` after `aiCamGuide`) | `industryOutlook` is READ (global + the jurisdiction's notes, active only, exact sector, newest source date first, each verbatim with `scope`, `reviewOverdue`, `modelDrafted:false`) or NOT_STATED with the reason (config's own message on an outage; "N note(s) held" when every note is held). A record failing the grammar on read is listed under `held` with its problems, never quoted. `CompanyIntel.tsx` Industry tab: one panel per note (key `scope-noteCode`), outlook chip, REVIEW OVERDUE, provenance "AUTHORED NOTE · QUOTED VERBATIM", and a notice per held note (shown even when the section is NOT_STATED). |
| 7. `e2e_industry_outlook` | `scripts/e2e_industry_outlook.py` (new) | Cases A–F on the shared stack (E on a private decision-service behind a config proxy); G with `--private` (scripted provider). |
| 8. Docs | `docs/INTEGRATIONS.md` (one paragraph after `:327`), `docs/FEATURE-COVERAGE.md` (three rows after F4) | |
| 9. Notes as narrative facts | `CompanyIntelService` facts loop, after the AI CAM guide facts | One fact per quoted note: label `Industry note <code> (<source>, <date>)`, headline + text + outlook + "Review overdue." when flagged, source `/config/api/masters/INDUSTRY_OUTLOOK/<code>`. Inside the existing `PromptFence.document` block: no new call site, prompt site, system-prompt edit or AI-BOM change (`sbom/` unchanged). |
| 10. GSTN trading parties | helix-common `FinancialDataConnectors.java` (`Gstn.mapData`), `validate/ConfigValidator.java` (`gstinValid` → `public`) | Optional `data.counterparties` (check-digited GSTIN, legal name, CUSTOMER / SUPPLIER, taxable value ≥ 0, currency, `periodFrom ≤ periodTo` yyyy-MM). Absent (or null) → canon and summary byte-identical. Any invalid entry → the answer is unusable. Canon sorted by relation then GSTIN; summary `counterpartiesListed` and `counterpartyValueBy` (per relation, per currency). |
| 11. `valueChainLeads.sources` | helix-common `OpportunityScoringPolicy.java` | Optional `sources` (non-empty, closed set BORROWER_PROFILE / SCF_PROGRAMME / GSTN, no duplicates) and `gstnMinSharePct` (0 < x ≤ 100, only with GSTN). Absent → today's two sources, byte-identical. |
| 12. GSTN lead candidates | decision `service/GstnValueChain.java` (new); `OpportunityService.java` (Policy, `valueChainNames`, its call sites, one statement after the book loop, the view, `proposeLead`); `Opportunities.tsx` | Read only when `sources` lists GSTN, from origination's `GET /api/external-data/counterparties/{ref}` through `IntelReadClient`. States READ / NOT_STATED (`unreadable` when the read failed) / NO_RECORD / STALE / GSTN_SUBJECT_MISMATCH. A party already a counterparty by GSTIN or by name is never a candidate; the share floor is compared unrounded. Evidence names the record id, provider, fetch day, relation, share and period — never a GSTIN. `proposeLead`: 502 `VALUE_CHAIN_SOURCE_UNAVAILABLE` when the name is in no readable source and a listed source was unreadable. The UI shows one notice per non-READ source. |
| 13. `e2e_gst_value_chain` | `scripts/e2e_gst_value_chain.py` (new) | Cases A–H; G on a private decision-service behind an origination proxy. |
| 14. NEWS `lookbackDays` | in items 1 and 3 | 1–3650, only for `ADVERSE_ITEMS`: counts adverse `data.items[]` dated within the last N days, today included (UTC); an undated adverse item is counted and stated `undatedCounted`. |
| 15. GST parties in F3's company value chain | — | **Cut** (Tier 3). §7. |
| Registration | `scripts/run_regression.py` (three entries after `e2e_rm_opportunities`) | `e2e_external_ews`, `e2e_industry_outlook`, `e2e_gst_value_chain`, in that order. |

## 2. Commits

All on `claude/ubi-u3-c-external-intelligence`, oldest first (this handoff is the last):

- `6f6e7c3` U3 lane c: external EWS trigger grammar, its gate and disabled seeds, the scan's external rule; industry outlook grammar and gate
- `50c275d` U3 lane c: industry outlook notes in the industry view and narrative facts; GST trading parties as a governed value-chain lead source
- `0c3d3bb` U3 lane c: industry outlook notes and lead-source notices on screen; catalogue entries; base-posture note
- `9c94215` U3 lane c: e2e_external_ews — the seeds, the gate, disabled byte-identical, bands, NOT_STATED / NO_RECORD, lookback, hub outage
- `29917bf` U3 lane c: e2e_industry_outlook — none ships, the gate, verbatim scoped quotes, narrative facts, config outage and held records
- `e0daea7` U3 lane c: e2e_gst_value_chain; the three suites registered after e2e_rm_opportunities; INTEGRATIONS and FEATURE-COVERAGE text
- `783a838` U3 lane c: e2e_external_ews — bulk path, score, facts oracle, trail, amber-only, zero adverse, sweep and disposition, and a private stage: no request while off, config outage with triggers off, STALE, subject, one request on a hub outage
- `3dba986` U3 lane c: review fixes — lookback window, unrounded GST share, held notes named, suites tightened
- `e7ea764` U3 lane c: INTEGRATIONS — an enabled external signal counts toward the automated lane's open-signal facts
- `e92b3e7` U3 lane c: e2e_industry_outlook case G — notes fenced for a configured model, citation rule, hostile note withheld
- `e5aa679` U3 lane c: e2e_industry_outlook F — compare reads after case G added its note
- this handoff

No `product/base` fix commit was named by the integrator; none merged.

## 3. Migrations

None, on either line (D1: provenance is the signal's rationale, the run's `externalDataChecks` and the `EWS_SCAN`
detail; a lead keeps its evidence text). Blocks portfolio `V1.480`–`489` and decision `V99.8.480`–`489` (and 480–489
on every other service) are unused and lost.

## 4. Verification

**Build.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`: BUILD SUCCESS (after each step and after the
review fixes; the regression ran on those jars).

**Full regression** (`python3 scripts/run_regression.py`, alone, FRESH `HELIX_DATA_DIR`, `bash scripts/run-all.sh`,
`e2e_base_posture --live` 31 / 0 first, at `e92b3e7`): **259 suites, 20,836 assertions passed, 0 failed, 4,457 s.**
Reference (the cut): 256 / 20,639 / 0. The difference is exactly this lane's three suites (96 + 40 + 61 = 197). No
reference suite changed count; `e2e_channel_intake_safeguards` passed in the run (83 / 0), no rerun needed. A first
full run was lost to a container restart at suite 189 (all green to that point) and was re-run from a fresh stack.

| Suite | Shared stack | Notes |
|---|---|---|
| `e2e_external_ews` | 96 / 0 | private portfolio-service stage G ran (hub + config proxies) |
| `e2e_industry_outlook` | 40 / 0 | private decision-service stage E ran (config proxy); `--private` (scripted provider, case G): 42 / 0 |
| `e2e_gst_value_chain` | 61 / 0 | private decision-service stage G ran (origination proxy) |
| `e2e_base_posture --live` | 31 / 0 | fresh stack, before the regression |

The last commit after the regression (`e5aa679`) changed only `e2e_industry_outlook`'s F comparison so that it holds in
`--private` mode too; that suite was re-run in both modes (40 / 0, 42 / 0). After the mutation proofs every touched
service was rebuilt from clean sources and the three suites re-run green (96 / 0, 40 / 0, 61 / 0).

**Frontend.** `npx tsc --noEmit -p .` clean; `ui-contract-lint --strict` on `Masters.tsx`, `CompanyIntel.tsx`,
`Opportunities.tsx`: 0 violations; every `npm run *:selftest` (case, work, nomenclature, workbench, lint, screens,
session, export, i18n, rtl) exit 0; `vite build` exit 0. Against `npm run dev`: `browser_smoke` 86 / 0,
`ui_contract_sweep` 2,945 assertions, 0 failed (90 routes), `ui_chains` 0 failed (first run).

**Static guards** (all exit 0): `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`,
`check_masters_catalogue`, `airgap_check`, `gen_http_client_inventory --check`, `check_client_content` (0 hits; run
before every push). No commit message names a client.

**Mutation proofs** (one rebuild + restart of the owning service per mutation on the shared stack, the suite run, the
source reverted; every service rebuilt from clean sources at the end). Each mutation failed its own check:

| # | Line reverted / mutated | Check that failed |
|---|---|---|
| M1 | `EwsService.externalChecks`: the `UpstreamUnavailable` catch reads a FRESH NO_RECORD (value 0) instead of `HUB_UNAVAILABLE` | G "the hub down: every enabled trigger NOT_EVALUATED HUB_UNAVAILABLE…" (+2) |
| M2 | `PortfolioUpstreamClient.externalTriggers`: the `enabled` filter removed (both lines) | C "disabled: no EXTERNAL_DATA signal is raised", "…no externalDataChecks key", G "as shipped … NO facts request reaches the hub" (+1) |
| M3 | `EwsService.evaluate`: the `subjectIdentifierLabel` branch disabled | G "a record landed on a request-entered identifier: … SUBJECT_NOT_COUNTERPARTY" |
| M4 | `if (hit == null && !fresh)` disabled | G "STALE and clean … RECORD_STALE, no signal" |
| M5 | `if (hubDown != null)` short-circuit disabled | G "…ONE facts request reached the hub for the scan" (2) |
| M6 | the record's `data` prepended to the rationale | D "…and quotes no provider text (no headline, no publisher)" (+1) |
| M7 | `ExternalEwsTrigger.problems`: the severity / score refusal skipped | B "a severity key … 400 naming severity", "a score key: 400 naming riskScore" |
| M8 | `CompanyIntelService.industryOutlook`: the strict read's failure answers an empty list | E "…NOT_STATED with the upstream's own reason, and quotes nothing" |
| M9 | the jurisdiction scope filter removed | C "three notes quoted…", "the AE-CBUAE note … not quoted under IN-RBI", D "one fact per quoted note" (+) |
| M10 | `!n.active()` dropped | C "three notes quoted…" (IOOFF quoted), "…switched-off note … not quoted", D (+) |
| M11 | `leadSources()` returns GSTN when `sources` is absent | C "no GSTN party is a candidate…", "…no sources / sourcesNotRead key", "…409 LEAD_NOT_IN_VALUE_CHAIN with the pre-U3 text" (+6) |
| M12 | `GstnValueChain`: `!"FRESH".equals(fresh)` disabled | G "a STALE GSTN record: listed STALE with the reason, and yields no candidate" |
| M13 | the GSTIN subject check disabled | F "a record for another GSTIN: GSTN_SUBJECT_MISMATCH…" |
| M14 | `VALUE_CHAIN_SOURCE_UNAVAILABLE` answered 409 instead of 502 | G "a GSTN-only name is 502 VALUE_CHAIN_SOURCE_UNAVAILABLE, never a silent 409" |
| M15 | `Gstn.mapData`: `counterparties: []` put in the canon when absent | B "an answer with no trading parties lands with canon keys exactly {gstin, legalName, status, returns}" |
| M16 | `GstnValueChain`: the `knownGstins` skip disabled | D "…a party already a counterparty by GSTIN (listed under another name) is not a candidate" |
| M17 | `externalTriggers`: an unreadable read returns an empty, readable set | G "EWS_TRIGGER unreadable (every external trigger off): ONE EWS_TRIGGERS_UNREADABLE check…" (+1) |
| M18 | `ExternalIntelligenceRules.industryOutlook`: the stated outlook passed as the allowed list | B "an outlook outside SECTOR_OUTLOOK: 400 naming outlook", "the bulk path refuses a malformed note the same way" |

"(+n)" = further checks of the same behaviour. The runner restored a service only at the end, so a run sometimes also
showed the PREVIOUS mutant of another service still deployed (M7 shows M17's two checks; M8–M16 show M18's two; M15
shows M16's) — each named check above is the mutation's own and fails only under it. Raw results:
`mutations.json` in the session scratchpad (not committed).

**Did not run / not proved.**
- `ExternalIntelligenceRules.domainProblem` (the trigger's `EXTERNAL_DATA_DOMAIN` record must be ACTIVE,
  COUNTERPARTY-owned and land through its own connector) has no case and no mutation proof: reaching it needs the seeded
  NEWS / LITIGATION domain record retired or re-pointed on the shared stack, which other suites read (R7).
- `GstnValueChain`'s "counterparty states no GSTIN" branch is untested (every fixture states one).
- `rtl_ltr_parity` was not run (not required for this lane; the brief names only the three browser suites).
- `e2e_postgres_profile` was not run (no migration; the lane adds no lock or schema).

## 5. Independent review

A Workflow (`wf_65f06bfb-176`) ran three reviewers who did not write the code — a backend lens, a frontend lens and a
test-honesty lens ("does every new assertion fail when the behaviour it names is broken?") — each followed by an
adversarial verifier that tried to refute every finding.

| # | Finding | Verdict | Fix |
|---|---|---|---|
| R1 | Held `INDUSTRY_OUTLOOK` notices were hidden when the section was NOT_STATED, and the reason said no note was held (`CompanyIntel.tsx`) | CONFIRMED | The held notices render after the section whatever its status; the reason appends "N note(s) held, not quoted (see held)". |
| R2 | Every non-READ GSTN state was titled "not read" (`Opportunities.tsx`) | CONFIRMED (nit) | Title: "`<source>` could not be read for `<ref>`" only when `unreadable`, else "`<source>` gives no lead for `<ref>`", with the state label. |
| R3 | React key `noteCode` alone; a global and a jurisdiction note may share a code | CONFIRMED (nit) | Key `${scope}-${noteCode}` for notes and held notices. |
| R4 | The "excluded by GSTIN" check was also satisfied by the name rule | CONFIRMED | The party is listed under another spelling (`Known Trading Alias`), so only the GSTIN can exclude it (M16 now fails it). |
| R5 | `proposeLead` passes an empty known-GSTIN set, so a direct POST of an already-known GST party is accepted | CONFIRMED (nit) | Kept as the brief specifies (item 12 d: "unchanged in kind" — the pre-existing name rule is list-only too). Q-c7. |
| R6 | RECORD_STALE and SUBJECT_NOT_COUNTERPARTY not exercised | REFUTED | Already covered by `e2e_external_ews` G (stale / subject proxy modes). |
| R7 | `ExternalIntelligenceRules.domainProblem` unreachable by the suite | CONFIRMED | Not fixed: reaching it needs the seeded NEWS / LITIGATION `EXTERNAL_DATA_DOMAIN` record retired or re-pointed on the shared stack, which other suites read. Recorded as not proved (§4); the rule is defensive. |
| R8 | GstnValueChain's STALE / NO_RECORD branches not exercised | CONFIRMED | NO_RECORD: a counterparty fetched while the stub answers NO_RECORD (F). STALE: `e2e_gst_value_chain` G (origination proxy). The "counterparty states no GSTIN" half stays untested (every fixture states one). |
| R9 | The private outage stages are skipped with only a NOTE unless the gateway is exactly `http://localhost:8080` and the jar exists | CONFIRMED | Kept: the private boots pin the shared stack's fixed ports, so they cannot run against another gateway. The NOTE is printed; in every run reported here they RAN (no NOTE in any log). |
| R10 | The "nothing on the decision trail" check in `e2e_industry_outlook` watched a subject nothing writes | CONFIRMED | Removed; F now compares a deal's figures of record (rating, pricing, capital, status, decisions, covenants, credit-proposal versions, limits) around every note, read and narrative. |
| R11 | `TRIGGER_HELD` never planted | PLAUSIBLE | Planted: the config proxy rewrites a stored record's amber band to a bare number; G asserts TRIGGER_HELD naming `thresholds` and the other trigger still evaluated. |
| R12 | The `IOSELF` note was left PENDING in the shared store | CONFIRMED | A different person rejects it in B. |
| R13 | The bad-note-code check matched any refusal | CONFIRMED | Asserts the rule's own text "the record key is the note code". |
| R14 | An outage of the strict `EWS_TRIGGER` read adds `EWS_TRIGGERS_UNREADABLE` even with every trigger disabled | PLAUSIBLE (nit) | Kept: it is the brief's D11 / M17 fail-closed choice; the stale code comment ("nothing is read") was corrected. §6. |
| R15 | `"counterparties": null` made the whole GSTN answer unusable | CONFIRMED (nit) | A null key is treated as absent (byte-identical to the cut); any other non-list is still unusable. |
| R16 | The lookback window was N+1 calendar days | PLAUSIBLE (nit) | `from = today − (N − 1)`: the last N days, today included (`lookbackDays 1` = today only). |
| R17 | The GST share was rounded before the floor comparison (9.996 % passed 10 %) | CONFIRMED (nit) | Compared at scale 10, rounded to 2 only for the evidence text. |
| R18 | Notes match the sector case-sensitively; other industry sections ignore case | CONFIRMED (nit) | Kept per D9 (exact, code-shaped). Q-c2. |

Every affected suite was re-run after the fixes (§4).

**Co-edited hunks, with their anchor text** (verbatim at the cut):

- `RatingSystemMasterValidator.java` `:58` `case "EWS_TRIGGER" -> ewsTrigger(recordKey, p);` — the `INDUSTRY_OUTLOOK`
  case after it, before `default -> { }`; `:182` `private void ewsTrigger(String key, Map<String, Object> p) {` — one
  first statement (`ExternalIntelligenceRules.check(key, p, masters);`), before `String metric = text(p.get("conductMetric"));`.
- `EwsService.java`: rule 6 after rule 5, before `// Optional advisory LLM narrative: when a bank has configured an
  external model, it redrafts each`; the detail keys before `// ATTRIBUTION: two-branch. Which signals fire, their
  type, severity, score and proposed`; the return (`:229`); `public record ScanRun(String applicationReference, String
  counterpartyRef, List<EwsSignal> signals,` gains the fifth component; the new methods after `:301`, before `/** The
  core-banking account-conduct feed (roadmap D2); absent in a slice without it (no conduct rule runs). */`.
- `PortfolioUpstreamClient.java`: two methods after `ewsTriggers()` (`:459`).
- `CompanyIntelService.java`: fields after `private final TransactionTemplate tx;`; the constructor's parameter list
  (`LlmClient llm, AiGovernanceClient governance, AuditService audit, ObjectMapper json,`) and body after
  `this.tx = new TransactionTemplate(txm);`; `out.put("industryOutlook", industryOutlook(sec, jur));` between
  `out.put("aiCamGuide", aiCamGuide(sec, actor));` and `out.put("aiCamPeers", …`; the helper before `private
  Map<String, Object> aiCamGuide(String sector, String actor) {`; the note facts after the guide facts loop (`:1025`).
  `:645` (U2 lane b) and `:477` (item 15, cut) untouched.
- `OpportunityService.java`: Policy (`:113-117`, beside `approverRole()`); `valueChainNames` signature and body
  (`:683`); its call sites (`:745`, `:790`); the view (`:765-767`); `proposeLead`'s 502 and 409 text (`:798-802`); and
  one statement after lane b's book loop, quoted with its neighbours:
  ```java
          for (JsonNode c : cps.body()) {
              String k = MemoryText.nameKey(MemoryText.text(c, "legalName"));
              if (k != null) known.add(k);
              if (DecisionMemoryScope.same(target, MemoryText.text(c, "rmId")) && "ACTIVE".equals(MemoryText.text(c, "lifecycleStatus"))) book.add(c);
          }
          Set<String> knownGstins = GstnValueChain.knownGstins(cps.body());
          List<String> refs = book.stream().map(c -> MemoryText.text(c, "reference")).toList();
  ```
  `reader`, `targetRm`, the loop itself and `decideLead` untouched.
- `OpportunityScoringPolicy.java`: the doc comment (`:24`), two constants before `/** The positive factors, in display
  order. */`, and the checks appended before `return errors;` (`:135`).
- `FinancialDataConnectors.java`: after `canon.put("returns", returns);` (`:121`), after the status warning `if
  (!"ACTIVE".equals(status)) warnings.add(…)` (`:142`), and the helper before `// ---- Account Aggregator statement`.
- `ConfigValidator.java` (helix-common `validate/`) `:230`: `static boolean gstinValid(String gstin) {` → `public static`.
- `docs/INTEGRATIONS.md`: one paragraph after `:327` (`… /counterparties/{id}/history`; orig…).
- `Masters.tsx`: after `{ key: "INDUSTRY_BENCHMARK", label: "Industry benchmarks", family: "Rating & Scoring models" },`
  (`:93`), and the EWS_TRIGGER entry's `note` (`:109`).
- `CompanyIntel.tsx`: between the AI CAM guide `</Section>` (`:242`) and `<Section title="AI CAM peer figures from signed
  memos" sec={d.aiCamPeers} />`; the docstring's Industry line.
- `Opportunities.tsx`: after the `<Notice kind={d.enabled ? "info" : "warn"} …>{d.statement}</Notice>` line (`:157`).
- `check_masters_catalogue.py`: one `AUTHORED_ONLY` entry (`:35-39`).
- `run_regression.py`: three entries after `("e2e_rm_opportunities", …` (`:276`), before `("e2e_eligibility", …`.

## 6. Decisions taken, and changed outputs

The brief's D1–D15 were followed as written. In addition:

- **DL1. The leads view's source shape.** The brief sketches `sources: [{source, state, reason?, recordId?}]`. The
  view carries `sources` = the policy's stated source names (only when the policy states them) and `sourcesNotRead` =
  one `{sourceCounterpartyRef, source, state, reason, recordId, unreadable?}` per counterparty whose GSTN source did
  not READ. A per-counterparty list was needed because a source's state is per counterparty, and a READ source needs
  no row. Shipped answer byte-identical (neither key without `sources`). Q-c8.
- **DL2. The GSTN_SUBJECT_MISMATCH fixture** is landed by a stub-side `gstin` override in the suite's in-process
  `sample` wrapper (the provider answers with another check-digit-valid GSTIN than the one asked on), not by the
  fetch's request override, so the counterparty's own GSTIN is the one asked on and the suite needs no re-fetch.
- **DL3. `lookbackDays` window**: the last N days, today included (R16).
- **DL4. The GST share floor** is compared unrounded (R17).
- **DL5. `"counterparties": null`** is absent (R15).
- **DL6. A held note is named in the NOT_STATED reason** (R1); the base text is unchanged.

**Changed outputs that are not byte-identical as shipped** (D11):
1. Every industry view gains an `industryOutlook` section (NOT_STATED with the reason when no note is in force).
2. A scan whose strict `EWS_TRIGGER` read fails (a config outage) states one `EWS_TRIGGERS_UNREADABLE` check under
   `externalDataChecks` and the trail key `externalNotEvaluated`, even with every external trigger disabled. With
   config reachable and no trigger enabled, the scan, its signals and its trail event are byte-identical (G asserts
   zero hub requests and no new key).

Everything else is byte-identical as shipped: the leads view without `sources`, the GSTN canon without
`counterparties`, the narrative's facts and prompt with no note in force.

## 7. What was cut, and what must follow

- **Item 15 — GST parties in F3's company value chain** (Tier 3, cut). Nothing changed in
  `CompanyIntelService.valueChain` (`:477` at the cut) or `CompanyIntel.tsx`'s Company tab. To follow: a `gstn`
  subsection of `valueChain` READ from the same origination read (`GET /origination/api/external-data/counterparties/{ref}`,
  the GSTN entry, reusing `GstnValueChain`'s state rules), listing party name, relation, share within currency, period
  and record provenance — no GSTIN at all (D12, Q-c3) — else NOT_STATED with the reason; never a narrative fact in U3.
  Assertions: READ with parties for a FRESH own-GSTIN record; NOT_STATED / STALE / GSTN_SUBJECT_MISMATCH otherwise; no
  GSTIN anywhere in the view; the narrative's facts byte-identical.
- **Types the seeder writes:** `EWS_TRIGGER` only (two records, `EXTERNAL_ADVERSE_NEWS`, `EXTERNAL_LITIGATION`,
  absent-only). `INDUSTRY_OUTLOOK` ships no record. `OPPORTUNITY_SCORING` is not re-seeded.

## 8. Open questions for the owner

The brief's Q-c1 – Q-c6 stand with their defaults (external signal capped at HIGH; exact code-shaped sector; no
GSTIN shown and nothing new declared; the credit proposal's `SECTOR_OUTLOOK` section untouched; no litigation-amount
measure; an enabled external signal counts toward the automated lane's `ews.openSignals` / `noOpenEws`). Added:

- **Q-c7.** Should `proposeLead` also refuse a GST party already held by a counterparty by GSTIN (today only the list
  hides it; a direct POST of that name is accepted, as for a known name before this lane)? Default: unchanged in kind.
- **Q-c8.** Is the `sources` / `sourcesNotRead` shape (DL1) acceptable, or should it be the brief's single
  `sources: [{source, state, …}]` list? Default: DL1.

## 9. Proposed text for the integrator

**CLAUDE.md**, one bullet after the bullet beginning "**Company intelligence quotes owners and says NOT_STATED**":

> - **External intelligence is read, never a figure** (U3 lane c). An `EWS_TRIGGER` naming `externalDomain` (NEWS / LITIGATION; key `EXTERNAL_*`, closed payload, helix-common `ExternalEwsTrigger`) is evaluated by the EWS scan on the hub's landed record (`GET /counterparty/api/external-data/facts`) only while enabled: red HIGH, amber MEDIUM, never SEVERE; no landed record, an outage, a request-entered identifier or a clean STALE record is NOT_EVALUATED with its reason, never a pass; the rationale carries no provider text; a prior external signal is carried forward untouched, named under `externalCarriedForward`, while the hub is unreachable or refuses the read, the EWS_TRIGGER list cannot be read, or the trigger is held — only a read the hub answered replaces it; an enabled one is an ordinary EWS signal to every reader, the automated lane's `ews.openSignals` included. `INDUSTRY_OUTLOOK` notes (maker-checker, `IndustryOutlookNotes`, authored only) are quoted verbatim in F3's industry view and as fenced narrative facts, NOT_STATED when none. `OPPORTUNITY_SCORING.valueChainLeads.sources` may list `GSTN`: parties from a FRESH GSTN record of the counterparty's own GSTIN become lead candidates, no GSTIN stored. All shipped OFF; nothing moves a rating, price, exposure or status (`e2e_external_ews`, `e2e_industry_outlook`, `e2e_gst_value_chain`).

**`docs/DEPLOYMENT-HA-DR.md`:** no row. The lane adds no lock, sweep or in-JVM state; the existing `value-chain-lead`
key is unchanged.

**`requireGlobal`:** none (`INDUSTRY_OUTLOOK` and the external triggers may be scoped by jurisdiction).

**`PromptNormaliser.PREFIXES`:** none (no new reference generator reaches a prompt).

## 10. Round 2 — integration review

The integrator's round-2 review of `6f31585` had 24 findings, after merging duplicates. Three were refuted. Every confirmed
finding is fixed on this branch. The commits below follow the brief's rule of one commit per finding or tight group.

`origin/product/base` (`3c0195e4`) was merged in as `b900092` before the final regression. That merge commit carries
no `Co-Authored-By` trailer, because git wrote it with its default message. It was not rewritten: the branch is
pushed, and history is never force-pushed. `tradingParties` still reads an absent `counterparties` list as absent
(null), so a wire-mapped GSTN record with no party list reads NOT_STATED, not "no parties". GST case C2 asserts this
(`cp_plain`).

### 10.1 Product changes

| Finding | Commit | Change |
|---|---|---|
| **u3c-ews-1** (high / medium) | `5a78ce1` | `EwsService.scanRun` reads the exposure's prior signals first and defers the delete until after rule 6. Prior `EXTERNAL_DATA` rows are carried forward across an outage, but never across a superseding record. The carried rows are: all of them when the trigger list is unreadable (`EWS_TRIGGERS_UNREADABLE`); otherwise those whose trigger's check is `HUB_UNAVAILABLE` or `TRIGGER_HELD`. Carried rows are left untouched (id, status, disposition, rationale) and are not added to the run's `signals`. The run and the `EWS_SCAN` detail name them under `externalCarriedForward: [{trigger, signalId, reason}]`, a key that is present only when non-empty, so as-shipped output is byte-identical. `SUBJECT_NOT_COUNTERPARTY` and `RECORD_STALE` drop the prior row as before. |
| **u3c-ews-5** | `5a78ce1` | Each `externalNotEvaluated` entry, and each `ratiosNotEvaluated` entry (U1e's, for the same F7 reason), is a `LinkedHashMap` (trigger / rule, state, reason), never a `Map.of`. |
| **c-vc-1** | `767b562` | Only when the policy states `sources`, an unreadable `BORROWER_PROFILE` or SCF programme list becomes a `sourcesNotRead` row: `state NOT_STATED`, the upstream's reason, and `unreadable` unless the read was a 404. All failed programme views of one counterparty become ONE `SCF_PROGRAMME` row naming the scfRefs. `proposeLead`'s existing loop then answers 502 `VALUE_CHAIN_SOURCE_UNAVAILABLE` for a name found in no readable source. With `sources` absent the view and the 409 are byte-identical (no key). |
| **c-vc-4, c-vc-5** | `76ab0d5` | `GstnValueChain` aggregates before comparing. The key is (relation, currency, upper-cased GSTIN), and each aggregate keeps the summed value, min `periodFrom`, max `periodTo` and the first legal name. The share is per aggregate, compared with the floor by exact cross-multiplication (`v × 100 ≥ total × floor`), and rounded (scale 2, HALF_UP) only for the evidence text, which states the period span. A zero relation total with no floor keeps the party, with the evidence "share not stated (the listed … taxable value is 0)". |
| **u3c-ews-3** | `63daf9f` | `ExternalIntelligenceSeeder` asks `masters.delivered(...)` first and returns at debug level, so it validates only a record it is about to insert (the LanguageSeeder pattern). A bank that retired or re-pointed a domain no longer gets a misleading boot ERROR. Per the review, no e2e was added. |

### 10.2 Suite changes

| Finding | Commit | Case added |
|---|---|---|
| u3c-ews-1 (proof) | `1d0d508` | `e2e_external_ews` G, private. The case raises an OPEN HIGH `EXTERNAL_ADVERSE_NEWS` row, then scans three times: hub down, config down (every external row carried) and the news trigger held (`TRIGGER_HELD`). After each scan the row is still there with the same id, OPEN and HIGH. It is absent from the run's `signals`, and the run and the `EWS_SCAN` trail name it under `externalCarriedForward`. A `SUBJECT_NOT_COUNTERPARTY` scan then drops it. |
| u3c-ews-6 / suite-3 | `1d0d508` | DPD-45 fixtures `ref_d`, on the shared stack and in the private stack. `internal_oracle()` re-derives the cut's DPD, leverage, DSCR and grade rules independently. Its inputs are the exposure's DPD, origination's `credit-inputs`, and `EWS_TRIGGER` read last record per key, with the 4.0 / 1.1 / 30 / 90 fallbacks used while config is down. The oracle must be non-empty (DAYS_PAST_DUE HIGH). It is compared in C and D and in the private config-down and hub-down runs. *Corrected in round 3 (N1): at `1d0d508` the oracle stated only (type, severity); since `9bda0a7` it states and compares all six fields (type, severity, source, score, rationale, proposedAction).* |
| u3c-ews-2 / suite-2 | `1d0d508` | Private `HubProxy` modes. `nofresh` with NEWS breaching gives one HIGH signal with NOT_STATED in its rationale; `nofresh` with LIT clean is `RECORD_STALE`. `nomeasure` gives `MEASURE_NOT_STATED` with no value. `noresult` gives `RESULT_NOT_STATED`. `oracle()` refuses a missing measure; NO_RECORD reads as 0. |
| u3c-suite-1 | `1d0d508` | E: a litigation NO_RECORD (summary `{cases: 0, pending: 0}`) is EVALUATED at 0, with no band and no signal. |
| u3c-ews-7 | `1d0d508` | F2: copies of a run-unique external trigger. A disabled IN-RBI copy listed before the enabled global record wins (no check, no signal). An enabled AE-CBUAE copy with a stricter band is not read for an IN-RBI deal. All copies are switched off in `finally`. |
| u3c-ews-8 | `1d0d508` | `booked()` runs the ECL. `state()` carries the latest ECL row (stage, amount, PD, LGD; timestamps dropped). *Corrected in round 3 (N2): at `1d0d508` H compared only the stored ECL row, which no scan can rewrite; since `9bda0a7` H re-runs the ECL with an OPEN HIGH external signal held and compares the new row's figures with the pre-case row's.* |
| u3c-suite-12 | `1d0d508` | D: four pending suits under thresholds `{amber: '>=1'}` read value ≥ 3 and severities `['MEDIUM']`. |
| u3c-suite-13 | `1d0d508`, `ea4b966` | The EWS gate refuses `'3'`, `'>=-1'`, `'>=1234567890'` and a 1001-character description. The outlook gate refuses text over 4000 characters, a source over 300, markup in the headline or source, and `reviewBy: 'soon'`. Each refusal is 400 naming the field, with nothing stored. |
| u3c-suite-14 | `1d0d508` | F: lookback edges, items dated today−(N−1) and today−N for N = 30, 2 and 1 (counts 3 / 2 / 1). |
| c-io-1 / suite-4 | `ea4b966` | A, before any note: the deal is booked and a credit proposal generated. The industry view's key set is the cut's set plus `industryOutlook`. `bookConcentration` and `ews` equal the portfolio re-reads. No outlook fact appears, and under `--private` the prompt holds no `Industry note` fence. D: `facts[:len(facts0)] == facts0`, and the note facts are exactly the appended tail. *Round 3 (c-io-1) adds the comparison of `facts0` with an oracle of the cut's `facts()`, and a re-draft with every note off.* |
| u3c-suite-5 | `ea4b966` | C: a note on another sector is governed. It is not among SECTOR's notes or D's fact sources, and that sector's own view quotes only it. |
| c-io-2 / suite-6 | `ea4b966` | The `_knowledge_harness` provider gains a `cite_label:<text>` shape, which cites the passage whose fence label holds the text. G asserts `DRAFTED` and a sentence citing the note's own fact. The wrong-figure and hostile cases are kept. |
| c-io-3 / suite-15 | `ea4b966` | E (private): a narrative with `includeIndustry=true` holds the governed notes' facts and never the held note's. F: `fig0` is taken in A from a real proposal (versions non-empty). *Corrected in round 3 (N5): at `ea4b966` F compared only `figures_of_record` (version and sign-off), never the proposal's text; since `1035b44` the proposal is FULL_CAM, its markdown renders the industry outlook section, and F compares every version's markdown, html and sections.* |
| u3c-suite-7 | `e0019d7` | A USD customer is the sole USD party, so it is 100 % within its currency and a candidate. The INR shares are unchanged. *Corrected in round 3 (N3): at `e0019d7` only an INR-only summary was read; since `5b45db0` cp_u's landed `counterpartyValueBy` is asserted to hold CUSTOMER in INR and USD.* |
| c-vc-2 / suite-9 | `e0019d7` | A deal of cp_a has its `figures_of_record` compared. The count of counterparties with the run suffix is unchanged after the RM head's approval and at H. No party name becomes a counterparty. Every counterparty record and profile is compared in full (`canon`). |
| c-vc-4 / c-vc-5 / suite-8 | `e0019d7` | A supplier in two half-year rows clears the floor only when the rows are aggregated. Its evidence names 2025-04 – 2026-03. A customer sits at exactly 20 % (a candidate). One sits a minor unit under the floor and is not a candidate. The "50 %" label now reads 40 %. *Corrected in round 3 (N4): at `e0019d7` the total was 1e9, which a scale-10 division still resolves, so the round-1 comparison would pass; since `5b45db0` the total is 1e11.* |
| c-vc-1 (proof) | `e0019d7` | G, private: the policy lists `[BORROWER_PROFILE, SCF_PROGRAMME]` and cp_a has a programme with a spoke. The proxy returns 503 first for `/api/scf/programs`, then for the programme view. Each time the response has an `SCF_PROGRAMME` row with `unreadable: true` and the fault text, and the spoke is 502 `VALUE_CHAIN_SOURCE_UNAVAILABLE`. With no sources stated there is no `sourcesNotRead` key and the 409 is unchanged. |
| c-vc-3 / suite-10 | `e0019d7` | `rm.head` proposes c2 and its own approval is 403 naming the proposer. A second seeded RM_HEAD approves it. The RM's check is relabelled "an RM (no value-chain-lead-approve) cannot approve (403)". |
| c-vc-6 / suite-16 | `e0019d7` | Every invalid-entry plant asserts the hub call log's `INVALID_RESPONSE` and a message naming the planted field. New plants: a 14-character GSTIN, a GSTIN with `#`, a blank legalName and no taxableValue. |
| u3c-suite-11 | `e0019d7` | The test provider's retirement is asserted (its ACTIVE record states approved false). |
| u3c-suite-18 | `ea4b966` | `run_regression.py`'s descriptions of the three suites list every case they run, with the private ones marked. |

The new private industry cases (E, G) run in the regression whenever the jars are built, through the new entry
`e2e_industry_outlook_private`. It is a `runpy` wrapper that passes `--private`, because `run_regression` launches a
suite with no arguments. The EWS and GST private stages already run that way. The regression list now holds 264 suites, counting those the base merge brought in.

### 10.3 Refuted, and owner questions

- **u3c-ews-4, u3c-suite-17, u3c-suite-19:** no change, for the integrator's reasons. A band is authored by a maker and
  approved by a different checker. The private stages run whenever the jars are built. The trail's external entries
  are fixed-field maps.
- **Q-c8:** accepted as built; c-vc-1 extends it.
- **Q-c7, follow-up:** `proposeLead` does not refuse a GST party that a counterparty already holds by GSTIN. The list
  hides such a party, but a direct POST of its name is accepted, as for a known name before this lane. This is kept as
  the brief's item 12 d states it ("unchanged in kind"), and the owner may still answer it.

### 10.4 Mutation proofs

Each mutation makes the product wrong, runs the named suite against a rebuilt service, records the checks that fail,
and then restores the file (`git checkout --`) and the service. The runner is the scratch script `mutations2.py`, and
its output is reproduced here.

| Id | Mutation | Suite | Result | First failing check |
|---|---|---|---|---|
| R1 | u3c-ews-1: the unconditional delete restored (no carry-forward) | `e2e_external_ews` | 145 / 3 | the hub down: the prior EXTERNAL_ADVERSE_NEWS row is carried forward untouched (same id, OPEN, HIGH) |
| R2 | u3c-ews-6: rule 6 clears the internal signals when an external trigger is read | `e2e_external_ews` | 142 / 6 | the DPD-45 deal (enabled, nothing landed): its internal signals are unchanged and equal the oracle |
| R3 | u3c-ews-2: an unstated freshness read as fresh (only STALE is stale) | `e2e_external_ews` | 147 / 1 | a record stating no freshness and clean: NOT_EVALUATED RECORD_STALE (an unstated freshness is not FRESH) |
| R4 | u3c-ews-2: a missing measure read as 0 | `e2e_external_ews` | 146 / 2 | a FOUND record whose summary states no count: both NOT_EVALUATED MEASURE_NOT_STATED, no signal (never 0) |
| R5 | suite-1: NO_RECORD read through its summary | `e2e_external_ews` | 146 / 2 | a litigation NO_RECORD: EVALUATED at 0 (a stated zero, not its summary), no band, no signal |
| R6 | suite-12: an absent red band inherits the seed's >=3 | `e2e_external_ews` | 147 / 1 | ...and four suits (past what the seeded red band would call red) still raise MEDIUM amber: no red is inherited from the seed |
| R8 | suite-14: the window starts N days back (today-N counted) | `e2e_external_ews` | 146 / 2 | lookbackDays 30 over items dated today, yesterday, today-29 and today-30: 3 counted (the window is today and the 29 day(s) before it; today-30 is outside) |
| R9 | u3c-ews-7: the jurisdiction-wins guard dropped | `e2e_external_ews` | 147 / 1 | the deal's own jurisdiction's copy wins over the global record: switched off there, the trigger is not read for the IN-RBI deal (no check, no signal) |
| R10 | u3c-ews-7: another jurisdiction's record read | `e2e_external_ews` | 147 / 1 | another jurisdiction's copy (AE-CBUAE, amber >=10) is not read for an IN-RBI deal: the global bands apply |
| R7 | suite-13: the band's operator optional | `e2e_external_ews` | 147 / 1 | a band with no operator ('3'): 400 naming amber |
| G1 | c-vc-1: an unreadable programme list / view not stated | `e2e_gst_value_chain` | 100 / 3 | the supply-chain programmes unreadable (sources stated): an SCF_PROGRAMME row, NOT_STATED, unreadable, with the upstream's reason; the view still 200 |
| G2 | suite-7: totals per relation only (currencies added) | `e2e_gst_value_chain` | 99 / 4 | a party at exactly 20 % of its relation's listed value is a candidate; one a minor unit under is not |
| G3 | c-vc-5: the floor compared strictly (> floor) | `e2e_gst_value_chain` | 101 / 2 | a party at exactly 20 % of its relation's listed value is a candidate; one a minor unit under is not |
| G4 | c-vc-5: the floor compared on the share rounded to two places | `e2e_gst_value_chain` | 102 / 1 | a party at exactly 20 % of its relation's listed value is a candidate; one a minor unit under is not |
| G5 | c-vc-4: each period row compared on its own | `e2e_gst_value_chain` | 102 / 1 | a party listed in two period rows is one party: 200 of 800 (25 %) over both periods, though each row is 12.5 % |
| G7 | c-vc-3: the proposer may decide their own lead | `e2e_gst_value_chain` | 101 / 2 | ...that head, an approver, cannot approve their own proposal: 403 naming the proposer |
| I1 | c-io-1: a fact added for a NOT_STATED outlook | `e2e_industry_outlook` | 52 / 2 | the narrative before any note: no fact cites INDUSTRY_OUTLOOK (NOT_STATED adds nothing) |
| I2 | suite-5: the sector clause dropped | `e2e_industry_outlook` | 47 / 7 | three notes quoted, newest source date first (new, IN-RBI, old) |
| I3 | c-io-3: a held note made a fact of the narrative | `e2e_industry_outlook` | 53 / 1 | ...and the held note is no fact of the narrative; the quoted ones are |
| I4 | c-io-1: a key added to the industry view | `e2e_industry_outlook` | 53 / 1 | the view's key set is the cut's plus industryOutlook, nothing else |
| I5 | c-io-2: a citation names the fact before the one cited | `e2e_industry_outlook_private` | 56 / 1 | a draft citing the note's own fact is DRAFTED, its citation naming that note's fact |
| G6 | c-vc-6: a blank legal name accepted | `e2e_gst_value_chain` | 103 / 0 | — (survived; see below) |
| G6b | c-vc-6: a blank legal name accepted (in the hub) | `e2e_gst_value_chain` | 102 / 1 | ...the hub's call log records INVALID_RESPONSE naming the field (legalName) |

The "Result" column is the named suite's count with the mutant in place (passed / failed). R5 applies two edits at
once: the NO_RECORD branch is read through its summary both in the measure read and in the result switch (`R5b`).

**G6 survived, and the survival was a targeting error, not a gap in the suite.** The `legalName` rule lives in the
shared library (`FinancialDataConnectors`), and two services run it. The hub (counterparty-service) runs it first and
writes the `INVALID_RESPONSE` call-log row that the suite asserts; origination runs it again when it lands the record.
G6 was rebuilt into origination only, so the hub still refused the blank name and the suite stayed green. G6b plants
the same edit in the hub's build and fails the suite on that call-log check.

After the run, every service that held a mutant was rebuilt from clean sources (`clean`, because one mutant was in
helix-common) and restarted, and the ten suites below were re-run. The final regression then ran on a fresh
`clean package`.


### 10.5 Verification

**Build.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`: BUILD SUCCESS. It ran on the merged tip, and
again after the mutation proofs, so that no mutant jar survives.

**Suites the review named**, re-run on the restored stack after the mutation proofs:

| Suite | Passed / failed |
|---|---|
| `e2e_external_ews` | 148 / 0 (its private stage G ran) |
| `e2e_industry_outlook` | 54 / 0 (its private stage E ran) |
| `e2e_industry_outlook_private` | 57 / 0 (scripted provider, case G) |
| `e2e_gst_value_chain` | 103 / 0 (its private stage G ran) |
| `e2e_ews_data_gap` | 45 / 0 |
| `e2e_account_conduct` | 31 / 0 |
| `e2e_company_intelligence` | 49 / 0 |
| `e2e_rm_opportunities` | 47 / 0 |
| `e2e_auto_decisioning` | 77 / 0 |
| `e2e_auto_decision_approve` | 253 / 0 |
| `check_masters_catalogue.py` | OK (95 seeded types, 3 authored-only, 2 excluded, 108 catalogue entries) |

**Full regression** (`python3 scripts/run_regression.py`, run alone on a fresh `HELIX_DATA_DIR` with
`bash scripts/run-all.sh`, after `e2e_base_posture --live` 31 / 0, at `ea4b966`): **264 suites, 21,335 assertions
passed, 0 failed, 5,505 s, Overall PASS**. The report is in `regression-reports/20261225T065240.md` / `.json`. Every
suite ran with the same counts as the re-runs above.

**Nothing needs an approval nobody can give.** The branch is pushed and is not merged anywhere; the merge into
product/base is the integrator's.


## 11. Round 3 — integration review

The integrator's round-3 review verified round 2 at `e53cc8b` and accepted 18 of its 24 confirmed findings as they
stand. It raised one product gap (N6), one suite case that could not detect its defect (N4), and five places where a
case proved less than the handoff said (N1, N2, N3, N5) or less than the brief asked (c-io-1). Each is fixed below,
and none needed a migration. The 10.2 rows for these items are corrected in place, each marked *Corrected in round
3*, and so are the `run_regression.py` descriptions of the four suites.

**The merge.** `origin/product/base` at `d94c71d7` (U3 lane d) was merged as `8322ebb`; it had no conflict. It brought:
- the Account Aggregator consent flow;
- `scripts/e2e_aa_consent.py`, registered in `run_regression.py`;
- counterparty migrations V109.490 / V109.491 and origination V106.490, each with its PostgreSQL twin;
- lane d's handoff and its regression report `20261225T093652`.

The merged list holds 265 suites with no duplicate name. This merge commit carries the `Co-Authored-By` trailer.

### 11.1 Changes

| Item | Commit | Change and proof |
|---|---|---|
| **N6** (product) | `cb3b035` | **The gap.** A hub 400 or 404 was read as NOT_STATED, so a scan deleted an OPEN external signal. The hub answers 400 when its NEWS / LITIGATION `EXTERNAL_DATA_DOMAIN` record is not served (retired, scoped, or skipped on read) and 404 when it does not hold the counterparty. **The fix.** `PortfolioUpstreamClient.externalFacts` now answers either one as `{state: REFUSED, reason}`. `EwsService.evaluate` maps that to NOT_EVALUATED `HUB_REFUSED` for that domain only; unlike an outage, the later triggers are still read. `carriedForward` carries `HUB_REFUSED` beside `HUB_UNAVAILABLE` and `TRIGGER_HELD`. Only a read the hub answered (a 200) replaces a prior row, whether it states a record or "nothing has landed". The hub's own 400 / 404 answers are unchanged, because risk's BUREAU inputs read them too. The invariant is now stated in INTEGRATIONS, in §1 item 3 and in the §9 CLAUDE.md bullet. **A defect found on the way.** The first run threw a 500 from `carriedForward`: `Set.of(...).contains(null)` throws, and an EVALUATED check has no reason code. The guard is in the same commit. **Proof** (`9bda0a7`, private stage G, after the held scan): two `HubProxy` modes, and `Proxy.fault` now receives the full request path. `refused` answers the NEWS facts read 400 in the hub's own message shape. NEWS is then `HUB_REFUSED`, quoting the message. LITIGATION is still EVALUATED, and both facts reads reached the hub. The kept row has the same id, OPEN and HIGH; it is named under `externalCarriedForward` with `HUB_REFUSED`, is not among the run's signals, and is on the trail. `nocp` answers every facts read 404, and both checks are then `HUB_REFUSED` with every carried reason `HUB_REFUSED`. The SUBJECT_NOT_COUNTERPARTY scan that follows still drops the row. |
| **N4** | `5b45db0` | The under-floor party now sits under a 1e11 INR total: 60,000,000,000.01 / 20,000,000,000.00 / 19,999,999,999.99. The last share is 19.99999999999 %, which a scale-10 division rounds up to 20.0000000000. The existing checks are unchanged: the at-floor party is a candidate, the under-floor one is not. |
| **N3** | `5b45db0` | cp_u's landed `counterpartyValueBy` has the keys `{CUSTOMER: {INR, USD}, SUPPLIER: {INR}}`, with CUSTOMER.USD 50,000,000 and SUPPLIER.INR 800,000,000. CUSTOMER.INR equals the landed CUSTOMER / INR parties' values added as floats in their listed order, as the connector adds them. |
| **N1** | `9bda0a7` | `internal_oracle` states (type, severity, source, score, rationale, proposedAction) from the cut's formulas. Scores are rounded as `build()` rounds them. The `%.1f` / `%.2f` text uses the exact binary value, rounded HALF_UP, as Java formats it. *Corrected in round 4 (r3-nit-3): Java rounds the shortest decimal digits HALF_UP, not the exact binary value; since `58b7430` `_jfmt` rounds `repr(x)`.* `internal_fields()` reads the same six fields from the scan. Every oracle comparison (C, D, and the private healthy, config-down and hub-down runs) uses them. The rationale is compared only on the deterministic lane: the suite reads C's EWS_SCAN `llmDrafted`. *Corrected in round 4 (r3-nit-2): that switch was read from one deal's scan (`ref`) and applied to every comparison. Since `58b7430` each comparison reads the `llmDrafted` of the scan it compares.* The check that DAYS_PAST_DUE HIGH is present is kept. |
| **N2** | `9bda0a7` | C keeps `ref`'s pre-case ECL row. In H, after the stored-row checks: NEWS is set back to no lookback, `ref` is scanned, and a fixture check requires exactly one OPEN HIGH `EXTERNAL_ADVERSE_NEWS` row. Then `POST /ecl` runs. The new row's stage, pd12m, pdLifetime, lgd, ead, macroOverlay, ecl, iracClass, iracProvision, reportedProvision and stagingBasis equal the pre-case row's; every key must be present. |
| **N5** | `1035b44` | A generates the proposal with `{"format": "FULL_CAM"}`, keeps every version's version, markdown, html and sections, and requires the markdown to render `## Industry outlook (advisory)` (a fixture check). F compares the same read byte for byte (canon), beside `figures_of_record`. |
| **c-io-1** | `1035b44` | **Oracle.** A builds an oracle of the cut's `facts()` as (label, source) pairs in its order. It reads the profile, and the industry view with the profile's own sector, jurisdiction and segment, as the narrative does. A asserts that `facts0`'s (marker, label, source) equals `("P<i>", label, source)` over it, with at least three facts. **Re-draft.** After F, every note is switched off; `retire()` is now idempotent, so `main`'s `finally` submits nothing twice. The narrative is then drafted again: its facts equal `facts0` byte for byte, its `factsSha256` equals the first draft's, and under `--private` the recorded user prompt equals the pre-note prompt byte for byte. |
| descriptions | `cc84489` | The four suites' `run_regression.py` descriptions name the round-3 cases. |

### 11.2 Round-3 mutation proofs

Each mutation was planted, the named suite run against the rebuilt service, and then the file and the service
restored. Every rebuild of a service that held a mutant was `clean`, because N3a lives in helix-common. The runner is
the scratch script `mutations3.py`.

| Id | Mutation | Suite | Result | First failing check |
|---|---|---|---|---|
| N6a | N6: HUB_REFUSED dropped from carriedForward's set | `e2e_external_ews` | 154 / 3 | ...the prior EXTERNAL_ADVERSE_NEWS row is carried untouched (same id, OPEN, HIGH) |
| N6b | N6: a hub 400 / 404 mapped back to NOT_STATED | `e2e_external_ews` | 153 / 4 | the hub refuses the NEWS facts read (400, its domain record not served): NOT_EVALUATED HUB_REFUSED quoting it |
| N1a | N1: the DAYS_PAST_DUE score 0.75 | `e2e_external_ews` | 151 / 6 | the DPD-45 deal (disabled): its internal signals equal the oracle, DAYS_PAST_DUE HIGH among them |
| N2a | N2: the ECL stages STAGE_2 while an OPEN HIGH EWS signal is held | `e2e_external_ews` | 156 / 1 | an ECL re-run with that signal OPEN: stage, PDs, LGD, EAD, overlay, ECL, IRAC and staging basis equal the pre-case row's (only its id and time differ) |
| N4a | N4: the round-1 comparison (share divided at scale 10, then compared) | `e2e_gst_value_chain` | 103 / 1 | a party at exactly 20 % of its relation's listed value is a candidate; one a minor unit under is not |
| N3a | N3: every party's value summed under INR (helix-common, built clean into origination) | `e2e_gst_value_chain` | 103 / 1 | a record listing two currencies sums its value per relation PER CURRENCY (USD never added into INR) |
| N5a | N5: the served industry outlook section changes once a note is quoted | `e2e_industry_outlook` | 57 / 1 | ...and the proposal versions' text (markdown, html, sections), the industry outlook section included, are byte-identical |
| c-io-1a | c-io-1: Sector EWS before Book concentration in facts() | `e2e_industry_outlook` | 57 / 1 | the narrative's facts before any note are exactly the cut's facts(), in its order (marker, label, source) |

**N5a** is two edits. In decision-service, the industry view sets a flag once it quotes a note, and the proposal
versions read then serves detached copies whose industry outlook section carries an added line. Only F's new
proposal-text check fails, while `figures_of_record` still passes, which is what the item asked to show. The first
attempt failed to build because the static flag sat under the method's `@GetMapping` annotation. The runner then
re-ran N5a alone with the flag moved, and that is the row above.

**R2**, the round-2 mutation that clears the internal signals when an external trigger is read, is still caught by
the six-field comparison. N1 left the oracle non-empty (DAYS_PAST_DUE HIGH is a fixture check), so clearing the
internal signals cannot equal it. R2 was not re-run in round 3; it was re-run in round 4 (§12.2).


### 11.3 Follow-ups named in the review (not reopened)

- **u3c-ews-2:** no `nomeasure` scan runs with `lookbackDays` set, so the lookback branch's "no items"
  `MEASURE_NOT_STATED` (`EwsService`, the `data.items` read) is not planted.
- **c-vc-1:** the BORROWER_PROFILE-unreadable branch, symmetric to the SCF_PROGRAMME one, is not planted.
- **c-vc-2 / suite-9:** the counterparty count is book-wide, so it relies on the regression running serially, which
  it does.
- **c-vc-4, an owner design note:** the share is aggregated per GSTIN. A GSTIN is state-wise, so one trading entity
  with several state GSTINs (one PAN) is compared per GSTIN, never as one party.
- **Q-c7** stays the owner's decision (10.3). Q-c8 is accepted.

### 11.4 Verification

**Build.** `mvn -DskipTests clean package -Dmaven.compiler.release=21` on the merge (`9d7513d`): BUILD SUCCESS. The
stack was then started fresh in a new data directory. `e2e_base_posture --live`: 31 passed, 0 failed.
`check_masters_catalogue`: OK.

**Re-runs on the round-3 code** (before the clean build; every suite exit 0):

| Suite | Passed | Failed |
|---|---|---|
| e2e_external_ews | 157 | 0 |
| e2e_industry_outlook | 58 | 0 |
| e2e_industry_outlook_private | 62 | 0 |
| e2e_gst_value_chain | 104 | 0 |
| e2e_ews_data_gap | 45 | 0 |
| e2e_account_conduct | 31 | 0 |
| e2e_monitoring | 17 | 0 |
| e2e_notifications | 20 | 0 |
| e2e_exceptions | 19 | 0 |
| e2e_copilot_broad | 109 | 0 |
| e2e_company_intelligence | 49 | 0 |
| e2e_smoke | 549 | 0 |
| e2e_auto_decisioning | 77 | 0 |
| e2e_auto_decision_approve | 253 | 0 |

**Full regression on the merge** (`scripts/run_regression.py`, git `9d7513d`): **265 suites, 21,581 passed, 0 failed,
4,737 s, Overall PASS**. The report is in `regression-reports/20261225T153301.md` / `.json`.

**Comparison with product/base** (`20261225T093652` at `fbbfb684`: 261 suites, 21,200 passed, 0 failed):

- Every one of the 261 reference suites ran with its reference count, including e2e_aa_consent (226) and
  e2e_connector_hub (99).
- The only differences are this lane's four suites, which product/base does not run. Each is above its round-2 count:

  | Suite | Round 2 | Round 3 |
  |---|---|---|
  | e2e_external_ews | 148 | 157 |
  | e2e_industry_outlook | 54 | 58 |
  | e2e_industry_outlook_private | 57 | 62 |
  | e2e_gst_value_chain | 103 | 104 |

- 21,200 + 157 + 58 + 62 + 104 = 21,581.

**Nothing needs an approval nobody can give.** The branch is pushed and is not merged anywhere; the merge into
product/base is the integrator's.


## 12. Round 4 — round-3 follow-ups

The round-3 review (of `e4e625d`) was READY_WITH_FOLLOWUPS, with four items. Each is a new commit on this branch.
product/base was not merged in this round.

### 12.1 Changes

| Item | Commit | Change |
|---|---|---|
| **r3-nit-2** (rationale switch not lane-aware) | `58b7430` | The `RATIONALE_COMPARED` global is gone. `internal_oracle` and `internal_fields` always carry six fields. Every oracle comparison goes through `same_internal(sigs, want, scan_detail)`, which drops the rationale from both sides only when the compared scan's own EWS_SCAN detail says `llmDrafted`. The detail comes from `latest_scan_event(ref)` for C's deal, `latest_scan_event(ref_d)` for both DPD-45 comparisons, and the private run's `last_event()` for its four comparisons. A new fixture check makes no call: it feeds the helper the DPD-45 oracle as signal dicts. With every rationale reworded, the list must match under `{"llmDrafted": true}` and must not match under `{}`. The unmodified list must match under `{}`. |
| **r3-nit-3** (`_jfmt` rounding) | `58b7430` | `_jfmt` rounds `Decimal(repr(x))` HALF_UP, the shortest decimal digits, as Java's `%.nf` does. The docstring says so. A new stack-free check asserts `_jfmt(1.005, 2) == "1.01"` and `_jfmt(4.35, 1) == "4.4"`. Both strings were confirmed once against `String.format("%.2f|%.1f", 1.005, 4.35)` on the stack's JDK (OpenJDK 21.0.13.1), which prints `1.01|4.4`; this is recorded in the suite. |
| **r3-nit-1** (javadoc detached) | `58b7430` | In `EwsService`, `CARRIED_REASONS` and its comment moved above `carriedForward`'s javadoc. The javadoc attaches to the method again. No behaviour changes, so no mutation applies. The proof is the portfolio-service build and the unchanged suite result below. |
| **R2 re-run** | — | The round-2 mutation was planted again against the six-field comparison (§12.2). |

### 12.2 Mutations (10.4 format)

| Id | Mutation | Suite | Result | First failing check |
|---|---|---|---|---|
| r3-nit-2a | `same_internal` ignores the scan detail and always compares the rationale (the old module default) | `e2e_external_ews` | 158 / 1 | fixture (no call): the comparison drops the rationale only on a scan whose detail says llmDrafted |
| r3-nit-3a | `_jfmt` back to `Decimal(x)` | `e2e_external_ews` | 158 / 1 | fixture (no call): the oracle formats as Java's %.nf does (got `1.00 4.3`) |
| R2 | rule 6 clears the internal signals when an external trigger is read (`raised.removeIf(...)` after `externalChecks`) | `e2e_external_ews` | 153 / 6 | the DPD-45 deal (enabled, nothing landed): its internal signals are unchanged and equal the oracle (`[]` vs the DAYS_PAST_DUE HIGH six-tuple) |

Each mutant was restored before the next. The R2 runner rebuilt portfolio-service from the restored sources and
restarted it. The two suite mutants were reverted with `git checkout`. The tree was clean before the final run.

### 12.3 Verification

- `mvn -q -o -DskipTests -Dmaven.compiler.release=21 -pl portfolio-service -am package`: success, before the
  mutations and again on restore.
- `python3 -m py_compile scripts/e2e_external_ews.py`: OK.
- `e2e_external_ews`, live on this lane's stack after the last change, with portfolio-service rebuilt from the
  restored sources: **159 passed, 0 failed**. That is 157 at round 3 plus the two fixture checks. The result is unchanged by the
  r3-nit-1 move.
- The full regression was not re-run, as the review asked; the integrator runs it at merge. No helix-common,
  migration or frontend file changed.
- Q-c7 (proposeLead and a GST party already held by GSTIN) is still with the owner. Its behaviour is unchanged.

