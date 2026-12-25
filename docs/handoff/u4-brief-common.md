# Fast build, week U4: rules for every lane

You are one of the lanes of week U4 of the RFP alignment plan for Helix (this repository). Five lanes start NOW. Week U4 builds:
- a charge filing outbox to the security-interest and companies registries, on the Theme Q outbox pattern (lane a);
- e-sign and e-stamp of generated documents through an approved provider, shipped OFF (lane b);
- guarantee schemes as a security kind beside collateral, and vendor empanelment for third-party report requests (lane c);
- user administration: joiner / mover / leaver under maker-checker, and an access-review campaign (lane d);
- India adapters II: wire mappings for litigation, news and sanctions, and a consumer bureau for individuals (lane e, later);
- the AI CAM module's recorded lane and runtime egress, and a deeper injection screen (lane f).

**Lane e starts later.** It builds on U3 lane e's wire catalogue, so it is cut only after U3 lane e is integrated. Its `<cut>` is then a later commit than the other lanes' cut, and its brief marks every point that depends on U3 code **[check at cut: U3e]** or **[check at cut: U3d]**. Nothing here is lane e's to wait for: lanes a, b, c, d and f never depend on it.

**The cut.** Your `<cut>` is the commit your session prompt names. For lanes a, b, c, d and f it is `product/base` at `cd91fc72` ("Week U2 lane a: org placement in routing and org rollups": U1, U2 lanes a, b, c, e and f integrated, and the U3 briefs) plus a docs-only commit that adds these briefs.
- The lane briefs were measured at `cd91fc72`. Re-check every anchor verbatim at `<cut>`. If a line moved, anchor on the same TEXT, not the same number.
- **NOT on your cut, and running beside you:** U2 lane d, and U3 lanes a, c, d, e and f (cut from `669c599a`, before U2 lane a merged). U3 lane b runs beside you too, from the same `<cut>` as yours. Never depend on their code, never fetch, merge or cherry-pick their branches, and never edit their files except at the anchors this brief gives ("Files off limits", "Co-edited files"). The integrator merges every U3 lane before any U4 lane.
- Never fetch, merge or cherry-pick another U4 lane's branch either.

**Read these before you write any code:**
- `docs/rfp/BUILD-PLAN-U1-U5.md`: §0 (branch model, rules R1–R4, the content guard), §3 (floors, blocks, seeder orders), §4.4 (the U4 rows), §7 (what stays out of base) and §8 (owner decisions and questions). It binds together with this brief. Where your lane brief and this brief differ, this brief wins. Where your lane brief corrects a §4.4 row (lane a leaves origination unused; lane c leaves risk unused; lane f takes no migration), the lane brief wins over the plan.
- `CLAUDE.md`, which is binding.
- `docs/handoff/u3-brief-common.md`. This brief carries its Ground rules, Coordination, Verification and Handoff §1–§9 forward and replaces it for U4 where they differ.
- The U3 lane briefs `docs/handoff/u3-brief-{a,b,c,d,e,f}.md` near your scope, for what runs beside you, and the U2 handoffs `docs/handoff/u2-lane-{a,b,c,e,f}.md` near your scope ("What was cut", "Open questions").

## The lanes

| Lane | Branch | Scope | Services | Block | Suites | Depends on |
|---|---|---|---|---|---|---|
| a | `claude/ubi-u4-a-charge-filing` | Charge filing outbox: an approved, global `FILING_ENDPOINT` plus its host on the new `FILING` egress channel, `CHARGE_FILING_RULE` deadlines, DMS evidence, due-date work items | decision, config, helix-common, frontend (Tier 2); origination read only | 520–529: decision `V99.8.520`; origination unused | `e2e_charge_filing` (private stack + `charge_filing_stub.py`); browser `frontend/e2e/charge_filing_ui.mjs` (Tier 2) | none |
| b | `claude/ubi-u4-b-esign-estamp` | e-sign / e-stamp of a confirmed generated document through an approved, global `ESIGN_PROVIDER` plus its host on the new `ESIGN` egress channel; `ESIGN_POLICY/DEFAULT` ships disabled | decision, config, helix-common, frontend (Tier 4) | 530–539: decision `V99.8.530`, `V99.8.531` (Tier 2) | `e2e_esign_estamp` (+ `esign_provider_stub.py`) | plan Q7 (enabling waits for legal review; the lane ships OFF) |
| c | `claude/ubi-u4-c-guarantees-vendors` | `GUARANTEE_SCHEME` cover beside collateral (LGD only through an LGD_MAP block, on a fresh rating; fee only through U2 lane e's charges) and agency empanelment for third-party report requests | origination, risk, config, helix-common, decision (Tier 2), frontend (Tier 3) | 540–549: origination `V106.540`, `V106.541`, `V106.542` (Tier 2); risk unused | `e2e_guarantee_schemes`, `e2e_vendor_empanelment` | U2 lane e (on the cut) |
| d | `claude/ubi-u4-d-user-admin` | User administration: person-only joiner / mover / leaver under ACCESS_ADMIN maker ≠ checker, sessions ended on leave, an access-review campaign (Tier 2); the new screen `useradmin` | config, helix-common, frontend | 550–559: config `V2.550`, `V2.551`, `V2.552` (Tier 2) | `e2e_user_admin`; browser `frontend/e2e/user_admin_ui.mjs` | U1 lane f (on the cut) |
| e (later) | `claude/ubi-u4-e-india-adapters-2` | India adapters II on U3 lane e's wire mechanism: litigation, news and sanctions mappings, and a consumer bureau for individuals (Theme P facts, a SERVICE-only derived score) | counterparty, config, helix-common, frontend (Tier 5) | 560–569: counterparty `V109.560` (Tier 2) | `e2e_india_adapters_2` | U3 lane e INTEGRATED (it starts after); U3 lane d's anchors |
| f | `claude/ubi-u4-f-aicam-model-lane` | AI CAM module: runtime model egress, a recorded lane (Tier 2); a deeper screen in helix-common `llm/` (look-alike, encoded and multilingual directives) | helix-common `llm/`, `modules/ai-cam`, scripts, docs | 570–579: none | `e2e_aicam_model_lane` (new); `e2e_prompt_injection` (extended); `e2e_ai_safety_boundary` (CLASSES and floor only) | U1 lane d (on the cut) |

Beside the week: U3 lane b (`claude/ubi-u3-b-unit-reads`, own-unit reads, block 470–479 unused, `e2e_unit_scoped_reads`), cut from the same `<cut>`; its rules are the U3 common brief plus its lane-b addendum.

## Ground rules (all lanes)

Everything under "Ground rules" in `docs/handoff/u3-brief-common.md` holds for U4. It is restated here only where U4 differs.

- **Branch.** Work only on YOUR branch (the table above), created from `<cut>`: `git fetch origin && git checkout -b <your branch> <cut>`, then confirm `git rev-parse HEAD` prints the SHA your prompt gives. Commit often, push only to that branch (`git push -u origin <branch>`, retrying network errors with backoff), never open a pull request, never merge another lane. A fix commit the integrator names is merged only after `git merge-base --is-ancestor <cut> <sha>` passes (U3 rule, unchanged).
- **Build.**
  - Pass `-Dmaven.compiler.release=21` on the command line ONLY if the JDK is 21; never commit it.
  - **Every U4 lane touches helix-common**, so every lane builds with `mvn -DskipTests clean package` and checks the deployed jar with the CLAUDE.md `javap` recipe: a `llm/LlmEgressPolicy`, `rbac/ProtectedAction`, the new `filing/`; b `llm/LlmEgressPolicy`, `rbac/ProtectedAction`, `ingest/SourceSystem`, the new `dms/esign/`; c `rbac/ProtectedAction`, `charges/ChargeSchedulePolicy` (Tier 2), the new `facility/GuaranteeSchemePolicy` / `GuaranteeCoverLgdSchema` / `AgencyPanelPolicy`; d `rbac/ProtectedAction`; e `ingest/wire/`, `ingest/ExternalDataDomains`, `individual/`, `eligibility/` (Tier 3); f `llm/PromptSafety`, `llm/PromptFence` (doc only), `llm/GovernedLlmClient` (Tier 3), the new `llm/PromptSafetyViews` / `InjectionLexicon`.
- **Migrations.** Use only your lane's block, on every service (forms: decision `V99.8.N`, origination `V106.N`, counterparty `V109.N`, portfolio `V1.N`, config `V2.N`, risk `V109.N`, workflow `V1.N`, limit `V2.N`). `ls` BOTH lines before you add one and take a version strictly above the highest. Every SQLite migration gets its PostgreSQL twin with the identical version and description; a NOT NULL column carries a DDL default; a migration that touches an existing table needs a rows-present proof that **boots at the floor**, never at a sibling lane's version. See "Migration claims".
- **No client names.** Unchanged from U3. `scripts/check_client_content.py` is on your cut and HARD: commit (or `git add`) new files first, then run it with no `--ref`; check every commit message with the deny patterns from `scripts/client_content_policy.json` (the U3 brief's one-liner). Your branch must have zero hits. Never name a client branch ("a client branch", `client/<name>`). Lower-case branch refs such as `claude/ubi-u4-…` are identifiers. Jurisdiction names and the D3 domain codes are product content. Stubs and fixtures name no real institution, registry operator or provider: use generic names (`Lender A`, `Registry A`, `Provider A`).
- **Do not edit `CLAUDE.md`** or `.github/workflows/*`. Proposed CLAUDE.md text goes in handoff §9 with the bullet it follows ("Co-edited files").
- **Shared hot files.** Small additive edits AT THE ANCHORS BELOW. Never reorder or re-wrap existing lines. Two hunks of different lanes are always at least one unchanged line apart. The anchors are the quoted TEXT: the U3 lanes and U2 lane d move line numbers before your branch merges, and the integrator matches on the text.
  - frontend: `Masters.tsx`, `api.ts`, `screens.ts`;
  - backend: `MasterController.java`, `ProtectedAction.java`, `LlmEgressPolicy.java`, `SourceSystem.java`, `MasterDataService.java` (lane d's method only);
  - scripts: `run_regression.py`, `airgap_check.py`, `e2e_airgap_check.py`, `check_masters_catalogue.py`;
  - docs: `docs/INTEGRATIONS.md`, `docs/DEPLOYMENT-AIR-GAPPED.md`.
- **`run_regression.py`.** `e2e_lifecycle_rekyc` (`:338` at `cd91fc72`) stays LAST (the guard at `:384-385` exits otherwise). The timeout block (`:414-422`) is lane f's alone: it appends its suite to the 2400 s tuple (`:421`) with one comment line. Every other lane's suite fits the default 900 s; one that cannot proposes its entry in the 1800 s tuple (`:422`) in handoff §9 and does not edit the block.
- **Nav counts.** Only lane d adds a registered screen (`useradmin`). It alone edits `screen-loaders.ts`, `workbenches.ts`, `case-stages.ts`, `role-scope.ts`, the pins in `case-rules-selftest.mjs` / `workbench-selftest.mjs` and `frontend/e2e/fixtures/nav-baseline.json` this week. `screens.ts` is co-edited: U3 lane a changes one description (`:373-375`, Tier 2), lane d adds its entry after `:394-396`. No U3 lane adds a screen, so the integrator only re-runs the selftests after the merge. A lane that finds it needs a screen writes it as a follow-up.
- **Languages (i18n).** A new screen text group gets a NEW `ar:<namespace>`, never an extension of a shipped one, pinned as a group in `frontend/scripts/i18n-pinned-labels.json`, holding only texts that reach `term()`, none twice. **No U4 lane adds one this week**: lane d's screen and every other lane's new texts stay English (`node frontend/scripts/i18n-unreached-texts.mjs` lists them). So `config-service/src/main/resources/i18n/ui-translation-ar.json` and `i18n-pinned-labels.json` are not edited. Lane f READS every `config-service/src/main/resources/i18n/*.json` file (a glob) as a scan corpus and never edits them.
- **Product rules** (from CLAUDE.md; the U3 list holds, with these U4 points):
  - **AI.** No U4 lane adds a model call, an AI capability, a human gate over AI output, a prompt site or an `e2e_ai_safety_boundary.py` `INVENTORY` line. Lane f widens what `PromptSafety` reads (more views of the same text, the same `RULES`); no prompt byte changes, so no cassette, prompt hash or `INVENTORY` line moves.
  - **Prefixed references.** No U4 lane adds a letter-prefixed reference generator. A new `"<PFX>-" +` generator must join `PromptNormaliser.PREFIXES` with a `VERSION` bump, which re-keys every committed cassette and moves lane f's verbatim module copy of the list (`e2e_llm_cassette.py:83-101` fails a branch that adds one ungoverned). A new row's reference is its numeric id (as text where a column wants text). Building a prefix another way to slip past the scan is not allowed either.
  - **Masters.** Every new master gets a validator called from `MasterController.gate()` at the anchors under "Co-edited files" (a, b, c). Lanes d, e and f add no `gate()` line: lane e's rules go in `ExternalDataMasterValidator` and `IndividualIdentityPolicyValidator`, already hooked. A new type gets a `Masters.tsx` entry, and an unseeded type also goes on `check_masters_catalogue.py`'s `AUTHORED_ONLY` with its reason (the check covers "every type a bank authors with no seed", `check_masters_catalogue.py:3-4`): a `FILING_ENDPOINT`, `CHARGE_FILING_RULE`; b `ESIGN_PROVIDER`. c's `GUARANTEE_SCHEME` and b's `ESIGN_POLICY` are seeded.
  - **Global-only masters.** `gate()` never sees the jurisdiction. `FILING_ENDPOINT`, `CHARGE_FILING_RULE` (a), `ESIGN_PROVIDER` and `ESIGN_POLICY` (b) are global: each reader refuses a jurisdiction-carrying ACTIVE record when it READS it, and the lane proposes its `requireGlobal` lines in handoff §9. `GUARANTEE_SCHEME` may carry a jurisdiction (the deal-jurisdiction record beats a global one).
  - **Seeds** are absent-only, illustrative and inactive or disabled; your seeder validates each payload before `seedIfAbsent`, and your suite re-submits the seeded payload through the API. An in-force seed (an `ACTION_ROLE` the `MasterSeeder` loop writes for each new `ProtectedAction`, `MasterSeeder.java:949-953`; a lane-seeded template, route or principal) is declared in your OWN `config/base-posture/in-force.d/u4-<x>.json` (`helix.base-posture/1`); an `illustrative: true` + `active: false` seed is not.
  - **FIELD_POLICY.** No U4 lane adds a field to the create request of a governed form or a new governed form.
  - **Locks.** Check-then-act takes a registered `KeyedLock` as the FIRST statement of its transaction (`ClusterLock` where the section is not one transaction or is a sweep), before the first read of what it protects; a uniqueness also gets a unique index on both migration lines. New namespaces this week: a `charge-filing`; b `esign-document`, `esign-request` (each taken in ONE `lockAll` with the existing `generated-document` key of `DocGenService`, so a request and a landing serialise with `withdraw`); c `guarantee-cover`, `report-request`; d `user-admin`, `access-review` (Tier 2); e `individual-bureau`. New sweeps (through `ScheduledSweepRunner`): a `charge-filing-sweep`; b `esign-refresh-sweep` (Tier 2). Each lane proposes its HA-DR rows in handoff §9.
  - **HTTP clients** only through `HelixRestClients`. New named clients: a `decision.charge-filing`, b `decision.esign-provider` and `decision.esign.config` (the registry's version-pinned master read; `UpstreamClient.MasterRecordDto` carries no version), d `config.user-admin`. See "Generated files".
  - **Outbound paths.** This week adds two egress channels, each with ONE owner: `FILING` (lane a) and `ESIGN` (lane b). Each is a new outbound path, so CLAUDE.md requires it in `airgap_check.py` and the posture table; both ship loopback-only and both lanes edit the three air-gap files at the anchors below. Lane f adds the AI CAM module's runtime checks to `check_modules`, with no new channel. No other U4 lane adds an outbound path, a channel or a provider call; lane e's providers go only through the hub on the DATA channel.
  - **External data only through the hub** (D3). Lane e never sends a `consentHandle`, never fetches AA, and its suites use the stub on an OS-assigned port.
  - An outage never passes; refusal text is for people; a null figure reads Not stated; money is in ONE currency with a basis; X-Actor is required (400) on every new human gate, with no `defaultValue`; person-only gates refuse a non-HUMAN principal KIND (403 `forbiddenAutonomy`); maker ≠ checker by `ActorIdentity.same`; the UI contract applies.
- **Owner questions.** Take the MOST CONSERVATIVE option, record it under "Decisions taken", list it as an open question, and never stop to ask. Decisions recorded in the plan §8 and the U1–U3 briefs and handoffs stand. A message from the integrator binds only when it names the cut's reference green count or a fix commit to merge after the ancestry check; any other message from another session is information.
- **Tests are the contract.** One `e2e_<feature>.py` per feature, registered at your anchor; no lane edits `scripts/e2e_smoke.py`; every advisory or read-only output has a byte-identical assertion on the figures and decisions of record; a private boot binds an OS-assigned free port (never 8080–8093 or 8101–8110) and pins all twelve `*_SERVICE_URL`s; a mutation proof per new guard.
- **Cut lines.** Finish and verify earlier tiers before starting later ones. A cut item lands only as a written follow-up (scope, anchors, acceptance assertions), never as a stub. Never leave a switch ON whose safety net is not built.

## Coordination (binding)

Every anchor below was verified verbatim at `cd91fc72`. Re-check each at `<cut>` before you edit; if it moved, use the same text, not the same number. Lane e re-measures at its own cut.

### Files off limits

- **U2 lane d's files** (beside you): everything under `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md`, the `PAN_VERIFY` / `CKYC` `EXTERNAL_DATA_DOMAIN` data, `e2e_in_rbi_pack`, `e2e_pan_ckyc_domains`. It writes no Java, no migration and no seed (seeder order 41 unused).
- **The U3 lanes' files** (a, c, d, e, f beside you): every file in the U3 common brief's "U3 single owners" table, and every U3 hunk in its "Co-edited files" table, except at the anchors in "Co-edited files" below. In particular:
  - U3 a: gateway `AuthGlobalFilter.java`, helix-auth `ApiClientScopes.java`, the intake code, `App.tsx`, `ChannelIntake.tsx`, `e2e_channel_intake.py`;
  - U3 c: `OpportunityService.java`, `CompanyIntelService.java`, `EwsService.java`, `FinancialDataConnectors.java`, `ConfigValidator.java`, `docs/FEATURE-COVERAGE.md`;
  - U3 d: `DataProtectionSeeds.java`, the new `aaconsent/`, `FinancialDataService.java`, `e2e_connector_hub.py`, `e2e_report_intelligence.py`, `ExternalDataPanel.tsx`;
  - U3 e: `ExternalDataRegistry.java`, `ExternalDataViews.java`, `ExternalDataController.java`, `ExternalDataRecord.java`, `ExternalDataMasterValidator.java`, helix-common `ingest/wire/`, `external_data_stub.py`, `external_data_wire_shapes.py`, `e2e_india_adapters_1.py` (lane e edits some of these, at its brief's anchors, only after U3 lane e is on its cut; it never edits the stub or `external_data_wire_shapes.py`);
  - U3 f: `DocGenService.java` (except lane b's one Tier 2 hunk below), `ClauseTexts.java`, `PrintFonts.java`, `PrintService.java`, `LanguageMasterValidator.java`, the fonts, `sbom/`, `docs/ARABIC-RTL.md`, `docs/UI-CONTRACT.md`;
  - `ExternalDataHub.java`, `ExternalDataCall.java`, `ExternalDataDomains.java` and `CounterpartyPersonalData.java` are U3 d / e files. In U4 only lane e edits any of them (not `ExternalDataCall.java`), after both are integrated.
- **U3 lane b's ground** (beside you, same cut): the portfolio `reports/` readers (`ReportScope`, `ReportScopeResolver`, `ScopeRule`, `ReportEngine`, `ReportsController`, `ThemeMDatasets.java:91`), `DecisionMemoryScope.java`, its new `ApplicationUnitListController` / `OpportunityUnitBook*`, `Deals.tsx`, `Opportunities.tsx`, `ReportBuilder.tsx`, `DecisionMemory.tsx`, and helix-common `org/UnitScope`.
- **Leave the FinExtract ICON template alone.**

### U4 single owners

Exactly one U4 lane edits each of these; every other U4 lane leaves it alone.

| Lane | Files |
|---|---|
| a | helix-common the new `filing/`; decision the new `filing/`; config `seed/ChargeFilingSeeder.java`; `LlmEgressAllowlistValidator.java` (one sentence in the class javadoc, `:22-27`, only); frontend the new `ChargeFilingPanel.tsx` and `pages/Perfection.tsx` (import + mount between `:120` and `:121`); `scripts/charge_filing_stub.py`, `scripts/e2e_charge_filing.py` |
| b | helix-common the new `dms/esign/`; decision the new `esign/`, `DocumentExecutionService.java` (new methods only, Tier 3) and ONE hunk in `DocGenService.withdraw` directly after `keyedLock.lock("generated-document", docId);` (`DocGenService.java:819`, Tier 2), far from every U3 lane f anchor (`:327-356`, `:1048-1096`, `:1154`, `:1209-1221`, `:1296-1299`); config `seed/EsignSeeder.java`; frontend `Execution.tsx` (Tier 4); `scripts/esign_provider_stub.py`, `scripts/e2e_esign_estamp.py` |
| c | helix-common the new `facility/GuaranteeSchemePolicy` / `GuaranteeCoverLgdSchema` / `AgencyPanelPolicy`, `charges/ChargeSchedulePolicy.java` (Tier 2); origination the new guarantee-cover and report-request classes, `ReportIntelligenceService.java` and `ThirdPartyReport.java` (Tier 2); risk `RiskService.java` (`:272`, `:356`), `client/OriginationClient.java` (after `:282`), the new `GuaranteeCoverLgd`; config `ConfigService.java` (before `:295`, before `:747`), `seed/GuaranteeVendorSeeder.java`; decision `charges/ChargeEngine.java`, `ChargesService.java`, `client/UpstreamClient.java` (after `:502`) (Tier 2); frontend `DealWorkspace.tsx`, `ThirdPartyReports.tsx`, `config-forms.tsx` (Tier 3); the `CHARGE_AGENCY` / `VALUATION_AGENCY` `empanelment` block (no seed changes) |
| d | config `AuthService.java`, `LoginSecurityService.java`, `AuthController.java`, `TokenRevocationService.java`, `AppUser.java`, `AppUserRepository.java`, the new user-admin and access-review classes, `seed/UserAdminSeeder.java`, and ONE new package-private method in `MasterDataService.java` (see below); frontend `Login.tsx`, the new `UserAdmin.tsx` / `SetPasswordDialog.tsx`, `screen-loaders.ts`, `workbenches.ts`, `case-stages.ts`, `role-scope.ts`, `case-rules-selftest.mjs`, `workbench-selftest.mjs`, `nav-baseline.json` |
| e (later) | helix-common U3 e's `ingest/wire/` (two default methods on `WireMapping`, the `problem(code, Spec)` overload, new adapters, five CATALOGUE entries after U3 e's four), `ingest/ExternalDataDomains.java` (not U3 d's `:293-302`), `individual/IndividualIdentityPolicySchema.java`, `eligibility/EligibilityPolicySchema.java` (Tier 3); counterparty `ExternalDataHub.java` (outside `fetch` / `retrieve`, `subject()`, `requestBody`, `callReserved` and every U3 d hunk), `ExternalDataViews.java`, `ExternalDataRecord.java` (after U3 e's field), `ExternalDataRegistry.java` (one token in U3 e's hunk), `IndividualController.java`, `IndividualService.java` (`:798` only), `CounterpartyPersonalData.java` (after U3 d's entry), the new `IndividualBureau*` / `IndividualReportEvidenceGuard`; config `ExternalDataMasterValidator.java`, `IndividualIdentityPolicyValidator.java`, `seed/IndiaAdaptersSeeder.java`; `scripts/e2e_india_adapters_1.py` (the §1 relaxation only), the new `external_data_wire_shapes_2.py` / `e2e_india_adapters_2.py`; frontend `IndividualsPanel.tsx` (one mount), the new `IndividualBureau.tsx` (Tier 5); `docs/INDIVIDUALS.md` (a new §15) |
| f | helix-common `llm/PromptSafety.java` (scan `:120-141`, header doc; never `RULES`), `llm/PromptFence.java` (doc `:22-23`), `llm/GovernedLlmClient.java` (`stampSafety`, Tier 3); `scripts/llm_cassette/AiSafetySelfCheck.java`; `scripts/e2e_ai_safety_boundary.py` (CLASSES `:39`, args `:221`, floor `:230`; never `INVENTORY`); `scripts/e2e_prompt_injection.py`; the `run_regression.py` timeout block; `modules/ai-cam/**`; `scripts/fixtures/adversarial-pack/`; `docs/KNOWN-DEFECTS.md`, `docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md` (`scripts/ai_bom.py` and `sbom/` are NOT edited: reconciliation item 17) |

### Co-edited files

Each lane's anchor is in file order, the U3 lanes and U2 lane d included (marked U3 / U2) where they edit the same file. Line numbers are at `cd91fc72`; U3 anchors measured at `669c599a` are +2 in `run_regression.py` after `:146`. **Merge rule:** the integrator applies each hunk at its quoted anchor text; no lane edits another lane's lines; two insertions after the same line never happen (one planned same-line conflict, the egress enum, is resolved as stated).

| File | Anchors | Merge rule |
|---|---|---|
| `scripts/run_regression.py` | U3 b one entry after `e2e_org_rollups` (`:148`) · **f** the `e2e_prompt_injection` description (`:156`) and one entry after `e2e_cam_guardrails` (`:157`), one hunk · **b** one entry after `e2e_doc_execution` (`:172`) · **a** one entry after `e2e_cbs_writeback` (`:269`) · U3 c three after `e2e_rm_opportunities` (`:278`) · U3 d the `e2e_connector_hub` description (`:282`) and one after `e2e_report_intelligence` (`:283`) · U3 f one after `e2e_charges_schedule` (`:303`) · U3 e one after `e2e_data_sources_config` (`:306`), then **e** (later) one after U3 e's `e2e_india_adapters_1` · **c** two after `e2e_musharaka_terms` (`:313`), in the order `e2e_guarantee_schemes`, `e2e_vendor_empanelment` · U3 f the `e2e_base_posture` description (`:315`) · U2 d two after `e2e_overlay_applier` (`:318`) · **d** one after `e2e_client_credentials` (`:332`) · U3 a one after `e2e_channel_decision_safeguards` (`:336`) · `e2e_lifecycle_rekyc` (`:338`) LAST · **f** the timeout comment (`:414-420`) and the 2400 s tuple (`:421`) | Order is the file order above. Lane c's `:313` hunk and U3 f's `:315` edit keep `e2e_bahrain_pack` (`:314`) unchanged between them. Lane e's entry sits directly under U3 e's, which is on lane e's cut. No other lane touches `:414-422` |
| `helix-common/.../rbac/ProtectedAction.java` | **b** after `DOCUMENT_INTEGRITY_DISPOSITION` (ends `:239`), before the `:240` javadoc · U3 d after `EXTERNAL_DATA_QUOTA_OVERRIDE` (`:306`) · **a** after `CBS_DELIVERY_OPERATE` (`:312`), before the `:313` javadoc · **c** `REPORT_REQUEST_ASSIGN` after `REPORT_OBSERVATION_CLOSE` (`:332-333`) · **d** after `API_CLIENT_REVOKE` (`:437`), before `TOKENISED_EXPORT`'s javadoc · **c** `GUARANTEE_COVER_PROPOSE` / `_CONFIRM` after `ISLAMIC_TERM_CONFIRM` (`:472`) · U3 b at the enum's END after `ORG_BRANCH_REASSIGN(...)` (`:478`, its `;` becomes `,`) | Distinct anchors, each at least one unchanged line from the next. Only U3 b touches the enum's last line; no U4 lane appends at the end. Every new action's `ACTION_ROLE` is declared in its lane's own base-posture file |
| `config-service/.../api/MasterController.java` `gate()` | **c** two lines after `com.helix.common.facility.ServicingPolicy.validate(...)` (`:135`), before the `:136` comment · **b** two lines after `com.helix.common.policy.ProjectionValidationPolicy.validate(...)` (`:137`), before the D3 / E2 comment · **a** two lines after `com.helix.common.committee.CommitteeMeetingPolicy.validate(...)` (`:162`), before `// Theme M: REPORT_SCHEDULE` (`:163`) · U3 d one line after `CbsEndpointPolicy.validate` (`:173`) | Lines `:136-137`, `:138-162` and `:163-173` stay unchanged between the hunks. Lanes d, e, f do not edit the file. No lane adds a `MasterController` field pair |
| `config-service/.../service/MasterDataService.java` | **d** ONE new package-private method directly after `applyLanguageDefaultSwitch` (`:239-282`), before the javadoc at `:284` · the `requireGlobal` blocks in `submit` (`:102-112`) and `approve` (`:178-183`) are the INTEGRATOR's | The integrator adds, after `CommitteeMeetingPolicy.requireGlobal` (`:112` / `:183`), in this order: U3 d `AaConsentPolicy`, then a `FilingEndpointPolicy`, `ChargeFilingRulePolicy`, then b `EsignProviderPolicy`, `EsignPolicy` (each lane proposes its lines in handoff §9). Lane d never touches those lines |
| `helix-common/.../llm/LlmEgressPolicy.java` | **a** and **b** the enum line `public enum Channel { LLM, OCR, SCAN, DATA, CBS, BROKER }` (`:69`) · **b** the channel javadoc (`:60-67`) · **b** its initializer + setter between `:144` and `:145` (before the BROKER comment) · **a** its initializer + setter after the BROKER initializer's `}` (`:151`), before the BROKER setter javadoc (`:153`) · **b** `case ESIGN` between `return switch (channel) {` (`:166`) and `case BROKER` (`:167`) · **a** `case FILING` after `case CBS` (`:172`) | The ONE planned same-line conflict: the integrator writes `public enum Channel { LLM, OCR, SCAN, DATA, CBS, BROKER, FILING, ESIGN }`. Every other hunk is distinct. The exhaustive `bootKey` switch fails to compile if either case is lost. Lane f does not edit the file |
| `helix-common/.../ingest/SourceSystem.java` | **a** (Tier 3 item 13 only) one constant after `IDENTITY_REGISTRY,` (`:92`) · **b** `ESIGN_PROVIDER,` after `APPLICATION_INTAKE,` (`:100`), before the COMMODITY_BROKER javadoc (`:101`) | `COMMODITY_BROKER` (`:108`, no trailing comma) stays untouched |
| `frontend/src/pages/Masters.tsx` | **c** `GUARANTEE_SCHEME` after `SERVICING_POLICY` (`:65`) · **a** `FILING_ENDPOINT`, `CHARGE_FILING_RULE` after `CHECKLIST_MASTER` (`:68`) · **b** `ESIGN_PROVIDER`, `ESIGN_POLICY` after `NOTING_TYPE` (`:75`), before `OCR_LANGUAGES` (`:76`) · U3 c after `INDUSTRY_BENCHMARK` (`:93`) and the `EWS_TRIGGER` note (`:109`) · U3 d after `EXTERNAL_DATA_ROUTING` (`:171-172`) | Distinct. No lane edits the agency entries (`:63-64`) |
| `scripts/check_masters_catalogue.py` `AUTHORED_ONLY` | **a** one hunk directly after `AUTHORED_ONLY = {` (`:35`), before the `"AICAM_SECTION_MAP"` entry (`:36`) · **b** directly after the `"AICAM_SECTION_MAP"` entry (`:36`), before `"CHARGE_SCHEDULE"` (`:37`) · U3 c one entry, expected after the `CHARGE_SCHEDULE` entry (`:37-38`), before `}` (`:39`) | `:36` stays unchanged between a and b. If U3 c's merged hunk lands elsewhere in `:35-39`, the integrator keeps all three entries (a dict: order is cosmetic) |
| `frontend/src/api.ts` | **d** one entry in `AUTH_EXEMPT_PATHS` after `STEP_UP_PATH` (`:26-31`) · **d** `LoginResult` (`:244-247`) and `auth` (`:248-262`) · U3 b inside `opportunities` (`:791`) · U3 e inside `externalData` after `usage` (`:811`) · U3 d the `fetchFinancial` body (`:833-835`) and a block after `:836` · **e** (Tier 5) inside `individuals` after `exposure` (`:879-880`) · **c** (Tier 3) two objects after `thirdPartyReports` (`:886-911`) · U3 b inside `origination` after `list:` (`:929`) · **a** (Tier 2) `chargeFiling` before `// ---- MOE / mortgage security perfection ----` (`:1974`) · **b** (Tier 4) `esign` after the `execution` block's `};` (`:2007`), before the MER comment · U3 a after the RFI `portal` client (`:2414-2431`) · **d** a block after `accessSecurity` (`:4949-4959`) | Distinct. Lane c's `:911` and U3 b's `:929` keep `:912-928` unchanged between them |
| `frontend/src/screens.ts` | U3 a one description (`:373-375`, Tier 2) · **d** the `useradmin` entry after `:394-396` (`accessreport`) | Distinct. Lane d is the only lane that adds a screen |
| `scripts/airgap_check.py` | **b** the docstring line directly BEFORE `:26` (`  EGRESS_BROKER / LIVE_COMMODITY_BROKER  (Theme T2) …`, i.e. after the `LIVE_*` continuation `:25`) · **a** the docstring line after `:26` · **b** `check_esign_egress` before `def check_broker_egress` (`:216`) · **a** `check_filing_egress` after `return {"BROKER": set(listed)}` (`:228`) · **f** (Tier 2) `check_modules`: a recorded branch before `elif cam not in ("mock", "none"):` (`:350`) and its `rep.add` before `rep.add("MODULE_AICAM", …` (`:369`) · **b** the `LIVE_ESIGN_PROVIDER` block before `# Theme T2: an APPROVED, active COMMODITY_BROKER record …` (`:602`) · **a** the `LIVE_FILING_ENDPOINT` block after the COMMODITY_BROKER `except` line (`:617`), before `def run` · **b** `lists.update(check_esign_egress(...))` after `lists = check_egress(env, internal, rep)` (`:622`) · **a** `lists.update(check_filing_egress(...))` after the broker line (`:623`) | Lane b inserts BEFORE each broker anchor and lane a AFTER it, so `:26`, `:216-228`, `:602-617` and `:623` stay unchanged between them. U3 adds nothing here |
| `scripts/e2e_airgap_check.py` | **a** one step-1 check after the BROKER check (`:80-82`), before the UDIN check (`:83`) · **b** one step-1 check after the UDIN check (`:83-85`), before the blank `:86` · **b** one plant after the EGRESS_CBS plant (`:92`), before `:93` · **a** one plant after the EGRESS_BROKER plant (`:97`), before `:98` · **f** (Tier 2) after the last MODULE_AICAM positive (`:142-144`), before `:145` | Distinct |
| `docs/DEPLOYMENT-AIR-GAPPED.md` | **b** one row after "Commodity brokers" (`:22`) · **a** one row after "Core-banking write-back" (`:24`) · **f** the "AI CAM module" row in place (`:31`) · U3 f the "Fonts" row (`:35`) | Distinct |
| `docs/INTEGRATIONS.md` | U3 d the AA row (`:254`), after `:262`, `:284-292` · U3 c one paragraph after `:327` · U2 d (through the integrator) after `:359-360` · **e** (later) one §2d-P row after `:383`, one paragraph after `:394`, an append to U3 e's `#### 2d-W` · U3 e `#### 2d-W` before `### 2e.` (`:401`) · U3 a `:407`, after `:424`, `:434` (Tier 2) · **a** `#### 2f-F. Charge filings …` before `### Wired adapter: Auto-scoring PD calibration` (`:663`) · **b** `### 2i. An e-sign / e-stamp provider …` before `### Outbound read: Power BI` (`:846`) · U3 b one sentence after `` `scope: OWN_BOOK`). `` (`:864`) | Distinct. There is no §2i on the cut; lane b's is the only one, and lane a's section sits inside §2f |
| `config/base-posture/in-force.d/` | each lane adds ONLY its own `u4-<x>.json`: **a** `u4-a.json` · **b** `u4-b.json` · **c** `u4-c.json` · **d** `u4-d.json` · **e** `u4-e.json`; lane f adds none. U3 lanes add `u3-<x>.json` | A stale entry (a cut tier's seed still declared) fails `e2e_base_posture` |
| `docs/DEPLOYMENT-HA-DR.md` (the INTEGRATOR's) | proposed rows only, in handoff §9: **a** the live-filing invariant, its key and `charge-filing-sweep` · **b** the open-request invariant, `esign-document` / `esign-request` and `esign-refresh-sweep` (Tier 2) · **c** `guarantee-cover`, `report-request` · **d** after `:124` (invariant) and `:215` (key map) · **e** after `:157` and `:238` | The integrator applies every row (U3's too) in one commit |
| `CLAUDE.md` (the INTEGRATOR's) | proposed bullets, each after the bullet named: **a** after "The core banking system is written to only through the CBS outbox…" · **b** after "A Murabaha's commodity is bought and sold only through the broker adapter…" · **c** one after "Ratings pin their calibration" and one after "A third-party report finding is a quote on a page" · **d** after "Sign-in is governed, audited and capped; an API client is a SERVICE principal on the same codec" · **e** two after U3 e's wire-mapping bullet (which follows U2 d's, after "The hub's domains are a governed master, not code") · **f** appended inside "Untrusted text reaches a model only fenced…", after "`provider: none` is unchanged (nothing screened, nothing flagged)." · U3 b after "Report datasets read owners, within the reader's scope, in one currency" · U3 a / c / d / e / f as the U3 common brief says | Every anchor is distinct |

### Files no lane edits

The integrator edits these, if needed:
- `CLAUDE.md`; `.github/workflows/*`; the root `pom.xml`;
- every service's `application.yml`, the gateway's included (read a new property through an `@Value` default);
- `scripts/run-all.sh`, `stop-all.sh`, every `docker-compose*.yml`, `modules/ai-cam/cps-run.sh`;
- `scripts/e2e_smoke.py`, `scripts/_ai_safety_harness.py`, `frontend/e2e/stackfree_common.mjs`, `frontend/e2e/browser_smoke.mjs` (wrap or run them, never edit them);
- `MasterSeeder.java`, `UserSeeder.java`, `RulePackSeeder.java`, `LanguageSeeder.java`, `DocumentLanguageSeeder.java`, `DecisioningSeeder.java`, `IndividualsSeeder.java`;
- `DecisionService.java`; the `requireGlobal` lines of `MasterDataService.java`;
- `docs/DEPLOYMENT-HA-DR.md` (propose rows in handoff §9);
- `PromptNormaliser.java` (`PREFIXES`, `VERSION`), `TranslationGlossary.java`, `CassetteStore.java`;
- `scripts/check_client_content.py`, `scripts/client_content_policy.json`;
- `config/base-posture/` beyond your own `in-force.d` file; `scripts/e2e_base_posture.py` (U3 a and f edit it; no U4 lane does);
- `docs/OVERLAYS.md`; `docs/FEATURE-COVERAGE.md` (U3 lane c owns it in U3; U4 lanes propose rows in handoff §9);
- `config-service/src/main/resources/i18n/*` and `frontend/scripts/i18n-pinned-labels.json`.

Released to lanes this week, though the U3 common brief kept them with the integrator: `airgap_check.py`, `e2e_airgap_check.py` and `DEPLOYMENT-AIR-GAPPED.md` (a, b, f at the anchors above, because two new outbound paths need them); `e2e_ai_safety_boundary.py` (f, never `INVENTORY`); `screen-loaders.ts`, `workbenches.ts`, `case-stages.ts` (d); `docs/HTTP-CLIENT-INVENTORY.md` (regenerated by a, b, d).

### Migration claims

Each lane owns ten numbers on every service. Floors at `cd91fc72`, equal on both lines (Flyway's numeric order, checked by script): config `V2.290`, copilot `V1.120`, counterparty `V109.390`, decision `V99.8.450`, limit `V2.410`, origination `V106.390`, portfolio `V1.281`, risk `V109.120`, workflow `V1.310`. U2 lane a added none. Beside you, the U3 claims are: a origination `V106.460`–`469` (none expected); b 470–479 (none); c portfolio / decision 480–489 (none expected); d counterparty `V109.490`, `V109.491`, origination `V106.490`; e counterparty `V109.500`; f none. U2 lane d takes none.

| Lane | Service | Versions (each with its PostgreSQL twin) | Above |
|---|---|---|---|
| a | decision | `V99.8.520__u4a_charge_filings.sql` | floor `V99.8.450`, U3 c's `V99.8.480`–`489` |
| a | origination | 520–529 reserved, unused | — |
| b | decision | `V99.8.530__u4b_esign_requests.sql`; Tier 2 `V99.8.531__u4b_estamp_requests.sql` | lane a's `V99.8.520` |
| c | origination | `V106.540__u4c_facility_guarantee_covers.sql`, `V106.541__u4c_third_party_report_requests.sql`; Tier 2 `V106.542__u4c_report_request_link.sql` | floor `V106.390`, U3 a's 460s, U3 d's `V106.490`, lane a's unused 520s |
| c | risk | 540–549 unused (the cover pin is a key of `score_breakdown`) | — |
| d | config | `V2.550__u4d_user_admin_changes.sql`, `V2.551__u4d_login_lifecycle.sql`; Tier 2 `V2.552__u4d_access_review.sql` | floor `V2.290` (no U3 lane writes config) |
| e | counterparty | Tier 2 `V109.560__u4e_individual_bureau.sql` | floor `V109.390`, U3 d's `V109.490` / `491`, U3 e's `V109.500` |
| f | — | none (570–579 unused) | — |

Every claim is unique and strictly above its floor and every U3 claim on the same service, on both lines.
- **The week merges as ONE pull request** (lane e's PR may be later), regressed on a FRESH `HELIX_DATA_DIR`. Lane b's decision `V99.8.530`/`531` sort above lane a's `V99.8.520`: a store that applied lane b's first refuses lane a's (`out-of-order` false, `validate-on-migrate` true), so the integrator merges a before b and never reuses a lane's data directory.
- All U4 versions sort above every U3 version on the same service, so the U4 PR after the U3 PR is safe. Lane e's `V109.560` is above U3's counterparty `V109.500` even in a later PR.
- An unused number is lost.

### Config seeder order

`@Order(` grepped under `config-service/src/main/java` at `cd91fc72`: in use 20–37, 40, 42, 43 and 60; 38, 39 and 41 reserved and unused (U2 a, b, d); U3 holds 44–49 (44 a unused, 45 b unused, 46 c, 47 d, 48 e, 49 f). U4 takes 50–55 in lane order: each is unique and above every order in use or claimed below 60, so `FacilityTypeRegistry`'s 60 still runs after them.

| Order | Seeder | Lane |
|---|---|---|
| 50 | `ChargeFilingSeeder` (the `CHARGE_FILING_FAILED` / `CHARGE_FILING_OVERDUE` `EMAIL_TEMPLATE` and `NOTIFICATION_ROUTE` records only; no endpoint, no rule) | a |
| 51 | `EsignSeeder` (`ESIGN_POLICY/DEFAULT`: global, `enabled: false`, illustrative; no provider) | b |
| 52 | `GuaranteeVendorSeeder` (one invented, global, inactive, illustrative `GUARANTEE_SCHEME`) | c |
| 53 | `UserAdminSeeder` (`ACTOR_ROLE/system.user-admin`, declared SERVICE, read-only) | d |
| 54 | `IndiaAdaptersSeeder` (Tier 2: `EXTERNAL_DATA_DOMAIN IN_CONSUMER_BUREAU`, an unapproved stub provider and its routing; Tier 4: unapproved, illustrative reference providers) | e |
| 55 | reserved, unused (no master, no seed) | f |

Copy the pattern of `CommitteeMeetingSeeder.java` (`@Order(43)`, each payload run through its policy's `problems` before `seedIfAbsent`).

### Scope overlaps

Each has one owner; the other lane does not build it.
- **Egress channels (a, b).** `FILING` is lane a's, `ESIGN` lane b's. Neither touches the other's boot property, env var (`HELIX_FILING_EGRESS_ALLOWED_HOSTS` / `HELIX_ESIGN_EGRESS_ALLOWED_HOSTS`), `bootKey` case or air-gap check. The `LLM_EGRESS_ALLOWLIST` validator already accepts any `Channel.values()`; lane a's javadoc touch-up there is the file's only edit.
- **The CAD documents (a, b).** Lane a owns charge filings (`Perfection.tsx`'s deal tab); lane b owns signing and stamping of generated documents (`Execution.tsx`, `DocumentExecutionService`'s two new methods). Lane a does not edit `PerfectionService`, `CadService` or `DocumentExecutionService`.
- **The agency masters (a, c).** Lane c alone adds the optional `empanelment` block to `CHARGE_AGENCY` / `VALUATION_AGENCY` and changes no seed; lane a neither reads nor edits them (a registry endpoint is its own `FILING_ENDPOINT`).
- **The external data hub (e).** Lane e is the only U4 editor of the hub, after U3 d and e are integrated. No other U4 lane calls a provider.
- **Authentication (d; U3 a).** Lane d edits config-service's sign-in code only; U3 a owns the gateway filter and helix-auth `ApiClientScopes`. Lane d changes nothing in the gateway.
- **The AI screen (f).** Only lane f touches helix-common `llm/` safety code, the AI safety suites and `modules/ai-cam`. Lane f does not edit `LlmEgressPolicy.java` (lanes a and b own its channel additions). Its clean-corpus scan globs `config-service/src/main/resources/i18n/*.json`, so after the merge it also scans U3 lane f's Hindi clause texts (`doc-clause-text-hi.json`), which are not on `<cut>`; a rule that flags one is narrowed on lane f's fix branch, never by excluding the file.
- **Personal data.** Lane e declares its two categories in `CounterpartyPersonalData.java` after U3 d's entry, as local constants (`DataProtectionSeeds.java` stays U3 d's). Every other lane states in its handoff §3 whether a new table holds borrower-side personal data and, if it does, names the catalog entry it proposes.
- **Masters catalogue.** New types: a `FILING_ENDPOINT`, `CHARGE_FILING_RULE` (authored only); b `ESIGN_PROVIDER` (authored only), `ESIGN_POLICY` (seeded); c `GUARANTEE_SCHEME` (seeded). d, e and f add no type. Each lane names in its handoff §7 every type its seeder writes.

### Generated files

- `docs/HTTP-CLIENT-INVENTORY.md`: lanes a, b and d each regenerate it on their branch (`python3 scripts/gen_http_client_inventory.py`) for their one new client, and `--check` passes. Every other lane leaves it as on the cut, and `--check` passes. At the merge the integrator takes either side and re-runs the generator.
- `sbom/`: U3 lane f regenerates it (fonts); it is NOT on `<cut>`. No U4 lane edits `sbom/` or `scripts/ai_bom.py` (lane f's AI-BOM label fix is a written follow-up: reconciliation item 17). The integrator regenerates once after U3 f is merged and checks the U4 merge leaves it current. No U4 lane changes a dependency or a font. Lane f may change an AI CAM module template (its brief, item 10); it lists each in handoff §9 and the integrator's one regeneration covers it. Any other lane that must change one says so in handoff §9.

### Merged regression

The integrator runs it on a FRESH `HELIX_DATA_DIR`: U3 and U4 migrations interleave with any single lane's database, so a lane's data directory cannot be reused.

## Verification before handoff (all required; say plainly what did not run and why)

1. `mvn -DskipTests clean package` (with `-Dmaven.compiler.release=21` on the command line if the JDK is 21). Check your helix-common classes in the deployed jars with the `javap` recipe.
2. A FRESH `HELIX_DATA_DIR`, then `bash scripts/run-all.sh`. First `python3 scripts/e2e_base_posture.py --live` on the untouched stack, then `python3 scripts/run_regression.py` (full).
   - Your new suites are green, and so is every suite that was green before.
   - **The reference count** is the full regression on your cut, given in your session prompt (suites, assertions passed, 0 failed, duration). Compare against it.
   - `e2e_channel_intake_safeguards` is known to be interference-flaky: rerun it alone before calling it a failure. Run the regression alone on your stack.
   - A failure you believe is pre-existing must be shown to fail the same way on `<cut>`.
3. Frontend (any file under `frontend/`, a `Masters.tsx` entry included): `cd frontend && npm ci && npx tsc --noEmit -p . && npx vite build`; `node scripts/ui-contract-lint.mjs --strict <changed files>`; every `npm run *:selftest` (`rtl:selftest`, `i18n:selftest`, `case:selftest`, `workbench:selftest`, `screens:selftest`, `lint:selftest`); then `npm run dev` and `node e2e/browser_smoke.mjs`, `node e2e/ui_contract_sweep.mjs`, `node e2e/ui_chains.mjs` and your own browser suite.
4. Static guards: `check_migration_parity.py`, `check_http_client_timeouts.py`, `check_pinned_supply_chain.py`, `check_masters_catalogue.py`, `airgap_check.py` and `e2e_airgap_check.py`, `gen_http_client_inventory.py --check`, `check_client_content.py` (hard) and the commit-message check. Lane f also runs `e2e_llm_cassette`, `e2e_ai_safety_boundary` and the module's pytest.
5. **Mutation proofs**, one per new guard: name each in the handoff with the line reverted and the check that failed.
6. **Independent review.** A Workflow with reviewers that did not write the code (a backend lens and, if you touched the UI, a frontend lens), each followed by an adversarial verifier, plus a test-honesty lens. Fix every confirmed finding and re-run the affected suites.

## Handoff (the last commit)

Write `docs/handoff/u4-lane-<x>.md` with these sections:
1. What was built: a table of item · where · summary.
2. Commits.
3. Migrations: the versions on both lines, and the block numbers left unused (they are lost). Whether any new table holds borrower-side personal data.
4. Verification: the exact suites and counts, the regression counts and duration against the reference, the mutation proofs, and what did not run and why.
5. Independent review: findings, verdicts, fixes. Quote the anchor text of every co-edited hunk.
6. Decisions taken: the conservative defaults, and every changed output that is not byte-identical, with its reason.
7. What was cut, if anything, and what must follow (scope, anchors, assertions). Name every type your seeder writes.
8. Open questions for the owner: only those that would change an answer.
9. Proposed text for the files the integrator edits: the CLAUDE.md bullet(s) with the bullet each follows (the table above); each `docs/DEPLOYMENT-HA-DR.md` row with its section and anchor; each `requireGlobal` line; any `FEATURE-COVERAGE.md` row; any timeout-tuple entry. Quote each with its anchor.

Push it. Confirm with `git status -sb` that you are ON your branch, not detached, and fully pushed.

**Commit trailer.** Every commit carries the trailer your session prompt gives. Beyond that trailer, no model identifiers in code, comments, commits or docs.

## After the lanes (the integrator; for your information)

1. **U3 first.** U2 lane d and the U3 lanes are merged in the U3 integration (order d, e, c, a, f, then U3 b), reviewed, regressed and opened as the U3 PR. The U4 integration branch is LOCAL, cut from that tip (or from `product/base` once the U3 PR has merged), and never pushed under that name.
2. **Merge.** It fetches each pushed U4 lane branch and merges them `--no-ff` in the order **a, b, c, d, f**, then **e** when it lands:
   - **a** first: decision `V99.8.520` below lane b's, and its `FILING` hunks in `LlmEgressPolicy.java` and the air-gap files;
   - **b** second: the enum line resolved to `{ LLM, OCR, SCAN, DATA, CBS, BROKER, FILING, ESIGN }`, its air-gap hunks before the broker anchors, `V99.8.530`/`531` above a's;
   - **c**: origination `V106.540`–`542`, the rating path and (Tier 2) the charges code;
   - **d**: config `V2.550`–`552`, the sign-in code and the one new screen;
   - **f**: helix-common `llm/`, `modules/ai-cam` and the timeout block;
   - **e** (later): the hub and the individuals code, on top of U3 d and e.
   - It resolves each co-edited file at the quoted anchor text. After each merge it runs a clean build, that lane's suites and the neighbours:
     - after a: `e2e_cbs_writeback`, `e2e_commodity_murabaha`, `e2e_airgap_check`, `e2e_base_posture`;
     - after b: `e2e_doc_execution`, `e2e_doc_compare`, `e2e_document_integrity`, `e2e_bilingual_documents`, `e2e_hindi_documents`, `e2e_airgap_check`, `e2e_charge_filing` (the egress enum both lanes edit);
     - after c: `e2e_charges_schedule`, `e2e_report_intelligence`, `e2e_rating_pins`, `e2e_config_rollout`, `e2e_base_posture`;
     - after d: `e2e_login_hardening`, `e2e_client_credentials`, `e2e_auth_session`, `e2e_portal_application`, the nav selftests;
     - after f: `e2e_ai_safety_boundary` (its clean corpus now holds U3 f's Hindi clause texts), `e2e_prompt_injection`, `e2e_llm_cassette`, `e2e_cam_guardrails`, `e2e_aicam_memo`, `e2e_llm`, `e2e_cross_lingual`, `e2e_policy_library`, `e2e_hindi_documents`, `e2e_airgap_check`, the module's pytest;
     - after e: `e2e_india_adapters_1`, `e2e_connector_hub`, `e2e_aa_consent`, `e2e_individuals_screening`, `e2e_individuals_lifecycle`, `e2e_data_protection`.
3. **Full checks.** On a fresh `HELIX_DATA_DIR`: `e2e_base_posture --live` first; the full regression; the browser suites (`charge_filing_ui`, `user_admin_ui`, `rtl_ltr_parity`, the lanes' own); `e2e_postgres_profile` once (lanes a, b, c, d and e add migrations); `check_migration_parity.py`, `check_masters_catalogue.py`, `check_client_content.py` (hard); the generators (`docs/HTTP-CLIENT-INVENTORY.md`, `sbom/`); the nav selftests (one screen added, by lane d).
4. **Review and fix.** The review workflow over the merged diff, then fixes (each fix session pushes only to the branch its prompt names), then the regression again.
5. **Last commits.** The handoffs' §9 text, each with its suite case: the CLAUDE.md bullets at the anchors above; the HA-DR rows; the `requireGlobal` lines (U3 d, then a, then b); any `FEATURE-COVERAGE.md` rows.
6. **One PR to `main`** with the U4 lanes, opened once the merged regression is green (lane e in it if it has landed, else in its own later PR). After the merge, `product/base` is fast-forwarded to `main`, and every client branch merges it forward with `--no-ff` and runs its CI in client mode.

## The session prompt (the integrator fills these)

Each lane's session prompt names:
- **`<cut>`**: the full SHA of the cut commit, reachable on `origin` (for lane e, the later commit that carries U3 lane e);
- **the branch**: from the table under "The lanes";
- **the briefs**: this one and `docs/handoff/u4-brief-<x>.md`;
- **the reference green count**: the full regression on that cut (suites, assertions passed, failed, duration, and the SHA it ran on);
- **the commit trailer**, verbatim;
- **a reminder**: read both briefs before any code, never stop to ask, push only to your branch, open no pull request.

## Reconciliation record (the lane briefs were corrected to this brief)

The six U4 drafts and U3 lane b's were checked against each other and against the lanes in flight (U2 d; U3 a, c, d, e, f) for the same migration number, seeder order, anchor, new master type, egress channel, route, ProtectedAction, lock namespace, sweep and named client. No two lanes claim the same migration version, seeder order, master type, egress channel, route, ProtectedAction, lock namespace, sweep or client. The collisions and contradictions below were fixed in the lane briefs (and their co-edit records), which now say what this brief says.

1. **`MasterController.gate()`** (a, c). Both inserted directly after `ServicingPolicy.validate` (`:135`). Fix: lane c keeps `:135` (its facility package sits beside `ServicingPolicy`); lane a moves to after `CommitteeMeetingPolicy.validate` (`:162`), before `// Theme M: REPORT_SCHEDULE`. Lane b stays after `:137`.
2. **`airgap_check.py` docstring** (a, b). Both inserted after `:26`. Fix: lane a keeps after `:26`; lane b's line goes directly before it (after `:25`).
3. **`e2e_airgap_check.py` plants** (a, b). Both inserted after the EGRESS_BROKER plant (`:97`). Fix: lane a keeps `:97`; lane b's plant goes after the EGRESS_CBS plant (`:92`).
4. **`docs/INTEGRATIONS.md` numbering** (a, b). Lane b numbered its section `### 2j.` on the assumption that lane a would add `2i` at the same place; lane a's section is `#### 2f-F` before `:663`. Fix: lane b's section is `### 2i.`, alone before `:846`, and its risk text no longer orders "2i (a) then 2j (b)".
5. **The air-gap files** (a, b, f). Lanes a and b each said "if the common brief keeps these files with the integrator (as U3 did), hand the hunks over in §9". Fix: they are lane-edited this week at the anchors above, because two new outbound paths need them; lane f's `check_modules` hunks are distinct from both.
6. **`DocGenService.java`** (b; U3 f). Lane b's Tier 2 withdraw guard was conditional on U3 lane f being merged into `<cut>`, which it will not be. Fix: the condition is dropped; lane b's one hunk at `:819` is distinct from every U3 lane f anchor and is merged beside it.
7. **CLAUDE.md anchors** (a, b, d). Lane b offered "after the Murabaha bullet, or after lane a's filing bullet"; lane d named no anchor. Fix: lane b after the Murabaha bullet, lane a after the core-banking write-back bullet, lane d after the sign-in bullet.
8. **`docs/DEPLOYMENT-HA-DR.md`** (d, e). Lanes d and e edited it directly, against the U3 rule that it is the integrator's (lanes a and b already proposed). Fix: d and e propose their rows in handoff §9; lane c now proposes its two lock rows too.
9. **The timeout block** (a, f). Lane a's registration asked for "a timeout that covers the private stack", in the block lane f edits. Fix: the block is lane f's; lane a's suite fits 900 s, else it proposes a 1800 s entry in §9.
10. **`check_masters_catalogue.py`** (a, b; U3 c). Lane a left its two unseeded types off `AUTHORED_ONLY` ("only seeded types are required"), against the check's own rule and lanes b and U3 c. Fix: lane a adds both, after `AUTHORED_ONLY = {` (`:35`); lane b stays after `:36`; U3 c is expected after `:38`.
11. **`SourceSystem.java`** (a, b). Lane b's anchor was off by one (`APPLICATION_INTAKE,` is `:100`, not `:99`), and lane a's Tier 3 constant had no anchor. Fix: lane b after `:100`, lane a after `IDENTITY_REGISTRY,` (`:92`).
12. **Prefixed references** (a, b, d). Lanes a (`CF-`), b (`ESR-`) and d (`UC-`, `AR-`) planned new `"<PFX>-" +` references, which `e2e_llm_cassette` refuses unless they join `PromptNormaliser.PREFIXES` with a `VERSION` bump that re-keys every cassette and moves lane f's pinned copy; lanes c and e had already chosen numeric ids for this reason. Fix: every U4 reference is the numeric id.
13. **Masters.tsx neighbours** (a, c). Each said the other might edit the agency entries (`:63-64`). Fix: nobody does; c after `:65`, a after `:68`, b after `:75`.
14. **`DealWorkspace.tsx`** (c). Lane c expected lane a near the collateral card; lane a mounts in `Perfection.tsx`. Fix: lane c is the file's only editor.
15. **Header lines** (b, d). Lane b said the U3 common brief binds "until it is written"; lane d pointed at a scratch path for the U3 claims. Fix: both now point to this brief and the U3 common brief.
16. **`HTTP-CLIENT-INVENTORY.md`** (a). Lane a would regenerate it only "if the U4 common brief allows". Fix: lanes a, b and d regenerate on their branch; the integrator re-runs the generator at the merge.
17. **The AI-BOM label** (f; an existing guard). Lane f's Tier 3 item 14 made `scripts/ai_bom.py:108` (the `modelLabel` line of the cassette-set listing) read each cassette's `source.model` as its label (`CassetteStore` documents it so). But `e2e_airgap_check.py:251-260` reads the same `source.model` values as model identifiers and asserts that none appears in the AI-BOM; at `cd91fc72` the committed cassettes' value is a mock name, so the change fails that check. Changing the check would weaken an air-gap guard. Fix: item 14 is a written follow-up and an open question; lane f edits neither `ai_bom.py` nor `sbom/`.
18. **The clean corpus** (f; U3 f). Lane f's self-check scanned "the four `i18n/*.json` files" for false positives of its new Hindi / Arabic / French lexicon; U3 lane f adds a fifth (`doc-clause-text-hi.json`) that is not on `<cut>`. A list of four names would leave the merged tree's Hindi customer texts unscanned. Fix: the corpus is a glob, and the integrator runs `e2e_ai_safety_boundary` and `e2e_hindi_documents` after merging lane f.
19. **`DocGenService.withdraw`'s lock line** (b). Cited as `:818`; it is `:819`. Corrected (the anchor is the quoted text either way).

Verified with no change: the `ProtectedAction` anchors (`:239`, `:306`, `:312`, `:332-333`, `:437`, `:472`, `:478`); the `api.ts`, `Masters.tsx`, `screens.ts`, `DEPLOYMENT-AIR-GAPPED.md` and `run_regression.py` insertion anchors; the egress enum as the one planned same-line conflict; every migration claim and seeder order.

Left for the integrator:
- the `requireGlobal` lines (U3 d, then a, then b), proposed in the handoffs;
- the `sbom/` regeneration after U3 f and U4 f, and the HTTP client inventory after the merge;
- lane e's cut and reference count, once U3 lane e is integrated, and whether lane e joins the U4 PR or opens its own;
- whether any U4 table holding signer or guarantor names is borrower-side personal data to declare (each lane states it in handoff §3);
- the AI-BOM label question (item 17): whether a cassette's `source.model` is the label (then the air-gap check's identifier test needs another source) or an identifier (then `CassetteStore`'s doc is wrong);
- U3 lane c's `AUTHORED_ONLY` hunk, if it lands at `:36` beside lane b's (item 10; a dict, so only the order is cosmetic);
- lane b's signer records and lane d's `system.user-admin`: whether either needs a read-only-principal or personal-data entry in a file the integrator owns (each lane states it in §9).

## Your lane

Your lane's brief is `docs/handoff/u4-brief-<x>.md`. Read it in full before you start. It names your branch, block, anchors, build order and cut lines. The table under "The lanes" gives every lane's branch, block, suites and dependencies.

## Verification notes

- Adversarial pass against `product/base` at `cd91fc72` (read only). Every anchor in "Co-edited files", "Migration claims" and "Config seeder order" was re-read: `run_regression.py` (`:148`, `:156-157`, `:172`, `:269`, `:278`, `:282-283`, `:303`, `:306`, `:313-315`, `:318`, `:332`, `:336`, `:338`, `:384-385`, `:414-422`), `ProtectedAction.java` (`:237-239`, `:306`, `:312-313`, `:332-333`, `:437`, `:472`, `:478`), `MasterController.gate()` (`:135-138`, `:162-163`, `:173`), `MasterDataService.java` (`:102-112`, `:178-183`, `:239-282`, `:284`), `LlmEgressPolicy.java` (`:60-69`, `:144-153`, `:166-172`), `SourceSystem.java` (`:92`, `:100-101`, `:108`), `Masters.tsx` (`:63-65`, `:68`, `:75-76`, `:93`, `:109`, `:171-172`), `check_masters_catalogue.py` (`:3-4`, `:35-39`), `api.ts` (`:26-31`, `:244-262`, `:791`, `:811`, `:833-836`, `:879-880`, `:886-911`, `:929`, `:1974`, `:2007`, `:2414-2431`, `:4949-4960`), `screens.ts` (`:373-375`, `:394-396`), `airgap_check.py` (`:25-26`, `:216`, `:228`, `:350`, `:369`, `:602`, `:617`, `:622-623`), `e2e_airgap_check.py` (`:80-86`, `:92-93`, `:97-98`, `:142-145`), `DEPLOYMENT-AIR-GAPPED.md` (`:22`, `:24`, `:31`, `:35`), `INTEGRATIONS.md` (`:254`, `:262`, `:284-292`, `:327-329`, `:359-360`, `:375-401`, `:407`, `:424`, `:434`, `:663`, `:846`, `:864`), `DEPLOYMENT-HA-DR.md` (`:124`, `:157`, `:215`, `:238`), `MasterSeeder.java:949-953`. All say what the brief says. Seeder orders in use are exactly 20–37, 40, 42, 43, 60. The counterparty floor is `V109.390` on both lines; the U3 claims (`V109.490`/`491` U3 d, `V109.500` U3 e) are confirmed by the U3 drafts.
- Fixed: item 17 cited `scripts/ai_bom.py:106`; the line that reads a cassette's label is `:108` (`"modelLabel": src.get("modelLabel") or src.get("model-label")`), and `e2e_airgap_check.py:251-260` is the identifier check it collides with.
- Cross-checked with the lane briefs: lane f's anchors avoid `LlmEgressPolicy`, the airgap egress lists and lanes a / b's plants; no lane but f edits `AiSafetySelfCheck.java`; lane e's `api.ts` (`:879-880`), `run_regression.py` (after U3 e's entry) and `INTEGRATIONS.md` (`:383`, `:394`, U3 e's §2d-W) anchors are distinct from U3 d / e's (`:811`, `:833-836`, `:254-292`, before `:401`).
- Client-content check: no hit for the deny patterns of `scripts/client_content_policy.json` (case-sensitive); the lower-case branch identifiers are allowed. No model identifier appears.

