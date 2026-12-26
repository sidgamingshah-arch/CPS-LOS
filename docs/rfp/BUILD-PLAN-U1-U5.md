# Build plan: product/base, RFP alignment weeks U1 to U5, and the client weeks

I first prepared this plan read-only on the week-4 tip `aa72df5f` (2026-12-23). I then revised it against `product/base` at `16ad25b8`, after the relabel series. No file was changed, nothing was built and no service was started. Paths are repo-relative. `file:N` means line N at `16ad25b8`. The six relabel commits replaced lines one for one, except in `docs/PRODUCT-ROADMAP.md` and `docs/RFP-ROADMAP-PLAN.md` (`git diff --numstat 08ebe0d1..16ad25b8`). PR #53's commits after `aa72df5f` did change line counts: `a24265b1` in `scripts/dependency_audit_allow.json`, `8461f064` and `9ff1f2d7` in two `frontend/e2e` suites, and `08ebe0d1` in `CLAUDE.md` (at `:419`), `docs/API-PLATFORM.md`, `scripts/run_regression.py` (one entry added at `:249`, so every `SUITES` line after `:248` is one later than at `aa72df5f`), `scripts/airgap_check.py` (after `:384`), `docs/REVIEW-RESPONSE-2026-12-13.md` (12 lines after `:53`), the gateway and helix-auth files, helix-common's `META-INF/spring.factories` and `SecurityModeEnvironmentPostProcessor.java`, and `scripts/e2e_gateway_open_paths.py` / `e2e_gateway_path_normal_form.py`. Every anchor in those files was re-measured at `16ad25b8`.

This is the final revision. It replaces the earlier plans for this client and the branch plan's shared parts. It lives on base as `docs/rfp/BUILD-PLAN-U1-U5.md`. `docs/rfp/**` is allowlisted by the content guard (§0.4), and the plan moves to `client/ubi` with the rest of `docs/rfp` (Q2).

**What binds what.**
- The seven U1 briefs are separate files under `docs/handoff/` (§5). They name no client, because the hard guard is on from the end of U1.
- `docs/handoff/u1-brief-a.md` is NORMATIVE for every shared artefact: the overlay format and tool, the policy file and guards, the CI job, the client suite hook, `JURISDICTION_AVAILABILITY`, and the four suite names. This plan and `client/bdb/BRANCH-PLAN.md` refer to it and never restate it differently.
- `client/bdb/BRANCH-PLAN.md` keeps only what is specific to that branch: its tree, its manifest order, its deployment settings and its proof suite.

## 0. Branch model and the rules it imposes

### 0.1 Branches and topology (D5)

- **`product/base` is `main` plus commits not yet merged to it:** PR #53's, and those §0.2 lands on `product/base` directly (the relabel, this plan, a relabel fix). It returns to equal `main` once those PRs merge.
  - Week PRs target `main`, per the CLAUDE.md pull-request policy, and merge only on the owner's OK.
  - After each merge, `git fetch origin`. If `product/base` is an ancestor of `origin/main` (`git merge-base --is-ancestor origin/product/base origin/main`), fast-forward it: `git push origin origin/main:refs/heads/product/base`. Otherwise `product/base` still holds unmerged commits (PR #53's or §0.2's): open or keep their PR to `main`, and never force-push.
- **`product/base`** is the standard product.
  - Islamic finance ships off (evidence §1.3).
  - Arabic ships as it does today: `ar` is active and is never the default (D2, §1.2).
  - BH-CBB is a product jurisdiction, shipped unsigned and not in force. U1a hides it from onboarding (D1, §1.4).
  - No content is labelled with a client's name (§0.4).
- **`client/bdb`** is `product/base` plus `client/bdb/**` only.
  - Base is merged forward with `git merge --no-ff product/base` after every base merge. Never rebase, squash or cherry-pick, so base commits stay shared ancestors.
  - Nothing goes the other way: a generic fix found on a client branch is re-implemented on base and merged forward.
  - Its plan is `client/bdb/BRANCH-PLAN.md`.
- **`client/ubi`** is cut when the owner says (Q11). The same rules apply.
- **U1 working branches:**
  - Each lane branch is `claude/ubi-u1-<x>-<slug>` (the table in the common brief). It is cut from the `product/base` commit SHA that the integrator names in that lane's session prompt. There is no `u1-cut` tag.
  - The integration branch is LOCAL to the integrator and is never pushed under its own name. The integrator pushes the integrated result only to its own designated branch, and opens one PR from it to `main`.
  - A lane session and a fix session push only to the branch their prompt names.
  - A lane branch is never deployed to a shared environment (§3).

### 0.2 Order (D4)

**State** (fetched 2026-12-23, 23:30 UTC; run `git fetch` and check before relying on it):
- **PR #53 (week 4)** is open on `claude/amazing-mayer-kaCZy`, head `08ebe0d1`: the week-4 tip `aa72df5f`, then `a24265b1` (the dependency audit), two browser-suite timing fixes (`8461f064`, `9ff1f2d7`) and `08ebe0d1` (the gateway path normal form, the security-mode boot guard and the route-admin actuator pin).
- **`product/base`, pushed at `16ad25b8`.** It is PR #53's head `08ebe0d1` plus the six relabel commits (§4.0).
- **`client/bdb`, pushed at `9a43bd2f`.** It holds the three `client/bdb/**` commits (README, open questions, verbatim copies; tip `e5cce834`) and the forward merge of `product/base` at `16ad25b8`. Only `client/bdb/**` differs from base.
- **`origin/main` at `2b481fc9`** (PR #52, week 3).
- **The week-4 regression** at `aa72df5f`:
  - 240 suites, 18,989 assertions passed;
  - its one failing suite, `e2e_channel_intake_safeguards`, failed from interference by a concurrent run on the same stack, and passed 83 / 0 when rerun alone;
  - that report is not in the repository, so these figures are quoted here and are not a file to open.

**Done:**
1. Both branches were cut at the week-4 tip.
2. `client/bdb` took its copies and open questions before base rewrote anything (R3).
3. The relabel series landed on `product/base` (§4.0). Its acceptance grep prints nothing.
4. `product/base` was pushed, and merged forward into `client/bdb`.
5. The plan and the seven U1 briefs landed on `product/base` at `3633ce64`, and `client/bdb/BRANCH-PLAN.md` landed on `client/bdb` with a forward merge.
6. The six U1 lanes were launched from `3633ce64`.
7. The full regression on the relabelled tip `3633ce64` ran alone on a fresh `HELIX_DATA_DIR` after a clean build: 241 suites, 19,267 assertions passed, 0 failed (4,356 s), and every browser suite passed. No `product/base` fix commit was needed. The count was delivered to the six U1 lane sessions.
8. **U2 started early (owner: do not wait).** The four U2 lanes with no U1 dependency (b, c, e, f) were cut from the `product/base` commit that adds `docs/handoff/u2-brief-{common,b,c,e,f}.md` and this step (its code is identical to `3633ce64`; each lane's session prompt names the SHA) and run beside the U1 lanes. U2 lanes a and d start after U1 is integrated, with their own briefs. The integrator merges U1 first (one PR), then the four U2 lanes (one PR, together with a and d when they land, or a later PR for a and d with blocks above 459 if the week is split; `docs/handoff/u2-brief-common.md`).

**Remaining, in this order:**
1. **Commit the plan and briefs on `product/base`.** This file goes to `docs/rfp/BUILD-PLAN-U1-U5.md`, and the seven briefs to `docs/handoff/u1-brief-{common,a,b,c,d,e,f}.md`. Run the acceptance grep of §0.4 again: it must still print nothing, because `docs/rfp/**` is excluded and the briefs name no client. Push `product/base`.
2. **Commit `client/bdb/BRANCH-PLAN.md` on `client/bdb`**, then merge `product/base` forward again (`git fetch origin`, `git merge --no-ff origin/product/base`, then `git diff --name-only origin/product/base...HEAD | grep -v '^client/bdb/'` must print nothing) and push.
3. **The integrator names the cut SHA** (the `product/base` tip after step 1) in every U1 lane session prompt (§6), and the U1 lanes run (§5). The relabel is already on that tip, so it never collides with a lane. The lanes do not wait for PR #53 or the relabel to reach `main`.
4. **Run the full regression on the relabelled tip** (`run_regression.py` on a fresh `HELIX_DATA_DIR`, run alone on its stack; `clean` build, because helix-common was touched), beside the lanes. Record the green count in the lanes' sessions. A failure the relabel caused is fixed on `product/base` and each lane merges that commit.
5. **PRs to `main`, each merged only on the owner's OK:** PR #53 first; then one PR from `product/base` carrying the relabel and this plan. After each merge, fast-forward `product/base` to `origin/main` when it is behind, and merge forward into `client/bdb`.
6. **Local integration** (the common brief, "After the lanes"): merge the lanes, run the checks, review, fix. Its LAST commit turns the content guard hard: CI drops `--report`, and `check_client_content.py` must report zero hits outside the allowlist. From then on a hit fails every PR.
7. **One PR to `main`.** Merge it on the owner's OK, fast-forward `product/base`, and merge forward into `client/bdb`.
8. **The client weeks run beside U2 (§4.6):**
   - `client/bdb` authors its overlay manifest and proof suite (`client/bdb/BRANCH-PLAN.md`);
   - `client/ubi` (C1) is cut and authored.

   The U1 gate checks no client overlay, because none exists yet.

### 0.3 Rules

- **R1. A client is data, never code.**
  - **Format and tool.** There is ONE overlay format, `helix.overlay/1`, and ONE tool, `scripts/apply_overlay.py`, built in U1a and specified in `docs/handoff/u1-brief-a.md` item 11.
  - **Where overlays live.**
    - A generic overlay lives on base under `config/overlays/<name>/` (the demo posture). The synthetic proof fixture lives under `scripts/fixtures/overlay_synthetic/`.
    - A client overlay lives only on its client branch, at `client/<name>/overlay/manifest.json`, with any content it applies under `client/<name>/overlay/content/`.
  - **How the tool applies them.**
    - It uses only governed public APIs: maker-checker masters, dual-signed rule packs, preview-acks, FX proposals, the default-language switch, and a module's settings API.
    - Each person runs their own role under their own identity. Each role names the authority it needs (brief a, item 11, "Roles").
  - **No client switch.** Nothing in Java, TS or Python branches on a client name.
- **R2. A client branch adds no migration, no seeder and no code.**
  - **Where schema and seeds go.** All of them land on base, so seed content is identical on every branch.
  - **Why no client migration.** A client migration above base's floor would burn the space beneath it on that client's deployments. With `validate-on-migrate` true and `out-of-order` false, base's next migration would then be a hard startup failure there.
  - **How this is enforced.** `check_overlay_thin.py` (U1a) fails a client branch whose diff against `product/base` touches anything outside `client/<name>/`, or adds a `.java`, `.sql`, `.ts`, `.tsx`, `.css`, `.yml` or `.yaml` file inside it.
- **R3. A deletion or a rewrite on base reaches every client at its next forward merge.**
  - Before base deletes or rewrites a file a client still needs, the client branch copies it, byte for byte, to `client/<name>/docs/<path>`: the source path with its leading `docs/` dropped. For example, `docs/PRODUCT-ROADMAP.md` becomes `client/bdb/docs/PRODUCT-ROADMAP.md`, and `config/perf/targets.json` becomes `client/bdb/docs/config/perf/targets.json`. Only then does base change it.
  - This covers the relabel series (done; §7 lists the copies), the `docs/rfp` move at the `client/ubi` cut, and any later neutralisation.
- **R4. The contract is the regression.**
  - **On base:**
    - `scripts/run_regression.py` on a FRESH `HELIX_DATA_DIR`. Seeders are absent-only, so an old directory hides posture changes.
    - The CI static checks.
  - **On a client branch:**
    - the same, plus the suites in `client/<name>/regression.json` (U1a's hook);
    - once the overlay exists, `apply_overlay.py --check` against a stack the overlay has been applied to.

### 0.4 The content guard (D6)

**One policy file:** `scripts/client_content_policy.json`. Lane a creates it. Its shape is in brief a item 1; the brief cannot hold the client labels, so the literal deny entries and the note are here:

```json
{
  "contract": "helix.content-policy/1",
  "deny": [
    {"pattern": "\\bBDB\\b", "why": "client label; case-sensitive, so lower-case branch refs such as claude/bdb-* (identifiers) do not match"},
    {"pattern": "\\bUBI\\b", "why": "client label; case-sensitive"}
  ],
  "ownerSupplied": {
    "legalNames": [],
    "domains": [],
    "note": "Exact legal names and e-mail / web domains, added by the owner (Q3). Each is matched case-sensitively as a whole phrase. Never a short word: 'Union Bank' is a fixture name at scripts/e2e_icr_country_review.py:268, e2e_syndication.py:76 and e2e_syndication_im.py:203."
  },
  "excludeLines": [
    "data:[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+;base64,",
    "[A-Za-z0-9+/]{200,}",
    "\"integrity\": \"sha(256|384|512)-[A-Za-z0-9+/=]+\""
  ],
  "allow": [
    "<62 rows {\"path\": \"<exact path>\", \"why\": \"applied migration: name and checksum immutable\"}>",
    {"path": "regression-reports/**", "why": "recorded runs"},
    {"path": "docs/handoff/*-perf/report.json", "why": "recorded runs"},
    {"path": "docs/rfp/**", "why": "one bank's RFP material; allowed until its client branch holds it"},
    {"path": "scripts/client_content_policy.json", "why": "this file"}
  ]
}
```

**Why three line exclusions.** At `16ad25b8` a case-sensitive label occurs as a SUBSTRING only inside encodings, never as a whole word:
- `docs/helix-pitch-demo-standalone.html:175-193`: 19 `data:` URI lines, 18 of which hold a label substring;
- `docs/demo-case/offline/helix-demo-app.html:35`: the base64 recording inside `<script id="helix-recording" type="application/octet-stream">`. It is not a `data:` URI, and a `^…$` anchored pattern would not skip it, so the 200-run pattern is unanchored;
- `frontend/package-lock.json`: one `"integrity": "sha512-…"` line.

A regenerated encoding could turn a substring into a whole word, and the exclusions keep that from failing CI. `modules/autoscoring` holds `SUBINV` identifiers; those never match a whole-word pattern and need no exclusion.

**The pinned migration allowlist.** These are the 31 SQLite migrations that name a client label or Bahrain, and their 31 twins. 30 of them carry the case-sensitive token on both lines (`git grep -lwI -e BDB -e UBI -- '*/db/migration/*'` lists 30, and the same for `migration-postgres`). `V109.180__u_external_data_subject` names Bahrain only.

| Service | Versions |
|---|---|
| config-service | V2.160, V2.190, V2.230, V2.290 |
| counterparty-service | V109.180, V109.240, V109.300, V109.301 |
| decision-service | V99.8.110, V99.8.150, V99.8.160, V99.8.210, V99.8.220, V99.8.250, V99.8.260, V99.8.270, V99.8.271, V99.8.272, V99.8.273, V99.8.274, V99.8.290, V99.8.310, V99.8.311, V99.8.312, V99.8.330 |
| limit-service | V2.270 |
| origination-service | V106.110, V106.270, V106.310 |
| workflow-service | V1.250, V1.310 |

The policy pins these exact paths, so a new migration naming a client is a hit, and so is a renamed applied one. `V99.8.110__bdb_reason_codes_auto_decisions.sql` and `V106.110__bdb_scheme_eligibility.sql` carry the label in lower case after an underscore. They never match, and they are pinned anyway.

**What the check does** (`scripts/check_client_content.py`). Rules (a) and (b), client mode, mode detection, the exit codes and the 13 selftest plants are specified in brief a item 2. In short:
- base mode fails a top-level `client/` directory, and any deny hit outside the allowlist;
- client mode (`--ref client/<name>`) skips `client/<name>/` and holds the rest of the tree to the base rule;
- `--report` exits 0 during U1, and the integrator removes it in U1's last commit.

**State after the relabel.** At `16ad25b8`, case-sensitive whole-word hits remain only in allowlisted places:
- the 30 + 30 pinned migrations;
- `regression-reports/**`;
- the two `docs/handoff/*-perf/report.json`;
- `docs/rfp/UBI-AI-UNDERWRITING-SCORECARD.md`.

The acceptance command printed nothing:

```
git grep -nwI -e BDB -e UBI -- . ':!*/db/migration/*' ':!*/db/migration-postgres/*' ':!regression-reports' ':!docs/handoff/*-perf/report.json' ':!docs/rfp'
```

Before the relabel, at `aa72df5f`, case-sensitive whole-word `BDB` alone matched 153 text files (308 lines) outside the migrations, `regression-reports/` and the two perf reports, and `UBI` also occurred outside `docs/rfp/` at `docs/PRODUCT-ROADMAP.md:6-7` and `:171`.

**Not on the deny list.**
- Jurisdiction words: Bahrain, BH-CBB, CBB, BHD, India, IN-RBI. BH-CBB is a product jurisdiction (D1).
- Product names a client may also use. `ICON` is a FinExtract template name (Q4).

## 1. Standing (re-scored on the verified evidence)

The scorecard (`docs/rfp/UBI-AI-UNDERWRITING-SCORECARD.md`) was re-scored on main `95dccaf`. Its §5 listed week-2 lanes a–e as not counted. They are merged now, and weeks 3–4 have merged on top.

| Item | Scorecard | Now (verified) | Movement |
|---|---|---|---|
| Modules M01–M20 | 10 Comply · 7 C/P · 3 Partial · 0 Not comply | same categories | Evidence strengthened: M03 has individuals (Theme P); M20 has Excel / Print export and report datasets (Theme M) |
| X.2 demo risks | 4 Strong · 2 Medium · 0 Gap | same | none |
| Demo parts | A 3.5/4 · B 6/8 · C 3.5/4 · D 4/4 · E 3.5/4 · F 2.25/3 · G 2/3 | F ≈ 2.5/3; others same | F gains from the load-suite reference PASS, the `deploy/aws` Terraform reference and the module single-writer guard |
| Demo total | ≈ 24.75 | ≈ 25.0 | +0.25 |
| Product marks | ≈ 29 of 35 (27.5–30.5) | ≈ 29.25 | Includes the approach paper at its 4.25 potential. It is **0 until written** (client/ubi, C1) |
| Credentials | ≈ 41 of 65 | unchanged | Not product work |

**Modules by standing:**
- **C/P:** M01 branch portal / origination, M02 documents, M03 borrower DD, M05 spreading / projection validation, M06 pricing / charges, M12 ICON rating, M16 document AI.
- **Partial:** M11 vendor reports, M14 industry / company / value-chain, M18 external data connectors.
- **Comply:** M04, M07, M08, M09, M10, M13, M15, M17, M19, M20.

**Headline items, by value:**
1. The approach paper (4.25 marks, C1).
2. The renewal ES pack: assessment, projection validation, prior conditions, conduct.
3. AI CAM guardrails (the X.2 "AI says something wrong" risk).
4. Org hierarchy and scoped reads.
5. India data adapters and AA consent.
6. Vendor empanelment.
7. External and industry intelligence.

### 1.1 Gaps the code already meets (re-scoped; each verified)

| First plan's item | What the code already has | Re-scoped to |
|---|---|---|
| U2c Indic script detection | helix-common `LanguageDetector.java:83-105` already covers Devanagari, Bengali, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada and Malayalam | No detector work. Only the missing glossary pairs, the OCR languages and an accuracy suite |
| U2c glossary | `TRANSLATION_GLOSSARY` seeds `hi-en`, `en-hi`, `mr-en`, `ar-en` and `en-ar` (`MasterSeeder.java:851-858`) | Add the missing pairs `ta`/`bn`/`te`/`gu`/`kn`/`ml`/`pa`/`or` ↔ `en`, inactive |
| U2c local OCR | origination `TextExtractionService.java:49-60`: provider `none` \| `tesseract` \| `http`; the tesseract command at `:58-60`, selected at `:138`; the command line at `:162` passes no `-l` | A governed tesseract language list (`-l`) and a scanned-document accuracy suite |
| U3a CAPTCHA | helix-common `portal/captcha/{BuiltinCaptchaVerifier,CaptchaGate,CaptchaVerifier}.java` exist | Wire the existing `CaptchaGate` into the new portal application flow |
| U2d PAN | `IndividualIdentityPolicySchema.java:423` already lists PAN ("Permanent Account Number (India)", IN) | A PAN verification domain with an unapproved provider, plus CKYC. The ID type is not re-added |
| U3e / U4e connectors | `ExternalDataDomains.java:14-40` defines MCA, CIBIL, CRILC, GSTN, AA, LITIGATION, RATING and NEWS | Provider wire mappings and provider records only. No new domain, no new connector |
| U4e real-time sanctions | `SCREENING_RT` is seeded (`MasterSeeder.java:1085`) | A wire mapping onto `SCREENING_RT` |
| U3b vendor panel | `VALUATION_AGENCY` ARGUS_VALUERS `empanelled` (`MasterSeeder.java:430`); `CHARGE_AGENCY` MCA_ROC for IN-RBI (`:431`) and EIRC (`:432`) | Extend those two masters (period, rotation, suspension) in U4c. No `VENDOR_PANEL` |
| U4b UDIN | `CertificateCheck.java:42-48` has providers `none` \| `stub` (`NoProvider` `:138`, `ContractStub` `:162`), with no `http` provider | An `http` provider and its egress record only (U2c) |

**Genuine gaps kept:**
- **Org hierarchy.** There is no branch code and no `ORG_UNIT`; there is only `USER_HIERARCHY` at `MasterSeeder.java:184-193`.
- **User administration** (joiner / mover / leaver).

### 1.2 Arabic as shipped (D2)

- `LanguageSeeder.java:60` seeds `en` as the default. `:61-62` seeds `ar` active, and `:65-67` seeds its 7 `UI_TRANSLATION` namespaces active.
- `DocumentLanguageSeeder.java:75-76` seeds `DOCUMENT_LANGUAGE/ar` with `active:false`, so no customer document is bilingual until a bank activates it.
- `docs/ARABIC-RTL.md:32` ("Shipped: en (default) and ar (rtl, ARABIC)") stays as it is.
- The default moves only through the governed default switch (`LanguageDefaultSwitchController.java:34` request, `:40` approve).
- Whether base should stop offering `ar` is owner question Q1, with its full cost.

### 1.3 Islamic finance ships off (evidence)

- **`FACILITY_TYPE`.** It excludes MURABAHA / IJARA / MUSHARAKA (`MasterSeeder.java:1599-1612`, comment `:1601-1603`). The Islamic types exist only as `FACILITY_MASTER` records (`:397-399`) and as Sharia CP checklist items (`:633-648`), which nothing offers on a deal.
- **No `SHARIA_BOARD` grant is seeded.** A grep for SHARIA in the seed directory finds only the CP-SHARIA checklist items (`:637`, `:643`, `:648`). Without that grant no opinion can be cast.
- **No `COMMODITY_BROKER` record is seeded.** `CommodityBrokerRegistry.java:73` counts a broker only when it is `approved` and active, so no Murabaha trade can be ordered.
- **The jurisdiction content is not loaded.** `config/jurisdiction-packs/BH-CBB/islamic-finance.json:1-6` says `illustrative:true` and `loaded:false` ("NOT loaded by any seeder and NOT active"). Its `packs[]` are WORKFLOW_DEFINITION `INSERT_STAGE`, PRICING `ADD_BLOCK` and CAPITAL_SA `ADD_BLOCK`. Its `masters[]` are CODE_VALUE and SHARIA_REVIEW_POLICY. It is read only by `scripts/_islamic_fixture.py:401` and `scripts/e2e_islamic_finance.py:118`.
- **The BH-CBB packs are unsigned and inactive** (`RulePackSeeder.java:174`).

### 1.4 BH-CBB on base (D1)

BH-CBB is a product jurisdiction. Everything below stays byte-identical on every branch:
- its seeders;
- the 16 unsigned, inactive `cbb_*_illustrative` packs (`RulePackSeeder.java:174`);
- the `BH_*` external-data domains (`MasterSeeder.java:1088`, `:1097`, `:1106`), whose providers are seeded `approved: false` (`:1131`);
- `config/jurisdiction-packs/BH-CBB/data-protection.json` (contract `helix.jurisdiction-pack.data-protection/1`, 11 records).

One change is made, and one fact is recorded:
- **U1a hides it from onboarding.** The profile is active: `RulePackSeeder.java:204-222` sets no `active`, and `JurisdictionProfile.java:73-74` defaults it to true. `frontend/src/pages/onboarding-shared.tsx:15` hides only AE-CBUAE.
- **No reporting pack ships.** The profile names `cbb_returns_illustrative` (`RulePackSeeder.java:222`), and nothing seeds it. `docs/JURISDICTION-PACK-BH-CBB.md:17` already lists the reporting pack as something the bank supplies, so the relabel series added no sentence.

## 2. Themes

Locale key:
- **G:** generic.
- **IN:** India-specific; ships inactive on base.
- **C:** client-specific; on that client's branch only.

| Theme | Gap rows | Governed data (masters / packs, never a code branch) | Services | Proving suite(s) | Locale | Lane |
|---|---|---|---|---|---|---|
| UB1 Base posture, guards and overlays | the client-content guard; the thin-overlay guard; the client suite hook; BH-CBB hidden at onboarding; the reason-text language trap; the overlay tool | `scripts/client_content_policy.json`; `JURISDICTION_AVAILABILITY`; `helix.overlay/1` manifests | config, scripts, CI, frontend | `e2e_base_posture`, `e2e_jurisdiction_availability`, `e2e_reason_text_languages`, `e2e_overlay_applier` | G | U1a |
| UB2 Renewal ES pack | assessment in the ES; projection validation; prior-condition compliance; conduct in the proposal; a generic renewal case | `PROPOSAL_FORMAT/RENEWAL_CAM`; `PROJECTION_VALIDATION_POLICY` | decision, risk, config, helix-common, modules/ai-cam | `e2e_renewal_pack`, `e2e_projection_validation`, `e2e_aicam_memo` (updated) | G | U1b, U1c |
| UB3 AI CAM guardrails and model lane | import screening; figure attribution; the module's LLM egress; the D5a model lane; injection depth | `NARRATIVE_METRIC_TERMS`; module env `CAM_LLM_EGRESS_ALLOWED_HOSTS`; the peer benchmark stays ON (D-22), and a client turns it off as an overlay `module-setting` | decision, helix-common, modules/ai-cam | `e2e_cam_guardrails`; later `e2e_aicam_model_lane` | G | U1d, U4f |
| UB4 Honest small fixes | reason-code pickers; the masters catalogue; company intel on the hub; the EWS data gap | existing `DECLINE_REASON` / `RETURN_REASON` / `AMENDMENT_REASON`; `EWS_TRIGGER/RATIO_DATA_GAP` (seeded disabled) | frontend, decision, portfolio, config, CI | `e2e_ews_data_gap`, `e2e_company_intelligence` (extended), `frontend/e2e/reason_code_ui.mjs` | G | U1e |
| UB5 Org hierarchy, scoped reads, user admin | branch / region / zone; branch-scoped routing and rollups; unit-scoped reads; user administration | `ORG_STRUCTURE`, `ORG_UNIT`, ACTOR_ROLE `orgUnit`, NOMENCLATURE for the level names | config, origination, counterparty, decision, workflow, portfolio | `e2e_org_hierarchy`, `e2e_org_routing`, `e2e_unit_scoped_reads`, `e2e_user_admin` | G | U1f, U2a, U3b, U4d |
| UB6 Document AI depth | the missing Indic glossary pairs; OCR languages; scanned accuracy; UDIN over http; image forensics | `TRANSLATION_GLOSSARY` pairs (inactive); `OCR_LANGUAGES` record; UDIN provider config and its SCAN egress record | origination, helix-common `lang/` and `dms/integrity` | `e2e_scanned_ocr`, `e2e_indic_documents`, `e2e_udin_verification`, `e2e_image_forensics` | G (OCR, forensics); IN (Indic, UDIN) | U2c, U5f |
| UB7 IN-RBI jurisdiction pack | IN-RBI pack review; Indian agencies; a PAN verification domain; CKYC; Hindi documents | `config/jurisdiction-packs/IN-RBI/` (unsigned drafts); `EXTERNAL_DATA_DOMAIN` PAN_VERIFY / CKYC with unapproved providers; LANGUAGE `hi` inactive | config, counterparty, decision (docgen), frontend | `e2e_in_rbi_pack`, `e2e_pan_ckyc_domains`, `e2e_hindi_documents` | IN | U2d, U3f |
| UB8 Charges and guarantee schemes | a charges schedule; MSME guarantee cover | `CHARGE_SCHEDULE`, `TAX_RATE`, a new optional clause key `DOC_CLAUSE_TEXT en:charges_schedule` absent from every shipped template; `GUARANTEE_SCHEME`; the LGD pack cover key | decision, risk, origination, config | `e2e_charges_schedule` (its own golden), `e2e_guarantee_schemes` | G (charges); IN (scheme content) | U2e, U4c |
| UB9 Committee meetings | agenda, attendance, minutes | `COMMITTEE_MEETING_POLICY` (the quorum source stays DOA) | decision, workflow, frontend | `e2e_committee_meetings` | G | U2f |
| UB10 Customer self-service application | the portal application | `CHANNEL_INTAKE_POLICY/PORTAL` (shipped OFF); the existing `CaptchaGate` | origination intake, counterparty, frontend portal | `e2e_portal_application` | G | U3a |
| UB11 Vendor empanelment | the vendor panel | `VALUATION_AGENCY` / `CHARGE_AGENCY` extended (period, rotation, suspension) | origination `reports/`, config | `e2e_vendor_empanelment` | G | U4c |
| UB12 External intelligence | adverse intelligence into EWS; industry research; value chain from GST | `EWS_TRIGGER.externalDomain`; `INDUSTRY_OUTLOOK`; `OPPORTUNITY_SCORING.valueChainLeads` (OFF) | portfolio, decision, counterparty | `e2e_external_ews`, `e2e_industry_outlook`, `e2e_gst_value_chain` | G; IN (GST) | U3c |
| UB13 India data adapters, AA consent | provider wire mappings (MCA21, CIBIL, CRILC, GSTN, litigation, news, sanctions); the AA consent flow | `EXTERNAL_DATA_PROVIDER` records (unapproved), `EXTERNAL_DATA_ROUTING`, `CONSENT_RECORD`, `AA_CONSENT_POLICY` | counterparty `extdata/`, origination | `e2e_india_adapters_1`, `e2e_india_adapters_2`, `e2e_aa_consent` | IN | U3d, U3e, U4e |
| UB14 Filing and execution adapters | CERSAI / ROC charge filing; e-sign / e-stamp | `FILING_ENDPOINT` plus a `FILING` egress channel; `ESIGN_PROVIDER` | decision (CAD, docs), origination (collateral) | `e2e_charge_filing`, `e2e_esign_estamp` | IN | U4a, U4b |
| UB15 Platform evidence | module HA; K8s / Helm; sizing including the AI paths; an Auto-scoring OpenAI-compatible adapter; ISO 27001 / 42001 mapping | `config/perf/targets.json` (AI classes) | modules, deploy, scripts, docs | `e2e_module_failover`, CI `deploy-helm-static`, a perf reference run | G | U5a–c |
| UB16 Knowledge and analytics | hybrid retrieval; illustrative RBI policy content; propensity; a dashboard designer | an embedding host on the LLM channel; `DASHBOARD_DEFINITION`; an `OPPORTUNITY_SCORING` factor | decision, portfolio, frontend | `e2e_hybrid_retrieval`, `e2e_dashboard_designer`, `e2e_rm_opportunities` (extended) | G; IN (RBI content) | U5d–f |
| UB17 Deployment defaults | India literals in code (M7) | `helix.deployment.*` properties with today's literals as defaults | limit, copilot, counterparty, portfolio, decision, risk | `e2e_deployment_defaults` | G | U2b |
| client/ubi overlay | the client's ES template, configuration, rating-system / CBS rehearsal, masked case, approach paper, demo script, loan policy content, peer benchmark off, identity policy version | `client/ubi/overlay/` only | none (data, docs, runbooks) | `client/ubi/regression.json`, `apply_overlay.py --check` | C | C1 |
| client/bdb overlay | the BH-CBB activation (§7) | `client/bdb/overlay/` only | none | `client/bdb/regression.json` (`e2e_bdb_overlay`) | C | the client/bdb week |

## 3. Migration floors, blocks and seeder orders

**Floors.** Each floor is the highest version on the SQLite line. It is equal on the PostgreSQL line, and versions are ordered by Flyway's numeric rule. Do not trust `sort -V`: it misorders `V2__` against `V2.290`.

| Service | Highest (both lines) | Version form for block number N |
|---|---|---|
| config-service | V2.290 | `V2.N` |
| counterparty-service | V109.301 | `V109.N` |
| decision-service | V99.8.330 | `V99.8.N` |
| limit-service | V2.270 | `V2.N` |
| origination-service | V106.310 | `V106.N` |
| portfolio-service | V1.281 | `V1.N` |
| risk-service | V109.120 | `V109.N` |
| workflow-service | V1.310 | `V1.N` |
| copilot-service | V1.120 | `V1.N` |

**The binding floor.** decision's 330 is the highest last component, so U1 starts at 340. Every N in this plan is therefore above every floor. The modules have no Flyway directories.

**Blocks.** Each lane owns ten numbers on every service. Each lane brief states how many it expects to use.

| Week | Range | a | b | c | d | e | f |
|---|---|---|---|---|---|---|---|
| U1 | 340–399 | 340 | 350 | 360 | 370 | 380 | 390 |
| U2 | 400–459 | 400 | 410 | 420 | 430 | 440 | 450 |
| U3 | 460–519 | 460 | 470 | 480 | 490 | 500 | 510 |
| U4 | 520–579 | 520 | 530 | 540 | 550 | 560 | 570 |
| U5 | 580–639 | 580 | 590 | 600 | 610 | 620 | 630 |

**Why a week's blocks interleave safely.** Lane a's 340 sorts below lane f's 390. That is safe only because:
- a week merges into `main` as ONE PR;
- the merged regression runs on a fresh data directory;
- no shared environment ever runs a lane branch.

Never deploy a lane branch.

**An unused number is lost.** It falls below the next week's floor and can never be used.

**Every SQLite migration has its PostgreSQL twin** in `db/migration-postgres/`, with the identical version and description. `ls` both lines before claiming a version. A client branch never has a migration (R2).

**Config seeder `@Order`.** Spring runs lower orders first.
- **Taken:**
  - 20–31 (`MasterSeeder`, `UserSeeder` 20 … `ServicingSeeder` 30, `CbsWritebackSeeder` 31);
  - 60 (`FacilityTypeRegistry.java:92`).
- **`RulePackSeeder` has no `@Order`** (`RulePackSeeder.java:20-27`), so it runs after every ordered seeder. Jurisdiction profiles do not exist yet when the ordered seeders run.
- **`MasterSeeder.seedShipped`** (`:78-90`) and `MasterDataService.seedIfAbsent` (`:336`, `:354`) do NOT validate. `LanguageSeeder.seed` (`:112`) does (`:120`), and leaves a refused record absent.

**U1 claims:**

| Order | Seeder | Lane |
|---|---|---|
| 32 | `JurisdictionAvailabilitySeeder` | a |
| 33 | `RenewalPackSeeder` | b |
| 34 | `ProjectionValidationSeeder` | c |
| 35 | `NarrativeChecksSeeder` | d |
| 36 | `EwsDataGapSeeder` | e |
| 37 | `OrgStructureSeeder` | f |

Later weeks take 38 and up, in lane order.

## 4. Weeks

### 4.0 Before U1: the relabel series (done)

The integrator landed the series on `product/base` as six commits after `08ebe0d1` (PR #53's head). Every commit replaced lines one for one, except `16ad25b8`. The client's copies were already on `client/bdb` (R3, §7).

| Commit | Scope | What it landed |
|---|---|---|
| `9943fb85` | decision-service, 46 files, 112 lines replaced | Comment and doc-string labels. Two runtime strings: `ReportSourceController.java:47` `REVERSAL_BASIS` now ends "(H.4),", and `ShariaMoneyGate.java:29-30` now reads "a jurisdiction's Islamic-finance content may recommend". It also covers `decision-service/pom.xml` and `application.yml`. |
| `4b6fc2da` | helix-common, config, counterparty, origination, portfolio and workflow; 45 files, 98 lines | Comments; the seeded ASSIGNMENT_POOL description `AutoDecisionMonitoringSeeder.java:43` "(H.5)"; the `_about` of `doc-clause-text-{en,ar}.json` ("Theme O (week 4, lane c): …"). The two server refusal texts now name no country: `IndividualService.java:259` "issuingCountry is an ISO 3166 alpha-2 code (two letters)" and `:284` the same for nationality. |
| `75f54f38` | frontend, 16 files, 28 lines | `screens.ts:198` "(H.7)" and `:366` "(H.5)". The hints at `IndividualsPanel.tsx:105` and `:111` now read "ISO 3166 alpha-2, a two-letter country code", with no country example. |
| `427ac8b7` | `config/jurisdiction-packs/BH-CBB/islamic-finance.json`, 2 lines | `recommendations[]` `packType` `LIMIT` (not a rule-pack type) became `EXPOSURE_LIMITS` (`:60`), with its rationale (`:64`). limit-service reads `release_required_for_utilisation` from EXPOSURE_LIMITS (`LimitUpstreamClient.java:266`). |
| `937a7684` | scripts and configuration, 29 files, 50 lines | The `config/perf/targets.json:3` note now reads "reference response-time classes read from a bank RFP; which requirement maps to which endpoint is an open question for each bank". `e2e_smoke.py:2670` reads "(H.1-H.3)". Suite doc-strings, `run-all.sh` and the suite descriptions in `run_regression.py` are relabelled. In `e2e_arabic_notices.py`, `e2e_bilingual_documents.py` and `e2e_language_default_switch.py` only the module doc-string changed. |
| `16ad25b8` | docs, 24 files (49 lines added, 68 removed) | Labels in `CLAUDE.md`, `UI-CONTRACT.md`, `DEPLOYMENT-AWS.md` and the 17 handoffs. `docs/INTEGRATIONS.md:790` now reads "recommends the EXPOSURE_LIMITS pack's". `docs/JURISDICTION-PACK-BH-CBB.md:33` names EXPOSURE_LIMITS in all three places. `docs/PRODUCT-ROADMAP.md` was rewritten (below), and so was `docs/RFP-ROADMAP-PLAN.md`. |

**The two roadmap rewrites.**
- **`docs/RFP-ROADMAP-PLAN.md`** (339 lines). It adopts the branch plan's R3 scope as the single text.
  - The title (`:1`) is now "Roadmap batch 6 — what bank LOS RFPs ask for (2026-12), as product".
  - The source paragraph (`:3-4`) now reads "An alignment of a bank's LOS business requirements against the Helix code base".
  - No `BRD` and no `§3.` reference remains: `git grep -c -e BRD -e '§3\.' -- docs/RFP-ROADMAP-PLAN.md` prints nothing and exits 1 (`-c` prints no line for a file with no match).
  - The jurisdiction text at `:258-259` is kept: "a CBB / Bahrain pack … reused for every Bahrain bank" (D1).
  - The fast-build table keeps its branch refs, at `:302-321`. They are identifiers.
- **`docs/PRODUCT-ROADMAP.md`.**
  - The intro bullets (`:6-8`) are neutral ("what large banks now ask for in AI-assisted corporate credit RFPs").
  - D1 (`:170`) reads "for example a bank's in-house rating system".
  - `:320` reads "Batch 6 — from a bank LOS RFP (2026-12)", and `:322` "An RFP alignment turned into product".
  - No file outside `docs/rfp/` links to `docs/rfp/` any more.

**Not changed, by decision.**
- **`docs/rfp/**`** is untouched (D6). The scorecard's wording at `docs/rfp/UBI-AI-UNDERWRITING-SCORECARD.md:127`, "(with a Bahrain pack)", stays as written. It is the client's own document: it goes to `client/ubi` and is changed there if at all (Q2).
- **`frontend/src/pii.ts:28`**, "Bahrain CPR (personal number)", is kept. It is jurisdiction content mirrored by the seed (`PiiMaskingPolicy.java:45-46`), two suites (`frontend/e2e/individuals_ui.mjs:58`, `scripts/e2e_individuals_lifecycle.py:871`) and the BH_EKYC identifier label (`MasterSeeder.java:1083`) (Q15).
- **`docs/JURISDICTION-PACK-BH-CBB.md:17`** gained no sentence. Its last column already says the bank supplies "the reporting pack". The profile names `cbb_returns_illustrative` (`RulePackSeeder.java:222`), and nothing seeds it.
- **Kept verbatim:** branch refs (`claude/bdb-*`), commit SHAs, migration file names, suite names and recorded results. They are identifiers. No handoff was moved: handoffs are linked from `docs/ARABIC-RTL.md:178`, `DEPLOYMENT-AWS.md:215`, `REVIEW-RESPONSE-2026-12-13.md:167`, `scripts/_auto_decision_harness.py:10` and `frontend/scripts/i18n-unreached-texts.mjs:5`.

**Acceptance.**
- The `git grep` command in §0.4 prints nothing at `16ad25b8`.
- Each of these is empty:
  - `git grep -n 'packType LIMIT\|LIMIT draft' docs/JURISDICTION-PACK-BH-CBB.md`;
  - `git grep -n 'e.g. BH' -- counterparty-service frontend/src`;
  - `git grep -c BRD -- docs/RFP-ROADMAP-PLAN.md` (it prints nothing and exits 1).
- No migration changed: `git diff --name-only aa72df5f..16ad25b8 | grep migration` is empty.
- The full regression on the relabelled tip is §0.2 remaining step 4. I have not seen it recorded.

### 4.1 U1: foundations and the renewal ES

The briefs are the seven files listed in §5. Lanes are ordered by dependency and value.

| Lane | Scope | Services | Migrations | Suites |
|---|---|---|---|---|
| a | the content guard, thin-overlay guard, client suite hook and CI; the reason-text language fix; `JURISDICTION_AVAILABILITY`; a neutral identity-type order; the base-posture audit; the overlay tool and its proof | scripts, CI, config, helix-common, frontend | none (block 340–349) | `e2e_base_posture`, `e2e_jurisdiction_availability`, `e2e_reason_text_languages`, `e2e_overlay_applier` |
| b | renewal pack I: `cps.assessment`, `cps.prior_conditions`, `cps.projection_validation` (consumer), conduct in the proposal, `RENEWAL_CAM`, the AI CAM section map and module sections, the Kestrel renewal | decision, config, modules/ai-cam, docs/demo-case | none (block 350–359) | `e2e_renewal_pack`; `e2e_aicam_memo` updated |
| c | projection validation: the risk read, its fixed contract, `PROJECTION_VALIDATION_POLICY`, the Projections card | risk, helix-common, config, frontend | none (block 360–369) | `e2e_projection_validation` |
| d | AI CAM guardrails I: PromptSafety on import, `cps-figure-attribution/1`, the module's LLM egress check, the adversarial pack | decision, helix-common, config, modules/ai-cam, scripts | none (block 370–379) | `e2e_cam_guardrails` |
| e | honest small fixes: reason pickers, the masters catalogue check, the EWS data gap, company intel on the hub | frontend, decision, portfolio, config, CI | portfolio `V1.380` only if the EWS run must persist the state | `e2e_ews_data_gap`, `e2e_company_intelligence` (extended), `frontend/e2e/reason_code_ui.mjs` |
| f | org hierarchy I: `ORG_STRUCTURE` / `ORG_UNIT`, branch on the application and counterparty, the branch reassign gate, ACTOR_ROLE `orgUnit` | config, origination, counterparty, helix-common, frontend | origination `V106.390`, counterparty `V109.390` (plus twins) | `e2e_org_hierarchy` |

### 4.2 U2: hierarchy routing, defaults, documents, India pack, charges, committees

**Started early.** Lanes b, c, e and f run beside U1 from the U2 cut (§0.2 Done, step 8). Their briefs are `docs/handoff/u2-brief-{b,c,e,f}.md` under `docs/handoff/u2-brief-common.md`, and where a lane brief corrects a row below, the lane brief wins: lane b takes limit `V2.410` (an FX store-base record), lane c expects no migration, lane f leaves its workflow block unused. Lanes a and d get their briefs after U1 is integrated.

**U2a and the unit-scoped reads are serialised.** The reads (U3b) start only after U2a has merged, because both edit the portfolio `reports/` readers and the decision-memory / opportunity scope code. U2a owns those files in U2. U3b consumes U2a's `OrgUnits` reader.

| Lane | Scope | Services | Migration block | Suites | Depends on |
|---|---|---|---|---|---|
| a | **DoA, committee and pool by org unit; rollups.** A new closed `DealSelector` key `orgUnit` / `orgLevel`, which may only RAISE authority, like a scoped level. Workflow pools by unit. MIS, TAT and report-dataset rollups by unit, through one helix-common `OrgUnits` reader (ORG_UNIT plus ACTOR_ROLE `orgUnit`, read live, never a name rule). | helix-common, decision, workflow, portfolio, config | decision `V99.8.400`–`409`, workflow `V1.400`–`409`, portfolio `V1.400`–`409` | `e2e_org_routing`, `e2e_org_rollups` | U1f |
| b | **Deployment defaults (M7).** Each India literal becomes a `helix.deployment.*` property whose unset value is today's literal, so an unset deployment is byte-identical. The sites: `FxService.java:64` `BASE = "INR"`; `CopilotService.java:736`, `:876`; `CounterpartyService.java:307-311`; `BookCurrencyPolicy.java:47`; `PortfolioController.java:131`, `:142`, `:154`; `DecisionController.java:159`; `CompanyIntelService.java:524`; `RiskService.java:1050`, `:1171`; `RarocCaseService.java:263`; `PortfolioService.java:531`. The FX base is fixed per store: a boot over persisted rates with a different base refuses to start (`FX_BASE_MISMATCH`). | limit, copilot, counterparty, portfolio, decision, risk | none expected | `e2e_deployment_defaults` (private stack with the properties set; the shared stack unchanged) | none |
| c | **Document AI depth (re-scoped, §1.1).** The missing glossary pairs `ta`/`bn`/`te`/`gu`/`kn`/`ml`/`pa`/`or` ↔ `en`, inactive. A governed tesseract language list passed as `-l` (`TextExtractionService.java:162`). A scanned-document accuracy suite on synthetic scans. The UDIN `http` `CertificateVerifier` (`CertificateCheck.java:42-48`) with its host on the SCAN egress channel. | origination, helix-common `lang/` and `dms/integrity` | origination `V106.420`–`429` | `e2e_scanned_ocr`, `e2e_indic_documents`, `e2e_udin_verification`; `e2e_cross_lingual` unchanged | none |
| d | **IN-RBI pack review, Indian agencies, PAN verification, CKYC.** Content under `config/jurisdiction-packs/IN-RBI/`, every value with its source. New pack VERSIONS are submitted unsigned through the overlay tool, never as edits to the seeded v1 (`RulePackSeeder.java:113` `exposureLimits(0.15, 0.25, "IN")`, Q6). A `PAN_VERIFY` and a `CKYC` `EXTERNAL_DATA_DOMAIN`, each with an unapproved provider. | config (content), counterparty (data only) | none (counterparty `V109.430`–`439` reserved) | `e2e_in_rbi_pack`, `e2e_pan_ckyc_domains` | U1a |
| e | **Charges schedule.** `CHARGE_SCHEDULE` (flat / % of limit / slab, min / max, tax code) and `TAX_RATE`, computed deterministically per facility. The proposal gains a charges section, and the sanction letter gains a NEW optional clause key `DOC_CLAUSE_TEXT en:charges_schedule`. No shipped template lists that key, so `scripts/fixtures/docgen_golden_en.json` and `e2e_bilingual_documents` stay byte-identical. A new golden `scripts/fixtures/docgen_golden_charges_en.json` pins a template that does list it. A waiver is maker ≠ checker (`charge-waiver-approve`). The price of record is never touched. | helix-common, decision, config | decision `V99.8.440`–`449` | `e2e_charges_schedule` | none |
| f | **Committee meetings.** Agenda from committee-mode decisions; attendance against the route's quorum; minutes rendered deterministically from the recorded votes. An optional advisory narrative, reviewed by a person other than its requester. Secretary ≠ chair confirms. Minutes go to the DMS. New screen. | decision, workflow, frontend | decision `V99.8.450`–`459`, workflow `V1.450`–`459` | `e2e_committee_meetings`, `frontend/e2e/committee_meeting_ui.mjs` | none |

### 4.3 U3: customer, unit reads, intelligence, AA, adapters, Hindi

| Lane | Scope | Services | Migration block | Suites | Depends on |
|---|---|---|---|---|---|
| a | **Customer self-service application** through the `helix.intake/1` door as a first-party channel. The existing helix-common `CaptchaGate` / `CaptchaVerifier` are wired into the flow (`none` as shipped). Uploads are E1-scanned. The channel reads statuses only, and the bank adopts the prospect. | origination, counterparty, frontend portal | origination `V106.460`–`469` | `e2e_portal_application` | none |
| b | **`*-own-unit` read scope** beside `-bankwide` / `-own-book`: report datasets, decision memory, opportunities, deal lists. Read live through U2a's `OrgUnits`. | helix-common, portfolio, decision, origination | portfolio `V1.470`–`479` (none expected) | `e2e_unit_scoped_reads` | U2a merged |
| c | **External intelligence.** Hub-landed adverse news and litigation become EWS signals through `EWS_TRIGGER.externalDomain`. `INDUSTRY_OUTLOOK` sector notes (source, date) are quoted by F3. GSTN counterparties feed F4 value-chain leads, OFF as shipped. | portfolio, decision, counterparty | portfolio `V1.480`–`489`, decision `V99.8.480`–`489` | `e2e_external_ews`, `e2e_industry_outlook`, `e2e_gst_value_chain` | U1e |
| d | **AA consent lifecycle.** Purpose, FI types, range, frequency, handle; ACTIVE / PAUSED / REVOKED / EXPIRED. A fetch happens only inside a live consent, linked to the G3 `CONSENT_RECORD`. | counterparty, origination | counterparty `V109.490`–`499`, origination `V106.490`–`499` | `e2e_aa_consent` (stub) | none |
| e | **India adapters I** as provider wire mappings plus unapproved `EXTERNAL_DATA_PROVIDER` / `EXTERNAL_DATA_ROUTING` records on the existing MCA, CIBIL, CRILC and GSTN domains (`ExternalDataDomains.java:14-40`). Tested on `scripts/external_data_stub.py` with synthetic shapes. No real host and no credential in the repo. | counterparty `extdata/` | counterparty `V109.500`–`509` | `e2e_india_adapters_1` | none |
| f | **Hindi bilingual documents, on base** (R1 forbids code in an overlay). Every right-to-left-only site changes, and all of them are listed here. The validator (`LanguageMasterValidator.java:487-489`) accepts a left-to-right DOCUMENT_LANGUAGE that declares its script and has a bundled font. The suite (`e2e_bilingual_documents.py:422-431`) probes a language with NO bundled font instead of one that is merely LTR. The renderer (`DocGenService.java:1075-1077` filter, `:1160-1161` hard-coded `dir="rtl"`) takes `dir` from the LANGUAGE record. A Devanagari face goes in `PrintFonts.java:31-35`, `decision-service/pom.xml:88-96`, `fonts-manifest.json`, the SBOM and `airgap_check.py` FONTS. The CLAUDE.md bilingual rule is updated. `hi` ships inactive; screen bidi stays RTL-only. | config, decision, frontend | none | `e2e_hindi_documents`; `e2e_bilingual_documents` (changed probe); `rtl_ltr_parity.mjs` unchanged | none |

### 4.4 U4: filing, signing, guarantees and vendors, admin, adapters II, model lane

| Lane | Scope | Services | Migration block | Suites | Depends on |
|---|---|---|---|---|---|
| a | **CERSAI / ROC charge filing outbox** on the Theme Q pattern: an approved endpoint plus the `FILING` egress channel, DMS evidence, due-date items. | decision (CAD), origination | decision `V99.8.520`–`529`, origination `V106.520`–`529` | `e2e_charge_filing` | none |
| b | **e-sign / e-stamp** for generated documents, through an approved provider. | decision (docs), helix-common `dms/` | decision `V99.8.530`–`539` | `e2e_esign_estamp` | Q7 |
| c | **Guarantee schemes and vendor empanelment.** `GUARANTEE_SCHEME` cover as a collateral type, with the LGD effect through the LGD pack and the fee through U2e. `VALUATION_AGENCY` / `CHARGE_AGENCY` gain period, rotation and suspension. A third-party report request is assigned only to an empanelled agency (E2 link). | origination, risk, config | origination `V106.540`–`549`, risk `V109.540`–`549` | `e2e_guarantee_schemes`, `e2e_vendor_empanelment` | U2e |
| d | **User administration** (person-only, ACCESS_ADMIN maker ≠ checker): joiner / mover / leaver over ACTOR_ROLE, USER_HIERARCHY and `orgUnit`, plus an access-review campaign. New screen. | config, frontend | config `V2.550`–`559` | `e2e_user_admin`, a browser suite | U1f |
| e | **India adapters II.** Wire mappings for litigation and news, and for sanctions lists onto the existing `SCREENING_RT` domain (`MasterSeeder.java:1085`). A consumer bureau for individuals (Theme P facts). | counterparty | counterparty `V109.560`–`569` | `e2e_india_adapters_2` | U3e |
| f | **AI CAM model lane (D5a)**, recorded / live, and injection-screen depth (homoglyph, encoded and multilingual directives), using U1d's adversarial pack. | helix-common `llm/`, modules/ai-cam | none | `e2e_aicam_model_lane`, `e2e_prompt_injection` (extended) | U1d |

### 4.5 U5: platform evidence and analytics

| Lane | Scope | Services | Migration block | Suites | Depends on |
|---|---|---|---|---|---|
| a | **Module HA**: active / passive behind the F5 single-writer guard on shared storage, with a failover drill. | modules, deploy | none | `e2e_module_failover` | none |
| b | **K8s / Helm and its lint.** The chart under `deploy/k8s/`, linted against the `DEPLOYMENT-AWS.md` criteria by `check_deploy_templates.py`. An ISO 27001 / 42001 control-to-evidence mapping doc. | deploy, scripts, docs | none | CI `deploy-helm-static` | none |
| c | **Sizing including the AI paths.** Perf targets for model-backed paths on a local OpenAI-compatible server, a GPU measurement note, and the Auto-scoring OpenAI-compatible adapter. A reference run, not in `run_regression.py`. | modules/autoscoring, scripts | none | `perf_load_suite.py --selftest` (CI) | none |
| d | **Hybrid retrieval**: BM25 plus local embeddings under `CitedAnswerCheck`. `provider: none` stays BM25 only, byte-identical. RBI policy content is illustrative, synthetic and labelled. | decision | decision `V99.8.610`–`619` | `e2e_hybrid_retrieval` | none |
| e | **Dashboard designer** over governed report datasets, within the reader's scope. Shared dashboards are maker-checker `DASHBOARD_DEFINITION`. | portfolio, frontend | portfolio `V1.620`–`629` | `e2e_dashboard_designer`, a browser suite | U3b |
| f | **Image forensics and propensity.** JPEG / PNG tamper indicators (advisory findings), and a governed propensity factor in `OPPORTUNITY_SCORING`. | helix-common `dms/`, decision | none (decision `V99.8.630`–`639` reserved) | `e2e_image_forensics`, `e2e_rm_opportunities` (extended) | none |

### 4.6 The client weeks (alongside U2)

These weeks are data, docs, runbooks and client suites only. There is no migration, seeder or product code (R2), and `check_overlay_thin.py` enforces it.

**client/bdb authoring week.** It starts once U1 has merged forward, because the tool exists from then. Its plan is `client/bdb/BRANCH-PLAN.md`: the manifest order, with each step's kind, roles and stage, is its §5.2, and this plan does not repeat it. It uses `docs/handoff/u1-brief-a.md` item 11 unchanged. It depends on these parts of lane a:
- `after` (assertion 14): the DOA_MATRIX sign-offs wait for the BHD `fx` step, and onboarding waits for every pack sign-off;
- `stages` (assertion 15): the seeded illustrative v1s are signed or patched only at `uat`, and the bank's own versions are drafted only at `production`, because a production run refuses an illustrative base or payload;
- `{"$file", "pointer"}`: the manifest reads its content from copies under `client/bdb/overlay/`;
- the base rule for a line with no version in force (assertion 11): every BH-CBB line has head 0, so a patched line goes from v1 into a v2 draft, and only v2 is signed;
- the Tier 3b kinds `preview-ack staging` and `preview-ack auto-decision` (assertion 16). If lane a cut them, the model-risk signer records each ack by hand before their run (brief a, Tier 3b).

**Beside the manifest:**
- **Regression.** `client/bdb/regression.json` lists `e2e_bdb_overlay` (`client/bdb/suites/e2e_bdb_overlay.py`). It runs on a private ENFORCED stack.
- **Perf targets.** `client/bdb/perf-targets.json` is used with `--targets`.
- **Never on the shared stack.** The overlay is never applied to the shared regression stack.

**C1, client/ubi** (cut on the owner's word, Q11). Its scope is listed in §7.
- The cut copies `docs/rfp/**` to `client/ubi/docs/rfp/` FIRST (R3).
- Only a later base PR removes `docs/rfp/**` from base, and the policy's `docs/rfp/**` allow entry goes with it. No file outside `docs/rfp/` links to it at `16ad25b8`, so no other base file changes.

## 5. Week U1: the briefs

Each brief is its own file, committed to `docs/handoff/` with this plan (§0.2 remaining step 1). The briefs name no client. A lane session reads the common brief, its own brief, and the parts of this plan the common brief names.

| File | Lane | Branch | Block | Scope |
|---|---|---|---|---|
| `docs/handoff/u1-brief-common.md` | all | — | — | Ground rules, coordination anchors, single owners, seeder orders, verification, handoff, "After the lanes" |
| `docs/handoff/u1-brief-a.md` | a | `claude/ubi-u1-a-posture` | 340–349 | Guards and CI, reason-text languages, `JURISDICTION_AVAILABILITY`, identity order, base posture, the overlay tool. NORMATIVE for every shared artefact |
| `docs/handoff/u1-brief-b.md` | b | `claude/ubi-u1-b-renewal` | 350–359 | Renewal pack I: assessment, prior conditions, conduct, `RENEWAL_CAM`, the AI CAM section map, the Kestrel renewal |
| `docs/handoff/u1-brief-c.md` | c | `claude/ubi-u1-c-projection-validation` | 360–369 | Projection validation: the risk read, its fixed contract, `PROJECTION_VALIDATION_POLICY`, the Projections card |
| `docs/handoff/u1-brief-d.md` | d | `claude/ubi-u1-d-cam-guardrails` | 370–379 | AI CAM guardrails I: import screening, figure attribution, the module's LLM egress, the adversarial pack |
| `docs/handoff/u1-brief-e.md` | e | `claude/ubi-u1-e-small-fixes` | 380–389 | Reason pickers, the masters catalogue check, the EWS data gap, company intel on the hub |
| `docs/handoff/u1-brief-f.md` | f | `claude/ubi-u1-f-org-hierarchy` | 390–399 | `ORG_STRUCTURE` / `ORG_UNIT`, branch on the application and counterparty, the branch reassign gate, ACTOR_ROLE `orgUnit` |

Where each brief's anchors were verified:
- the common brief and lane a: on `product/base` at `16ad25b8`;
- lanes b to f: at `aa72df5f`, then re-read at `16ad25b8`. Two lane b anchors (`FiguresPackageService` `figuresSha` and the `conductSection` javadoc) were off by one line, and the `run_regression.py` anchors of lanes c (`:258`) and e (`:268`) moved with `08ebe0d1` (the opening paragraph); each is corrected in its brief.

A lane re-checks each anchor verbatim at its cut commit.

## 6. What each lane session prompt contains

The integrator writes one prompt per lane, and nothing else in it is binding. It contains:
- **The cut commit:** the full `product/base` SHA after §0.2 remaining step 1 (named in step 3). The lane starts with `git fetch origin && git checkout -b <branch> <cut>` and confirms `git rev-parse HEAD`.
- **The branch name,** from §5. It is the only branch the session pushes to.
- **The brief to read:** `docs/handoff/u1-brief-<x>.md`, after `u1-brief-common.md`.
- **The reference green count:** the week-4 run (240 suites, 18,989 assertions, §0.2 State), and any suite known to be flaky with its reason. The relabelled tip's green count is not in the prompt: it follows in the session when §0.2 step 4 records it, together with any `product/base` fix commit the lane must merge.
- **The commit trailer** to put on every commit.
- **A reminder:** no pull request, no merge of another lane, no push to any other branch, and no client label in any file or commit message.

The integrator's later messages to a lane session, naming the green count of §0.2 step 4 or a `product/base` fix commit for the lane to merge, are part of these instructions (the common brief, "Messages from the integrator").

A fix session's prompt names its own branch, the findings to fix and the same trailer.

## 7. What stays out of base

**client/ubi** (C1; cut on the owner's word, Q11). Its overlay is `client/ubi/overlay/manifest.json`, applied by the bank's people with the U1a tool.
- **Docs:**
  - `docs/rfp/**`, copied first (R3);
  - the approach paper (4.25 marks) and the demo script;
  - the loan policy content, uploaded to the policy library at the bank and kept in the repo only if licensed.
- **Templates:**
  - the bank's ES / CAM template: a `PROPOSAL_FORMAT`, DOC_TEMPLATE and TNC records;
  - house style for AI CAM through the studio's governed path.
- **Configuration:**
  - the DoA ladder values, committee names and quorum;
  - the ORG_UNIT tree, and NOMENCLATURE renames of the levels;
  - BRANDING and LOGIN_POLICY;
  - FIELD_POLICY rules and CHECKLIST_MASTER from its CAD policy;
  - an `INDIVIDUAL_IDENTITY_POLICY` version (PAN, and CKYC where lawful; never an Aadhaar number, Q7);
  - the AI CAM peer benchmark off, as a `module-setting` step (Q8).
- **Integrations:**
  - RATING_SYSTEM_OF_RECORD `EXTERNAL_OF_RECORD`, with the internal rating system's field map and grade equivalence;
  - the CBS_ENDPOINT record;
  - provider records with real hosts.
- **Rehearsals.**
  - The rating-system and CBS rehearsal runbooks (D1 adapter, CBS outbox, acknowledgement) against the bank's test endpoints.
  - The masked case built with U1b's case builder, with masking as legal decides.
- **The ICON FinExtract template,** if the owner says it was supplied by the bank (Q4).

**client/bdb** (the authoring week, §4.6; its plan is `client/bdb/BRANCH-PLAN.md`). Everything that activates BH-CBB:
- the BHD FX entry;
- the signed BH-CBB packs;
- the Islamic packs, vocabulary, scholars and broker;
- the BH providers and egress;
- the PDPL records;
- the CPR-first identity version;
- `DOCUMENT_LANGUAGE/ar` and optionally the `ar` default;
- `JURISDICTION_AVAILABILITY/BH-CBB {onboarding:true}`;
- the automated-decision policies;
- branding;
- the perf targets (`client/bdb/perf-targets.json`, to be written);
- already on the branch: the verbatim copies of the 20 rewritten files at `client/bdb/docs/<path>`, `client/bdb/README.md`, and `client/bdb/OPEN-QUESTIONS.md` (11 questions).

**Stays on base, inactive or not in force** (jurisdiction content, not client content):
- the BH-CBB content as today (§1.4);
- IN-RBI pack revisions as unsigned drafts;
- PAN_VERIFY / CKYC / Indian agency domains with unapproved providers;
- the Indic glossary pairs;
- `hi` inactive;
- an illustrative `TAX_RATE` (GST);
- an illustrative inactive `GUARANTEE_SCHEME`;
- the Indian adapters' wire mappings.

**Secrets** never go in any branch. They belong in environment secrets or the credential flow.

## 8. Owner decisions and questions

**Decided (binding on every lane):**

| # | Decision |
|---|---|
| D1 | BH-CBB is a product jurisdiction. Its seeders, the 16 unsigned inactive `cbb_*_illustrative` packs, the `BH_*` domains and the unapproved providers stay byte-identical on every branch. On base it is hidden from onboarding by `JURISDICTION_AVAILABILITY` (U1a). |
| D2 | Arabic stays as shipped on base: `ar` active, never the default. No Arabic suite changes. Islamic finance is already off (§1.3). |
| D3 | The reason-text language trap gets a generic fix in U1a: an existing record may keep, or correct, a text in a retired language it already carries. A new language key, or a new record, must name an active language (`e2e_reason_text_languages`). |
| D4 | The order is §0.2. Done: both branches cut at the week-4 tip, the client/bdb copies and open questions, the relabel series, `product/base` pushed and merged forward into `client/bdb`. Next: this plan and the briefs on base; the branch plan on `client/bdb` and a forward merge; the cut SHA (`product/base` after the plan) and the U1 lanes, with the regression on the relabelled tip beside them; PR #53 and the base PR to `main`, each on the owner's OK; local integration; the hard guard at the end of U1; one U1 PR to `main` on the owner's OK. |
| D5 | `product/base` is `main` plus PR #53's commits and those §0.2 lands on it directly, and returns to equal `main` once their PRs merge. Week PRs target `main` and merge on the owner's OK. After each merge `product/base` is fast-forwarded to `origin/main` only when it is an ancestor of it; otherwise its unmerged commits keep their PR, never a force-push (§0.1). Client branches merge base forward `--no-ff`, never the reverse. |
| D6 | One policy file, case-sensitive deny patterns, encoded lines excluded (data URIs, base64 runs, lockfile integrity hashes), version-pinned migrations, and `docs/rfp/**` allowed and untouched until `client/ubi` exists (§0.4; Q2). |
| D7 | Weeks U1–U5 with the corrections: one overlay tool; lane b owns the AI CAM section map and module sections; the peer benchmark stays ON; Hindi on base with every RTL-only site listed; gaps already met are re-scoped; U2a and U3b serialised; charges as a new optional clause key; R3 covers rewrites; the hints and the two server refusal texts carry no country example (done, §4.0), and the identity order moves in U1a. |

**Open:**

| # | Question | Recommended default |
|---|---|---|
| Q1 | Should base stop offering `ar` (ship it inactive)? The full cost of a yes: `LanguageSeeder.java:61-62` and `:65-67` set `active:false`; all 11 records of `doc-clause-text-ar.json` need `"active": false`, or `DocumentLanguageSeeder` silently drops them on a fresh store; `e2e_bilingual_documents.py:367-372` (expects the 11 ACTIVE), `e2e_arabic_rtl.py:495-506` (expects `{ar,en}` active and preference `ar` 200), `e2e_language_default_switch.py:194`, `:213`, `:231`, `:279`, `:298` (target `ar`; 409 LANGUAGE_NOT_ACTIVE otherwise) and `e2e_arabic_notices.py:179` (`prefer(c,"ar")`, 400 under `NotificationGovernanceValidator.java:77`) each need an activate-and-restore fixture; the language menu disappears (`App.tsx:242-246` returns null under two languages), so `frontend/e2e/arabic_rtl_ui.mjs:226-231`, `rtl_ltr_parity.mjs:201` and `arabic_docs_ui.mjs` need the same; existing installs keep `ar` active anyway (absent-only seeding). | **No, for now.** Offering a language is not switching anything on. The cost is about ten suites and a silent-loss trap, for no behaviour change on existing installs. |
| Q2 | Keep `docs/rfp/**` (the scorecard and this plan) on base until `client/ubi` exists? | Yes: allowlisted by path and untouched. At the `client/ubi` cut, copy first, then remove it from base with its allow entry. No file outside `docs/rfp/` links to it at `16ad25b8`. The scorecard's "(with a Bahrain pack)" (`docs/rfp/UBI-AI-UNDERWRITING-SCORECARD.md:127`) is changed, if at all, on `client/ubi` after the copy. |
| Q3 | The exact legal names and domains for the deny list. | The owner supplies them. Never a short phrase (`Union Bank` is a fixture name in three suites). |
| Q4 | The FinExtract ICON template (`modules/finextract/app/sample/templates/README.md:14-15`, "the ICON template (Indian bank credit-monitoring spread)"; `templates/output_csv_icon_v1_template.json`, `templates/output_csv_icon_line_items.json`, `workbooks/output_csv_icon_v1.*`, `scripts/build_icon_pair.py`, the `test_icon_*` tests; `reference.py:94-97`): a generic Indian CMA format, or supplied by one bank? | Keep it on base under its name until the owner says it was supplied; then copy it to `client/ubi` and remove it from base. |
| Q5 | Make the India literals deployment properties (M7, U2b)? | Yes, with today's values as defaults, so an unset deployment is byte-identical. The FX base is fixed per store. |
| Q6 | IN-RBI large-exposure values: `RulePackSeeder.java:113` seeds `exposureLimits(0.15, 0.25, "IN")`. | Correct them through a NEW pack version (unsigned, dual-signed by the bank) in U2d, never by editing the seeded v1. I did not check the values against the circular. |
| Q7 | Aadhaar? | No Aadhaar number is stored or used as an ID type (the seed note already omits it). e-sign only through a licensed provider. Legal review before U4b. |
| Q8 | The AI CAM peer benchmark for a bank that wants it off. | D-22 stands (ON). The bank turns it off with a `module-setting` overlay step through `PUT /aicam/api/masters/settings`. |
| Q9 | Org levels. | Generic HO / ZONE / REGION / BRANCH, renamed through NOMENCLATURE. |
| Q10 | Charges: tax and posting. | Tax rate as `TAX_RATE` data. No CBS posting of charges in U2; a later Theme Q feed if asked. |
| Q11 | When is `client/ubi` cut? | After U1 merges; C1 runs alongside U2. |
| Q12 | Demo posture for a bank demo. | ENFORCED with real sign-in, per `docs/DEMO-POSTURE.md` (U1a tier 4). |
| Q13 | A reason code on the task door's send-back (`TaskController.java:205-211` takes a note only). | A follow-up in U2, server first: an optional `reasonCode` validated against RETURN_REASON, as `WorkflowController.java:168-182` does. |
| Q14 | Hindi documents on base (U3f). | Yes, on base: generic code (`dir` from the LANGUAGE record, a font per script), with `hi` inactive. The owner may move Hindi content to a client overlay; the code stays generic. |
| Q15 | The pii label "Bahrain CPR (personal number)" (`pii.ts:28`). | Keep it: jurisdiction content mirrored by the seed and two suites. |
| Q16 | Should the AI CAM section map be governed data rather than code? `AiCamSectionMap.java:13-19` already allows an `AICAM_SECTION_MAP` override. | Keep code defaults plus the override (U1e adds the override type to the catalogue). No new item. |
| Q17 | The identity-type order on existing installs. | Fresh installs only (absent-only seed). An existing install changes its order through a maker-checker version of its own. |
| Q18 | The Bahrain worked examples and open questions in the historic handoffs. | Keep them on base: they name a jurisdiction, not a client. `client/bdb/OPEN-QUESTIONS.md` quotes the open ones verbatim. |

## 9. What I did not check

**Regression and the RFP**
- Any regression run on the relabelled tip `16ad25b8`. I have not seen one recorded (§0.2 remaining step 4).
- The week-4 run I quote inline (§0.2): its failing suite's rerun at 83 / 0 is as the integrator recorded it. The report is not in the repository, and I did not re-run anything.
- The client's RFP text itself, so whether each U-item matches the requirement (M21, NOT_RESOLVED; an owner input). I worked from the scorecard and the gap evidence.
- RBI values beyond `RulePackSeeder.java:113`.

**Runtime facts each assigned to a lane**
- **Lane a.**
  - A v2 draft over an unsigned, inactive v1 on a BH-CBB line, and its dual sign-off. Then, with v2 in force, a first signature of v1 is accepted, and v1's activating signature is refused 409: the head moved to 2, and v1's `basedOnVersion` is 0. v1 stays inactive. These are read from `ConfigService.java:108`, `:738-740` and `:844`, not run. Lane a proves one line (brief a item 11, assertion 11) before any client overlay is authored.
  - The seeder principal's name that `e2e_base_posture` keys on.
  - The bodies of the three preview endpoints.
  - The login and `whoami` answer under ENFORCED.
- **Lane b.** How AI CAM reloads `seed/sections.json` on an existing store.
- **Lane d.**
  - AI CAM's settings API authorisation, and whether it is maker-checker (`main.py:427-428` needs `masters:settings`; nothing beyond that was read).
  - Whether the decision-service route to AI CAM can be pointed at a stub on a private stack.
- **Lane c.** What `ProjectionYear.year` denotes against the spread's `periodEnd`.
- **Lane f.** FieldPolicyService's behaviour for a field absent from a seeded list. I read it: `enforce` (`FieldPolicyService.java:101`) loops over the record's own specs, so an unlisted field carries no rule. Lane f asserts it.
- **Not assigned to a lane.** The other `modules/` internals (FinExtract, Auto-scoring), including where the ICON template came from (Q4).

**Repository details**
- The new create-request fields of later weeks (U2 to U5), form by form. The common brief requires each later lane brief to list them; only lane f adds any in U1.
- Whether `rtl_ltr_parity.mjs`'s captures include the language menu (moot under D2).
- The Bahrain phone number at `e2e_lifecycle_notifications.py:255`, which is fixture data for the product jurisdiction.
- The PostgreSQL twin contents of the planned migrations, which do not exist yet. I did confirm that the floors are equal on both lines, and that every block (340–639) is above them.
- GitHub branch protection for `product/base` and `client/**`, which is a repository setting.

**Not knowable from this checkout**
- Whether any deployment outside this checkout has applied the week-4 migrations, which would make a renumbering unsafe. None is planned.
- The visual UI. I made no screenshots.

Nothing was built, run or changed.

## Critic items resolved

**Branch-plan problems**
- **B1** (case-insensitive guard red on base64): §0.4, case-sensitive patterns and three `excludeLines` (a data URI, an unanchored base64 run, a lockfile integrity hash), with a selftest plant for each; lane a items 1–2.
- **B2** (the 19 `claude/bdb-*` hits): §0.4 and §4.0. Case-sensitive patterns do not match lower-case refs; refs are kept as identifiers.
- **B3** (dict entries break tuple unpacking at `:482` / `:721`): lane a item 3, with 2-tuples, a name → script map, `--list` and rekyc last.
- **B4** (CI mode on `pull_request`; shallow checkout): lane a item 6, with `base_ref || ref_name`, `fetch-depth: 0` and the push branches.
- **B5** (misread Arabic suite assertions): moot under D2, since no Arabic flip and no suite change. The cost is stated in Q1.
- **B6** (validating availability seeder before RulePackSeeder; no catalogue entry): lane a item 8, with `seedIfAbsent` at `@Order(32)`, `Masters.tsx`, `browser_smoke.mjs:186-200` and the governed hook.
- **B7** (DECLINE_REASON `customerTexts.ar` trap): D3, lane a item 7, `e2e_reason_text_languages`.
- **B8** (deny list BDB-only; UBI content on base): §0.4 (`\bUBI\b`, owner names), §4.0 (PRODUCT-ROADMAP `:6-8`, `:170`, landed in `16ad25b8`), Q2 (`docs/rfp`, untouched), Q4 (ICON).
- **B9** (mass relabel collides with the U1 lanes): §0.2 and §4.0. The relabel landed on `product/base` before any lane is cut, and lanes are cut from the SHA the integrator names (§6), with no tag.
- **B10** (evidence slips): §0.4 (31 + 31 pinned by version, the `_bdb_` names) and §4.2 U2b (`FxService.java:64`).
- **B11** (Bahrain hints on screen): §4.0 (`IndividualsPanel.tsx:105`, `:111` and `IndividualService.java:259`, `:284`, with no country example), lane a item 9 (identity order), Q15 (the pii label kept).
- **B12** (Islamic content not applicable through the APIs): §4.0 (`:60` → EXPOSURE_LIMITS, and all three mentions at `JURISDICTION-PACK-BH-CBB.md:33`), lane a item 11 (`pack-patch` insert-stage / add-block / set-key, `master-patch` list-add), §4.6.

**UBI-plan problems**
- **U1** (ar clause texts vanish on a fresh store): moot under D2 (`ar` stays active). Q1 records the `active:false` requirement if the owner ever says yes.
- **U2** (BH-CBB offered at onboarding): D1, lane a item 8, and the `e2e_base_posture` assertion.
- **U3** (two conflicting overlay tools): §0.3 R1 (one format, one tool, two homes), lane a item 11.
- **U4** (verbatim snapshots drop bank values): lane a item 11 (`master-patch` list deltas over the live record; `--check` compares the delta), with the suite's bank-value assertion.
- **U5** (`--check` passes PENDING; X-Actor under ENFORCED): lane a item 11 (`--check` fails on PENDING / UNSIGNED / INACTIVE; identity by bearer; `--actor` only under PERMISSIVE).
- **U6** (U1 gate checks an overlay that does not exist): §0.2 remaining step 8, the common brief's "After the lanes" (no client overlay check in U1), §4.6.
- **U7** (peer benchmark flip contradicts D-22): lane d "Decided, not open", Q8, and the overlay `module-setting` kind.
- **U8** (section map is code; `modules/ai-cam` missing from lane b): lane b items 4 and 7 (owns `AiCamSectionMap.java`, `modules/ai-cam` seed and tests, `e2e_aicam_memo.py:292-303`, `:432-446`). The `renderSection` question is answered (`:865` skips).
- **U9** (Hindi against the RTL-only rule): §4.3 U3f lists every site and puts Hindi on base; Q14.
- **U10** (gaps already met): §1.1 table, and the re-scoped U2c, U2d, U3a, U3e, U4c, U4e rows.
- **U11** (U2a / U2b collide; charges break the golden): §4.2 (U2a owns the files, unit reads serialised to U3b), U2e (a new optional clause key with its own golden).
- **U12** (DECLINE_REASON trap hits a bank that retires a language): D3, lane a item 7.
- **U13** (R3 covers deletions only): §0.3 R3 (deletions and rewrites), §0.2 "Done" (copies at `client/bdb/docs/<path>` made before the relabel).
- **U14** (client labels in runtime text through U1): §4.0, landed before any lane is cut.
- **U15** (CPR-first identity seed and hints): §4.0 (hints and refusal texts), lane a item 9 (order), §7 (the CPR-first version in client/bdb, the PAN / CKYC version in client/ubi).
- **U16** (`--forbid` argument names a client; PRODUCT-ROADMAP and ICON): §0.4 (one policy file read by the script and the suites), §4.0, Q4.
- **U17** (Kestrel duplicate): lane b item 8 extends `docs/demo-case/run_case.py --renewal` of the existing Kestrel case.

**Missed items**
- **M1** (`e2e_language_default_switch` needs `ar` active): D2 keeps `ar` active, so the suite is unchanged; the cost is in Q1.
- **M2** (`e2e_arabic_notices.py:179`): as M1; Q1.
- **M3** (language menu; `arabic_rtl_ui.mjs`, `rtl_ltr_parity.mjs`): as M1; Q1.
- **M4** (DECLINE_REASON trap): D3, lane a item 7.
- **M5** (ar clause texts dropped on a fresh store): moot under D2; recorded in Q1.
- **M6** (renderer and fonts hard-code Arabic / RTL): §4.3 U3f.
- **M7** (India literals in code): §4.2 U2b, Q5.
- **M8** (IN-RBI exposure values; cbb packs seeded on base): Q6; §1.4 and D1 (the cbb packs stay, unsigned and inactive).
- **M9** (user-visible Bahrain text): §4.0 (hints and refusal texts), lane a item 9, Q15.
- **M10** (UBI content outside the scorecard; ICON): §4.0 (PRODUCT-ROADMAP), Q4.
- **M11** (base64 false positive; case-insensitive-only refs): §0.4.
- **M12** (no order between the relabel and the U1 lanes): §0.2 D4 order.
- **M13** (nothing was run): still unrun by design; §9 assigns each runtime proof to a lane, and lane a's assertion 11 carries the BH-CBB v1 → v2 proof.
- **M14** (module internals): lanes b and d state the AI CAM internals they touch; FinExtract and Auto-scoring stay in §9.
- **M15** (`rtl_ltr_parity` captures): §9 (moot under D2).
- **M16** (`e2e_language_default_switch` internals): not needed under D2; the `ar`-target lines are cited in Q1.
- **M17** (Bahrain phone at `e2e_lifecycle_notifications.py:255`): §9.
- **M18** (deployments that applied the week-4 migrations): §9 "Not knowable".
- **M19** (FIELD_POLICY for new fields): lane f item 3 and the common brief's FIELD_POLICY rule; later weeks list theirs (§9).
- **M20** (is the demo case Kestrel?): resolved, it is (`docs/demo-case/README.md:1`, `run_case.py:81`); lane b item 8.
- **M21** (the RFP text): NOT_RESOLVED; an owner input (§9).
- **M22** (PostgreSQL twin contents): §9; lane f's twins are specified in its brief.

## Corrections in this revision

This revision applies the verification of the two earlier plans: 12 new defects, 11 items scored PARTLY and 1 NOT_RESOLVED.

**New defects**

| # | Defect | Applied as |
|---|---|---|
| 0 | The two plans specified the same artefacts with conflicting contracts | `docs/handoff/u1-brief-a.md` is normative for every shared artefact (header). §0.3, §0.4 and §4.6 refer to it. `client/bdb/BRANCH-PLAN.md` §4 and §5 reference it and keep only the client tree, the manifest order, the deployment settings and the proof suite. One policy schema (`helix.content-policy/1`), one CI job (`content-guard`), one seeder (`@Order(32)`, `seedIfAbsent`), one payload (`{onboarding}`), one copy path (`client/<name>/docs/<path>`), one D3 suite (`e2e_reason_text_languages`, with `e2e_arabic_rtl` unchanged) |
| 1 | A client cannot pass `basedOnVersion`, and the guard fires only at the activating sign-off | Brief a item 11: the tool's own stale check re-reads the line before the POST. A read-back verifies the draft's `basedOnVersion`. The server's guard is described as the activating sign-off's (`ConfigService.java:740`, `:844`). Assertions 7 and 8 |
| 2 | The BH-CBB lines have no head to patch | The base rule: the latest version of the line, or a named `{code, version}`, recorded in the receipt. The cbb order is "patch v1 into a v2 draft and sign only v2". It is proved on `cbb_large_exposure_illustrative` (brief a item 11, assertion 11) before any client overlay is authored |
| 3 | The global-only check sat in `gate()`, which has no jurisdiction | `JurisdictionAvailabilityValidator.requireGlobal` beside the existing calls in `MasterDataService.submit` (`:94-96`; bulk through `:126`) and `approve` (`:162-163`). The file is on lane a's single-owner list. There is a 400 assertion and a mutation proof. The common brief states the rule for every lane |
| 4 | The server refusal texts said "e.g. BH" | Landed in `4b6fc2da`: `IndividualService.java:259` and `:284` read "(two letters)". The UI hints (`75f54f38`) carry no country example (§4.0) |
| 5 | The D3 rule could not be implemented with a jurisdiction match | Brief a item 7: "the live ACTIVE record of that type and key, as `findActive` resolves it" (`MasterDataService.java:391`) |
| 6 | One maker and one checker could not hold the FX and default-switch authorities | Per-step roles with their authorities (brief a item 11, "Roles"): maker, master-checker, policy-signer, model-risk-signer, treasury-maker / treasury-checker (TREASURY_OPS or MARKET_DATA), language-requester / language-approver (ACCESS_ADMIN or COMPLIANCE), module-admin. They are checked against `whoami` and `rbac/principal` before any write |
| 7 | The RFP-ROADMAP rewrite scope was split | The branch plan's scope was adopted, and it landed in `16ad25b8`: the title, the source paragraph, every BRD and § reference gone, jurisdiction text kept (§4.0) |
| 8 | Only one of three `LIMIT` mentions at `JURISDICTION-PACK-BH-CBB.md:33` was fixed | All three landed in `16ad25b8`. The acceptance grep in §4.0 is empty |
| 9 | The plan edited the client's own scorecard on base | Dropped. `docs/rfp/**` is untouched (D6). The `:127` wording goes to client/ubi (Q2, §4.0) |
| 10 | The branch refs in `RFP-ROADMAP-PLAN.md` were miscited | They are cited as `:302-321` at `16ad25b8` (the file is 339 lines after the rewrite) |
| 11 | An untracked regression report was cited as evidence | The figures are quoted inline (§0.2, §9, and the common brief's verification step). No report file is cited |

**Items scored PARTLY or NOT_RESOLVED**

| Item | Now |
|---|---|
| BP8 (scorecard edit) | Resolved by defect 9 |
| BP11, UP15, MI9 (the server refusal texts) | Resolved by defect 4 |
| BP12 (three `LIMIT` mentions) | Resolved by defect 8 |
| UP3 (two specifications of one tool) | Resolved by defect 0. `client/bdb/BRANCH-PLAN.md` §5 uses brief a's CLI, kinds and role names |
| MI13 (nothing run) | Still unrun by design. The runtime proofs are assigned to a lane in §9. Lane a's assertion 11 carries the BH-CBB v1 → v2 proof |
| MI14 (module internals) | Lanes b and d state the AI CAM internals they touch. FinExtract and Auto-scoring stay in §9 |
| MI19 (FIELD_POLICY for new fields) | The common brief states the rule (`FieldPolicyService.java:149`; an unlisted field carries no rule, `:101`). It names the only U1 fields (lane f), and requires each later brief to list its own |
| MI21 (the client's RFP text) | NOT_RESOLVED. The text is not in the checkout, so this stays an owner input (§9) |

**Also changed in this revision**
- Brief a item 11 gains a step field, `after` (assertion 14). It lets a client manifest order acts that different people run. The client/bdb order uses it twice:
  - DOA_MATRIX is signed only after BHD is quotable;
  - `JURISDICTION_AVAILABILITY` is switched on only after every pack sign-off.
- Brief a item 1 states the three encoded-line exclusions with their sites (§0.4).

## Corrections from the second verification

The second verification raised 14 problems. Each was checked against `product/base` at `16ad25b8`, and all 14 were real.

| # | Problem | Applied as |
|---|---|---|
| 1 | One manifest could not hold steps that run at `uat` only or `production` only. A production run would be refused at the seeded illustrative bases, and an `after` naming a left-out step would fail `--validate` | Brief a item 11 gains an optional `stages` field. A step outside the run's `--stage` is SKIPPED_BY_STAGE, `--check` does not count it, and an `after` that names it ignores it. `--validate` checks the vocabulary. Assertion 15 proves it, and there is a mutation proof. `client/bdb/BRANCH-PLAN.md` §5.2 marks each step, and adds the production steps 3P, 10P and 12P with the bank's own content |
| 2 | Tier 3b kinds were unproved, and the client manifest needs them | Brief a adds probes on BH-CBB lines: `preview-ack staging` before the sign-off of the seeded NPA_STAGING v1, and `preview-ack auto-decision` on an AUTO_DECISION_POLICY patch above SHADOW (assertion 16). `module-setting` gets assertion 17, or stays `NOT_PROVED` with a reason. The hand fallback (`POST /config/api/rulepacks/{id}/preview-ack`, `ConfigController.java:104`) is in brief a, `docs/OVERLAYS.md`, the branch plan §5.3 and §8, and §4.6 here |
| 3 | `--plan` "writes nothing", yet records the stale-check values | `--plan --receipt <file>` writes only that local file. A role run reads the values from the receipt, and records them itself only when the receipt holds none. It re-reads history before the POST and refuses on any difference. Assertions 1 and 7 say so |
| 4 | PROJECTION_VALIDATION_POLICY could not be seeded inactive | Brief c: the payload gains `active?: boolean`. "In force" means an ACTIVE record whose payload `active` is not false, one rule for the read and the suite. The seed is `active:false` (`MasterDataService.java:332-333`, `:367`; the pattern of `EligibilitySeeds.java:38-40`) |
| 5 | The ObjectProvider caveat was moot | Brief a item 7: use the existing `masters` field (`DecisioningMasterValidator.java:21-25`), as `customerTextLanguages` already does (`:126`) |
| 6 | The governance-type anchor was a line short | `GovernanceControlAuthority.java:68-71` |
| 7 | Assertion 11's facts conflicted as ordered | Four ordered facts: v2 activates; v1 is then unsigned and inactive; a first signature of v1 is accepted; its activating signature is refused 409 (`ConfigService.java:738-740`, `:844`). §9 here says the same |
| 8 | `git grep -c` was said to print 0 | §4.0: it prints nothing and exits 1, with the path given at both sites |
| 9 | Brief b's anchors were off | CPS_PART is `FiguresPackageService.java:47`. All six `p2_credit_structure` lines of `template.json` are listed: its own `sections` row is `:200-201`, and the other five are `depends_on` entries. The new codes go in as `sections` rows after it, which the loader checks at import |
| 10 | Brief e's tier labels did not match its items | Tier 1 is items 1 and 2, and Tier 2 is item 3 |
| 11 | The two plans ordered the first acts on client/bdb differently | §0.2 remaining step 2 commits the branch plan first, then merges forward, as the branch plan §3 says |
| 12 | §4.6 restated the manifest order, with two "LAST" steps | §4.6 points to the branch plan §5.2 and lists only what it needs from lane a. In the branch plan, step 12 is the last `uat` step, and at `production` only step 13 follows 12P |
| 13 | The branch plan said the Bahrain stub answers come through `EXTRA` | They are the stub's own `THEME_U` entries (`external_data_stub.py:60`; `:59` is the comment above it). `EXTRA` (`:61`, read at `:204-205`) is for a domain code a suite adds |
| 14 | Not every open question gates a manifest step | The branch plan §8 names what each of the 11 questions gates. The suggested list was adjusted: question 5 gates step 3's EXPOSURE_LIMITS key, and 11 gates the whole order. 2 and 6 gate no manifest step, and 3 gates the CAPITAL_SA block, which step 3 now cites |

**Also changed in this revision**
- Brief a item 11 gains `{"$file": "<path>", "pointer": "<json-pointer>"}`, read from under the manifest's directory. The client manifest reads its content copies through it.
- A production run reads a `master-patch`'s merged payload for the illustrative check. So the branch plan's production steps drop `illustrative` from the Sharia review, PDPL and identity payloads (`islamic-finance.json:97`, `data-protection.json:11`, `IndividualIdentityPolicySchema.java:436`), and set it false on `DOCUMENT_LANGUAGE/ar` (`DocumentLanguageSeeder.java:74`).
- The branch plan's step 13 holds one AUTO_DECISION_POLICY version at a time, because `--check` reads a superseded version as drift.
- Two anchors were corrected in the branch plan: `docs/JURISDICTION-PACK-BH-CBB.md:58-72`, and `DocumentLanguageSeeder.java:74-75`.
