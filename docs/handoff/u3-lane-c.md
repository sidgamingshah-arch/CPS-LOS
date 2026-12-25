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
| 3. The scan's rule 6 | portfolio `PortfolioUpstreamClient.java` (`externalTriggers`, `externalFacts`), `EwsService.java` (rule 6, `ExternalCheck`, `ScanRun.externalDataChecks`, trail keys) | A strict `EWS_TRIGGER` read; a jurisdiction's record wins over the global one; a disabled record is not read; a record failing the grammar on read is HELD (NOT_EVALUATED `TRIGGER_HELD`). For each ENABLED trigger the hub's `GET /counterparty/api/external-data/facts` is read on the existing `portfolio.counterparty` client. Red → HIGH 0.8, amber → MEDIUM 0.6, source `EXTERNAL_DATA`; the rationale holds counts, band, record id, provider, fetch day and freshness, never provider text. NOT_EVALUATED with its reason: `EWS_TRIGGERS_UNREADABLE`, `TRIGGER_HELD`, `NO_COUNTERPARTY`, `HUB_UNAVAILABLE` (later triggers short-circuit), `NOT_STATED`, `SUBJECT_NOT_COUNTERPARTY`, `MEASURE_NOT_STATED`, `RESULT_NOT_STATED`, `RECORD_STALE`. NO_RECORD is a stated 0; a breaching STALE record still raises and says STALE. `externalDataChecks` (NON_EMPTY) on the run; `externalSignals` / `externalNotEvaluated` on the `EWS_SCAN` detail, each only when non-empty. |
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

> - **External intelligence is read, never a figure** (U3 lane c). An `EWS_TRIGGER` naming `externalDomain` (NEWS / LITIGATION; key `EXTERNAL_*`, closed payload, helix-common `ExternalEwsTrigger`) is evaluated by the EWS scan on the hub's landed record (`GET /counterparty/api/external-data/facts`) only while enabled: red HIGH, amber MEDIUM, never SEVERE; no landed record, an outage, a request-entered identifier or a clean STALE record is NOT_EVALUATED with its reason, never a pass; the rationale carries no provider text; an enabled one is an ordinary EWS signal to every reader, the automated lane's `ews.openSignals` included. `INDUSTRY_OUTLOOK` notes (maker-checker, `IndustryOutlookNotes`, authored only) are quoted verbatim in F3's industry view and as fenced narrative facts, NOT_STATED when none. `OPPORTUNITY_SCORING.valueChainLeads.sources` may list `GSTN`: parties from a FRESH GSTN record of the counterparty's own GSTIN become lead candidates, no GSTIN stored. All shipped OFF; nothing moves a rating, price, exposure or status (`e2e_external_ews`, `e2e_industry_outlook`, `e2e_gst_value_chain`).

**`docs/DEPLOYMENT-HA-DR.md`:** no row. The lane adds no lock, sweep or in-JVM state; the existing `value-chain-lead`
key is unchanged.

**`requireGlobal`:** none (`INDUSTRY_OUTLOOK` and the external triggers may be scoped by jurisdiction).

**`PromptNormaliser.PREFIXES`:** none (no new reference generator reaches a prompt).
