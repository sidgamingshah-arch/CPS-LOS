# Overlays: `helix.overlay/1` and `scripts/apply_overlay.py`

An overlay is configuration a person would otherwise key in on the screens: master records, rule-pack drafts and
their sign-offs, the impact-preview acknowledgements those sign-offs need, an FX rate, the default language. The
overlay tool applies it through the same governed public APIs. It makes nobody more powerful. Each person runs their
own role under their own identity, and the server enforces every rule it enforces for a screen. The tool reads ahead
so that a refusal is named before anything is written.

There is one format and one tool. Overlays have three homes:

| Home | What lives there |
|---|---|
| `config/overlays/<name>/manifest.json` on base | a generic overlay, for example `config/overlays/demo/` (the demo posture, [DEMO-POSTURE.md](DEMO-POSTURE.md)) |
| `client/<name>/overlay/manifest.json` on that client's branch only | a client overlay; the content it applies sits under `client/<name>/overlay/content/` |
| `config/jurisdiction-packs/<jurisdiction>/<name>/manifest.json` on base | a jurisdiction pack's overlay, for example `config/jurisdiction-packs/IN-RBI/identity-domains/`; content, never applied by a seeder |

The synthetic proof fixture is `scripts/fixtures/overlay_synthetic/manifest.json`, applied by
`scripts/e2e_overlay_applier.py`.

## 1. Running it

```bash
python3 scripts/apply_overlay.py --validate <manifest>          # offline; exit 0 or 2
python3 scripts/apply_overlay.py <manifest> --plan  [--receipt r.json] [--stage uat|production]
HELIX_TOKEN=<your bearer> python3 scripts/apply_overlay.py <manifest> --role <role> [--receipt r.json] [--inputs in.json]
python3 scripts/apply_overlay.py <manifest> --check [--stage uat|production]
python3 scripts/apply_overlay.py --selftest
```

- `--gateway` defaults to `$HELIX_GATEWAY`, else `http://localhost:8080`. `--stage` defaults to `uat`.
- **Identity.** The tool first reads `GET /config/api/security/mode` and the gateway's `GET /auth/mode`.
  - Under ENFORCED it uses the person's own bearer from `HELIX_TOKEN`. The gateway strips a client X-Actor there, so
    separation of duties is proved by identity.
  - `--actor <name>` is accepted only when the gateway is positively PERMISSIVE and the security mode is `none` (a
    private test stack). Anywhere else it is exit 2.
- A role run reads `GET /config/api/auth/whoami`, then the principal (`GET /<service>/api/governance/rbac/principal`;
  config-service does not publish this read, so the tool asks limit-service, which answers from the same ACTOR_ROLE
  directory).

### Exit codes

| Code | Meaning |
|---|---|
| 0 | done. WAITING steps are listed, and are not a refusal |
| 1 | refused: by the server (its own message is quoted, never its body), by the role check, by the stale check or the read-back, or by the stage rule |
| 2 | an invalid manifest, an unsupported op, `--actor` where identity is enforced, or a `NOT_PROVED` kind |
| 3 | drift under `--check` |

## 2. The format

```json
{"contract": "helix.overlay/1", "name": "…", "description": "…", "illustrative": true,
 "steps": [{"id": "…", "kind": "…", "role": "(optional)", "after": ["earlier ids"], "stages": ["uat"], "…": "…"}]}
```

- Every step id is unique. `role` is optional and, when given, must be the kind's role.
- **`after`** (optional) lists EARLIER step ids. The step runs only once every named step is in force, read the way
  `--check` reads it. Until then it is reported WAITING and nothing is written for it. The run goes on with the role's
  next step and exits 0. `--check` reports a WAITING step as drift (exit 3) until it is applied. `--validate` refuses an
  `after` that names an unknown or a later step (exit 2), so there is no cycle. Use it to order acts different people
  run: a record that switches a jurisdiction on waits for the sign-offs of that jurisdiction's packs.
- **`stages`** (optional) is a non-empty list drawn from `uat` and `production`, no value twice; absent means both. A
  step outside the run's `--stage` is reported SKIPPED_BY_STAGE: nothing is read or written for it, `--check` does not
  count it, and an `after` that names it ignores it.
- **Two steps per stage.** A step whose content differs between the stages is written twice, once per stage. A later
  step's `after` names both, and each run waits only on the one in its own stage. For example, the uat step signs a
  seeded illustrative version, and its production twin drafts and signs the bank's own version.
- **`{"$file": "<path>", "pointer": "/a/b"}`** reads a value from a JSON file under the manifest's own directory
  (`pointer` optional, RFC 6901). `--validate` checks that the file exists, parses and holds the pointer, and refuses a
  path outside the manifest's directory.
- **`{"$input": "dotted.key"}`** reads a value from `--inputs <file>`, kept outside git: people, hosts, rates. A secret
  is never in the manifest or the inputs.

### Step kinds

| Kind | Role | API | Fields |
|---|---|---|---|
| `master` | maker | `POST /config/api/masters/{type}` | `type`, `recordKey`, `payload`, optional `jurisdiction`, `comment` |
| `master-patch` | maker | the LIVE active record (`GET /config/api/masters/{type}/{key}/history`), then `POST /config/api/masters/{type}` with the merged payload | `type`, `recordKey`, `ops`, optional `jurisdiction`, `comment` |
| `master-approve` | master-checker | `POST /config/api/masters/records/{id}/approve` | optional `steps` (default: every earlier master step), `comment` |
| `pack` | maker | `POST /config/api/rulepacks` (an UNSIGNED, inactive draft) | `jurisdiction`, `type`, `code`, `payload`, optional `effectiveFrom`, `rationale` |
| `pack-patch` | maker | `POST /config/api/rulepacks` with the patched BASE | `jurisdiction`, `type`, `ops`, optional `base {code, version}`, `code`, `effectiveFrom`, `rationale` |
| `signoff` | policy-signer or model-risk-signer, by `control` | `POST /config/api/rulepacks/{id}/signoff?control=` | `control`, and `step` (an earlier pack / pack-patch) or `pack {code, version}` |
| `preview-ack` | model-risk-signer | the preview GET, then `POST /config/api/rulepacks/{id}/preview-ack` | `preview` (`calibration` / `staging` / `auto-decision`), and `step` or `pack` |
| `fx` | treasury-maker, then treasury-checker | `POST /limits/api/limits/eod/fx/proposals`, then `…/{id}/approve` | `currency`, `rate`, `reason` |
| `language-default` | language-requester, then language-approver | `POST /config/api/languages/default-switch`, then `…/{id}/approve` | `to`, `reason` |
| `module-setting` | module-admin | **NOT_PROVED** in this build (§6) | — |

**`master-patch` ops** (each with a JSON-pointer `path`) run over the LIVE record, so a value the bank added since is
kept:

- `list-add` `value` appends it if absent. With `match` (a key name) an element of the same key is a no-op if equal,
  and a refusal (exit 1) if different: the tool never overwrites a value it did not add.
- `list-remove` `value` removes equal elements, or with `match` the elements whose key equals `value`.
- `merge` `value` (an object) sets each of its keys at `path`.

**`pack-patch` ops:**

- `insert-stage` `after` (a stage key) `stage` (with a key): equal already there is a no-op, different is a refusal.
- `add-block` `key` `value` (optional `path`): absent is added, equal is a no-op, different is a refusal (use
  `set-key`).
- `set-key` `path` `value`.

**Previews.** Each preview is read first and summarised for the signer:

| `preview` | Read | Pack type |
|---|---|---|
| `calibration` | `GET /risk/api/risk/calibration/preview?packCode=&version=` | RATING_PD_MAP |
| `staging` | `GET /portfolio/api/provisioning/staging/preview?packCode=&version=` | NPA_STAGING |
| `auto-decision` | `GET /decision/api/auto-decision/preview?packCode=&version=` | AUTO_DECISION_POLICY above SHADOW |

The acknowledgement itself is config-service's: it fetches the same preview server-side (routed by pack type) and
stores its sha256 with the signer. A truncated or incomplete preview is refused by the server, and the tool quotes the
refusal. The manual fallback is unchanged: the signer opens the preview on the screen (or `GET` above), then
`POST /config/api/rulepacks/{id}/preview-ack` under their own identity.

## 3. Roles

`--role <name>` runs only that role's steps, in manifest order.

| Role | Authority the tool checks before any write |
|---|---|
| `maker` | a named person; ACCESS_ADMIN for a governed type (GOVERNANCE_POSTURE, ACTOR_ROLE, ACTION_ROLE, ASSIGNMENT_POOL, LOGIN_POLICY, API_CLIENT) |
| `master-checker` | a named person other than the record's maker; ACCESS_ADMIN for a governed type |
| `policy-signer` | POLICY_APPROVER (RULEPACK_SIGNOFF_POLICY) |
| `model-risk-signer` | MODEL_RISK (RULEPACK_SIGNOFF_MODEL_RISK): previews, preview-acks and the model-risk sign-off |
| `treasury-maker` | TREASURY_OPS or MARKET_DATA |
| `treasury-checker` | TREASURY_OPS or MARKET_DATA, and not the FX proposer |
| `language-requester` | ACCESS_ADMIN or COMPLIANCE (LANGUAGE_DEFAULT_SWITCH) |
| `language-approver` | ACCESS_ADMIN or COMPLIANCE, and not the requester |
| `module-admin` | the module's own `masters:settings` permission (NOT_PROVED, §6) |

The principal must be HUMAN. The tool also refuses, naming the step, a checker / approver / second signer who is the
recorded maker, requester, drafter or first signer. The server still enforces every rule; the tool only names the
refusal first.

### The receipt

`--receipt <file>` records the ids each step produced (`helix.overlay-receipt/1`: record id, pack id, proposal id,
switch id), so the next person's role run finds them. Without a receipt the tool rediscovers them from
`GET /config/api/masters/queue/pending`, the line's `GET /config/api/rulepacks/history`, `GET /limits/api/limits/eod/fx/proposals`
and the switch list of `GET /config/api/languages/default-switch`.

## 4. Pack patches: the base, the stale check, the read-back

- **The base** is the latest version of the (jurisdiction, type) line, active or not, or the named `base {code,
  version}`.
- **What is recorded, and when.** `--plan --receipt <file>` records per `pack-patch` step the base (id, code, version),
  the line's latest version and its head (the highest ACTIVE version, 0 if none). It writes only that local file: no
  server write, no audit event. A re-plan re-records them. A role run reads them from the receipt and records them
  itself, at the start of the run, only when the receipt holds none for the step.
- **The stale check.** The server cannot be told the base (`CreateRulePackRequest` has no `basedOnVersion`), so the
  role run re-reads the line immediately before the POST. If the latest version or the head differs from the
  receipt, it refuses exit 1 (STALE), naming the step, and drafts nothing. Re-plan against the line as it is now.
- **The read-back.** After the POST it reads the draft back (`GET /config/api/rulepacks/{id}`) and verifies that
  `basedOnVersion` equals the recorded head; a mismatch is exit 1 naming the step and the draft id.
- **The server's own guard.** A head that moves after the draft is refused at the activating sign-off (409, the stale
  guard).
- **A line with no version in force** (every BH-CBB line: head 0, v1 seeded unsigned): the base is the seeded v1. The
  result is a v2 draft with `basedOnVersion 0`, and only v2 is signed; v1 stays unsigned and inactive. The stale guard
  runs only on the ACTIVATING signature, so a later first signature of v1 is accepted, and its activating signature is
  refused 409 (head 2, `basedOnVersion` 0). v1 stays inactive (`e2e_overlay_applier` assertion 11).

## 5. Modes

- `--validate` is offline: contract, kinds and fields, roles, `after`, `stages`, `$file`, `$input` shapes, unique ids,
  and `NOT_PROVED` kinds. `check_overlay_thin.py` calls it.
- `--plan` prints ADD / CHANGE / SAME against the live stack with a diff for masters, the recorded base of every patch,
  each step's `after`, every SKIPPED_BY_STAGE step and every role the run needs. It writes nothing to the stack.
- `--check` is read-only and exits 3 unless every step of the stage is in force and equal: masters ACTIVE with the
  payload (for a patch, the delta holds on the live record), packs signed and active (for a patch, the delta holds on
  the line's version in force), the sign-off recorded, the preview acknowledged, the FX rate approved, the default
  language as stated. PENDING, UNSIGNED, INACTIVE and different all fail it.
- `--stage production` refuses, at plan time and before any write, exit 1 naming the step: a payload still marked
  `illustrative:true` (for a `master-patch`, the merged payload, so a patch over a seeded illustrative record must set
  it false), and a `pack-patch` or a named `signoff` whose base is a SEEDED illustrative version (`createdBy "seed"` and
  a code containing `illustrative`; the seeded payloads carry no marker key).
- **Idempotent.** An equal head is SKIPPED; a pending item from an earlier run is RESUMED, never duplicated. A run stops
  at the first refusal.
- **Never used:** a SERVICE-only door, `/decision/api/auto-decision/control`, a `_test` switch, or
  `HELIX_ORIGINATION_STATUS_PATCH_MODE` (assertion 13 greps the source).

## 6. NOT_PROVED in this build

- **`module-setting`.** A module's settings API (for example AI CAM's `PUT /api/masters/settings`) is not exercised:
  `e2e_overlay_applier` boots no private AI CAM module, so the write, its read-back and the module's own refusal are
  unproved. The kind is refused with exit 2, `--validate` included. Until it is proved, a module setting is changed on
  the module's own settings screen by a person holding `masters:settings`.
- `preview-ack` `staging` and `auto-decision` ARE proved (assertion 16).

## 7. Rules (build plan §0.3)

- **R1. A client is data, never code.** One format, one tool, two homes (above). Only governed public APIs; each person
  runs their own role. Nothing in Java, TS or Python branches on a client name.
- **R2. A client branch adds no migration, no seeder and no code.** Schema and seeds land on base.
  `scripts/check_overlay_thin.py --ref client/<name>` fails a client branch whose diff against `product/base` touches
  anything outside `client/<name>/`, or adds a `.java`, `.sql`, `.ts`, `.tsx`, `.css`, `.yml` or `.yaml` inside it,
  and validates its manifest with `--validate`.
- **R3. A deletion or rewrite on base reaches every client at its next forward merge.** Before base deletes or rewrites
  a file a client still needs, the client branch copies it byte for byte to `client/<name>/docs/<path>` (the source
  path with a leading `docs/` dropped). Only then does base change it.
- **R4. The contract is the regression.** On base: `scripts/run_regression.py` on a FRESH `HELIX_DATA_DIR`, plus the CI
  static checks. On a client branch: the same, plus `client/<name>/regression.json`'s suites, and, once the overlay
  exists, `apply_overlay.py --check` against a stack it has been applied to.
