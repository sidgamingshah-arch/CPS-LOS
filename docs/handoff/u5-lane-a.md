# U5 lane a: module high availability (handoff)

Branch `claude/ubi-u5-a-module-ha`, cut `80885914c1bf5ffd876694b0dc70fb57743a67e4`, with `origin/product/base` merged at
`d94c71d7` (the merge-tree check was clean; the cut is an ancestor). `product/base` moved to `6dd3a81` while the
final regression was running; as instructed, the regression was kept and `6dd3a81` is NOT merged. `git merge-tree
--write-tree HEAD 6dd3a81` is clean (exit 0). The brief is `docs/handoff/u5-brief-a.md` under
`docs/handoff/u5-brief-common.md`.

**In one paragraph.** A built-in module (FinExtract, AI CAM, Auto-scoring) can now run as two copies on ONE store
under ONE lock: the active copy holds the guard's lock and serves, and the standby copy waits on the lock with no
deadline and starts the module only once it holds the lock. A small health-gated front keeps the callers' address
and forwards to the one healthy copy, and refuses when none, or two, answer. The guard's existing single mode is
byte-for-byte unchanged, and it stays the default everywhere (the images, compose, AWS and Kubernetes). Standby is
switched on only by an environment variable, in an opt-in compose override. The failover drill proves the takeover
on Auto-scoring and FinExtract on one host. The AI CAM drill (tier 3) was cut.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. Guard standby mode | `docker/module_single_writer.py` | `HELIX_SINGLE_WRITER_MODE=standby` (absent / empty / `single` = F5 byte for byte): waits on the lock with no deadline; a lock error that is not contention is still 71 at once; state file `STANDBY <pid>` / `ACTIVE <pid> <epoch>` (written before the first attempt, refused 78 inside the store or naming another live process); a fsynced `helix.single-writer-history/1` line per acquisition (epoch, acquiredAt, host, pid, waitedSeconds, takeover, previousPid, settleSeconds, tornPrevious); the settle `HELIX_SINGLE_WRITER_SETTLE_SECONDS` (default 5, 0–120, takeover only); `--probe` health wrapper (a live standby is healthy without running the check); a history that cannot be read or written is 71 `MODULE_STORE_HISTORY_UNWRITABLE` |
| 2. Health-gated front | `docker/module_front.py`, `docker/Dockerfile.module-front` | Standard library only. Rise / fall hysteresis, sticky selection, two-serving judged on each backend's LATEST probe; never round-robin, never a retry; refusals 503 `MODULE_UNAVAILABLE` / `MODULE_TWO_INSTANCES_SERVING` / `MODULE_FRONT_BUSY`, 502 `MODULE_CONNECTION_LOST`, 504 `MODULE_TIMEOUT`, 501 `MODULE_FRONT_UPGRADE_NOT_SUPPORTED`, 400 `MODULE_FRONT_BAD_REQUEST` (strict framing); headers verbatim except hop-by-hop and forwarding (also underscore spellings), none added; streamed bodies; status file `helix.module-front-status/1` and `--probe-status` (stale = unhealthy); a round deadline and a stale-round refusal; SIGTERM handler; image pinned by digest, user 65534 |
| 3. Auto-scoring drill | `scripts/e2e_module_failover.py` §3 | The image's own CMD as two copies on one store, behind the front: twenty acknowledged writes, A's whole process group killed mid-write, B takes over at the same front address (history epoch 2, the settle honoured, no write acknowledged before it), every acknowledged id listed, rows added within [acknowledged, acknowledged + in doubt], no re-seed, at most one POSIX write lock at every 50 ms sample, `PRAGMA integrity_check` ok, the single rule still holds during HA (a single copy exits 75), a hung (SIGSTOP) active never taken over, a graceful SIGTERM handover |
| 4. Java client section | same, §4 | A private config-service + risk-service (`_ai_safety_harness.Stack`, wrapped, not edited) with `AUTOSCORING_SERVICE_URL` at the front: `GET /api/risk/autoscoring/status` reads AUTOSCORING before, BUILT_IN_FALLBACK (200, "Auto-scoring is not reachable.") inside the kill's gap and while the active hangs, AUTOSCORING after the takeover, with no restart and no configuration change |
| 5. Registration, docs | `scripts/run_regression.py` (one entry after `e2e_module_single_writer`), `docs/MODULE-HA.md` | The operator guide: pieces, refusals, callers, topology per runtime, what is and is not proven, runbooks |
| 6. FinExtract drill (tier 2) | `scripts/e2e_module_failover.py` §6 | The same takeover on FinExtract's CMD, with the bind rewritten to 127.0.0.1 and checked in `/proc/net/tcp`; writes are document uploads of the demo statement |
| 7. Compose override (tier 2) | `docker-compose.module-ha.yml`, static check §7 | Opt-in with an explicit `-f`, never auto-loaded. `<m>` becomes the front (no store, no environment, no port, `restart: unless-stopped`, `init: true`); `<m>-a` / `<m>-b` run the module's own Dockerfile on the SAME volume in standby, `no-new-privileges`, health check wrapped in `--probe`; three control plants (front given the store, copy given a port, front without its restart policy) |
| 8. AI CAM drill (tier 3) | — | **Cut** (§7) |

Section 5 of the drill checks that the images, `deploy/aws` and `deploy/k8s` stay single (no standby variable, CMD unchanged against the vendored golden).

## 2. Commits

| Commit | Subject |
|---|---|
| `64997f3` | standby mode of the single-writer guard and the health-gated module front |
| `123c6ca` | failover drill, front and guard sections |
| `ddec248` | Auto-scoring failover drill and the Java status read through the front |
| `aa951a3` | FinExtract drill, the opt-in compose override and its static check |
| `8314cfc` | register e2e_module_failover after e2e_module_single_writer |
| `f32fb79` | module HA operator guide |
| `66eda89` | review fixes: strict request framing, bounded drain, round deadline, front restart and init, history refusals |
| `95b3aa4` | the drill's raw framing reads read the refusal to EOF |
| `97a0303` | the drain bound is checked on a front at the default read timeout |
| `565c52d` | merge product/base at `d94c71d7` (no fix commit from the integrator was named) |
| `cc94112` | handoff draft (the regression ran at this commit) |
| (this) | the handoff with the regression report |

## 3. Migrations

None, on either line. Block 580–589 is unused (lost). `@Order(56)` is unused. No seeder, master, Java, frontend or migration file was touched.

## 4. Verification

**Build and stack.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`: exit 0 (JDK 21). The frontend was built with `npm ci && npm run build`. A FRESH `HELIX_DATA_DIR`, then `bash scripts/run-all.sh`, then a wait for the seeders. A first regression started on that stack was stopped within seconds (it would have outlived the tool's 2 h limit), so the stack was stopped and restarted on another fresh directory, and everything below ran on that one.

**Base posture** (`e2e_base_posture.py --live`, untouched stack): **31 passed, 0 failed** (reference 31 / 0).

**Full regression** (`run_regression.py`, alone on the stack, started 2026-12-25T16:20:59Z, source `cc94112f6607`):
**262 suites, 21,400 passed, 0 failed, 5,937 s (99 min), Overall PASS**. The reference is 261 suites, 21,200 passed and
0 failed at `fbbfb684`. The difference is exactly this lane's suite (one suite, 200 assertions). No suite needed a
re-run (`e2e_channel_intake_safeguards` 83 / 0 first time). The browser suites are not part of `run_regression.py`, and
the brief requires them only of lanes d, e and f (this lane touches no UI); they were not run. `e2e_postgres_profile` 142 / 0 (the
reference count). Report: `regression-reports/20261225T162059.md` and `.json` (committed with this handoff).

**Lane-specific runs** (each on this branch after the review fixes):

| Run | Result |
|---|---|
| `e2e_module_failover` (full, before the merge) | 198 passed, 0 failed (four earlier full runs green; observed kill to first acknowledged write: Auto-scoring 3.4 s, FinExtract 5.3 s — observations, not targets). In the regression: **200 passed, 0 failed, 86.8 s** |
| `e2e_module_single_writer` | 44 / 0 (unchanged F5 suite) |
| `e2e_deploy_templates` | 191 / 0 |
| `e2e_gateway_module_trust` | 47 / 0 |
| `check_deploy_templates.py --selftest` and the default run | exit 0 |
| `py_compile` of the guard, the front and the drill | ok |
| `docker compose -f docker-compose.yml -f docker-compose.module-ha.yml --project-directory . config` | exit 0 (Compose v5.8.1; no daemon) |

**Static guards:** `check_migration_parity.py`, `check_http_client_timeouts.py`, `check_pinned_supply_chain.py` (it scans the new Dockerfile: removing its digest fails it, restored), `check_masters_catalogue.py`, `airgap_check.py`, `gen_http_client_inventory.py --check`, `check_client_content.py` (hard, before every push): all exit 0. The commit messages carry no client name and no model identifier beyond the trailer.

**Mutation proofs.** Each on a COPY (the guard, the front or the override written to a scratch file and pointed at by the drill; the drill's own source compiled from a mutated copy for m10), the named section run alone, reverted by construction. Controls (the unmutated copies through the same runner) are green: front 58 / 0 (three runs), guard 39 / 0, compose 7 / 0, FinExtract 42 / 0, Auto-scoring 45 / 0.

| # | Mutation (the brief's list, then the review's guards) | Caught by |
|---|---|---|
| m01 | standby honours `--wait-seconds` and exits 75 | §2c "B still waits at 3x its 1 s --wait-seconds, command not run" (8 fail) |
| m02 | standby waits on ENOLCK instead of exiting 71 | §2h "ENOLCK: exit 71 … at once" (4 fail; recorded as a FAIL since the 2h timeout is caught) |
| m03 | `single` writes a history file | §2a "no history file in the store and no state file" |
| m04 | the settle removed | §2f "the command ran at least the settle after acquiredAt (0.00 s)" |
| m05 | the history not appended on a takeover | §3d "history epoch 2, B's pid, takeover, waited > 0, previous holder A, settle 2" (4 fail) |
| m06 | the front forwards to a backend that is not healthy | §1b "503 MODULE_UNAVAILABLE … (200, stub a …)" (5 fail) |
| m07 | the front picks one of two healthy backends | §1j "the status file reads TWO_SERVING" (5 fail) |
| m08 | two-serving judged on the rise / fall state | §1j "MODULE_FRONT_TWO_SERVING never logged" (2 fail) |
| m09a | the probe sends `Host: 0.0.0.0` | §1l "with the default --health-host the stub that checks Host is healthy" (3 fail) |
| m09b | the probe sends a copy's name as Host | §1l, the same (3 fail) |
| m10 | FinExtract run with the CMD's `--host 0.0.0.0` | §6 "the copy listens on 127.0.0.1 only (['00000000:9FBF'])" |
| m11 | a state file naming another live guard accepted | §2b "a state file naming another LIVE process: 78, not run" |
| m12 | the front retries a POST after a lost connection | §1h "the stub counts exactly ONE POST (2)" |
| m13a | the front adds `X-Forwarded-For` | §1d "Forwarded, X-Forwarded-* … are stripped" / "adds no forwarding header" (2 fail) |
| m13b | the front drops `X-Actor` | §1d "X-Actor, X-CPS-Roles, Authorization and an ordinary header verbatim" |
| m14a | the override gives the front the store volume | §7 the override rules (2 fail) |
| m14b | the override gives a copy a published port | §7 the override rules (2 fail) |
| m15 | the front accepts two Content-Length headers | §1i2 "two Content-Length headers: 400 … nothing reaches the stub" (the stub answered 200) |
| m16 | the drain's own timeout removed | §1i2 "answered and closed within the bounded drain, not the 300 s read timeout" (first missed: the test front's 1.5 s read timeout also bounded it; the check now runs on a front at the default 300 s) |
| m17 | the first chunk size read lazily (after connecting upstream) | §1i2 "a negative chunk size" / "a 0x chunk size … nothing reaches the stub" (2 fail) |
| m18 | underscore forwarding headers kept | §1d the stripped list |
| m19 | a parseable torn last line's epoch dropped | §2g2 "epoch 7 is kept (the next is 8, never 7 twice)" |
| m20 | a history read error left uncaught | §2g3 "exit 71 with one stable line, never a traceback" |
| m21 | the override's front without `init` | §7 the override rules |

Not applicable: "the drill killing only A's leader with `os.kill` (item 8: AI CAM's supervisor)" — item 8 was cut.

**What did not run, and why.**
- The AI CAM drill and its mutation (tier 3, cut: §7).
- A real `docker compose up` of the override: no Docker daemon here, so only `docker compose config` and the static rules ran.
- Cross-host lock semantics (EFS, Kubernetes RWX): not provable here (open question 1).
- The history *append* failure path (a store that is writable for the lock but not for the history) is not exercised: the container runs as root, so a permission-denied history cannot be planted. The read path (a directory where the history goes) is, through §2g3, and both paths share `history_unusable`.
- The stale-round refusal in `target()` and the round deadline have no assertion of their own (a hung probe is not planted); they are covered only by the code review.

## 5. Independent review

Three reviewers that did not write the code (a scripts / deployment lens, a test-honesty lens, a security lens), each reading the diff against the cut. The adversarial verifier I started on the fixes stopped on an account usage limit before it reported, so the verification is this lane's own: every finding below was re-read against the code, each fix carries an assertion and, where it is a guard, a mutation proof (m15–m21).

| Finding | Lens | Verdict | Fix |
|---|---|---|---|
| Request framing parsed differently from how it is forwarded (two Content-Length, `+5` / `1_0`, negative or `0x` chunk sizes) | security, medium | CONFIRMED | strict framing, 400 `MODULE_FRONT_BAD_REQUEST`; the first chunk size read before connecting; §1i2, m15 / m17 |
| A folded header value relayed | security, low | CONFIRMED | refused 400; §1i2 |
| Unbounded drain of a refused body (slowloris on the BUSY path) | security, medium | CONFIRMED in part | the drain is bounded at 1 MiB and 2 s; m16. An idle keep-alive connection still holds a thread up to the read timeout (§7) |
| The front has no restart policy and ignores SIGTERM as PID 1 | scripts | CONFIRMED | `restart: unless-stopped`, `init: true` (rule + control plant, m21) and a SIGTERM handler |
| A probe round with no deadline freezes the state | scripts | CONFIRMED | one deadline per round; a stale round refuses 503 `MODULE_UNAVAILABLE` (no assertion of its own, §4) |
| After TWO_SERVING clears, a backend whose latest probe failed can be selected | scripts | CONFIRMED | prefer `healthy and latest`; the handover sequence §1k still passes |
| Underscore spellings of forwarding headers pass | scripts, nit | CONFIRMED | stripped; m18 |
| A parseable torn last line repeats its epoch | scripts, nit | CONFIRMED | its epoch counts, still flagged `tornPrevious`; §2g2, m19 |
| A history `OSError` exits with a traceback | scripts, nit | CONFIRMED | 71 `MODULE_STORE_HISTORY_UNWRITABLE`; §2g3, m20 |
| `takeover` false when the lock was already free at the first attempt | scripts, nit | REFUTED as a defect | the brief's definition (settle only on a takeover); kept |
| Chunked answer to an HTTP/1.0 client; a response with both Content-Length and chunked | scripts, nit | CONFIRMED, not fixed | edge cases; §7 |
| Row-count check is a tautology | test honesty, high | CONFIRMED | rows added must lie in [acknowledged, acknowledged + answers in doubt] |
| "Stale ACTIVE overwritten" proved nothing | test honesty, high | CONFIRMED | B now overwrites a planted stale ACTIVE with STANDBY while A holds the lock |
| Keep-alive check vacuous (http.client reconnects) | test honesty, high | CONFIRMED | the client socket's local port compared across both requests |
| Clean-up could leak if `java.stop()` raised | test honesty, high | CONFIRMED | guarded; the module groups are always killed and checked |
| The writer's start unchecked before the kill | test honesty, medium | CONFIRMED | asserted |
| A 2h mutant crashes the drill instead of failing | test honesty, low | CONFIRMED | a timeout is recorded as a FAIL |
| A TWO_SERVING 503 counts as an allowed kill-window answer; the in-gap Java read only recorded; thinner checks (Proxy-Authorization, a GET not retried, streaming not buffering, guard defaults, SIGINT) | test honesty, medium / low | CONFIRMED, not all fixed | the front's TWO_SERVING log line is asserted absent; the rest are follow-ups (§7) |
| Module containers run as root; the override doubles the copies | security, low | CONFIRMED, pre-existing | out of scope (the module Dockerfiles are not this lane's); §8 |

**Co-edited hunk.** `scripts/run_regression.py`: one entry inserted directly after the line beginning `    ("e2e_module_single_writer", "Theme S F5, one writer per module store (stack-free, …`. The timeout expression and its comment block are untouched. After the merge `--list` shows 262 suites (the base's 261 plus this one), `e2e_lifecycle_rekyc` still last.

## 6. Decisions taken (conservative defaults)

1. One writer at a time: active / passive on ONE store under ONE lock (brief decision 1; HA-DR §8 stands).
2. Standby by environment only; the CMD, the golden, S7 and D5 untouched; absent = single = F5 byte for byte.
3. The standby waits with no deadline, but a lock error that is not contention is still 71 at once.
4. A 5 s settle, on a takeover only.
5. The front never round-robins and never retries, not even a GET, and fails closed on two backends whose latest probes both pass.
6. Read timeout 300 s (the gateway's module routes), connect timeout 2 s.
7. **A changed output:** the guard's usage line. `--store` is no longer argparse-required (`--probe` takes none); outside `--probe` it is still refused with the same message, `the following arguments are required: --store` (exit 2), but the usage line printed above it now shows `[--store STORE]` and the new `[--probe]` / `[--state STATE]`. The F5 suite does not read it.
8. `--state` is refused 78 outside `--probe` (a running copy reads its state path only from `HELIX_SINGLE_WRITER_STATE`), and `--probe` with `--store` is refused 78: the probe never opens a store.
9. The history's `previousPid` is read from the lock file's content even on a first start (so a crash that left the file names the dead holder); `takeover` is only "the lock was held at the first attempt".
10. A connect timeout is 504 (nothing was sent); a refused connect is 502; a lost connection after sending is 502 and is "may or may not have been applied".
11. `MODULE_FRONT_BUSY` counts in-flight requests (`--max-connections` 64), not connections.
12. `--probe-status` also rejects a status file older than max(10 s, 5 × interval).
13. The front image runs as 65534; the copies keep their images' user (unchanged).
14. Strict request framing (400) and folded headers refused: a request a lenient parser would accept may now be refused. No caller in this repository sends one (the Java `RestClient`s and the gateway send plain Content-Length or chunked).
15. A refused request's body is drained at most 1 MiB for at most 2 s, then the connection closes.
16. The AI CAM drill cut first (brief: tier 3 is the first cut).

## 7. What was cut, and what must follow

- **Item 8, the AI CAM drill (tier 3).** Scope: AI CAM's image CMD as two copies (its supervisor and ten internal services, ports 8101-8110 inside the container, so a host drill needs 22 OS-assigned ports, a rewrite of each service's port and the venv at `modules/ai-cam/.venv`), the takeover through the front with a memo write as the acknowledged write, and the mutation "killing only A's leader with `os.kill` leaves orphans" (the no-orphan check over A's whole process group). Anchor: after `finextract_drill()` in `main()` of `scripts/e2e_module_failover.py`. The compose override already carries AI CAM's front and copies.
- Follow-ups from the review: a cap on idle client connections (one thread each up to the read timeout); no chunked answer to an HTTP/1.0 client; an assertion of the stale-round refusal and the round deadline (a stub whose health endpoint hangs); Proxy-Authorization / Trailer and the response-side forwarding headers in §1d; a GET not retried; streaming proven (not only the sha256); the guard's default settle and state path; SIGINT in standby; the history append failure path.
- No seeder was written; no master type is written by this lane.

## 8. Open questions for the owner

1. Does the production file system honour the POSIX lock across hosts (EFS, a Kubernetes RWX volume)? Until it is proven, hot standby is for ONE host (compose); AWS stays one task per module (cold standby by ECS replacement and the guard's 180 s wait).
2. Should origination's `FinExtractClient` name the Doc Intelligence fallback on a front 503 as it does on a refused connection? (Java, outside this lane; `docs/MODULE-HA.md` §1 states the difference.)
3. Should the module images run as a non-root user? It is pre-existing, and the override doubles the copies sharing a writable volume.

## 9. Proposed text for the integrator's files

**CLAUDE.md**, a new bullet directly after the bullet that begins `- **A built-in module runs behind its single-writer guard** (F5).`:

```
- **A module's hot standby is the guard's standby mode behind the health-gated front, on ONE store under ONE lock**
  (U5 lane a, `docker/module_front.py`, `docs/MODULE-HA.md`). `HELIX_SINGLE_WRITER_MODE=standby` (absent / empty /
  `single` = F5 byte for byte; any other value 78) waits on the lock with no deadline, still exits 71 at once on a lock
  error that is not contention, writes `STANDBY` / `ACTIVE` to a local state file (never in the store; one naming
  another live process is 78), appends a fsynced `helix.single-writer-history/1` line per acquisition, settles
  `HELIX_SINGLE_WRITER_SETTLE_SECONDS` (5) on a takeover only, then execs as F5 does. The front forwards to the ONE
  backend whose health passes (rise / fall), judges two-serving on each backend's latest probe and refuses it 503
  `MODULE_TWO_INSTANCES_SERVING`, never retries or round-robins, relays headers verbatim but strips hop-by-hop and
  forwarding headers and adds none, and refuses an ambiguous framing 400. The images, `deploy/aws` and `deploy/k8s`
  stay single; standby is switched on only in the opt-in `docker-compose.module-ha.yml` (an explicit `-f`, never an
  auto-loaded override). A NEW module joins it with its own front, two copies on its one volume and its health path,
  and the drill gets a section. Cross-host lock semantics are unproven (`e2e_module_failover`).
```

**docs/DEPLOYMENT-HA-DR.md §8**, the module-stores row (the one beginning `| the built-in modules' SQLite stores | FinExtract, AI CAM, Auto-scoring |`), replace its last cell with:

```
SINGLE-WRITER-GUARDED: one task (`deploy/aws` D5) and `docker/module_single_writer.py` refuses a second writer on the store (exit 75 `MODULE_STORE_HELD`; a lock error that is not contention exits 71 `MODULE_STORE_LOCK_UNSUPPORTED`, F5). Hot standby on one host: the guard's standby mode behind `docker/module_front.py` (`docker-compose.module-ha.yml`, `docs/MODULE-HA.md`), still one writer under one lock |
```

and after the paragraph that ends `Whether EFS honours that lock across hosts is not proven here (owner question).`, add:

```
  A standby copy (`HELIX_SINGLE_WRITER_MODE=standby`) waits on the same lock with no deadline and starts the module
  only once it holds it; the health-gated front (`docker/module_front.py`) keeps the callers' address and forwards to
  the one healthy copy, refusing when none or two answer. This is proven on one host and a local file system, against
  process death (`e2e_module_failover`); the images, `deploy/aws` and `deploy/k8s` stay single.
```

**docs/DEPLOYMENT-HA-DR.md §6**, a runbook paragraph after the paragraph that begins `**Replica lag**`:

```
**Module failover** (a module copy lost; `docs/MODULE-HA.md` §4) — proved on one host [e2e_module_failover]: the
active copy's process group dies; the standby, waiting on the store's lock, acquires it, appends history epoch N+1,
settles 5 s and starts the module; the front selects it after `rise` passing probes. The callers keep their address and
see 502 / 503 meanwhile (each owning service's fallback applies). A hung active (its health failing, its lock held) is
NOT taken over: the front answers 503 until it is killed; kill its container and `restart: unless-stopped` brings it
back as the new standby. Which copy is active: `--probe-status` on the front, or the store's
`.helix-single-writer.history` last line.
```

**docs/DEPLOYMENT-AIR-GAPPED.md**, the posture table: a note under the three module rows (no new check):

```
The module HA front (`docker/module_front.py`, `docker-compose.module-ha.yml`) connects only to its two configured copies on the module's own network: an internal relay, not an egress path; nothing to allow-list.
```

**The compose override for sign-off:** `docker-compose.module-ha.yml` (new, opt-in, used only with `docker compose -f docker-compose.yml -f docker-compose.module-ha.yml`). It needs Compose 2.24.4 or later (`!override` / `!reset`).

**ISO rows (for lane b's later merge):** module availability can name `docker/module_front.py` with the standby mode as the control and `e2e_module_failover` as the evidence, scoped to one host.

**The 1800 s timeout set:** not needed. `e2e_module_failover` measured 86.8 s in the regression (75–95 s in the lane's own runs), well under the 900 s default.
