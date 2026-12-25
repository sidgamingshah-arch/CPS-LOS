# U2, lane d, round 2: integration run on `product/base`

**Result: the merge holds. Full regression on a fresh data dir: 260 suites, 20,973 assertions passed, 0 failed,
Overall PASS, 5,426.5 s. Every round-2 finding in `docs/handoff/u2-lane-d.md` §10 HOLDS. Nothing was fixed, and
nothing is left open.**

## 1. The merge

| | |
|---|---|
| Branch | `claude/ubi-u2-d-int-check` |
| Merge commit | `c327be47c2f1192584f10965af14139f7b08e06c` (`--no-ff`) |
| Parent 1 (`product/base`) | `0e5bdbc1c06049d3b3d9c59c5b2ce07e77fe12e0` |
| Parent 2 (lane tip `claude/ubi-u2-d-in-rbi-pack`) | `0bb743130b5b7a8d531959e3e99fa732ad7b49df` |

`git diff --stat HEAD^1 HEAD` lists exactly the lane's 8 files and nothing else (4,455 insertions, 0 deletions):
`config/jurisdiction-packs/IN-RBI/identity-domains/manifest.json`, `.../pack-review.json`,
`.../pack-revisions/manifest.json`, `docs/JURISDICTION-PACK-IN-RBI.md`, `docs/handoff/u2-lane-d.md`,
`scripts/e2e_in_rbi_pack.py`, `scripts/e2e_pan_ckyc_domains.py`, `scripts/run_regression.py` (+2 lines). The merge
had no conflicts. No Java, frontend, migration, seeder or `application.yml` file changed.

## 2. Round 2's findings, checked one by one

Every mutation below was planted on the merged tree, seen failing, and then reverted. The tree was clean after each one
(`git status --short` empty), and counterparty-service was rebuilt from clean sources before the regression. The
restored `ExternalDataHub.class` in the jar was checked with `javap`: it still holds the "resolves as a" refusal.

| Id | Verdict | Where (merged tree) | How it was checked |
|---|---|---|---|
| D-01 | HOLDS | `pack-review.json:1102` (EL-01), `:1124` (EL-02), `:1154` (EL-05), `:1252` (CL-01), `:1314` (CL-06), `:1346` (CL-08); cases `e2e_in_rbi_pack.py:432` and the two that follow | EL-05 / CL-01 read "Tier 1 capital … not Tier 1 plus Tier 2". The limits read "must not be higher than … correct only when capital_base holds the eligible capital base". `--static` 35 / 0, including the four D-01 fixtures (`:581`, `:586`, and the EL-02 and rationale fixtures), each failing exactly its own case. |
| D-03 | HOLDS | EL-01 reason `pack-review.json:1102` ("paragraph 5.3 … is not among the recorded quotes"); doc `JURISDICTION-PACK-IN-RBI.md:68-71`; case `e2e_in_rbi_pack.py:453`, fixture `:595` | The fixture passed. **`--verify-sources` was re-run today (2026-12-25) against rbi.org.in: 30 / 0.** Both halves of the ¶5.3 sentence were found on the LEF page for EL-01, EL-02, CL-06 and CL-08. |
| D-04 | HOLDS | NPA_STAGING reason `pack-review.json:964`; case `e2e_in_rbi_pack.py:461`, fixture `:600` | The reason names the seven untwinned keys. The case parses `NpaStagingSchema` (20 keys, 13 twins) and passes. The fixture fails exactly its case. |
| D-05 | HOLDS | PV-10 `pack-review.json:669`, PV-21 `:880`, PV-22 `:891`; case `e2e_in_rbi_pack.py:468` | **Direct content mutation:** PV-10's reason was rewritten to "No RBI source was retrieved …". `--static` then failed "D-05 … ['PV-10']". The fixture cases also failed, as expected, because their unmutated base was broken. Reverted. |
| D-06 | HOLDS | `PortfolioService.java:315`, `:549`; `MultiDimConcentrationService.java:55`, `:334`; `LimitUpstreamClient.java:399`; `e2e_auto_decision_approve.py:894`; `e2e_fixture_blindspots.py:242`; `ExposureNormDefaults.java:18-24` | Each 0.15 site was grepped and is on the stated line. The one exception is `LimitService.java`: the lane tree (`b87fa35f`) has it at `:1016`, and the integrated tree at **`:1019`**. §7 itself predicts this ("e.g. `LimitService.java:1019`"). `ExposureNormDefaults` holds no 0.15. |
| D-07 | HOLDS | `u2-lane-d.md:3`, `:222`, `:229-230` | The text says that Tier 3(a) was cut and every one of its leaves stays NOT_STATED. The items not retrieved are labelled "not retrieved in this review". |
| D-08 | HOLDS | `JURISDICTION-PACK-IN-RBI.md:111-117`; case `e2e_pan_ckyc_domains.py:232` | The case passes in the suite and in the regression. The pack-revisions note at doc `:103-105` is consistent with it. That note says that `--stage production` does not refuse the pack-revisions manifest, because the production refusals read a payload's own flag and a seeded illustrative base, and that manifest has neither. |
| D-09 | HOLDS | `u2-lane-d.md` §4 / §5 | §4 is filled in, with the regression and the `--live` posture run. |
| D-11 | HOLDS | `_NoRedirect` `e2e_in_rbi_pack.py:893`, `fetch` `:899`, `fetch_selftest` `:918` | The self-test passes 4 / 0 in `--static` and in the regression: a 200 is read; a 302 to another host is refused; a 302 on the same host is refused; a URL off the allowed list is never requested. |
| d-suite-1 | HOLDS | `want_scale` `e2e_in_rbi_pack.py:184-198` | Fixtures (a) to (d) each fail exactly "the quote rule". These are in-suite, so the regression proves them again. |
| d-suite-2 | HOLDS | cases `e2e_pan_ckyc_domains.py:417`, `:459` | **Live mutation:** in `IndividualIdvService.java:299`, `setSubjectMasked(expectedMask)` was changed to `setSubjectMasked(clear)` and counterparty-service was rebuilt. Both cases FAILED: "the check is masked on its row" (it showed the clear PAN) and "the clear PAN appears in none of" ([1, 3]). Reverted and rebuilt. |
| d-suite-3 | HOLDS | case `e2e_pan_ckyc_domains.py:291` | **Live mutation** (same run): the non-human block in `ExternalDataHub.requirePerson` was deleted. The case FAILED: the 403 came from the role check ("does not hold a role permitted to perform external-data-fetch"). Reverted. Whole run: **65 passed, 3 failed**, and the 3 failures were exactly the three cases named for d-suite-2 and d-suite-3. |
| d-suite-5 | HOLDS | case `e2e_in_rbi_pack.py:825` | **Live mutation:** in `apply_overlay.patch_base`, `base = head_pack(line) or max(...)`. The case FAILED (receipt base v1, latest 2). Reverted. |
| d-suite-6 | HOLDS | `agency_records` `e2e_in_rbi_pack.py:654` | **Live mutation** (same run as d-suite-5): an `EXTERNAL_RATING_AGENCY/CRISIL` record was submitted by `config.admin` and approved by `config.checker` on the private stack before the check. "L1 EXTERNAL_RATING_AGENCY/CRISIL: no record" FAILED. Reverted. Whole run: **110 passed, 2 failed**, and the 2 failures were exactly those two cases. |

**Minor discrepancy (not a defect).** §10.1 records the two mutation runs as `e2e_in_rbi_pack` 106 / 2 and
`e2e_pan_ckyc_domains` 64 / 3. On the final scripts I measured 110 / 2 and 65 / 3. The totals (112 and 68) equal the
unmutated counts, so every case was reached, and the failing cases are the same ones. The lane's runs were most
likely on scripts from before `36e9617` added the later cases. Nothing to fix.

## 3. Static checks (merged tree)

| Check | Result |
|---|---|
| `check_migration_parity.py` | `migration parity: OK` |
| `check_client_content.py` (base mode) | 0 hits (checked again before each push) |
| `check_http_client_timeouts.py` | OK |
| `py_compile` of both suites | OK |
| `run_regression.py` registration | Each suite registered exactly once (lines 319, 320), straight after `e2e_overlay_applier` (line 318) |
| `e2e_in_rbi_pack --static` / `e2e_pan_ckyc_domains --static` | 35 / 0; 9 / 0 |

## 4. Build

- `mvn -q -DskipTests -Dmaven.compiler.release=21 clean package` (JDK 21.0.13; the flag was on the command line
  only): exit 0.
- `cd frontend && npm ci && npm run build`: exit 0 and exit 0 (vite built; only the usual chunk-size warning).

## 5. The two lane suites alone (private stacks, before the shared stack started)

| Suite | Passed / failed | Wall time | Lane's own figure |
|---|---|---|---|
| `e2e_in_rbi_pack` | **112 / 0** | 31.5 s | 112 / 0 |
| `e2e_pan_ckyc_domains` | **68 / 0** | 37.4 s | 68 / 0 |

Both suites hold on top of U2 lane a with the same counts as on the lane's own cut.

## 6. Full regression

The stack ran on a fresh `HELIX_DATA_DIR` (scratch) with `bash scripts/run-all.sh`. After health came up,
`GET /config/api/masters/ACTOR_ROLE` was polled: it answered 43 records on four reads 10 s apart and again after a
further 60 s. The regression then ran alone on that stack.

- **Report:** `regression-reports/20261225T031019.md` / `.json`, source SHA `c327be47c2f1`.
- **Overall PASS: 260 suites, 20,973 passed, 0 failed, 5,426.5 s.**
- Against base (`cd91fc72`: 258 suites, 20,793): +2 suites and +180 assertions. That is exactly the lane's
  112 + 68, so no other suite's count moved.
- Inside the run:

| Suite | Passed / failed | Duration |
|---|---|---|
| `e2e_in_rbi_pack` | 112 / 0 | 31.91 s |
| `e2e_pan_ckyc_domains` | 68 / 0 | 38.64 s |
| `e2e_overlay_applier` | 65 / 0 | 64.18 s |
| `e2e_base_posture` | 31 / 0 | 3.17 s |
| `e2e_individuals_ekyc_config` | 25 / 0 | 0.76 s |
| `e2e_channel_intake_safeguards` | 83 / 0 | 13.18 s |
| `e2e_lifecycle_rekyc` (last) | 17 / 0 | 2.93 s |

## 7. Failures, fixes, unresolved

- **Failures:** none. No suite failed, so no re-run alone and no comparison at `0e5bdbc1` / `cd91fc72` was needed.
- **Fixes:** none. No commit on this branch touches the lane's content or suites.
- **Unresolved:** none.

## 8. What did not run, and why

- **Browser suites:** not run. No frontend file changed in the merge. The production build was still checked (§4).
- **`e2e_postgres_profile`:** not run. No migration or Java file changed.
- **`e2e_in_rbi_pack --verify-sources`:** not part of the regression. It needs the network, and it was run once
  separately for D-03: 30 / 0.
