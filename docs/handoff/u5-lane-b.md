# U5 lane b: the Kubernetes reference chart, its render-free lint, and the ISO control map

Cut `80885914c1bf5ffd876694b0dc70fb57743a67e4` (`product/base`); branch `claude/ubi-u5-b-k8s-helm`.

**Mid-session checkpoint (brief build order):** steps 1–3 (catalogue / values / schema, templates and reader, all 33 K
checks with the doc tables) reached `check_deploy_templates --k8s: 33 checks, 0 findings` with every plant firing
exactly its id. The Tier 1 cut rule therefore did not apply; Tier 1 and Tier 2 ship together.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1 Chart, values, schema, catalogue | `deploy/k8s/helix/Chart.yaml`, `values.yaml`, `values.schema.json`, `files/services.json` | Strict-JSON values with every bank input empty; draft-07 schema, `additionalProperties: false` throughout, every input required (digest images, hosts, class / TLS Secret, selectors, CIDRs refusing `/0` and `/00`, `https://` object store, database host, Secret refs, storage class); catalogue `helix.deploy.k8s-services/1`, generated from `deploy/aws/services.json` with the closed difference table. |
| 2 Templates | `deploy/k8s/helix/templates/` (`_helpers.tpl`, serviceaccount, service, deployment, deployment-module, pvc, pdb, networkpolicy, ingress) | Pinned header / footer around literal skeletons; `enableServiceLinks: false`, `automountServiceAccountToken: false`, one replica + `Recreate` + kept RWO claim per module, probes with `Host: localhost`, default-deny + per-entry NetworkPolicies, one Ingress. |
| 3 Reader | `scripts/_deploy_k8s_lint.py` | Stdlib only. Block-YAML subset reader with sentinels, header/footer/action tables, define splitter and pins, a minimal JSON Schema reader, imports from `check_deploy_templates` read-only (`check_catalogue`, `MODULE_DOCKERFILES`, `GUARD_COPY`, `_module_cmd`, `guard_waits`, `guard_problems`, `SECRET_SHAPE`, `SECRET_SHAPE_ALLOWED`, `REFUSED_CHARS`). |
| 4 The K checks | same | KC1–KC9, KN1–KN3, KE1–KE4, KD1–KD5, KS1–KS9, KP1, KL1, KL2 (33). |
| 5 Entry + self-test | `scripts/check_deploy_templates.py` (two `main()` hunks), `_deploy_k8s_lint.selftest` | `--k8s` / `--k8s --selftest` / `--k8s --json`; 33 plants + clean copy + 19 extra plants + 4 accepted shapes = 57 cases. |
| 6 Supply-chain hook | `scripts/check_pinned_supply_chain.py` | `is_chart_file`, `check_chart`, one `elif` after the compose branch, fixtures `GOOD_CHART_TEMPLATE` / `BAD_CHART`, a tree-walk case. |
| 7 Criteria page | `docs/DEPLOYMENT-K8S.md` | §1 Shape, §2 Lint, §3 Bank steps, §4 tables + AWS mapping table, §5 Known gaps, §6 Checks. |
| 8 Suite | `scripts/e2e_deploy_k8s.py`, registered in `scripts/run_regression.py` directly after `e2e_deploy_templates` | Sections 1–8, stack-free; `e2e_lifecycle_rekyc` stays last. |
| 9 ISO map | `docs/ISO-CONTROLS.md` | 93 + 38 rows, owner / status / evidence / note. |
| 10 ISO checker (Tier 2) | `scripts/check_iso_controls.py` | Pinned id sets, vocabularies, token resolution, honesty rules, 15-plant self-test. |
| 11 Render (Tier 3) | — | **NOT RUN**: `helm` is not on PATH (not installed, per the brief). |

## 2. Commits

```
U5 lane b: Kubernetes reference chart and its render-free lint
U5 lane b: the supply-chain guard reads the Kubernetes chart
U5 lane b: e2e_deploy_k8s, the chart's stack-free regression suite
U5 lane b: ISO/IEC 27001 and 42001 control map with its checker
U5 lane b: a KS6 plant that moves only the allowed-hosts list
U5 lane b: handoff (this file)
```

## 3. Migrations

None. Block 590–599 stays unused (lost). No seeder (config `@Order(57)` unused), no master, no service code.

## 4. Verification

| Run | Result |
|---|---|
| Clean build `mvn -DskipTests clean package` | exit 0 |
| `e2e_base_posture --live` (fresh `HELIX_DATA_DIR`) | 31 passed, 0 failed |
| `check_deploy_templates.py --k8s` | `33 checks, 0 findings`, exit 0 |
| `check_deploy_templates.py --k8s --selftest` | 57 passed, 0 failed (~10 s) |
| `check_deploy_templates.py --k8s --json` | ids = `K_CHECK_IDS`, no findings |
| default / `--selftest` / `--json` of the AWS lint | byte-identical to the cut (`cmp` of each output; AWS selftest 172 passed) |
| `check_pinned_supply_chain.py` / `--selftest` | OK (27 files) / OK with the five `chart, …` cases |
| `e2e_deploy_k8s` | 77 passed, 0 failed (~14 s) |
| `e2e_deploy_templates` | **not run** on this branch (it sits after the point the interrupted regression reached; its AWS lint, `--selftest` and `--json` were run directly and are identical to the cut, above) |
| `check_iso_controls.py` / `--selftest` | 93 + 38 controls, 0 problems / 16 passed, 0 failed |
| Static guards | migration parity OK, HTTP timeouts OK, masters catalogue OK, `airgap_check` 23 / 0, `gen_http_client_inventory --check` up to date, content guard 0 hits, commit-message check 0 hits |

**Mutation proofs** (each check reverted in a scratch copy of the lint; the plant then passes unreported, the original
reports it):

| Check | Line reverted | Plant | Original | Mutant |
|---|---|---|---|---|
| KS9 computed collision | `collisions = names & (image_env \| cat_names)` → `set()` | an unlisted collision | KS9 | none |
| KS6 Host in the allowed list | `if h not in [...allowed...]` → `if False` | localhost dropped from `CPS_AUTOSCORING_ALLOWED_HOSTS` | KS6 | none |
| KD4 Recreate | the replicas / strategy test reduced to replicas | a module `RollingUpdate` | KD4 | none |
| KE4 forwarded headers | the `SERVER_FORWARD_HEADERS_STRATEGY` read defaulted to NONE | one JAVA entry without it | KE4 | none |
| supply chain `check_chart` | the template image test → `if False` | `chart, tag image` / `latest image` | caught | clean (selftest 2 FAILED) |
| ISO EVIDENCED rule | `if status == "EVIDENCED" and not executable` → `if False` | doc-only EVIDENCED; an unregistered suite | reported | not reported |

The first KS6 plant (Host changed to `autoscoring-0` in the probes define) also trips the define's pin, so a fifth
plant moving only the allowed-hosts list was added to prove the rule on its own.

**Full regression: NOT COMPLETE.** The first run (`HELIX_DATA_DIR=/home/user/helix-data-u5b`, started on the clean
build) had **105 suites OK, 0 failed, 0 errored** when the container restarted mid-run (log kept as
`/home/user/regression-u5b-run1-interrupted.log`). A second stack came up on a fresh data directory but was gone
after a later restart. No comparison with the reference (256 suites, 20,639 assertions, 0 failed) can be stated.

### Not run (needs approval)

These were refused by the session's permission check after a pause and are left for the owner:

```bash
mkdir -p /home/user/helix-data-u5b3
HELIX_DATA_DIR=/home/user/helix-data-u5b3 bash scripts/run-all.sh        # wait for the seeders (~2 min)
HELIX_DATA_DIR=/home/user/helix-data-u5b3 python3 scripts/e2e_base_posture.py --live
HELIX_DATA_DIR=/home/user/helix-data-u5b3 python3 scripts/run_regression.py
python3 scripts/e2e_deploy_templates.py                                   # stack-free, also not run yet
```

- **The independent review** (a Workflow with a scripts / deployment lens, a spec-conformance lens and a test-honesty
  lens, each followed by an adversarial verifier) was launched and all three reviewers stopped on the account's usage
  limit before reporting. It has to be re-run (`u5b-review`, run `wf_7d96946f-68c`, script under the session's
  workflow scripts).
- **Tier 3 render:** `helm lint` / `helm template` against a scratch values file. Residual risk: a skeleton the
  reader accepts may still be a template Helm refuses (the analogue of an unrun `terraform validate`).

## 5. Independent review

Not obtained (above). Co-edited hunks, quoted with their anchors:

- `scripts/check_deploy_templates.py`, after `    ap.add_argument("--json", action="store_true")`:
  `    ap.add_argument("--k8s", action="store_true", help="lint deploy/k8s against docs/DEPLOYMENT-K8S.md instead")`
- same file, after `    a = ap.parse_args(argv)`: `    if a.k8s:` / `        import _deploy_k8s_lint as k8s` /
  `        return k8s.main(a)`
- `scripts/run_regression.py`, the new tuple `("e2e_deploy_k8s", …)` directly after `("e2e_deploy_templates", …)`.
- `scripts/check_pinned_supply_chain.py`, after `def is_compose`, and the `elif is_chart_file(p, root):` branch
  directly after the compose branch of `scan`.

## 6. Decisions taken

1. The brief's conservative defaults (render-free, values cannot reach the runtime shape, no defaults for any bank
   input, the default lint path byte-identical).
2. **Two helper defines beyond the obvious set:** `helix.ingressRules` / `helix.egressRules` (and `helix.peers` /
   `helix.edges`) carry the per-entry policy rules, each pinned under KN1; `helix.ingressAnnotations` under KE2.
3. **Plant deviations from the brief's suggestions**, each so the plant fires exactly its id:
   - catalogue plants (KC2, KC3, KC7, KC8, KN3, KE4, KD2, KD3, KS4) edit BOTH catalogues, so KC9's parity holds;
   - KD3 plants `HELIX_DMS_S3_KEY_PREFIX: shared/` (a `task-role` plant also moves KC9's difference table);
   - KS3 adds a `kind: Secret` document inside an existing template (a new `templates/secret.yaml` also fires KL1);
   - KC1 moves a `run-all.sh` port, KC4 a compose network, KC5 a gateway route env, KC6 the Auto-scoring health path;
   - KL2 renames a row (`KP1` → `KP9`), which both removes a row and adds an unknown one.
4. Owned kinds (Secret, Role / bindings, HPA, ServiceMonitor / PodMonitor, CRD) are reported once, under their
   criterion, never also as an unknown kind under KL1.
5. KC9 compares replica counts for non-module entries; a module's count is KD4's (so an AWS active / passive module
   count fires KD4 alone, with the brief's wording).
6. The supply-chain literal-digest rule reads `<name>@sha256:` (a name character directly before), so a regex or a
   refusal message naming the form is not a reference.
7. ISO statuses: 8.20 / 8.22 EVIDENCED by the AWS and Kubernetes lints and `e2e_gateway_module_trust`, with the note
   that the Kubernetes part is PARTLY_EVIDENCED (NetworkPolicy needs an enforcing CNI). A.5.x is BANK / NOT_EVIDENCED,
   and the notes say neither model-risk preview is an AI system impact assessment.

No changed output: the AWS lint's default, `--selftest` and `--json` outputs are identical to the cut.

## 7. Cut

Nothing from Tier 1 or Tier 2. Tier 3 (the render) not run: no helm binary.

## 8. Open questions for the owner

1. The ingress controller (KE3's duties are its settings).
2. The module images run as root; a `USER` is an image change no U5 lane makes.
3. `readOnlyRootFilesystem` stays false.
4. A workload-identity S3 source for Kubernetes (static keys until then).
5. `ReadWriteOnce` + the guard, or `ReadWriteOncePod`; active / passive modules not modelled (KD4 fails loudly if the
   AWS module count moves).
6. Zone spread `ScheduleAnyway` or `DoNotSchedule`.
7. TLS between pods and `sslmode=verify-full` (carried from week 4).
8. The pinned ISO Annex A numbering, to be confirmed against the organisation's licensed copies.
9. The minimum Kubernetes version (`>=1.27.0-0`).

## 9. Proposed text for the integrator

- **CLAUDE.md**, a new bullet after "**`deploy/aws` is linted offline, and a `.tf` file the lint does not cover is not
  allowed**":
  > **`deploy/k8s` is linted offline too, render-free and with no helm binary** (U5 lane b). `scripts/check_deploy_templates.py --k8s` reads `deploy/k8s/helix/` against `docs/DEPLOYMENT-K8S.md`. `values.yaml` and `files/services.json` are strict JSON, every template is a pinned header and footer around a literal skeleton with a closed set of actions, and every `_helpers.tpl` define is pinned whole. Every pod sets `enableServiceLinks: false` and `automountServiceAccountToken: false`; modules run one replica with `Recreate` on a kept RWO claim; images only by digest; secrets only by `secretKeyRef`; `SERVER_FORWARD_HEADERS_STRATEGY=NONE` on every JVM. The k8s catalogue mirrors `deploy/aws/services.json` (KC9): change both. A new template, kind, action or define gets its check and a selftest plant first.
- **`docs/DEPLOYMENT-AWS.md`**, one sentence at the end of §5 Checks: "The Kubernetes chart has its own criteria page,
  `docs/DEPLOYMENT-K8S.md`, linted by the same script with `--k8s`."
- **`docs/DEPLOYMENT-DEFAULTS.md`**, one sentence after "or set `enableServiceLinks: false` on the pods.": "The Helm
  chart under `deploy/k8s/` sets it on every pod (KS9)."
- **`docs/DEPLOYMENT-HA-DR.md`:** no row. **`scripts/airgap_check.py`:** no change.
- **`.github/workflows/ci.yml`**, its own block between the blank line after `deploy-perf-static`'s lint step and
  `  content-guard:`, followed by one blank line:

  ```yaml
    deploy-helm-static:
      runs-on: ubuntu-latest
      timeout-minutes: 5
      steps:
        - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
          with:
            persist-credentials: false
        - name: Kubernetes chart lint (catalogue, every DEPLOYMENT-K8S criterion; self-test first; no helm binary)
          run: python3 scripts/check_deploy_templates.py --k8s --selftest && python3 scripts/check_deploy_templates.py --k8s
        - name: ISO 27001 / 42001 control map (self-test first)
          run: python3 scripts/check_iso_controls.py --selftest && python3 scripts/check_iso_controls.py
  ```

- **ISO rows after the later merges** (each re-checked with `check_iso_controls.py`):
  - U4 d (user administration): 5.16, 5.18 and 8.2 gain its suite; 5.18 may move to EVIDENCED if the suite proves
    a governed grant and review.
  - U4 f (prompt-safety depth): A.7.6, A.9.2 and 8.29 gain its suite.
  - U5 a (module failover): 5.30 and 8.14 gain `e2e_module_failover`; 8.14's note ("the built-in modules are
    single-writer, not HA yet") is revised to name the opt-in active / passive override.
