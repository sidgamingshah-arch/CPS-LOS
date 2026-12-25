# U2, lane d: handoff — the IN-RBI pack review and the PAN_VERIFY / CKYC identity domains

**Every tier is built and verified except Tier 3(a) (CAPITAL_SA, ECRA_MAPPING), which was cut: every one of its
leaves stays NOT_STATED, with the follow-up in §7.** Round 2 (the integrator's review, §10) is applied. Nothing is
loaded on base: the three files under
`config/jurisdiction-packs/IN-RBI/` are content, and an unapplied base is byte-identical to the cut.
- **Where it lives:** branch `claude/ubi-u2-d-in-rbi-pack`, cut `b87fa35f095e0d27c8417a17b235f509658c9501`
  (`product/base` after U1). No `product/base` fix commit was named to this lane, so none is merged.
- **What it changes outside its own files:** two entries in `scripts/run_regression.py`, after
  `e2e_overlay_applier`, before `e2e_individuals`. No Java, SQL, `application.yml`, seeder or frontend file.
- **Retrieval:** `rbi.org.in` was reachable by raw `curl`. Every SOURCED_* quote is verbatim from a page retrieved
  on 2026-12-24 (scratch only, not committed), and `e2e_in_rbi_pack.py --verify-sources` re-fetches them with
  `urllib`, redirects refused and the final host checked.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| Identity domains overlay | `config/jurisdiction-packs/IN-RBI/identity-domains/manifest.json` | `helix.overlay/1`, `illustrative` true, nine steps by maker ≠ checker: `EXTERNAL_DATA_DOMAIN` `PAN_VERIFY` and `CKYC` (global records, `jurisdictions: ["IN-RBI"]`, `sourceSystem` IDENTITY_REGISTRY, `landingConnector` FACTS, evidence DMS / EXACT_BYTES / scanned, `servedFromRecord` true), their approval; `EXTERNAL_DATA_PROVIDER` `STUB_PAN_VERIFY` / `STUB_CKYC` (the stub loop's fields, INR, `approved` false, baseUrl / host / licence / coverage empty), their approval; `EXTERNAL_DATA_ROUTING` naming only the stub, its approval. The REQUEST identifier is `panNumber` under the identity policy's PAN pattern `^[A-Z]{5}[0-9]{4}[A-Z]$`. Facts: PAN_VERIFY `matchResult` (TEXT, required), `panStatus` (TEXT, optional); CKYC `recordStatus` (TEXT, required), `lastUpdatedOn` (DATE, optional). No name, date of birth, address, photo, contact, relative, CKYC identifier or Aadhaar field. |
| Pack review | `config/jurisdiction-packs/IN-RBI/pack-review.json` | `helix.jurisdiction-pack.pack-review/1`, `illustrative` true, `loaded` false, `reviewedOn` 2026-12-24. `packs[]`: the 18 codes `seedRbi()` seeds, in seeder order; six LEAVES packs with 174 leaves, twelve PACK entries. `agencies[]`: 11 rows, none proposing a record. |
| Pack revisions overlay | `config/jurisdiction-packs/IN-RBI/pack-revisions/manifest.json` | Two `pack-patch` steps (no `base`, no `code`, no `stages`, no `signoff` / `preview-ack`): EXPOSURE_LIMITS `set-key /single_name_pct_capital` 0.2 (EL-01) and CONCENTRATION_LIMITS `set-key /dimensions/SINGLE_NAME/limitPct` 0.2 (CL-06, its twin). Applied, each drafts an UNSIGNED, INACTIVE version; the seeded v1 stays in force. |
| `e2e_in_rbi_pack` | `scripts/e2e_in_rbi_pack.py` | Static (contract, the seeded set parsed from `seedRbi()`, status / unit vocabulary, the BANK_SUPPLIED list, ranges, `heldFor`, the quote rule, RBI hosts, the manifest rule, the twins, the agencies) and live on a private config + limit + gateway: L1 completeness, L2 canon + consumer reads, L3 the shipped manifest, L4 the probe, L5 nothing moved. Modes `--static`, `--verify-sources`. |
| `e2e_pan_ckyc_domains` | `scripts/e2e_pan_ckyc_domains.py` | Static checks of the overlay; live on a private counterparty + origination + limit + gateway with the contract stub: the overlay applied by maker ≠ checker (an AI agent and the checker-as-maker refused), refusals with nothing sent, out of jurisdiction, the masked request PAN, the positive landing (Tier 2(a)), everything else byte-identical, and the PAN mapping as configuration (Tier 3(b)). |
| Registration | `scripts/run_regression.py` | The two entries after `e2e_overlay_applier`; `e2e_lifecycle_rekyc` stays last. |
| Doc | `docs/JURISDICTION-PACK-IN-RBI.md` | What ships; the review contract and vocabulary; the sourced values; what stays NOT_STATED; how a bank brings a revision into force; how a bank connects PAN_VERIFY / CKYC; the proof. |

**Counts per status (the six LEAVES packs; "held" = `heldFor: NPA_STAGING`).**

| Pack (code) | Leaves | NOT_STATED | BANK_SUPPLIED | SOURCED_CONFIRMED | SOURCED_CHANGE | of which held |
|---|---|---|---|---|---|---|
| CAPITAL_SA (`rbi_sa_directions_2026`) | 28 | 23 | 5 | 0 | 0 | 0 |
| ECRA_MAPPING (`rbi_ecra_2026`) | 22 | 12 | 10 | 0 | 0 | 0 |
| PROVISIONING (`ind_as_109_sicr_v2`) | 28 | 15 | 4 | 9 | 0 | 13 (9 NOT_STATED, 1 BANK_SUPPLIED `/sma_enabled`, 3 SOURCED_CONFIRMED) |
| CDD_TIERS (`rbi_kyc_md_tiers`) | 7 | 6 | 1 | 0 | 0 | 0 |
| EXPOSURE_LIMITS (`rbi_large_exposure_framework`) | 13 | 3 | 8 | 1 | 1 | 0 |
| CONCENTRATION_LIMITS (`rbi_concentration_limits`) | 76 | 0 | 74 | 1 | 1 | 0 |
| **Total** | **174** | **59** | **102** | **11** | **2** | **13** |

PACK entries: BANK_SUPPLIED for RATING_PD_MAP, SCORECARD, LGD_MAP, GROUP_GRADE, DOA_MATRIX (`rbi_doa_matrix` v1,
`rbi_doa_matrix_v2` v2), PRICING, WORKFLOW_DEFINITION (`workflow_mid_corp_rbi_v1`, `workflow_sme_rbi_v1`),
ASSESSMENT_METHOD and AUTO_DECISION_POLICY; NOT_STATED for NPA_STAGING (its DPD and SMA cuts mirror the
`FLAT_PROVISIONING_KEYS` and are reviewed there; `irac.lossMinDpd`, `irac.lossGrades`, `eclStaging.stage2Grades`,
`stage3Grades`, `lifetimePdHorizonYears`, `restructure.stageFloor` and `daysPerMonth` have no PROVISIONING twin and
are not reviewed — round 2, D-04).

Agencies: AG-01..AG-08 the eight D3 domains (`STUB_<code>` as shipped, unapproved), AG-09 `CHARGE_AGENCY/MCA_ROC`
as shipped, AG-10 / AG-11 `EXTERNAL_RATING_AGENCY` CRISIL / ICRA `NAMED_IN_POLICY_ONLY`, NOT_STATED, "no source
states the scale; a record is not added". Every row `change: NONE`.

## 2. Commits

```
603b4a5 U2d: review fixes: figure-free NOT_STATED reasons, the doubtful-band quote covers the secured portion, the production-stage doc claim corrected, the call row's REQUEST source and the reads' non-vacuity asserted
7287410 U2d: docs/JURISDICTION-PACK-IN-RBI.md; the manifest rule reads a step with no type without crashing
1709e25 U2d: register e2e_in_rbi_pack and e2e_pan_ckyc_domains after e2e_overlay_applier
37f228d U2d: e2e_pan_ckyc_domains (the identity-domains overlay by maker != checker, refusals with nothing sent, the landing case, the PAN mapping as configuration)
eedc986 U2d: e2e_in_rbi_pack (review completeness, the quote rule, the shipped and probe pack-patch drafts, nothing in force moves)
83216ce U2d: the IN-RBI pack review (every regulatory leaf, sourced from rbi.org.in or NOT_STATED / BANK_SUPPLIED) and the pack-revisions overlay
21b7682 U2d: PAN_VERIFY and CKYC identity domains as an IN-RBI overlay (content, not loaded)
b529724 U2d: test-honesty fixes: a reachable unapproved / out-of-scope counterfactual, the AI_AGENT refusal by its rule, leak reads required real, a structural date-of-birth check, an unreadable queue or panel fails
7482260 U2d: handoff draft (regression counts pending)
(round 2)
0feb18e U2d round 2: integration-review fixes in the review content and both suites
a65a52d U2d round 2: doc fixes (D-03, D-01, D-04, D-05, D-08)
36e9617 U2d round 2: verifier follow-ups
(then this handoff)
```

No `product/base` fix commit was merged (none was named).

## 3. Migrations

**None.** Floors at the cut, both lines:
- counterparty-service: `V109.390__counterparty_home_branch.sql` (SQLite and PostgreSQL);
- config-service: `V2.290__o_language_default_switches.sql` (SQLite and PostgreSQL).

Lane d's block 430–439 is unused on every service and is lost. Seeder order 41 is unused (D1).

## 4. Verification

| Check | Result |
|---|---|
| `mvn -q -DskipTests -Dmaven.compiler.release=21 clean package` | exit 0 |
| `e2e_in_rbi_pack` (full, private stack) | **77 passed, 0 failed** (76 / 0 before the test-honesty fixes) |
| `e2e_in_rbi_pack --static` | 12 passed, 0 failed |
| `e2e_in_rbi_pack --verify-sources` (round 1; re-fetched every SOURCED_* page; round 2 uses `urllib` with redirects refused, §10) | 13 passed, 0 failed. Every quote is still on its page. A page's sha256 may differ from the recorded one (dated navigation, fetch differences); the check is the quote, the sha256 records the bytes reviewed. |
| `e2e_pan_ckyc_domains` (full, private stack) | **62 passed, 0 failed** (58 / 0 before the test-honesty fixes) |
| `e2e_pan_ckyc_domains --static` | 9 passed, 0 failed |
| Full regression (round 2: `clean package`, fresh `HELIX_DATA_DIR`, `run-all.sh`, 120 s seeder wait, run alone; scripts at `36e9617`) | **Overall PASS: 252 suites, 20,036 assertions passed, 0 failed, 4,813 s** (report `regression-reports/20261224T183005.md`, not committed). In it: `e2e_in_rbi_pack` 112 / 0, `e2e_pan_ckyc_domains` 68 / 0, `e2e_overlay_applier` 65 / 0, `e2e_base_posture` 31 / 0, `e2e_individuals_ekyc_config` 25 / 0, `e2e_lifecycle_rekyc` last, 17 / 0 |
| `e2e_base_posture --live` on a second fresh, untouched stack; `--selftest`; seeded | 31 / 0; 26 / 0; 31 / 0 |
| `apply_overlay.py --selftest` | PASS |
| `check_client_content.py` | pass (zero hits) |
| `check_migration_parity.py`, `check_http_client_timeouts.py`, `check_pinned_supply_chain.py`, `airgap_check.py`, `check_masters_catalogue.py`, `gen_http_client_inventory.py --check` | all exit 0 |

**The shipped manifests' apply.**
- `pack-revisions` (in `e2e_in_rbi_pack` L3, run first): `--plan` leaves every line unchanged; the maker run drafts
  v2 of `rbi_large_exposure_framework` and of `rbi_concentration_limits`, each `active` false, both signatures null,
  `basedOnVersion` 1, `createdBy` `config.admin`, differing from v1 only at the SOURCED_CHANGE path; no staging key
  moves; `--check` exits 3 naming both steps DRIFT; a second maker run drafts nothing.
- `identity-domains` (in `e2e_pan_ckyc_domains`): applied by the maker (`config.admin`) and a different checker
  through the tool, alternating; an AI agent (`ai.domains.agent`) is refused, the checker running as maker exits 1.

**Mutation proofs** (each planted, seen failing naming the case, reverted; tree clean after).
- `e2e_in_rbi_pack`:
  - deleted EL-03 from `pack-review.json`: L1 EXPOSURE_LIMITS fails "missing /sector_cap_pct_portfolio";
  - changed PV-26's `seeded`: L1 PROVISIONING fails (seeded differs from the live v1);
  - a SOURCED entry whose quote lacks its figure: the quote rule fails;
  - a `signoff` step in the pack-revisions manifest: the manifest rule fails (and its `--validate` case);
  - a `base {code, version: 1}` pin: the manifest rule fails;
  - the CONCENTRATION twin made to differ: the twin rule and the quote rule fail.
- `e2e_pan_ckyc_domains`:
  - `approved: true` on `STUB_PAN_VERIFY`: the static provider case fails, and the server refuses the maker's submit
    400 "an approved provider needs its baseUrl", so the apply never reaches the refusal cases;
  - `jurisdictions` dropped: the static case fails, the AE-CBUAE cases read NOT_APPROVED instead of OUT_OF_SCOPE and
    the AE panel lists the domains; the cases fail;
  - a `dateOfBirth` fact: the closed-set and forbidden-word cases fail;
  - the `panNumber` pattern changed: the equality case (domain pattern = identity policy's PAN pattern) fails;
  - the mis-shaped case pointed at a valid PAN (`ABCDE1234F`): 409 NOT_APPROVED instead of 400, the case fails.

**What did not run, and why.**
- The frontend checks (`npm ci`, `tsc`, `vite build`, the lint, the selftests, the browser suites): no file under
  `frontend/` changed.
- `e2e_postgres_profile`: no migration was added.
- Nothing else: `e2e_base_posture --live` ran on an untouched stack in round 2 (31 / 0). Lane d declares nothing
  (D1), and an applied overlay's records are never classified.

## 5. Independent review

The brief asks for a review Workflow. This session ran the review as separate reviewer agents that did not write the
code, each told to refute its own findings before reporting (a backend lens over the whole diff, then a
test-honesty lens over both suites). No Workflow was run in round 1. **Round 2:** the integrator's review (a reviewer and an adversarial verifier per
dimension, over this lane's diff against `b87fa35f`) stands in for the brief's Workflow, by agreement; its 14 findings
and their fixes are in §10. This session did not run a Workflow either (the Workflow tool needs the owner's explicit
opt-in in a user message, which this session does not have): it ran ONE independent adversarial verifier agent over
the round-2 diff, read-only. Its verdicts (ten CONFIRMED-FIXED, two FIXED-BUT-WEAK, five new points) and what was done
about each are in §10.3. Everything in §5 above that line is the lane's own reading, not verified by a Workflow.

**Backend lens** (0 bugs; six findings, all confirmed and fixed in `603b4a5`):
1. The doc said `--stage production` refuses the `illustrative: true` manifest. False: the label does not stop the
   tool; the gate is the two signers. Corrected in the doc.
2. PV-05's reason misdescribed the seeded value, and several NOT_STATED reasons carried figures with no quote.
   Every NOT_STATED reason is now figure-free (it names the retrieved reference and the gap only).
3. PV-17..19: "secured portion" (the basis of the doubtful-band rates) sat outside the quote. The quote now starts
   at "5.3.2 In regard to the secured portion…" and runs through "More than three years 100" (389 characters).
4. A reference to this handoff dangled while it did not exist. Resolved by this file.
5. The call-log row's `subjectSource` was not asserted for the request-entered PAN. Now asserted REQUEST, with
   `subjectMasked`.
6. A consumer read or snapshot could compare two errors and pass. Error bodies are reduced to status / error /
   message, every IN-RBI consumer read must answer 200 (NPA_STAGING 404, it has no pack in force), and the snapshot
   raises when a BH domain or either master's PAN cannot be read.

**Test-honesty lens** (six findings; five confirmed and fixed in `b529724`, one by design):
1. "Nothing sent" in the refusal phase was vacuous: no provider could reach the stub. Added two counterfactuals on a
   REACHABLE provider pointed at the stub: unapproved → 409 NOT_APPROVED with zero stub hits; approved → the AE-CBUAE
   party still 409 OUT_OF_SCOPE with zero hits.
2. The AI_AGENT refusals could pass on an unknown actor. Both suites now assert the ACTOR_ROLE record is ACTIVE with
   AI_AGENT, and that the refusal names the rule (the tool's "is a AI_AGENT principal", or, where the tool's directory
   read still says HUMAN, the server's "holds the AI_AGENT role" — both seen; `system` refused as SERVICE).
3. The clear-PAN leak check could pass on error bodies. The record read now carries an actor and must be 200 with
   `subjectMasked`; the call log must hold the masked row; the panel must list PAN_VERIFY; the audit read 200, non-empty.
4. The "no date of birth or name sent" check was format-fragile. It now checks six date formats, the name
   case-insensitively, and that no key in the body names birth / dob / fullname / aadhaar.
5. An unreadable queue or AE panel read as "unchanged". `pending()` raises on a failed read; the AE panel must list MCA.
6. By design: the regression does not re-fetch rbi.org.in (it must run offline). `--verify-sources` does, 13 / 0
   this session; a scheduled run of it is a follow-up (§7).
After the fixes: `e2e_pan_ckyc_domains` **62 / 0**, `e2e_in_rbi_pack` **77 / 0**. The new checks were not
mutation-proved separately (each is a counterfactual or a non-vacuity guard over a case already mutation-proved).

## 6. Decisions taken

D1–D9 are the brief's, each the most conservative option, each an owner question in §8:
- **D1** the domains ship as an overlay, not seeds (order 41 unused, no base-posture file);
- **D2** sources are RBI HTML publications on `rbi.org.in` only, quoted verbatim; a value stated only under conditions
  the pack cannot express is NOT_STATED;
- **D3** minimal facts (match result + PAN status; record status + last-updated date), no Aadhaar, no CKYC identifier;
- **D4** the REQUEST identifier `panNumber` under the identity policy's PAN pattern; the identity-policy mapping is
  not on base (the suite's Tier 3(b) proves it as configuration and restores the policy);
- **D5** no CRISIL / ICRA agency or equivalence record;
- **D6** no draft-time shape validators added (code);
- **D7** a staging-key change stays in the review `heldFor: NPA_STAGING` and is never drafted — none of the three
  held SOURCED values is a change, so nothing was held back;
- **D8** the pack-revisions manifest is `illustrative` true, no `base` pin, no stage limit;
- **D9** packs outside the six LEAVES types are reviewed at pack level as BANK_SUPPLIED.

Lane d's own:
- **limit-service is on both suites' private stacks.** `apply_overlay.py` reads the actor's principal through
  `/config,/limits,/risk,/decision/api/governance/rbac/principal`; config-service does not publish it, so a
  config + gateway stack refuses the maker ("principal of 'config.admin' could not be read: HTTP 500"). The brief's
  stack was "config + gateway"; the registered descriptions say "config + limit + gateway".
- **The one SOURCED_CHANGE (and its twin).**
  - EL-01 EXPOSURE_LIMITS `/single_name_pct_capital` 0.15 → **0.20**, and CL-06 CONCENTRATION_LIMITS
    `/dimensions/SINGLE_NAME/limitPct` 0.15 → **0.20**.
  - Source: RBI/2018-19/196 DBR.No.BP.BC.43/21.01.003/2018-19, 2019-06-03, "Large Exposures Framework", ¶5.1,
    https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11573, retrieved 2026-12-24, sha256
    `602e3231e58df5e1d24d719273f323c343ace886d2fbf284d19f91e9c615c714`.
  - Quote: "5.1 Single Counterparty: The sum of all the exposure values of a bank to a single counterparty must not be
    higher than 20 percent of the bank's available eligible capital base at all times. In exceptional cases, Board of
    banks may allow an additional 5 percent exposure of the bank's available eligible capital base." (figure
    "20 percent", scale 1). The Board's additional 5 percent is not expressed by the pack; the base is the bank's
    BANK_SUPPLIED `capital_base`, and the revision is correct only when it holds the eligible capital base (Tier 1, as
    the circular's ¶5.3 defines it — not quoted, checked by `--verify-sources`; round 2, D-01 / D-03). 20 percent is
    a ceiling, not a required setting.
  - Only as an unsigned, inactive draft. Nothing in force moves until two signers sign it.
- **SOURCED_CONFIRMED** (11): EL-02 / CL-08 connected group 0.25 (¶5.2, same circular); from the IRAC Master
  Circular RBI/2025-26/13 DOR.STR.REC.9/21.04.048/2025-26 (2025-04-01,
  https://www.rbi.org.in/Scripts/BS_ViewMasCirculardetails.aspx?id=12822): PV-08 LOSS 1.0 (¶5.2), PV-20 doubtful
  unsecured 1.0 (¶5.3.1), PV-17/18/19 doubtful bands D1/D2/D3 0.25 / 0.40 / 1.0 (¶5.3.2), PV-16 CRILC threshold
  ₹5 crore (¶8.5, scale 1e7), PV-13/14/15 SMA-0/1/2 30 / 60 / 90 days (¶8.1, held for NPA_STAGING).
- **Conditional sources kept NOT_STATED** (D2): PV-05 STANDARD, PV-06 SUB_STANDARD and PV-07 DOUBTFUL rates — the
  circular states them by asset class / sector / age band, where the pack holds one value; PV-09
  `irac_dpd_substandard` (held) — the circular states the NPA cut as an overdue period, and whether the pack's cut reads
  it as more-than or at-least is the engine's comparison, not reviewed here; PV-10, PV-21, PV-22 (held, round 2) — the
  circular states the doubtful classification (¶4.1.2) and age bands (¶5.3.2) as a period in a category, where the pack
  holds a DPD count; CD-04 UBO threshold (the KYC Master Direction states it per entity type) and CD-05..07 re-KYC periods (per
  risk category, under conditions the pack does not express).
- **No BANK_SUPPLIED leaf beyond the brief's item-3 list.** The static suite enforces the list.
- **Changed outputs that are not byte-identical:** none on an unapplied base. `run_regression.py --list` gains two
  rows (231, 232); `e2e_lifecycle_rekyc` stays last.

## 7. What was cut, and what must follow

**Tier 3(a) (CAPITAL_SA, ECRA_MAPPING) was cut; every leaf stays NOT_STATED**, with the follow-up below. Nothing else
in the brief's tiers was cut. What stays NOT_STATED (59 leaves):
- CAPITAL_SA: 23 leaves (risk weights by class / unrated weights); ECRA_MAPPING: 12 leaves (agency-grade buckets).
  The Tier 3(a) review of these was not completed to a quotable HTML source in this session; each reads "No RBI source
  was retrieved for this value in this review; it stays as seeded until one is." **Follow-up:** source them from the
  RBI Basel III / standardised-approach Master Direction HTML pages, leaf by leaf, under the quote rule.
- PROVISIONING: 15 (PV-05/06/07, PV-09, PV-10, PV-21, PV-22 retrieved but conditional; the other held staging keys
  and the Ind AS 109 SICR / ECL leaves, not retrieved in this review); CDD_TIERS: 6 (CD-04..07 conditional, the rest
  not retrieved in this review); EXPOSURE_LIMITS: 3 (the sector, geography and unsecured caps, not retrieved in this
  review).

**Sites that hard-code the seeded 0.15**, which an ACTIVATED EL-01 / CL-06 revision would leave behind (nothing moves
while it is a draft). Line numbers are from the lane tree (the integration tree may differ by a few lines, e.g.
`LimitService.java:1019`):
- limit-service `LimitService.java:1016` `num(norms, "single_name_pct_capital", 0.15)`; `LimitUpstreamClient.java:399`
  (the fallback map);
- portfolio-service `PortfolioService.java:315` `limits.number("single_name_pct_capital", 0.15)` and `:549`
  (`fallbackLimits`); `MultiDimConcentrationService.java:55` and `:334` (the SINGLE_NAME `limitPct` 0.15, CL-06's twin);
- `scripts/e2e_auto_decision_approve.py:894` (0.15), `scripts/e2e_fixture_blindspots.py:242` ("RBI LEF 15%").
- `ExposureNormDefaults.java` is NOT one: it holds only `PORTFOLIO_BASE`, `UNSECURED_PCT_CAPITAL` and
  `BREACH_ESCALATION` ("the four percentages have no default"). `e2e_exposure_norm_escalation` compares only the B4
  keys, so it does not read the single-name figure.
A bank that activates the revision runs those suites against its own line; base keeps v1 in force, so they stay green.

**Follow-ups D1–D9 name:**
- D1: seeding the domains at order 41 needs `config/base-posture/in-force.d/u2-d.json` (brief, "Revision 2").
- D3 (hub level): the hub sends one subject for every domain (legal name, registration number, CIN, GSTIN, country
  beside the PAN). A per-domain declaration of the subject keys it may send is a hub code change (U3 or later). Until
  then no provider is approved, so nothing is sent.
- D4: the identity-policy PAN mapping, if base ships it, inactive (the suite's Tier 3(b) payload is the shape).
- D6: draft-time validators for EXPOSURE_LIMITS / CONCENTRATION_LIMITS / CDD_TIERS / ECRA_MAPPING and CAPITAL_SA's core.
- D7: a held staging-key change would be drafted into NPA_STAGING with its Staging Impact Preview.
- `e2e_in_rbi_pack.py --verify-sources` as a scheduled (networked) job, so a quote that leaves its page is noticed.
- **No follow-up waits for U1 code** (U1 is on the cut).

**The merge place.** Lane d merges after the four early lanes (f, e, c, b), in either order with lane a. After it,
run `e2e_in_rbi_pack`, `e2e_pan_ckyc_domains`, `e2e_overlay_applier`, `e2e_base_posture --live` (untouched stack) and
`check_client_content.py`. The `run_regression.py` hunk is ten or more lines from every other U2 lane's anchor.

## 8. Open questions for the owner

1. **D1** — seed PAN_VERIFY / CKYC at order 41, as BH_EKYC is seeded?
2. **D2** — may the bank's own legal / compliance reading stand as a source (a `BANK_READING` kind)?
3. **D3** — which facts the bank's licensed provider and counsel allow; and should a domain declare the subject keys
   the hub may send (a code change)?
4. **D4** — ship the identity-policy PAN mapping on base, inactive?
5. **D5** — may an agency's own published scale be a source for CRISIL / ICRA equivalence?
6. **D6** — add draft-time validators for the four packs and CAPITAL_SA's core payload?
7. **D7** — draft a sourced staging-key change into NPA_STAGING instead of holding it?
8. **D8** — mark the pack-revisions manifest `illustrative: false` once the bank's policy function confirms it?
9. **D9** — review any PACK-level pack leaf by leaf?

## 9. Proposed text for the files the integrator edits

**CLAUDE.md**, one bullet after "**The hub's domains are a governed master, not code**":
> **The IN-RBI pack review is content; nothing in it is in force** (U2d, `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md`). `pack-review.json` states every regulatory leaf of the seeded IN-RBI packs once: with its RBI source (a verbatim quote from rbi.org.in, its figure in the quote), or NOT_STATED, or BANK_SUPPLIED. It never holds a figure from memory. A sourced change is a `pack-patch` in the `pack-revisions` overlay. Applied, it drafts an UNSIGNED, INACTIVE version over the seeded v1, which stays in force until a policy signer and a different model-risk signer sign the draft. No overlay step signs. PAN_VERIFY and CKYC are the `identity-domains` overlay, not seeds: IN-RBI only, the identity policy's PAN pattern, unapproved and unconnected stubs, minimal facts, no Aadhaar. An unapplied base is byte-identical. `e2e_in_rbi_pack`, `e2e_pan_ckyc_domains`.

Suite case: `e2e_in_rbi_pack` L3–L5, `e2e_pan_ckyc_domains` refusals + unchanged snapshot.

**`docs/OVERLAYS.md`**, a third row after `:14`, and the intro line becomes "three homes":
> `config/jurisdiction-packs/<jurisdiction>/<name>/manifest.json` on base | a jurisdiction pack's overlay, for example `config/jurisdiction-packs/IN-RBI/identity-domains/`; content, never applied by a seeder

**`docs/INTEGRATIONS.md:359-360`**, after "`BH_EKYC` (BH-CBB).":
> PAN_VERIFY and CKYC (IN-RBI) are an overlay content file, not applied on base ([JURISDICTION-PACK-IN-RBI.md](JURISDICTION-PACK-IN-RBI.md)).

**No `requireGlobal` line and no `docs/DEPLOYMENT-HA-DR.md` row:** no new master type, lock or in-JVM state.

## 10. Round 2 — integration review

The integrator's review of `7482260b` (14 findings: d-suite-1 MEDIUM, the rest LOW). Every one is fixed; D-03 was
PLAUSIBLE and is confirmed and fixed. No Java, SQL, seeder or frontend file changed; nothing ships approved or active.

### 10.1 Findings, changes and proofs

| Id | What changed | The check that proves it |
|---|---|---|
| D-01 | EL-05 / CL-01: "the bank's eligible capital base for the LEF limits (Tier 1 capital, as EL-01 cites ¶5.3) … not Tier 1 plus Tier 2"; the seeder javadoc's other reading noted. EL-01, EL-02, CL-06, CL-08 and both manifest rationales: "correct only when capital_base holds the eligible capital base", and the figure is a ceiling ("must not be higher than"), not a required setting. Doc likewise. | Static cases "D-01 the capital_base reasons" (Tier 1, never capital funds nor Tier 1 + Tier 2), "D-01 every sourced large-exposure limit", "D-01 every large-exposure manifest rationale". Fixtures: the old EL-05 reason, EL-05 reading Tier 1 + Tier 2, EL-02 without the condition, the rationales without it — each fails exactly its case. |
| D-03 | Confirmed: the definition was the lane's gloss. It is **¶5.3**, not ¶4.1 (¶4.1 points to ¶5.3): "The eligible capital base for this purpose is the effective amount of Tier 1 capital … as per the last audited balance sheet. However, the infusion of capital under Tier I after the published balance sheet date may also be taken into account …". Each reason now says "as the circular's paragraph 5.3 defines it (… plus Tier 1 infused after that date on the conditions the paragraph sets; paragraph 5.3 is not among the recorded quotes, and --verify-sources checks its defining sentence on the same page)"; doc lines 66-71 likewise. The `source` objects are unchanged (closed key set). | Static case "D-03" (a sourced reason stating Tier 1 must be one of the four and label ¶5.3 as not quoted) + fixture (the old gloss fails it). `--verify-sources` checks both halves of the ¶5.3 sentence on the LEF page: **30 / 0** (2026-12-24). |
| D-04 | NPA_STAGING reason and doc: the DPD cuts, SICR notch downgrade, SMA switch and cuts, restructure hold and floor mirror `FLAT_PROVISIONING_KEYS`; `eclStaging.stage2Grades`, `stage3Grades`, `lifetimePdHorizonYears`, `irac.lossMinDpd`, `irac.lossGrades`, `restructure.stageFloor`, `daysPerMonth` have no twin and are not reviewed. **Integrator note:** brief line 159 carries the same imprecision. | Static cases parse `NpaStagingSchema.shipped` (20 keys; the 13 twins = `FLAT_PROVISIONING_KEYS`; 7 untwinned) and require the reason to name each; fixture (the old reason) fails it. |
| D-05 | Verified on the page: ¶4.1.2 states the doubtful classification as 12 months in the substandard category; ¶5.3.2 the age bands. PV-10 / PV-21 / PV-22 now "Retrieved (RBI/2025-26/13 paragraph 4.1.2 / 5.3.2 …) … conditional, not reviewed here"; doc moves them to "Retrieved, but conditional". Counts unchanged (still NOT_STATED). | Static case "D-05" (PV-09/10/21/22 name the circular and never say "No RBI source was retrieved") + fixture (the old PV-10 reason). |
| D-06 | §7 corrected: `ExposureNormDefaults` dropped; portfolio `PortfolioService.java:315` / `:549` added, and `MultiDimConcentrationService.java:55` / `:334` (CL-06's twin, found while checking); lane-tree line numbers stated; `e2e_exposure_norm_escalation` compares only the B4 keys. | `grep` of `0.15` in limit-service / portfolio-service mains (§7). |
| D-07 | Opening and §7: "Tier 3(a) (CAPITAL_SA, ECRA_MAPPING) was cut; every leaf stays NOT_STATED", follow-up kept; the SICR / ECL and sector / geography / unsecured items say "not retrieved in this review"; §6 gives PV-09 its own clause. | Text. |
| D-08 | Doc step 1: every payload is `illustrative: true`, so `--stage production` refuses all of it; the shipped file is for uat / evaluation; for production the bank copies it into its client overlay, enters its licensed provider (approved, licence, coverage, host), confirms identifier shapes and fact paths, sets `illustrative: false`, then applies under `--stage production`. | `e2e_pan_ckyc_domains`: "--plan --stage production is refused, naming every illustrative master step". |
| D-09 | §4 filled (regression, `--live`); §5 records the stand-in and this session's verifier (§10.3). | §4. |
| D-11 | `fetch()`: allowed host only, an opener whose redirect handler raises (no redirect is followed, even on the same host), the final URL's host re-checked before reading; a failed fetch skips that entry's quote check and fails it. | Static self-test on a local server, in the regression: a 200 read; a 302 to another host refused; a 302 on the same host refused; an off-list URL never requested (4 / 0). |
| d-suite-1 | `want_scale`: crore 1e7, lakh 1e5, years on a MONTHS entry 12, else 1; a period printed in years / months on a DAYS entry (or days on MONTHS) has no exact scale and is refused. | Fixtures in the suite (so the regression re-proves them): (a) PV-16 '₹5 crore' at 1e5, proposed 5e5 (the integrator's scenario, matching manifest step added); (b) a MONTHS entry quoting 'two years' at scale 1, proposed 2; (c) PV-13 (DAYS) at scale 12, proposed 360; (d) a DAYS entry quoting 'one year' — each fails exactly "the quote rule"; the unmutated review passes every static case. |
| d-suite-2 | Tier 3(b): the check row masked; non-vacuity (person read 200, this check's PAN_VERIFY call row by `callUid` masked, the Individual trail 200 and non-empty); the clear PAN swept over the registration, the check, both verify answers, the person read, the call log and the trail; the date of birth (six formats) over the same, except the person view's own `dateOfBirth` field, which `IndividualService.mayReadDateOfBirth` shows to an `individual-maintain` holder by design (asserted equal to the date of birth; `e2e_individuals_ekyc_config` excludes the registration the same way). The repeat verify is asserted refused (4xx). | Mutation (counterparty-service rebuilt): `IndividualIdvService` storing the clear PAN in `subjectMasked` → "the check is masked on its row" and "the clear PAN appears in none of" FAIL (the second named the check and the person read). Reverted. |
| d-suite-3 | The hub 403 must name "resolves as a AI_AGENT principal". | Mutation: `ExternalDataHub.requirePerson`'s non-human block deleted → the case FAILS (the 403 came from the role check, "does not hold a role permitted…"). Reverted. |
| d-suite-5 | L4 reads the receipt: base id / version = the line's latest (L3's v2), `latest` = it, `head` = the active v1. | Mutation: `apply_overlay.patch_base` → `head_pack(line) or max(...)` → the case FAILS (base v1, want v2), while the old payload comparison still passed — the gap the review named. Reverted. |
| d-suite-6 | `agency_records` after L1: `EXTERNAL_RATING_AGENCY/CRISIL` and `/ICRA` 404 with an empty history; `CHARGE_AGENCY/MCA_ROC` ACTIVE for IN-RBI; each `STUB_<D3>` provider `approved` false, `baseUrl` ''. | Mutation: a CRISIL record submitted and approved on the private stack before the check → "CRISIL: no record" FAILS. Reverted. |

The four live mutations ran in two runs (one per suite); each failed exactly the cases named above and nothing else
(`e2e_in_rbi_pack` 106 / 2, `e2e_pan_ckyc_domains` 64 / 3). The tree was reverted and rebuilt clean before the regression.

### 10.2 Checks on the final tip

| Check | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | exit 0 |
| Full regression (fresh data dir, alone) | **252 suites, 20,036 passed, 0 failed, 4,813 s, Overall PASS** |
| `e2e_in_rbi_pack` (alone, private stack) / `--static` / `--verify-sources` | **112 / 0**; 35 / 0; 30 / 0 |
| `e2e_pan_ckyc_domains` (alone) / `--static` | **68 / 0**; 9 / 0 |
| `e2e_base_posture --live` (untouched fresh stack) / seeded / `--selftest` | 31 / 0; 31 / 0; 26 / 0 |
| `e2e_individuals_ekyc_config` (same stack) | 25 / 0 |
| `check_client_content`, `check_migration_parity`, `check_masters_catalogue`, `check_http_client_timeouts`, `check_pinned_supply_chain`, `airgap_check` | all exit 0 |

### 10.3 This session's adversarial verifier (not a Workflow)

One read-only agent, told to refute each fix. CONFIRMED-FIXED: D-03, D-04, D-05, D-08, D-11, d-suite-2 (the
date-of-birth exclusion judged sound), d-suite-3, d-suite-5, d-suite-6. FIXED-BUT-WEAK, both closed in `36e9617`:
- D-01: the manifest rationales were not checked, and "eligible capital base: Tier 1 plus Tier 2" would pass → the
  rationale case and the Tier 1-only rule, each with a fixture.
- d-suite-1: years on a DAYS entry passed at scale 1 → refused, fixture (d).
New points, all closed: the ¶5.3 gloss omitted the post-balance-sheet infusion (now stated; `--verify-sources` checks
both halves); the NPA_STAGING wording lumped the notch downgrade and SMA switch in with "DPD cuts" (reworded); the
repeat verify's outcome was unasserted (now 4xx). One limit stays, recorded: d-suite-5's receipt check can tell latest
from head only when L3 has drafted above the head, which the shipped manifest always does.

### 10.4 Choices taken (the most conservative, no owner asked)

- D-03 fixed both ways (labelled AND checked), without adding a key to the closed `source` object.
- d-suite-2: the person view's `dateOfBirth` is excluded from the sweep rather than the suite asserting a design
  change; changing who reads a date of birth is not this lane's to decide.
- No Workflow run (§5); the integrator's review stands in, and this session's verifier is labelled as an agent.
- `run_regression.py`, the two lane suites' registrations and every other file outside the lane are unchanged in round 2.
