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
| 5 Entry + self-test | `scripts/check_deploy_templates.py` (two `main()` hunks), `_deploy_k8s_lint.selftest` | `--k8s` / `--k8s --selftest` / `--k8s --json`; 33 plants + clean copy + 42 extra plants + 4 accepted shapes = 80 cases (57 at round 1; round 2 added 22 extra plants, §10; round 3 one, §11). |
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
U5 lane b: handoff records e2e_deploy_templates 191/0
U5 lane b: handoff names the integrator's merge run and review
Merge remote-tracking branch 'origin/product/base' into claude/ubi-u5-b-k8s-helm   (product/base 6dd3a81b)
```

Round 2 (integration review, §10), one commit per finding or tight group:

```
U5 lane b round 2: the template reader requires each part's own --- and refuses trimming value / comment actions
U5 lane b round 2: values.yaml ships no ingress annotation (KE2)
U5 lane b round 2: network.dns default pinned and stated; DNS port-53 layout gap
U5 lane b round 2: the schema walk and its probes; plants for the snippet and empty-selector probes
U5 lane b round 2: the object-store endpoint names no port (KD3)
U5 lane b round 2: catalogue keys and environment names have their shapes (KS3)
U5 lane b round 2: KS9 refuses a helix-deployment- catalogue key
U5 lane b round 2: KE3 states and pins TLS 1.2, the body size and X-Forwarded-For
U5 lane b round 2: section 5 states the bank's database (D1, D2, D7)
U5 lane b round 2: the NetworkPolicy gap names the Java services' trust too
U5 lane b round 2: section 5 states that the chart has no init process
U5 lane b round 2: e2e_deploy_k8s pins the difference table, the secrets and the schema guards itself
U5 lane b round 2: each ISO checker plant must produce its own rule's reason
U5 lane b round 2: ISO notes say what their evidence proves; four operated controls are SHARED
U5 lane b round 2: handoff (this file)
```

Round 3 (§11):

```
U5 lane b round 3: KE3 reads every gateway size limit, literal or placeholder
U5 lane b round 3: DEPLOYMENT-K8S wording (DNS merge, HA-DR §8, D7, the accepted client address)
U5 lane b round 3: handoff (this file)
```

## 3. Migrations

None. Block 590–599 stays unused (lost). No seeder (config `@Order(57)` unused), no master, no service code.

## 4. Verification

Every row below ran on commit `04a39d8` (the last code commit: product/base `6dd3a81b` merged and every round-2 fix
in). The handoff commit after it changes only this file. Round 3's re-runs, on `ee0cb46`, are in §11.

| Run | Result |
|---|---|
| `check_deploy_templates.py --k8s` | `33 checks, 0 findings`, exit 0 |
| `check_deploy_templates.py --k8s --selftest` | 79 passed, 0 failed |
| `check_deploy_templates.py --k8s --json` | 33 checks (= `K_CHECK_IDS`, in order), 0 findings |
| AWS lint: default / `--selftest` / `--json` | each output byte-identical (`cmp`) to product/base `6dd3a81b`'s `check_deploy_templates.py` run on the same tree: 38 checks, 0 findings / 172 passed, 0 failed / 38 ids, no finding |
| `e2e_deploy_k8s` | 82 passed, 0 failed |
| `e2e_deploy_templates` (stack-free) | 191 passed, 0 failed |
| `check_iso_controls.py` / `--selftest` | 93 + 38 controls, 0 problems / 16 passed, 0 failed |
| `check_pinned_supply_chain.py` / `--selftest` | OK (27 files) / OK |
| Static guards | `check_migration_parity` OK, `check_http_client_timeouts` OK, `check_masters_catalogue` OK, `airgap_check` 23 checks / 0 failed, `gen_http_client_inventory --check` up to date, content guard 0 hits, commit-message check (cut..HEAD) 0 hits |
| `e2e_base_posture --live` | **NOT RUN** on this commit (refused; the integrator runs it at the merge, below). In round 1 a run on the first stack (`HELIX_DATA_DIR=/home/user/helix-data-u5b`, before the regression started at 2026-12-24 18:58 UTC) reported 31 passed, 0 failed, but its output was not kept, so it is not evidence; the re-run on `helix-data-u5b3` was refused. |
| Full regression | **NOT RUN** on this commit: the integrator runs it at the merge. (Round 1's only attempt, on commit `f275d68d` and the first stack, had 105 suites OK and 0 failed when the container restarted; log `/home/user/regression-u5b-run1-interrupted.log`.) |
| Clean build | not re-run: the lane changes no Java, and the merge's build is the integrator's. |

The mutation table, round 1 and round 2, re-run on the final lint, suite and checkers, is in §10.

### Run by the integrator at the merge (U5 merge order c, d, b, a, f, e)

The session's permission check refused these after a pause. The integrator runs them on the merge of this branch
onto product/base:

```bash
mkdir -p /home/user/helix-data-u5b3
HELIX_DATA_DIR=/home/user/helix-data-u5b3 bash scripts/run-all.sh        # wait for the seeders (~2 min)
HELIX_DATA_DIR=/home/user/helix-data-u5b3 python3 scripts/e2e_base_posture.py --live
HELIX_DATA_DIR=/home/user/helix-data-u5b3 python3 scripts/run_regression.py
```

The merged tree registers 263 suites (`e2e_deploy_k8s` after `e2e_deploy_templates`, `e2e_lifecycle_rekyc` last).

- **The independent review** is the integrator's: round 2 is answered in §10. The lane's own attempt (run
  `wf_7d96946f-68c`) stopped on the account's usage limit before any reviewer reported.
- **Tier 3 render: NOT RUN.** `helm lint` / `helm template` against a scratch values file; helm is not installed and
  the brief does not install it. Residual risk (§7): a skeleton the reader accepts may still be a template Helm
  refuses (the analogue of an unrun `terraform validate`).

## 5. Independent review

The integrator's review; round 2's findings and their fixes are §10. Co-edited hunks, quoted with their anchors:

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
   - KL2 renames a row (`KP1` → `KP9`), which both removes a row and adds an unknown one;
   - KS9's object-name plant renames the default deny to `helix-deployment-deny`, not the brief's "a Service named
     `helix-deployment-x`": a literal Service name also breaks KN2's pinned Service shape (each Service is named by its
     catalogue key). Round 2 adds the catalogue-key rule and a plant renaming `copilot-service` consistently in both
     catalogues, compose, `run-all.sh` and the schema's images, which fires KS9 alone (§10).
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
10. **A configurable DNS port** (round 2, u5b-chart-7): the chart allows DNS on port 53 at the pods `network.dns`
    selects. OpenShift (`dns-default` on 5353) and node-local DNS caches need a chart change; whether the port (or a
    link-local peer) becomes a governed input is the brief owner's decision.
11. **An init process for the module pods** (round 2, u5b-chart-5): `shareProcessNamespace: true` (the pause
    container as PID 1, which reaps and forwards) or a SIGTERM handler in the Auto-scoring server. Until then every
    Auto-scoring stop waits the 60 s grace period (DEPLOYMENT-K8S §5).

## 9. Proposed text for the integrator

- **CLAUDE.md**, a new bullet after "**`deploy/aws` is linted offline, and a `.tf` file the lint does not cover is not
  allowed**":
  > **`deploy/k8s` is linted offline too, render-free and with no helm binary** (U5 lane b). `scripts/check_deploy_templates.py --k8s` reads `deploy/k8s/helix/` against `docs/DEPLOYMENT-K8S.md`. `values.yaml` and `files/services.json` are strict JSON, every template is a pinned header and footer around a literal skeleton with a closed set of actions, and every `_helpers.tpl` define is pinned whole. Every pod sets `enableServiceLinks: false` and `automountServiceAccountToken: false`; modules run one replica with `Recreate` on a kept RWO claim; images only by digest; secrets only by `secretKeyRef`; `SERVER_FORWARD_HEADERS_STRATEGY=NONE` on every JVM. The k8s catalogue mirrors `deploy/aws/services.json` (KC9): change both. Every ranged part begins with its own `---`, no value action trims and no action sits on a comment line, `values.yaml` ships no default but `network.dns`, and every schema object node is closed but the two open maps. A new template, kind, action or define gets its check and a selftest plant first.
- **`docs/DEPLOYMENT-AWS.md`**, one sentence at the end of §5 Checks: "The Kubernetes chart has its own criteria page,
  `docs/DEPLOYMENT-K8S.md`, linted by the same script with `--k8s`."
- **`docs/DEPLOYMENT-DEFAULTS.md`**, one sentence after "or set `enableServiceLinks: false` on the pods.": "The Helm
  chart under `deploy/k8s/` sets it on every pod (KS9)."
- **`docs/DEPLOYMENT-K8S.md` §6**, after the CI job is merged: replace "A CI job running the self-test and the lint is
  proposed in the lane's handoff (`docs/handoff/u5-lane-b.md` §9)." with "CI job `deploy-helm-static` runs the
  self-test and the lint."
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
  - U4 f (prompt-safety depth): A.7.6, A.9.2 and 8.29 gain its suite; if it asserts that prompts are
    byte-reproducible, A.7.6's note may say so again (round 2 dropped the claim, which no cited suite asserted).
  - U5 a (module failover): 5.30 and 8.14 gain `e2e_module_failover`; 8.14's note ("the built-in modules are
    single-writer, not HA yet") is revised to name the opt-in active / passive override.

## 10. Round 2 — integration review

The review of `f275d68d` (cut `80885914`), answered on this branch after merging product/base `6dd3a81b`. Every
CONFIRMED finding is fixed; none was judged wrong. Each lint finding has the plant that would have caught it, each
suite finding its case, and each is proved by a mutation (table below). No shared helper of the AWS lint changed:
every new rule is in `_deploy_k8s_lint.py`, and the AWS outputs stay byte-identical to product/base's (§4).

### Findings and changes

| Finding | Change | Commit | Proof |
|---|---|---|---|
| u5b-lint-2 (high) | **Route 1, refuse.** A ranged part's first non-blank row, and a static part holding a document, must be `---` alone (KL1), so a part boundary is never read as a document boundary; the per-part kind lists stay checked against the spec. | `a965d60` | KL1 plants: the ranged marker deleted on `networkpolicy.yaml` and on `service.yaml`, the ranged marker moved to the end of the range, the static marker deleted on `ingress.yaml` |
| u5b-lint-1 | KL1: a value action never trims (`{{-` / `-}}` tested on the raw action before `_act` strips it); no `{{` on a line whose first non-blank character is `#`. | `a965d60` | KL1 plants: a trimming action on a comment, a trim marker on a value action (rule 1 alone), an action on a comment line (rule 2 alone) |
| u5b-lint-4 | KE2 refuses any default under `ingress.annotations`. The accepted case stays in ACCEPTED_PLANTS (so the count formula holds) and is schema-level: the shipped values merged with the sample, plus a `proxy-read-timeout` annotation, must pass the copy's schema; the shipped `values.yaml` is untouched. KE2 row worded. | `0fd0ada` | KE2 plant: a shipped default annotation |
| u5b-lint-5 + u5b-tests-docs-10 + u5b-chart-7 | KN1 pins `network.dns` to exactly the two documented selectors; §1 names that one default; §3 step 8 checks it against the cluster; §5 states DNS on port 53 at the selected pods (OpenShift / node-local caches need a chart change); a configurable port is §8 question 10. | `1b3f96a` | KN1 plant: a moved DNS default |
| u5b-lint-6 | KL1 walks the schema: `additionalProperties: false` on every object node except `ingress.annotations` and `definitions.labelMap`. New probes, each under its own id: KN1 labelMap (a key with a space or newline, a value over 63 characters), KD1 `database.host` a bare hostname (`db?sslmode=disable`, `db:5432` refused), KS3 `secretName` a Kubernetes name, KD4 `storage.className` refuses `""` and a non-Kubernetes name. No probe re-tests what the walk tests. | `f48351f` | plants: root `additionalProperties` dropped (KL1), labelMap `propertyNames` dropped (KN1), hostname pattern `.*` (KD1), `secretName` `{"type": "string"}` (KS3), `storage.className` `{"type": "string"}` (KD4) |
| u5b-tests-docs-2 | Plants for the existing KE2 snippet probe and KN1 empty-selector probe; e2e_deploy_k8s §5 reads the annotations' `propertyNames` and labelMap's `minProperties` 1 itself. | `f48351f`, `92329d7` | plants: the schema accepts a snippet annotation (KE2), an empty selector accepted (KN1); suite case "the schema refuses an empty selector" |
| u5b-chart-8 | The `objectStore.endpoint` pattern refuses a port (`^https://[^\s/@:]+(/[^\s]*)?$`); KD3 probes `https://objects.bank.internal:9000`; §1 and the KD3 row say the store is on 443. | `d8b8bce` | KD3 plant: the old pattern restored |
| u5b-lint-3 | KS3: every environment, call and secret name matches `^[A-Z_][A-Z0-9_]*$`, every catalogue key `^[a-z0-9]([a-z0-9-]*[a-z0-9])?$`. The define and its pin are unchanged; the AWS path untouched. KS3 row worded. | `ec327fe` | KS3 plant: a newline in an env name (both catalogues) |
| u5b-tests-docs-9 | KS9 refuses a catalogue key beginning `helix-deployment-`. A consistent rename of `copilot-service` (both catalogues, compose, `run-all.sh`, the schema's images) fires KS9 alone, so no scratch tree was needed. §6.3 records the round-1 plant deviation. KS9 row worded. | `6993c66` | KS9 plant: a catalogue entry renamed `helix-deployment-copilot` |
| u5b-chart-1 | KE3 states that the controller passes the client address it accepted as the LAST `X-Forwarded-For` entry; §1 and §3 step 5 say `ingressProxyCidrs` is the controller pods' range as the gateway pod sees it; mapping row `E4 \| KE3 (timeout and X-Forwarded-For)`; `"X-Forwarded-For"` in the duty tuple. | `6578d12` | KE3 plant: the X-Forwarded-For clause dropped |
| u5b-chart-6 | KE3 states TLS 1.2 or higher, and that the controller and WAF admit bodies up to **72 MiB**. The lint reads every `HELIX_GATEWAY_LIMITS_SIZE_*` default from the gateway's `application.yml` (50 MiB default, 72 MiB on `autoscoring-module`) and pins the largest in MiB, as the timeout is pinned. Mapping rows E2 and E3 / E5 worded. | `6578d12` | KE3 plants: the body size at the default 50 MiB, the TLS 1.2 phrase dropped |
| u5b-chart-2 | §5 "The bank's database": D1 (PostgreSQL 16, HA, backups, encrypted at rest, not public), D2 (server-side TLS required, `max_locks_per_transaction` ≥ 256, `max_connections` ≥ KD5's floor), D7 (the bank's keys, logs ≥ 90 days); the mapping row points at it. | `ee4eb3e` | docs only |
| u5b-chart-3 | §5's NetworkPolicy item and §3 step 6: the nine Java services run security mode `none` and take `X-Actor` as the acting person, so without an enforcing CNI any pod acts as any person on every service. | `057ada6` | docs only |
| u5b-chart-5 | §5 "No init process" (Auto-scoring is PID 1 and ignores SIGTERM: every stop waits the 60 s grace period); mapping row splits out `S5 \| KS5, without initProcessEnabled`; the remedy is §8 question 11. | `462bad3` | docs only |
| u5b-tests-docs-1 | §4 rewritten: every row names the commit it ran on; the base-posture row says NOT RUN with the round-1 claim explained; the full regression and the base posture are the integrator's at the merge; the heading names the merge order c, d, b, a, f, e. | this commit | docs only |
| u5b-tests-docs-3 | Every ISO checker plant names the reason substring its own rule must produce (`ok = any(sub in r …)`); a failure prints the expected substring. | `21e64c8` | mutations of `check_token`'s three branches |
| u5b-tests-docs-4 | e2e_deploy_k8s §4 pins the brief's nine difference-table names and Kubernetes values literally, requires `set(DIFF_TABLE)` to equal them and every entry carrying one to hold the value, and compares each entry's secrets with the AWS entry's plus the two S3 keys on JAVA. | `92329d7` | suite cases (mutations below) |
| u5b-tests-docs-5 | The six forbidden strings are read over every file of the chart (templates, values, schema, catalogue, `Chart.yaml`); the image read stays on the templates. | `92329d7` | suite case (mutation below) |
| u5b-tests-docs-7 | 8.32 cites `e2e_pd_calibration` (dual sign-off of a RATING_PD_MAP); 8.31 cites `e2e_lifecycle_coherence` (STATUS_PATCH_FENCE) and drops `e2e_auth_session`; 5.23 adds `e2e_deploy_templates` and `e2e_deploy_k8s`; A.7.6 drops "byte-reproducible" (`e2e_llm_cassette` asserts the normaliser's prefixes, not reproducibility). | `04a39d8` | `check_iso_controls` 0 problems |
| u5b-tests-docs-8 | 8.15, 8.23, A.9.2, A.9.4 are SHARED, each note naming the bank's part (log retention and SIEM review; the proxy and the egress approvals; the AI use policy). | `04a39d8` | `check_iso_controls` 0 problems |

Refuted (no change): u5b-chart-4 (the brief prescribes the start-up budgets), u5b-chart-9 (the schema is the designed
gate), u5b-chart-10 and u5b-lint-7 (duplicates of u5b-tests-docs-1), u5b-tests-docs-6 (the brief prescribes both
assertions).

### Mutation table (re-run on the final lint, suite and checkers)

Each mutation edits the committed file, runs the named plant or check, and restores the file from git (`git diff`
clean after each). "Unreported" means the plant's id is no longer reported; the same plant reports exactly its id on
the unmutated lint (the self-test, 79 / 0).

| Finding | Mutation | Plant or case | Result under the mutation |
|---|---|---|---|
| round 1, KS9 collision | `collisions = names & (image_env \| cat_names)` → `set()` | an unlisted collision | unreported |
| round 1, KS6 Host | the allowed-hosts membership test → `if False` | localhost dropped from the allowed hosts | unreported |
| round 1, KD4 Recreate | the replicas / strategy test reduced to replicas | plant KD4 (a module `RollingUpdate`) | unreported |
| round 1, KE4 | the `SERVER_FORWARD_HEADERS_STRATEGY` read defaulted to NONE | plant KE4 | unreported |
| round 1, supply chain | `check_chart`'s template image test → `if False` | `chart, tag image` / `chart, latest image` | both clean (selftest 2 FAILED) |
| round 1, ISO EVIDENCED | `if status == "EVIDENCED" and not executable` → `if False` | doc-only EVIDENCED; an unregistered suite | both FAIL (16 → 14 passed) |
| u5b-lint-2 | the document-marker rule → `if False` | the four marker plants | all four unreported |
| u5b-lint-1 rule 1 | the value-action trim test → `if False` | a trim marker on a value action | unreported |
| u5b-lint-1 rule 2 | the comment-action test → `if False` | an action on a comment line | unreported (a trimming comment is still caught by rule 1) |
| u5b-lint-4 | the annotations-default check → `if False` | a shipped default annotation | unreported |
| u5b-lint-5 | the DNS-default pin → `if False` | a moved DNS default | unreported |
| u5b-lint-6 walk | the `additionalProperties` walk → `if False` | the root `additionalProperties` dropped | unreported |
| u5b-lint-6 KN1 | the labelMap probe → `if False` | labelMap `propertyNames` dropped | unreported |
| u5b-lint-6 KD1 | the hostname probe's finding suppressed | the hostname pattern loosened | unreported |
| u5b-lint-6 KS3 | the `secretName` probe's finding suppressed | a secret reference's name pattern dropped | unreported |
| u5b-lint-6 KD4 | the `className` probe's finding suppressed | `storage.className` accepts an empty name | unreported |
| u5b-tests-docs-2 KE2 | the snippet probe's finding suppressed | the schema accepts a snippet annotation | unreported |
| u5b-tests-docs-2 KN1 | the empty-selector probe → `if False` | an empty selector accepted | unreported |
| u5b-tests-docs-2 suite | `minProperties` dropped from the shipped schema | e2e_deploy_k8s "the schema refuses an empty selector" | FAIL (the lint also fails) |
| u5b-chart-8 | the port probe → `if False` | an object-store port accepted | unreported |
| u5b-lint-3 | the env-name test → `if False` | a newline in an env name | unreported |
| u5b-tests-docs-9 | the catalogue-key test → `if False` | the `helix-deployment-copilot` rename | unreported |
| u5b-chart-1 | `"X-Forwarded-For"` removed from the duty tuple | the X-Forwarded-For clause dropped | unreported |
| u5b-chart-6 body | the body-size pin → `if False` | the body size at the default limit | unreported |
| u5b-chart-6 TLS | `"TLS 1.2 or higher"` removed from the duty tuple | the TLS 1.2 phrase dropped | unreported |
| u5b-tests-docs-3 path | `check_token` returns no problem for a missing path | a missing path | FAIL (expected "does not exist") |
| u5b-tests-docs-3 suite | the same for an unknown suite | an unknown suite | FAIL (expected "no scripts/") |
| u5b-tests-docs-3 job | the same for an unknown job | an unknown job | FAIL (expected "no such job") |
| u5b-tests-docs-4 table | a tenth name `HELIX_DB_USER` in `DIFF_TABLE`, with a k8s-only value in the catalogue | e2e_deploy_k8s "the lint's difference table is exactly the brief's nine names" | FAIL |
| u5b-tests-docs-4 secrets | `HELIX_TOKENISATION_KEY` dropped from counterparty-service's k8s secrets | e2e_deploy_k8s "each entry's secrets are the AWS entry's…" | FAIL (KC9 also) |
| u5b-tests-docs-5 | `"default": ["0.0.0.0/0"]` on `definitions.cidrs`, the lint's text rule off | e2e_deploy_k8s "no '0.0.0.0/0' anywhere in the chart" | FAIL (the lint silent) |

### Counts

- `--k8s --selftest`: 33 + 1 + 41 + 4 = **79** passed, 0 failed (round 1: 57). The 22 new extra plants: KL1 × 8
  (four markers, three trim / comment, the root `additionalProperties`), KE2 × 2, KE3 × 3, KN1 × 3, KD1, KD3, KD4, KS3
  × 2, KS9 × 1. Each fires exactly its id; the accepted cases are still 4.
- `e2e_deploy_k8s`: **82** passed, 0 failed (round 1: 77; +3 in §4, +2 in §5).
- `check_iso_controls --selftest`: 16 passed, 0 failed (the same 15 plants, now each matched on its own reason).
- AWS lint: 38 checks, 0 findings; selftest 172 passed; every output byte-identical to product/base's.

## 11. Round 3 — follow-ups

The review of round 2 (`36545ab9`, READY_WITH_FOLLOWUPS). Every item fixed; neither owner question's behaviour changed.

| Item | Fix | Commit |
|---|---|---|
| u5b-r2-new-1 | KE3's body-size pin walks the `helix.gateway.limits.size` block: `max-bytes` plus every entry under `routes`, a literal integer or a placeholder's default (the map binds to `Map<String, Long>`), and pins the largest. A value that is neither is a KE3 finding. New extra plant: a literal `finextract-module: 104857600` route. | `eb6d1a5` |
| u5b-r2-new-2 | §3 step 8: Helm deep-merges `network.dns` into the default; replace a default label by setting it to `null`, else the label sets are ANDed and match no pod. | `ee0cb46` |
| u5b-r2-new-3 | §5 cites `max_locks_per_transaction` to DEPLOYMENT-HA-DR §8 ("Lock granularity"). | `ee0cb46` |
| u5b-r2-new-4 | §5 D7: the bank's own keys for the database, object store, module claims' storage class and image registry; at least 90 days' retention for the database's and the cluster's container logs. | `ee0cb46` |
| u5b-r2-new-5 | §4's "Full regression" row names commit `f275d68d`. | this commit |
| wording | KE3 row and §3 step 5: the controller appends "the client address it accepted (its peer, or the address a trusted load balancer passed it)". The lint's X-Forwarded-For clause (`_XFF_CLAUSE`) follows the row. §1 says nothing of the peer. | `ee0cb46` |

**Mutation (u5b-r2-new-1).** With the placeholder-only read put back
(`re.findall(r"\$\{HELIX_GATEWAY_LIMITS_SIZE_[A-Z_]*:(\d+)\}", gy)`), the new plant goes unreported: the self-test
reads `79 passed, 1 failed`, the failure being `plant KE3 (a literal route body limit above the row's figure) ... (got
[])`. Restored, it reads 80 / 0. Run with `PYTHONDONTWRITEBYTECODE=1` and no `__pycache__`.

**Re-runs on `ee0cb46`** (stack-free only; the integrator runs the full regression and `e2e_base_posture --live` at
the merge; the Helm render stays NOT RUN):

| Run | Result |
|---|---|
| `check_deploy_templates.py --k8s` | 33 checks, 0 findings |
| `--k8s --selftest` | 33 + 1 + 42 + 4 = **80** passed, 0 failed |
| `--k8s --json` | 33 checks, 0 findings |
| AWS lint: default / `--selftest` / `--json` | byte-identical (`cmp`) to product/base's script on the same tree: 38 checks, 0 findings / 172 passed / identical |
| `e2e_deploy_k8s` | 82 passed, 0 failed |
| `e2e_deploy_templates` | 191 passed, 0 failed |
| `check_pinned_supply_chain.py` / `--selftest` | OK (27 files) / OK |
| content guard / commit-message check | 0 hits / 0 hits |
